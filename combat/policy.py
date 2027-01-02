"""What a combatant chooses to do - the simulator's stand-in for a table.

Separated from the loop because this is the part that will keep changing.
The spotlight rules are fixed; which ability a Guardian reaches for at 3 Hope
is not, and every domain card added is another decision to make here.

The shape of a PC's turn comes straight from the spotlight rules: only a roll
can pass the spotlight to the GM, so a PC may take any number of actions that
don't require a roll and then finishes with exactly one that does. That's why
`take_pc_turn` is written as "resolve the free actions, then commit to a roll"
rather than "pick an action".

Priority order for a PC, most preferred first:

  1. Drink a consumable, if hurt or nearly out of Stress and carrying one.
  2. Use a Hope feature, if affordable and worth it.
  3. Use a class feature, if worth it.
  4. Spend Hope on an Experience, if Hope is plentiful.
  5. Look for something that has gone to ground, if anything has and nobody has
     looked yet - see `_search_for_hidden`. This is the one step that takes the
     action roll *ahead* of the shuffle rather than being one option among it.
  6. Attack.

Steps (2) and (3) aren't a list of features here: anything that needs no roll -
a Hope feature, a class feature, a domain card - is reached through the single
`use_free_abilities` call, and decides for itself whether it's worth using. Each
entry carries its own "does this make sense now?" test; the ordering here is the
only global policy.

**Help an Ally is deliberately not on that list.** It used to be, as the other
half of (4), and it was wrong there: helping is a reaction to somebody *else's*
roll, not something a PC spends their own spotlight on. It lives in
`content/help.py` and is asked at every site that makes an action roll - which
includes several domain cards, and is why it sits in `content/` rather than
here.

Note that domain cards are NOT absent from a fight just because they're absent
from that list. The two implemented so far are damage responses rather than turn
actions - nothing chooses to use them, they fire when damage arrives - so they
hook in where damage is resolved instead. Every card lives in domain_cards/, and
this module reaches them through exactly one generic call (`_shield`); no card is
named here, and none ever should be. Cards that really are turn actions will join
the priority order above through a dispatch call of their own.
"""

import random
from dataclasses import replace
from itertools import groupby

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.results import AttackResult
from combat.state import FightState
from combat.tag_team import INITIATION_COST, TAG_TEAM, try_tag_team
from content import (
    action_options,
    adversary_attack_is_hobbled,
    apply_ally_on_hit,
    apply_on_hit,
    apply_on_spotlight,
    apply_on_targeted,
    attacks_on_are_aided,
    find_shielder,
    forced_adversary_target,
    forced_party_target,
    granted_attack_advantage,
    hope_die_choice_for,
    is_immune_to,
    available_move_rescind,
    remake_action_roll,
    skips_spotlight,
    standard_attack_area,
    use_ally_free_abilities,
    use_free_abilities,
)
from content.action_cost import action_roll_hope_cost, commit_action_roll, reserve_action_roll
from content.attack_targets import (
    AttackObject,
    adversary_area_targets,
    exposed_pcs,
    focus_fire_target,
    targetable_pcs,
)
from content.conditions import AFTER_PC_ACTION, BEFORE_AN_ACTION_ROLL, VULNERABLE
from content.help import help_with_roll
from content.incoming import finish_adversary_attack
from content.names import canonical
from content.registry import (
    attack_target_kind,
    expanded_standard_attack_targets,
    preview_object_attack,
    standard_attack_target_modifiers,
)
from content.spellcast import action_disadvantage, target_disadvantage
from content.pc_resolution import compared, finish_pc_action
from content.rolls import (
    EXPERIENCE_HOPE_FLOOR,
    clear_experience_utilised,
    note_experience_utilised,
    resolving_rescindable_move,
)
from dice.common import AdvantageState, combined
from dice.duality import roll_duality
from items.registry import find_consumable
from items.weapons import attack_with_holder_preparation

# A PC drinks at this much unmarked HP or less. Two is the point where the next
# solid hit is plausibly the last one.
LOW_HP_UNMARKED = 2

# `EXPERIENCE_HOPE_FLOOR` now lives in `content/rolls.py` and is imported above.
# It moved because **Help an Ally** reads the same number and is made from
# `content/`, which may not import `combat/`. The rule it states is unchanged:
# spending Hope on an Experience is the cheapest use of a big Hope pool, so the
# floor is set high enough that doing it never starves the cards that want Hope.

# Consumables the policy knows how to want, by what they clear, and by the name
# a character sheet writes them under - held canonically, so a sheet's
# capitalisation can't stop a PC drinking. Explicit rather than inferred: the
# registry maps a name to a callable, but nothing about that callable says what
# it does.
HEALING_CONSUMABLES = frozenset({canonical("Minor Healing Potion")})
STAMINA_CONSUMABLES = frozenset({canonical("Minor Stamina Potion")})

# A PC drinks a stamina potion at this many free Stress slots or fewer. Marking
# the last Stress makes them Vulnerable - Advantage on every roll against them -
# and a PC with no spare slot also can't pay for the cards that cost one, so the
# potion buys back both at once.
LOW_STRESS_SLOTS = 1

# The spotlight budget - see SIMULATION-RULES.md. Consumables sit outside it,
# and riders and damage responses don't spend from it either, since neither is
# an action the PC chose to take.
FREE_BUDGET_BEFORE_A_ROLL = 1
FREE_BUDGET_ALONE = 2


def choose_pc_target(
    state: FightState, pc: PlayerCharacter | None = None
) -> Adversary | None:
    """Which adversary the party attacks: the one with the most marked HP.

    Focus fire. It's what a party actually does, and it's the choice that
    matters most for balance - every adversary removed early is a whole
    activation the GM never gets - so modelling anything softer would flatter
    the encounter. Ties go to the one listed first, which keeps a fight
    reproducible under a fixed seed.

    **Unless something on the GM's side has taken the choice away.** The
    Weaponmaster's Goading Strike fixes a Taunted PC's target to the
    Weaponmaster, which is asked here through one generic dispatch - nothing in
    this function knows what a Taunt is, or that any such content exists. `pc` is
    optional only because callers that ask "who is the party focusing?" in
    general, rather than on one PC's behalf, have nobody to be compelled.
    """
    living = state.living_adversaries
    if not living:
        return None

    if pc is not None:
        forced = forced_party_target(pc, state)
        if forced is not None:
            return forced

    return focus_fire_target(living)


def choose_adversary_target(
    adversary: Adversary, state: FightState, *, preferred=None,
) -> PlayerCharacter | AttackObject | None:
    """Choose a legal forced target, an intact object, or an exposed PC."""
    standing = exposed_pcs(state)
    objects = state.intact_attack_objects
    return _choose_adversary_target(adversary, state, standing, objects, preferred=preferred)


def _choose_adversary_target(adversary, state, standing, objects=(), *, preferred=None):
    """Which PC an adversary swings at, following the fiction.

    Whoever hit this adversary last, failing that whoever last hit anything on
    the GM's side, failing that anyone. An adversary hitting back at the PC
    who just cut it is the ordinary way a fight reads at the table, and it
    keeps attention on whoever is actually engaging.

    Unconscious PCs are skipped at every step: per the SRD they can't be
    targeted at all.

    **So is a PC a condition has put out of reach** - Arcana's *Cloaking Blast*
    says its holder "cannot be targeted" until they next attack, which is the
    first thing on the party's side to reach this rule. Read generically through
    `visible` below, off `Condition.untargetable`; nothing here knows the
    condition's name or that any such condition exists.

    **Unless something the party did has taken the choice away.** Grace's
    Enrapture fixes an Enraptured adversary's attention on whoever cast it,
    which is asked here through one generic dispatch - the mirror of the
    Weaponmaster's Taunt reaching `choose_pc_target`. Nothing in this function
    knows what an Enrapture is, or that any such content exists. A cloaked caster
    is out of reach even of an adversary they enraptured, so the compulsion falls
    through to the memory rather than reaching through the cloak.
    """
    if not standing and not objects:
        return None

    reachable = {id(pc) for pc in standing}

    def visible(pc) -> bool:
        # By `id()`, not `in`: PlayerCharacter is a dataclass, so two PCs with
        # identical sheets compare equal and `in` would confuse them.
        return id(pc) in reachable and pc.is_conscious

    compelled = forced_adversary_target(adversary, state)
    if visible(compelled):
        return compelled

    if visible(preferred):
        return preferred

    if objects:
        return random.choice(objects)

    remembered = state.last_attacker_of.get(id(adversary))
    if visible(remembered):
        return remembered

    if visible(state.last_pc_to_attack):
        return state.last_pc_to_attack

    return standing[0]


def _shield(
    target: PlayerCharacter, state: FightState, *, attack: bool = True,
    attacker: Adversary | None = None,
) -> PlayerCharacter:
    """Let a domain card move this attack onto a different PC.

    Whether any card does, which one, and whether it's a good idea are all
    decided inside domain_cards/ - this asks once and reports the answer. It
    stays this size however many cards get written; see
    domain_cards/registry.py for why that's the rule.
    """
    interception = find_shielder(target, [
        pc for pc in state.conscious_party if not attack or not state.attack_targeting_is_blocked(pc)
    ])
    if interception is None:
        return target

    state.note(
        f"{interception.shielder.name} steps in front of {target.name} "
        f"({interception.card})"
    )
    if attack and attacker is not None:
        state.record_attack_interception(attacker, interception)
    return interception.shielder


def take_pc_turn(pc: PlayerCharacter, state: FightState) -> AttackResult | None:
    """Hold the spotlight: everything that needs no roll, then the roll itself.

    Returns the roll that closed it, or None if there was nothing left to
    attack (which only happens if the fight is already over).

    A rescind restores the state after free actions, then chooses again.
    Only the replacement's costs, consequences, and result stand.
    """
    target = choose_pc_target(state, pc)
    _use_free_actions(
        pc, state, roll_to_follow=target is not None and
        pc.can_spend_hope(action_roll_hope_cost(pc, state)),
    )
    if target is None or not pc.is_conscious:
        return None

    result = _resolve_rolled_action(pc, target, state)
    if result is not None and not result.action_effects_applied:
        for actor, _ in result.tag_team_rolls or ((pc, None),):
            state.apply_condition_effects(actor, AFTER_PC_ACTION)
    return result


def _resolve_rolled_action(pc, target, state):
    """Resolve the action that closes the spotlight, including a possible rescind."""
    offer = available_move_rescind(pc, state)
    if offer is None:
        return _make_the_roll(pc, target, state)

    restore = state.checkpoint_move()
    with resolving_rescindable_move(pc, state, offer) as move:
        result = _make_the_roll(pc, target, state)
    if (
        result is None or result.damage_roll is not None or not result.made_an_attack
        or result.tag_team_rolls
    ):
        move.publish()
        return result
    commit = move.rescind_for(result.attack_roll)
    if commit is None:
        move.publish()
        return result

    restore()
    commit()
    state.note(f"{pc.name} takes the move back, and it never happened")
    target = choose_pc_target(state, pc)
    if target is None:
        return None
    return _make_the_roll(pc, target, state)


def _use_free_actions(
    pc: PlayerCharacter, state: FightState, roll_to_follow: bool
) -> None:
    """Everything a PC does that needs no roll, capped by the spotlight budget.

    Nothing here can pass the spotlight - only a roll does that - so without a
    cap a PC would fire every free ability they could afford, every spotlight.
    The budget standing in for a player who doesn't hog the spotlight is in
    SIMULATION-RULES.md: consumables are free, then either two no-roll actions,
    or one alongside the roll that ends the spotlight.
    """
    # Consumables are outside the budget, so wanting both doesn't cost an action.
    if _should_heal(pc):
        _drink(pc, state, HEALING_CONSUMABLES, "HP")
    if _should_clear_stress(pc):
        _drink(pc, state, STAMINA_CONSUMABLES, "Stress")

    budget = FREE_BUDGET_BEFORE_A_ROLL if roll_to_follow else FREE_BUDGET_ALONE
    used = use_free_abilities(pc, state, budget)
    for name in used:
        state.note(f"{pc.name} uses {name}")

    # And no-roll things **another PC handed this one** - a Rally Die the Bard gave
    # out, which the card says its holder spends. The holder-scoped call above can
    # never reach those: dispatch scans the acting PC's own sheet, and a Rally Die
    # is not on it. Offered from what is left of the same budget, so cashing one
    # costs the spotlight slot a card of the PC's own would have. Asked
    # generically; nothing here knows what any of it is.
    for name in use_ally_free_abilities(pc, state, budget - len(used)):
        state.note(f"{pc.name} uses {name}")


def _should_heal(pc: PlayerCharacter) -> bool:
    return pc.hp_unmarked <= LOW_HP_UNMARKED and bool(
        _find_item(pc, HEALING_CONSUMABLES)
    )


def _should_clear_stress(pc: PlayerCharacter) -> bool:
    """Whether to drink something that clears Stress.

    SIMULATION RULE - policy. Held until the PC is nearly out of Stress rather
    than drunk on the first mark, because Stress is only worth clearing once
    there's a cost to being out of it - going Vulnerable, or being unable to pay
    for a card. Drinking early would waste a 1d4 on slots that weren't scarce.
    """
    free_slots = pc.stress_max - pc.stress_marked
    return free_slots <= LOW_STRESS_SLOTS and bool(_find_item(pc, STAMINA_CONSUMABLES))


def _find_item(pc: PlayerCharacter, names: frozenset[str]) -> dict | None:
    """The first consumable of any of `names` the PC still has one of, if any."""
    for entry in pc.consumables:
        if canonical(entry["name"]) in names and entry.get("quantity", 0) > 0:
            return entry
    return None


def _drink(
    pc: PlayerCharacter, state: FightState, names: frozenset[str], clears: str
) -> None:
    """Use one consumable from `names`. `clears` is only for the play-by-play."""
    entry = _find_item(pc, names)
    if entry is None:
        return
    entry["quantity"] -= 1
    cleared = find_consumable(entry["name"])(pc)
    state.note(f"{pc.name} drinks a {entry['name']}, clearing {cleared} {clears}")


def _experience_bonus(pc: PlayerCharacter, state: FightState) -> int:
    """Spend 1 Hope on the PC's best Experience, if Hope is plentiful.

    Returns the bonus to add to the attack roll, or 0 if none was spent. Which
    Experience applies is a fiction call a simulator can't make, so this
    assumes one always does - an optimistic assumption, and the reason the Hope
    floor is set high rather than spending down to the last point.
    """
    if pc.hope_marked < EXPERIENCE_HOPE_FLOOR or not pc.experiences:
        return 0
    bonus = max(experience["modifier"] for experience in pc.experiences)
    pc.spend_hope(1)
    # Recorded generically, for content that triggers on a roll having utilised
    # an Experience. Nothing here knows which content that is.
    note_experience_utilised(pc, state)
    state.note(f"{pc.name} spends a Hope on an Experience (+{bonus})")
    return bonus


def _search_for_hidden(pc: PlayerCharacter, state: FightState) -> AttackResult | None:
    """Spend this PC's action roll hunting something that has gone to ground.

    SIMULATION RULE - policy, ruled. A condition may print a roll somebody *else*
    can make to end it - the Sylvan Soldier's Blend In lifts when "a PC succeeds
    on an Instinct Roll (14) to find them" - and the ruling is that the party
    spends **one action roll** on it. Not one per PC and not one per spotlight:
    the attempt is made once, and if it fails the party lives with the
    Disadvantage until the condition runs out on its own terms.

    That "once" is enforced by taking the `found_by` off the condition after the
    attempt rather than by a token, which means a *fresh* application brings a
    fresh attempt - a Soldier who hides again is hunted again. `Condition` is
    frozen, so the spent condition is replaced with a copy that offers no roll.

    Taken **before** the shuffled options rather than among them, deliberately.
    Everything else a PC could do that spotlight is chosen at random among the
    viable, which is the standing default; this one is a decision the user made,
    so it happens rather than coming up about half the time.

    It is a real action roll - Duality Dice plus the trait, offered to the
    party's reroll content, and its Hope or Fear outcome spent by the loop
    exactly as a missed attack's would be. So the search costs the party the
    spotlight when it comes up with Fear, which is most of what makes it a cost.

    What it does *not* get is an Experience or a damage roll: there is nothing to
    hit. Returns None when there is nobody to look for, so the caller falls
    through to the ordinary options.
    """
    for adversary in state.living_adversaries:
        condition = state.searchable_condition(adversary)
        if condition is None:
            continue

        if not commit_action_roll(pc, state):
            return None
        trait, difficulty = condition.found_by
        # An ally can spend a Hope to help with this the same as with any other
        # action roll - the search is a real one, which is the whole reason it
        # costs the party the spotlight when it comes up with Fear.
        help_offered = help_with_roll(pc, state)
        hope_die = hope_die_choice_for(pc, state)
        advantage = combined(
            action_disadvantage(pc, trait, state),
            target_disadvantage(adversary, state),
        )

        def roll():
            return roll_duality(
                modifier=pc.traits.get(trait, 0) + help_offered.bonus,
                difficulty=difficulty,
                advantage_state=advantage,
                hope_die=hope_die,
                help_dice=help_offered.dice,
                trait=trait,
            )

        made = remake_action_roll(pc, roll(), roll, state)
        if made.is_success:
            state.clear_condition(adversary, condition.name)
            state.note(
                f"{pc.name} finds {adversary.name}, who is no longer "
                f"{condition.name} ({made})"
            )
        else:
            # Spent either way: the attempt is what the ruling allows one of.
            state.apply_condition(adversary, replace(condition, found_by=None))
            state.note(f"{pc.name} searches for {adversary.name} in vain ({made})")
        made = compared(
            made, (adversary,), (adversary,) if made.is_success else (), attack=False,
        )
        return finish_pc_action(
            pc, adversary, AttackResult(attack_roll=made, damage_roll=None), state,
        )
    return None


def _make_the_roll(
    pc: PlayerCharacter, target: Adversary, state: FightState,
) -> AttackResult | None:
    """The one roll that can pass the spotlight, with its aftermath applied.

    A weapon attack is not privileged here - it's the fallback. Content that
    makes an action roll of its own gets first refusal, and declines by
    returning None. Nothing in this function knows what any of that content is.
    """
    # A new roll, so whatever the last one utilised is forgotten. Set before the
    # options are offered because it's the option that chooses to pay for an
    # Experience, and only the one that takes the roll ever does.
    clear_experience_utilised(pc, state)
    if not pc.can_spend_hope(action_roll_hope_cost(pc, state)):
        state.unaffordable_pc_spotlights += 1
        return None

    # Conditions that charge their holder for making an action roll get paid
    # first - the Giant Scorpion's Poison is "roll a d6 before you make an action
    # roll". Announced generically; nothing here knows which conditions those
    # are, or that any exist.
    state.apply_condition_effects(pc, BEFORE_AN_ACTION_ROLL)
    with reserve_action_roll(pc, state) as allowed:
        if not allowed:
            state.unaffordable_pc_spotlights += 1
            return None
        return _choose_rolled_action(pc, target, state)


def _choose_rolled_action(pc, target, state):
    # Something on the field may have gone to ground, and the ruling is that the
    # party spends one action roll looking for it. Asked before the options are
    # offered rather than shuffled in among them, because this is a decision
    # rather than the random-among-viable default. See `_search_for_hidden`.
    searching = _search_for_hidden(pc, state)
    if searching is not None:
        return searching

    def swing_the_weapon(attacker, at, fight):
        """The weapon as one option among the rest. It never declines.

        The Experience is only paid for here, once the weapon is definitely
        taking the roll - content that makes its own roll doesn't receive the
        bonus, so spending the Hope before choosing would burn it for nothing.
        """
        return attack_with_holder_preparation(
            attacker,
            attacker.equipped_primary_weapon,
            at,
            fight=fight,
            bonus=_experience_bonus(attacker, fight),
        )

    # The weapon is shuffled in among the cards rather than being a fallback:
    # a loadout is unordered, and swinging is a real choice, not a last resort.
    #
    # A combatant carrying no weapon simply isn't offered one. Every sheet in
    # characters/ names a primary weapon, so this changes nothing for a PC; what
    # it makes possible is a party member who is not one, which the Book of
    # Exota's construct is. Without the guard `find_weapon("")` would raise about
    # half the time, on the spotlights where the shuffle happened to reach the
    # swing first.
    #
    # **Nor is a PC whose weapon a condition has taken away** - the Waxwork
    # Creation's *Splutch!* leaves a sword stuck in the wax. Read generically off
    # `Condition.prevents_weapon_attack` through `cannot_swing`; nothing here knows
    # the condition's name or that any such condition exists. It is deliberately
    # narrower than `cannot_act`, which is read a step earlier and skips the PC's
    # spotlight altogether: this one leaves the turn intact and takes only the
    # swing, so the PC still plays their cards.
    options = action_options(pc)
    if pc.primary_weapon and not state.cannot_swing(pc):
        options = options + [swing_the_weapon]
    if (
        pc.hope_marked >= INITIATION_COST and len(state.conscious_party) > 1
        and state.can_use_once_per_session(pc, TAG_TEAM)
        and id(pc) not in state.temporary_allies
    ):
        options.append(lambda actor, target, fight: try_tag_team(
            actor, target, fight, _experience_bonus,
        ))
    random.shuffle(options)

    # Ordinary targeting memory, not attribution of damage or defeat.
    state.last_attacker_of[id(target)] = pc
    state.last_pc_to_attack = pc

    result = None
    for option in options:
        result = option(pc, target, state)
        if result is not None:
            break

    if result is None:
        # Only reachable for a combatant carrying no weapon whose every option
        # declined - the swing never declines, so a PC can never get here. None
        # is what the caller already understands as "this spotlight resolved into
        # nothing", and the combatant is marked as having acted either way, so
        # the pass moves on rather than coming back to them.
        return None

    if result.tag_team_rolls:
        return result
    result = finish_pc_action(pc, target, result, state)
    if result.damage_roll is not None:
        recipient = getattr(result.attack_roll, "hit_recipient", None)
        target = recipient(target) if recipient is not None else target
        apply_on_hit(pc, target, result, state)
        # And content another PC put *on* this one, which the holder-scoped call
        # above can't reach - the Book of Sitil's Parallela hangs on an ally and
        # resolves when they land a hit. Asked party-wide; nothing here knows
        # what any of it is, or that any of it exists.
        apply_ally_on_hit(pc, target, result, state)

    if result.damage_roll is None:
        state.note(f"{pc.name} misses {target.name} ({result.attack_roll})")
    else:
        state.note(
            f"{pc.name} hits {target.name} for {result.damage_roll.total} "
            f"({target.hp_marked}/{target.hp_max} HP marked)"
        )
        if target.is_defeated:
            state.note(f"{target.name} is defeated")
    return result


def adversary_attack_advantage(
    adversary: Adversary, target: PlayerCharacter | AttackObject, state: FightState,
    *, shared_grant: AdvantageState | None = None, extra: AdvantageState = AdvantageState.NONE,
) -> AdvantageState:
    """The state an adversary's attack on `target` is rolled in.

    The opening sources are folded together rather than any one winning outright. A
    Vulnerable PC hands every roll against them Advantage per the SRD - unless
    something they carry turns the condition off, which is asked generically
    rather than by name. On top of that, content the
    *attacker* carries can grant its own (the Jagged Knife Shadow's Cloaked), and
    so can content belonging to a **third** adversary that has the target
    surrounded (the Shambling Zombie's Too Many to Handle) - which is the exact
    counterpart of the hobble `items/weapons.py` folds in on the party's side.

    The **party** can also hobble this attack, the mirror of that
    same counterpart pointed back across the table: Valor's *Goad Them On* makes a
    goaded adversary swing at the taunter with disadvantage. Asked generically;
    nothing here knows what any of it is. The attack itself then combines this
    state with each recipient's concealment.

    One function because two callers have to agree. The standard attack rolls in
    whatever this returns, and a feature that needs to know whether the attack
    *had* Advantage reads it off the roll rather than working it out again -
    asking twice would consume Cloaked's token twice.
    """
    if isinstance(target, AttackObject):
        # Some grants also consume or record an attack, even without a d20.
        granted_attack_advantage(adversary, target, state)
        return AdvantageState.NONE
    vulnerable = state.is_vulnerable(target) and not is_immune_to(
        target, VULNERABLE, state
    )
    return combined(
        AdvantageState.ADVANTAGE if vulnerable else AdvantageState.NONE,
        # Content a third adversary carries, keyed on where the target is
        # standing rather than on who is swinging. Asked generically.
        AdvantageState.ADVANTAGE
        if attacks_on_are_aided(target, state)
        else AdvantageState.NONE,
        # Concealment is applied per recipient by the attack itself, including
        # when this policy supplies the base state of a shared area attack.
        granted_attack_advantage(adversary, target, state) if shared_grant is None else shared_grant,
        # And party content hobbling this adversary's swing - Goad Them On.
        AdvantageState.DISADVANTAGE
        if adversary_attack_is_hobbled(adversary, target, state)
        else AdvantageState.NONE,
        extra,
    )


def standard_attack(attacker, target, fight, *, advantage=AdvantageState.NONE, critical_minimum=20):
    """Resolve the printed attack, including any pre-roll target expansion."""
    band = standard_attack_area(attacker, fight)
    caught = (
        adversary_area_targets(band, fight, target, include_cloaked=False)
        if band is not None else [target]
    )
    original_count = len(caught)
    caught = expanded_standard_attack_targets(attacker, caught, fight)
    bonuses = standard_attack_target_modifiers(attacker, caught, fight)
    if band is not None or len(caught) > 1:
        compare_at = (
            next((pc for pc in caught if not isinstance(pc, AttackObject)), target)
            if isinstance(target, AttackObject) else target
        )
        expanded = len(caught) > original_count
        per_target = {}
        if expanded:
            grant = granted_attack_advantage(attacker, compare_at, fight)
            per_target = {
                id(pc): adversary_attack_advantage(attacker, pc, fight, shared_grant=grant, extra=advantage)
                for pc in caught if not isinstance(pc, AttackObject)
            }
        base = (
            AdvantageState.NONE if expanded
            else adversary_attack_advantage(attacker, compare_at, fight, extra=advantage)
        )
        result, _ = attacker.area_attack(
            caught, base, fight, defer_miss_reactions=True, target_bonuses=bonuses,
            target_advantages=per_target, intercepted_target=target if band is None else None,
            critical_minimum=critical_minimum, standard=True,
        )
        return result
    return attacker.attack(
        target, adversary_attack_advantage(attacker, target, fight, extra=advantage),
        fight, attack_modifier=attacker.attack_modifier + bonuses.get(id(target), 0),
        standard=True, critical_minimum=critical_minimum,
    )


def take_adversary_turn(adversary: Adversary, state: FightState) -> AttackResult | None:
    """Spotlight one adversary: choose a legal target and resolve an action.

    A Vulnerable PC (all Stress marked) is attacked with Advantage, per the
    SRD's condition - unless something the PC carries turns the condition off,
    which is asked generically rather than by name.

    An activation resolves into one Action feature or the standard attack.
    Against an object, prefer the best damage preview; against a PC, choose at
    random among willing options as usual. What makes a feature
    willing is its own business: several consult the Stress-desperation rule
    (`Adversary.will_spend_stress`) and decline while the adversary is healthy.

    The fight is handed to the attack so it reaches the target's damage
    responses: whether one applies can depend on state that only exists for the
    length of this fight.
    """
    # Content that fires on the spotlight arriving rather than on anything the
    # adversary chooses - the Glass Snake's Spitter Die rolls itself every time
    # the Snake is up. Asked first, so it happens whatever the adversary then
    # does, and it neither competes for the action nor consumes it.
    apply_on_spotlight(adversary, state)

    # Content that spends the activation on nothing at all - the Green Ooze's
    # Slow, which prepares on one spotlight and acts on the next. Asked after the
    # riders above, because the SRD's trigger for those is being *in* the
    # spotlight and the Ooze is: it simply can't act once it is there. The Fear
    # the activation cost has already been charged by the GM turn, which is the
    # whole weight of the feature.
    if skips_spotlight(adversary, state):
        return None

    # And a condition that stops them acting at all - Stunned, which Grace's
    # Hypnotic Shimmer applies. Asked after the spotlight riders above for the
    # same reason `skips_spotlight` is: the trigger for those is being *in* the
    # spotlight, and a Stunned adversary is. It simply can't do anything once it
    # is there, and the Fear the activation cost has already been charged.
    #
    # Read generically off `Condition.prevents_action`; nothing here knows the
    # condition's name, or that any such condition exists.
    if state.cannot_act(adversary):
        state.note(f"{adversary.name} cannot act, and the spotlight is spent")
        return None

    attack_target = choose_adversary_target(adversary, state)
    if attack_target is None:
        return None

    with state.track_attack_interception():
        result, target = _resolve_adversary_action(adversary, attack_target, state)

    return _finish_adversary_action(adversary, target, result, state)


def _resolve_adversary_action(
    adversary: Adversary, attack_target: PlayerCharacter | AttackObject, state: FightState,
) -> tuple[AttackResult, PlayerCharacter | AttackObject | None]:
    """Choose and resolve the action while its target substitution is in scope."""
    objects_present = bool(state.intact_attack_objects)
    if not objects_present and not isinstance(attack_target, AttackObject):
        attack_target = _shield(attack_target, state, attacker=adversary)

    attack_redirected = not objects_present
    effect_target = None

    def aim_attack():
        nonlocal attack_target, attack_redirected
        if not attack_redirected and not isinstance(attack_target, AttackObject):
            attack_target = _shield(attack_target, state, attacker=adversary)
            attack_redirected = True
        return attack_target

    def aim_effect():
        nonlocal effect_target
        if effect_target is None:
            pc = _choose_adversary_target(adversary, state, targetable_pcs(state))
            if pc is not None:
                effect_target = _shield(pc, state, attack=False)
        return effect_target

    if isinstance(attack_target, AttackObject):
        return _resolve_object_attack(adversary, attack_target, state, standard_attack), attack_target

    # An SRD "Action" feature is what the adversary does *instead of* its
    # standard attack, so the two are offered together and exactly one resolves -
    # the same shape as a PC choosing between a domain card and their weapon, and
    # shuffled for the same reason: the order a stat block lists its features in
    # carries no meaning and must not decide which one gets used.
    options = action_options(adversary) + [standard_attack]
    random.shuffle(options)

    result = None
    for option in options:
        kind = "object_allowed" if option is standard_attack else attack_target_kind(option)
        if kind == "mixed" and objects_present:
            result = option(adversary, None, state, aim_attack=aim_attack, aim_effect=aim_effect)
            target = (
                attack_target if result is not None and result.area_misses is not None
                else effect_target
            )
        else:
            target = aim_attack() if kind is not None or not objects_present else aim_effect()
            if target is None:
                continue
            result = option(adversary, target, state)
        if result is not None:
            return result, target


def _resolve_object_attack(adversary, target, state, standard_attack) -> AttackResult:
    standard = adversary.preview_attack(
        target, state, checks_advantage=True, area=standard_attack_area(adversary, state),
    )
    ranked = [(standard.priority, standard_attack)]
    for option in action_options(adversary, shuffled=False):
        preview = preview_object_attack(option, adversary, target, state)
        if preview is not None:
            ranked.append((preview.priority, option))
    ranked.sort(key=lambda candidate: candidate[0])
    for _, group in groupby(ranked, key=lambda candidate: candidate[0]):
        tied = [option for _, option in group]
        while tied:
            option = random.choice(tied) if len(tied) > 1 else tied[0]
            result = option(adversary, target, state)
            if result is not None:
                return result
            tied.remove(option)  # A resolution-time check can still decline.
    raise AssertionError("The standard attack cannot decline")


def _finish_adversary_action(
    adversary: Adversary, target: PlayerCharacter | AttackObject | None,
    result: AttackResult, state: FightState,
) -> AttackResult:
    """Report the action and offer its reactions after the substitution expires."""
    incoming = result.incoming_attack
    if incoming is not None and result.area_misses is None and len(incoming.targets) == 1:
        # A feature can select a target after the spotlight's initial choice.
        target = incoming.targets[0]
    finish_adversary_attack(adversary, target, result, state)

    if incoming is not None:
        for announced in incoming.targets:
            if not isinstance(announced, AttackObject):
                apply_on_targeted(announced, incoming.attacker, result.attack_roll, state)
    elif result.made_an_attack and target is not None and not isinstance(target, AttackObject):
        apply_on_targeted(target, adversary, result.attack_roll, state)

    if result.interrupted or not result.made_an_attack or result.area_misses is not None:
        pass  # the feature or area attack narrated itself
    elif not result.hit:
        state.note(f"{adversary.name} misses {target.name} ({result.attack_roll})")
    elif result.damage_roll is not None:
        state.note(
            f"{adversary.name} hits {target.name} for {result.damage_roll.total} "
            f"({target.hp_marked}/{target.hp_max} HP marked)"
        )
        if not isinstance(target, AttackObject) and not target.is_conscious:
            state.note(f"{target.name} avoids death and drops unconscious")
    return result

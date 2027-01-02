"""Swinging a weapon - the one attack shape every weapon shares.

A weapon used to be a callable per weapon, with its stats baked into the
arguments it passed. It isn't any more: a weapon's numbers are a record in a JSON
catalogue (see catalogue.py) and everything it does beyond those numbers is a
named feature in features/weapons.py. What's left here is the shape itself, which
is the same for all of them - roll the weapon's trait against the target's
Difficulty, and on a hit roll Proficiency dice of the weapon's size.

That change is what makes the 61st weapon free. Under the old arrangement,
Reliable was `attack_bonus=1` and Massive was `discards_lowest=True` - parameters
on shared machinery that existed because of two specific named features, which is
exactly the coupling the content registry exists to prevent. Now this module
knows no weapon and no feature by name; it calls dispatch, twice, and the
features answer for themselves.

## Why a weapon's features are scoped and a holder's are not

Content a character *carries* applies to everything they do, so dispatch scans
`named_features` and this module needn't think about it. A weapon's feature is
different: Reliable is "+1 to attack rolls" **with that weapon**, and letting it
sum holder-wide would silently add it to a Grimoire spell. So the weapon's own
feature names are passed explicitly, and every attack consults both scopes.

Range is recorded on the record and otherwise unused - nothing in the simulator
tracks distance. See SIMULATION-RULES.md.
"""

from dataclasses import replace
from typing import Protocol

from combat.results import AttackResult
from content import (
    DamagePool,
    adjust_damage_pool,
    dealt_damage_floor,
    dealt_damage_scaling,
    dealt_damage_type,
    denies_critical_bonus,
    hope_die_choice_for,
    remake_action_roll,
    total_ally_roll_bonus,
    total_damage_bonus,
    total_extra_damage,
    total_live_difficulty_bonus,
    total_roll_bonus,
)
from content.action_cost import commit_action_roll
from content.damage_types import rolled_damage_type
from content.help import help_with_roll
from content.offense import DamageOffer, play_attack
from content.pc_resolution import (
    begin_attack, check_attack_targets, compared, deflected_attack, redirect_landed_hits,
)
from content.rolls import rescinds_weapon_miss
from content.registry import total_instance_dice
from content.pc_attacks import finish_damage_dice
from content.spellcast import action_disadvantage
from content.registry import (
    DamageTrigger,
    ally_granted_attack_advantage,
    apply_attack_failed,
    apply_before_attacked,
    apply_on_attacked,
    apply_attack_missed,
    damage_proficiency_bonus,
    granted_action_roll_advantage,
    granted_attack_advantage,
    party_attack_is_hobbled,
    reroll_damage_dice,
    total_weapon_hit_bonus,
    weapon_hit_counters,
)
from dice.common import AdvantageState, combined
from dice.damage import DiceGroup, roll_damage
from dice.duality import DualityRollResult, roll_duality
from items.catalogue import Weapon


class Attacker(Protocol):
    """The slice of a PC a weapon touches.

    A Protocol rather than importing PlayerCharacter: characters/ resolves its
    gear through items/, and the import can't run both ways.
    """

    traits: dict[str, int]
    proficiency: int
    named_features: list[str]


class Target(Protocol):
    """Anything a PC's weapon can attack - an adversary."""

    difficulty: int

    # Scanned for content that punishes being hit, which belongs to whoever was
    # attacked rather than to whoever swung.
    named_features: list[str]

    # Read by nothing here, but a target can carry conditions that change the
    # roll made against it - being Hidden gives it Disadvantage.
    name: str

    def take_damage(
        self, amount: int, fight=None, direct: bool = False, damage_type=None
    ) -> int: ...


_LANDED_BONUS_TRIGGERS = (DamageTrigger.SUCCESS, DamageTrigger.WEAPON_HIT)


def _base_weapon_pool(weapon, dice_count):
    return DamagePool(
        dice_groups=[DiceGroup(count=dice_count, sides=weapon.damage_die)],
        modifier=weapon.damage_modifier,
    )


def prepare_weapon_damage_pool(
    attacker: Attacker,
    weapon: Weapon,
    fight=None,
    *,
    dice_count: int,
    attack_roll: DualityRollResult | None = None,
    hits=(),
    tag_team=False,
) -> DamagePool:
    """Build the weapon pool before rolling or adding separate damage dice.

    The caller chooses the starting dice count and passes a successful attack
    roll if there is one. Holder hooks go first so a bonus Proficiency die,
    like Voice of Reason's, is already part of the weapon pool when Massive
    or Powerful determines the discard.
    """
    pool = _base_weapon_pool(
        weapon, dice_count + damage_proficiency_bonus(attacker, fight, hits=hits, legacy=tag_team),
    )
    pool = adjust_damage_pool(attacker, weapon, pool, fight, roll=attack_roll)
    if hits and attack_roll is not None:
        pool = pool._replace(modifier=pool.modifier + total_weapon_hit_bonus(attacker, weapon))
    return adjust_damage_pool(
        attacker, weapon, pool, fight, names=weapon.named_features, roll=attack_roll
    )


def attack_with_holder_preparation(
    attacker: Attacker,
    weapon: Weapon,
    target: Target,
    advantage_state: AdvantageState = AdvantageState.NONE,
    *,
    fight,
    bonus: int = 0,
) -> AttackResult | None:
    """Make a weapon attack with holder-wide roll, damage, and Hope Die hooks.

    Add the caller's flat `bonus` (such as an Experience) on top of the holder's
    roll bonus. Pre-attack hooks commit their costs even on a miss. Hit-only
    bonuses wait until the target's deflection opportunity has resolved.
    """
    return play_attack(staged_weapon_attack(
        attacker, weapon, target, advantage_state, fight=fight, bonus=bonus,
    ), fight, source=attacker, target=target)


def staged_weapon_attack(
    attacker, weapon, target, advantage_state=AdvantageState.NONE, *,
    fight, bonus=0, tag_team=False,
):
    if not commit_action_roll(attacker, fight):
        return iter(())
    bonus += total_roll_bonus(attacker, target, fight, trait=weapon.trait)
    damage_bonus = total_damage_bonus(
        attacker, target, fight, exclude_triggers=() if tag_team else _LANDED_BONUS_TRIGGERS,
    )
    hope_die = hope_die_choice_for(attacker, fight)
    return _weapon_attack(
        attacker,
        weapon,
        target,
        advantage_state,
        bonus=bonus,
        damage_bonus=damage_bonus,
        hope_die=hope_die,
        fight=fight,
        tag_team=tag_team,
        add_success_bonus=not tag_team,
    )


def attack_with(
    attacker: Attacker,
    weapon: Weapon,
    target: Target,
    advantage_state: AdvantageState = AdvantageState.NONE,
    bonus: int = 0,
    damage_bonus: int = 0,
    hope_die: int = 12,
    fight=None,
) -> AttackResult | None:
    """Attack `target` with `weapon`, rolling and applying damage on a hit.

    `bonus` and `damage_bonus` are flat additions supplied by the caller, as is
    the size of the `hope_die`. This entry point does not consult the holder-wide
    hooks for those inputs; use `attack_with_holder_preparation` to opt in.

    `damage_bonus` is added before the target's thresholds are consulted, so it
    can change how many HP a hit marks and not just the number printed. So is
    everything the two dispatch calls below contribute, for the same reason.
    """
    if not commit_action_roll(attacker, fight):
        return None
    return play_attack(_weapon_attack(
        attacker, weapon, target, advantage_state, bonus, damage_bonus, hope_die, fight,
    ), fight)


def _weapon_miss(attacker, target, attack_roll, fight, *, tag_team=False):
    if not tag_team and not rescinds_weapon_miss(attacker, attack_roll, fight):
        apply_attack_failed(attacker, target, attack_roll, fight)
        apply_attack_missed(target, attacker, attack_roll, fight)
    return AttackResult(attack_roll=attack_roll, damage_roll=None)


def _weapon_attack(
    attacker, weapon, target, advantage_state, bonus, damage_bonus, hope_die,
    fight, *, tag_team=False, add_success_bonus=False,
):
    # Content the *target* carries that interrupts an attack before it is rolled -
    # the Harrier's Fall Back, which counterattacks the moment somebody closes to
    # Melee. Fired first, because "before the attack roll" is the trigger, and it
    # cannot stop what follows: the swing happens either way. Nothing here knows
    # what any of it is.
    if not tag_team:
        begin_attack(attacker, (target,), fight, weapon=weapon)
        apply_before_attacked(target, attacker, weapon, fight)

    # Content the *attacker* carries that grants Advantage on the swing they're
    # making - the Blade card Reckless, which marks a Stress for it. The GM side
    # has asked this of its own standard attack since Cloaked was written; a PC's
    # standard attack is this function, so it asks here. Folded rather than
    # overwriting, so a Reckless PC swinging at something Hidden comes out even.
    #
    # Being asked is the commitment, which is why it is asked once per swing and
    # not per reroll: content here spends its Stress on being consulted.
    advantage_state = combined(
        advantage_state, granted_attack_advantage(attacker, target, fight)
    )

    # And content that grants Advantage on *any* action roll rather than on a
    # standard attack - the Valor card Inevitable, which hands the next roll
    # after a failure an advantage die. A separate hook because a swing is only
    # one of the shapes an action roll takes; see `action_roll_advantage`. Asked
    # here for the same reason its neighbour is, and folded rather than
    # overwriting, so two sources land where the SRD puts them.
    advantage_state = combined(
        advantage_state, granted_action_roll_advantage(attacker, target, fight)
    )

    # And content **another PC** carries that aids this one's swing - the Blade
    # card Battle Cry, whose rousing call hands the whole party advantage until
    # somebody fails with Fear. The party-wide twin of the holder-scoped hook
    # above, and it has to be a separate one for the reason Parallela needed
    # `ally_on_hit`: a card scoped to its own holder can never reach an ally.
    # Folded rather than overwriting, like everything else here.
    advantage_state = combined(
        advantage_state, ally_granted_attack_advantage(attacker, target, fight)
    )

    # A condition can hobble the trait this weapon rolls - the Archer Guard's
    # Hobbling Shot leaves its target with disadvantage on Agility Rolls. Folded
    # in rather than overwriting, so a PC attacking with Advantage and hobbled at
    # once ends up where the SRD puts them: the two cancel.
    advantage_state = combined(advantage_state, action_disadvantage(attacker, weapon.trait, fight))

    # And a condition on the *target* can hobble the roll too: every roll against
    # a Hidden combatant has Disadvantage. The mirror of the Vulnerable check the
    # GM side already makes in `combat/policy.py`, and folded in the same way, so
    # a PC with Advantage swinging at something Hidden comes out even.
    if fight is not None and fight.is_hidden(target):
        advantage_state = combined(advantage_state, AdvantageState.DISADVANTAGE)

    # And content belonging to a *third* adversary can hobble it, keyed on which
    # target was chosen - the Swarm of Rats' In Your Face. Asked generically;
    # nothing here knows what any of it is.
    if party_attack_is_hobbled(attacker, target, weapon, fight):
        advantage_state = combined(advantage_state, AdvantageState.DISADVANTAGE)

    # Worked out once, before the roll, and *outside* the closure below: asking
    # content for a roll bonus is the commitment, so several of them spend Hope
    # or mark Stress on being asked. A reroll re-makes the dice, not the
    # decisions that fed them - evaluating this twice would charge for it twice.
    # An ally spending a Hope to help, which is a party move rather than anything
    # the attacker carries - see `content/help.py`. Asked here, outside the
    # closure, for the reason the modifier is worked out here: being asked is the
    # commitment, and the helper's Hope is spent on being consulted.
    help_offered = help_with_roll(attacker, None if tag_team else fight)

    modifier = (
        # Indexed, not `.get(..., 0)`: the catalogue already validated the
        # trait against the six real ones and sheets lowercase their trait
        # keys, so a miss here is a broken sheet and should say so rather
        # than quietly rolling a flat zero.
        attacker.traits[weapon.trait]
        + bonus
        # The weapon's trait goes through to content as well as into the roll, so
        # a card keyed on the trait being rolled - Sage's Sage-Touched - sees the
        # same string the dice were thrown on.
        + total_roll_bonus(
            attacker,
            target,
            fight,
            names=weapon.named_features,
            trait=weapon.trait,
        )
        # Content the *helper* carries - the Bone card Tactician lends one of its
        # own Experiences. A flat add, so it folds in here rather than into the
        # help pool, which resolves to its single best die.
        + help_offered.bonus
        # And a flat bonus **another PC's** content puts on this swing - Sage's
        # Forest Sprites, whose sprites hand an ally +3 and then vanish. The flat
        # twin of the party-wide advantage hook above; see `ally_roll_bonus`.
        # Outside the closure with everything else, since being asked is the
        # commitment and a reroll must not spend a sprite twice.
        + total_ally_roll_bonus(attacker, target, fight, weapon.trait)
    )

    # Content the *target* carries that raises its Difficulty for the length of a
    # fight rather than from its stat block - the Mechanorb's Hive Mind, which is
    # worth +1 for every other Mechanorb still standing nearby. The mirror of the
    # Evasion bonus `Adversary.attack` already asks for on the other side of the
    # table, and it has to be asked here rather than resolved at spawn because the
    # number moves as the field thins; see `live_difficulty_bonus`. Worked out
    # once and outside the closure below, with the modifier, so a forced reroll
    # never charges content for being asked twice.
    difficulty = target.difficulty + total_live_difficulty_bonus(
        target, attacker, fight
    )

    def roll():
        rolled = roll_duality(
            modifier=modifier,
            difficulty=difficulty,
            advantage_state=advantage_state,
            hope_die=hope_die,
            help_dice=help_offered.dice,
            trait=weapon.trait,
        )
        if not tag_team and rolled.is_success is False:
            return replace(rolled, missed_targets=(id(target),))
        return rolled

    # Content that can re-make a resolved roll gets its say before anything
    # reads the result, so a reroll is indistinguishable from having rolled that
    # way first. It re-makes the roll through the same closure, on identical
    # terms.
    attack_roll = yield remake_action_roll(attacker, roll(), roll, fight)
    if not tag_team:
        hits = (target,) if attack_roll.is_success else ()
        if not check_attack_targets(
            attacker, (target,), hits, fight, checked=attack_roll.decoy_checks,
        ) and hits:
            attack_roll = deflected_attack(attack_roll, target)
        attack_roll = redirect_landed_hits(
            compared(attack_roll, (target,), (), attack=True),
            (target,) if attack_roll.is_success else (), fight,
        )

    if not attack_roll.is_success:
        # Content the *attacker* carries that answers their own swing coming up
        # short - the Blade card Glancing Blow, which marks a Stress to land
        # something anyway. The mirror of `attack_missed`, which belongs to
        # whoever was swung at and is asked from the GM turn; this is the one
        # place a PC's attack is known to have failed with the target still in
        # hand. Nothing here knows what any of it is.
        # And content the **target** carries that answers an attack failing
        # against them - the Darkweave Queen's Terrifying, which banks a Fear
        # every time a PC comes up short. This is `attack_missed`'s second call
        # site: the hook has always meant "the target's own content answers an
        # attack that failed", and until now only the GM turn announced it, so it
        # could only ever hear about an adversary missing a PC. Both sides of the
        # table trigger it now, exactly as `on_hit` already fires from here and
        # from the GM turn. Dispatch scans the target's own features, so a PC's
        # Redirect and an adversary's Terrifying each fire only on their own side.
        return _weapon_miss(attacker, target, attack_roll, fight, tag_team=tag_team)

    target = attack_roll.hit_recipient(target)

    # A counter must see what the shot carries before any effects of a Hit.
    # If the shot gets through, reuse its already-rolled weapon dice and only
    # then apply the landed-hit bonuses.
    first_group_faces = ()
    if not tag_team:
        base_damage = None
        for counter in weapon_hit_counters(target, attacker, weapon, fight):
            if base_damage is None:
                base_pool = _base_weapon_pool(weapon, attacker.proficiency)
                base_damage = roll_damage(
                    base_pool.dice_groups, damage_bonus + base_pool.modifier, attack_roll.is_critical,
                )
                base_damage = reroll_damage_dice(attacker, base_damage, fight)
                first_group_faces = tuple(base_damage.die_results[0])
            if base_damage.total <= 0:
                break
            if counter(base_damage.total):
                return _weapon_miss(attacker, target, deflected_attack(attack_roll, target), fight)

    if add_success_bonus:
        damage_bonus += sum(
            total_damage_bonus(attacker, target, fight, trigger=trigger)
            for trigger in _LANDED_BONUS_TRIGGERS
        )
    pool = prepare_weapon_damage_pool(
        attacker, weapon, fight, dice_count=attacker.proficiency, attack_roll=attack_roll,
        hits=(target,), tag_team=tag_team,
    )

    # Then content the *character* carries that adds dice conditional on how the
    # attack came out. These join the same roll so they're counted once against
    # the target's thresholds - and they sit outside the weapon's discard, since
    # a Greatstaff's Powerful has no business throwing away a Wizard's die.
    dice_groups = list(pool.dice_groups)
    dice_groups += total_extra_damage(
        attacker, target, attack_roll, fight, proficiency_in_pool=not tag_team,
    )

    # And dice another PC's content hangs on the *target* rather than on whoever
    # is swinging - Midnight's Chokehold pays out for anyone who attacks the
    # creature it has hold of. Joins the same roll, so it crosses the target's
    # thresholds once, exactly as the holder-scoped dice above do.
    target_dice = (
        total_instance_dice(attacker, target, fight, attack=True, roll=attack_roll)
        if not tag_team else []
    )
    dice_groups += target_dice

    # Content the *target* carries that denies a critical its bonus - the Waxwork
    # Creation has no vital organs to find. It takes away the maximum-damage-dice
    # bonus and nothing else: the critical still succeeded regardless of
    # Difficulty, which is most of what a natural 20 is worth. Asked here because
    # this is where the criticality is handed to the roll, and no softening hook
    # downstream could separate the bonus back out of a total. Nothing here knows
    # what answers.
    critical = attack_roll.is_critical and not denies_critical_bonus(
        target, attacker, fight
    )

    damage_roll = roll_damage(
        dice_groups=dice_groups,
        modifier=pool.modifier + damage_bonus,
        is_critical=critical,
        drop_lowest=pool.drop_lowest,
        # Content the attacker carries that scales the whole roll - Splendor's
        # Smite, which doubles it. Passed into the roll rather than applied to the
        # total afterwards, so everything that later reads `damage_roll.total` -
        # the report, Whirlwind's splash, the target's on-attacked content - sees
        # the number that actually landed. Asked generically; nothing here knows
        # what any of it is.
        multiplier=dealt_damage_scaling(attacker, target, fight),
        first_group_faces=first_group_faces,
    )

    # Content that re-throws individual dice of the roll just made - the Blade
    # card Not Good Enough, which rerolls any 1s or 2s. Asked after the dice are
    # read and before anything else looks at the total, so a reroll is
    # indistinguishable from having rolled that way, exactly as a remade attack
    # roll is. The discard, if the weapon has one, takes the lowest of whatever
    # this leaves - `dropped` is derived from the results rather than stored.
    damage_roll = finish_damage_dice(
        attacker, damage_roll, fight, first_group_already_offered=len(first_group_faces),
    )
    if target_dice:
        damage_roll = replace(damage_roll, target_only_groups=len(target_dice))

    # Typed off the weapon, which is where the SRD prints it - a Broadsword deals
    # physical damage and a Greatstaff magic - so a target's resistance is
    # answered by what the PC chose to carry rather than by anything decided here.
    #
    # `fight` is passed for the reason every other call site passes it: it is how
    # the target's own damage responses reach state that only lives for the
    # length of a fight. It was missing here, which left every hook downstream of
    # a PC weapon hit - the resistance, the two severity hooks - seeing None.
    # ...unless content the attacker carries retypes the swing, which Smite does:
    # "this attack deals magic damage regardless of the weapon's damage type".
    # Asked generically, and the weapon's own type is what comes back when nothing
    # answers.
    # And content the attacker carries that puts a **floor** under what this blow
    # is worth - Blade's Onslaught, which never deals beneath the target's Major
    # threshold. The one direction the damage hooks did not reach: everything else
    # either adds to the pool before it is thrown or belongs to whoever is taking
    # the hit. Asked after the dice are read, so the floor is measured against what
    # was actually rolled, and applied to the number dealt rather than written back
    # into the roll - see `damage_floor`. Nothing here knows what any of it is.
    # Compared only when something actually answers, so a swing with no floor on
    # it hands `take_damage` exactly the object it always did.
    floor = dealt_damage_floor(attacker, target, fight)
    dealt = max(damage_roll.total, floor) if floor else damage_roll.total

    damage_type = rolled_damage_type(
        dealt_damage_type(attacker, target, weapon.damage_type, fight), damage_roll,
    )
    marked = yield DamageOffer(
        target, dealt, damage_type, single_target_attack=not tag_team, source=attacker,
        attack=True, critical=critical, bonuses_prepared=not tag_team, recipient_resolved=True,
    )

    # Content the *target* carries that punishes being hit - the Glass Snake's
    # shards of glass. Asked after the damage lands, because the trigger is a
    # successful attack rather than a wound, and handed the weapon because how
    # far away the attacker was standing is the only thing such content has to
    # read range off. Nothing here knows what any of it is.
    #
    # Both figures the hit produced go through: the damage rolled, and the HP it
    # finally cost. The SRD keys such features on either - see `on_attacked`.
    if not tag_team:
        apply_on_attacked(target, attacker, weapon, dealt, marked, fight)

    return AttackResult(
        attack_roll=attack_roll,
        damage_roll=damage_roll,
        hp_marked=marked,
        damage_type=damage_type,
    )

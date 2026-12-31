"""Class features and Hope features.

Registered under the name a character sheet writes in its `class` field, because
that's what a lookup has to be keyed on - a sheet says "Guardian", not "Frontline
Tank". A class carries several features under that one name, which is the same
shape a Grimoire has, so it uses the same helper.

Feature text is paraphrased in each docstring rather than quoted in full; the
verbatim wording is on the SRD site.

Nothing here is dismissed as having no combat effect. That's a judgement about
the game and it's the user's to make, so anything not ruled on and not
implemented stays `unimplemented` and says so in the coverage report.
"""

import random

from dataclasses import replace

from content.conditions import (
    DISTRACTED,
    RESTRAINED,
    VULNERABLE,
    Condition,
    when_the_gm_pays,
)
from content.damage_types import DamageType, includes
from content.grimoire import FeatureSet
from content.pc_resolution import begin_attack, deal_reused_hit
from content.registry import (
    Status,
    cover_effect,
    Fight,
    Holder,
    ally_free_ability,
    damage_bonus,
    force_reroll,
    force_damage_reroll,
    immunity,
    no_combat_effect,
    on_hit,
    on_roll,
    reroll,
    severity_response,
)

# Every Hope feature in the game costs 3 Hope.
HOPE_FEATURE_COST = 3

# --- Bard --------------------------------------------------------------------

BARD = FeatureSet("Bard")

RALLY = "Rally"

# The die itself, held as a token on whoever is carrying one. The token's *value*
# is the number of sides rather than a count, so a PC holds one die or none and
# zero means "none" - the same trick `Strange Patterns` uses to mean "not chosen
# yet". That matters because the size belongs to the Bard who handed it out: a
# level 5 Bard's dice are d8s in everybody's hands.
RALLY_DIE = "Rally Die"
RALLY_DIE_SMALL = 6
RALLY_DIE_LARGE = 8
RALLY_D8_FROM_LEVEL = 5

# A PC cashes their Rally Die once this few Stress slots are still free. See
# `spend_a_rally_die` - this is the knob, not a rule.
RALLY_DIE_STRESS_SLOTS_LEFT = 2


def _rally_die_size(bard: Holder) -> int:
    """How many sides this Bard's Rally Die has - a d6 until level 5, then a d8."""
    if bard.level >= RALLY_D8_FROM_LEVEL:
        return RALLY_DIE_LARGE
    return RALLY_DIE_SMALL


@BARD.free(RALLY)
def rally(bard: Holder, fight: Fight) -> bool:
    """Bard class feature. Hand the whole party a Rally Die.

    SRD: once per session, describe how you rally the party and give yourself and
    each of your allies a Rally Die - a d6 at level 1, a d8 at level 5. A PC can
    spend their Rally Die to roll it and add the result to an action roll, a
    reaction roll or a damage roll, or to clear a number of Stress equal to the
    result. Unspent dice are cleared at the end of the session.

    **Once per session is a limit of its own**, coarser than either rest, and
    `combat/session.py` exists because of this card. A party can long-rest inside
    a session, so reading it as once per long rest would hand the dice out again
    every time they camped.

    No roll is involved, so it is a free ability: it can't pass the spotlight, but
    it does spend from the spotlight budget.

    SIMULATION RULE - policy, ruled. The Bard rallies **at the first opportunity**
    rather than waiting for a moment worth it. The dice cost nothing to hold, are
    cleared unspent at the end of the session either way, and every turn they are
    not in the party's hands is a turn nobody can cash one - so there is no state
    in which holding them back is better.

    The per-session use is claimed **last**, per the standing contract: an ability
    asked whether it wants to fire must not spend one unless it commits.
    """
    if not fight.conscious_party:
        return False
    if not fight.use_once_per_session(bard, RALLY):
        return False

    sides = _rally_die_size(bard)
    for member in fight.conscious_party:
        fight.set_token(member, RALLY_DIE, sides)
    fight.note(f"{bard.name} rallies the party (a d{sides} each)")
    return True


@ally_free_ability("Bard")
def spend_a_rally_die(bard: Holder, actor: Holder, fight: Fight) -> bool:
    """Cash the Rally Die `actor` is holding, clearing that much Stress.

    The other half of *Rally*, and it belongs to whoever holds the die rather than
    to the Bard - the card says "**a PC** can spend their Rally Die". That is why
    it is registered on `ally_free_ability` and not on `free`: dispatch scans the
    acting PC's own sheet, and a Rally Die is not on it.

    SIMULATION RULE - policy, ruled. The card offers four uses and a simulated PC
    needs one rule, the way *Healing Hands* always clears HP rather than Stress.
    The ruling is **clear Stress, once the holder is nearly out of it** -
    `RALLY_DIE_STRESS_SLOTS_LEFT` free slots or fewer. It is the same reading the
    stamina potion already gets: Stress is worth clearing once being out of it
    starts to cost something, since marking the last slot makes a PC Vulnerable
    *and* shuts off every card that costs one. Spent earlier the die would buy
    back slots that were not scarce; spent on an attack or damage roll it would
    buy an average of 3.5 once.

    The die is taken off **before** it is rolled, so a fight cannot cash the same
    one twice, and the roll can overshoot the Stress actually marked - `clear_stress`
    floors at nothing, which is what "clear a number of Stress equal to the result"
    comes to for a PC with less than that marked.
    """
    sides = fight.token_count(actor, RALLY_DIE)
    if not sides:
        return False
    if not actor.stress_marked:
        return False
    if actor.stress_max - actor.stress_marked > RALLY_DIE_STRESS_SLOTS_LEFT:
        return False

    fight.set_token(actor, RALLY_DIE, 0)
    cleared = min(random.randint(1, sides), actor.stress_marked)
    actor.clear_stress(cleared)
    fight.note(
        f"{actor.name} spends their Rally Die, clearing {cleared} Stress "
        f"(d{sides}, from {bard.name})"
    )
    return True


MAKE_A_SCENE = "Make a Scene"

# The penalty the card prints, as a signed change to the target's Difficulty.
MAKE_A_SCENE_PENALTY = -2

# The Bard pays the 3 Hope only while holding more than that, so a class Hope
# feature never empties the bank outright. A knob - see `make_a_scene`.
MAKE_A_SCENE_HOPE_FLOOR = HOPE_FEATURE_COST + 1


@BARD.free(MAKE_A_SCENE)
def make_a_scene(bard: Holder, fight: Fight) -> bool:
    """Bard's Hope feature. Spend 3 Hope to Distract a target within Close range.

    SRD: temporarily *Distract* a target within Close range, giving them a -2
    penalty to their Difficulty.

    **Where the -2 lands is the whole of the implementation.** It is written onto
    the adversary's own Difficulty through `gain_difficulty_bonus`, which is the
    ruling for a temporary bonus to a value a record carries already resolved: the
    number is read by a weapon swing, a Spellcast Roll, the area rule's
    `area_difficulty` and `targets_beaten`, and *Hold Them Off* measuring a reused
    roll against a second Difficulty, and a hook would have reached one of those.
    The `Distracted` condition carries the `on_end` that gives it back.

    **Temporarily, on an adversary, means until the GM spends a Fear** - the
    standing reading for a condition the party puts on the GM's side, and what
    makes this cost the other side of the table something even after it lifts.

    SIMULATION RULE - policy, ruled. Spent on **the adversary the party is already
    focusing**, and only while the Bard holds more than the 3 Hope it costs.
    Focus-fire is what makes -2 worth paying for: every roll the party makes is
    going at the same target, so the penalty is collected several times over.
    Never re-applied to a target that is already Distracted, per the standing rule
    that re-applying a condition somebody already has buys nothing.

    **"Within Close range" is answered by the targeting policy, not by the area
    rule.** The standing split is that a clause *counting a group* goes through
    `content/aoe.py`'s bands and a clause *picking a person* goes through whichever
    targeting rule the simulator already has - and this picks one target. So the
    party's own focus-fire rule chooses it, which is also the only reading that
    behaves in a duel: the Close band is written never to reach the whole field, so
    asking it about a lone adversary would answer "nobody is near you".
    """
    from combat.policy import choose_pc_target

    if not bard.can_spend_hope(MAKE_A_SCENE_HOPE_FLOOR):
        return False

    target = choose_pc_target(fight, bard)
    if target is None or fight.has_condition(target, DISTRACTED):
        return False

    return _distract(bard, target, fight)


def _distract(bard: Holder, target, fight: Fight) -> bool:
    """Put the condition on, then move the Difficulty the condition stands for.

    That order is deliberate. The condition goes on first because content the
    target carries may refuse it outright, and a refusal has to cost the Bard
    nothing - so the Hope is spent and the Difficulty moved only once the
    `Distracted` record is actually sitting there.

    What was granted is remembered and handed back by `on_end` rather than a flat
    2 being added later: `gain_difficulty_bonus` floors at zero, so against a
    target with a Difficulty of 1 the penalty is worth one point and giving two
    back would leave it harder to hit than the Bard found it.
    """
    moved: list[int] = []

    def restore(holder, _fight) -> None:
        for amount in moved:
            holder.gain_difficulty_bonus(-amount)
        moved.clear()

    fight.apply_condition(
        target,
        Condition(
            name=DISTRACTED, end=when_the_gm_pays, source=bard, on_end=restore
        ),
    )
    if not fight.has_condition(target, DISTRACTED):
        return False

    bard.spend_hope(HOPE_FEATURE_COST)
    moved.append(target.gain_difficulty_bonus(MAKE_A_SCENE_PENALTY))
    fight.note(
        f"{bard.name} makes a scene; {target.name} is Distracted "
        f"(Difficulty {target.difficulty})"
    )
    return True


GUARDIAN = FeatureSet("Guardian")


@GUARDIAN.free("Frontline Tank")
def frontline_tank(guardian: Holder, fight: Fight) -> bool:
    """Guardian's Hope feature. Spend 3 Hope to clear 2 Armor Slots.

    Worth it once at least two slots are marked - clearing one slot for three
    Hope is a poor trade, and Armor Slots are only worth anything while there's
    damage still to come.

    SIMULATION RULE - policy. Waits for two marked slots rather than spending on
    the first. The rules let a Guardian burn it whenever they like; a knob.
    """
    if not guardian.can_spend_hope(HOPE_FEATURE_COST):
        return False
    if guardian.armor_marked < 2:
        return False

    guardian.spend_hope(HOPE_FEATURE_COST)
    guardian.clear_armor_slot(2)
    fight.note(f"{guardian.name} shrugs it off (Frontline Tank: 2 Armor Slots cleared)")
    return True


# --- Unstoppable -------------------------------------------------------------
#
# The Guardian's once-per-long-rest class feature, and the first content whose
# effect is a *state* the holder is in rather than a single moment: it changes
# damage taken, damage dealt, and what conditions can land, all at once, and for
# as long as it lasts. That's why it registers on four hooks under the one name
# a sheet writes - "Guardian" - rather than being a single function.
#
# The die's current value is the whole of its state, so it's kept where per-fight
# state belongs: a token on the FightState, keyed by holder and name. Nothing has
# to clean it up when the fight ends, which is exactly what "or when the scene
# ends, remove the die" asks for.

UNSTOPPABLE = "Unstoppable"

# The die is a d4 until level 5, then a d6. Its *value* starts at 1 and climbs;
# the size is only ever the point at which it falls off.
UNSTOPPABLE_D6_FROM_LEVEL = 5
UNSTOPPABLE_DIE_SMALL = 4
UNSTOPPABLE_DIE_LARGE = 6

# How much punishment the Guardian takes before turning it on. See the policy
# note on `unstoppable` - this is a knob, not a rule.
UNSTOPPABLE_HP_MARKED_BEFORE_USE = 1


def _unstoppable_die_size(guardian: Holder) -> int:
    """The maximum value this Guardian's Unstoppable Die can hold."""
    if guardian.level >= UNSTOPPABLE_D6_FROM_LEVEL:
        return UNSTOPPABLE_DIE_LARGE
    return UNSTOPPABLE_DIE_SMALL


def _unstoppable_value(guardian: Holder, fight: Fight | None) -> int:
    """The die's current value, or 0 when it isn't on the sheet at all.

    0 doubles as "not Unstoppable", which is sound because the die is placed
    showing 1 - a value of zero is never a state the feature can be in.
    """
    if fight is None:
        return 0
    return fight.token_count(guardian, UNSTOPPABLE)


@GUARDIAN.free(UNSTOPPABLE)
def unstoppable(guardian: Holder, fight: Fight) -> bool:
    """Guardian's class feature. Once per long rest, become Unstoppable.

    SRD: place the Unstoppable Die with 1 facing up (a d4, or a d6 from level
    5). While Unstoppable you reduce the severity of physical damage by one
    threshold, add the die's current value to your damage rolls, and can't be
    Restrained or Vulnerable. After a damage roll of yours marks 1 or more HP,
    the die goes up by one; when it would pass its maximum, or when the scene
    ends, it comes off and you drop out.

    No roll is involved, so it's a free ability: it can't pass the spotlight,
    but it does spend from the spotlight budget.

    SIMULATION RULE - policy. Turned on once the Guardian has actually been hit
    (1 HP marked) rather than on the first spotlight of the fight. The rules let
    a player flip it whenever they like, and the trade is real: going early gets
    the damage bonus for longer, while going late means the damage reduction is
    still running when the fight is at its most dangerous. Waiting for a mark
    also stops it being spent on a fight the party was never going to lose.
    """
    if _unstoppable_value(guardian, fight):
        return False
    if guardian.hp_marked < UNSTOPPABLE_HP_MARKED_BEFORE_USE:
        return False
    if not fight.living_adversaries:
        return False

    # Claimed last: an ability asked whether it wants to fire must not spend a
    # per-rest use unless it commits (see SIMULATION-RULES.md).
    if not fight.use_once_per_rest(guardian, UNSTOPPABLE, long=True):
        return False

    fight.add_token(guardian, UNSTOPPABLE, cap=_unstoppable_die_size(guardian))
    fight.note(f"{guardian.name} becomes Unstoppable (die at 1)")
    return True


@severity_response("Guardian", passive=True)
def unstoppable_reduces_severity(
    guardian: Holder, amount: int, hp_to_mark: int, fight=None, damage_type=None
) -> int:
    """One threshold less severe: Severe to Major, Major to Minor, Minor to None.

    Each threshold is worth exactly one HP, so a step down the ladder is one HP
    fewer marked, floored at zero - which is what "Minor to None" means.

    **Physical damage only**, as the page says. That restriction used to be a
    declared gap because nothing carried the type this far; it now arrives as an
    argument. Untyped damage does not qualify - a restriction matches only a
    type that was actually stated, so a gap in the authoring costs the Guardian
    nothing rather than handing them a reduction the SRD doesn't give.

    Unlike Get Back Up this costs nothing and isn't a choice, so there's no
    policy here: while the die is on the sheet, it always applies.
    """
    if not includes(damage_type, DamageType.PHYSICAL):
        return hp_to_mark
    if not _unstoppable_value(guardian, fight):
        return hp_to_mark
    return max(hp_to_mark - 1, 0)


@damage_bonus("Guardian")
def unstoppable_adds_damage(guardian: Holder, target, fight: Fight) -> int:
    """Add the die's current value to the damage roll.

    Applied before the target's thresholds are consulted, like every damage
    bonus, so a growing die can tip a hit into marking another HP rather than
    only raising the number printed.
    """
    return _unstoppable_value(guardian, fight)


@on_hit("Guardian")
def unstoppable_grows(guardian: Holder, target, result, fight: Fight) -> None:
    """Tick the die up after a damage roll that marked 1 or more HP.

    The SRD's trigger is HP *marked*, not damage dealt: a hit the target's armor
    swallowed entirely doesn't advance it. That distinction is why an attack
    reports `hp_marked` alongside its damage roll.

    Rolling past the maximum is what ends it - so a Guardian who keeps landing
    hits drops out of Unstoppable sooner, which is the feature's own clock.
    """
    if not _unstoppable_value(guardian, fight):
        return
    if not result.hp_marked:
        return

    if fight.add_token(guardian, UNSTOPPABLE, cap=_unstoppable_die_size(guardian)):
        fight.note(
            f"{guardian.name}'s Unstoppable Die rises to "
            f"{fight.token_count(guardian, UNSTOPPABLE)}"
        )
        return

    fight.spend_tokens(guardian, UNSTOPPABLE, _unstoppable_value(guardian, fight))
    fight.note(f"{guardian.name} is no longer Unstoppable (the die ran out)")


@immunity(
    "Guardian",
    unmodelled=[
        "Unstoppable: immunity to Restrained, which is real but inert - no "
        "condition except Vulnerable is tracked at all",
    ],
)
def unstoppable_immunities(guardian: Holder, condition: str, fight: Fight) -> bool:
    """While Unstoppable, the Guardian can't be Restrained or Vulnerable.

    Vulnerable is the one that bites: it hands every adversary Advantage on
    every roll against the PC, and a Guardian at full Stress is exactly the PC
    they want it against. Restrained is answered honestly here even though
    nothing tracks it, so this doesn't quietly become wrong if it ever is.
    """
    if condition not in (VULNERABLE, RESTRAINED):
        return False
    return bool(_unstoppable_value(guardian, fight))


# --- Ranger ------------------------------------------------------------------
#
# Both of the Ranger's features extend an attack that has already landed, so
# they're two halves of one on-hit rider - a hook table takes one function per
# name, and "Ranger" is the one name a sheet writes.

RANGERS_FOCUS = "Ranger's Focus"
cover_effect("Ranger", "Hold Them Off", Status.MODELLED, "Carry hit damage to up to two other targets.")
cover_effect("Ranger", RANGERS_FOCUS, Status.MODELLED, "Mark a focus and apply its Stress rider.")
cover_effect(
    "Ranger", f"{RANGERS_FOCUS} / Locate the focus", Status.MOVEMENT,
    "The fight does not track direction or location.",
)
RANGERS_FOCUS_COST = 1
HOLD_THEM_OFF_TARGETS = 2

RANGER_GAPS = [
    "Ranger's Focus: knowing precisely what direction the Focus is in, which is "
    "positioning and isn't tracked",
    "Hold Them Off: 'with a weapon' isn't enforced - an on-hit rider can't see "
    "which option produced the attack, so the companion's attack triggers it too",
    "Hold Them Off: 'within range of the attack' - no positions are tracked, so "
    "any two other adversaries can be reached",
]


@on_hit("Ranger", unmodelled=RANGER_GAPS)
def ranger_riders(ranger: Holder, target, result, fight: Fight) -> None:
    """Everything the Ranger adds to an attack that just landed.

    Hold Them Off goes first: it spends the roll that has just happened, and
    whether the Ranger then marks a Focus shouldn't depend on it.
    """
    if result.damage_roll is None:
        return
    _hold_them_off(ranger, target, result, fight)
    if (result.attack_roll.reroll_source != RANGERS_FOCUS
            and id(target) not in result.attack_roll.missed_targets):
        _rangers_focus(ranger, target, fight)


@reroll("Ranger", limited_to="secondary_attack")
def reroll_against_focus(ranger: Holder, roller, roll, remake, fight: Fight):
    """End Focus in exchange for rerolling an attack that missed that target."""
    if ranger is not roller:
        return None
    focus = fight.token_count(ranger, RANGERS_FOCUS)
    if focus not in roll.missed_targets:
        return None
    fight.set_token(ranger, RANGERS_FOCUS, 0)
    fight.note(f"{ranger.name} ends their Focus to reroll the attack")
    return replace(remake(), reroll_source=RANGERS_FOCUS)


def _hold_them_off(ranger: Holder, target, result, fight: Fight) -> None:
    """The Ranger's Hope feature. Spend 3 Hope to reuse this roll on two more.

    SRD: spend 3 Hope when you succeed on an attack with a weapon to use that
    same roll against two additional adversaries within range of the attack.

    This is the *reuse a roll* shape, not the roll-against-an-area shape: the
    attack was made against one adversary and the same total is now measured
    against two more Difficulties. The card names its own cap of two, so the
    area rule doesn't apply - that rule exists to stop "everyone in range"
    meaning everyone, and this was never that.

    SIMULATION RULE - interpretation. The same damage roll is applied in full to
    each. Whirlwind says explicitly that additional targets take half damage;
    this card says nothing, so nothing is halved.

    SIMULATION RULE - policy. Three Hope is a lot, so it's only spent when there
    are two others to hit and the roll would actually beat at least one of them.
    A player knows roughly how tough an adversary is by the time they've hit it.
    """
    others = [
        adversary for adversary in fight.living_adversaries if adversary is not target
    ]
    if len(others) < HOLD_THEM_OFF_TARGETS:
        return
    if not ranger.can_spend_hope(HOPE_FEATURE_COST):
        return

    # Most wounded first, the same focus fire that picks a single target - the
    # order the encounter spawned its adversaries in must not decide this.
    reached = sorted(others, key=lambda adversary: adversary.hp_marked, reverse=True)[
        :HOLD_THEM_OFF_TARGETS
    ]
    beaten = [
        adversary
        for adversary in reached
        if result.attack_roll.is_critical
        or result.attack_roll.total >= adversary.difficulty
    ]
    if not beaten:
        return

    ranger.spend_hope(HOPE_FEATURE_COST)
    begin_attack(ranger, reached, fight)
    # The same roll measured against another Difficulty, so the same type - the
    # card reuses the swing rather than dealing damage of its own.
    damage_type = result.damage_type or getattr(ranger, "weapon_damage_type", None)
    for adversary in beaten:
        if adversary.is_defeated:
            continue
        dealt = deal_reused_hit(ranger, adversary, result, fight, damage_type=damage_type)
        fight.note(
            f"{ranger.name} holds them off, catching {adversary.name} "
            f"for {dealt}"
        )


def _rangers_focus(ranger: Holder, target, fight: Fight) -> None:
    """The Ranger's class feature. A Hope marks a target; damage then costs them Stress.

    SRD: spend a Hope and make an attack against a target. On a success, deal
    normal damage and temporarily make the target your Focus. Until the feature
    ends or you Focus a different creature, when you deal damage to them they
    must mark a Stress, you know what direction they're in, and a failed attack
    against them can end the Focus to reroll your Duality Dice.

    The Focus is remembered as the `id()` of the adversary, in one token on the
    Ranger. That makes "is this my Focus?" exact and makes Focusing somebody
    else end the old one for free, which is what the card says happens.

    SIMULATION RULE - interpretation. The Hope is spent on an attack that has
    *landed*, rather than declared before the roll as the card reads. That's
    slightly generous - a missed Focus attempt costs the Ranger nothing here -
    but the alternative is deciding to spend before knowing whether the attack
    is even the one that ends the spotlight.
    """
    if fight.token_count(ranger, RANGERS_FOCUS) == id(target):
        target.mark_stress(1, fight, source=ranger)
        fight.note(f"{target.name} is Focused, and marks a Stress")
        return

    if not ranger.can_spend_hope(RANGERS_FOCUS_COST):
        return

    ranger.spend_hope(RANGERS_FOCUS_COST)
    fight.set_token(ranger, RANGERS_FOCUS, id(target))
    fight.note(f"{ranger.name} makes {target.name} their Focus")


# --- Wizard ------------------------------------------------------------------

STRANGE_PATTERNS = "Strange Patterns"

# A Duality Die is a d12, so the number the Wizard watches for is 1-12. Zero is
# never a face, which is what lets an unset token mean "not chosen yet".
DUALITY_DIE_FACES = 12

WIZARD_GAPS = [
    "Not This Time: on an adversary's *area* attack the near-death check is "
    "asked of whoever in the area is closest to going down, since one roll "
    "covers several PCs and the card has to be offered a single target",
    "Prestidigitation, ruled as having no combat effect and declared as such "
    "under its own name",
    "Strange Patterns: changing the number on a long rest. It's drawn fresh for "
    "each fight instead, which comes to the same thing across a run of them",
]
cover_effect("Wizard", "Strange Patterns", Status.MODELLED, "Gain Hope or clear Stress on the chosen die result.")
cover_effect("Wizard", "Not This Time", Status.MODELLED, "Force an adversary to reroll an attack or rolled damage.")
cover_effect("Wizard", "Prestidigitation", Status.NO_COMBAT_EFFECT, "Minor sensory effects have no tracked combat effect.")


@on_roll("Wizard", unmodelled=WIZARD_GAPS)
def strange_patterns(wizard: Holder, roll, fight: Fight) -> None:
    """Wizard class feature. Watch for one number on either Duality Die.

    SRD: choose a number between 1 and 12. When you roll that number on a
    Duality Die, gain a Hope or clear a Stress.

    Either die counts - the card says "a Duality Die", not the Hope Die - which
    makes this worth about a sixth of every roll.

    SIMULATION RULE - interpretation. A roll showing the number on *both* dice
    fires once, not twice. The card is written as a trigger on the roll rather
    than on each die, and a doubles roll is already a critical.

    SIMULATION RULE - policy. Clears a Stress when any is marked, otherwise
    gains a Hope. Stress is the scarcer resource and running out of it hands
    every adversary Advantage; Hope, by contrast, is spent on things the PC
    chooses to do. A knob.
    """
    watched = _watched_number(wizard, fight)
    dice = (getattr(roll, "hope_die_result", None), getattr(roll, "fear_die_result", None))
    if watched not in dice:
        return

    if wizard.stress_marked:
        wizard.clear_stress(1)
        fight.note(f"{wizard.name} sees the pattern in a {watched}, and clears a Stress")
    else:
        wizard.gain_hope(1)
        fight.note(f"{wizard.name} sees the pattern in a {watched}, and gains a Hope")


@force_damage_reroll("Wizard")
def not_this_time_damage(wizard: Holder, adversary, hits, damage_type, remake, fight: Fight):
    """Spend on rolled damage only when a near-death recipient would drop."""
    if not wizard.can_spend_hope(HOPE_FEATURE_COST):
        return None
    for target, amount in hits:
        if (target.is_conscious and target.hp_unmarked > 0 and target.is_near_death
                and target.passive_damage_severity(
                     amount, fight, damage_type,
                ) >= target.hp_unmarked):
            wizard.spend_hope(HOPE_FEATURE_COST)
            fight.note(f"{wizard.name} forces {adversary.name} to reroll lethal damage to {target.name}")
            return remake()
    return None


@force_reroll("Wizard")
def not_this_time(wizard: Holder, adversary, target, roll, remake, fight: Fight):
    """The Wizard's Hope feature. Spend 3 Hope to make an adversary reroll.

    SRD: spend 3 Hope to force an adversary within Far range to reroll an attack
    or damage roll.

    Range costs nothing here: Far is the widest band, and the area rule already
    treats Far as reaching the whole field, so an adversary is always within it.

    SIMULATION RULE - policy. Spent on a hit that is either a **critical** or
    aimed at a PC who is **near death**, and on nothing else. Those are the two
    rolls a player at the table reaches for it on. A natural 20 hits regardless
    of Evasion and doubles what the damage roll is worth, so it is the most
    damaging roll the GM makes and the only one a reroll is guaranteed to
    improve. A hit on a PC one solid blow from the floor is the other: the
    damage there is measured against a PC dropping out of the fight rather than
    against a number, which is worth far more than three Hope. On any other
    ordinary hit the same price buys much less, so it is held.

    Near death is `NEAR_DEATH_HP_UNMARKED` unmarked HP or fewer, asked of the
    target rather than worked out here - the same question and the same number
    the near-death rate in the report is built on.

    A **miss is never rerolled**, near-death target or not. The reroll can only
    make an attack that already failed land, and no player spends 3 Hope to give
    the GM a second try. Criticals are unaffected by the check, since a natural
    20 always succeeds.

    Both triggers stay visible to a player, which is why this is modelled where
    the Faerie's Wings is not: a critical is announced at the table and a PC's
    own marked HP is in front of them, where the number an attack needed to beat
    never is.

    The Hope is claimed only once the reroll is definitely happening, per the
    reroll contract - though for this feature there is nothing left to decline
    after the Hope check.
    """
    if not roll.is_success:
        return None
    if not (roll.is_critical or target.is_near_death):
        return None
    if not wizard.can_spend_hope(HOPE_FEATURE_COST):
        return None

    wizard.spend_hope(HOPE_FEATURE_COST)
    replacement = remake()
    stopped = "critical" if roll.is_critical else f"hit on {target.name}"
    fight.note(
        f"{wizard.name} refuses it (Not This Time: {adversary.name}'s {stopped} "
        f"is rerolled to {replacement.total})"
    )
    return replacement


def _watched_number(wizard: Holder, fight: Fight) -> int:
    """The number this Wizard is watching for, drawn at random the first time.

    The choice is the player's and carries no information a simulator could use,
    so it's randomised rather than written on the character sheet - every number
    is as good as every other, and drawing it per fight keeps the sheet clean.
    """
    watched = fight.token_count(wizard, STRANGE_PATTERNS)
    if watched:
        return watched

    watched = random.randint(1, DUALITY_DIE_FACES)
    fight.set_token(wizard, STRANGE_PATTERNS, watched)
    fight.note(f"{wizard.name} is watching for {watched}s")
    return watched


# Dismissals are the user's call, not the assistant's. This one is theirs.

no_combat_effect(
    "Prestidigitation",
    "Harmless subtle magic - a spark, a scent, a moved trinket. Ruled as having "
    "no effect on the combat simulation.",
)

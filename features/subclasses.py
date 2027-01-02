"""Subclass features.

Registered under the name a character sheet writes in its `subclass` field, so
"Stalwart" is the key even though the features themselves are called Unwavering
and Iron Will. Same registry, same hooks, same three states as everything else.

Feature text is paraphrased in each docstring rather than quoted in full; the
verbatim wording is in `.reference/subclasses.json`.

## Only foundation features are here

A subclass gives its features in three tiers: **foundation** from level 1,
**specialization** from level 5, and **mastery** from level 8. Only the
foundation tier is implemented, because that's the tier the current party
actually has.

The other two are **not declared anywhere**, which is the user's ruling and
worth understanding rather than reading as an oversight. A specialization
feature is its own named piece of content, not a clause of the foundation one -
so a sheet that names *Maestro* reports *Maestro* as unimplemented all by
itself, which is exactly the state that means "work not done". Listing them in
the foundation feature's `unmodelled` said the same thing in the one place the
project reserves for something else: subject matter the simulation cannot
represent at all. See SIMULATION-RULES.md, "Modelled content has no declared
gaps".

## Features the sheet has already applied

A feature whose whole effect is a number the character sheet states - damage
thresholds, Evasion, the count of HP or Stress slots, the size of the loadout -
has already been worked into that number by the time a sheet is written. Running
it again here would count it twice. Those are declared `no_combat_effect` at the
bottom of this module, under their own names, so the assessment is recorded
rather than the feature just being absent.

That is the user's ruling, not the assistant's: whether a piece of content can
affect a fight is a judgement about the game and it's theirs to make. Anything
not ruled on and not implemented stays `unimplemented`.
"""

from dataclasses import replace

from combat.results import AttackResult
from content.action_cost import commit_action_roll
from content.aoe import Range, targets_in_area
from content.conditions import AFTER_PC_ACTION, VULNERABLE, Condition, when_the_gm_pays
from content.damage_types import DamageType, includes
from content.offense import DamageOffer
from content.grimoire import FeatureSet
from content.party import in_trouble
from content.registry import (
    apply_ally_on_hit,
    apply_attack_missed,
    apply_final_party_roll,
    apply_final_spellcast,
    Fight,
    Holder,
    Status,
    action,
    apply_on_roll,
    character_sheet_effect,
    cover_effect,
    extra_damage,
    hope_die_choice_for,
    no_combat_effect,
    remake_action_roll,
    roll_bonus,
    severity_response,
    total_extra_damage,
    total_roll_bonus,
)
from content.rolls import commit_move_before_followup, note_experience_utilised
from content.spellcast import action_disadvantage, target_disadvantage
from dice.common import AdvantageState, combined
from dice.damage import DiceGroup, roll_damage
from dice.duality import DualityOutcome, roll_duality

# --- Troubadour (Bard) -------------------------------------------------------
#
# Three songs under one name, played once each per long rest, and none of them
# needs a roll - so this is the FeatureSet shape a Grimoire has, with three free
# abilities rather than one. The card's name is *Gifted Performer*; the name a
# sheet writes is "Troubadour", which is what the registry keys on.
#
# All four of the Bard's party-wide songs and speeches follow one rule for *when*
# they are played, and it lives in `content/party.py` rather than here: a
# once-per-long-rest buff aimed at everybody is held until the party is in
# trouble. See `in_trouble` for what that means and why it is one rule rather than
# four thresholds.

TROUBADOUR = FeatureSet("Troubadour")

RELAXING_SONG = "Relaxing Song"
EPIC_SONG = "Epic Song"
HEARTBREAKING_SONG = "Heartbreaking Song"

def _audience(bard: Holder, fight: Fight) -> list:
    """The Bard and whichever allies are inside Close range of them.

    "You and all allies within Close range" counts a **group**, so it goes through
    the area rule rather than through the targeting policy - the standing split.
    The band is measured over the rest of the party, since that is who it has to
    reach, and the Bard is added back unconditionally: they are the one person
    guaranteed to be standing where they are singing.

    Most wounded first, which is `targets_in_area`'s own order and the right one
    here - when the band falls short, the ally it reaches should be the one who
    most needs the Hit Point.
    """
    others = [member for member in fight.conscious_party if member is not bard]
    return [bard, *targets_in_area(Range.CLOSE, others)]


@TROUBADOUR.free(RELAXING_SONG)
def relaxing_song(bard: Holder, fight: Fight) -> bool:
    """Troubadour's *Gifted Performer*, first song. Everyone nearby clears a HP.

    SRD: you and all allies within Close range clear a Hit Point. Once per long
    rest, as each of the three songs is.

    SIMULATION RULE - policy. Held until the party is in trouble, per the shared
    rule in `content/party.py`, and never played into nothing: if nobody the song
    reaches has a Hit Point marked there is nothing to clear, and the one use
    would be gone. That second guard is the standing rule for any feature whose
    effect is clearing something.
    """
    if not in_trouble(fight):
        return False

    audience = [member for member in _audience(bard, fight) if member.hp_marked]
    if not audience:
        return False
    if not fight.use_once_per_rest(bard, RELAXING_SONG, long=True):
        return False

    for member in audience:
        member.clear_hp(1)
    fight.note(
        f"{bard.name} plays a relaxing song; "
        + ", ".join(member.name for member in audience)
        + " each clear a Hit Point"
    )
    return True


@TROUBADOUR.free(HEARTBREAKING_SONG)
def heartbreaking_song(bard: Holder, fight: Fight) -> bool:
    """Troubadour's *Gifted Performer*, third song. Everyone nearby gains a Hope.

    SRD: you and all allies within Close range gain a Hope.

    SIMULATION RULE - policy. The shared "held until the party is in trouble"
    rule, and the same never-into-nothing guard the other two songs get: a PC
    already at their Hope cap cannot bank another, so the song waits until at
    least one of the people it reaches has room for it.
    """
    if not in_trouble(fight):
        return False

    audience = [
        member for member in _audience(bard, fight) if member.hope_marked < member.hope_max
    ]
    if not audience:
        return False
    if not fight.use_once_per_rest(bard, HEARTBREAKING_SONG, long=True):
        return False

    for member in audience:
        member.gain_hope(1)
    fight.note(
        f"{bard.name} plays a heartbreaking song; "
        + ", ".join(member.name for member in audience)
        + " each gain a Hope"
    )
    return True


@TROUBADOUR.free(EPIC_SONG)
def epic_song(bard: Holder, fight: Fight) -> bool:
    """Troubadour's *Gifted Performer*, second song. One adversary goes Vulnerable.

    SRD: make a target within Close range temporarily *Vulnerable*.

    The odd one out of the three - it points across the table rather than at the
    party - but it is played on the same terms, so it follows the same rule for
    when. Vulnerable hands every roll the party makes against that adversary
    Advantage, which is worth most when the party is concentrating on one target
    and worst spent on something already Vulnerable.

    **"Within Close range" picks a person**, so the party's own focus-fire rule
    chooses the target rather than the area rule - the same split *Make a Scene*
    is written to, and for the same reason.

    **Temporarily, on an adversary, is until the GM spends a Fear**, the standing
    reading for a condition the party puts on the GM's side.
    """
    from combat.policy import choose_pc_target

    if not in_trouble(fight):
        return False

    target = choose_pc_target(fight, bard)
    if target is None or fight.is_vulnerable(target):
        return False
    if not fight.use_once_per_rest(bard, EPIC_SONG, long=True):
        return False

    fight.apply_condition(
        target, Condition(name=VULNERABLE, end=when_the_gm_pays, source=bard)
    )
    fight.note(f"{bard.name} plays an epic song; {target.name} is Vulnerable")
    return True


# *Maestro* (specialization) and *Virtuoso* (mastery) are deliberately not
# declared here - see the module docstring.


# --- Wordsmith (Bard) --------------------------------------------------------

WORDSMITH = FeatureSet("Wordsmith")

ROUSING_SPEECH = "Rousing Speech"

# What the speech clears, which is also what has to be marked for it to be worth
# playing - see the standing clears-in-full rule.
ROUSING_SPEECH_STRESS = 2


@WORDSMITH.free(ROUSING_SPEECH)
def rousing_speech(wordsmith: Holder, fight: Fight) -> bool:
    """Wordsmith's *Rousing Speech*. Once per long rest, allies clear 2 Stress.

    SRD: once per long rest, you can give a heartfelt, inspiring speech. All
    allies within Far range clear 2 Stress.

    **Allies, and not the speaker.** The card says "all allies", where both of the
    Troubadour's party-wide songs say "you and all allies" - so a Wordsmith alone
    in a party of one has nobody to rouse, and the feature correctly declines.

    Far is a wide band and reaches nearly the whole field, which is what the area
    rule already says about it; it is asked rather than assumed because a Far
    effect that always reached everybody would be worth its ceiling every time.

    SIMULATION RULE - policy. The shared "held until the party is in trouble" rule,
    plus the standing rule for a feature that clears a fixed quantity: it waits
    until somebody it reaches has all **2** Stress marked to clear. Firing it for
    one Stress would spend the only use there is on half of what it does.
    """
    if not in_trouble(fight):
        return False

    allies = [member for member in fight.conscious_party if member is not wordsmith]
    reached = [
        member
        for member in targets_in_area(Range.FAR, allies)
        if member.stress_marked >= ROUSING_SPEECH_STRESS
    ]
    if not reached:
        return False
    if not fight.use_once_per_rest(wordsmith, ROUSING_SPEECH, long=True):
        return False

    for member in reached:
        member.clear_stress(ROUSING_SPEECH_STRESS)
    fight.note(
        f"{wordsmith.name} gives a rousing speech; "
        + ", ".join(member.name for member in reached)
        + f" each clear {ROUSING_SPEECH_STRESS} Stress"
    )
    return True


# *Heart of a Poet* is the Wordsmith's other foundation feature and is declared at
# the bottom of this module, under its own name, rather than as a gap here: it was
# assessed rather than left undone. *Eloquent* and *Epic Poetry* are the
# higher tiers and are deliberately not declared - see the module docstring.


# --- Stalwart (Guardian) -----------------------------------------------------

# An extra Armor Slot is worth spending on a hit this big or bigger. Below it,
# the slot is worth more later than the single HP is now.
IRON_WILL_WORTH_A_SLOT = 2


@severity_response("Stalwart", uses_armor_cost=True)
def iron_will(
    guardian: Holder, amount: int, hp_to_mark: int, fight=None, damage_type=None, *, armor_cost=1,
) -> int:
    """Stalwart's *Iron Will*. Returns the HP the hit should now mark.

    SRD: when you take physical damage, you can mark an additional Armor Slot to
    reduce the severity.

    "Additional" is the important word: `take_damage` already marks one slot
    against every hit as a matter of simulation policy, and this is a second one
    on top of that. Each slot is worth one threshold, which is one HP.

    **Physical damage only**, as printed, checked first so the slot is never
    even considered against a spell. Untyped damage doesn't qualify: a
    restriction matches only a type that was stated, so the Guardian keeps the
    slot rather than spending it on a hit nobody typed.

    SIMULATION RULE - policy. Slots are the party's durability and there are
    only a few, so this doesn't spend one to save a single HP. It pays when the
    hit would otherwise put the Guardian down, and otherwise only when the hit
    is still marking 2 or more HP after the free slot.
    """
    if not includes(damage_type, DamageType.PHYSICAL):
        return hp_to_mark
    if hp_to_mark <= 0:
        return hp_to_mark
    if armor_cost is None or guardian.armor_spendable < armor_cost:
        return hp_to_mark

    drops_them = hp_to_mark >= guardian.hp_unmarked
    if not drops_them and hp_to_mark < IRON_WILL_WORTH_A_SLOT:
        return hp_to_mark

    guardian.mark_armor_slot(armor_cost)
    return hp_to_mark - 1


# --- School of Knowledge (Wizard) --------------------------------------------

SCHOOL_OF_KNOWLEDGE_GAPS = [
    "Adept: which Experience applies is a fiction call, so the best one is "
    "assumed to apply - the same assumption combat/policy.py already makes",
]


@roll_bonus("School of Knowledge", unmodelled=SCHOOL_OF_KNOWLEDGE_GAPS)
def adept(wizard: Holder, target, fight: Fight, trait: str = "") -> int:
    """School of Knowledge's *Adept*.

    SRD: when you Utilize an Experience, you can mark a Stress instead of
    spending a Hope. If you do, double your Experience modifier for that roll.

    `trait` is unused: an Experience applies to whatever roll it is argued into,
    and the feature names no trait.

    SIMULATION RULE - policy. The two ways of paying for an Experience are split
    by the Hope floor rather than weighed against each other: `combat/policy.py`
    already spends Hope on an Experience whenever the PC is above the floor, so
    this fires only *below* it, where that path declines. The result is a Wizard
    who uses an Experience on every roll - Hope while they have plenty, Stress
    once they don't - which is the point of the feature, but it does mean the
    doubled modifier is never chosen while Hope is plentiful even though a
    player might.

    Stress is only marked while a spare slot remains: marking the last one hands
    every adversary Advantage on every roll, which outlives the one roll this
    buys. Being asked is the commitment for this hook - the roll follows
    immediately - so the Stress is marked here rather than offered.
    """
    from combat.policy import EXPERIENCE_HOPE_FLOOR

    if not wizard.experiences:
        return 0
    if wizard.hope_marked >= EXPERIENCE_HOPE_FLOOR:
        return 0  # policy is about to pay for it with Hope instead
    if wizard.stress_marked + 1 >= wizard.stress_max:
        return 0
    if not wizard.spend_stress(1):
        return 0

    bonus = max(experience["modifier"] for experience in wizard.experiences) * 2
    # Recorded for content that triggers on having utilised an Experience -
    # paying with Stress is still utilising one, so this route has to say so as
    # much as the Hope route in combat/policy.py does.
    note_experience_utilised(wizard, fight)
    fight.note(f"{wizard.name} marks a Stress to double an Experience (+{bonus})")
    return bonus


# --- Beastbound (Ranger) -----------------------------------------------------
#
# The companion is a second creature, but it never needs a spotlight of its own:
# per the Ranger Companion sheet (SRD 1.0 p. 18; 2.0 repaginated the book, so
# re-read it from the Classes section rather than at that number) you command it
# with a Spellcast Roll,
# and that roll *is* the attack. So this is an action the Ranger takes, which is
# why nothing in combat/fight.py changes to support it.

# The companion's damage die at level 1. "Vicious" steps it up (d6 to d8), which
# is a level-up option and so isn't taken here.
COMPANION_DAMAGE_DIE = 6

BEASTBOUND_GAPS = [
    "Companion: its damage is 'physical or magic as the player chose', and no "
    "choice has been ruled - so the companion's bite goes out untyped and no "
    "resistance is ever applied to it. Awaiting a ruling; everything else that "
    "deals damage now states a type",
    "Companion: the companion is never attacked, so its Stress, and dropping "
    "out of the scene when its last Stress is marked, are not modelled. "
    "Nothing targets it because no positioning is tracked - which means this "
    "understates nothing about the party's damage but ignores the companion's "
    "own risk entirely",
    "Companion: the two Companion Experiences (+2 each, bought with a Hope) - "
    "which one applies is a fiction call, and no Hope is spent on them here",
    "Companion: every level-up option (Intelligent, Vicious, Resilient, "
    "Armored, Bonded and the rest) - the companion is run at its level 1 sheet",
    "Companion: the follow-up swing after a success with Hope doesn't spend a "
    "Hope on an Experience, where an ordinary weapon attack would",
]


@action("Beastbound", unmodelled=BEASTBOUND_GAPS)
def companion(ranger: Holder, target, fight: Fight) -> AttackResult | None:
    """Beastbound's *Companion*, commanded to attack.

    SRD (Ranger Companion sheet): make a Spellcast Roll to command your
    companion to take action. Their damage roll uses *your* Proficiency and
    *their* damage die - a d6 at level 1, Melee range, physical or magic as the
    player chose.

    A sheet that names no `spellcast_trait` declines rather than guessing a
    trait, the same way the Grimoire spells do - content that never fires is a
    visible gap, where content that quietly fires with the wrong trait isn't.

    Note what this is worth: Proficiency d6 with no flat modifier, from a PC who
    also has a weapon. It's rarely the bigger number, and it isn't meant to be -
    the point is that commanding the companion is one of the things a Beastbound
    Ranger can spend their roll on, and the simulator picks at random among the
    options a PC can actually use rather than scoring them.

    SIMULATION RULE - policy. The companion sheet also says: "On a success with
    Hope, if your next action builds on their success, you gain advantage on the
    roll." Whether the next action builds on it is a fiction call, so here it
    always does, and the Ranger takes it **immediately** as a weapon swing with
    Advantage rather than waiting for a later spotlight. See `_press_the_advantage`.
    """
    trait = getattr(ranger, "spellcast_trait", "")
    if not trait or trait not in ranger.traits:
        return None
    if not commit_action_roll(ranger, fight):
        return None

    # Asked only once the command is going ahead, so nothing is spent toward a
    # roll that isn't being made - and outside the closure, so a reroll doesn't
    # charge for the bonuses twice.
    modifier = ranger.traits[trait] + total_roll_bonus(
        ranger, target, fight, trait=trait
    )
    hope_die = hope_die_choice_for(ranger, fight)
    advantage = combined(
        action_disadvantage(ranger, trait, fight),
        target_disadvantage(target, fight, attack=True),
    )

    def roll():
        rolled = roll_duality(
            modifier=modifier,
            difficulty=target.difficulty,
            hope_die=hope_die,
            trait=trait,
            advantage_state=advantage,
        )
        return replace(
            rolled, is_spellcast=True,
            missed_targets=(id(target),) if rolled.is_success is False else (),
        )

    # Offered to the reroll hook so it reaches the companion's Spellcast Roll too.
    attack_roll = remake_action_roll(ranger, roll(), roll, fight)
    apply_final_spellcast(ranger, attack_roll, fight)

    if not attack_roll.is_success:
        apply_attack_missed(target, ranger, attack_roll, fight)
        fight.note(f"{ranger.name}'s companion misses {target.name}")
        return AttackResult(attack_roll=attack_roll, damage_roll=None)

    attack_roll = replace(attack_roll, missed_targets=())

    # "On a success, their damage roll uses your Proficiency and their damage
    # die" - the count is the Ranger's, the die is the companion's.
    damage_roll = roll_damage(
        dice_groups=[DiceGroup(count=ranger.proficiency, sides=COMPANION_DAMAGE_DIE)]
        + total_extra_damage(ranger, target, attack_roll, fight),
        is_critical=attack_roll.is_critical,
    )
    # Untyped, and the only damage left in the simulator that is - the companion
    # sheet says "physical or magic as the player chose" and no choice has been
    # ruled. Declared in BEASTBOUND_GAPS. `fight` is passed either way, so the
    # target's own damage responses can see it.
    commanded = DamageOffer(target, damage_roll.total, None).resolve_hit(
        attack_roll, damage_roll, fight,
    )
    fight.note(
        f"{ranger.name}'s companion mauls {target.name} for {damage_roll.total}"
    )
    if attack_roll.outcome is not DualityOutcome.HOPE:
        return commanded
    return _press_the_advantage(ranger, target, fight, commanded)


def _press_the_advantage(
    ranger: Holder, target, fight: Fight, commanded: AttackResult
) -> AttackResult:
    """The Ranger's own swing, with Advantage, straight after the companion's hit.

    SIMULATION RULE - policy, and a compression of two spotlights into one. The
    companion sheet grants advantage on your *next* action roll if it builds on
    the companion's success; a success with Hope also keeps the spotlight with
    the party. At a table that usually reads as the Ranger following up
    themselves, but the loop hands the next spotlight to a random PC who hasn't
    acted, so waiting would mean the advantage usually went to nobody. Taking it
    immediately is the chosen simplification. It does mean a Beastbound Ranger
    makes two action rolls in one spotlight, which no other PC can do.

    A critical is deliberately not treated as "with Hope" - it's its own
    outcome, the same reading `face_your_fear` above applies to "with Fear".

    The companion's roll generated Hope that the spotlight loop will never see,
    because only the returned roll reaches it - so it's paid out here. There is
    no matching Fear case to worry about: this is only reached on Hope.
    """
    from items.weapons import attack_with_holder_preparation

    if fight.cannot_swing(ranger):
        return commanded

    swung = getattr(ranger, "equipped_primary_weapon", None)
    if swung is None:
        return commanded

    commit_move_before_followup(ranger, fight)
    fight.apply_condition_effects(ranger, AFTER_PC_ACTION)
    if not ranger.is_conscious:
        return replace(commanded, action_effects_applied=True)

    apply_final_party_roll(ranger, commanded.attack_roll, fight)
    apply_on_roll(ranger, commanded.attack_roll, fight)
    ranger.gain_hope(1)
    apply_ally_on_hit(ranger, target, commanded, fight, copies_only=True)
    fight.note(f"{ranger.name} presses the companion's advantage")
    return attack_with_holder_preparation(
        ranger,
        swung,
        target,
        AdvantageState.ADVANTAGE,
        fight=fight,
    )


# --- School of War (Wizard) --------------------------------------------------

# Face Your Fear deals an extra 1d10 at the foundation tier. The specialization
# raises it to 2d10 and the mastery to 3d10, neither of which is implemented -
# hence a constant rather than a bare 1, so the level gate has somewhere to go.
FACE_YOUR_FEAR_DICE = 1
FACE_YOUR_FEAR_DIE = 10

@extra_damage("School of War")
def face_your_fear(wizard: Holder, target, roll, fight=None) -> list[DiceGroup]:
    """School of War's *Face Your Fear*.

    SRD: when you succeed with Fear on an attack roll, you deal an extra 1d10
    magic damage.

    A Fear die that beat the Hope die *and* still cleared the Difficulty is a
    narrow band - roughly one attack in four - so this is a spike rather than a
    steady bonus, and it pays out precisely on the rolls that hand the spotlight
    to the GM. That's the feature working as written: the Wizard's consolation
    for a roll that costs the party tempo.

    A critical is not "with Fear" - it's its own outcome and the two dice
    matched - so it doesn't qualify, and asking for the outcome rather than
    comparing the dice keeps that right for free.

    Returns dice rather than a number so they join the attack's own damage roll,
    where they're counted once against the target's thresholds.

    Marked `discardable=False`: a Massive or Powerful weapon throws away the
    lowest of the dice *it* rolled, and this isn't one of them. So the die is
    rolled alongside the weapon's pool and added to the same total, but the
    discard can't reach it.
    """
    if not roll.is_success:
        return []
    if getattr(roll, "outcome", None) is not DualityOutcome.FEAR:
        return []
    return [
        DiceGroup(
            count=FACE_YOUR_FEAR_DICE, sides=FACE_YOUR_FEAR_DIE, discardable=False,
            damage_type=DamageType.MAGIC,
        )
    ]


# --- Assessed, with nothing here for it to touch -----------------------------

no_combat_effect(
    "Heart of a Poet",
    "The Wordsmith's other foundation feature: spend a Hope to add a d4 to an "
    "action roll made to impress, persuade or offend somebody. The d4 is perfectly "
    "representable - the trigger is not. This simulator makes attack rolls and "
    "Spellcast Rolls and no social roll of any kind, so there is nothing for the "
    "feature to attach to. At a table it genuinely does fire mid-fight, on the "
    "Bard talking somebody down; that half of it is what this simulation has no "
    "representation of, rather than the card being small.",
)


# --- Already resolved on the character sheet ---------------------------------
#
# The user's ruling: if a feature modifies a value the sheet carries, the sheet's
# number already includes it. Declared here so both still reach the coverage
# report as assessed rather than looking like work nobody has done.

character_sheet_effect(
    "Unwavering",
    "Stalwart's permanent +1 to damage thresholds. A character sheet carries "
    "its thresholds already resolved, so this is in those numbers - applying it "
    "again at simulation time would count it twice.",
)

character_sheet_effect(
    "Battlemage",
    "School of War's additional Hit Point slot. A sheet states its HP maximum "
    "outright, so the extra slot is already in that number.",
)

character_sheet_effect(
    "Prepared",
    "School of Knowledge's additional domain card. The sheet's loadout is "
    "written out in full and already includes it, so there is nothing left for "
    "this to add.",
)
character_sheet_effect("Stalwart", "The sheet includes +1 to damage thresholds.", effect="Unwavering")
character_sheet_effect("School of War", "The sheet includes the extra HP slot.", effect="Battlemage")
character_sheet_effect(
    "School of Knowledge", "The sheet includes the additional domain card.", effect="Prepared",
)
cover_effect("Stalwart", "Iron Will", Status.MODELLED)
cover_effect("School of War", "Face Your Fear", Status.MODELLED)
cover_effect("School of Knowledge", "Adept", Status.MODELLED)
cover_effect("Beastbound", "Companion", Status.MODELLED, "Command the companion to attack.")

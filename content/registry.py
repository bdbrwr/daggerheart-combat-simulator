"""Register named content's combat hooks and its effect coverage.

Coverage uses four states: Modelled, No effect, Movement, and Insignificant.
A Modelled effect can run during or between fights or be included in the resolved
character sheet. Unknown titles and mechanics that still need implementation
are not coverage states. See the glossary and the effect coverage audit.

Hook registration also records Modelled coverage for the effect it implements.
Use `cover_effect` and `character_sheet_effect` to describe separate effects
of the same content. Legacy hook notes do not determine their coverage.

## One card, one place

Content is defined in the packages listed in `_DEFINITION_PACKAGES`, one module
per grouping, and a piece of content's effect *and* its "should this fire?"
decision both live with it. The rest of the codebase only ever calls the
dispatch functions at the bottom of this file - one per hook point. Nothing
outside these packages may grow a branch that knows a name.

Discovery is lazy and cached: the first lookup imports every module in every
definition package so their decorators and declarations have run.
"""

import importlib
import inspect
import pkgutil
import random
from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable, Iterable, Literal, NamedTuple, Protocol

from content.attack_targets import AttackObject
from content.conditions import AFTER_PC_ACTION, ON_ROLL_WITH_HOPE, ConditionKey
from content.damage_types import IMMUNE, DamageDefense, DamageType, strongest, types_in
from content.names import base_name, canonical, parameter
from content.rolls import defer_failed_spellcast, is_tag_team_roll
from content.attack_preview import AttackPreview
from dice.common import AdvantageState, combined
from dice.damage import mean_damage, roll_damage
from dice.duality import DualityOutcome, HopeDie

# Packages holding content definitions. Adding a content type is adding a line
# here plus the package; nothing else in the codebase changes.
_DEFINITION_PACKAGES = ("domain_cards", "features")


class Status(Enum):
    """The four ways an assessed simulation effect can be represented."""

    MODELLED = "modelled"
    NO_COMBAT_EFFECT = "no effect"
    MOVEMENT = "movement"
    INSIGNIFICANT_COMBAT_EFFECT = "insignificant"

    @property
    def is_dismissed(self) -> bool:
        """Assessed and knowingly not run. Nothing about the fight changes."""
        return self in (
            Status.NO_COMBAT_EFFECT,
            Status.MOVEMENT,
            Status.INSIGNIFICANT_COMBAT_EFFECT,
        )


@dataclass(frozen=True)
class Assessment:
    """What the simulator does with an effect of named content."""

    name: str
    status: Status | None
    source: str = ""
    reason: str = ""
    unmodelled: tuple[str, ...] = ()
    effect: str = ""
    character_sheet: bool = False
    out_of_combat: bool = False
    applies_in_vault: bool = False

    @property
    def is_complete(self) -> bool:
        """Modelled with nothing knowingly left out."""
        return self.status is Status.MODELLED and not self.unmodelled

    @property
    def is_partial(self) -> bool:
        """Modelled, but with declared gaps."""
        return self.status is Status.MODELLED and bool(self.unmodelled)


class Holder(Protocol):
    """The slice of a PC that content touches.

    A Protocol rather than importing PlayerCharacter: characters/ imports this
    package, and the import can't run both ways.
    """

    name: str
    proficiency: int
    major_threshold: int
    severe_threshold: int
    effective_severe_threshold: int
    hp_marked: int
    hp_unmarked: int
    is_near_death: bool
    stress_marked: int
    stress_max: int
    hope_marked: int
    # Both halves of the Hope track, because content has to be able to tell a PC
    # who would gain from a Hope from one already at their cap - Valor's Critical
    # Inspiration hands out Hope and must not spend its one use of the fight on
    # somebody who cannot bank it.
    hope_max: int
    armor_marked: int
    armor_max: int
    armor_unmarked: int
    armor_spendable: int
    traits: dict[str, int]
    spellcast_trait: str
    experiences: list[dict]

    # Everything the sheet names - domain cards, ancestry, community, class,
    # subclass. Dispatch scans all of it, not just the loadout: a community
    # feature reaches into a fight exactly the way a card does, and nothing
    # about the hooks cares which kind of content registered them.
    named_features: list[str]

    level: int

    def spend_stress(self, amount: int = 1) -> bool: ...
    def can_spend_stress(self, amount: int = 1) -> bool: ...

    # Whether the holder is *willing* to pay, as opposed to able to. Both sides
    # answer it and they answer it differently - a PC by the last-slot rule, an
    # adversary by its desperation curve - which is exactly why content asks the
    # holder rather than working it out.
    def will_spend_stress(self, amount: int = 1) -> bool: ...

    # Stress a holder is *made* to mark, as opposed to chooses to pay. The two are
    # different moves and the difference bites: a forced mark that won't fit falls
    # through to HP on the party's side, where a voluntary cost simply cannot be
    # paid. Sage's *Wild Surge* charges one on the way out of the form.
    def mark_stress(self, amount: int = 1) -> None: ...

    def clear_stress(self, amount: int) -> None: ...
    def gain_hope(self, amount: int) -> None: ...
    def can_spend_hope(self, amount: int = 1) -> bool: ...
    def spend_hope(self, amount: int) -> None: ...
    def clear_hp(self, amount: int) -> None: ...

    # Adjust some or all of this holder's traits for the fight. `traits` above is
    # the effective mapping, so a bonus granted here reaches every reader of it -
    # the roll, the dice a Spellcast-trait spell counts, the damage Body Basher
    # reads off Strength. Used by PC features such as Valor's *Full Surge*.
    def gain_trait_bonus(self, amount: int, traits: list[str] | None = None) -> None: ...

    def mark_armor_slot(self, amount: int) -> None: ...
    def clear_armor_slot(self, amount: int) -> None: ...


ArmorSlotPolicy = Callable[[Holder, int], int]


class Interception(NamedTuple):
    """A PC stepping in front of another, and the content that let them."""

    shielder: Holder
    card: str
    armor_for_hit: ArmorSlotPolicy | None = None


class DamagePool(NamedTuple):
    """The dice an attack is about to roll, before anything rolls them.

    Passed to `damage_pool` content so a weapon feature can change the shape of
    the roll rather than only its total - which is the one thing none of the
    other hooks can express. `extra_damage` can add dice but never take one
    away, and Massive and Powerful do both at once: roll an extra die, then
    discard the lowest of the pool.
    """

    dice_groups: list
    drop_lowest: int = 0
    modifier: int = 0


class Fight(Protocol):
    """The slice of a fight in progress that content is allowed to touch.

    Content needs to see the other side, and some of it drains the GM's Fear
    (see SIMULATION-RULES.md on temporary conditions). Declared as a Protocol so
    this package never imports combat/.
    """

    fear: int
    gm_turns: int

    def take_intercepted_attack_armor(self, attacker, target) -> ArmorSlotPolicy | None: ...

    # The adversary taking a spotlight at this very moment, or None - which is
    # what it is for the whole of a PC's spotlight, and between activations on a
    # GM turn. Set by the loop around the activation it is resolving, exactly as
    # `acting_free` is.
    #
    # It exists because damage arrives at a PC without saying who threw it:
    # `take_damage` carries an amount and a type and no attacker, and threading
    # one through would change that signature on both sides of the table and in
    # every stand-in. Content that needs to know *what is hitting me* reads this
    # instead - Arcana's Counterspell needs the attacker's Difficulty to roll
    # against. None is a meaningful answer rather than a gap: damage arriving
    # outside a GM activation is the party's own (On Fire burning its holder),
    # and content asking about an adversary should decline on it.
    spotlighted: object | None
    attack_objects: list[AttackObject]

    @property
    def intact_attack_objects(self) -> list[AttackObject]: ...

    def attack_targeting_is_blocked(self, holder) -> bool: ...
    def cannot_be_targeted(self, holder) -> bool: ...

    def note(self, message: str) -> None: ...
    def acting_freely(self, combatant) -> bool: ...
    def gain_fear(self) -> int: ...
    def can_gain_fear(self) -> bool: ...

    # Paid grants follow the usual Fear cost and GM turn cap; free grants bypass both.
    def grant_activation(self, holder) -> None: ...
    def grant_immediate_activation(self, holder) -> None: ...
    def grant_free_activation(self, holder, *, attack_multiplier: float = 1) -> None: ...
    def queue_free_activation(self, holder) -> None: ...
    def spotlight_attack_multiplier(self, holder) -> float: ...
    def can_buy_another_activation(self, holder) -> bool: ...
    def add_spotlight_hazard(self, targets, on_entry: Callable, *, ends_on_roll: Callable) -> None: ...
    def observe_spotlight_hazard_roll(self, roll) -> None: ...

    def consume_activation(self, holder) -> None: ...
    def apply_condition(self, holder, condition) -> None: ...
    def has_condition(self, holder, name: str) -> bool: ...

    def cannot_react(self, holder) -> bool: ...
    def condition_on(self, holder, name: str): ...
    def conditions_on(self, holder) -> list: ...
    def clear_condition(self, holder, name: ConditionKey) -> None: ...
    def expire_conditions(self, holder, moment: str, *, narrate: bool = False) -> list[str]: ...
    def apply_condition_effects(self, holder, moment: str) -> None: ...
    def finish_action_roll(self, holder) -> None: ...
    def summon(self, adversary) -> None: ...
    def summon_ally(self, combatant) -> None: ...
    def remove(self, adversary) -> None: ...
    def release_conditions_from(self, source) -> list: ...
    def end_granted_conditions(self, source, name: str) -> None: ...
    def is_vulnerable(self, combatant) -> bool: ...
    def is_hidden(self, combatant, *, attack=True) -> bool: ...

    def disadvantaged_on(self, holder, trait: str) -> bool: ...
    def disadvantaged_on_actions(self, holder) -> bool: ...
    def token_count(self, holder, name: str) -> int: ...
    def add_token(self, holder, name: str, cap: int) -> bool: ...
    def set_token(self, holder, name: str, value: int) -> None: ...
    def spend_tokens(self, holder, name: str, amount: int) -> int: ...

    # Pools - tokens belonging to no single combatant, keyed by name alone. See
    # `FightState.pools`; the SRD defines one on p. 94 and the Mechanorb's
    # *Adaptive Tactics* is the first thing that needs one.
    def pool_count(self, name: str) -> int: ...
    def add_to_pool(self, name: str, amount: int = 1) -> int: ...
    def clear_pool(self, name: str) -> None: ...
    def spend_fear(self, amount: int = 1) -> bool: ...
    def can_use_once_per_rest(self, holder, ability: str, long: bool = False) -> bool: ...
    def use_once_per_rest(self, holder, ability: str, long: bool = False) -> bool: ...

    # A coarser limit than either rest, and a separate pair of methods rather than
    # a third flag on the two above - see `combat/session.py`. The Bard's *Rally*
    # is the only caller.
    def can_use_once_per_session(self, holder, ability: str) -> bool: ...
    def use_once_per_session(self, holder, ability: str) -> bool: ...

    @property
    def living_adversaries(self) -> list: ...

    @property
    def defeated_adversaries(self) -> list: ...

    # Off the field but not defeated - see `FightState.removed_adversaries`. It is
    # how content that took something away can find it again, which Codex's Banish
    # needs because the page prints a way back.
    @property
    def removed_adversaries(self) -> list: ...

    @property
    def conscious_party(self) -> list: ...

    # Everybody who started the fight on the party's side, standing or not. Almost
    # all party-wide dispatch scans `conscious_party` instead, on the reading that
    # a caster who has gone down stops maintaining what they cast. This is here for
    # the one hook where that reading is wrong: a Rally Die the Bard handed out
    # before being knocked over is in somebody else's hand, and it does not
    # evaporate because the Bard did. See `use_ally_free_abilities`.
    @property
    def party(self) -> list: ...


_assessments: dict[str, dict[str, Assessment]] = {}
_coverage_members: dict[str, tuple[str, list[str]]] = {}

# Hook tables - one per point where content can reach into a fight. There is no
# "turn action" here on purpose: Daggerheart has no turns, only the spotlight,
# and what moves the spotlight is the outcome of a roll. So content is filed by
# its relationship to rolls and to damage.
#
#   _actions           make the action roll themselves; the outcome can pass the
#                      spotlight, so at most one resolves per spotlight
#   _free_abilities    require no roll, so they can never pass the spotlight
#   _damage_bonuses    add to the damage of a roll already happening
#   _on_hits           fire after an attack has landed
#   _severity_responses / _guards
#                      fire when damage arrives, not when the holder acts
#   _rerolls / _force_rerolls
#                      fire on a roll that has already resolved, and may replace
#                      it. Both are scanned party-wide, not holder-wide
_actions: dict[str, Callable] = {}
_hope_dice: dict[str, Callable] = {}
_tag_team_hope_dice: dict[str, Callable] = {}
_roll_bonuses: dict[str, Callable] = {}
_on_rolls: dict[str, Callable] = {}
_rerolls: dict[str, Callable] = {}
_final_spellcasts: dict[str, Callable] = {}
_final_party_rolls: dict[str, Callable] = {}
_final_party_actions: dict[str, Callable] = {}
_on_hp_marked: dict[str, Callable] = {}
_force_rerolls: dict[str, Callable] = {}
_force_damage_rerolls: dict[str, Callable] = {}
_fight_starts: dict[str, Callable] = {}
_free_abilities: dict[str, Callable] = {}
_ally_free_abilities: dict[str, Callable] = {}
_damage_bonuses: dict[str, Callable] = {}
_weapon_hit_bonuses: dict[str, Callable] = {}
_damage_proficiency: dict[str, Callable] = {}
_extra_damage: dict[str, Callable] = {}
_on_hits: dict[str, Callable] = {}
_severity_responses: dict[str, Callable] = {}
_armor_surcharges: dict[str, Callable] = {}
_adversary_miss_rerolls: dict[str, Callable] = {}
_attack_decoys: dict[str, Callable] = {}
_damage_interceptors: dict[str, Callable] = {}
_severity_increases: dict[str, Callable] = {}
_guards: dict[str, Callable] = {}
_immunities: dict[str, Callable] = {}
_damage_pools: dict[str, Callable] = {}
_activation_limits: dict[str, Callable] = {}
_direct_damage: dict[str, Callable] = {}
_spotlight_costs: dict[str, Callable] = {}
_attack_areas: dict[str, Callable] = {}
_standard_attack_expansions: dict[str, Callable] = {}
_standard_attack_target_modifiers: dict[str, Callable] = {}
_on_damaged: dict[str, Callable] = {}
_difficulty_bonuses: dict[str, Callable] = {}
_standard_damage: dict[str, Callable] = {}
_standard_hit_replacements: dict[str, Callable] = {}
_standard_damage_types: dict[str, Callable] = {}
_on_attacked: dict[str, Callable] = {}
_before_attacked: dict[str, Callable] = {}
_weapon_attack_attempts: dict[str, Callable] = {}
_weapon_hit_deflections: dict[str, Callable] = {}
_on_spotlight: dict[str, Callable] = {}
_ally_on_spotlights: dict[str, Callable] = {}
_adversary_on_spotlights: dict[str, Callable] = {}
_shared_adversary_spotlights: dict[str, Callable] = {}
_ally_damage_bonuses: dict[str, Callable] = {}
_on_stress_marked: dict[str, Callable] = {}
_ally_defeats: dict[str, Callable] = {}
_own_defeats: dict[str, Callable] = {}
_caused_defeats: dict[str, Callable] = {}
_resolved_damage_taken: dict[str, Callable] = {}
_resolved_damage_dealt: dict[str, Callable] = {}
_party_damage_dealt: dict[str, Callable] = {}
_attack_attempts: dict[str, Callable] = {}
_attack_successes: dict[str, Callable] = {}
_resolved_hits: dict[str, Callable] = {}
_target_successes: dict[str, Callable] = {}
_instance_dice: dict[str, Callable] = {}
_attack_roll_bonuses: dict[str, Callable] = {}
_live_difficulty_bonuses: dict[str, Callable] = {}
_party_spotlights: dict[str, Callable] = {}
_adversary_on_damaged: dict[str, Callable] = {}
_reaction_roll_bonuses: dict[str, Callable] = {}
_stress_refusals: dict[str, Callable] = {}
_critical_refusals: dict[str, Callable] = {}
_skip_spotlight: dict[str, Callable] = {}
_spotlight_while_defeated: dict[str, Callable] = {}
_on_party_attack_rolls: dict[str, Callable] = {}
_party_attack_disadvantages: dict[str, Callable] = {}
_party_target_overrides: dict[str, Callable] = {}
_party_roll_conversions: dict[str, Callable] = {}
_attack_advantages: dict[str, Callable] = {}
_attack_advantages_against: dict[str, Callable] = {}
_damage_multipliers: dict[str, Callable] = {}
_damage_resistances: dict[str, Callable] = {}
_ally_damage_resistances: dict[str, Callable] = {}
_damage_die_rerolls: dict[str, Callable] = {}
_condition_refusals: dict[str, Callable] = {}
_ally_on_hits: dict[str, Callable] = {}
_ally_damage_reductions: dict[str, Callable] = {}
_evasion_bonuses: dict[str, Callable] = {}
_incoming_attack_preventions: dict[str, Callable] = {}
_incoming_hit_preventions: dict[str, Callable] = {}
_magical_effect_interrupts: dict[str, Callable] = {}
_incoming_attack_halvings: dict[str, Callable] = {}
_incoming_attack_damage_preventions: dict[str, Callable] = {}
_incoming_attack_damage_responses: dict[str, Callable] = {}
_incoming_attack_hp_responses: dict[str, Callable] = {}


def incoming_attack_damage_prevention(name: str):
    """Register a party defense that negates damage without changing the hit."""
    return _register_hook(_incoming_attack_damage_preventions, name, ())


def prevents_incoming_attack_damage(target, amount, fight) -> bool:
    _discover()
    return any(
        prevent(holder, target, amount, fight)
        for holder, prevent in _party_offers(fight, _incoming_attack_damage_preventions)
    )


def incoming_attack_damage_response(name: str, unmodelled: Iterable[str] = ()):
    """Register a party response after an incoming attack's hit consequences."""
    return _register_hook(_incoming_attack_damage_responses, name, unmodelled)


def apply_incoming_attack_damage(attack, target, fight) -> None:
    _discover()
    for holder, respond in _party_offers(fight, _incoming_attack_damage_responses):
        if holder.is_conscious and not fight.cannot_react(holder):
            respond(holder, attack, target, fight)


def incoming_attack_hp_response(name: str):
    """Register a response for the PC who actually marks HP from an attack."""
    return _register_hook(_incoming_attack_hp_responses, name, ())


def apply_incoming_attack_hp(target, hp, fight) -> None:
    if hp <= 0 or fight is None:
        return
    _discover()
    for respond in _available_hooks(_incoming_attack_hp_responses, target, fight):
        respond(target, hp, fight)


def incoming_attack_halving(name: str):
    """Register a party effect that halves a successful incoming attack."""
    return _register_hook(_incoming_attack_halvings, name, ())


def incoming_attack_halved(attacker, fight, *, preview=False) -> bool:
    _discover()
    return any(
        halve(holder, attacker, fight, preview=preview)
        for holder, halve in _party_offers(fight, _incoming_attack_halvings, shuffled=False)
    )


def magical_effect_interrupt(name: str, unmodelled: Iterable[str] = ()):
    """Register a party reaction that can cancel a whole magical effect."""
    return _register_hook(_magical_effect_interrupts, name, unmodelled)


def interrupt_magical_effect(source, threats, fight) -> bool:
    _discover()
    tried = set()
    for holder, interrupt in _party_offers(fight, _magical_effect_interrupts):
        key = (id(holder), interrupt)
        if key in tried or not holder.is_conscious:
            continue
        tried.add(key)
        if interrupt(holder, source, threats, fight):
            return True
    return False


def incoming_hit_prevention(name: str, unmodelled: Iterable[str] = ()):
    """Register a target's defense that turns a hit into a miss."""
    return _register_hook(_incoming_hit_preventions, name, unmodelled)


def prevents_incoming_hit(target, amount, fight) -> bool:
    if fight is None or amount <= 0:
        return False
    _discover()
    return any(
        prevent(target, amount, fight)
        for prevent in _available_hooks(_incoming_hit_preventions, target, fight)
    )


_adversary_target_overrides: dict[str, Callable] = {}
_help_bonuses: dict[str, Callable] = {}
_damage_die_maximums: dict[str, Callable] = {}
_extra_armor_slots: dict[str, Callable] = {}
_ally_on_rolls: dict[str, Callable] = {}
_ally_extra_damage: dict[str, Callable] = {}
_attack_misses: dict[str, Callable] = {}
_death_move_wards: dict[str, Callable] = {}
_adversary_attack_disadvantages: dict[str, Callable] = {}
_ally_attack_advantages: dict[str, Callable] = {}
_ally_roll_bonuses: dict[str, Callable] = {}
_ally_extra_armor_slots: dict[str, Callable] = {}
_ally_severity_responses: dict[str, Callable] = {}
_ally_on_damaged: dict[str, Callable] = {}
_move_rescinds: dict[str, Callable] = {}
_damage_scalings: dict[str, Callable] = {}
_damage_typings: dict[str, Callable] = {}
_action_roll_advantages: dict[str, Callable] = {}
_spellcast_bonuses: dict[str, Callable] = {}
_attack_failures: dict[str, Callable] = {}
_stress_for_hp: dict[str, Callable] = {}
_armor_for_stress: dict[str, Callable] = {}
_fear_conversions: dict[str, Callable] = {}
_effect_landings: dict[str, Callable] = {}
_targetings: dict[str, Callable] = {}
_damage_floors: dict[str, Callable] = {}
_hp_transfers: dict[str, Callable] = {}

_discovered = False
_discovering = False


# --- Declaring ---------------------------------------------------------------


def armor_surcharge(name: str):
    """Register extra slots required for each armor-based severity reduction."""
    return _register_hook(_armor_surcharges, name, ())


def attack_decoy(name: str):
    """Resolve a target's decoy once, after the final attack comparison."""
    return _register_hook(_attack_decoys, name, ())


def decoy_deflects(target, attacker, hit, fight) -> bool:
    _discover()
    return any(decoy(target, attacker, hit, fight) for decoy in _available_hooks(
        _attack_decoys, target, fight,
    ))


def damage_interceptor(name: str):
    """Offer to receive another adversary's pending hit or damage instance."""
    return _register_hook(_damage_interceptors, name, ())


def damage_recipient(target, fight):
    _discover()
    if fight is None or not any(foe is target for foe in fight.living_adversaries):
        return target
    for protector, offer in _gm_offers(fight, _damage_interceptors):
        if protector is not target and not protector.is_defeated and offer(protector, target, fight):
            return protector
    return target


def armor_reduction_cost(source, fight) -> int:
    if source is None:
        return 1
    _discover()
    return 1 + sum(surcharge(source, fight) for surcharge in _available_hooks(
        _armor_surcharges, source, fight,
    ))


def severity_response(
    name: str, unmodelled: Iterable[str] = (), *, passive=False, attack_only=False,
    uses_armor_cost=False,
):
    """Register content that changes the HP an incoming hit marks.

    Signature: `(holder, amount, hp_to_mark, fight, damage_type) -> int` - the HP
    the hit should now mark. `amount` is the raw damage, so content can key on
    the number rolled rather than on what other reductions have left.

    `damage_type` is a `DamageType` or None, and it is here because the SRD
    restricts several of these to one type: the Stalwart's Iron Will and the
    Guardian's Unstoppable are both "when you take **physical** damage". It is a
    fact about the hit exactly as `amount` and `hp_to_mark` are, so it sits
    beside them rather than being declared on the decorator and filtered inside
    dispatch. Most registrants ignore it.

    **Untyped damage matches no restriction.** A hit that arrives with no type
    satisfies neither "physical only" nor "magic only", which is the same rule
    `resistance_to` follows: missing data can then only ever *fail* to apply an
    effect, never wrongly apply one. Damage should always be typed; where it
    isn't, the gap shows up as nothing happening.

    `fight` may be None: damage can be resolved outside a fight (in a test, say),
    and content that needs per-fight state has to cope with not having it rather
    than assume it's there.
    """

    def decorate(respond):
        respond.passive = passive
        respond.attack_only = attack_only
        respond.uses_armor_cost = uses_armor_cost
        return _register_hook(_severity_responses, name, unmodelled)(respond)

    return decorate


def ally_damage_bonus(name: str, unmodelled: Iterable[str] = (), *, preview=None):
    """Register GM-side content that adds to **another adversary's** damage roll.

    Signature: `(holder, attacker, target, fight) -> int`, where `holder` carries
    the feature and `attacker` is the adversary actually swinging.

    The GM-side twin of `damage_bonus`, which is holder-scoped and so can only
    ever reach the swing of whoever carries it. The Redcap Candlemaker's
    *Torchbearer* is the first thing that needs the other shape - "each Redcap
    adversary within Close range gains a +1 bonus to their damage rolls" belongs
    to the Candlemaker and lands on somebody else's dice.

    **This closes an asymmetry rather than serving one feature.** The party's side
    has had `ally_extra_damage` since Breaking Blow; the GM's side had nothing,
    which is why a Leader could grant an extra activation or Advantage but never a
    damage bonus. Leaders are exactly the role that does this, so expect more
    registrants as tiers 2-4 land.

    Whether the two adversaries are in range is the **feature's** business, not
    this hook's - the area rule answers it, as it answers every other range clause.

    One call site, in `Adversary._damage_for`, beside the holder-scoped
    `total_damage_bonus` it mirrors.
    """

    return _with_preview(_register_hook(_ally_damage_bonuses, name, unmodelled), preview)


def ally_on_spotlight(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that answers an adversary being spotlighted.

    Signature: `(holder, adversary, fight, paid) -> None`, where `paid` says
    whether the GM actually **spent Fear** to buy this spotlight.

    The party-wide counterpart of `on_spotlight`, which is holder-scoped on the
    adversary and so can only ever reach the stat block's own features. Dread's
    *Avatar of Terror* is the first thing on the other side of the table to care:
    "you gain a Hope when the GM spends a Fear to spotlight an adversary within
    Very Close range" is a fact about the GM's *economy* rather than about
    anything the adversary then does, and nothing announced it.

    **`paid` is the whole point of the parameter.** A GM turn's first activation
    costs no Fear, and a spotlight granted by content (the Young Dryad's Voice of
    the Forest) was bought by that feature rather than by the turn's budget - so
    neither of those is the GM spending a Fear, and content keyed on the spend
    must be able to tell. `combat/fight.py` knows because it is the thing paying.

    One call site, in `combat/fight.py`'s GM turn, immediately before the
    activation resolves - so a card can answer the spotlight before whatever the
    adversary does with it.
    """

    return _register_hook(_ally_on_spotlights, name, unmodelled)


def adversary_on_spotlight(name: str, unmodelled: Iterable[str] = (), *, include_shared=False):
    """Register GM-side content that answers **any** adversary being spotlighted.

    Signature: `(holder, adversary, fight, paid) -> None`, where `holder` carries
    the feature and `adversary` is whoever the GM just put up. The two are often
    different, and may be the same - a feature is not excluded from its own
    holder's spotlight.

    **The GM-side mirror of `ally_on_spotlight`**, sharing its one call site in
    `combat/fight.py`. That hook scans the conscious party; `on_spotlight` next
    door is holder-scoped on whoever is acting. Between them there was no way for
    a stat block to hear about *somebody else* taking a spotlight, which is what
    the Harpy's *Toxic Aura* needs: the aura is a standing fact about who is
    near the Harpy, so it is re-drawn as the field moves rather than only on the
    Harpy's own activations.

    **This closes an asymmetry rather than serving one feature**, the way
    `ally_damage_bonus` did for damage. The party could watch the GM's economy and
    the GM could watch nothing at all. Widening `ally_on_spotlight` to scan both
    sides was the alternative and was not taken: the project's precedent is a
    mirror per side, so each hook's docstring can say plainly whose content it is
    and a reader never has to work out which half of a scan a feature belongs to.

    `paid` travels for the same reason it does on the party side - see
    `ally_on_spotlight`. Nothing registered here reads it yet.

    Everything registered is asked and nothing short-circuits: a spotlight is not
    a resource anybody is competing for.
    """

    table = _shared_adversary_spotlights if include_shared else _adversary_on_spotlights
    return _register_hook(table, name, unmodelled)


def on_stress_marked(name: str, unmodelled: Iterable[str] = ()):
    """Register content that answers its holder being **forced** to mark Stress.

    Signature: `(holder, amount, fight) -> None`. Holder-scoped on whoever marked
    it, and asked after the marking has settled - so content keyed on "marks its
    last Stress" sees a full track.

    **Forced only, never voluntary.** It is announced from `mark_stress` and not
    from `spend_stress`, which is the SRD's own distinction and the one
    `Adversary` already keeps: a feature's Stress cost is a choice its holder
    makes, and a Reaction to "when the Warband marks its last Stress" is not
    meant to fire on the Warband spending it. The Elk's *Bolt* and the Grimmling
    Warband's *Cowardly* are the reason it exists, and both are written about
    something being done to them.

    **`fight` may be None, and content must decline on it.** That is not a
    formality here: `Adversary.mark_stress` takes the fight as an optional
    argument, so this fires only where a caller had one to give. Every piece of
    content in the project that forces Stress onto an adversary does, but a stat
    block built and stressed directly in a test does not, and neither would a
    future caller that forgot. Content whose whole answer needs a fight - both of
    today's do, since fleeing means leaving one - simply does nothing there.

    Announced for the *amount asked for*, not the amount that fit. A holder forced
    to mark more Stress than it has left marks one Hit Point instead, per the
    overflow rule that applies on both sides of the table, and content reading
    `stress_unmarked` afterwards can see that for itself.
    """

    return _register_hook(_on_stress_marked, name, unmodelled)


def on_defeated(name: str, unmodelled: Iterable[str] = ()):
    """React to the holder's defeat: `(holder, defeat, fight)`."""
    return _register_hook(_own_defeats, name, unmodelled)


def on_hp_marked(name: str):
    """Observe actual adversary HP marks, before any defeat or revival."""
    return _register_hook(_on_hp_marked, name, ())


def apply_hp_marked(holder, amount, fight):
    if fight is not None and amount:
        _discover()
        for respond in _available_hooks(_on_hp_marked, holder, fight):
            respond(holder, amount, fight)


def on_caused_defeat(name: str, unmodelled: Iterable[str] = ()):
    """React to a defeat the holder caused: `(holder, defeat, fight)`."""
    return _register_hook(_caused_defeats, name, unmodelled)


def on_resolved_damage_taken(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_resolved_damage_taken, name, unmodelled)


def on_resolved_damage_dealt(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_resolved_damage_dealt, name, unmodelled)


def on_party_damage_dealt(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_party_damage_dealt, name, unmodelled)


def on_attack_attempt(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_attack_attempts, name, unmodelled)


def on_attack_success(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_attack_successes, name, unmodelled)


def on_resolved_hit(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_resolved_hits, name, unmodelled)


def on_target_success(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_target_successes, name, unmodelled)


def damage_instance_dice(name: str, unmodelled: Iterable[str] = ()):
    return _register_hook(_instance_dice, name, unmodelled)


def on_ally_defeated(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that answers **another adversary** going down.

    Signature: `(holder, defeated, fight) -> None`, where `holder` carries the
    feature and `defeated` is the adversary that has just been taken out. The
    holder is never the defeated one: use `on_defeated` for its immediate
    reaction. This dispatch runs only after the holder's own reaction window,
    and only if it stayed down.

    The Grimmling Warband's *Cowardly* is the reason - "when the Warband marks its
    last Stress **or an allied Leader is defeated**, roll a d6". Nothing announced
    a defeat: the fight loop notices only that `living_adversaries` has got
    shorter, and `on_damaged` is holder-scoped on whoever took the hit.

    **Which allies count is the feature's business.** This hook says only that
    somebody went down; whether they were a Leader, in range, or of the right kind
    is read off `defeated` by the content, exactly as `ally_damage_bonus` leaves
    range to the area rule.

    Announced on a **transition** to defeat, not on later hits against a body.
    """

    return _register_hook(_ally_defeats, name, unmodelled)


def attack_roll_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that adds to its holder's own attack roll.

    Signature: `(adversary, target, fight) -> int` - the bonus, or 0 to decline.
    Holder-scoped on whoever is swinging, and the answers sum.

    **The GM side's twin of `roll_bonus`, and a separate hook for the reason
    `ally_damage_bonus` was.** That one carries a `trait` and a set of weapon
    feature names, because a PC's swing is a trait rolled with a weapon; an
    adversary has neither, and a registrant there would be handed arguments that
    mean nothing on this side of the table.

    Nothing could say this before. `attack_advantage` grants Advantage rather than
    a number, and the `attack_modifier` override on `Adversary.attack` belongs to a
    *feature* stating what its own attack swings at - neither reaches a passive
    that moves the stat block's ordinary roll. The Panther's *Shadow Stalker*
    ("while *Hidden*, the Panther gains a +2 bonus to its attack rolls") and the
    Mechanorb's *Adaptive Tactics* both need exactly that, which is what makes it
    worth a hook rather than a second override.

    Two call sites, in `Adversary.attack` and `Adversary.area_attack`, so a
    passive reaches a swept attack as readily as a single one. Asked **outside**
    the reroll closure, for the reason `items/weapons.py` works its modifier out
    once: being asked is the commitment, and a forced reroll must not charge for
    it twice.
    """

    return _register_hook(_attack_roll_bonuses, name, unmodelled)


def live_difficulty_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register content that raises its holder's Difficulty **during** a fight.

    Signature: `(adversary, attacker, fight) -> int` - the bonus, or 0 to decline.
    Holder-scoped on whoever is being attacked, and the answers sum.

    **Distinct from `difficulty_bonus` next door, which cannot say this.** That
    hook takes no `fight` on purpose: it is a standing fact about a stat block and
    is resolved into `Adversary.difficulty` once, at spawn, so the four places
    that read Difficulty never have to ask. `Flying (X)` is exactly that shape.

    The Mechanorb's *Hive Mind* is not: "+1 bonus to their Difficulty for each
    other Mechanorb within Close range" is a number that moves as the field
    changes, and resolving it at spawn would freeze it at the count an encounter
    happened to start with - so a swarm reduced to one would keep the bonus it had
    when it was six.

    The exact mirror of `evasion_bonus` on the party's side, which answers the same
    question about a PC being attacked, and asked from the matching place: one call
    site in `items/weapons.py`, where a PC's swing reads the target's Difficulty.
    It is therefore **the party's attacks only** - an adversary never rolls against
    another adversary's Difficulty, and a Reaction Roll's Difficulty is the printed
    number rather than this. Declared as a gap by any content that would want more.

    Asked once per swing and outside the reroll closure, for `attack_roll_bonus`'s
    reason.
    """

    return _register_hook(_live_difficulty_bonuses, name, unmodelled)


def stress_refusal(name: str, unmodelled: Iterable[str] = ()):
    """Register content that stops its holder marking Stress at all.

    Signature: `(holder, amount, fight) -> bool` - True to refuse, in which case no
    Stress is marked and **nothing falls through to a Hit Point either**. The
    Spellbound Armor's *Tireless* is the reason: "the Armor can't be forced to mark
    Stress. When an effect would cause it to mark Stress, the Armor ignores that
    part of the effect."

    That last clause is the whole point of the hook. The Armor prints `Stress: None`,
    so its track is zero-length, and the SRD's overflow rule would turn every forced
    Stress into a Hit Point - which is the opposite of what the page says. Nothing
    could express "ignore it": `condition_refusal` next door refuses a *condition*,
    and a zero-length track is not a refusal, it is a track that is always full.

    Asked from `Adversary.mark_stress`, which is **forced** Stress only. A cost the
    holder chooses to pay goes through `spend_stress` and is unaffected - though an
    adversary with no Stress could never afford one anyway.

    The first answer wins, since Stress is refused once.
    """

    return _register_hook(_stress_refusals, name, unmodelled)


def critical_refusal(name: str, unmodelled: Iterable[str] = ()):
    """Register content on a *target* that denies an attacker their critical bonus.

    Signature: `(holder, attacker, fight) -> bool` - True if a critical hit against
    this holder rolls its damage as an ordinary one. The Waxwork Creation's *No
    Vital Organs* is the reason: "the Creation doesn't take extra damage from
    attacks that critically succeed against it."

    **It denies the bonus, not the critical.** A critical still succeeds regardless
    of Difficulty, which is most of what a natural 20 is worth; what this takes away
    is the maximum-damage-dice bonus that rides on top. Nothing else could say it -
    the three damage-softening hooks all receive a number that already has the bonus
    baked into it, and no amount of subtracting afterwards knows how much of the
    total the critical was.

    Asked in `items/weapons.py`, where a PC's swing decides what to hand
    `roll_damage`. **Content that rolls its own damage is never asked**, and states
    its own critical on the page - the same discriminator `standard_damage_type` and
    `damage_typing` already use to tell a printed attack from a feature's own.

    The first answer wins; a bonus is denied once.
    """

    return _register_hook(_critical_refusals, name, unmodelled)


def reaction_roll_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that adds to its holder's **Reaction Rolls**.

    Signature: `(adversary, fight) -> int` - the bonus, or 0 to decline. Holder-
    scoped on whoever is rolling, and the answers sum.

    `attack_roll_bonus`'s sibling, and the pair of them is the whole of what "a
    bonus to **all** rolls" can mean on this side of the table: an adversary makes
    exactly two kinds of roll, an attack and a Reaction Roll, and nothing reached
    the second. The Rabble Mawb's *Come Back Worse* is the reason - it hands out a
    bonus to all rolls for every time the thing has been killed, and half of that
    would otherwise have quietly done nothing.

    Two hooks rather than one because most content means only the attack: the
    Panther's *Shadow Stalker* is "+2 to its **attack** rolls" and must not follow
    the Panther into a save. Content that really does mean both registers twice,
    which says so where a reader can see it.

    One call site, in `features/adversaries.py`'s `_reaction_roll`, and it reaches
    the **d20 branch only** - a PC's Reaction Roll is Duality Dice plus a trait and
    has the party's own bonus machinery.
    """

    return _register_hook(_reaction_roll_bonuses, name, unmodelled)


def on_party_spotlight(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that answers a **PC** taking the spotlight.

    Signature: `(adversary, pc, fight) -> None`, where `adversary` carries the
    feature and `pc` is whoever is about to act. Scanned across the living
    adversaries, and everything registered is asked with nothing short-circuiting.

    The Phantom's *Fear Aura* is the reason: "a PC who **takes the spotlight**
    within Very Close range of the Phantom must succeed on a Presence Reaction Roll
    (10) or mark a Stress." The trigger is the spotlight arriving, not a roll being
    made, and nothing announced it to the GM's side.

    **The mirror of `on_spotlight` across the table.** That hook fires when an
    *adversary* is spotlighted and is holder-scoped on it; `adversary_on_spotlight`
    widens the same moment to the whole field. This is the third of that family and
    the one pointed at the party's spotlight.

    **Built rather than improvised, which was the user's ruling.** The cheap
    alternative was to register on `convert_party_roll` and return None - it is
    asked when the spotlight roll's outcome is spent. That was declined:
    a hook is meant to name a moment
    somebody at a table would recognise, and a feature filed under a hook that
    means something else cannot be checked against the page. See
    SIMULATION-RULES.md.

    Fired **before** the PC acts, so a Stress marked here is already marked when
    they choose what to do with the spotlight - which is the page read in order.
    It fires whether or not the spotlight goes on to contain a roll.

    One call site, in `combat/fight.py`'s `_take_pc_spotlight`.
    """

    return _register_hook(_party_spotlights, name, unmodelled)


def adversary_on_damaged(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that answers **anyone** having just marked HP.

    Signature: `(holder, target, amount, hp_marked, fight) -> None`, where `holder`
    carries the feature and `target` is whoever took the wound - a PC or another
    adversary. Scanned across the living adversaries; everything registered is
    asked and nothing short-circuits.

    The exact mirror of `ally_on_damaged` on the party's side, and it needs the
    same two call sites that hook's trigger has: one in `PlayerCharacter.take_damage`
    and one in `Adversary.take_damage`, because the Sawtoothed Gillbeast's *Feeding
    Frenzy* triggers on "when a **creature** marks HP" and the user ruled that
    printed noun to reach the GM's own side. A school of Gillbeasts turns on a
    wounded ally exactly as it turns on a wounded PC.

    **Distinct from `on_damaged`**, which is holder-scoped on whoever took the hit
    and so can only ever speak for the wounded combatant's own stat block. Nothing
    let one adversary hear about another being hurt - the same gap
    `on_ally_defeated` closed for defeat, one step earlier.

    Content is expected to check for itself whether this wound is one it has a
    claim on; range is the feature's business, answered by the area rule.
    """

    return _register_hook(_adversary_on_damaged, name, unmodelled)


def severity_increase(name: str, unmodelled: Iterable[str] = ()):
    """Register content that makes an incoming hit mark *more* HP.

    Signature and arguments are `severity_response`'s exactly - `(holder, amount,
    hp_to_mark, fight, damage_type) -> int` - and this is its opposite number:
    that hook is for content that softens a hit, this one for content that
    worsens it. The Construct's `Weak Structure` ("when the Construct marks HP
    from physical damage, they must mark an additional HP") is the first, and the
    shape recurs often enough across the SRD's adversaries to be worth its own
    hook rather than a sign flip inside the softening one. It is also why
    `damage_type` is in the signature; see `severity_response`.

    Two hooks rather than one because the *order* matters and has to be fixed
    somewhere: softening runs first and hardening second, so a hit that armor and
    a domain card absorbed entirely has marked no HP, and content triggering "when
    you mark HP" correctly doesn't fire. Content here is responsible for checking
    `hp_to_mark` itself before adding to it.

    For symmetry `severity_response` would read better as `severity_decrease`.
    It isn't renamed only because five content modules register against the
    current name; that's the state of things rather than a decision anyone made.
    """

    return _register_hook(_severity_increases, name, unmodelled)


def damage_die_reroll(name: str, unmodelled: Iterable[str] = ()):
    """Register content that re-rolls individual dice of a damage roll just made.

    Signature: `(holder, sides, result, fight) -> bool` - whether the die that
    came up `result` on a d`sides` should be rolled again. The Blade card Not
    Good Enough ("when you roll your damage dice, you can reroll any 1s or 2s")
    is the reason it exists.

    **None of the three damage hooks next door can say this.** `damage_bonus`
    moves the total, `extra_damage` adds dice, `damage_pool` reshapes the pool
    before anything is thrown - and all three run *before* the dice are read.
    This one is asked afterwards, per die, which is the only place a rule about
    the number showing on a die can be answered.

    **Each die is offered once.** Content that says yes gets one fresh throw of
    the same size, and the new result is not offered back - "reroll any 1s or 2s"
    is one reroll, not a re-roll-until-happy. A die can therefore come up a 1
    again and stay there.

    The rerolled results replace the originals in the roll, so everything derived
    from them follows: a Massive discard takes the lowest of the *new* values, and
    the critical bonus is untouched because it is computed from the dice sizes.
    See SIMULATION-RULES.md on the ordering.
    """

    return _register_hook(_damage_die_rerolls, name, unmodelled)


def hp_transfer(name: str, unmodelled: Iterable[str] = ()):
    """Register content that moves marked Hit Points onto somebody else.

    Signature: `(holder, target, amount, fight) -> Holder | None` - who should mark
    the Hit Points instead, or None to leave them where they landed. Returning
    `target` itself is the same as declining.

    **The first thing that changes *who* marks a wound.** `severity_response` and
    its neighbours change how many Hit Points a hit is worth, `guard` moves an
    attack onto a different PC before it is rolled, and `stress_instead_of_hp`
    changes which track it lands on - none of them can say "that one, not this
    one" once the marking is happening. The Codex spell *Transcendent Union* is
    the reason it exists.

    Asked party-wide from `PlayerCharacter.mark_hp_and_check_death`, which is the
    one place every route to a marked Hit Point passes through - damage, Stress
    that would not fit, and a feature saying "mark an additional Hit Point"
    outright. So a union bears all three.

    **Recursion terminates because the answer is a function of the state**, not of
    who was asked: the chosen bearer marks through the same path, is offered the
    same choice, and picks itself. Content here must therefore answer with
    somebody it would still answer with when asked about them.
    """

    return _register_hook(_hp_transfers, name, unmodelled)


def damage_floor(name: str, unmodelled: Iterable[str] = ()):
    """Register content the **attacker** carries that puts a floor under a swing.

    Signature: `(attacker, target, fight) -> int` - the least damage this attack
    should deal, or 0 for no floor. The largest floor offered wins; they do not
    sum, since each is a minimum rather than a contribution.

    **The one direction the damage hooks did not reach.** `damage_bonus` and
    `extra_damage` add to a roll before it is read, `damage_scaling` multiplies it,
    and `severity_increase` and `harden_damage` are both scoped to whoever is
    *taking* the hit - so nothing a swinger carried could say "this blow is never
    worth less than that". Blade's *Onslaught* is the reason it exists: "you never
    deal damage beneath a target's Major damage threshold".

    Asked once, after the damage roll is read and before the target takes it, so
    the floor is measured against what was actually rolled. It reaches the number
    the target is dealt and **not** the `DamageRollResult`, which keeps recording
    what the dice said - so a play-by-play line reading off the roll shows the roll
    rather than the floored figure. That is declared as a gap where the content
    registers.

    Expressed as a floor on the **damage** rather than on the Hit Points it marks,
    which is the same thing said the way the pipeline can hear it: flooring at the
    target's Major threshold is exactly "the target always marks a minimum of 2
    Hit Points".
    """

    return _register_hook(_damage_floors, name, unmodelled)


def on_targeted(name: str, unmodelled: Iterable[str] = ()):
    """Register content that answers an adversary aiming an attack at its holder.

    Signature: `(holder, attacker, roll, fight) -> None`. Asked once per adversary
    attack against `holder`, **whether it hit or missed** - the trigger is being
    chosen as the target, not being wounded.

    **The last empty corner of the incoming-attack table.** `before_attacked` and
    `on_attacked` are both asked from `items/weapons.py`, which only ever sees the
    party swinging, and `attack_missed` is asked from the GM turn but only on a
    failure. Nothing announced an adversary simply *attacking* a PC. Splendor's
    *Overwhelming Aura* is the reason it exists - "an adversary must mark a Stress
    when they target you with an attack" - and the Stress is owed on a miss as
    much as on a hit.

    Holder-scoped on whoever was aimed at, and everything registered is asked with
    nothing short-circuiting.

    Asked **after** the attack resolves rather than before, since that is the one
    place the loop knows an attack was actually made - an activation can resolve
    into a feature that attacks nobody. Nothing here can change whether the attack
    landed, so the ordering costs only that a Stress marked by this cannot make its
    holder Vulnerable in time for the attack that provoked it.
    """

    return _register_hook(_targetings, name, unmodelled)


def on_effect_landed(name: str, unmodelled: Iterable[str] = ()):
    """Register content that fires when its holder's action lands without damage.

    Signature: `(holder, target, result, fight) -> None`. Asked only when the
    holder's action roll **succeeded** against `target` and **no damage roll was
    made** - a card that applies a condition, forces a Stress, or shifts a
    Difficulty and stops there.

    **The complement of `on_hit`, and the two never both fire.** That hook is
    asked where an attack rolled damage, so between them they cover every action
    of the holder's that landed on somebody; `attack_failed` covers the ones that
    didn't. Until this existed, a successful action that dealt no damage was the
    one outcome nothing announced, which is why so many cards' docstrings say
    "`on_hit` cannot see a card that succeeds and applies a condition instead".

    Midnight's *Twilight Toll* is the reason it exists - "when you succeed on an
    action roll against them that doesn't result in making a damage roll, place a
    token on this card" - and it is the only content that could not be written
    without it. Note that the card names exactly the gap above, which is a fair
    sign the moment is real rather than an artefact of how this simulator is put
    together.

    Holder-scoped on whoever acted, like `attack_failed` next door, and everything
    registered is asked with nothing short-circuiting: a landed effect is not a
    resource anybody is competing for.

    `result` is the whole `AttackResult` rather than the roll alone, so content can
    read how the action came out as well as that it came out well.
    """

    return _register_hook(_effect_landings, name, unmodelled)


def condition_refusal(name: str, unmodelled: Iterable[str] = ()):
    """Register content that can stop a condition landing on its holder at all.

    Signature: `(holder, condition, fight) -> bool` - True to refuse it, so it is
    never recorded. The condition is passed as the `Condition` record rather than
    by name, since content may want to know who applied it. The Valor card Bold
    Presence ("once per rest when you would gain a condition, you can avoid
    gaining the condition") is the reason it exists.

    **Distinct from `immunity` below, which cannot express it.** That hook is a
    *standing* answer, asked wherever a condition's effect is read - the
    Guardian's Unstoppable turns Vulnerable off for as long as it runs, and the
    condition itself is still sitting there when it stops. This one is asked
    once, at the moment the condition would land, and a refusal is permanent for
    that application. Folding the two together would break Unstoppable: a
    condition applied while it ran would never come back afterwards.

    Because it is asked only when a condition would really land, **being asked is
    the commitment** - content here can spend a per-rest use on the spot without
    checking anything else first.

    Not asked when the holder already carries a condition of that name: a refresh
    is not gaining a condition, and charging a per-rest use for one would spend it
    on nothing.
    """

    return _register_hook(_condition_refusals, name, unmodelled)


def damage_die_maximum(name: str, unmodelled: Iterable[str] = ()):
    """Register content that replaces a rolled damage die with its top face.

    Signature: `(holder, sides, result, fight) -> bool` - whether the die that
    came up `result` on a d`sides` should instead be read as `sides`. The Blade
    card Versatile Fighter ("mark a Stress to use the maximum result of one of
    your damage dice instead of rolling it") is the reason it exists.

    **Neighbour to `damage_die_reroll`, and deliberately not the same hook.**
    That one throws the die again and takes whatever comes up, which is a
    *gamble*; this one sets a known value, which is a *purchase*. Content paying
    a Stress needs to know exactly what it bought, and a reroll cannot promise
    that - a rerolled 1 can come up a 1 again, and the reroll hook's docstring
    says so outright.

    **Asked at most once per damage roll, and only while nothing has claimed
    it.** The card maximises *one* die, so dispatch stops at the first die a
    responder accepts. That makes the order dice are offered in load-bearing, and
    `maximise_damage_dice` offers them worst-first - the die furthest from its own
    top face - so content paying for this gets the most the card can give it.
    Reading which die is furthest from its maximum is arithmetic on numbers the
    player is looking at, not a statistic nobody computes.

    Runs **after** `damage_die_reroll`, so a die Not Good Enough has already
    rescued is judged on its new value. Two cards on one sheet then compose the
    way a table would play them: throw the bad dice again, then buy the worst of
    what is left. See SIMULATION-RULES.md on the ordering.
    """

    return _register_hook(_damage_die_maximums, name, unmodelled)


def extra_armor_slot(name: str, unmodelled: Iterable[str] = ()):
    """Register content that marks further Armor Slots against an incoming hit.

    Signature: `(holder, amount, hp_to_mark, fight, damage_type) -> int` - how
    many *additional* slots to mark, or 0 to decline. The Bone card Brace ("when
    you mark an Armor Slot to reduce incoming damage, you can mark a Stress to
    mark an additional Armor Slot") is the reason it exists.

    **Asked only when a slot has actually been marked**, which is the card's
    trigger read literally. So it never fires against direct damage, and never
    against a hit that arrived at a PC with no slots free - in both of those the
    first slot was not marked, and there is nothing for an additional one to be
    additional to.

    `hp_to_mark` is what the hit costs *after* the free slot, so content can see
    what another slot would buy. Zero means the free slot already took the whole
    hit and a second one would buy nothing.

    The caller marks the slots and takes the same number off `hp_to_mark`,
    clamped to what is actually free and floored at nothing - so content asking
    for more slots than the holder has left is not a way to mark negative HP.

    **Not `severity_response`, which cannot say this.** That hook returns the HP
    a hit should mark and has no way to spend an Armor Slot doing it, so a card
    registered there would soften the hit for free and leave the PC's armor
    untouched - which is most of what Brace costs.
    """

    return _register_hook(_extra_armor_slots, name, unmodelled)


def help_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register content that adds to a roll its holder is *helping* with.

    Signature: `(holder, roller, fight) -> int` - the bonus, or 0 to decline.
    `holder` is the helper, `roller` is the ally taking the action. The Bone card
    Tactician ("when you Help an Ally, they can spend a Hope to add one of your
    Experiences to their roll alongside your advantage die") is the reason.

    Holder-scoped on the **helper**, which is what makes it a hook of its own
    rather than a use of `roll_bonus`. That one is scoped to whoever is rolling,
    and the whole point of this content is that it belongs to somebody else - the
    Experience being lent is the Tactician's, not the roller's.

    Asked once, by `content/help.py`, at the moment a helper has been chosen and
    their Hope spent - so being asked means the help is definitely happening and
    content here may spend the roller's resources on it.
    """

    return _register_hook(_help_bonuses, name, unmodelled)


def immunity(name: str, unmodelled: Iterable[str] = ()):
    """Register content that makes its holder immune to a condition.

    Signature: `(holder, condition, fight) -> bool`. The condition is passed by
    name (see `content/conditions.py`) so that one piece of content can answer
    for several - Unstoppable turns off both Restrained and Vulnerable - without
    the caller learning anything about which content is involved.
    """

    return _register_hook(_immunities, name, unmodelled)


def guard(
    name: str, unmodelled: Iterable[str] = (), *, armor_for_hit: ArmorSlotPolicy | None = None
):
    """Register a guard that can intercept a single-target attack.

    `armor_for_hit(holder, hp_to_mark)` optionally replaces ordinary armor
    spending on that hit. It returns how many available slots to mark.
    """

    register = _register_hook(_guards, name, unmodelled)

    def decorate(handler):
        handler.armor_for_hit = armor_for_hit
        return register(handler)

    return decorate


AttackTargetKind = Literal["creature", "object_allowed", "mixed"]


def action(
    name: str, unmodelled: Iterable[str] = (), *,
    attack_target: AttackTargetKind | None = None,
    preview=None,
):
    """Register content that makes an action roll of its own.

    Signature: `(holder, target, fight) -> AttackResult | None`. Returning None
    declines - the content had its chance and passed, so the PC falls through to
    the next option and ultimately to their weapon. Whether the content is a
    better use of the roll than a weapon attack is its own decision to make.

    Adversary attacks declare whether a creature is required, an object is
    also legal, or the action can resolve into either an attack or an effect.
    With attackable objects in play, a mixed action receives `aim_attack` and
    `aim_effect` callbacks so it can resolve only the type of target it needs.
    An object attack supplies a read-only `preview(holder, target, fight)` that
    returns an AttackPreview or declines with None. Check deterministic
    eligibility here; leave resolution-time rolls to the action.
    """

    register = _register_hook(_actions, name, unmodelled)

    def decorate(handler):
        if (attack_target == "object_allowed") != (preview is not None):
            raise ValueError(f"{name}: only dedicated object attacks require an attack preview")
        if attack_target is not None:
            handler.attack_target_kind = attack_target
        if preview is not None:
            handler.object_attack_preview = preview
        return register(handler)

    return decorate


def attack_target_kind(option: Callable) -> AttackTargetKind | None:
    return getattr(option, "attack_target_kind", None)


def preview_object_attack(
    option: Callable, holder, target: AttackObject, fight: Fight,
) -> AttackPreview | None:
    """Offer only dedicated object attacks, without executing the action."""
    if target.intact and attack_target_kind(option) == "object_allowed":
        return option.object_attack_preview(holder, target, fight)
    return None


def on_fight_start(name: str, unmodelled: Iterable[str] = ()):
    """Register starting state for a holder: `(holder, fight) -> None`.

    Applied after the encounter's opening conditions are set and before the
    first spotlight. Setup does not use a spotlight or its free-ability budget.
    """
    return _register_hook(_fight_starts, name, unmodelled)


def free(name: str, unmodelled: Iterable[str] = ()):
    """Register content that takes effect without any roll.

    Signature: `(holder, fight) -> bool` - whether it fired. It can never pass
    the spotlight, but it does spend from the budget in SIMULATION-RULES.md, so
    returning True has a cost even though no dice were involved.
    """

    return _register_hook(_free_abilities, name, unmodelled)


def ally_free_ability(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that **another PC** spends on their own spotlight.

    Signature: `(holder, actor, fight) -> bool` - whether it fired. `holder`
    carries the content and `actor` is the PC whose spotlight it is, and the two
    are generally different people. Like `free` next door it makes no roll, so it
    can never pass the spotlight, and it spends from the actor's spotlight budget.

    **The party-wide twin of `free`, and nothing else could say it.** That hook is
    holder-scoped, so it only ever fires on the spotlight of the PC whose sheet
    names the content - which is right for the Guardian's *Frontline Tank* and
    exactly wrong for something a PC **hands to somebody else**. The Bard's *Rally*
    is the reason it exists: the Bard gives every ally a Rally Die, and the card
    then says "**a PC** can spend their Rally Die", so the spending belongs to
    whoever is holding one and happens on their turn, not the Bard's.

    **Scanned across the whole party rather than the conscious part of it**, which
    is where this parts company with every other party-wide hook. The others are
    read as a caster maintaining something and correctly lapse when their holder
    goes down; a die already in an ally's hand is not maintained by anybody, and
    losing it because the Bard was knocked over would be a rule nobody wrote.
    Content that really does want the narrower reading checks its own holder.

    Asked once per spotlight, after the actor's own free abilities and from the
    same budget, so a PC cannot cash a die *and* fire two cards of their own.
    """

    return _register_hook(_ally_free_abilities, name, unmodelled)


def _with_projection(register, projection):
    """Attach an optional cost-free forecast without registering a new effect."""
    def decorate(handler):
        handler.projection = handler if projection is True else projection
        return register(handler)

    return decorate


def _with_preview(register, preview):
    def decorate(handler):
        if preview is not None:
            handler.preview = preview
        return register(handler)

    return decorate


class DamageTrigger(Enum):
    BEFORE_ATTACK = "before attack"
    SUCCESS = "successful attack or Spellcast Roll"
    WEAPON_HIT = "successful weapon attack"
    DAMAGE_ROLL = "damage roll"


def damage_bonus(
    name: str, unmodelled: Iterable[str] = (), *, projection=None, preview=None,
    trigger: DamageTrigger | None = None,
):
    """Register content that adds to the damage of an attack already happening.

    Signature: `(holder, target, fight) -> int`. Applied before thresholds, so
    it can change how many HP a hit marks rather than only the number printed.
    A GM-side preview receives `(holder, target, fight, stress_available,
    checks_advantage)` and returns `(expected_bonus, stress_cost)` without
    rolling or spending. `checks_advantage` means the action consults the
    Advantage hook before resolving, which can prepare a bonus on a hit.
    Explicitly staged PC actions select a trigger. Ordinary weapon attacks
    defer success and weapon-hit bonuses until after any deflection.
    """

    register = _with_projection(_register_hook(_damage_bonuses, name, unmodelled), projection)

    def decorate(handler):
        handler.damage_trigger = trigger
        return _with_preview(register, preview)(handler)

    return decorate


def weapon_hit_bonus(name: str):
    """Register a flat, side-effect-free bonus to a successful weapon's pool.

    The hook receives `(holder, weapon)` and is shared by resolution and
    forecasts. It cannot spend resources or depend on an individual recipient.
    """
    return _register_hook(_weapon_hit_bonuses, name, ())


def total_weapon_hit_bonus(holder, weapon) -> int:
    _discover()
    return sum(bonus(holder, weapon) for bonus in _available_hooks(_weapon_hit_bonuses, holder, None))


def damage_proficiency(name: str, unmodelled: Iterable[str] = ()):
    """Adjust Proficiency for damage; optionally observe the whole set of hits."""
    return _register_hook(_damage_proficiency, name, unmodelled)


def damage_proficiency_bonus(holder, fight, *, hits=(), legacy=False):
    _discover()
    return sum(
        hook(holder, hits, fight, legacy=legacy)
        for hook in _available_hooks(_damage_proficiency, holder, fight)
    )


def extra_damage(
    name: str, unmodelled: Iterable[str] = (), *, legacy_proficiency=False, standard_only=False,
    on_landed=None,
):
    """Register content that adds dice to a damage roll that is about to happen.

    Signature: `(holder, target, roll, fight) -> list[DiceGroup]` - the extra
    dice, or an empty list to decline.

    This is the hook for "on a success with Fear, deal an extra 1d10", and it
    exists because neither neighbour can express that. `damage_bonus` is
    consulted before the attack is rolled, so it can't know how the roll came
    out; `on_hit` fires after the damage has already been applied, so anything
    it adds arrives as a second, separate hit and is measured against the
    target's thresholds all over again - which can mark an HP the rules never
    intended.

    Firing here instead means the extra dice are part of the same damage roll,
    so they're counted once, before thresholds, exactly as a bigger weapon die
    would be. Flat bonuses that don't depend on the roll belong on
    `damage_bonus`; this is for dice conditional on the outcome.

    `fight` may be None, as with `severity_response`.
    `on_landed(holder, target, fight)` commits a provisional contribution only
    when at least one recipient survives late hit defenses.
    """

    register = _register_hook(_extra_damage, name, unmodelled)

    def decorate(handler):
        handler.legacy_proficiency = legacy_proficiency
        handler.standard_only = standard_only
        handler.on_landed = on_landed
        return register(handler)

    return decorate


def ally_extra_damage(name: str, unmodelled: Iterable[str] = ()):
    """Register content that adds dice to *any* party member's damage roll.

    Signature: `(holder, attacker, target, roll, fight) -> list[DiceGroup]` - the
    extra dice, or an empty list to decline. Scanned across the conscious party
    rather than across whoever swung, because `holder` and `attacker` are
    generally different PCs. The Midnight card Chokehold is the reason: "when **a
    creature** attacks a target who is Vulnerable in this way, they deal an extra
    2d6 damage".

    **Distinct from `extra_damage` next door, which is holder-scoped.** That one
    fires only for its own holder's attacks, which is right for Forceful Push's
    momentum die. This is for content that marks a *target* and then pays out on
    whoever hits it, and holder-scoping it would mean a Chokehold only ever
    helped the PC who applied it - which is precisely what the card does not say.
    The same argument that gave Parallela `ally_on_hit`.

    Content is expected to check for itself that this attack is one it has a
    claim on - usually by a token placed on the *target*. Every registrant is
    asked about every party attack.

    Joins the same `roll_damage` call as the attack's own dice, so what it adds
    is measured against the target's thresholds exactly once - the whole reason
    `extra_damage` exists rather than dealing a second hit afterwards.
    """

    return _register_hook(_ally_extra_damage, name, unmodelled)


def damage_scaling(name: str, unmodelled: Iterable[str] = ()):
    """Register content that multiplies the damage its **holder** deals.

    Signature: `(holder, target, fight) -> float | None` - the factor, or None to
    decline. Holder-scoped on whoever is swinging, and asked once immediately
    before the damage is rolled, so the answer is passed into `roll_damage` as its
    `multiplier` rather than applied afterwards.

    **The party-side twin of `damage_multiplier`**, which is GM-side and scanned
    across the living adversaries because the Kneebreaker's `I've Got 'Em` belongs
    to a third party. Nothing let a PC scale their *own* damage, which is what
    Splendor's *Smite* is - "double the result of your damage roll".

    **None of the damage hooks next door can say it.** `damage_bonus` and
    `extra_damage` add to the roll, `damage_pool` reshapes the dice before the
    throw, and the two die hooks touch one die each - so all four reach part of a
    damage roll, and doubling has to reach the dice, the flat modifier *and* the
    critical bonus at once. Doubling the dice count instead would land on the same
    mean with a different spread, which is a different card in a game where damage
    becomes HP through threshold bands.

    Factors from several sources multiply together, and `DamageRollResult.total`
    floors the product once at the end - the same arrangement `Adversary._dealt`
    already uses on the other side of the table.

    Being asked is close to the commitment: the damage roll follows immediately,
    so content that spends a charge here has spent it.
    """

    return _register_hook(_damage_scalings, name, unmodelled)


def damage_typing(name: str, unmodelled: Iterable[str] = ()):
    """Register content that changes what type its holder's weapon damage is.

    Signature: `(holder, target, fight) -> DamageType | frozenset | None` - the
    type this hit now deals, or None to decline. Holder-scoped, and the first
    answer wins. Splendor's *Smite* is the reason: "this attack deals magic damage
    regardless of the weapon's damage type".

    **Distinct from `standard_damage_type` next door**, which says the same thing
    for an adversary's printed attack and deliberately takes **no `fight`** - its
    answer is a standing fact about a stat block, and `Adversary.type_of_damage`
    is called from places that have no fight to pass. This one is asked from a
    single place that always has one, and it has to: a charge that is spent or
    unspent is exactly the per-fight state the other hook refuses to carry.

    Asked where a weapon's damage is handed to the target, so it reaches a PC's
    swing and nothing else. Content that rolls its own attack states its own type
    on the page and is never asked - the same discriminator `standard_damage_type`
    uses, and declared as a gap where such content registers.
    """

    return _register_hook(_damage_typings, name, unmodelled)


def stress_instead_of_hp(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that turns HP an adversary would mark into Stress.

    Signature: `(holder, target, hp_to_mark, fight) -> int` - how many of those HP
    the target marks as **Stress** instead, or 0 to decline. Scanned across the
    conscious party, since the content belongs to a PC rather than to the
    adversary it happens to. Grace's *Grace-Touched* is the reason: "when you would
    force a target to mark a number of Hit Points, you can choose instead to force
    them to mark that number of Stress".

    **Read as covering damage**, which is the user's ruling and the whole size of
    the card. "Force a target to mark Hit Points" is not only the handful of
    effects that say "mark an HP" outright - it is every HP the party causes an
    adversary to mark, and damage is how nearly all of that happens. What it does
    *not* reach is HP an adversary spends on its own features (`will_spend_hp`),
    because nobody is forcing that.

    Asked from `Adversary.take_damage`, after both severity hooks and before the
    HP is marked, so it sees what the hit finally costs rather than what it started
    at. The caller marks the Stress, takes the same number off the HP, and reports
    the reduced figure onward - so content keyed on "marks 2 or more HP" correctly
    sees the smaller number.

    Party-side only. It is asked where an *adversary* takes damage and nowhere
    else, since a PC's own Stress track has the SRD's overflow rule on it and
    converting into that would mean marking HP again.
    """

    return _register_hook(_stress_for_hp, name, unmodelled)


def armor_instead_of_stress(name: str, unmodelled: Iterable[str] = ()):
    """Register content letting its holder pay a Stress cost with an Armor Slot.

    Signature: `(holder, amount) -> bool` - whether this holder may substitute.
    Grace's *Grace-Touched* is the reason: "you can mark an Armor Slot instead of
    marking a Stress".

    **No `fight` in the signature**, which is `standard_damage_type`'s reason
    turned to the party's side: the answer is a standing fact about the character
    rather than about the moment, and `PlayerCharacter.spend_stress` is called from
    dozens of places that have no fight to pass. Threading one through every Stress
    cost in the project to answer a yes-or-no question about a sheet would be a
    great deal of machinery for a constant.

    Asked from `PlayerCharacter.will_spend_stress` and `spend_stress`, and **only
    where the standing last-slot rule has already refused** - see
    `_pays_with_armor` there. That scoping is the user's ruling rather than
    anything this hook requires: the substitution unlocks a cost the PC would
    otherwise decline instead of replacing Stress generally, so armor keeps doing
    its job as the damage sponge.

    Being asked is *not* the commitment here, unlike the pre-roll hooks: this is a
    predicate, the caller does the marking, and content must not spend anything
    inside it.
    """

    return _register_hook(_armor_for_stress, name, unmodelled)


def fear_conversion(name: str, unmodelled: Iterable[str] = ()):
    """Register content that stops the GM gaining a Fear from its holder's roll.

    Signature: `(holder, fight) -> bool` - True if the Fear does not arrive, in
    which case **the content is responsible for whatever happens instead**. The
    Midnight card *Midnight-Touched* is the reason: "once per rest, when you have 0
    Hope and the GM would gain a Fear, you can gain a Hope instead", so the card
    banks the Hope itself before returning True.

    The same contract `death_move_ward` keeps, one resource over. Holder-scoped on
    whoever rolled, because that is how the card is written - *your* roll with
    Fear - and the **first** answer wins, since a Fear is denied once.

    Asked from `combat/fight.py`'s `_apply_duality_outcome`, immediately before
    `gain_fear`, which is the one place a PC's roll hands the GM anything.
    `apply_on_roll` fires a step earlier and could not do this: it is told how the
    roll came out and has no way to change what follows.

    **Being asked is the commitment** - the Fear is about to land - so content may
    claim a per-rest use on the spot.

    Note what it is worth on both sides at once: the GM loses the Fear, which is
    most of an extra activation, and the party gains whatever the content hands
    them. Nothing else in the project reaches into the pool from the party's side
    except by paying a condition off it.
    """

    return _register_hook(_fear_conversions, name, unmodelled)


def damage_pool(name: str, unmodelled: Iterable[str] = ()):
    """Register content that reshapes the dice an attack is about to roll.

    Signature: `(holder, weapon, pool, fight, roll) -> DamagePool` - the pool as it
    should now be, or the pool it was given to decline.

    `roll` is the attack roll that landed, or **None** where the damage is not
    coming from an attack at all - Bone's *Rapid Riposte* and Blade's *Glancing
    Blow* both build a weapon's pool with no roll behind it. It is here for the
    reason `extra_damage` takes one, arriving at the other half of the problem:
    Midnight's *Midnight-Touched* adds "the result of your Fear Die" to a damage
    roll, which is a **flat** amount that depends on how the attack came out. Of
    the two hooks that could otherwise answer, `extra_damage` sees the roll and can
    only return dice, and this one carries the flat modifier and could not see the
    roll. Content that doesn't care ignores it, which is all four of the existing
    registrants.

    This is the hook for Massive and Powerful: "roll an additional damage die
    and discard the lowest result". `extra_damage` can add dice but has no way
    to take one back off, and `damage_bonus` only moves the total, so neither
    can say it. Fires after the attack has landed and before the damage is
    rolled, so everything it changes is measured against the target's
    thresholds exactly once.

    Weapon features are the expected caller, which is why `weapon` is in the
    signature - a feature belongs to the thing that has it, and needs to see
    the die it is adding one of.
    """

    return _register_hook(_damage_pools, name, unmodelled)


def activation_limit(name: str, unmodelled: Iterable[str] = ()):
    """Register content that lets its holder take more than one spotlight a turn.

    Signature: `(holder, fight) -> int | None` - how many times this combatant
    may be spotlighted in a single GM turn, or None to decline. The SRD's
    `Relentless (X)` is the reason it exists, and so far the only user.

    This is a *limit*, not a grant: it says how many activations are permitted,
    and the GM still has to be able to afford each one past the first. Nothing
    here charges Fear - `combat/fight.py` already does that for every extra
    activation, and Relentless says to spend Fear as usual.
    """

    return _register_hook(_activation_limits, name, unmodelled)


def spotlight_cost(name: str, unmodelled: Iterable[str] = ()):
    """Register content that makes its holder cost extra Fear to spotlight.

    Signature: `(holder, fight) -> int` - Fear on top of what the GM turn already
    charges. The Cave Ogre's `Ramp Up` ("you must spend a Fear to spotlight the
    Ogre") is the reason: it charges even for the turn's first activation, which
    is otherwise free.
    """

    return _register_hook(_spotlight_costs, name, unmodelled)


def attack_area(name: str, unmodelled: Iterable[str] = ()):
    """Register content that turns its holder's standard attack into an area one.

    Signature: `(holder, fight) -> Range | None` - the band the standard attack
    now sweeps, or None to decline. Ramp Up's "while spotlighted, they can make
    their standard attack against all targets within range" is the case, and it's
    a passive rather than an action: it changes what the ordinary attack *is*, so
    it can't be one option among several or it would only apply half the time.
    The hook only describes the area; attack previews must be able to ask it
    without spending resources, changing state, or rolling for reach.
    """

    return _register_hook(_attack_areas, name, unmodelled)


def expand_standard_attack(name: str):
    """Register a pre-roll Reaction that adds targets to a standard attack."""
    return _register_hook(_standard_attack_expansions, name, ())


def modify_standard_attack_targets(name: str):
    """Register per-target d20 bonuses, sampled once for the whole attack."""
    return _register_hook(_standard_attack_target_modifiers, name, ())


def on_attacked(name: str, unmodelled: Iterable[str] = ()):
    """Register content on a *target* that responds to being successfully attacked.

    Signature: `(holder, attacker, weapon, damage, hp_marked, fight) -> None`. The
    mirror of `on_hit`, which belongs to whoever swung: this belongs to whoever
    was hit, and it fires on a successful attack whether or not any HP was
    marked. The Glass Snake's `Armor-Shredding Shards` ("after a successful
    attack against the Snake within Melee range, the attacker must mark an Armor
    Slot") is the reason it exists, and the attacker's *weapon* is in the
    signature because that clause is the only handle the simulator has on range.

    **Both figures the hit produced are passed**, because the SRD keys features
    on either and this hook is the only one that can also see who swung:

    * `damage` is the total dealt, before the holder's thresholds turned it into
      marked HP. The Minor Chaos Elemental's Magical Reflection needs it - "deal
      damage to the attacker equal to half the damage they dealt".
    * `hp_marked` is what the hit finally cost. The Pirate Captain's
      *Swashbuckler* needs it - "when the Captain marks 2 or fewer HP from an
      attack within Melee range, the attacker must mark a Stress".

    Note the subject of that second one: it is the **Captain** marking HP, not
    the Captain making somebody else mark it. That is how the SRD writes adversary
    features throughout - the stat block's own text is about the stat block.

    Distinct from `on_damaged`, which sees both figures but not who dealt them -
    "the attacker must mark an Armor Slot" needs the attacker. Each hook knew
    half of what these features ask for, which is why this one has grown both.
    """

    return _register_hook(_on_attacked, name, unmodelled)


def before_attacked(name: str, unmodelled: Iterable[str] = ()):
    """Register content on a *target* that fires before an incoming attack is rolled.

    Signature: `(holder, attacker, weapon, fight) -> None`, identical to
    `on_attacked` and belonging to the same combatant - what differs is the
    moment. That hook fires once an attack has succeeded; this one fires before
    the dice are thrown at all, which is where the SRD puts its interrupting
    Reactions: the Harrier's Fall Back is "when a creature moves into Melee
    range to make an attack, you can mark a Stress **before the attack roll**".

    **The attack goes ahead regardless.** The return value is ignored and there
    is no way to say "and it never happens": a Reaction whose fiction is
    stepping out of reach is modelled as the counterattack it comes with, not as
    a veto, because a PC can move within Close range as part of their own action
    and would simply follow. See SIMULATION-RULES.md.

    The attacker's `weapon` is passed for the reason `on_attacked` takes it -
    it is the only handle the simulator has on how far away they were standing.
    """

    return _register_hook(_before_attacked, name, unmodelled)


def deflects_weapon_hit(name: str):
    """Register `(holder, attacker, weapon, fight) -> counter | None`.

    Offer a counter on an ordinary weapon attack before its hit-only bonuses.
    Its `counter(damage)` callback resolves the reaction and returns True if it
    redirects the weapon damage, replacing the hit with a miss.
    """
    return _register_hook(_weapon_hit_deflections, name, ())


def on_weapon_attack_attempt(name: str):
    """Register `(holder, attacker, weapon, fight)` on a committed weapon swing."""
    return _register_hook(_weapon_attack_attempts, name, ())


def death_move_ward(name: str, unmodelled: Iterable[str] = (), *, requires_last_hp=False):
    """Register party content that can stop a PC's death move happening at all.

    Signature: `(holder, target, fight) -> bool` - True if the death move is
    averted, in which case the PC stays conscious and nothing else happens to
    them here. Scanned across the conscious party, since `holder` and `target`
    are generally different PCs: Splendor's *Life Ward* is cast on somebody else.
    The **first** answer wins - a death move is averted once, not twice.

    **Content that averts it is responsible for what happens instead.** Life Ward
    says the target "clears a Hit Point instead", so the card does the clearing
    before returning True. This hook only decides whether `avoid_death` runs.

    Asked before a death move, whether the last HP was marked or a feature
    forced the move directly. Set `requires_last_hp` for the narrower trigger.
    Being asked means the trigger has genuinely happened: a card may spend its
    ward on the spot.

    `fight` may be None, and content should decline on it. That is not a
    formality: HP is marked from several places and only some of them carry a
    fight (see `PlayerCharacter.mark_hp_and_check_death`), so a ward that assumed
    one would raise on the paths that don't.
    """

    register = _register_hook(_death_move_wards, name, unmodelled)

    def decorate(handler):
        handler.requires_last_hp = requires_last_hp
        return register(handler)

    return decorate


def adversary_attack_disadvantage(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that hobbles an **adversary's** attack.

    Signature: `(holder, attacker, target, fight) -> bool` - whether this attack
    is made at Disadvantage. Scanned across the conscious party, since the content
    belongs to a PC rather than to either combatant in the attack. The Valor card
    *Goad Them On* is the reason: a goaded adversary must attack the taunter next
    spotlight, "which they make with disadvantage".

    **The mirror of `party_attack_disadvantage`, pointed the other way across the
    table.** That one is GM-side content hobbling a PC's swing; this is party-side
    content hobbling an adversary's. Neither can be written as the other, and
    `attack_advantage` next door can't say it either - that hook is holder-scoped
    on whoever is attacking, and the whole point here is that the content belongs
    to the other side.

    Folded into the roll with `combined`, so it cancels against a Vulnerable
    target's Advantage rather than overriding it - which is what the SRD does with
    two opposed sources.
    """

    return _register_hook(_adversary_attack_disadvantages, name, unmodelled)


def ally_attack_advantage(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that hands **another PC's** attack Advantage.

    Signature: `(holder, attacker, target, fight) -> AdvantageState | None` - the
    state this content contributes, or None to decline. Scanned across the
    conscious party, since `holder` and `attacker` are generally different PCs.
    The Blade card *Battle Cry* is the reason: "your allies gain advantage on
    attack rolls until you or an ally rolls a failure with Fear".

    **`attack_advantage` next door cannot say this.** That hook is holder-scoped
    on whoever is swinging, so a card registered there only ever helps its own
    owner - which is right for Reckless and precisely wrong for a card whose whole
    point is the people around you. The same argument that gave Parallela
    `ally_on_hit` and Chokehold `ally_extra_damage`, arriving at the attack roll.

    **The last empty corner of the four-way table.** GM-side content could already
    aid an attack on a PC (`attack_advantage_against`) and hobble a PC's swing
    (`party_attack_disadvantage`); party-side content could hobble an adversary's
    swing (`adversary_attack_disadvantage`) and aid its own holder's. Nothing
    could aid an ally's, and this is it.

    Folded into the roll with `combined`, so it cancels against a hobble rather
    than overriding it - the treatment every other source in that fold gets.

    Asked once per swing, immediately before the roll and outside its closure,
    which makes **being asked the commitment**: the contract every pre-roll hook
    keeps, so content spending something here has spent it. Content that means an
    ally's attack rather than anybody's checks `attacker is not holder` itself.

    One call site, in `items/weapons.py`, beside the holder-scoped hook. So it
    reaches a weapon swing and the cards that swing through `attack_with`, and not
    a card that rolls an attack of its own - the gap Reckless already declares.
    """

    return _register_hook(_ally_attack_advantages, name, unmodelled)


def ally_roll_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that adds a flat bonus to **another PC's** attack roll.

    Signature: `(holder, attacker, target, fight, trait) -> int` - the bonus, or 0
    to decline. Scanned across the conscious party and the answers sum, since
    `holder` and `attacker` are generally different PCs. Sage's *Forest Sprites*
    is the reason: "your allies gain a +3 bonus to attack rolls against
    adversaries within Melee range of a sprite".

    **The flat twin of `ally_attack_advantage`.** That hook returns an
    `AdvantageState` and this one returns a number, which is the whole difference -
    Daggerheart's Advantage is a d6 added to a duality roll, so the two are not
    interchangeable and a card printing "+3" cannot be expressed as Advantage.

    **Not `roll_bonus`**, which is holder-scoped on whoever is rolling: registered
    there a card would only ever help its own owner, which is precisely what a
    card written for *your allies* does not do.

    Asked once per swing, immediately before the roll and outside its closure, so
    **being asked is the commitment** - the contract every pre-roll hook keeps.
    Content whose sprites are consumed by granting a benefit spends one here.

    One call site, in `items/weapons.py`, beside the two advantage hooks. So it
    reaches a weapon swing and the cards that swing through `attack_with`, and not
    a Spellcast attack - the same gap Reckless and Battle Cry declare, and the
    narrower reading of "attack rolls" of the two available.

    `trait` is the trait being swung, passed on unchanged for the reason
    `roll_bonus` carries one; no registrant reads it yet.
    """

    return _register_hook(_ally_roll_bonuses, name, unmodelled)


def ally_extra_armor_slot(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that marks further Armor Slots for **another PC**.

    Signature: `(holder, target, amount, hp_to_mark, fight, damage_type) -> int` -
    how many *additional* slots `target` marks, or 0 to decline. Scanned across the
    conscious party and the answers sum. Sage's *Forest Sprites* is the reason: "an
    ally who marks an Armor Slot while within Melee range of a sprite can mark an
    additional Armor Slot".

    **The party-wide twin of `extra_armor_slot`**, and it keeps that hook's
    contract exactly: it is asked **only where a free Armor Slot has actually been
    marked**, so it never fires against direct damage, against a PC with no slots
    free, or against a PC a condition has denied their armor. The caller marks the
    slots and takes the same number off `hp_to_mark`, clamped to what is free.

    Holder-scoping it would mean a sprite conjured by the Druid could only ever
    help the Druid, which is the one PC the card does not name.
    """

    return _register_hook(_ally_extra_armor_slots, name, unmodelled)


def ally_severity_response(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that changes the HP a hit marks on **another PC**.

    Signature:
    `(holder, target, amount, hp_to_mark, fight, damage_type, marked_armor) -> int`
    - the HP the hit should now mark. Scanned across the conscious party, since
    `holder` and `target` are generally different PCs. Splendor's *Shield Aura* is
    the reason: a Stress puts an aura on somebody else, and "when the target marks
    an Armor Slot, they reduce the severity of the attack by an additional
    threshold".

    **The party-wide twin of `severity_response`**, and the last thing the party
    side could not say. `ally_damage_reduction` next door reaches somebody else's
    hit but works on the **raw number**, which is right for a ward rolling 1d8 and
    wrong for a card that moves a *threshold band*: subtracting enough to cross a
    band would also change the figure every other reader sees, so a card keyed on
    "when you take Severe damage" would stop firing.

    `marked_armor` is in the signature and not in its holder-scoped twin's,
    because this hook's first registrant needs it: Shield Aura pays out only when
    its target marked an Armor Slot, and by the time the severity hooks run that
    is over. Content that does not care ignores it.

    Runs **after** `soften_damage` and before `harden_damage`, so it sees what the
    holder's own cards have already left and the ordering rule stays what it was:
    everything that softens gets its say before anything that worsens.
    """

    return _register_hook(_ally_severity_responses, name, unmodelled)


def attack_missed(name: str, unmodelled: Iterable[str] = ()):
    """Register content on a *target* that responds to an incoming attack failing.

    Signature: `(holder, attacker, roll, fight, *, area_miss=None) -> None`.
    Holder-scoped on whoever was swung at: Bone's Redirect is
    "when an attack made against **you** from beyond Melee range
    fails". Nothing is returned - the attack has already missed, and there is
    nothing left to change about it.

    **The third moment in an incoming attack, and the only one that was missing.**
    `before_attacked` fires before the dice, `on_attacked` fires once the attack
    has succeeded, and between them they had no way to say "and if it doesn't".
    A miss is a real trigger in Daggerheart - it is what a Reaction like this one
    is paid for - and until this hook existed it simply went unannounced.

    `roll` is the attack roll that failed, so content can read how it came out.
    `attacker` is the adversary that swung, which is what carries the printed
    range band a card like Redirect has to read.

    For an adversary area attack, each missed PC is offered the final roll against
    their own Evasion after all hits land. `area_miss` carries the damage type
    the attack would have dealt, including feature overrides. It is None for
    other attacks.
    """

    return _register_hook(_attack_misses, name, unmodelled)


def attack_advantage(name: str, unmodelled: Iterable[str] = ()):
    """Register content that grants its holder Advantage on the attack they're making.

    Signature: `(holder, target, fight) -> AdvantageState | None` - the state this
    content contributes, or None to decline. Everything that answers is folded
    together with `dice/common.py`'s `combined`, so Advantage and Disadvantage
    cancel rather than stack.

    Asked once, immediately before the standard attack is rolled, which makes
    **being asked the commitment** - the same contract `hope_die` and `roll_bonus`
    keep. The Jagged Knife Shadow's Cloaked is why: it grants Advantage "until
    after the Shadow's next attack", so it spends its token when consulted rather
    than needing to be told afterwards that the attack happened.

    Only the *standard* attack consults this - on **both sides of the table**.
    For an adversary that is the stat block's printed attack; for a PC it is the
    weapon swing, which is why `items/weapons.py` folds this in alongside the
    hobbles it already asks about. Content that rolls an attack of its own passes
    whatever state it means to roll in, which is usually none, so a card like
    Reckless reaches a swing and not a Grimoire spell - declared as a gap where
    it registers.
    """

    return _register_hook(_attack_advantages, name, unmodelled)


def action_roll_advantage(name: str, unmodelled: Iterable[str] = ()):
    """Register content that grants its holder Advantage on **any** action roll.

    Signature: `(holder, target, fight) -> AdvantageState | None` - identical to
    `attack_advantage` next door, and folded the same way with `combined`, so
    Advantage and Disadvantage cancel rather than stack. The Valor card
    *Inevitable* ("when you fail an action roll, your next action roll has
    advantage") is the reason it exists.

    **Wider than `attack_advantage`, which cannot say this.** That hook is asked
    only where a *standard attack* is rolled - the stat block's printed attack on
    the GM's side, the weapon swing on the party's - so a card registered there
    would hand a Guardian's swing Advantage and leave a Wizard's Spellcast Roll
    untouched. An action roll is either of those, and in Daggerheart it is also
    the unit the spotlight turns on, so a card that names one means both.

    Asked from the two shapes every PC action roll goes through:
    `items/weapons.py`'s `attack_with` and `content/spellcast.py`'s `spellcast`.
    A **Reaction Roll is correctly never offered it** - the SRD's action rolls and
    reaction rolls are different things, and only the first is what this names.

    **Being asked is the commitment**, the same contract `attack_advantage`,
    `hope_die` and `total_roll_bonus` keep: the roll follows immediately, so
    content holding a one-shot grant spends it when consulted rather than needing
    to be told afterwards that the roll happened.

    Two roll sites are outside it, and are declared as gaps where content
    registers: Splendor's *Healing Hands* and Grace's *Invisibility* both call
    `roll_duality` by hand, for the reason recorded at the end of
    `domain_cards/PORTED.md`.
    """

    return _register_hook(_action_roll_advantages, name, unmodelled)


def damage_multiplier(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that multiplies damage dealt to one of the party.

    Signature: `(holder, target, attacker, fight) -> float | None` - the
    multiplier, or None to decline. Scanned across the living adversaries rather
    than across the attacker or the target, because the content belongs to
    neither: the Jagged Knife Kneebreaker's `I've Got 'Em` says creatures **it**
    has Restrained take double damage from attacks by *other* adversaries, so the
    feature is a third party to every attack it changes.

    **A multiplier may be a fraction.** The Young Dryad's `Voice of the Forest`
    buys extra activations for its allies at the price of their attacks dealing
    half damage, which is this hook pointed the other way - and it is the same
    question ("how much of this roll actually lands?") whichever direction it
    moves the number. `Adversary._dealt` floors the product once at the end, so
    a halving of **damage** rounds down. That is not the rule everywhere: halving
    an ability's own quantity rounds *up* (Blade's Glancing Blow takes half a
    Proficiency), which the user ruled separately. See SIMULATION-RULES.md.

    Applied to the damage total before the target's thresholds see it, which is
    what "take double damage" means in a game where damage becomes HP through
    bands - doubling afterwards would double the HP instead, which is a much
    larger and quite different effect. A halving lands in the same place and for
    the same reason.

    Multipliers from several sources multiply together. Nothing in the SRD stacks
    two of these yet; multiplying is the reading that doesn't privilege whichever
    adversary happened to be listed first.
    """

    return _register_hook(_damage_multipliers, name, unmodelled)


def damage_resistance(name: str, unmodelled: Iterable[str] = ()):
    """Register content that makes its holder resistant or immune to a damage type.

    Signature: `(holder, damage_type, fight) -> float | None` - the factor
    incoming damage of that type is multiplied by, or None to decline.
    `content/damage_types.py` names the three answers it can give: `UNREDUCED`,
    `RESISTED` (a half) and `IMMUNE` (nothing gets through).

    **One hook for both**, keyed by the type. Immunity and resistance differ only
    in how much of the hit survives - the SRD writes them as one paragraph - so a
    feature granting both would otherwise have to register twice and a caller
    would have to ask two questions and reconcile the answers. Note this is *not*
    `immunity` above, which is about **conditions**: the names are similar and
    the questions are not, so neither is overloaded onto the other.

    Holder-scoped, because a resistance belongs to whoever is being hit rather
    than to the attack. Dispatch scans the target's own features and takes the
    **strongest single** answer, since "the effects of multiple resistances to the
    same damage type do not stack".

    Applied before the target's thresholds, which is what the SRD says outright -
    so a resistance changes how many HP a hit marks, not just the number rolled.
    """

    return _register_hook(_damage_resistances, name, unmodelled)


def ally_damage_resistance(name: str):
    """Register a party effect granting one type's resistance or immunity.

    The hook receives (holder, target, kind, fight, preview=...) and returns
    RESISTED, IMMUNE or None. Preview must not roll dice or change fight state.
    """
    return _register_hook(_ally_damage_resistances, name, ())


def party_attack_disadvantage(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that hobbles a PC's attack on *somebody else*.

    Signature: `(holder, attacker, target, weapon, fight) -> bool` - whether this
    attack is made at Disadvantage. Scanned across the living adversaries, since
    the content belongs to a third party: the Swarm of Rats' `In Your Face` says
    everyone in Melee of the Swarm has disadvantage attacking anything *other
    than* the Swarm, so the feature belongs to neither the PC swinging nor the
    adversary being swung at.

    **Distinct from `Condition.disadvantage_on`, which cannot express it.** That
    one hobbles a named *trait*, and the trait is the same whichever adversary is
    being attacked - so it can say "disadvantage on Agility Rolls" and cannot say
    "disadvantage on attacks against anyone but me". This hook takes both the
    attacker and the target for exactly that reason.

    The `weapon` is passed for the reason `on_attacked` takes it: it is the only
    handle the simulator has on how far away the attacker was standing.

    Folded into the roll with `combined`, so a PC who would otherwise have
    Advantage comes out even rather than being hobbled outright.
    """

    return _register_hook(_party_attack_disadvantages, name, unmodelled)


def attack_advantage_against(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that hands Advantage to attacks on one creature.

    Signature: `(holder, target, fight) -> bool` - whether attacks made against
    `target` right now have Advantage. Scanned across the living adversaries,
    since the content belongs to a third party: the Shambling Zombie's `Too Many
    to Handle` says "all attacks against that creature have advantage" when the
    Zombie has it surrounded, so the feature belongs to neither the adversary
    swinging nor the PC being swung at.

    **The mirror of `party_attack_disadvantage`, pointed the other way across the
    table.** That one is GM-side content hobbling a *PC's* roll; this is GM-side
    content aiding a roll *against* a PC. Neither can be written as the other:
    `attack_advantage` next door is holder-scoped and can only speak for the
    combatant carrying it, which is exactly what a surrounding feature is not.

    No `weapon` in the signature, unlike its mirror. That one needs it because
    "within Melee range" has to be read off the attacker's reach; this one asks
    about where the *target* is standing relative to the content's holder, which
    the area rule answers without knowing who is swinging.

    Folded into the roll with `combined`, so it cancels against Disadvantage
    rather than overriding it.
    """

    return _register_hook(_attack_advantages_against, name, unmodelled)


def party_target_override(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that decides who a PC attacks this spotlight.

    Signature: `(holder, attacker, fight) -> object | None` - the adversary the
    PC must swing at, or None to decline. Scanned across the living adversaries,
    and the first answer wins: two adversaries both compelling the same PC is not
    a state the SRD has.

    The Weaponmaster's `Goading Strike` is the reason it exists. A Taunt is
    modelled as the PC's target being **fixed to whoever taunted them**, ruled by
    the user rather than read off the page - the printed text gives two different
    durations for the same clause, and pinning the target is what the feature is
    for at a table.

    Asked once, where the party's own targeting rule is asked, so a compelled PC
    never even considers the focus-fire choice. It reaches only the *target*: what
    the PC then does to it - a weapon swing, a domain card - is still theirs.
    """

    return _register_hook(_party_target_overrides, name, unmodelled)


def on_party_attack_roll(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that watches a PC make an attack roll.

    Signature: `(holder, roller, roll, fight) -> None`. Scanned across the living
    adversaries rather than across the roller's own sheet, because the content
    belongs to the other side of the table - the mirror of `force_reroll`, which
    is party content watching an adversary's roll.

    The Head Guard's countdown is the reason it exists: "it ticks down when a PC
    makes an attack roll". Watching only - anything that needs to *change* the
    roll belongs on `convert_party_roll`, which is asked first.
    """

    return _register_hook(_on_party_attack_rolls, name, unmodelled)


def convert_party_roll(name: str, unmodelled: Iterable[str] = ()):
    """Register GM-side content that rewrites how a PC's action roll came out.

    Signature: `(holder, roller, roll, fight) -> DualityRollResult | None` - the
    roll as it should now read, or None to decline. The first conversion offered
    wins, on the same reasoning `remake_action_roll` gives for stopping at one:
    a chain of rewrites off a single trigger is not what any of this content
    describes.

    The Jagged Knife Hexer's Curse is the case - "mark a Stress when that target
    rolls with Hope to make the roll be with Fear instead" - and it is worth
    seeing what that rewrites, because a duality outcome is not just a token: it
    decides whether the PC gains a Hope or the GM gains a Fear, *and* whether the
    party keeps the spotlight. So one Stress here can cost the party their turn.

    Distinct from `on_party_attack_roll`, which only watches. Kept separate for
    the reason `severity_response` and `on_damaged` are separate: one is asked
    while an outcome is still being settled, the other after it is.
    """

    return _register_hook(_party_roll_conversions, name, unmodelled)


def skip_spotlight(name: str, unmodelled: Iterable[str] = ()):
    """Register content that takes its holder's spotlight away before they act.

    Signature: `(holder, fight) -> bool` - True to spend the activation on
    nothing. The Green Ooze's `Slow` is the reason it exists: "when you spotlight
    the Ooze and they don't have a token, they can't act yet - place a token and
    describe what they're preparing to do."

    Distinct from every other way a spotlight can come to nothing. An `action`
    that declines simply lets the next option try, and the standard attack never
    declines, so a spotlight always resolves into *something*; this is the hook
    for content that says it resolves into nothing at all. And it is not
    `on_spotlight`, which fires on the spotlight arriving and cannot refuse it.

    **Being asked is the commitment**, the same contract `attack_advantage` and
    `hope_die` keep: it is consulted exactly once per activation, so content that
    alternates can flip its own token here rather than needing something
    afterwards to notice the spotlight happened.

    The activation is still spent, and the Fear it cost is still gone - the GM
    turn charges before the adversary is asked what it does. That is the whole
    weight of the feature.
    """

    return _register_hook(_skip_spotlight, name, unmodelled)


def spotlight_while_defeated(name: str, unmodelled: Iterable[str] = ()):
    """Register content that lets its holder be spotlighted after being defeated.

    Signature: `(holder, fight) -> bool` - whether the GM may still spend a
    spotlight on this combatant now that it is down. False, and nothing else in
    the loop changes: a defeated adversary is not in `living_adversaries`, so it
    cannot be targeted, does not count toward victory, and is never picked.

    The Skeleton Warrior's `Won't Stay Dead` is the reason it exists: "when the
    Warrior is defeated, you can spotlight them and roll a d6. On a result of 6,
    if there are other adversaries on the battlefield, the Warrior re-forms with
    no marked HP." The spotlight is what buys the roll, so the feature is
    unreachable unless something can offer a defeated combatant one.

    **Permission only.** It says the GM *may* spotlight them; the turn still
    charges its usual Fear for every activation past the first and the spotlight
    still counts against the party size + 1 cap, exactly as `Relentless (X)`'s
    extra activations do. Nothing here reaches around the budget.

    What happens once the spotlight arrives is the content's own business, and it
    is expected to answer `on_spotlight` (to do the thing) and `skip_spotlight`
    (to spend the activation on nothing when it didn't work). This hook only
    decides who is on the GM's list.
    """

    return _register_hook(_spotlight_while_defeated, name, unmodelled)


def on_spotlight(name: str, unmodelled: Iterable[str] = ()):
    """Register content that fires whenever its holder takes the spotlight.

    Signature: `(holder, fight) -> None`. Not an action and not a choice: it runs
    before the holder picks what to do, and it can't decline the spotlight or
    take it. The Glass Snake's Spitter Die - "when the Snake is in the spotlight,
    roll this die" - is the case, and it keeps rolling every spotlight for the
    rest of the fight however the Snake spends them.

    Deliberately not an `action`: an action is one of the things a spotlight can
    be spent on, and exactly one of them resolves. This is something that happens
    *to* the spotlight, so it neither competes with the standard attack nor
    consumes it.
    """

    return _register_hook(_on_spotlight, name, unmodelled)


def standard_damage(name: str, unmodelled: Iterable[str] = (), *, preview=None):
    """Register content that replaces the dice its holder's *standard* attack rolls.

    Signature: `(holder, target, roll, fight) -> tuple[list[DiceGroup], int] | None`
    - the dice and flat modifier to roll instead of the printed ones, or None to
    decline. `roll` is the attack roll that has just landed, passed for the same
    reason `extra_damage` takes one: the SRD writes swaps conditional on *how*
    the attack came out, and the Jagged Knife Shadow's Backstab ("when the Shadow
    succeeds on a standard attack that **has advantage**") is the first. Content
    that only cares who is being hit ignores it. The SRD writes this shape often: the Giant Mosquitoes' `Horde (X)`
    ("their standard attack deals 1d4+1 instead") and the Dire Wolf's `Pack
    Tactics` ("deal 1d6+5 instead of their standard damage") are the first two,
    and one hook serves both.

    **Only the printed attack.** A feature that hits with dice of its own - the
    Bear's Bite at 3d4+10 - passes them explicitly and is never asked, which is
    right: "instead of their standard damage" says nothing about a different
    attack the same adversary might make.

    Asked from inside the damage roll, so by the time it runs the attack has
    already landed. That matters for content whose trigger is a *successful*
    standard attack - Pack Tactics hands the GM a Fear, and asking before the
    roll would pay out on a miss.
    The read-only `preview(holder, target, fight, advantage)` instead returns
    `(chance, dice_groups, modifier)` or None, without sampling a roll. The
    target can be the first PC hit by a shared area attack aimed at an object.
    """

    return _with_preview(_register_hook(_standard_damage, name, unmodelled), preview)


def standard_damage_type(name: str, unmodelled: Iterable[str] = ()):
    """Register content that changes what type its holder's *standard* attack deals.

    Signature: `(holder) -> DamageType | frozenset | None` - the type the printed
    attack now deals, or None to decline. The Spellblade's `Arcane Steel` is the
    reason: "damage dealt by the Spellblade's standard attack is considered both
    physical and magic", which nothing else could say.

    **Only the printed attack**, exactly like `standard_damage` next door: a
    feature that rolls damage of its own states its own type on the page and is
    never asked, so the Construct's Death Quake stays magic out of a physical
    stat block whatever else that stat block carries.

    No `fight` in the signature, for `difficulty_bonus`'s reason turned around:
    this one *does* run during a fight, but the answer is a standing fact about
    the stat block rather than about the moment, and `Adversary.type_of_damage`
    is called from several places that have no fight to pass.
    """

    return _register_hook(_standard_damage_types, name, unmodelled)


def difficulty_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register content that raises its holder's Difficulty.

    Signature: `(holder) -> int` - the bonus. **Resolved once, at spawn time**,
    and added into `Adversary.difficulty`; it is never consulted during a fight,
    which is why this is the one hook with no `fight` in its signature.

    That is deliberate. Difficulty is read in four places that have no fight to
    dispatch with - `items/weapons.py`, `content/aoe.py`'s `area_difficulty` and
    `targets_beaten`, and `features/classes.py`'s Hold Them Off - and threading a
    fight through all of them to move a number by 2 would be a great deal of
    machinery for a constant. Resolving it into the stat block means every reader
    is already correct without knowing this hook exists, which is the same
    arrangement character sheets use for their own resolved values.

    The cost is that a bonus the SRD qualifies - Flying is "*while* flying" -
    can't switch off mid-fight. The qualifier moves to the author instead: the
    number is written on the stat block, so an adversary airborne half the time
    is written with half the bonus. Over a high-N run those come to the same
    place, and the knob is in the JSON where it can be tuned per adversary.
    """

    return _register_hook(_difficulty_bonuses, name, unmodelled)


def on_damaged(name: str, unmodelled: Iterable[str] = ()):
    """Register content that fires when its holder has just taken damage.

    Signature: `(holder, amount, hp_marked, fight, marked_armor, damage_type) -> None`.
    Distinct from `severity_response` and `severity_increase`, which are asked
    *while* a hit is being worked out and return the HP it should cost. This
    fires afterwards, when the marking is done, for content that reacts rather
    than adjusts - the Acid Burrower spraying blood on a Severe hit, the
    Construct exploding on its last HP.

    Both the raw `amount` and the `hp_marked` it came to are passed, because the
    SRD triggers on both kinds: "takes Severe damage" is about the number rolled,
    "marks 2 or more HP" is about what it cost.

    `marked_armor` says whether an **Armor Slot went in against this hit**, and it
    is here because Valor's *Valor-Touched* triggers on the absence of one: "when
    you mark 1 or more Hit Points **without marking an Armor Slot**, clear an Armor
    Slot". Nothing else could answer it - by the time this hook runs the marking is
    over, and reading `armor_unmarked == 0` afterwards gets it wrong for direct
    damage, where slots are free and none was spent.

    **Always False on the GM's side**, since adversaries have no Armor Slots at
    all. Defaulted on every registrant, so the ten adversary features and the two
    party cards that ignore it were untouched when it was added.

    `damage_type` is the `DamageType` the hit arrived with, or None, and it is
    here for the reason `severity_response` gives for carrying one: the type is a
    fact about the hit exactly as `amount` and `hp_marked` are, and the SRD keys
    plenty of content on it. Midnight's *Spellcharge* is the first registrant that
    needs it - "when you take **magic** damage, place tokens equal to the number
    of Hit Points you marked" needs the type *and* the settled figure, and this is
    the only hook that has both. Reading the type off `fight.spotlighted`'s
    printed attack instead would be wrong for any feature that states its own,
    which is the same inference `marked_armor` was added to avoid.

    **Untyped damage matches no restriction**, the rule every type-carrying hook
    follows: a hit with no type satisfies neither "physical only" nor "magic
    only", so missing data can only ever fail to fire something.
    """

    return _register_hook(_on_damaged, name, unmodelled)


def ally_on_damaged(name: str, unmodelled: Iterable[str] = ()):
    """Register content that fires when *any* party member has just taken damage.

    Signature: `(holder, target, amount, hp_marked, fight) -> None`. Scanned across
    the conscious party rather than across whoever was hit, because `holder` and
    `target` are generally different PCs. The Codex spell *Sigil of Retribution* is
    the reason: it accumulates a die every time the marked adversary "deals damage
    to **you or your allies**", so a Wizard's card has to hear about a hit landing
    on the Guardian.

    **Distinct from `on_damaged` next door, which is holder-scoped.** That one
    fires only for its own holder's wounds, which is right for the Acid Burrower
    spraying blood and for Grace's *Never Upstaged* - both are about what happened
    to *me*. Holder-scoping this one would mean a sigil only ever charged off hits
    the caster personally took, which is precisely what the card does not say.

    Fired from the same place `apply_on_damaged` is, immediately after the marking
    is done, and with the same two figures for the same reason: the SRD triggers on
    the number rolled and on what it cost, and each registrant reads the one its own
    text names.

    **Who dealt the damage is not in the signature.** Damage arrives at a PC without
    an attacker attached - see the `Fight` protocol's `spotlighted` - so content that
    needs to know reads that, and declines when nothing is spotlighted because the
    damage is then the party's own.

    Party-side only. It is asked where a *PC* takes damage and nowhere else, since
    the party is the "you or your allies" every registrant means.
    """

    return _register_hook(_ally_on_damaged, name, unmodelled)


def direct_damage(name: str, unmodelled: Iterable[str] = ()):
    """Register content whose holder's attacks can't be softened by an Armor Slot.

    Signature: `(holder, fight) -> bool`. The SRD's direct damage, which the Cave
    Ogre's `Bone Breaker` grants for every attack it makes. A predicate rather
    than a flag on the stat block, because content is where the answer belongs
    and because a feature may well want to say "only on a critical" one day.
    """

    return _register_hook(_direct_damage, name, unmodelled)


def on_hit(name: str, unmodelled: Iterable[str] = (), *, accepts_objects: bool = False):
    """Register content that fires after an attack has landed.

    Signature: `(holder, target, result, fight) -> None`. For content that
    extends a successful attack rather than being an attack of its own.
    Target-independent effects can opt in to hits against objects.
    """

    register = _register_hook(_on_hits, name, unmodelled)

    def decorate(handler):
        if accepts_objects:
            handler.accepts_objects = True
        return register(handler)

    return decorate


def ally_on_hit(
    name: str, unmodelled: Iterable[str] = (), *, copies_attack=False,
):
    """Register content that responds to *any* party member's landed attack.

    Signature: `(holder, attacker, target, result, fight) -> None`. Scanned across
    the conscious party rather than across whoever swung, because `holder` and
    `attacker` are generally different PCs - the same arrangement `reroll` and
    `force_reroll` already use for content that reaches somebody else's roll.

    **Distinct from `on_hit` next door, which is holder-scoped.** That one fires
    only for its own holder's attacks, which is right for Whirlwind: a Guardian's
    card has no business firing off a Ranger's bow. This is for content a PC
    *puts on* somebody else - the Book of Sitil's Parallela hangs on an ally and
    resolves the next time **they** attack - and holder-scoping it would mean the
    spell only ever worked when cast on yourself.

    Fires on a landed attack, from the same call site as `apply_on_hit`, so
    content here sees a hit and never a miss.

    Content is expected to check for itself that the attack belongs to it -
    usually by a token placed on the attacker when the spell was cast. Every
    registrant is asked about every party attack.

    Copy effects also opt into individual hits that resolve before the
    spotlight's returned attack, such as a Beastbound companion's bite.
    """
    register = _register_hook(_ally_on_hits, name, unmodelled)

    def decorate(handler):
        if copies_attack:
            handler.copies_attack = True
        return register(handler)

    return decorate


def adversary_target_override(name: str, unmodelled: Iterable[str] = ()):
    """Register party content that decides who an adversary swings at.

    Signature: `(holder, adversary, fight) -> object | None` - the PC the
    adversary must attack, or None to decline. Scanned across the conscious
    party, since the content belongs to the PC who cast it rather than to the
    adversary it is on. The first answer wins.

    **The exact mirror of `party_target_override`**, which is the GM's side of
    the same idea: that hook is a Weaponmaster's Taunt fixing a PC's target, and
    this is Grace's *Enrapture* fixing an adversary's. The two are kept apart
    rather than merged because they are asked in different places, of different
    lists, on behalf of different sides - and because a single hook would let
    party content compel a PC, which nothing should.

    It reaches only the *target*. What the adversary then does to that PC - its
    standard attack, an Action feature - is still the GM's.
    """

    return _register_hook(_adversary_target_overrides, name, unmodelled)


def evasion_bonus(name: str, unmodelled: Iterable[str] = ()):
    """Register content that raises its holder's Evasion against an incoming attack.

    Signature: `(holder, attacker, fight) -> int` - the bonus, or 0 to decline.
    Holder-scoped: Evasion belongs to whoever is being swung at.

    **Evasion was a fixed number until this existed.** A sheet carries it already
    resolved and `Adversary.attack` read it straight off, so nothing could change
    it mid-fight - which is why the Bone card *Ferocity* ("increase your Evasion
    by the number of Hit Points they marked") had nowhere to put its effect.

    **Asked once per attack, outside the roll's closure**, which makes being asked
    the commitment - the same contract `total_roll_bonus` keeps and for the same
    reason. Ferocity's bonus lasts "until after the next attack made against
    you", so it is consumed when consulted; asking again inside a forced reroll
    would spend it twice on one attack.

    In `Adversary.area_attack`, each target's effective Evasion is fixed once
    and reused for the shared roll, any replacement, and that target's check.
    """

    return _register_hook(_evasion_bonuses, name, unmodelled)


def incoming_attack_prevention(name: str):
    """Register a target's defense before an incoming Attack Roll."""
    return _register_hook(_incoming_attack_preventions, name, ())


def prevents_incoming_attack(target, fight) -> bool:
    _discover()
    return any(
        prevent(target, fight)
        for name in target.named_features
        if (prevent := _available_hook(_incoming_attack_preventions, name, target, fight))
        is not None
    )


def ally_damage_reduction(
    name: str, unmodelled: Iterable[str] = (), *, passive=False,
):
    """Register party content that subtracts from the raw damage a PC is taking.

    Signature: `(holder, target, amount, fight, damage_type) -> int` - how much to
    take off the number, or 0 to decline. Scanned across the conscious party,
    since `holder` and `target` are generally different PCs: Arcana's *Rune Ward*
    is the Wizard's trinket held by somebody else, and the ally who spends the
    Hope is not the one whose sheet the card is on.

    **The first hook that reaches the damage number itself**, and none of the
    three next to it can say what this says. An Armor Slot and `severity_response`
    both work in *thresholds*, moving how many HP a hit marks; `damage_multiplier`
    scales the number but cannot subtract a flat amount. "Reduce incoming damage
    by 1d8" is arithmetic on the raw total, and it lands **before the thresholds
    are read** - so it can drop a hit a whole band, or below 1 and away entirely.

    Applied after any resistance has halved the hit, which is the order the SRD
    fixes for resistance ("before comparing it to their Hit Point Thresholds")
    and the conventional one for a multiplier followed by a subtraction.

    Every registrant is asked and the reductions sum. Content decides for itself
    whether it has a claim on this particular PC - usually by a token saying who
    is carrying the thing.

    A holder-scoped twin would suit an adversary that reduces its own incoming
    damage (the Fallen Warlord's *Faltering Armor* is written that way). Nothing
    needs one yet, so there isn't one.
    """

    def decorate(reduce):
        reduce.passive = passive
        return _register_hook(_ally_damage_reductions, name, unmodelled)(reduce)

    return decorate


def hope_die(name: str, unmodelled: Iterable[str] = (), *, action_only=False):
    """Register content that changes the size of the Hope Die.

    Signature: `(holder, fight) -> int | None` - the die to roll instead of a
    d12, or None to decline. `roll_duality` already takes a `hope_die` size, so
    nothing in dice/ needs to change for this.

    Unlike the other hooks, being asked *is* the commitment: the roll follows
    immediately, so content that spends a per-rest use here has genuinely spent
    it. Content that wants to be choosier should decline before claiming.
    """

    def decorate(swap):
        swap.action_only = action_only
        return _register_hook(_hope_dice, name, unmodelled)(swap)

    return decorate


@dataclass(frozen=True)
class HopeDieOffer:
    sides: int
    priority: int = 0
    commit: Callable[[], object] | None = None


def tag_team_hope_die(name: str):
    """Offer a Tag Team Hope Die without spending anything until selected."""
    return _register_hook(_tag_team_hope_dice, name, ())


def roll_bonus(name: str, unmodelled: Iterable[str] = (), *, projection=None):
    """Register content that adds to an action roll before it's made.

    Signature: `(holder, target, fight, trait) -> int`. Like `hope_die`, being
    asked is the commitment - the roll follows immediately - so content that
    spends a resource here has genuinely spent it.

    `trait` is which of the holder's traits the roll is being made with, and it
    is here for the reason `damage_pool` grew a `roll`: the SRD writes bonuses
    that apply to one kind of roll rather than to all of them, and Sage's
    *Sage-Touched* ("double your Agility or Instinct on a roll that uses that
    trait") cannot be written at all without knowing which. Every call site names
    it; content that doesn't care ignores it, which is all four of the existing
    registrants.

    **Duality rolls only**, and that is not a restriction so much as where this
    hook already lived: it is asked from the PC-side roll sites and nowhere else,
    and an adversary's d20 has no trait behind it to name. Defaulted on each
    registrant, so a caller that has nothing to say passes nothing.
    """

    return _with_projection(_register_hook(_roll_bonuses, name, unmodelled), projection)


def spellcast_bonus(name: str, unmodelled: Iterable[str] = (), *, projection=None):
    """Register content that adds to a **Spellcast Roll** and to nothing else.

    Signature: `(holder, target, fight) -> int` - the bonus, or 0 to decline.
    Identical to `roll_bonus` next door in everything but where it is asked, and
    that is the whole of why it exists. Arcana's *Arcana-Touched* grants "+1 bonus
    to your Spellcast Rolls", and `total_roll_bonus` is consulted from both
    `items/weapons.py` and `content/spellcast.py` with nothing to tell the two
    apart - so a card registered there would quietly add the bonus to a Wizard's
    Broadsword as well.

    One call site, in `content/spellcast.py`, which is the one shape a Spellcast
    Roll takes. Content whose text says *action roll* or *attack roll* belongs on
    `roll_bonus`; only content that names the Spellcast Roll specifically belongs
    here.

    **Being asked is the commitment**, the contract every pre-roll hook keeps: the
    roll follows immediately and a reroll re-makes the dice without asking again,
    so content spending a resource here has spent it. Hooks that read the roll
    after the dice can check `DualityRollResult.is_spellcast` directly.

    Two Spellcast Rolls sit outside it and are declared as gaps where content
    registers: Splendor's *Healing Hands* and Grace's *Invisibility* both roll
    `roll_duality` by hand against a flat printed Difficulty.
    """

    return _with_projection(_register_hook(_spellcast_bonuses, name, unmodelled), projection)


def attack_failed(name: str, unmodelled: Iterable[str] = ()):
    """Register content on an **attacker** that responds to their own attack failing.

    Signature: `(holder, target, roll, fight) -> None`. Holder-scoped on whoever
    swung, which is how the SRD writes it: the Blade card Glancing Blow is "when
    **you** fail an attack". Nothing is returned - the attack has already missed,
    and there is nothing left to change about it.

    **Not `attack_missed` next door, which is its mirror.** That hook belongs to
    whoever was *swung at* - Redirect and Rapid Riposte both answer an attack that
    failed against *you* - and is asked from the GM turn. This one belongs to the
    swinger and is asked from `items/weapons.py`, where a PC's attack roll comes
    up short. The two are one word apart in English and opposite in every other
    respect, so neither is folded into the other.

    Asked from the one place a PC's weapon attack resolves, so it reaches a swing
    and a card that swings through `attack_with` - Forceful Push, Boost - and not
    a Spellcast attack, which rolls its own damage and never comes back here. That
    last is declared as a gap where content registers.

    `roll` is the attack roll that failed, so content can read how it came out.
    Content that deals damage here is dealing it **outside** an AttackResult, so
    the play-by-play still reports the attack as a miss; that too is declared
    where it registers.
    """

    return _register_hook(_attack_failures, name, unmodelled)


def on_roll(name: str, unmodelled: Iterable[str] = ()):
    """Register content that responds to how an action roll came out.

    Signature: `(holder, roll, fight) -> None`. Fires after the roll resolves,
    for content keyed on rolling with Fear, failing, or critting.
    """

    return _register_hook(_on_rolls, name, unmodelled)


def ally_on_roll(name: str, unmodelled: Iterable[str] = ()):
    """Register content that responds to *any* party member's action roll.

    Signature: `(holder, roller, roll, fight) -> None`. Scanned across the
    conscious party rather than across whoever rolled, because `holder` and
    `roller` are generally different PCs. The Valor card Lean on Me ("when you
    console or inspire an ally who failed an action roll, you can both clear 2
    Stress") is the reason it exists.

    **Distinct from `on_roll` next door, which is holder-scoped.** That one fires
    only for its own holder's rolls, which is right for a card keyed on how *your*
    roll came out. This is for content whose trigger is somebody else's roll, and
    holder-scoping it would mean the card only ever fired on the consoler's own
    failures - which is precisely the roll the card is not about.

    **Not `reroll`, either**, though that hook is also party-wide and also sees
    another PC's roll. It exists to *replace* a roll and its contract is that the
    first offer wins and the rest are never asked; content that only wants to
    watch would have to decline in a way that still had side effects, which is the
    one thing every hook here forbids. Watching and rewriting are kept apart for
    the reason `on_party_attack_roll` and `convert_party_roll` are.

    Fires once per action roll, from the same place `on_roll` does - after any
    GM-side conversion, so every registrant reads the roll the fight actually
    used. Content is expected to check `holder is not roller` itself if it means
    an ally's roll rather than anybody's.
    """

    return _register_hook(_ally_on_rolls, name, unmodelled)


def reroll(name: str, unmodelled: Iterable[str] = (), *, limited_to=None):
    """Register content that can re-make a PC's action roll after it resolves.

    Signature: `(holder, roller, roll, remake, fight) -> DualityRollResult | None`
    - the replacement roll, or None to decline. `remake()` produces a fresh roll
    on the same terms as the original; content calls it rather than building one,
    so nothing here has to know the modifier, difficulty or Hope Die that went
    into the roll it is replacing.

    `holder` owns the content and `roller` made the roll, and they are not always
    the same PC: the Faerie's Luckbender can rescue an ally's roll, while the
    Human's Adaptability is strictly about your own. Content that only ever
    applies to itself checks `holder is roller`.

    Like `hope_die` and `roll_bonus`, being asked is close to the commitment -
    the replacement is taken as soon as it's offered - so content that spends
    Hope, Stress or a per-rest use here has genuinely spent it. Decline first,
    pay second.
    """

    def decorate(offer):
        offer.limited_to = limited_to
        return _register_hook(_rerolls, name, unmodelled)(offer)

    return decorate


def on_final_spellcast(name: str):
    """Observe `(caster, roll, fight)` after all replacements have been decided."""
    return _register_hook(_final_spellcasts, name, ())


def apply_final_spellcast(caster, roll, fight):
    if fight is None:
        return
    if defer_failed_spellcast(caster, roll, fight, lambda: apply_final_spellcast(caster, roll, fight)):
        return
    _discover()
    for observe in _available_hooks(_final_spellcasts, caster, fight):
        observe(caster, roll, fight)


def on_final_party_roll(name: str, *, action_only=False):
    """Observe `(adversary, roller, roll, fight)` without converting the outcome."""
    return _register_hook(_final_party_actions if action_only else _final_party_rolls, name, ())


def apply_final_party_roll(roller, roll, fight, *, reaction=False):
    if fight is None:
        return
    if not reaction:
        fight.observe_spotlight_hazard_roll(roll)
        if roll.outcome is DualityOutcome.HOPE:
            fight.expire_conditions(roller, ON_ROLL_WITH_HOPE, narrate=True)
    _discover()
    for adversary, observe in _gm_offers(fight, _final_party_rolls, shuffled=False):
        observe(adversary, roller, roll, fight)
    if not reaction:
        for adversary, observe in _gm_offers(fight, _final_party_actions, shuffled=False):
            observe(adversary, roller, roll, fight)


def move_rescind(name: str, unmodelled: Iterable[str] = (), *, available):
    """Offer to undo a move, rather than keep its preparation and reroll dice.

    Check `available(holder, fight)` before the move so only eligible PCs need
    a checkpoint. The handler receives `(holder, roll, fight)` and returns a
    no-argument commitment, or None to decline. The commitment runs *after*
    the move's state is restored, so the rescinding feature stays spent.
    """
    register = _register_hook(_move_rescinds, name, unmodelled)

    def decorate(handler):
        handler.available = available
        return register(handler)

    return decorate


def force_reroll(name: str, unmodelled: Iterable[str] = ()):
    """Register content that forces an *adversary* to re-make a roll.

    Signature:
    `(holder, attacker, target, roll, remake, fight) -> D20RollResult | None`,
    with the same `remake()` contract as `reroll`. The mirror image of that hook:
    there the party is re-rolling its own dice, here it is reaching across the
    table. The Wizard's Not This Time is the reason it exists.

    Scanned across the whole conscious party, since the PC who owns the content
    is not the one being attacked - the Wizard spends the Hope whoever the
    adversary swung at. `target` is that PC, and is in the signature because how
    badly hurt they are is exactly what makes an ordinary hit worth stopping.
    """

    return _register_hook(_force_rerolls, name, unmodelled)


def force_damage_reroll(name: str):
    """Offer a replacement given recipient/amount pairs and a pool remake callback."""
    return _register_hook(_force_damage_rerolls, name, ())


def no_combat_effect(name: str, reason: str) -> None:
    """Declare that `name` exists and has no effect on the *simulated* fight.

    Called at module level in whichever content module the thing belongs to:

        no_combat_effect("Nature's Tongue", "Speaking with animals - never
                         changes a fight's outcome.")

    The point is the difference between this and silence. Silence means nobody
    has looked at it yet; this means someone did, and here's why it was left
    out. Both end up in the coverage report, labelled differently.

    If the effect is omitted because it depends on position, movement, or
    terrain, use `movement_effect` instead.

    If the effect *is* represented and is merely small, that's
    `insignificant_combat_effect` - a different claim, recorded separately.
    """
    _assess(name, Status.NO_COMBAT_EFFECT, _calling_module(), reason=reason)


def character_sheet_effect(
    name: str, reason: str, *, effect: str = "", applies_in_vault: bool = False
) -> None:
    """Assess a permanent modifier already included in the sheet's values."""
    _assess(
        name, Status.MODELLED, _calling_module(), reason=reason,
        effect=effect, character_sheet=True, applies_in_vault=applies_in_vault,
    )


def movement_effect(name: str, reason: str, *, effect: str = "") -> None:
    """Assess content omitted because it depends on untracked positions."""
    _assess(name, Status.MOVEMENT, _calling_module(), reason=reason, effect=effect)


def insignificant_combat_effect(name: str, reason: str, *, effect: str = "") -> None:
    """Declare that `name` reaches the simulation, but by too little to matter.

    The difference from `no_combat_effect` is the judgement being recorded, not
    the behaviour - both run no code. `no_combat_effect` says the effect has no
    representation here at all. This says it lands on something the simulator
    models fully, somebody worked out how much it is worth, and the answer was
    too small to change an outcome across a high-N run:

        insignificant_combat_effect(
            "adversary:From Above",
            "Swaps 1d8+1 for 1d10+1, about +1 expected damage. Damage becomes HP
             through threshold bands, so a point rarely changes what a hit marks.",
        )

    Record the size of the effect in the reason, because that is the whole
    content of the claim. "Probably small" is not an assessment.

    This exists so that a measured decision never has to be parked in
    `UNIMPLEMENTED`, which reads as work nobody has done. Like every dismissal it
    is the user's call to make, not the assistant's.
    """
    _assess(
        name, Status.INSIGNIFICANT_COMBAT_EFFECT, _calling_module(), reason=reason, effect=effect,
    )


def out_of_combat_ability(name: str, reason: str) -> None:
    """Declare that `name` is used **between** fights rather than during one.

        out_of_combat_ability(
            "A Soldier's Bond",
            "Once per long rest, complimenting an ally gives you both 3 Hope.
             Players don't stop mid-fight to do it; they do it between
             encounters, so it belongs to the sequenced-encounter machinery
             that doesn't exist yet.",
        )

    Not a dismissal. Both dismissals say the fight is unaffected - one because
    the effect has nothing here to touch, the other because it is too small to
    matter. This says neither: the effect is real, fully representable, and would
    change a fight it was used in. It simply isn't used in one.

    Which makes this state a **to-do list**, and the reason it must not be filed
    as no-combat-effect. Encounters run one at a time today; the plan is to run
    them in sequence, sharing a party's state and their rests (see
    `combat/rest.py` and `rest-state-belongs-on-the-encounter`). When that lands,
    everything declared here is what the party does in the gaps.

    Like every assessment it is the user's call, not the assistant's.
    """
    _assess(name, None, _calling_module(), reason=reason, out_of_combat=True)


def cover_effect(
    name: str,
    effect: str,
    status: Status,
    reason: str = "",
    *,
    out_of_combat: bool = False,
) -> None:
    """Assess one named effect independently of the rest of its content."""
    if not canonical(effect):
        raise ValueError(f"{name!r} needs a nonempty effect name")
    if status is not Status.MODELLED and not reason.strip():
        raise ValueError(f"{name!r} / {effect!r} needs a reason")
    _assess(
        name, status, _calling_module(), reason=reason,
        effect=effect, out_of_combat=out_of_combat,
    )


def cover_member(bundle: str, member: str) -> None:
    """Include a named spell or feature in a bundle's coverage."""
    _, members = _coverage_members.setdefault(canonical(bundle), (bundle, []))
    if all(canonical(existing) != canonical(member) for existing in members):
        members.append(member)


def cover_ability(bundle: str, ability: str, function: Callable) -> None:
    """Register coverage for a bundle callback without changing its dispatch."""
    cover_member(bundle, ability)
    _assess(bundle, Status.MODELLED, function.__module__, effect=ability)


def _calling_module() -> str:
    """The module that called into here, for provenance in the coverage report."""
    frame = inspect.currentframe()
    caller = frame.f_back.f_back if frame and frame.f_back else None
    return caller.f_globals.get("__name__", "") if caller else ""


def adversary_reaction[F: Callable](function: F) -> F:
    """Mark a hook that uses a Reaction, below its hook registration decorator.

    Mark the trigger, not callbacks that resolve an already-applied effect. A
    dispatch that can host these hooks uses `_available_hook`, so suppression
    leaves the hook's normal no-answer behavior.
    """
    function._adversary_reaction = True
    return function


def _registered(table: dict[str, Callable], name: str):
    """The content registered for `name`, allowing for a parameter in the name.

    A stat block writes the name as the SRD prints it - `Relentless (3)` - while
    the content registers under its base name, `Relentless`, because the number
    is an argument rather than part of what the feature is. This is the one place
    that knows the two can differ, so every hook table gets the behaviour without
    each dispatch function repeating it.

    An exact match always wins, so content whose real name ends in brackets can
    still claim it and is never shadowed by a base-name registration.
    """
    found = table.get(canonical(name))
    if found is not None:
        return found
    base = base_name(name)
    return table.get(canonical(base)) if base != name else None


def _available_hook(table: dict[str, Callable], name: str, holder, fight):
    """Look up a callback, treating a blocked Reaction as no answer."""
    found = _registered(table, name)
    if fight is not None and getattr(found, "_adversary_reaction", False):
        if fight.cannot_react(holder):
            return None
    return found


def _available_hooks(table, holder, fight):
    for name in holder.named_features:
        if (hook := _available_hook(table, name, holder, fight)) is not None:
            yield hook


def feature_parameter(holder, name: str) -> str | None:
    """The argument `holder`'s stat block wrote for the feature registered as `name`.

    The other half of parameterised names. Dispatch finds a feature by its base
    name and calls it with the ordinary signature; the feature then asks this
    what X was for *this* holder - the Acid Burrower's Relentless is a 3 and the
    Construct's is a 2, and only the holder can say which.

    Deliberately not threaded through dispatch. Every hook signature would have
    grown a parameter that almost no content uses, and reading it here keeps a
    feature's own argument inside the feature, which is where "one card, one
    place" puts it.

    Returns None when the holder doesn't carry the feature at all, or carries it
    without a parameter - both of which the caller has to have an answer for.
    """
    for written in holder.named_features:
        if canonical(base_name(written)) == canonical(name):
            return parameter(written)
    return None


def _register_hook(
    table: dict[str, Callable], name: str, unmodelled: Iterable[str]
) -> Callable[[Callable], Callable]:
    """Build a decorator that claims the hook before consuming its declared gaps."""

    def register(function: Callable) -> Callable:
        _claim(table, name, function)
        _assess(name, Status.MODELLED, function.__module__, unmodelled=tuple(unmodelled))
        return function

    return register


def _claim(table: dict[str, Callable], name: str, function: Callable) -> None:
    """Take a name in `table`, refusing to let two pieces of content share one.

    Claimed under the canonical form, so two registrations differing only in
    capitalisation are correctly treated as the same name and collide.
    """
    existing = table.get(canonical(name))
    if existing is not None and existing is not function:
        raise ValueError(
            f"Two different pieces of content are both registered as {name!r}. "
            "Names have to be unique - a character sheet has nothing else to go on."
        )
    table[canonical(name)] = function


def _assess(
    name: str,
    status: Status | None,
    source: str,
    reason: str = "",
    unmodelled: tuple[str, ...] = (),
    *,
    effect: str = "",
    character_sheet: bool = False,
    out_of_combat: bool = False,
    applies_in_vault: bool = False,
) -> None:
    """Merge repeated registrations for the same effect, not different effects."""
    assessments = _assessments.setdefault(canonical(name), {})
    key = canonical(effect)
    existing = assessments.get(key)
    if existing is not None and existing.status is not status:
        old_label = existing.status.value if existing.status is not None else "out of combat"
        new_label = status.value if status is not None else "out of combat"
        raise ValueError(
            f"{name!r} / {effect or name!r} is declared both {old_label!r} (in "
            f"{existing.source}) and {new_label!r} (in {source}). It can only "
            "be one."
        )

    if existing is not None:
        unmodelled = tuple(dict.fromkeys(existing.unmodelled + unmodelled))
        reason = reason or existing.reason
        source = existing.source
        character_sheet |= existing.character_sheet
        out_of_combat |= existing.out_of_combat
        applies_in_vault |= existing.applies_in_vault

    # Keyed canonically, but the Assessment keeps the spelling it was declared
    # with - that's what a reader of the coverage report should see.
    assessments[key] = Assessment(
        name=name,
        status=status,
        source=source,
        reason=reason,
        unmodelled=unmodelled,
        effect=effect,
        character_sheet=character_sheet,
        out_of_combat=out_of_combat,
        applies_in_vault=applies_in_vault,
    )


# --- Discovery ---------------------------------------------------------------


def _discover() -> None:
    """Import every content module so its decorators and declarations have run.

    A separate in-progress flag guards against a content module importing this
    one back and re-entering, while `_discovered` is only set once every import
    has actually succeeded. Those have to be two different flags: marking
    discovery done up front means a content module that fails to import leaves
    the registry silently half-populated, and every piece of content filed after
    the broken one looks merely unimplemented. One syntax error then reads as a
    dozen unrelated failures.
    """
    global _discovered, _discovering
    if _discovered or _discovering:
        return

    _discovering = True
    try:
        for package_name in _DEFINITION_PACKAGES:
            package = importlib.import_module(package_name)
            for module_info in pkgutil.iter_modules(package.__path__):
                importlib.import_module(f"{package_name}.{module_info.name}")
        importlib.import_module("items.consumables")
        _discovered = True
    finally:
        _discovering = False


def refresh() -> None:
    """Force the next lookup to re-import. For tests, mostly."""
    global _discovered
    _discovered = False


# --- Assessing ---------------------------------------------------------------


def assess(name: str) -> Assessment:
    """Look up a standalone effect; use `assess_effects` for the whole content."""
    _discover()
    assessments = _registered(_assessments, name) or {}
    return assessments.get("") or Assessment(name=name, status=None)


def assess_all(names: Iterable[str]) -> list[Assessment]:
    """`assess` over a sheet's worth of names, in the order given."""
    return [assess(name) for name in names]


def all_assessments() -> dict[str, tuple[Assessment, ...]]:
    """A snapshot of each known title's effect coverage."""
    _discover()
    names = {key: next(iter(effects.values())).name for key, effects in _assessments.items()}
    names.update((key, title) for key, (title, _) in _coverage_members.items())
    return {name: assess_effects(name) or () for name in names.values()}


def assess_effects(name: str) -> tuple[Assessment, ...] | None:
    """Return assessments for known content, or None for an unknown title."""
    _discover()
    declared = _registered(_assessments, name)
    bundle = _registered(_coverage_members, name)
    if bundle is None:
        if declared is None:
            return None
        # If definitions explicitly name their Modelled combat effects, the
        # implicit record made by their hooks is not an additional effect.
        has_named_combat_effects = any(
            item.effect and item.status is Status.MODELLED
            and not item.character_sheet and not item.out_of_combat
            for item in declared.values()
        )
        return tuple(
            item for key, item in declared.items()
            if key or not has_named_combat_effects or item.status is not Status.MODELLED
        )
    title, members = bundle
    own = declared or {}
    results = [assessment for key, assessment in own.items() if key]
    for member in members:
        if canonical(member) in own:
            continue
        child = _registered(_assessments, member)
        if child is None:
            raise ValueError(f"{title!r} has no coverage declaration for {member!r}")
        for assessment in child.values():
            results.append(
                Assessment(
                    title, assessment.status, assessment.source, assessment.reason,
                    effect=f"{member} / {assessment.effect}" if assessment.effect else member,
                    character_sheet=assessment.character_sheet,
                    out_of_combat=assessment.out_of_combat,
                    applies_in_vault=assessment.applies_in_vault,
                )
            )
    return tuple(results)


# --- Lookup ------------------------------------------------------------------


def find_severity_response(name: str) -> Callable | None:
    """The damage-response for `name`, or None if it isn't modelled.

    None rather than an error, unlike items/registry.py: a sheet is allowed to
    name content nobody has written yet, and a PC carrying it still has to be
    able to walk into a fight. Gear is different - a weapon that doesn't resolve
    means a PC who can't attack at all, which is worth failing loudly over.
    """
    _discover()
    return _registered(_severity_responses, name)


def find_guard(name: str) -> Callable | None:
    """The guard behaviour for `name`, or None if it isn't modelled."""
    _discover()
    return _registered(_guards, name)


# --- Dispatch ----------------------------------------------------------------
#
# The only functions the rest of the codebase calls. One per hook point. Their
# number stays constant as content is added; only the definition packages grow.


def action_options(holder: Holder, *, shuffled: bool = True) -> list[Callable]:
    """Every roll-making ability the loadout offers, in a random order.

    A loadout is an unordered list - the order someone typed their cards in -
    so it must never decide which abilities a PC can use. Shuffling and taking
    the first that accepts is a uniform choice among the willing ones, without
    every ability needing a separate "would you act?" predicate.

    That trick only works because **declining is side-effect free**: an ability
    asked whether it wants the roll must not spend Hope, mark Stress or claim a
    per-rest use unless it commits. Every ability here has to honour that.

    The caller adds the PC's weapon attack to this list before choosing. The
    weapon is one of the options, not a fallback - see SIMULATION-RULES.md.
    """
    _discover()
    options = [
        found
        for name in holder.named_features
        if (found := _registered(_actions, name)) is not None
    ]
    if shuffled:
        random.shuffle(options)
    return options


def offensive_spell_options(holder: Holder, target, fight: Fight, *, hope: int):
    """Preview the holder's single-roll damaging spells without committing."""
    for action in action_options(holder, shuffled=False):
        members = getattr(action, "offensive_members", lambda: (action,))
        for spell in members():
            plan = getattr(spell, "offensive_plan", None)
            if plan is not None and (offer := plan(holder, target, fight, hope=hope)) is not None:
                yield offer


def take_action(holder: Holder, target, fight: Fight):
    """Let one randomly chosen willing ability take this spotlight's roll.

    Returns its result, or None if nothing volunteered. Callers that also offer
    a weapon should use `action_options` directly, so the weapon is shuffled in
    among the rest rather than only being reached when everything declines.
    """
    for act in action_options(holder):
        result = act(holder, target, fight)
        if result is not None:
            return result
    return None


def apply_fight_start(holder: Holder, fight: Fight) -> None:
    """Initialize the holder's named content for this fresh fight."""
    _discover()
    for name in holder.named_features:
        setup = _registered(_fight_starts, name)
        if setup is not None:
            setup(holder, fight)


def use_free_abilities(holder: Holder, fight: Fight, limit: int) -> list[str]:
    """Fire up to `limit` no-roll abilities, returning the names that went off.

    The limit is the spotlight budget from SIMULATION-RULES.md, standing in for
    a player who doesn't hog the spotlight. Without it a PC would use every free
    ability they could afford, every single spotlight.

    Candidates are shuffled for the same reason as `action_options`: which
    abilities get used must not depend on the order a loadout was written in.
    """
    _discover()
    # The sheet's own spelling is carried along for the report; only the lookup
    # is canonical.
    candidates = [
        (name, found)
        for name in holder.named_features
        if (found := _registered(_free_abilities, name)) is not None
    ]
    random.shuffle(candidates)

    used: list[str] = []
    for name, ability in candidates:
        if len(used) >= limit or not getattr(holder, "is_conscious", True):
            break
        if ability(holder, fight):
            used.append(name)
            if fight is not None:
                fight.apply_condition_effects(holder, AFTER_PC_ACTION)
    return used


def use_ally_free_abilities(actor: Holder, fight: Fight, limit: int) -> list[str]:
    """Fire up to `limit` no-roll abilities **another PC** gave this one.

    The party-wide twin of `use_free_abilities`, called immediately after it with
    whatever is left of the actor's spotlight budget - so the two share one budget
    rather than each having their own, and a PC cashing a Rally Die has spent the
    same slot a card of theirs would have.

    **Scanned across the whole party, not the conscious part of it**, which is the
    one way this differs from every other party-wide dispatch. See
    `ally_free_ability` for why: what is being spent is in the actor's hand, not
    maintained by whoever handed it over.

    Shuffled when there is more than one offer, for the reason `_party_offers`
    shuffles and skipped otherwise, so a party carrying none of this content draws
    nothing from the global RNG and a seeded run is unchanged by its absence.

    Nothing without a fight, since there is no party to scan.
    """
    _discover()
    if fight is None or limit <= 0:
        return []

    candidates = [
        (holder, name, found)
        for holder in fight.party
        for name in holder.named_features
        if (found := _registered(_ally_free_abilities, name)) is not None
    ]
    if len(candidates) > 1:
        random.shuffle(candidates)

    used: list[str] = []
    for holder, name, ability in candidates:
        if len(used) >= limit or not getattr(actor, "is_conscious", True):
            break
        if ability(holder, actor, fight):
            used.append(name)
            fight.apply_condition_effects(actor, AFTER_PC_ACTION)
    return used


DEFAULT_HOPE_DIE = 12


def hope_die_for(holder: Holder, fight: Fight) -> int:
    """Return only the die size for a caller that doesn't make a roll."""
    return hope_die_choice_for(holder, fight).sides


def _tag_team_die_offers(holder: Holder, fight: Fight):
    _discover()
    offers = []
    for name in holder.named_features:
        prepare = _registered(_tag_team_hope_dice, name)
        if prepare is not None and (offer := prepare(holder, fight)) is not None:
            offers.append((canonical(name), offer))
    return offers


def preview_tag_team_hope_die(holder: Holder, fight: Fight) -> int:
    """Read the likely die size without consuming a limited use."""
    offers = _tag_team_die_offers(holder, fight)
    if not offers:
        return DEFAULT_HOPE_DIE
    return max(offers, key=lambda pair: (pair[1].priority, pair[1].sides))[1].sides


def hope_die_choice_for(holder: Holder, fight: Fight, *, reaction=False) -> HopeDie:
    """Choose and commit a Hope Die; retain the effect that supplied it.

    Consulted once, immediately before an action roll is made. The first piece
    of content that offers a die wins; candidates are shuffled so that which one
    doesn't depend on the order a sheet was written in.
    """
    _discover()
    if not reaction and is_tag_team_roll(holder):
        offers = _tag_team_die_offers(holder, fight)
        if offers:
            best = max((offer.priority, offer.sides) for _, offer in offers)
            source, offer = random.choice([
                pair for pair in offers if (pair[1].priority, pair[1].sides) == best
            ])
            if offer.commit is not None:
                offer.commit()
            return HopeDie(offer.sides, source)
    candidates = [
        (canonical(name), found)
        for name in holder.named_features
        if (found := _registered(_hope_dice, name)) is not None
        and not (reaction and found.action_only)
    ]
    random.shuffle(candidates)

    for source, swap in candidates:
        sides = swap(holder, fight)
        if sides:
            return HopeDie(sides, source)
    return HopeDie(DEFAULT_HOPE_DIE)


def total_roll_bonus(
    holder: Holder, target, fight: Fight, names=None, trait: str = ""
) -> int:
    """Everything that adds to this action roll, summed.

    Consulted at the moment the roll is made, by whichever option was chosen -
    so a card that declined never spends anything toward a roll it isn't making.

    `names` narrows the scope, and exists for gear. Content a *holder* carries -
    a domain card, a class feature, an armor feature - applies to everything
    they do, which is what the default does by scanning `named_features`. A
    *weapon's* feature does not: a Broadsword's Reliable is "+1 to attack rolls"
    with the Broadsword, and summing it holder-wide would quietly add it to a
    Wizard's spell attacks too. So an attack passes the weapon's own feature
    names here, and calls this twice - once holder-wide, once for the weapon.

    `trait` is which trait the roll is being made with, passed on unchanged to
    every registrant - see `roll_bonus`. It is the same string the roll site
    hands `roll_duality`, so a bonus and the roll it lands on can never disagree
    about what is being rolled.
    """
    _discover()
    total = 0
    for name in holder.named_features if names is None else names:
        contribute = _registered(_roll_bonuses, name)
        if contribute is not None:
            total += contribute(holder, target, fight, trait)
    return total


def total_spellcast_bonus(holder: Holder, target, fight: Fight = None) -> int:
    """Everything this holder carries that adds to a Spellcast Roll, summed.

    Zero unless something answers. The narrow twin of `total_roll_bonus`, asked
    from `content/spellcast.py` alone - see `spellcast_bonus` for why a card that
    names the Spellcast Roll cannot use the wider hook.

    Asked once per cast, outside the roll's closure, since being asked is the
    commitment.
    """
    _discover()
    total = 0
    for name in holder.named_features:
        contribute = _registered(_spellcast_bonuses, name)
        if contribute is not None:
            total += contribute(holder, target, fight)
    return total


def projected_roll_bonus(holder, target, fight, trait, *, names=None, spellcast=False):
    """Only registered, side-effect-free forecasts, never the committing hooks."""
    _discover()
    bonus = 0
    for name in holder.named_features if names is None else names:
        roll = getattr(_registered(_roll_bonuses, name), "projection", None)
        if roll is not None:
            bonus += roll(holder, target, fight, trait)
        if spellcast:
            spell = getattr(_registered(_spellcast_bonuses, name), "projection", None)
            if spell is not None:
                bonus += spell(holder, target, fight)
    return bonus


def projected_weapon_damage_bonus(holder, target, fight, weapon):
    """Forecast flat weapon damage and any Stress those bonuses will cost."""
    _discover()
    bonus, stress = total_weapon_hit_bonus(holder, weapon), 0
    for name in holder.named_features:
        hook = _available_hook(_damage_bonuses, name, holder, fight)
        forecast = getattr(hook, "projection", None)
        if forecast is not None:
            estimate = forecast(holder, target, fight)
            extra, cost = estimate if isinstance(estimate, tuple) else (estimate, 0)
            bonus += extra
            stress += cost
    return bonus, stress


def apply_attack_failed(attacker, target, roll, fight: Fight = None) -> None:
    """Let the attacker's own content respond to the attack they just missed with.

    Holder-scoped on `attacker`, which is who the SRD writes such a card for - see
    `attack_failed`. Everything registered is asked and nothing short-circuits: a
    miss is not a resource anybody is competing for.
    """
    _discover()
    for name in attacker.named_features:
        respond = _registered(_attack_failures, name)
        if respond is not None:
            respond(attacker, target, roll, fight)


def bearer_of_marked_hp(target, amount: int, fight: Fight = None):
    """Who should mark these Hit Points - `None` unless party content moves them.

    The first offer wins; candidates are shuffled so which one does not depend on
    the order a party was written in. Scanned across the conscious party, since
    the content belongs to whoever cast it rather than to whoever was hit. See
    `hp_transfer`.

    None without a fight, since there is no party to scan.
    """
    _discover()
    for holder, move in _party_offers(fight, _hp_transfers):
        bearer = move(holder, target, amount, fight)
        if bearer is not None and bearer is not target:
            return bearer
    return None


def dealt_damage_floor(attacker: Holder, target, fight: Fight = None) -> int:
    """The least damage this attack should deal - 0 unless content says otherwise.

    The **largest** floor offered rather than the sum, since each registrant states
    a minimum. Holder-scoped on whoever is swinging; see `damage_floor`.
    """
    _discover()
    floors = [
        found(attacker, target, fight)
        for name in attacker.named_features
        if (found := _registered(_damage_floors, name)) is not None
    ]
    return max(floors, default=0)


def apply_on_targeted(holder, attacker, roll, fight: Fight = None) -> None:
    """Let the target's own content answer having been aimed at - see `on_targeted`.

    Holder-scoped on whoever was attacked. Everything registered is asked and
    nothing short-circuits: being targeted is not a resource anybody competes for.
    """
    _discover()
    for name in holder.named_features:
        respond = _registered(_targetings, name)
        if respond is not None:
            respond(holder, attacker, roll, fight)


def apply_on_effect_landed(holder, target, result, fight: Fight = None) -> None:
    """Let the actor's own content respond to an action that landed without damage.

    Holder-scoped on whoever acted - see `on_effect_landed`. Everything registered
    is asked and nothing short-circuits, exactly as `apply_attack_failed` does.

    Asked from `combat/policy.py` at the one place a PC's action is known to have
    succeeded with no damage roll behind it, beside the `on_hit` call it is the
    complement of.
    """
    _discover()
    for name in holder.named_features:
        respond = _registered(_effect_landings, name)
        if respond is not None:
            respond(holder, target, result, fight)


def adjust_damage_pool(
    holder: Holder, weapon, pool: DamagePool, fight=None, names=None, roll=None
):
    """Let content reshape the dice an attack is about to roll.

    Each piece of content sees what the previous one left, so two adjustments
    compose. `names` scopes the lookup the same way `total_roll_bonus` does, and
    for gear it is the caller's job to pass the weapon's own feature names -
    Massive belongs to the Greatsword, not to the Guardian holding it.

    `roll` is the attack roll that landed, and **None** where damage is being built
    outside an attack - see `damage_pool`. Callers that have one pass it; the two
    cards that deal weapon damage without swinging correctly do not.
    """
    _discover()
    for name in holder.named_features if names is None else names:
        adjust = _registered(_damage_pools, name)
        if adjust is not None:
            pool = adjust(holder, weapon, pool, fight, roll)
    return pool


def marked_as_stress_instead(target, hp_to_mark: int, fight: Fight = None) -> int:
    """How many of the HP this adversary would mark become Stress instead.

    Zero unless party content answers, and the answers **sum** - though nothing
    stacks two of these today, and the caller clamps to what the hit was worth.
    Scanned across the conscious party, since the content belongs to a PC rather
    than to the adversary being hit. See `stress_instead_of_hp`.

    Zero without a fight, since there is no party to scan.
    """
    _discover()
    total = 0
    for holder, convert in _party_offers(fight, _stress_for_hp):
        total += convert(holder, target, hp_to_mark, fight)
    return total


def marks_armor_instead_of_stress(holder, amount: int = 1) -> bool:
    """Whether anything this holder carries lets an Armor Slot pay a Stress cost.

    False unless something says so, and the first answer wins - one permission is
    the same as two. No `fight`: see `armor_instead_of_stress` for why this is the
    second hook in the project asked without one.
    """
    _discover()
    for name in holder.named_features:
        allows = _registered(_armor_for_stress, name)
        if allows is not None and allows(holder, amount):
            return True
    return False


def fear_is_converted(roller: Holder, fight: Fight = None) -> bool:
    """Whether party content stops the GM gaining a Fear off this roll.

    False unless something answers, and the first answer wins - see
    `fear_conversion`. Content that denies the Fear has already done whatever it
    does instead by the time this returns.

    False without a fight, and holder-scoped on whoever rolled.
    """
    _discover()
    for name in roller.named_features:
        deny = _registered(_fear_conversions, name)
        if deny is not None and deny(roller, fight):
            return True
    return False


def apply_on_roll(holder: Holder, roll, fight: Fight) -> None:
    """Let content respond to how an action roll came out."""
    _discover()
    for name in holder.named_features:
        respond = _registered(_on_rolls, name)
        if respond is not None:
            respond(holder, roll, fight)


def apply_ally_on_roll(roller: Holder, roll, fight: Fight = None) -> None:
    """Let any PC's content respond to `roller`'s action roll. Everyone gets a say.

    The party-wide twin of `apply_on_roll`, and no short-circuit: two PCs each
    carrying something that fires off an ally's failure should both fire, since
    neither is choosing between them.

    Called from the same place its holder-scoped twin is, so both read the roll
    the fight actually used - after any GM-side conversion.
    """
    _discover()
    for holder, respond in _party_offers(fight, _ally_on_rolls):
        respond(holder, roller, roll, fight)


def _party_offers(
    fight: Fight, table: dict[str, Callable], *, shuffled: bool = True,
) -> list[tuple[Holder, Callable]]:
    """Every (PC, content) pair in `table` the standing party can offer, shuffled.

    Both reroll hooks are party-wide rather than holder-wide, so neither the
    order an encounter listed the party in nor the order a sheet was typed in may
    decide who answers. Flattening both and shuffling once is a uniform choice
    across every offer on the table.

    **The shuffle only happens when there is a choice to make.** With no offers
    or exactly one, the order can't matter, and drawing from the global RNG
    anyway would shift the dice for every roll in every fight - including fights
    where nothing in the party can reroll anything. Two seeded runs that differ
    only in a loadout would then diverge for no reason connected to the loadout,
    which is exactly what a fixed seed exists to rule out.
    """
    if fight is None:
        return []

    offers: list[tuple[Holder, Callable]] = [
        (holder, found)
        for holder in fight.conscious_party
        for name in holder.named_features
        if (found := _registered(table, name)) is not None
    ]
    if shuffled and len(offers) > 1:
        random.shuffle(offers)
    return offers


def _gm_offers(
    fight: Fight, table: dict[str, Callable], *, shuffled: bool = True,
) -> list[tuple[object, Callable]]:
    """Every (adversary, content) pair in `table` the GM's side can offer, shuffled.

    The mirror of `_party_offers`, for content that reaches across the table in
    the other direction, and shuffled for the same reason: which of two Hexers
    pays the Stress to curse a roll must not be decided by the order an encounter
    happened to list them in.

    The shuffle is skipped when there is nothing to choose between, exactly as
    `_party_offers` skips it - drawing from the global RNG when no choice exists
    would shift the dice for every fight containing an adversary that carries
    none of this content.
    """
    if fight is None:
        return []

    # Living, **plus** anything defeated that declares it is still in play. That
    # second set is not a special case: it is exactly what `combat/fight.py`'s
    # `_next_adversary` already treats as spotlightable, so "on the field" means
    # the same thing to dispatch as it does to the loop. The Phantom's *Lingering
    # Haunt* is the reason - it arms as the Phantom dies and then has to keep
    # hearing about PC rolls to tick its countdown down, which a scan of the
    # living could never let it do.
    #
    # Nothing else changes: every other stat block answers False to
    # `spotlights_while_defeated`, so a defeated Head Guard's countdown stays out
    # of this exactly as it was.
    standing = fight.living_adversaries + [
        adversary
        for adversary in fight.defeated_adversaries
        if spotlights_while_defeated(adversary, fight)
    ]
    offers: list[tuple[object, Callable]] = [
        (adversary, found)
        for adversary in standing
        for name in adversary.named_features
        if (found := _available_hook(table, name, adversary, fight)) is not None
    ]
    if shuffled and len(offers) > 1:
        random.shuffle(offers)
    return offers


def granted_attack_advantage(holder, target, fight=None):
    """Everything this combatant carries that changes the state of their attack.

    Returns an `AdvantageState`, `NONE` when nothing answers. Folded together
    rather than first-answer-wins, so a holder with two sources of Advantage and
    one of Disadvantage lands where the SRD puts them.
    """
    _discover()
    states = []
    for name in holder.named_features:
        grants = _registered(_attack_advantages, name)
        if grants is not None:
            state = grants(holder, target, fight)
            if state is not None:
                states.append(state)
    return combined(*states) if states else AdvantageState.NONE


def granted_action_roll_advantage(holder, target, fight=None):
    """Everything this holder carries that changes the state of their action roll.

    Returns an `AdvantageState`, `NONE` when nothing answers. Folded together
    rather than first-answer-wins, exactly as `granted_attack_advantage` folds -
    see `action_roll_advantage` for why the two hooks are not one.

    Asked once per action roll, outside any reroll closure: being asked is the
    commitment, so consulting it twice for one roll would spend a one-shot grant
    twice. Both call sites work the answer into the modifier alongside everything
    else they resolve up front.
    """
    _discover()
    states = []
    for name in holder.named_features:
        grants = _registered(_action_roll_advantages, name)
        if grants is not None:
            state = grants(holder, target, fight)
            if state is not None:
                states.append(state)
    return combined(*states) if states else AdvantageState.NONE


def ally_granted_attack_advantage(attacker, target, fight=None):
    """Everything the *party* carries that changes the state of `attacker`'s swing.

    Returns an `AdvantageState`, `NONE` when nothing answers. The party-wide twin
    of `granted_attack_advantage`, asked from the same place and folded the same
    way - see `ally_attack_advantage` for why the two hooks are not one.

    Everything registered gets its say and the answers are folded rather than
    first-answer-wins, so a PC rallied by one card and hobbled by another lands
    where the SRD puts them.

    `NONE` without a fight, since there is no party to scan.
    """
    _discover()
    states = []
    for holder, grants in _party_offers(fight, _ally_attack_advantages):
        state = grants(holder, attacker, target, fight)
        if state is not None:
            states.append(state)
    return combined(*states) if states else AdvantageState.NONE


def total_ally_roll_bonus(
    attacker: Holder, target, fight: Fight = None, trait: str = ""
) -> int:
    """Everything the *party* carries that adds to `attacker`'s swing, summed.

    Zero unless something answers. The flat twin of
    `ally_granted_attack_advantage`, asked from the same place and for the same
    reason - see `ally_roll_bonus`.

    Asked once per swing, outside the roll's closure, since being asked is the
    commitment: content whose charge is spent on granting a bonus has spent it.

    Zero without a fight, since there is no party to scan.
    """
    _discover()
    total = 0
    for holder, contribute in _party_offers(fight, _ally_roll_bonuses):
        total += contribute(holder, attacker, target, fight, trait)
    return total


def ally_extra_armor_slots(
    target, amount: int, hp_to_mark: int, fight: Fight = None, damage_type=None
) -> int:
    """How many *additional* Armor Slots party content marks for `target`.

    Zero unless something answers, and the answers sum. The party-wide twin of
    `extra_armor_slots`, asked from the same place inside the same branch - so it
    inherits that hook's trigger exactly: a free slot has already gone in. The
    caller clamps to the slots actually free.
    """
    _discover()
    total = 0
    for holder, contribute in _party_offers(fight, _ally_extra_armor_slots):
        total += contribute(holder, target, amount, hp_to_mark, fight, damage_type)
    return total


def ally_soften_damage(
    target,
    amount: int,
    hp_to_mark: int,
    fight: Fight = None,
    damage_type=None,
    marked_armor: bool = False,
) -> int:
    """Let party content soften a hit landing on `target`; return what it now marks.

    The party-wide twin of `soften_damage`, called immediately after it so a hit
    passes the holder's own cards first. Each responder sees what the previous one
    left, exactly as the holder-scoped chain does, so two of these compose.

    `marked_armor` says whether an Armor Slot went in against this hit - see
    `ally_severity_response` for why this hook carries it and its twin does not.

    Unchanged without a fight, since there is no party to scan.
    """
    _discover()
    for holder, respond in _party_offers(fight, _ally_severity_responses):
        hp_to_mark = respond(
            holder, target, amount, hp_to_mark, fight, damage_type, marked_armor
        )
    return hp_to_mark


def incoming_damage_multiplier(target, attacker, fight: Fight = None, *, action_actor=None) -> float:
    """How much the GM's side multiplies this damage by before thresholds.

    One, unless something on the field says otherwise. Asked of the living
    adversaries rather than of either combatant in the attack - see
    `damage_multiplier` for why the content is a third party to it.

    May come back a fraction as well as a whole number, since content can halve
    as well as double. The caller floors once, after everything has multiplied.
    """
    _discover()
    multiplier = fight.spotlight_attack_multiplier(action_actor or attacker) if fight is not None else 1
    for adversary, contribute in _gm_offers(fight, _damage_multipliers):
        answer = contribute(adversary, target, attacker, fight)
        if answer:
            multiplier *= answer
    return multiplier


def damage_defense(
    target, damage_type=None, fight: Fight = None, *, party=False, preview=False,
) -> DamageDefense:
    """Resolve the strongest defense for each type, then use the weakest of them.

    One undefended type leaves a whole damage instance unchanged. Every type
    must be immune to negate it. Untyped damage is never defended. Include
    party-granted defenses when the target is a PC.
    """
    kinds = types_in(damage_type)
    if not kinds:
        return DamageDefense()

    _discover()
    standing = [condition.damage_resistance for condition in fight.conditions_on(target)
                if condition.damage_resistance != 1] if fight is not None else []
    factors = {kind: list(standing) for kind in kinds}
    for name in target.named_features:
        resist = _registered(_damage_resistances, name)
        if resist is None:
            continue
        for kind in kinds:
            answer = resist(target, kind, fight)
            if answer is not None:
                factors[kind].append(answer)
    if party:
        for holder, resist in _party_offers(fight, _ally_damage_resistances, shuffled=False):
            for kind in kinds:
                answer = resist(holder, target, kind, fight, preview=preview)
                if answer is not None:
                    factors[kind].append(answer)
    weakest = max(strongest(answers) for answers in factors.values())
    if weakest == IMMUNE:
        # PC reduction reactions still see the resisted hit before immunity
        # negates it, as when immunity was itself a party reduction.
        resistance = max(
            strongest(answer for answer in answers if answer != IMMUNE)
            for answers in factors.values()
        )
        return DamageDefense(resistance, immune=True)
    return DamageDefense(weakest)


def resistance_to(target, damage_type=None, fight: Fight = None) -> float:
    """Return the final type-defense multiplier for the target's own defenses."""
    return damage_defense(target, damage_type, fight).factor


def party_attack_is_hobbled(attacker, target, weapon, fight: Fight = None) -> bool:
    """Whether anything on the GM's side makes this particular attack Disadvantaged.

    Asked before the PC rolls, once per target. A missing weapon means there is
    no weapon-range proxy, not that the attack happened at any particular range.
    """
    _discover()
    for adversary, hobbles in _gm_offers(fight, _party_attack_disadvantages):
        if hobbles(adversary, attacker, target, weapon, fight):
            return True
    return False


def attacks_on_are_aided(target, fight: Fight = None) -> bool:
    """Whether anything on the GM's side hands attacks on `target` Advantage.

    False unless something says otherwise. The mirror of
    `party_attack_is_hobbled`, and asked the same way: everything registered gets
    its say and there is no short-circuit, because Advantage doesn't stack and a
    second answer costs nothing.

    One call site, in `combat/policy.py`'s `adversary_attack_advantage`, where it
    is folded together with the target being Vulnerable and anything the attacker
    itself carries.
    """
    _discover()
    for adversary, aids in _gm_offers(fight, _attack_advantages_against):
        if aids(adversary, target, fight):
            return True
    return False


def forced_party_target(attacker: Holder, fight: Fight = None):
    """The adversary GM-side content compels `attacker` to swing at, if any.

    None unless something answers, in which case the party's own targeting rule
    applies as usual. The first answer wins - see `party_target_override`.

    One call site, in `combat/policy.py`'s `take_pc_turn`, so a compelled PC's
    target is settled before any of the options are offered a roll.
    """
    _discover()
    for adversary, compel in _gm_offers(fight, _party_target_overrides):
        forced = compel(adversary, attacker, fight)
        if forced is not None:
            return forced
    return None


def apply_on_party_attack_roll(roller: Holder, roll, fight: Fight = None) -> None:
    """Let GM-side content respond to a PC's attack roll. Everything gets its say."""
    _discover()
    for adversary, respond in _gm_offers(fight, _on_party_attack_rolls):
        respond(adversary, roller, roll, fight)


def converted_party_roll(roller: Holder, roll, fight: Fight = None):
    """Give the GM's side a chance to rewrite how a PC's roll came out.

    Returns the roll to carry on with - the rewritten one if anything offered a
    rewrite, otherwise the roll it was given, so the caller can use the result
    unconditionally. At most one conversion applies.

    Called once, at the point the outcome is spent, so everything that reads a
    roll's Hope or Fear reads the same answer.
    """
    _discover()
    for adversary, convert in _gm_offers(fight, _party_roll_conversions):
        replacement = convert(adversary, roller, roll, fight)
        if replacement is not None:
            return replacement
    return roll


def remake_action_roll(
    roller: Holder, roll, remake: Callable, fight: Fight = None, *, only=None,
):
    """Give the party a chance to replace an action roll that has just resolved.

    Returns the roll to carry on with - the replacement if anything offered one,
    otherwise the roll it was given, so a caller can always use the result
    unconditionally.

    **At most one reroll applies.** The first offer wins and the rest are never
    asked, which stops a party stacking Luckbender on top of Adaptability to buy
    three attempts at one roll. Nothing in the SRD forbids that outright, but a
    chain of rerolls off a single trigger is not what any of these features
    describes, and letting it happen would quietly make a failed roll cheap.

    Called immediately after the roll is made and before anything reads it, so a
    replacement is indistinguishable from having rolled that way first. Content
    that rolls its own attack is expected to offer it here, the same contract
    that already applies to `total_roll_bonus` - and for a Spellcast Roll that is
    free, since `content/spellcast.py` does it for every card in every domain.
    Once the final roll stands, clear conditions that disadvantaged this roll only.
    """
    _discover()
    offers = _party_offers(fight, _rerolls, shuffled=only is None)
    if only is not None:
        offers = [(holder, offer) for holder, offer in offers if offer.limited_to == only]
        if len(offers) > 1:
            random.shuffle(offers)
    for holder, offer in offers:
        replacement = offer(holder, roller, roll, remake, fight)
        if replacement is not None:
            roll = replacement
            break
    if fight is not None:
        fight.finish_action_roll(roller)
    return roll


def available_move_rescind(roller: Holder, fight: Fight):
    """Return a roll-specific offer, or None if no feature can undo this move."""
    _discover()
    candidates = [
        found
        for name in roller.named_features
        if (found := _registered(_move_rescinds, name)) is not None
        and found.available(roller, fight)
    ]
    if not candidates:
        return None

    def offer(roll):
        if len(candidates) > 1:
            random.shuffle(candidates)
        for rescind in candidates:
            if (commit := rescind(roller, roll, fight)) is not None:
                return commit
        return None

    return offer


def adversary_miss_reroll(name: str):
    """Offer an adversary a replacement for a missed standard Attack Roll."""
    return _register_hook(_adversary_miss_rerolls, name, ())


def force_adversary_reroll(
    attacker, target, roll, remake: Callable, fight: Fight = None, *, remake_miss=None,
):
    """Give the party a chance to make an adversary re-make the roll it just made.

    The mirror of `remake_action_roll`, and the same contract: the roll to carry
    on with is returned either way, and the first PC willing to pay for it is the
    only one asked.

    `target` is the PC being swung at, who is generally not the PC being asked -
    content here reaches across the table on somebody else's behalf, so it needs
    to see whose behalf that is.

    `fight` may be None - an adversary's attack can be resolved outside a fight,
    in a test - in which case there is no party to ask and the roll stands.
    """
    _discover()
    for holder, offer in _party_offers(fight, _force_rerolls):
        replacement = offer(holder, attacker, target, roll, remake, fight)
        if replacement is not None:
            return replacement
    if remake_miss is not None and not roll.is_success:
        for offer in _available_hooks(_adversary_miss_rerolls, attacker, fight):
            replacement = offer(attacker, target, remake_miss, fight)
            if replacement is not None:
                return replacement
    return roll


def force_adversary_damage_reroll(
    attacker, roll, targets, fight, damage_type, *, amount_for=None,
):
    """Offer the original roll with the already-determined amount for each recipient."""
    _discover()
    if not any(group.count for group in roll.dice_groups):
        return roll
    offers = _party_offers(fight, _force_damage_rerolls)
    if not offers:
        return roll
    hits = tuple(
        (target, roll.total if amount_for is None else amount_for(roll, target))
        for target in targets if hasattr(target, "passive_damage_severity")
    )
    if not hits:
        return roll

    def remake():
        return roll_damage(
            roll.dice_groups, roll.modifier, roll.is_critical, roll.drop_lowest, roll.multiplier,
        )

    for holder, offer in offers:
        replacement = offer(holder, attacker, hits, damage_type, remake, fight)
        if replacement is not None:
            return replacement
    return roll


def can_preview_area_comparisons(adversary, pcs, fight: Fight, *, checks_advantage: bool) -> bool:
    """Whether PC comparisons have only ordinary, read-only roll inputs."""
    _discover()
    def has_hook(table, holder):
        return any(_registered(table, name) is not None for name in holder.named_features)

    if (
        has_hook(_attack_roll_bonuses, adversary)
        or any(has_hook(_evasion_bonuses, pc) for pc in pcs)
        or _party_offers(fight, _force_rerolls, shuffled=False)
    ):
        return False
    return not checks_advantage or not (
        has_hook(_attack_advantages, adversary)
        or any(has_hook(_immunities, pc) for pc in pcs)
        or _gm_offers(fight, _attack_advantages_against, shuffled=False)
        or _party_offers(fight, _adversary_attack_disadvantages, shuffled=False)
    )


def total_damage_bonus(
    holder: Holder, target, fight: Fight, *, trigger: DamageTrigger | None = None,
    exclude_triggers: tuple[DamageTrigger, ...] = (),
) -> int:
    """Everything in the loadout that adds to this attack's damage, summed."""
    _discover()
    total = 0
    for contribute in _available_hooks(_damage_bonuses, holder, fight):
        applies_on = getattr(contribute, "damage_trigger", None)
        if applies_on in exclude_triggers:
            continue
        if trigger is None or applies_on == trigger:
            total += contribute(holder, target, fight)
    return total


def preview_adversary_damage_bonuses(
    holder, target, fight: Fight, stress_available: int, checks_advantage: bool,
):
    """Project opt-in damage bonuses in resolution order, reserving their costs."""
    _discover()
    total = spent = 0
    for hook in _available_hooks(_damage_bonuses, holder, fight):
        if (preview := getattr(hook, "preview", None)) is not None:
            damage, stress = preview(
                holder, target, fight, stress_available - spent, checks_advantage,
            )
            total += damage
            spent += stress
    for ally, hook in _gm_offers(fight, _ally_damage_bonuses, shuffled=False):
        if (preview := getattr(hook, "preview", None)) is not None:
            total += preview(ally, holder, target, fight)
    return total, spent


def total_extra_damage(
    holder: Holder, target, roll, fight=None, *, proficiency_in_pool=False, standard=False,
    landed_costs=None,
) -> list:
    """Every extra damage die this holder's content adds to the roll just made.

    Consulted between the attack roll and the damage roll, with the attack roll
    in hand so content can key on how it came out. Returns dice groups to fold
    into the same `roll_damage` call, so they land before thresholds.

    Anything that rolls its own attack damage is expected to call this, the same
    way it already calls `total_roll_bonus` for the attack itself. That's the
    contract for content that rolls damage rather than swinging a weapon.
    """
    _discover()
    groups: list = []
    for contribute in _available_hooks(_extra_damage, holder, fight):
        if getattr(contribute, "standard_only", False) and not standard:
            continue
        if not (
            proficiency_in_pool and getattr(contribute, "legacy_proficiency", False)
        ):
            commit = getattr(contribute, "on_landed", None)
            if commit is not None and landed_costs is None:
                continue
            added = contribute(holder, target, roll, fight)
            groups.extend(added)
            if added and commit is not None:
                landed_costs.append(commit)
    return groups


def dealt_damage_scaling(holder: Holder, target, fight: Fight = None) -> float:
    """How much this holder's own content multiplies the damage they're dealing.

    One, unless something answers. Asked of the attacker's own features rather
    than of the field, which is what separates it from
    `incoming_damage_multiplier` - see `damage_scaling`. Several answers multiply
    together; the caller passes the product to `roll_damage` and
    `DamageRollResult.total` floors it once.
    """
    _discover()
    multiplier: float = 1
    for name in holder.named_features:
        scale = _registered(_damage_scalings, name)
        if scale is not None:
            answer = scale(holder, target, fight)
            if answer:
                multiplier *= answer
    return multiplier


def dealt_damage_type(holder: Holder, target, printed, fight: Fight = None):
    """The type this holder's weapon hit deals, defaulting to the weapon's own.

    `printed` is what the catalogue says the weapon deals, returned unchanged
    unless content overrides it. The **first** override wins: two cards each
    retyping the same swing is not a state the SRD has, and combining them would
    have to invent a rule for what physical-and-magic-and-something-else means.
    """
    _discover()
    for name in holder.named_features:
        retype = _registered(_damage_typings, name)
        if retype is not None:
            answer = retype(holder, target, fight)
            if answer is not None:
                return answer
    return printed


def total_ally_extra_damage(attacker: Holder, target, roll, fight=None) -> list:
    """Every extra die the *party's* content adds to this attack, from anybody.

    The party-wide twin of `total_extra_damage`, and asked from the same place so
    the dice join one roll and cross the target's thresholds once. Everything
    registered gets its say and the answers accumulate - two PCs each marking the
    same target would both pay out, which is what "when a creature attacks a
    target who is Vulnerable in this way" says.

    Empty without a fight, since there is no party to scan.
    """
    _discover()
    groups: list = []
    for holder, contribute in _party_offers(fight, _ally_extra_damage):
        groups.extend(contribute(holder, attacker, target, roll, fight))
    return groups


def reroll_damage_dice(holder, roll, fight=None, *, first_group_already_offered=0):
    """Let content re-throw individual dice of a damage roll that has just landed.

    Returns the roll to carry on with - a copy with the new results if anything
    was rerolled, otherwise the roll it was given, so a caller can use the result
    unconditionally. The same contract `remake_action_roll` keeps for the attack
    roll, one step further down.

    Every registrant is asked about every die and the answers are OR-ed, with no
    short-circuit: being asked is what lets content that pays for a reroll know
    it happened, and skipping the second responder once the first said yes would
    leave it out of step. Each die is offered exactly one fresh throw.

    Called wherever a *PC* rolls damage. `roll_damage` itself doesn't ask,
    deliberately: dice/ knows nothing about content, and a `reroll_below=`
    parameter existing because of one card is the coupling this registry is for.
    Faces reused from the counter preview have already been offered once.
    """
    _discover()
    responders = [
        found
        for name in holder.named_features
        if (found := _registered(_damage_die_rerolls, name)) is not None
    ]
    if not responders:
        return roll

    results = [list(group_results) for group_results in roll.die_results]
    rerolled = False
    for group_index, (group, group_results) in enumerate(zip(roll.dice_groups, results)):
        start = first_group_already_offered if group_index == 0 else 0
        for index in range(start, len(group_results)):
            value = group_results[index]
            # Listed, not generated: every responder is asked about every die.
            answers = [again(holder, group.sides, value, fight) for again in responders]
            if any(answers):
                group_results[index] = random.randint(1, group.sides)
                rerolled = True

    return replace(roll, die_results=results) if rerolled else roll


def maximise_damage_dice(holder, roll, fight=None):
    """Let content buy the top face of **one** die of a damage roll just made.

    Returns the roll to carry on with - a copy with that die read as its maximum
    if anything claimed one, otherwise the roll it was given, so a caller can use
    the result unconditionally. The same contract `reroll_damage_dice` keeps, and
    called immediately after it.

    **Dice are offered worst-first**, by how far each is from its own top face,
    and the first one a responder accepts ends the scan. Versatile Fighter
    maximises one die and does not say which, so offering them in the order they
    were rolled would make a card's value depend on which die of a pool happened
    to come up badly. A d12 showing 3 is offered before a d6 showing 4.

    Ties keep the order the dice were rolled in, which is stable rather than
    arbitrary: two dice equally far from their maximum are worth the same, so
    there is nothing for a shuffle to decide between.
    """
    _discover()
    responders = [
        found
        for name in holder.named_features
        if (found := _registered(_damage_die_maximums, name)) is not None
    ]
    if not responders:
        return roll

    results = [list(group_results) for group_results in roll.die_results]

    # (shortfall, group index, die index), worst first. `sorted` is stable, so
    # equal shortfalls stay in rolled order.
    offers = sorted(
        (
            (group.sides - value, group_index, die_index)
            for group_index, (group, group_results) in enumerate(
                zip(roll.dice_groups, results)
            )
            for die_index, value in enumerate(group_results)
        ),
        key=lambda offer: -offer[0],
    )

    for shortfall, group_index, die_index in offers:
        if shortfall <= 0:
            # Already showing its top face. Nothing to buy, and offering it would
            # let content spend a Stress on no change at all.
            break
        group = roll.dice_groups[group_index]
        value = results[group_index][die_index]
        if any(claim(holder, group.sides, value, fight) for claim in responders):
            results[group_index][die_index] = group.sides
            return replace(roll, die_results=results)
    return roll


def extra_armor_slots(
    holder, amount: int, hp_to_mark: int, fight=None, damage_type=None
) -> int:
    """How many *additional* Armor Slots this holder marks against the hit.

    Zero unless something they carry says otherwise, and the answers sum - two
    cards each buying a slot buy two. The caller is responsible for clamping to
    the slots actually free; content here says what it wants, not what fits.

    Asked only where a free Armor Slot has already been marked, which is the
    trigger the SRD writes for the one registrant. See `extra_armor_slot`.
    """
    _discover()
    total = 0
    for name in holder.named_features:
        contribute = _registered(_extra_armor_slots, name)
        if contribute is not None:
            total += contribute(holder, amount, hp_to_mark, fight, damage_type)
    return total


def buy_surcharged_armor_reductions(holder, amount, hp_to_mark, fight, damage_type, cost):
    """Offer each extra reduction only while another full payment fits."""
    _discover()
    offers = (
        *((hook, (holder,)) for hook in _available_hooks(_extra_armor_slots, holder, fight)),
        *((hook, (owner, holder)) for owner, hook in _party_offers(fight, _ally_extra_armor_slots)),
    )
    for offer, recipients in offers:
        budget = min(holder.armor_spendable // cost, hp_to_mark)
        if budget <= 0:
            break
        wanted = offer(*recipients, amount, hp_to_mark, fight, damage_type)
        bought = min(wanted, budget)
        holder.mark_armor_slot(bought * cost)
        hp_to_mark -= bought
    return hp_to_mark


def total_help_bonus(helper: Holder, roller: Holder, fight: Fight = None) -> int:
    """Everything `helper` carries that adds to the roll they are helping with.

    Zero unless something answers, and the answers sum. Holder-scoped on the
    helper rather than the roller - see `help_bonus` - and asked once, after the
    helper has been chosen and has paid their Hope.
    """
    _discover()
    total = 0
    for name in helper.named_features:
        contribute = _registered(_help_bonuses, name)
        if contribute is not None:
            total += contribute(helper, roller, fight)
    return total


# One spotlight per combatant per GM turn, unless content says otherwise.
DEFAULT_ACTIVATIONS = 1


def activations_allowed(holder, fight=None) -> int:
    """How many times `holder` may be spotlighted in one GM turn.

    One, unless something they carry raises it. Where two pieces of content both
    answer, the highest wins - a limit is a permission, and the more permissive
    one is what a GM would be working from.

    Called by the GM turn once per candidate. Nothing here knows about
    Relentless; the loop only asks how many activations this adversary is good
    for and then has to afford them.
    """
    _discover()
    allowed = DEFAULT_ACTIVATIONS
    for name in holder.named_features:
        limit = _registered(_activation_limits, name)
        if limit is not None:
            allowed = max(allowed, limit(holder, fight) or DEFAULT_ACTIVATIONS)
    return allowed


def death_move_prevented(target, fight: Fight = None, *, last_hp_marked=True) -> bool:
    """Whether party content stops `target` taking their death move right now.

    False unless something answers, and the first answer wins - see
    `death_move_ward`. Content that averts the death move has already done
    whatever it does instead by the time this returns.

    False without a fight, since there is no party to scan.
    """
    _discover()
    for holder, ward in _party_offers(fight, _death_move_wards):
        if (last_hp_marked or not ward.requires_last_hp) and ward(holder, target, fight):
            return True
    return False


def adversary_attack_is_hobbled(attacker, target, fight: Fight = None) -> bool:
    """Whether party content makes this adversary's attack Disadvantaged.

    False unless something says otherwise. The mirror of
    `party_attack_is_hobbled`, and asked the same way: everything registered gets
    its say and there is no short-circuit, because Disadvantage doesn't stack and
    a second answer costs nothing.

    One call site, in `combat/policy.py`'s `adversary_attack_advantage`, where it
    is folded together with the other three sources rather than overriding them.
    """
    _discover()
    for holder, hobbles in _party_offers(fight, _adversary_attack_disadvantages):
        if hobbles(holder, attacker, target, fight):
            return True
    return False


def apply_attack_missed(
    target, attacker, roll, fight: Fight = None, *, area_miss=None
) -> None:
    """Let the target's own content respond to an attack that just failed.

    Holder-scoped on `target`, which is who the SRD writes such a Reaction for -
    see `attack_missed`. Everything registered is asked and nothing
    short-circuits: a miss is not a resource anybody is competing for.
    """
    _discover()
    for name in target.named_features:
        respond = _registered(_attack_misses, name)
        if respond is not None:
            respond(target, attacker, roll, fight, area_miss=area_miss)


def apply_on_hit(holder: Holder, target, result, fight: Fight) -> None:
    """Let every on-hit ability in the loadout respond to a landed attack."""
    _discover()
    for name in holder.named_features:
        respond = _available_hook(_on_hits, name, holder, fight)
        if respond is None:
            continue
        if not isinstance(target, AttackObject) or getattr(respond, "accepts_objects", False):
            respond(holder, target, result, fight)
        elif result.area_pc_hits:
            respond(
                holder, result.area_pc_hits[0],
                replace(result, hp_marked=result.area_pc_hp_marked, automatic_hit=False),
                fight,
            )


def forced_adversary_target(adversary, fight: Fight = None):
    """The PC party content compels `adversary` to swing at, if any.

    None unless something answers, in which case the GM's own targeting rule
    applies as usual. The first answer wins - two PCs both enrapturing the same
    adversary is not a state the SRD has.

    One call site, in `combat/policy.py`'s `choose_adversary_target`.
    """
    _discover()
    for holder, compel in _party_offers(fight, _adversary_target_overrides):
        forced = compel(holder, adversary, fight)
        if forced is not None:
            return forced
    return None


def total_evasion_bonus(target, attacker, fight: Fight = None) -> int:
    """Everything `target` carries that raises their Evasion against this attack.

    Zero unless something answers, and the answers sum. Consulted once per
    attack, before the roll is made - see `evasion_bonus` for why that is the
    commitment rather than a free question.
    """
    _discover()
    total = 0
    for name in target.named_features:
        contribute = _registered(_evasion_bonuses, name)
        if contribute is not None:
            total += contribute(target, attacker, fight)
    return total


def party_damage_reduction(
    target, amount: int, fight: Fight = None, damage_type=None, *, passive_only=False,
) -> int:
    """How much party content takes off the damage `target` is about to suffer.

    Zero unless something answers. Every registrant is asked and the answers sum,
    since two wards on one hit each reduce it - nothing in the SRD says otherwise
    and taking only the largest would be inventing a rule.

    Called from `PlayerCharacter.take_damage`, after any resistance and before
    the thresholds are read. Never floored here: the caller clamps the damage,
    because "reduced below zero" and "reduced to zero" are the same hit.
    """
    _discover()
    offers = _party_offers(fight, _ally_damage_reductions, shuffled=not passive_only)
    if not passive_only:
        return sum(reduce(holder, target, amount, fight, damage_type) for holder, reduce in offers)

    return sum(
        reduce(holder, target, amount, fight, damage_type, preview=True)
        for holder, reduce in offers if reduce.passive
    )


def apply_ally_on_hit(attacker, target, result, fight: Fight = None, *, copies_only=False) -> None:
    """Let party content respond to a landed attack made by *anyone* in the party.

    The party-wide counterpart of `apply_on_hit`, called from the same place and
    on the same trigger. Everything registered is asked; content decides for
    itself whether this particular attack is one it has a claim on.

    Note the scope is the *conscious* party, so a caster who has gone down stops
    maintaining what they cast. That falls out of `_party_offers` rather than
    being a rule anyone wrote, and it is the sensible reading of a held spell.
    """
    _discover()
    offers = _party_offers(fight, _ally_on_hits, shuffled=not copies_only)
    if copies_only:
        offers = [(holder, respond) for holder, respond in offers if getattr(respond, "copies_attack", False)]
        if len(offers) > 1:
            random.shuffle(offers)
    for holder, respond in offers:
        respond(holder, attacker, target, result, fight)


def total_ally_damage_bonus(attacker, target, fight: Fight = None) -> int:
    """Everything the GM's *other* adversaries add to this one's damage, summed.

    Zero unless something answers, and the answers sum. The GM-side twin of
    `total_damage_bonus` - see `ally_damage_bonus` for why the holder-scoped one
    cannot say this.

    Zero without a fight, since there is no field to scan.
    """
    _discover()
    total = 0
    for holder, contribute in _gm_offers(fight, _ally_damage_bonuses):
        total += contribute(holder, attacker, target, fight)
    return total


def apply_ally_on_spotlight(adversary, fight: Fight = None, paid: bool = False) -> None:
    """Let party content answer an adversary being spotlighted. Everyone gets a say.

    The party-wide counterpart of `apply_on_spotlight`, called from the same moment
    in `combat/fight.py`. `paid` says whether the GM spent Fear to buy this
    spotlight - see `ally_on_spotlight` for why that has to travel.

    Nothing without a fight, since there is no party to scan.
    """
    _discover()
    for holder, respond in _party_offers(fight, _ally_on_spotlights):
        respond(holder, adversary, fight, paid)


def apply_adversary_on_spotlight(
    adversary, fight: Fight = None, paid: bool = False, *, shared: bool = False,
) -> None:
    """Let GM-side content answer an adversary being spotlighted. Everyone gets a say.

    The mirror of `apply_ally_on_spotlight` across the table, called from the same
    moment in `combat/fight.py` and immediately after it. Scanned across the
    living adversaries, so a stat block hears about the whole field taking its
    turns rather than only its own - see `adversary_on_spotlight`.

    The holder is **not** excluded when it is the one being spotlighted: a
    standing aura is no less true on the Harpy's own activation than on anybody
    else's, and content that wants the distinction can compare the two itself.

    Nothing without a fight, since there is no field to scan.
    """
    _discover()
    if not shared:
        for holder, respond in _gm_offers(fight, _adversary_on_spotlights):
            respond(holder, adversary, fight, paid)
    for holder, respond in _gm_offers(fight, _shared_adversary_spotlights):
        respond(holder, adversary, fight, paid)


def apply_stress_marked(holder, amount: int, fight: Fight = None) -> None:
    """Let this holder's own content answer Stress it was just forced to mark.

    Holder-scoped, and everything registered is asked with nothing
    short-circuiting - a marked Stress is not a resource anybody is competing for.

    Called from `Adversary.mark_stress` with whatever fight the caller had. See
    `on_stress_marked` for why it is forced Stress only, and why `fight` can be
    None.
    """
    _discover()
    for name in holder.named_features:
        respond = _available_hook(_on_stress_marked, name, holder, fight)
        if respond is not None:
            respond(holder, amount, fight)


def refuses_stress(holder, amount: int, fight: Fight = None) -> bool:
    """Whether this holder's own content ignores Stress it is being forced to mark.

    False unless something answers, and the first answer wins. See `stress_refusal`
    for why a refusal also stops the overflow into a Hit Point.
    """
    _discover()
    for name in holder.named_features:
        refuse = _registered(_stress_refusals, name)
        if refuse is not None and refuse(holder, amount, fight):
            return True
    return False


def denies_critical_bonus(target, attacker, fight: Fight = None) -> bool:
    """Whether a critical against `target` rolls its damage as an ordinary hit.

    False unless something answers, and the first answer wins - see
    `critical_refusal`. Holder-scoped on whoever is being hit.
    """
    _discover()
    for name in target.named_features:
        refuse = _registered(_critical_refusals, name)
        if refuse is not None and refuse(target, attacker, fight):
            return True
    return False


def total_reaction_roll_bonus(adversary, fight: Fight = None) -> int:
    """Everything this adversary carries that adds to the Reaction Roll it is making.

    Zero unless something answers, and the answers sum. See `reaction_roll_bonus`
    for why this is a separate hook from the attack one.
    """
    _discover()
    total = 0
    for name in adversary.named_features:
        contribute = _registered(_reaction_roll_bonuses, name)
        if contribute is not None:
            total += contribute(adversary, fight)
    return total


def apply_party_spotlight(pc, fight: Fight = None) -> None:
    """Let GM-side content answer this PC taking the spotlight. Everyone gets a say.

    Scanned across the living adversaries - see `on_party_spotlight`. Nothing
    without a fight, since there is no field to scan.
    """
    _discover()
    for holder, respond in _gm_offers(fight, _party_spotlights):
        respond(holder, pc, fight)


def apply_adversary_on_damaged(
    target, amount: int, hp_marked: int, fight: Fight = None
) -> None:
    """Let GM-side content answer any combatant having just marked Hit Points.

    The mirror of `apply_ally_on_damaged` across the table, called from both places
    that hook's trigger happens - a PC taking damage and an adversary taking
    damage - because the one registrant is keyed on "a creature", which the user
    ruled to reach both sides. Scanned across the living adversaries.

    Nothing without a fight, since there is no field to scan.
    """
    _discover()
    for holder, respond in _gm_offers(fight, _adversary_on_damaged):
        respond(holder, target, amount, hp_marked, fight)


def total_attack_roll_bonus(attacker, target, fight: Fight = None) -> int:
    """Everything this adversary carries that adds to the attack roll it is making.

    Zero unless something answers, and the answers sum. Holder-scoped on the
    swinger - see `attack_roll_bonus`.
    """
    _discover()
    total = 0
    for name in attacker.named_features:
        contribute = _registered(_attack_roll_bonuses, name)
        if contribute is not None:
            total += contribute(attacker, target, fight)
    return total


def total_live_difficulty_bonus(target, attacker, fight: Fight = None) -> int:
    """Everything `target` carries that raises its Difficulty against this swing.

    Zero unless something answers, and the answers sum. The mirror of
    `total_evasion_bonus` across the table, and asked from the matching place; see
    `live_difficulty_bonus` for why this and the spawn-time `total_difficulty_bonus`
    are different questions.
    """
    _discover()
    total = 0
    for name in target.named_features:
        contribute = _registered(_live_difficulty_bonuses, name)
        if contribute is not None:
            total += contribute(target, attacker, fight)
    return total


def apply_defeated(defeat, fight: Fight) -> None:
    _discover()
    for respond in _available_hooks(_own_defeats, defeat.target, fight):
        respond(defeat.target, defeat, fight)


def apply_attack_attempt(actor, target, fight: Fight) -> None:
    _discover()
    for holder, respond in _party_offers(fight, _attack_attempts):
        respond(holder, actor, target, fight)


def apply_attack_success(actor, target, result, fight: Fight) -> None:
    _discover()
    for respond in _available_hooks(_attack_successes, actor, fight):
        respond(actor, target, result, fight)


def apply_resolved_hit(actor, target, result, fight: Fight) -> None:
    _discover()
    for respond in _available_hooks(_resolved_hits, actor, fight):
        respond(actor, target, result, fight)


def apply_target_success(actor, target, result, fight: Fight) -> None:
    _discover()
    for holder, respond in _party_offers(fight, _target_successes):
        respond(holder, actor, target, result, fight)


def total_instance_dice(source, target, fight: Fight, *, attack=False, roll=None):
    _discover()
    groups = list(total_ally_extra_damage(source, target, roll, fight)) if attack else []
    if source is not None:
        for contribute in _available_hooks(_instance_dice, source, fight):
            groups.extend(contribute(source, target, roll, fight))
    return groups


def apply_caused_defeat(defeat, fight: Fight) -> None:
    if defeat.source is not None:
        for respond in _available_hooks(_caused_defeats, defeat.source, fight):
            respond(defeat.source, defeat, fight)


def apply_adversary_damage_reactions(damage, hp_marked, defeat, fight: Fight) -> None:
    """Keep holder reactions in stat-block order, regardless of trigger kind."""
    _discover()
    target = damage.target
    for name in target.named_features:
        respond = _available_hook(_on_damaged, name, target, fight)
        if respond is not None:
            respond(target, damage.amount, hp_marked, fight, False, damage.damage_type)
        if defeat is not None:
            respond = _available_hook(_own_defeats, name, target, fight)
            if respond is not None:
                respond(target, defeat, fight)
        if damage.amount > 0:
            respond = _available_hook(_resolved_damage_taken, name, target, fight)
            if respond is not None:
                respond(target, damage, fight)


def apply_damage_dealt(damage, fight: Fight) -> None:
    _discover()
    if damage.amount <= 0:
        return
    if damage.source is not None:
        for respond in _available_hooks(_resolved_damage_dealt, damage.source, fight):
            respond(damage.source, damage, fight)
    for holder, respond in _party_offers(fight, _party_damage_dealt):
        respond(holder, damage, fight)


def apply_ally_defeated(defeated, fight: Fight = None) -> None:
    """Let the rest of the field answer one adversary having just been defeated.

    Scanned across the living adversaries, which by the time this is asked no
    longer includes `defeated` - so a stat block is never told about its own
    defeat here. Everything registered is asked and nothing short-circuits.

    Nothing without a fight, since there is no field to scan.
    """
    _discover()
    for holder, respond in _gm_offers(fight, _ally_defeats):
        if holder is defeated:
            continue
        respond(holder, defeated, fight)


def apply_ally_on_damaged(target, amount: int, hp_marked: int, fight: Fight = None) -> None:
    """Let party content respond to *anyone* in the party having just taken damage.

    The party-wide counterpart of `apply_on_damaged`, called from the same place
    and on the same trigger. Everything registered is asked; content decides for
    itself whether this particular wound is one it has a claim on - usually by
    reading `fight.spotlighted` to see who dealt it.

    The scope is the *conscious* party, exactly as `apply_ally_on_hit`'s is, so a
    caster who has gone down stops maintaining what they cast.
    """
    _discover()
    for holder, respond in _party_offers(fight, _ally_on_damaged):
        respond(holder, target, amount, hp_marked, fight)


def soften_damage(
    character: Holder, amount: int, hp_to_mark: int, fight=None, damage_type=None,
    *, passive_only=False, attack=False, armor_cost=1,
) -> int:
    """Let every damage-response this character carries soften a hit.

    Called once by PlayerCharacter.take_damage. Each response sees what the
    previous one left, so two reductions stack.

    Scans everything the sheet names rather than only the domain-card loadout: a
    class feature softens a hit exactly the way a card does (Unstoppable reduces
    the severity of every hit while it's running), and nothing about this hook
    cares which kind of content registered it.

    `damage_type` is the `DamageType` the hit arrived with, or None, and is
    passed to every response - see `severity_response` for why the type travels
    as an argument rather than as a filter here.
    """
    _discover()
    for name in character.named_features:
        respond = _available_hook(_severity_responses, name, character, fight)
        if respond is not None and (not passive_only or respond.passive):
            if respond.attack_only and not attack:
                continue
            context = {"armor_cost": armor_cost} if respond.uses_armor_cost else {}
            hp_to_mark = respond(character, amount, hp_to_mark, fight, damage_type, **context)
    return hp_to_mark


def extra_spotlight_cost(holder, fight=None) -> int:
    """Fear this combatant costs to spotlight, on top of the turn's own charge."""
    _discover()
    total = 0
    for name in holder.named_features:
        charge = _registered(_spotlight_costs, name)
        if charge is not None:
            total += charge(holder, fight)
    return total


def standard_attack_area(holder, fight=None):
    """The band this combatant's standard attack sweeps, or None for one target.

    First answer wins; nothing in the SRD gives one adversary two of these, and
    combining bands would be inventing a rule.
    """
    _discover()
    for name in holder.named_features:
        area = _registered(_attack_areas, name)
        if area is not None:
            band = area(holder, fight)
            if band is not None:
                return band
    return None


def expanded_standard_attack_targets(holder, targets, fight):
    _discover()
    for expand in _available_hooks(_standard_attack_expansions, holder, fight):
        targets = expand(holder, targets, fight)
    return targets


def standard_attack_target_modifiers(holder, targets, fight):
    _discover()
    bonuses = {}
    for modify in _available_hooks(_standard_attack_target_modifiers, holder, fight):
        for key, amount in modify(holder, targets, fight).items():
            bonuses[key] = bonuses.get(key, 0) + amount
    return bonuses


def apply_on_damaged(
    holder,
    amount: int,
    hp_marked: int,
    fight=None,
    marked_armor: bool = False,
    damage_type=None,
) -> None:
    """Let content react to `holder` having just taken a hit.

    Called by both sides' `take_damage` once the marking is settled, so a feature
    keyed on "marks their last HP" sees the holder already down.

    `marked_armor` says whether an Armor Slot went in against this hit, which only
    the pipeline that marked it can know - see `on_damaged`. Defaulted to False,
    which is the permanent answer on the GM's side: adversaries have no slots.

    `damage_type` is the type the hit arrived with, already resolved by the caller
    - both sides parse it once at the top of `take_damage` and carry it, so this
    hook and the two severity hooks can never disagree about what landed.
    """
    _discover()
    for name in holder.named_features:
        respond = _available_hook(_on_damaged, name, holder, fight)
        if respond is not None:
            respond(holder, amount, hp_marked, fight, marked_armor, damage_type)


def apply_on_attacked(
    holder, attacker, weapon, damage=0, hp_marked=0, fight=None
) -> None:
    """Let content the *target* carries respond to a successful attack on them."""
    _discover()
    for name in holder.named_features:
        respond = _available_hook(_on_attacked, name, holder, fight)
        if respond is not None:
            respond(holder, attacker, weapon, damage, hp_marked, fight)


def apply_before_attacked(holder, attacker, weapon, fight=None) -> None:
    """Let content the *target* carries interrupt an attack about to be rolled.

    Nothing it does can stop the attack; see `before_attacked` for why.
    """
    _discover()
    for name in holder.named_features:
        respond = _available_hook(_before_attacked, name, holder, fight)
        if respond is not None:
            respond(holder, attacker, weapon, fight)


def weapon_hit_counters(holder, attacker, weapon, fight):
    if fight is None:
        return
    _discover()
    for offer in _available_hooks(_weapon_hit_deflections, holder, fight):
        if (counter := offer(holder, attacker, weapon, fight)) is not None:
            yield counter


def apply_weapon_attack_attempt(holder, attacker, weapon, fight):
    if fight is not None:
        _discover()
        for respond in _available_hooks(_weapon_attack_attempts, holder, fight):
            respond(holder, attacker, weapon, fight)


def apply_on_spotlight(holder, fight=None) -> None:
    """Let content fire on its holder taking the spotlight, before they act."""
    _discover()
    for name in holder.named_features:
        respond = _available_hook(_on_spotlight, name, holder, fight)
        if respond is not None:
            respond(holder, fight)


def skips_spotlight(holder, fight=None) -> bool:
    """Whether anything this combatant carries spends their activation on nothing.

    False unless something says otherwise. Everything registered is asked - none
    of them may be skipped once one answers True, because being asked is the
    commitment and content that alternates flips its own state when consulted.
    Short-circuiting would leave a second such feature out of step with the
    turn it thinks it is on.
    """
    _discover()
    skipped = False
    for name in holder.named_features:
        prepares = _registered(_skip_spotlight, name)
        if prepares is not None and prepares(holder, fight):
            skipped = True
    return skipped


def spotlights_while_defeated(holder, fight=None) -> bool:
    """Whether the GM may still spotlight this combatant now that it is down.

    False unless something it carries says otherwise. Asked by the GM turn when
    it builds its list of candidates, and only ever of a defeated combatant - so
    for every adversary in the catalogue but one this is never reached at all.
    """
    _discover()
    for name in holder.named_features:
        allows = _registered(_spotlight_while_defeated, name)
        if allows is not None and allows(holder, fight):
            return True
    return False


def standard_hit_replacement(name: str):
    """Offer fixed damage after a successful standard attack comparison."""
    return _register_hook(_standard_hit_replacements, name, ())


class StandardHitReplacement(NamedTuple):
    amount: int
    damage_type: DamageType
    commit: Callable


def offer_standard_hit_replacement(holder, target, roll, fight):
    """Forecast the damage now; commit costs only if defenses let the hit stand."""
    if fight is not None:
        _discover()
        for offer in _available_hooks(_standard_hit_replacements, holder, fight):
            replacement = offer(holder, target, roll, fight)
            if replacement is not None:
                return replacement
    return None


def standard_attack_damage(holder, target, roll=None, fight=None):
    """The dice this combatant's standard attack should roll instead, if any.

    Returns `(dice_groups, modifier)` or None. First answer wins: nothing in the
    SRD gives one adversary two of these, and combining two replacements would be
    inventing a rule rather than following one.

    `roll` is the attack roll that landed, for content keyed on how it came out.
    """
    _discover()
    for swap in _available_hooks(_standard_damage, holder, fight):
        replacement = swap(holder, target, roll, fight)
        if replacement is not None:
            return replacement
    return None


def preview_standard_attack_damage(holder, target, fight: Fight, base: float, advantage):
    """Expected ordinary damage under the first applicable replacement."""
    _discover()
    expected = 0.0
    remaining = 1.0
    for hook in _available_hooks(_standard_damage, holder, fight):
        if (preview := getattr(hook, "preview", None)) is None:
            continue
        if (offer := preview(holder, target, fight, advantage)) is not None:
            chance, dice, modifier = offer
            expected += remaining * chance * mean_damage(dice, modifier)
            remaining *= 1 - chance
            if not remaining:
                break
    return expected + remaining * base


def standard_attack_damage_type(holder):
    """The type this combatant's standard attack deals instead, if anything says.

    None unless content answers; first answer wins, since nothing in the SRD
    gives one stat block two of these and combining two would be inventing a
    rule. One call site, in `Adversary.type_of_damage`.
    """
    _discover()
    for name in holder.named_features:
        override = _registered(_standard_damage_types, name)
        if override is not None:
            stated = override(holder)
            if stated is not None:
                return stated
    return None


def total_difficulty_bonus(holder) -> int:
    """Everything this stat block carries that raises its Difficulty, summed.

    Called once, by `Adversary.spawn`, and never during a fight - see
    `difficulty_bonus` for why the bonus is resolved into the number rather than
    asked for on every roll. No `fight` argument for the same reason: there is no
    fight yet when this runs.
    """
    _discover()
    total = 0
    for name in holder.named_features:
        contribute = _registered(_difficulty_bonuses, name)
        if contribute is not None:
            total += contribute(holder)
    return total


def deals_direct_damage(holder, fight=None) -> bool:
    """Whether this combatant's attacks bypass the target's Armor Slot right now.

    False unless something they carry says otherwise. One call site, in the
    adversary's standard attack; PC weapons don't ask because no PC content deals
    direct damage yet.
    """
    _discover()
    for name in holder.named_features:
        grants = _registered(_direct_damage, name)
        if grants is not None and grants(holder, fight):
            return True
    return False


def harden_damage(
    character, amount: int, hp_to_mark: int, fight=None, damage_type=None
) -> int:
    """Let everything this combatant carries make an incoming hit cost more.

    The mirror of `soften_damage`, and called immediately after it by whoever is
    taking the damage - both sides of the table, since an adversary's Weak
    Structure and a PC's armor are the same shape of thing pointed in opposite
    directions.

    Running second is what makes "when you mark HP" honest: by the time this is
    asked, the softening has had its say, so a hit fully absorbed by armor and a
    domain card is sitting at zero and content that only fires on a real mark can
    see that.

    `damage_type` travels the same way it does through `soften_damage`, and for
    the same registrants' sake: the Construct's Weak Structure is physical-only.
    """
    _discover()
    for name in character.named_features:
        respond = _registered(_severity_increases, name)
        if respond is not None:
            hp_to_mark = respond(character, amount, hp_to_mark, fight, damage_type)
    return hp_to_mark


def refuses_condition(holder, condition, fight=None) -> bool:
    """Whether anything `holder` carries stops `condition` landing at all.

    False unless something says otherwise, and the first refusal wins - once a
    condition has been refused there is nothing left for a second piece of content
    to refuse, and asking on would charge two per-rest uses for one dodge.

    One call site, in `FightState.apply_condition`, which is what makes "when you
    would gain a condition" a moment content can be asked about. See
    `condition_refusal` for why this is not `is_immune_to`.
    """
    _discover()
    for name in holder.named_features:
        refuse = _available_hook(_condition_refusals, name, holder, fight)
        if refuse is not None and refuse(holder, condition, fight):
            return True
    return False


def is_immune_to(holder: Holder, condition: str, fight=None) -> bool:
    """Whether anything this holder carries turns `condition` off right now.

    One call site per condition the simulator tracks. Content answers for itself;
    nothing here knows which feature grants what.
    """
    _discover()
    for name in holder.named_features:
        grants = _registered(_immunities, name)
        if grants is not None and grants(holder, condition, fight):
            return True
    return False


def find_shielder(target: Holder, party: list) -> Interception | None:
    """An ally who steps in front of `target`, or None if nobody does.

    Called once by the turn policy, before an adversary's attack is rolled. The
    first willing ally goes: a party with two Guardians both shielding the same
    PC is not worth the code it would take to arbitrate.

    Whether stepping in is worthwhile is the content's business, not this
    function's - it says no by returning False.
    """
    _discover()
    for ally in party:
        if ally is target:
            continue
        for name in ally.named_features:
            steps_in = _registered(_guards, name)
            if steps_in is not None and steps_in(ally, target):
                return Interception(
                    shielder=ally, card=name, armor_for_hit=steps_in.armor_for_hit,
                )
    return None

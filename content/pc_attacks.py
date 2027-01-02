"""Ordinary PC attack comparisons and rolled damage, separate from cast gates."""

from dataclasses import replace

from dice.common import AdvantageState, combined
from dice.damage import DiceGroup, roll_damage

from .action_cost import reserve_action_roll
from .aoe import targets_beaten
from .damage_types import rolled_damage_type
from .offense import DamageOffer
from .pc_resolution import begin_attack, check_attack_targets, compared, redirect_landed_hits
from .registry import (
    DamagePool,
    DamageTrigger,
    adjust_damage_pool,
    ally_granted_attack_advantage,
    apply_before_attacked,
    apply_attack_missed,
    apply_final_party_roll,
    apply_on_attacked,
    damage_proficiency_bonus,
    denies_critical_bonus,
    granted_attack_advantage,
    maximise_damage_dice,
    party_attack_is_hobbled,
    reroll_damage_dice,
    total_damage_bonus,
    total_extra_damage,
    total_instance_dice,
    total_live_difficulty_bonus,
)
from .rolls import is_tag_team_roll
from .spellcast import prepared_action_roll, spellcast, target_disadvantage


def finish_damage_dice(actor, damage, fight, *, first_group_already_offered=0):
    rerolled = reroll_damage_dice(
        actor, damage, fight, first_group_already_offered=first_group_already_offered,
    )
    return maximise_damage_dice(actor, rerolled, fight)


def pc_damage_roll(
    actor, fight, *, dice_groups=(), proficiency_die=None, extra_proficiency=0,
    modifier=0, target=None, attack_roll=None, spellcast_roll=None,
    hits=(), committed_bonus=0, extra_dice=(), critical=False, legacy=False,
):
    """Roll PC damage once; only an attack can supply landed-attack riders."""
    if legacy:
        return roll_damage(
            list(dice_groups) + list(extra_dice), modifier,
            critical or bool(spellcast_roll and spellcast_roll.is_critical),
        )
    groups = list(dice_groups)
    if proficiency_die is not None:
        groups.insert(0, DiceGroup(
            actor.proficiency + extra_proficiency, proficiency_die,
        ))
    pool = adjust_damage_pool(
        actor, None, DamagePool(groups, modifier=modifier), fight, roll=attack_roll,
    )
    if proficiency_die is not None or hits:
        # A landed attack can change focus even if this pool ignores Proficiency.
        proficiency_bonus = damage_proficiency_bonus(actor, fight, hits=hits)
        if proficiency_die is not None and proficiency_bonus:
            base, *other = pool.dice_groups
            pool = pool._replace(dice_groups=[replace(base, count=base.count + proficiency_bonus), *other])
    bonus = committed_bonus + total_damage_bonus(
        actor, target, fight, trigger=DamageTrigger.DAMAGE_ROLL,
    )
    if attack_roll is not None or (spellcast_roll is not None and spellcast_roll.is_success):
        bonus += total_damage_bonus(actor, target, fight, trigger=DamageTrigger.SUCCESS)
    roll = roll_damage(
        dice_groups=pool.dice_groups + list(extra_dice), modifier=pool.modifier + bonus,
        is_critical=critical or bool((attack_roll or spellcast_roll)
                                     and (attack_roll or spellcast_roll).is_critical),
        drop_lowest=pool.drop_lowest,
    )
    return finish_damage_dice(actor, roll, fight)


class PCAttack:
    """One attack roll, with a prepared comparison for each intended target."""

    def __init__(self, actor, target, fight, *, area=None, trait=None, secondary=False,
                 domain=None):
        self.actor = actor
        self.target = target
        self.fight = fight
        self.area = area
        self.targets = [target] if area is None else area
        self.trait = trait
        self.secondary = secondary
        self.domain = domain
        self.tag_team = is_tag_team_roll(actor)
        self.bonuses_prepared_for = None

    def roll(self):
        with reserve_action_roll(self.actor, self.fight) as allowed:
            return self._roll() if allowed else None

    def _roll(self):
        if self.tag_team:
            roll = spellcast(
                self.actor, self.target, self.fight, area=self.area is not None,
                domain=self.domain, attack=True,
            )
            return compared(roll, self.targets, (), attack=True) if roll is not None else None

        actor, target, fight = self.actor, self.target, self.fight
        trait = self.trait if self.trait is not None else getattr(actor, "spellcast_trait", "")
        if trait not in actor.traits:
            return None

        begin_attack(actor, self.targets, fight)
        self.bonus = total_damage_bonus(actor, target, fight, trigger=DamageTrigger.BEFORE_ATTACK)
        for foe in self.targets:
            apply_before_attacked(foe, actor, None, fight)
        advantage = granted_attack_advantage(actor, target, fight)
        ally_advantage = ally_granted_attack_advantage(actor, target, fight)
        self.comparisons = [
            (foe, foe.difficulty + total_live_difficulty_bonus(foe, actor, fight),
             combined(
                 target_disadvantage(foe, fight, attack=True),
                 AdvantageState.DISADVANTAGE
                 if party_attack_is_hobbled(actor, foe, None, fight)
                 else AdvantageState.NONE,
             ))
            for foe in self.targets
        ]

        def compare(roll_dice, *, advantage_state=AdvantageState.NONE, difficulty=None, **kwargs):
            self.open_advantage = combined(advantage, ally_advantage, advantage_state)
            advantages = [
                combined(advantage, ally_advantage, advantage_state, defense)
                for _, _, defense in self.comparisons
            ]
            # A single d6 is shared, even when only some comparisons use it.
            swing = next(
                (state for state in advantages if state is not AdvantageState.NONE),
                self.open_advantage if self.area is not None else AdvantageState.NONE,
            )
            rolled = roll_dice(
                advantage_state=swing,
                difficulty=min(against for _, against, _ in self.comparisons),
                **kwargs,
            )
            self.advantages = advantages
            if self.area is None:
                return replace(
                    rolled, missed_targets=(id(target),) if rolled.is_success is False else (),
                )
            comparisons = [
                replace(rolled, advantage_state=state, difficulty=against)
                for (_, against, _), state in zip(self.comparisons, advantages)
            ]
            return replace(
                max(comparisons, key=lambda roll: roll.total - roll.difficulty),
                missed_targets=tuple(
                    id(foe) for foe, result in zip(self.targets, comparisons)
                    if result.is_success is False
                ),
            )

        roll = prepared_action_roll(
            actor, target, fight, trait, self.comparisons[0][1],
            is_spellcast=self.trait is None, compare=compare, secondary=self.secondary,
            domain=self.domain,
        )
        ordinary_hits = self.hits(roll)
        hits = check_attack_targets(actor, self.targets, ordinary_hits, fight, checked=roll.decoy_checks)
        hit_ids = {id(foe) for foe in hits}
        if ordinary_hits and not hits:
            roll = replace(roll, attack_deflected=True)
        for (foe, difficulty, _), advantage_state in zip(self.comparisons, self.advantages):
            if id(foe) not in hit_ids:
                apply_attack_missed(
                    foe, actor, replace(roll, difficulty=difficulty, advantage_state=advantage_state),
                    fight,
                )
        roll = replace(roll, missed_targets=tuple(id(foe) for foe in self.targets if id(foe) not in hit_ids))
        if self.secondary:
            apply_final_party_roll(actor, roll, fight)
        return redirect_landed_hits(compared(roll, self.targets, (), attack=True), hits, fight)

    def recipient(self, roll):
        return roll.hit_recipient(self.target)

    def hits(self, roll):
        if roll.is_attack and roll.compared_targets:
            return list(roll.successful_targets)
        if self.area is None:
            return [self.target] if roll.is_success else []
        if self.tag_team:
            return targets_beaten(roll, self.targets)
        return [
            foe for (foe, against, _), state in zip(self.comparisons, self.advantages)
            if replace(roll, advantage_state=state, difficulty=against).is_success
        ]

    def unopposed_total(self, roll):
        """A secondary effect's DC must not borrow a particular foe's defense."""
        if self.tag_team:
            return roll.total
        return replace(roll, advantage_state=self.open_advantage).total

    def damage(
        self, roll, *, dice_groups=(), proficiency_die=None, extra_proficiency=0,
        modifier=0, hits=None, shared=False,
    ):
        groups = list(dice_groups)
        if self.tag_team:
            if proficiency_die is not None:
                groups.insert(0, DiceGroup(self.actor.proficiency + extra_proficiency, proficiency_die))
            groups += total_extra_damage(self.actor, self.target, roll, self.fight)
            return roll_damage(groups, modifier, is_critical=roll.is_critical)

        hits = self.hits(roll) if hits is None else hits
        # A shared pool takes the attacker's riders once, using a target that
        # actually got hit rather than the nominated target of a missed sweep.
        target = next((foe for foe in hits if foe is self.target), hits[0])
        extra = total_extra_damage(
            self.actor, target, roll, self.fight, proficiency_in_pool=True,
        )
        target_dice = []
        if self.area is None and not shared:
            target_dice = total_instance_dice(
                self.actor, target, self.fight, attack=True, roll=roll,
            )
            self.bonuses_prepared_for = target
        damage = pc_damage_roll(
            self.actor, self.fight, dice_groups=groups, proficiency_die=proficiency_die,
            extra_proficiency=extra_proficiency, modifier=modifier, target=target,
            attack_roll=roll, hits=hits, committed_bonus=self.bonus, extra_dice=extra + target_dice,
        )
        if target_dice:
            damage = replace(damage, target_only_groups=len(target_dice))
        return self.damage_against(target, damage) if self.area is None and not shared else damage

    def damage_against(self, target, damage):
        if (not self.tag_team and damage.is_critical
                and denies_critical_bonus(target, self.actor, self.fight)):
            return replace(damage, is_critical=False)
        return damage

    def deal_rolled(self, target, damage, damage_type, *, tally=None):
        """Deal a rolled hit with its base type and all typed bonus dice."""
        if tally is not None:
            damage = self.damage_against(target, damage)
        return (yield from self.deal(
            target, damage.total, rolled_damage_type(damage_type, damage),
            tally=tally, critical=damage.is_critical,
        ))

    def deal(self, target, amount, damage_type, *, tally=None, friendly=False,
             critical=False):
        unmarked = target.hp_unmarked
        marked = yield self.offer(
            target, amount, damage_type, critical=critical,
            single_target_attack=self.area is None and tally is None and not self.tag_team,
        )
        if tally is not None:
            tally.record(marked, unmarked, friendly=friendly)
        self.after_damage(target, amount, marked)
        return marked

    def offer(self, target, amount, damage_type, *, critical=False, single_target_attack=False):
        return DamageOffer(
            target, amount, damage_type, single_target_attack=single_target_attack,
            source=self.actor, attack=True, critical=critical,
            bonuses_prepared=self.bonuses_prepared_for is target,
            recipient_resolved=True,
        )

    def deal_now(self, target, amount, damage_type, *, tally=None, critical=False):
        unmarked = target.hp_unmarked
        marked = self.offer(target, amount, damage_type, critical=critical).apply(self.fight)
        if tally is not None:
            tally.record(marked, unmarked)
        self.after_damage(target, amount, marked)
        return marked

    def after_damage(self, target, amount, marked):
        if not self.tag_team:
            apply_on_attacked(target, self.actor, None, amount, marked, self.fight)

# Daggerheart Combat Simulation

The simulator helps a GM tune the deadliness of a Daggerheart Session for a
particular party by comparing combat outcomes, length, and cost across
Variations. It models combat, not the whole game.

## Language

### Encounter tuning

**Experiment**:
A named encounter-tuning question and the **Variations** compared to answer it.
_Avoid_: Encounter (for the whole comparison)

**Variation**:
One named alternative within an **Experiment**, specifying the **Encounter**
or **Encounter sequence** to evaluate.

**Encounter**:
The setup for a **Fight**: the party, the opposition, and the opening conditions.
_Avoid_: Fight (when referring to the setup)

**Fight**:
One playthrough of an **Encounter**. The same setup can produce different outcomes.
_Avoid_: Run (when referring to a single playthrough)

**Encounter sequence**:
An ordered list of **Encounters** for the same party within one **Session**,
where the outcome of one **Fight** can affect the starting state of the next.
_Avoid_: Experiment (for the chain itself)

**Simulation**:
One playthrough of a **Variation**: a single **Fight** or one **Session** of
sequenced **Fights**.

**Simulation run**:
A batch of independent **Simulations** of the same **Variation**, used to
estimate its outcomes, length, and cost to the party.

**Stat block**:
The baseline stats and features of an adversary type or **Environment**,
distinct from their state during a particular **Fight**.

**Environment**:
A **Stat block** for the setting or situation around the PCs and adversaries
in a **Scene**, with its own Difficulty and features.

**Adversary group**:
A specified number of adversaries from the same **Stat block**, all sharing
the same **Overrides**, if any.

**Override**:
A change to a **Stat block** for one **Adversary group**, leaving the baseline
and other groups unchanged.

### Combat and reporting

**Scene**:
A unit of play in the fiction and the scope for scene-limited effects. When a
**Fight** ends, its **Scene** ends even if the party stays in the same place.

**Session**:
One sitting of play at the table, which may contain multiple **Scenes** and
**Rests**. A new **Session** does not imply a **Rest**.

**Rest**:
A short or long period of downtime in the fiction that can restore resources or
refresh limited uses, distinct from a break between **Sessions**.

**Spotlight**:
The opportunity to act, which passes between the party and the GM instead of
following a fixed initiative order.
_Avoid_: Initiative, round

**GM turn**:
One stretch in which the GM holds the **Spotlight**, potentially including
several **Adversary activations**.
_Avoid_: GM round

**Adversary activation**:
One adversary's opportunity to act during a **GM turn**. The same adversary can
receive more than one activation when a feature allows it.

**PC round**:
A fight-length measure equal to the number of PC actions divided by the party
size, not a phase of play.

**GM round**:
A fight-length measure equal to the number of **Adversary activations** divided
by the party size, not the number of **GM turns**.

**Unresolved fight**:
A **Fight** that reaches the action limit without a party victory or defeat.
Its outcome is left to the fiction; its state at the cap is the end state used
to continue an **Encounter sequence**.
_Avoid_: Draw, defeat

**Total party kill (TPK)**:
An outcome in which every PC dies. It is not the same as a party defeat in
which all PCs are unconscious.

**Death move**:
The move a PC makes when they mark their last unmarked Hit Point or an effect
directly requires it, unless another effect prevents the move. Making a
**Death move** does not necessarily mean the PC dies.

**Barely survived**:
A PC ended the **Session** with exactly one unmarked Hit Point and no unmarked
Armor Slots.

**Made a death move and survived**:
A PC ended the **Session** alive after making a **Death move** in a **Fight**
that ended with at least one other PC standing to get them back up.

**Deadliness**:
The risk of severe outcomes across **Simulations** of a **Variation**: that a
given PC **Barely survived** or **Made a death move and survived**, and that
the party suffered a **Total party kill**. Report these separately rather than
combining them into a score.

### Combat rolls

See [Roll types](SIMULATION-RULES.md#roll-types) for the full taxonomy and
which rolls the simulator models.

**PC Action Roll**:
A PC's Duality Dice roll to resolve an action under the **Spotlight**.

**Trait Roll**:
A **PC Action Roll** for an ordinary check using a named character trait.
_Avoid_: Ability check, trade roll

**Attack Roll**:
A roll to determine whether an attack hits, distinct from the roll that
determines how much damage it deals.

**Spellcast Roll**:
A **PC Action Roll** to resolve magic using the PC's Spellcast trait. It is
also an **Attack Roll** when the cast is meant to deal damage.

**Reaction Roll**:
A roll made in response to an effect, not an action under the **Spotlight**.

### Combat resolution

**Attack**:
An attempt by an attacker against one or more targets. An **Attack** can
include a target it misses and can hit more than one target.

**Hit**:
A successful **Attack** against one target. A **Hit** need not deal damage,
and negating its damage does not by itself make the **Attack** fail.

**Magical effect**:
A combat effect identified as magic, whether or not it involves an **Attack**
or deals magic damage.

**Damage instance**:
Damage dealt together to one target, even when it has more than one type.

**Effective damage threshold**:
The damage threshold that applies when checked, including any temporary
bonuses that apply at that moment.

**Adversary defeat**:
The moment an adversary goes down, whether from a **Damage instance** or another
effect. An immediate revival can return the adversary to the **Fight** without
undoing that the defeat happened.

### Simulation scope

**Simulation policy**:
A standing choice the simulator makes on behalf of a player or GM when the
game leaves the decision to them.
_Avoid_: Rules interpretation

**Rules interpretation**:
The simulator's reading of an ambiguous or underspecified game rule, rather than
a choice the rule leaves to a player or GM.

**Coverage**:
The account of which effects of named content the simulator represents or leaves
out. Each assessed effect has one of four states: **Modelled**, **No effect**,
**Movement**, or **Insignificant**.

**Modelled**:
A **Coverage** state for an effect the simulator represents, whether during
a **Fight**, between **Fights**, or in the **Character Sheet**.

**No effect**:
A **Coverage** status for an effect assessed as changing neither what happens
in a **Fight** nor the starting state of the next **Fight** in an
**Encounter sequence**.
Use **Movement** for omitted positioning effects themselves.
_Avoid_: Declared Gap

**Movement**:
A **Coverage** status for an effect omitted because the simulator does not
track the positions, movement, or terrain the effect depends on.

**Insignificant**:
A **Coverage** status for content assessed and omitted because its effect on a
**Fight** was judged too small to model.
_Avoid_: Declared Gap

**Out of combat**:
Describes an effect that takes place outside a **Fight**, not whether it is
**Modelled**. It can change the starting state of the next **Fight** in an
**Encounter sequence**.

**Character Sheet**:
The read-only source of resolved starting values, including applicable
permanent bonuses. Simulated changes, including temporary bonuses and changes
carried between **Fights**, never write back to the **Character Sheet**.

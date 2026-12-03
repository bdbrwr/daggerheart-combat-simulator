# Daggerheart Combat Simulation

The simulator helps tune Daggerheart adversaries against a particular party by
comparing how often the party wins, how long fights last, and what they cost.
It models combat, not the whole game.

## Language

### Encounter tuning

**Experiment**:
A named encounter-tuning question and the **Variations** compared to answer it.
_Avoid_: Encounter (for the whole comparison)

**Variation**:
One named alternative within an **Experiment**, specifying the **Encounter**
to evaluate.

**Encounter**:
The setup for a **Fight**: the party, the opposition, and the opening conditions.
_Avoid_: Fight (when referring to the setup)

**Fight**:
One playthrough of an **Encounter**. The same setup can produce different outcomes.
_Avoid_: Run (when referring to a single playthrough)

**Simulation run**:
A batch of independent **Fights** using the same **Encounter**, used to estimate
its outcomes, length, and cost to the party.

**Stat block**:
The baseline stats and features for a kind of adversary, distinct from any
individual adversary in a **Fight**.

**Adversary group**:
A specified number of adversaries from the same **Stat block**, all sharing
the same **Overrides**, if any.

**Override**:
A change to a **Stat block** for one **Adversary group**, leaving the baseline
and other groups unchanged.

### Combat and reporting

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
We expect this to be resolved in another way in the fiction.
_Avoid_: Draw, defeat

### Simulation scope

**Simulation policy**:
A standing choice the simulator makes on behalf of a player or GM when the
game leaves the decision to them.
_Avoid_: Rules interpretation

**Rules interpretation**:
The simulator's reading of an ambiguous or underspecified game rule, rather than
a choice the rule leaves to a player or GM.

**Coverage**:
The account of what named content the simulator represents or leaves out for
the party and the opposition. Different effects of the same ability can have
different **Coverage** statuses.

**Modelled**:
A **Coverage** status for content whose effects are represented in a **Fight**.

**No effect**:
A **Coverage** status for an effect assessed as changing neither what happens
in a **Fight** nor the starting state of the next **Fight** in a sequence.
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
A **Coverage** status for an effect that takes place between **Fights** and can
change the starting state of the next **Fight** in the sequence.

**Character Sheet**:
A **Coverage** status for an effect represented directly on the character sheet
rather than applied again during a **Fight**.

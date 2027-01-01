# Simulator roadmap

The goal is to help a GM tune a Session to the intended deadliness for a
particular party, whether it contains one Fight or a sequence. Use the
simulator to make the prepared Session challenging enough rather than counting
on the GM to make it harder at the table. The GM can still make softer moves
in play. It remains a combat simulator, not a full Daggerheart rules engine.
This roadmap describes milestones; GitHub holds the specs, implementation
issues, and dependencies.

## SRD coverage

Use the [Daggerheart SRD 2.0](https://daggerheart.com/srd) as the reference.
Inventory effects that can change a fight or the starting state of the next
fight. Distinguish modelled effects, deliberate omissions, and work still to
assess or implement. A catalogued stat block does not mean every effect runs.
Use the [coverage vocabulary](../GLOSSARY.md#simulation-scope) and document
approved policies and interpretations in [Simulation Rules](../SIMULATION-RULES.md).

Player-side gaps remain visible in the
[domain-card ledger](../domain_cards/PORTED.md) and
[Simulation Rules](../SIMULATION-RULES.md#3-coverage-and-rules-outside-the-current-model).
This roadmap does not commit to a complete player-content port.
The [effect coverage audit](EFFECT-COVERAGE-AUDIT.md) records the gaps found in
[#25](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/25). Fixes
belong in their own issues, not in the coverage state vocabulary.

### Adversaries

Tier 1 is complete under the current porting scope, and the first Tier 2
batch is ported. Continue with Tier 2 in the small, reviewable batches described by the
[adversary porting ledger](../adversaries/PORTED.md). Identify shared mechanics
that block multiple stat blocks so they can be specified once, with a concrete
adversary to verify them against.

### Environments

Audit SRD environment stat blocks for features that change a Fight or its
starting state. Distinguish those from features whose only effects are in
exploration, social play, or positioning the simulator does not currently track.
The first implementation milestone is one Encounter where an SRD
environment feature has an observable effect in a seeded Fight. Use that
example to settle how an Environment is selected, when its features act, and
how their Coverage is reported before batching more stat blocks. Modelling an
Environment does not by itself require a map or a movement engine.

## Sequenced combat

Compare how the same party holds up across an Encounter sequence within one
Session. Each simulated playthrough is an independent Session; there are no
Session boundaries between its Fights. Carrying party state from one Fight to
the next is the foundation for these milestones, not a milestone on its own:

- **Authored Rest schedules:** The GM sets no Rest, a short Rest, or a long
  Rest at each transition in a Variation. To compare a short Rest with no Rest
  at the same point, author two Variations. The simulator does not decide
  whether to rest or which type of Rest to take.
- **Downtime recovery:** During an authored Rest, the simulator chooses the
  most effective downtime moves for each PC. The recovery spec will define
  how to weigh results, such as clearing Hit Points versus clearing Stress.
  Show what each PC recovers and what the party takes into the next Fight.
- **Rest-limited abilities and effects:** Track spent uses across Fights, refresh
  them at the appropriate Rest, and end ongoing effects at the boundary their
  rules specify. A short Rest must not refresh a once-per-long-rest ability or
  end an effect that lasts until the next long Rest.
- **Once-per-session abilities:** Track spent uses across the entire Encounter
  sequence. Neither a short Rest nor a long Rest refreshes them.

Start by comparing Rest schedules that fit the fiction. Then use the preferred
schedule as a baseline for new Variations that tune individual Encounters, for
example by changing an adversary's damage or Difficulty. Compare the resulting
deadliness across the whole Session; use individual Fight results to see what
drove the difference.

Report deadliness across simulations of each Variation:

- **Barely survived, per PC:** Ended the Session with exactly one unmarked Hit
  Point and no unmarked Armor Slots.
- **Made a death move and survived, per PC:** Made at least one death move
  in a Fight that ended with another PC still standing to get them back up,
  and was alive at the end of the Session. If everyone went down in that
  Fight, it does not count as a survived death move.
- **Total party kill, per party:** Every PC died during the Session. The
  simulator currently models Avoid Death, not PC deaths, so TPK likelihood is
  not modelled. An unconscious party is not a TPK.

Use seeded examples to verify each boundary and preserve the existing
single-Encounter workflow. Ending a Fight ends its Scene. At the action cap,
leave the outcome to the fiction rather than simulating a resolution. The next
Fight continues in the same Simulation, using the capped Fight's end state as
the input to the between-Fight transition.

The specs should decide what carries over, what starts fresh, what counts as
the best recovery, and what happens after a party defeat. Campaign progression
and branching are outside this scope.

## Glossary

Use the [Glossary](../GLOSSARY.md) to keep SRD terms and simulator terms
distinct. The first pass establishes the vocabulary needed for the milestones
above. As specs settle new meanings, update the glossary and keep gameplay
decisions in Simulation Rules rather than in definitions.

## From milestones to issues

Link each spec to the roadmap heading it advances. Reuse an existing issue when
it already covers the work; otherwise, split the agreed spec into small,
independently verifiable implementation issues. Link them to the spec and use
GitHub blocking dependencies only where one issue genuinely gates another.
Keep issue status in GitHub and change this page when the direction or a
milestone changes.

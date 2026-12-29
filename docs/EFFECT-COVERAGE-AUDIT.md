# Effect coverage audit — #25

The audit separates the four [coverage states](../GLOSSARY.md#simulation-scope)
from missing mechanics. An approved policy or proxy that produces the intended
simulation effect is Modelled. Character Sheet describes where a Modelled
effect is represented; out of combat describes when it runs. A name the loader
cannot match is a diagnostic, not an assessment of an effect.

## Confirmed gaps to fix separately

These are known differences in the existing implementation, not a fifth
coverage state. The fix for each group should decide any open rule or policy
before changing fight results.

Issues opened: [between-fight effects #61](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/61),
[event dispatch #62](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/62),
[companions #63](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/63),
[typed damage #64](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/64),
[attack identity #65](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/65),
[roll gates #66](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/66),
[non-weapon hooks #67](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/67),
[secondary weapons #68](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/68),
[adversary corrections #69](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/69),
[player roster #70](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/70),
[player card corrections #71](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/71), and
[items #72](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/72).

| Follow-up | Effects observed in the audit |
|---|---|
| [#19 Tag Team Rolls](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/19) and [#20 Tactician](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/20) | PC Tag Team Rolls do not exist; Tactician's d20 Hope Die cannot trigger. Its separate Experience effect runs. |
| Share PC attack and damage hooks with spells | Reckless and Battle Cry miss independently rolled spell attacks. Non-weapon pools miss Not Good Enough, Versatile Fighter, Rage Up, Frenzy, Force of Nature, Voice of Reason, Never Upstaged, and Midnight-Touched. Deadly Focus adds a separate weapon die instead of increasing Proficiency for all relevant rolls. Adversary hooks for Armor-Shredding Shards, Magical Reflection, Burning, Swashbuckler, In Your Face, Fall Back, Overwhelm, Wind Lord, Hive Mind, and No Vital Organs also miss qualifying non-weapon paths. See [weapon resolution](../items/weapons.py), [Spellcast resolution](../content/spellcast.py), and [the registry](../content/registry.py). |
| Track resolved attacks, targets, damage sources, and defeats independently | Breaking Blow, Chokehold, Jump Scare, Twilight Toll, and Eclipse miss qualifying triggers that never pass through the PC turn's selected-target/damage-roll path. Champion's Edge, Critical Inspiration, Rousing Strike, and Lead by Example also rely on narrower trigger boundaries. Minion can spread damage from adversary splash; Dig Two Graves can use the remembered attacker instead of the actual killer; Stress overflow misses some self-defeat reactions. See [PC turn resolution](../combat/policy.py) and [adversary defeat paths](../adversaries/adversary.py). |
| Preserve incoming attack identity and scope | Counterspell and Repudiate recognize magic damage rather than arbitrary magical effects. Bone-Touched, Arcane Reflection, and Arcane Deflection can negate damage without cancelling earlier hit riders; Confusing Aura and Blighting Strike use damage events for attack triggers. Onslaught does not tell whether the holder was also a target of a multi-target attack. See [incoming damage](../characters/player_character.py), [Arcana](../domain_cards/arcana.py), [Codex](../domain_cards/codex.py), [Dread](../domain_cards/dread.py), and [Blade](../domain_cards/blade.py). |
| Unify eligible roll kinds and resource use gates | Shallow Cuts, Hobbling Shot, Terrifying (Miss), and Hidden miss applicable roll paths. Signature Move can affect Reaction Rolls, and Fane of the Wilds does not distinguish Sage spells. Luckbender uses a long-rest gate instead of the session gate. Ranger's Focus cannot end to reroll a failed attack; Wizard's Not This Time cannot reroll damage. See [Reaction Rolls](../combat/policy.py), [class features](../features/classes.py), and [ancestries](../features/ancestries.py). |
| Preserve typed damage and resistance | Parallela and Encore can attribute copied spell damage to an equipped weapon, Face Your Fear cannot preserve different damage types in the same roll, and Rejuvenation Barrier can stack with resistance because it reduces damage through a separate hook. See [Codex](../domain_cards/codex.py), [Grace](../domain_cards/grace.py), [subclasses](../features/subclasses.py), and [Sage](../domain_cards/sage.py). |
| Model permanent companion choices and companion targeting | Beastbound damage is untyped; the player's physical/magic choice has no input. Companion targeting, Stress and the corresponding removal, Companion Experiences, and advancement choices are absent. Natural Familiar's pre-fight setup and damage rider run, but its attack-triggered expiry cannot because it is not targetable. See [Beastbound](../features/subclasses.py) and [Natural Familiar](../domain_cards/sage.py). |
| Support equipped secondary-weapon effects | The secondary weapon loads without contributing mechanics. Paired does not add damage to a primary swing or to Rapid Riposte. Keep any decision about actively attacking with it separate from passive bonuses. See [equipment loading](../characters/player_character.py) and [weapon resolution](../items/weapons.py). |
| Model authored transitions between fights | A Soldier's Bond, Mending Touch, Inspirational Words, Soothing Speech, Recovery, Forager, Safe Haven, Armorer downtime repair, Conjured Steeds conjuring, and Stone of Omens do not currently run. Overwhelming Aura, Full Surge, Magic Immunity, Thorn Skin, Darkfang Envenomation, and session-level tokens also need carry-over where their durations require it. See [sequenced combat](ROADMAP.md#sequenced-combat). |
| Correct bounded content mismatches | Body Basher applies to non-Melee weapons; Frenzy's armor ban does not reach Grace-Touched and its threshold change does not reach all readers; Premonition does not restore prior state for a rescinded move. Archer's Bane misses Close range and reflects after damage; Aquatic Attacker does not give Tail Swat Advantage; Detain lacks the successful-attack escape; Splutch! is only checked on a hit. See [Valor](../domain_cards/valor.py), [Blade](../domain_cards/blade.py), [Arcana](../domain_cards/arcana.py), and [adversary features](../features/adversaries.py). |
| Expand the supported content roster | Only a subset of classes, subclasses, ancestry/community features, gear, and consumables run. Examples with real combat mechanics include Beastform, Marked for Death, Thick Skin, Brave Face, Resilient, Shifting, Impenetrable, Painful, Hopeful, Burning, and weapon venoms. The Minor Health Potion title also differs from the simulator's Minor Healing Potion. This is separate from effects missing on already catalogued content. See the [item catalogue](../items/srd.json), [consumables](../items/consumables.py), and [porting scope](ROADMAP.md#srd-coverage). |

## Checked distinctions

- All 210 SRD 2.0 domain card titles match declarations in the simulator.
  Seven currently have only a between-fight effect that does not run; they are
  listed in [#61](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/61),
  not counted as Modelled. A matched title does not guarantee every effect runs.
- The 83 catalogued adversaries use 184 distinct feature titles with registry
  declarations. Tier 2–4 stock outside the catalogue is porting work, not
  unknown titles in existing stat blocks. The four Tier 1 Socials were
  deliberately skipped. See the [adversary ledger](../adversaries/PORTED.md).
- Area draws, assumed reach, one-sweep walls, Slumber's Fear proxy, the
  assumed Touched loadout gate, Healing Hands choosing HP, and automatic
  Armor Slot spending do not become missing mechanics simply because they
  differ from the tabletop rules. See [Simulation Rules](../SIMULATION-RULES.md).
- The existing trigger restrictions for Savor the Anguish and Invoke Torment,
  and Invigoration not restoring session-limited uses, were accepted and are
  not part of the fixes above.
- Permanent stat changes such as Flexible, Untouchable, and Rise Up's Severe
  threshold already affect fights through sheet values. Vaulted Vitality and
  Master of the Craft still contribute their permanent bonuses; vaulting does
  not make the rest of the vault active.
- Effects omitted for lack of a map do not invalidate related effects that
  run. Arcane Door is Movement; its grimoire's Runic Lock and Reveal have
  their own assessments. Actual damage or resource gaps must not be hidden
  under Movement or Insignificant.

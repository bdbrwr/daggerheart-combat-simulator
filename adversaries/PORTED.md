# SRD adversaries: what's ported

## Current status

The SRD 2.0 **Adversaries by Tier** index (printed pp. 95–96) lists 264 stat
blocks. This ledger tracks which ones are in [srd.json](srd.json).

**Tier 1 is complete.** Of the 86 indexed stat blocks, 82 are ported and four are
Socials skipped by rule: Courtier, Petty Noble, Merchant, and Yufo. The catalogue
has one extra entry, Enraged Mountain Troll, an Evolution that is not listed in
the index. Tier 2 [batch 1](#tier-2-batch-1), [batch 2](#tier-2-batch-2),
[batch 3](#tier-2-batch-3), [batch 4](#tier-2-batch-4), and [batch 5](#tier-2-batch-5)
are ported; later Tier 2 batches and Tiers 3–4 are
[outstanding](#outstanding).

The batch notes below record what was checked or decided at the time. For
current effect coverage use the [four glossary states](../GLOSSARY.md#simulation-scope);
for known missing mechanics use the [#25 audit](../docs/EFFECT-COVERAGE-AUDIT.md).

## How porting works

- **Batch rosters are fixed.** Take the roster from its existing batch issue;
  review unresolved rulings and Coverage without reopening the roster. See [#91](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/91).
- **Tier ascending**, and within a tier the book's own print order, which is what
  `srd.json` is ordered by too.
- **Social adversaries are skipped.** They aren't used in combat encounters, and
  a simulator that only models combat has nothing to say about them.
- Numbers are taken from the reference JSON in `.reference/` and **checked
  against the printed page** in `.reference/DH_SRD_2_2026_08_25.pdf` before the
  batch lands — the same two-step this file has always described. What changed is
  which copies of both are current; see *The reference files were refreshed for
  SRD 2.0* below.
- **Printed page *p* is PDF page *p*.** SRD 2.0 renders one printed page per PDF
  page, so `Read`'s `pages=` argument takes the printed number directly. (SRD 1.0
  rendered two printed pages per sheet and needed `(p + 2) / 2`; that formula is
  dead and must not be carried forward.)

### Mechanics are implemented; usage policies are ruled on

Implementing a feature is two jobs, and only the first is a coding job:

- **The mechanics** — what the SRD says the feature does. Read them off the page
  and write them.
- **The usage policy** — when a GM would actually reach for it. This is a
  judgement about the game and it belongs to the user, exactly like the decision
  to dismiss content as having no combat effect.

Batch 1 got this wrong: usage thresholds were invented, written into the code as
though settled, and recorded in `SIMULATION-RULES.md` as policies nobody had
chosen. The process that replaces it:

1. **Hand over the batch's policy table first** — one row per feature that
   involves a choice, naming the cost and the actual trade. Rulings come back
   before the policies are written.
2. **Until a ruling, the placeholder is "fires whenever its cost can be paid."**
   The least inventive option. Never a threshold like "only when it reaches two
   targets" — those are knobs, and a knob nobody set is worse than no knob.
3. **A placeholder is labelled as one**, in the docstring (`USAGE POLICY -
   awaiting a ruling`) and in the table above. Nothing reaches
   `SIMULATION-RULES.md`'s policy list until it has been ruled on, because that
   file is a record of decisions and an invented entry corrupts it.
4. **Never policy a feature into never firing because of something the simulator
   leaves out.** A feature being weaker *on damage* is a fact about damage; if
   the thing that justifies it at a table is unmodelled, that is a gap of ours,
   and the gap is declared where the feature is registered rather than smuggled
   into a policy.

## The reference files were refreshed for SRD 2.0

`.reference/` holds a third party's parsed-JSON version of the SRD alongside the
PDF. **Both have been replaced with SRD 2.0 versions**, and anything ported
before that date was read from the 1.0 copies:

- **The PDF is `.reference/DH_SRD_2_2026_08_25.pdf`**, and it is the only one
  there. The 1.0 file (`Daggerheart-SRD-9-09-25.pdf`) is gone, and every page
  number taken from it is stale — the whole book was repaginated, and the
  page-mapping formula changed too.
- **The parsed JSON is current and is the right thing to read first**, exactly as
  before. Anything read out of a 1.0-era JSON, though, is as stale as a 1.0 page
  number.

The refreshed set is bigger than the 1.0 one. As of this writing `.reference/`
holds `abilities.json`, `adversaries.json`, `ancestries.json`, `armor.json`,
`beastforms.json`, `classes.json`, `communities.json`, `consumables.json`,
`domains.json`, `environments.json`, `items.json`, `subclasses.json`,
`transformations.json` and `weapons.json`. `domains.json` includes Dread; its
cards are tracked in [the domain card ledger](../domain_cards/PORTED.md).
`transformations.json` and `environments.json` are separate sections of the SRD.

The PDF is a complete substitute where the JSON is missing something: SRD 2.0
prints every domain card in full in its *Domain Card Reference* appendix
(p. 206 onward), and every stat block in *Adversaries and Environments*
(p. 93 onward).

## What a "ported" adversary is and isn't

Porting a stat block gets its **numbers** into the simulator: Difficulty,
thresholds, HP, Stress, attack modifier and standard-attack damage. Those work
immediately, and for many adversaries that is most of what makes them dangerous.

Its **features** are a separate job, and the standing rule is that the machinery
for one gets built the first time a feature needs it. A feature with nothing
behind it yet reports as *unimplemented* in the coverage block, which is honest -
the report says so on every run - but don't mistake a ported adversary for a
fully simulated one until its features are ticked off below.

## Two things settled while porting

- **Type carries no mechanics.** The SRD says only that "an adversary's type
  represents the role they play in a conflict", with one descriptive line each.
  Everything that sounds like a type rule is printed as a named feature instead -
  `Minion (X)`, `Horde (X)`, `Relentless (X)`, `Slow`, `Arcane Form`,
  `Armored Carapace` are all in the SRD's list of example passives. So `type` is
  carried as data on `Adversary` and the fight loop never reads it.
- **Feature names drop the category suffix.** The book prints
  `Relentless (3) - Passive`; the catalogue writes `"Relentless (3)"`. The
  suffix says which hook a feature belongs on, which the code expresses by
  which decorator it registers with.

---

## Ported

### Tier 1

Some rows use older labels: *implemented* means *modelled*, and *irrelevant*
means *insignificant combat effect*. See [the registry](../content/registry.py)
for the current assessment states and [the coverage report](../simulation/coverage.py)
for how they are displayed.

| Adversary | Type | Batch | Features |
|---|---|---|---|
| Acid Burrower | Solo | 1 | Relentless (3), Earth Eruption, Spit Acid, Acid Bath *implemented* |
| Ahuizotl | Skulk | 11 | Aquatic Attacker, Tail Swat, Drag and Bag *implemented* |
| Atototl | Standard | 11 | Wind Lord, Archer's Bane *implemented* · Stone of Omens *out of combat* |
| Bear | Bruiser | 1 | Momentum, Bite *implemented* · Overwhelming Force *no combat effect* |
| Bugboar | Bruiser | 11 | Surprise!, Brutal, Warheart *implemented* |
| Cave Ogre | Solo | 1 | Bone Breaker, Ramp Up, Hail of Boulders, Rampaging Fury *implemented* |
| Common Ruffian | Standard | 11 | Group Attack, Survival Instinct *implemented* — the first non-Minion to carry Group Attack, which needed no new code |
| Construct | Solo | 1 | Relentless (2), Weak Structure, Trample, Overload, Death Quake *implemented* |
| Darkweave Crawler | Minion | 12 | Minion (3), Group Attack, Skin-Crawling, Darkweave Venom *implemented* |
| Darkweave Queen | Solo | 12 | Relentless (3), Terrifying (Miss), Den Mother, Quicker Than She Looks, Darkfang Envenomation *implemented* |
| Darkweave Spinner | Standard | 12 | Wrap in Shadow-Silk, Shadow Fang *implemented* |
| Darkweave Swarmlings | Horde (8/HP) | 12 | Horde (1d4), Get 'em Off, Get 'em Off! *implemented* |
| Deeproot Defender | Bruiser | 1 | Ground Slam, Grab and Drag *implemented* |
| Dire Wolf | Skulk | 2 | Pack Tactics, Hobbling Strike *implemented* |
| Elk | Skulk | 14 | Headbutt, Bolt *implemented* — the first adversary that can leave a fight without being defeated |
| Falcon | Skulk | 14 | Nimble Flyer (3), Dive Bomb *implemented* |
| Giant Mosquitoes | Horde (5/HP) | 2 | Horde (1d4+1), Flying (2), Bloodsucker *implemented* |
| Giant Rat | Minion | 2 | Minion (3), Group Attack *implemented* |
| Giant Scorpion | Bruiser | 2 | Momentum, Double Strike, Venomous Stinger *implemented* |
| Glass Snake | Standard | 2 | Armor-Shredding Shards, Spinning Serpent, Spitter *implemented* |
| Grimmling Warband | Horde (4/HP) | 14 | Horde (1d4+1), Cowardly *implemented* — Cowardly is the only feature that reads an adversary's printed type |
| Harpy | Skulk | 14 | Toxic Aura, Swooping Attack *implemented* |
| Harrier | Standard | 3 | Fall Back *implemented* · Maintain Distance *no combat effect* |
| Archer Guard | Ranged | 3 | Hobbling Shot *implemented* |
| Bladed Guard | Standard | 3 | Detain and Shield Wall *Movement* |
| Head Guard | Leader | 3 | Rally Guards, On My Signal (5), Momentum *implemented* |
| Jagged Knife Bandit | Standard | earlier | Climber *no combat effect* · From Above *irrelevant* |
| Jagged Knife Hexer | Support | 3 | Curse, Chaotic Flux *implemented* |
| Jagged Knife Kneebreaker | Bruiser | 4 | I've Got 'Em, Hold Them Down *implemented* |
| Jagged Knife Lackey | Minion | 4 | Minion (3), Group Attack *implemented* — both were already generic, so this stat block needed no new code at all |
| Jagged Knife Lieutenant | Leader | 4 | Tactician, More Where That Came From, Coup de Grace, Momentum *implemented* |
| Jagged Knife Shadow | Skulk | 4 | Backstab, Cloaked *implemented* |
| Jagged Knife Sniper | Ranged | earlier | Unseen Strike *irrelevant* |
| Kelpie | Skulk | 14 | Shapeshifter, Enchant *implemented* · Captivating *irrelevant* · Heart's Desire *no combat effect* |
| Masque Muerte | Solo | 15 | Libre, Heel Turn, Spectral Suplex, Unmasking Death, Tag Team *implemented* |
| Mechanorb | Standard | 15 | Hive Mind, Adaptive Tactics *implemented* — the first **Pool** |
| Mountain Troll | Solo | 15 | Relentless (3), Stolen Armor, Flail Swipe *implemented* — the first **Evolution** |
| Enraged Mountain Troll | Solo | 15 | Relentless (3), Double Swipe *implemented* — both swipes must hit for combined damage and Hope loss; an Evolution rather than a roster entry, never spawned directly |
| Octopus | Skulk | 15 | Grapple, Squirt Ink *implemented* |
| Panther | Skulk | 15 | Shadow Stalker, Pouncing Strike *implemented* |
| Phantom | Standard | 16 | Incorporeal, Fear Aura, Lingering Haunt *implemented* |
| Poltergeist | Ranged | 16 | Specter *implemented* · Possessor, Ghost Storm *no combat effect* |
| Rabble Mawb | Horde (3/HP) | 16 | Horde (1d4+1), Come Back Worse *implemented* |
| Rugaru | Solo | 16 | Relentless (3), Child of Night (2), Bloodthirsty, Howl at the Moon, Flesh Ripper *implemented* |
| Sawtoothed Gillbeast | Standard | 16 | Ka-Chomp, Feeding Frenzy, Scaly *implemented* |
| Soul-Shattered Mage | Solo | 17 | Relentless (3), Broken Magic, Feel My Pain *implemented* |
| Spellbound Armor | Bruiser | 17 | Tireless, Clatter & Recombobulate *implemented* |
| Viper | Minion | 17 | Minion (4), Venomous, Group Attack *implemented* |
| Waxwork Creation | Solo | 17 | Relentless (2), No Vital Organs, Wax Ball, Splutch!, Smothering Grapple *implemented* |
| Will-o'-the-Wisps | Horde (8/HP) | 17 | Horde (1d4-1), Kaleidoscopic, Fascinating *implemented* |
| Minor Chaos Elemental | Solo | 4 | Arcane Form, Sickening Flux, Remake Reality, Magical Reflection, Momentum *implemented* — Arcane Form was the last one outstanding and landed with damage-type resistance |
| Minor Fire Elemental | Solo | 5 | Relentless (2), Scorched Earth, Explosion, Consume Kindling, Momentum *implemented* |
| Minor Demon | Solo | 5 | Relentless (2), All Must Fall, Hellfire, Reaper, Momentum *implemented* |
| Minor Treant | Minion | 5 | Minion (5), Group Attack *implemented* — needed no new code at all, like the Jagged Knife Lackey |
| Green Ooze | Skulk | 5 | Slow, Acidic Form, Envelop, Split *implemented* |
| Tiny Green Ooze | Skulk | 5 | Acidic Form *implemented* — shares the Green Ooze's registration |
| Red Ooze | Skulk | 6 | Ignite, Split (Tiny Red Ooze) *implemented* · Creeping Fire *no combat effect* |
| Tiny Red Ooze | Skulk | 6 | Burning *implemented* |
| Pirate Captain | Leader | 6 | Swashbuckler, Reinforcements, No Quarter, Momentum *implemented* |
| Pirate Raiders | Horde (3/HP) | 6 | Horde (1d4+1), Swashbuckler *implemented* — needed no new code of its own |
| Pirate Tough | Bruiser | 6 | Swashbuckler, Clear the Decks *implemented* |
| Redcap Biters | Horde (3/HP) | 13 | Horde (1d4+2) *implemented* · Ankle Weights *No effect*: movement isn't tracked |
| Redcap Breaker | Bruiser | 13 | Backbreaker, Kneecapper *implemented* |
| Redcap Butcher | Standard | 13 | Chop Happy, Knife Thrower *implemented* |
| Redcap Candlemaker | Leader | 13 | Hand of Glory, Torchbearer, Dance in the Flames *implemented* — Torchbearer is the first feature to buff another adversary's damage |
| Redcap Skinner | Minion | 13 | Minion (4), Group Attack, Shallow Cuts *implemented* |
| Sellsword | Minion | 7 | Minion (4), Group Attack *implemented* — needed no new code at all, the third stat block after the Jagged Knife Lackey and the Minor Treant |
| Skeleton Archer | Ranged | 7 | Opportunist, Deadly Shot *implemented* |
| Skeleton Dredge | Minion | 7 | Minion (4), Group Attack *implemented* — needed no new code either |
| Skeleton Knight | Bruiser | 7 | Terrifying, Cut to the Bone, Dig Two Graves *implemented* |
| Skeleton Warrior | Standard | 7 | Only Bones, Won't Stay Dead *implemented* |
| Spellblade | Leader | 8 | Arcane Steel, Suppressing Blast, Move as a Unit, Momentum *implemented* |
| Swarm of Rats | Horde (10/HP) | 8 | Horde (1d4+1), In Your Face *implemented* |
| Sylvan Soldier | Standard | 8 | Pack Tactics (1d8+5), Forest Control, Blend In *implemented* |
| Tangle Bramble Swarm | Horde (3/HP) | 8 | Horde (1d4+2), Crush, Encumber *implemented* |
| Tangle Bramble | Minion | 8 | Minion (4), Group Attack, Drain and Multiply *implemented* |
| Weaponmaster | Bruiser | 9 | Goading Strike, Adrenaline Burst, Momentum *implemented* |
| Young Dryad | Leader | 9 | Voice of the Forest, Thorny Cage, Momentum *implemented* |
| Brawny Zombie | Bruiser | 9 | Slow, Rend Asunder, Rip and Tear *implemented* |
| Patchwork Zombie Hulk | Solo | 9 | Destructible, Flailing Limbs, Another for the Pile, Tormented Screams *implemented* |
| Rotted Zombie | Minion | 9 | Minion (3), Group Attack *implemented* — needed no new code at all, the fourth after the Jagged Knife Lackey, the Minor Treant and the Sellsword |
| Shambling Zombie | Standard | 10 | Too Many to Handle, Horrifying *implemented* |
| Zombie Pack | Horde (2/HP) | 10 | Horde (1d4+2), Overwhelm *implemented* |

### Tier 1 porting history

The SRD 1.0 port covered all 49 Tier 1 combat stat blocks and skipped the two
Socials. SRD 2.0 added 35 Tier 1 index entries. Batches 11–17 worked through
those additions.

The index does not give types. Merchant was confirmed as the third Social on
printed p. 104, and the final batch confirmed Yufo as the fourth on p. 112.
Check the printed stat block before deciding whether to skip an adversary.

Check unusual names against their stat blocks, too. Ahuizotl and Atototl are on
p. 97 (the index on p. 95 also spells it Atototl), and Bugboar is on p. 98;
the index's typeface makes the latter easy to misread as “Bugbear.”

Four of the forty-nine were spot-checked against SRD 2.0 while this file was being
updated — Acid Burrower, Bear, Cave Ogre and Construct (2.0 pp. 97-98) — and every
number matches `srd.json` exactly: Difficulty, both thresholds, HP, Stress, attack
modifier, damage dice and range. So 2.0 does **not** look like a re-tuning of what
we already have. That is four of forty-nine, not a survey; whether the rest are
re-verified is the user's call, and the feature *text* is a separate question from
the numbers — the Cave Ogre's `Ramp Up` reads "You must **spend a Fear** to
spotlight the Ogre" in 2.0, and nobody has checked that against how we implemented
it.

> **The `X/HP` in a Horde's type is flavour**, ruled by the user: it is
> information for the table and has no bearing on the simulation. The number that
> *does* matter is the one in the `Horde (X)` **feature**, which is a separate
> thing and is checked against the page like every other stat. The case that
> prompted it was `.reference/adversaries.json` writing the Swarm of Rats as
> `"Horde (/HP)"` where the page printed `Horde (10/HP)`.

### Batch 9 — Weaponmaster, Young Dryad, and the first three Zombies

Six rulings came back, all recorded in `SIMULATION-RULES.md` §1. Three of them
needed shared machinery rather than a feature:

- **`attack_advantage_against`** — GM-side content granting Advantage on attacks
  *against* one creature, the exact mirror of the `party_attack_disadvantage`
  hook batch 8 built. The holder-scoped `attack_advantage` cannot say it, because
  a surrounding feature speaks for combatants other than its holder. One call
  site, in `combat/policy.py` → `adversary_attack_advantage`.
- **`party_target_override`** — GM-side content that decides who a PC attacks.
  The first thing in the catalogue to reach the *party's* targeting rule.
- **Free activations** — `grant_free_activation`, which costs the GM
  no Fear and sits outside the party size + 1 cap. At the time this applied
  only to `Voice of the Forest`: Rally Guards, Move as a Unit, Tactician and
  Overload were unchanged. `FightState.acting_freely` says whether the
  activation being resolved right now is one of them, which is what scopes the
  Dryad's half-damage rider to it.

Two smaller pieces: `damage_multiplier` now accepts a **fraction** (halving is
the same question as doubling with the number moving the other way), and
`FightState.defeated_adversaries` exposes the bodies for the Hulk to eat.

Worth looking at when reading numbers rather than predicting from the page:

- Whether the Weaponmaster's Taunt changes who the party kills first, since it is
  the only thing in the catalogue that overrides focus fire.
- What free activations do to a GM turn's shape — the Dryad's rally is the first
  thing that can push a turn past its cap.
- Whether the Patchwork Zombie Hulk's `Destructible` cancels out its 10 HP, and
  how often `Another for the Pile` finds a body.

### Batch 10 — the last two Zombies

Two stat blocks and three features, one of them generic. `Too Many to Handle`
uses the new `attack_advantage_against` hook and matches on part of a name, the
way `No Quarter` matches Pirates. `Overwhelm` is the Harrier's `Fall Back` shape
keyed on being wounded rather than on somebody closing in.

One consequence of the area rule worth knowing here: Close reaches
`min(n * 3 // 4, n - 1)`, which is 1 over two Zombies whichever way the spread
roll falls. So **Too Many to Handle cannot fire below three Zombies** and always
fires at three or more — the same shape No Quarter has at six pirates and Drain
and Multiply at four Brambles, and arriving the same way, from a printed count
meeting a proportional band.

### Batch 11 — the first four of SRD 2.0's tier 1 (4 stat blocks, 10 features)

**Verified against the printed page** (SRD 2.0 pp. 97-98). The first adversaries
ported against 2.0 rather than 1.0, and the first batch where the *type* had to be
read off each stat block because the book's index does not carry it.

| Adversary | Type | What it needed |
|---|---|---|
| **Ahuizotl** | Skulk | Aquatic Attacker (always in water, so Tail Swat and the standard attack get Advantage and a bonus d6), Tail Swat, Drag and Bag |
| **Atototl** | Standard | Wind Lord (Disadvantage on attacks against it), Archer's Bane; Stone of Omens filed *out of combat* |
| **Bugboar** | Bruiser | Surprise!, Brutal, Warheart — the first GM-side `condition_refusal` |
| **Common Ruffian** | Standard | Survival Instinct; Group Attack needed **no new code at all** |

**No new hooks.** Ten features across four stat blocks, all on machinery that
existed — which is the first time an adversary batch has cost nothing shared since
batch 10.

Three things worth knowing before these are run:

- **Archer's Bane deflects pending damage.** It counters ordinary weapon attacks
  from beyond Very Close (Close, Far, or Very Far by weapon range). It does not
  counter Tag Team Rolls. See
  [scoped adversary attack triggers](../SIMULATION-RULES.md#scoped-adversary-attack-triggers).
- **Warheart is the first GM-side condition refusal.** Bold Presence's mirror, and
  what it mostly buys is stopping the party handing themselves Advantage, since
  Vulnerable is the party's usual condition on an adversary and Restrained does
  nothing by itself here.
- **Common Ruffian is the first non-Minion to carry Group Attack**, and it worked
  untouched: the feature builds its shared damage from whatever the holder's
  printed attack is, so a Standard with 1d8 combines correctly where the Giant Rat's
  flat 1 does.

### Batch 12 — the four Darkweaves (4 stat blocks, 9 features, 3 conditions)

**Verified against the printed page** (SRD 2.0 p. 99). Taken together rather than
split across a batch boundary, because they are one encounter: the Queen summons
the others, the Crawlers swarm, the Spinner webs.

| Adversary | Type | What it needed |
|---|---|---|
| **Darkweave Crawler** | Minion | Skin-Crawling, Darkweave Venom; Minion (3) and Group Attack were already generic |
| **Darkweave Queen** | Solo | Terrifying (Miss), Den Mother, Quicker Than She Looks, Darkfang Envenomation; Relentless (3) was already generic |
| **Darkweave Spinner** | Standard | Wrap in Shadow-Silk, Shadow Fang |
| **Darkweave Swarmlings** | Horde (8/HP) | Get 'em Off, Get 'em Off!; Horde (1d4) was already generic |

**Four features needed no code at all** — Minion (3), Group Attack, Relentless (3)
and Horde (1d4). The Crawler's Group Attack combines its flat 2 across the swarm
the same way the Giant Rat's flat 1 does.

**The first feature-name collision in the project.** SRD 2.0 prints *two*
different features called **Terrifying** — the Skeleton Knight's fires on its own
successful attack and drains a Hope from the front line; the Queen's fires on a
PC's failed attack roll. Dispatch matches on the base name, so with both
registered every stat block carrying either would have run both rules. Ruled as a
general rule rather than a one-off: **the bare name is the default and a variant
is named in the parameter**, `Flying (X)`'s arrangement, so the Knight keeps
`"Terrifying"` and the Queen writes `"Terrifying (Miss)"`. The deciding reason was
homebrew — a parameter lets any stat block ask for either rule by writing it. See
`SIMULATION-RULES.md`. Expect more of these as tiers 2-4 land.

**Target-side miss dispatch.** *Terrifying (Miss)* fires when a PC's attack
finally fails against the Queen. `attack_missed` is announced from weapon and
spell attacks, including the Queen's own comparison in a shared area roll.
An effect that misses without making an Attack Roll, or a successful defender
save after a hit, does not trigger it. See `SIMULATION-RULES.md`.

**Three new conditions, and the family's whole shape is conditions with a printed
way out:**

- **Exhausted** — a Stress before every action roll until a Strength Roll (9).
  The most expensive condition the party can be under: the Giant Scorpion's Poison
  rolls a d6 first and charges on a 4 or lower, and this simply charges.
- **Shaky** — Disadvantage on the holder's own attack rolls until an Instinct Roll
  (10). Vulnerable's mirror pointed at the holder's swings, which the GM's side
  had no shape for before.
- **Covered in Spiders** — a d6 before every action roll, and on a 4 or higher the
  GM banks a Fear. The first condition anywhere whose payload is Fear.

`_escapes_on` is the shared helper: an escape roll attempted at each `WHEN_THEY_ACT`
moment, per the standing rule for a printed way out. It takes an `also_clear`
argument because three of these apply **two** conditions lifted by **one** roll —
"Vulnerable and Restrained until they succeed on a Strength Roll (10)" — so the
Restrain carries the roll and clears the Vulnerable with it, rather than the PC
rolling twice for one escape.

**Worth watching when the Queen is run:** Relentless (3) plus Den Mother's two
free spotlights can run a GM turn to six activations against a party of four, and
*Terrifying* means the party's misses buy the Fear that pays for them.

### Batch 13 — the five Redcaps (5 stat blocks, 8 features)

**Verified against the printed page** (SRD 2.0 pp. 107-108). Taken together for
the reason the Darkweaves were: they are a pack, and the Candlemaker's lantern is
what the other four are worth having near.

| Adversary | Type | What it needed |
|---|---|---|
| **Redcap Biters** | Horde (3/HP) | Nothing — Horde (1d4+2) was already generic. Ankle Weights is *No effect*: without movement nobody disengages to trigger the Stress cost. |
| **Redcap Breaker** | Bruiser | Backbreaker, Kneecapper |
| **Redcap Butcher** | Standard | Chop Happy, Knife Thrower |
| **Redcap Candlemaker** | Leader | Hand of Glory, Torchbearer, Dance in the Flames |
| **Redcap Skinner** | Minion | Shallow Cuts; Minion (4) and Group Attack were already generic |

**One new hook: `ally_damage_bonus`.** *Torchbearer* gives every Redcap within
Close range +1 to their damage rolls, and nothing on the GM's side could reach
another adversary's damage — `damage_bonus` only ever scans the holder's own
features. It is a mirror of that scanned across the living adversaries, with one
call site in `Adversary._damage_for`. **This closes an asymmetry rather than
serving one Leader**: the party has had `ally_extra_damage` since Breaking Blow,
and buffing the pack is exactly what the Leader role does, so more registrants
are likely in tiers 2-4.

**Shallow Cuts** observes final PC roll failures, including Reaction Rolls.
The existing Melee reach policy counts the living Skinners underfoot, and
the damage is combined into one physical hit. See `SIMULATION-RULES.md`.

**The Candlemaker is the stat block to watch.** Its five candles are
simultaneously its *Hidden*, its pack's damage bonus, and the ammunition for
*Dance in the Flames* — so every fireball costs it defence and costs the pack
damage, and it has only five against six Hit Points. It is the first tier 1 Leader
whose own resource is spent three different ways.

Two smaller things worth knowing:

- **Chop Happy is the largest Fear return any tier 1 Action offers** — a Fear for
  each target it *wounds*, up to three, for a single Stress. It pays on Hit Points
  marked rather than on targets struck, which is the card's own wording.
- **Knife Thrower's range half does nothing here.** The Butcher's printed attack is
  Melee and the feature reaches Far, but no positions are tracked — so what the
  Stress actually buys is the Advantage clause, and only while something has made
  the Butcher *Hidden*. Declared on the feature rather than left to look like a
  bonus that never fires.

### Batch 14 — five beasts and a shapeshifter (5 stat blocks, 11 features)

**Verified against the printed page** (SRD 2.0 pp. 100-103). Unlike the last two
batches these do not fight as a group; they are simply the next five in the book's
order.

| Adversary | Type | What it needed |
|---|---|---|
| **Elk** | Skulk | Headbutt, Bolt |
| **Falcon** | Skulk | Nimble Flyer (3), Dive Bomb |
| **Grimmling Warband** | Horde (4/HP) | Cowardly; Horde (1d4+1) was already generic |
| **Harpy** | Skulk | Toxic Aura, Swooping Attack |
| **Kelpie** | Skulk | Shapeshifter, Enchant; Captivating and Heart's Desire are dismissed |

**An adversary can now leave a fight without being defeated.** The Elk's *Bolt*
and the Warband's *Cowardly* both remove their holder from the field on a bad
roll, through `FightState.remove` - machinery the Green Ooze's *Split* built and
which nothing had used to take something away for good. The consequence worth
knowing before a run is read: the fight still ends when the field is empty,
because `_check_finished` reads `living_adversaries`, so **the party can win
without landing a killing blow** and a defeat-count and a victory no longer
have to agree.

**Three new hooks**, which is the most any batch has cost. Two were approved
before the code was written and the third fell out of a ruling:

- **`on_stress_marked`** - one call site in `Adversary.mark_stress`, which gained
  an optional `fight` to carry it. Both flee features trigger on "marks a HP **or
  Stress**", and `on_damaged` could only ever hear about the first half; the two
  arrive by completely different routes. Forced Stress only, never Stress an
  adversary spends, which is the SRD's own distinction.
- **`on_ally_defeated`** - announced from `Adversary.take_damage` on the
  transition into defeat. Nothing said an adversary had gone down: the loop
  notices only that `living_adversaries` got shorter.
- **`adversary_on_spotlight`** - the GM-side mirror of `ally_on_spotlight`,
  sharing its call site in `_take_gm_turn`. Wanted by *Toxic Aura*, which is
  re-drawn at **every** adversary spotlight rather than only the Harpy's, and
  `on_spotlight` is holder-scoped. Built as a mirror rather than by widening the
  party-side hook, which is the arrangement `ally_damage_bonus` set in batch 13.

**One smaller piece.** `Adversary.attack` gained an `attack_modifier` override,
for *Dive Bomb*'s "+2 bonus to the attack **and** damage rolls". Dice, flat
damage, directness and damage type could all already be stated by a feature; how
well it swings was the one number that could not.

Three rulings worth carrying forward:

- **Headbutt reads movement as a change of target.** "Moves from Close range or
  farther before making a standard attack" becomes "swings at somebody other than
  last time", with the opening attack of the fight counting as a charge. The Elk
  keeps its last target as a token, so against a lone PC it Headbutts once and
  never again, and against a party it fires whenever random targeting moves it on.
- **Toxic Aura catches the Harpy's own side.** "All non-Harpies" is neither of the
  SRD's two usual nouns, and it is read literally, so a Harpy fielded beside
  anything else makes its allies Vulnerable too. The arithmetic to know: Very
  Close takes a third floored at one, so a party of four has exactly **one**
  member Vulnerable at any moment, and it takes six non-Harpies before a second
  is caught.
- **An Enchanted PC loses their spotlight.** The Kelpie's *Enchant* is the first
  thing on the GM's side that can stop a PC acting at all, and the only way out is
  the party wounding their own charmed friend - `until_they_take_damage` reads
  both the HP and the Armor track, since a hit an Armor Slot swallowed is still
  damage taken.

**Cowardly is the only feature that reads an adversary's printed `type`.** The
standing note that type carries no mechanics is about the *fight loop*, which
still never reads it; the SRD's own text names a type here ("an allied
**Leader**"), so the feature follows the page.

### Batch 15 — the first Pool and the first Evolution (5 stat blocks, 14 features)

**Verified against the printed page** (SRD 2.0 pp. 103-106). The batch that cost
the most shared machinery of any so far, because three of the five reach for
things the project had no shape for at all.

| Adversary | Type | What it needed |
|---|---|---|
| **Masque Muerte** | Solo | Libre, Heel Turn, Spectral Suplex, Unmasking Death, Tag Team, and the *Pinned* condition |
| **Mechanorb** | Standard | Hive Mind, Adaptive Tactics — a **Pool** and a live Difficulty |
| **Mountain Troll** | Solo | Stolen Armor, Flail Swipe, and an **Evolution**; Relentless (3) was already generic |
| **Octopus** | Skulk | Grapple, Squirt Ink |
| **Panther** | Skulk | Shadow Stalker, Pouncing Strike |

**Pools.** SRD 2.0 p. 94 defines one as tokens "shared by multiple adversaries"
that the GM keeps "in a separate location" rather than on any stat block, and
every token in the project was keyed to a single holder. `FightState` gained
`pools` alongside `tokens`, keyed by name alone, with `pool_count` / `add_to_pool`
/ `clear_pool`. Overloading the existing map by allowing None in the holder slot
was the alternative and was not taken. The consequence that makes it worth having:
**a pool outlives the adversary that filled it**, so a Mechanorb dying does not
take the swarm's accumulated bonus with it — only the printed clear does.

**Evolutions.** `Adversary.evolve` rewrites what a stat block *is* while leaving
what the fight has done to it alone, so the Mountain Troll keeps its marked HP and
Stress, and every condition, token and targeting memory keyed to its `id()`
survives. The evolved form is an ordinary catalogue entry — `Enraged Mountain
Troll` in `srd.json` — so both halves of the page stay checkable and neither is
written into Python. Removing and re-summoning, and a per-fight toggle read by
five features, were both offered and declined.

**Two new hooks, and one new call site:**

- **`attack_roll_bonus`** — GM-side content that moves its holder's own attack
  roll, with call sites in `Adversary.attack` and `area_attack`. Nothing could say
  it: `attack_advantage` grants Advantage rather than a number, and batch 14's
  `attack_modifier` override belongs to a feature stating what *its* attack swings
  at. Two registrants straight away — *Shadow Stalker* and *Adaptive Tactics*.
- **`live_difficulty_bonus`** — the mirror of `evasion_bonus` across the table,
  with one call site where a PC's swing reads the target's Difficulty. Distinct
  from `difficulty_bonus`, which is resolved at spawn and correctly cannot express
  a number that moves: *Hive Mind* falls as the swarm is cleared, and a bonus
  frozen at the opening field would leave the last orb as hard to hit as six.
- **`attack_failed` now fires from the GM's side too** (`Adversary.attack`). The
  hook always meant "the attacker's own content answers a swing that came up
  short" and was announced only from `items/weapons.py`. No new hook, one new call
  site — exactly what batch 12 did for `attack_missed`.

Four rulings worth carrying forward:

- **Stolen Armor absorbs the smallest hits entirely.** "Reduce the severity by one
  threshold" takes a hit from 3 Hit Points to 2, from 2 to 1, and **from 1 to
  none**. Ruled over flooring it at one. It is bounded either way: the countdown is
  the number of PCs and every hit ticks it whatever its size, so four chip hits
  strip the armor as fast as four Severe ones.
- **The Panther opens the fight Hidden.** Nothing in its own stat block hides it,
  so *Shadow Stalker*'s +2 would never once have fired — the shape that left the
  Redcap Butcher's *Knife Thrower* Advantage mostly dead. The cloak is raised
  lazily by either of two hooks (the Panther acting, or somebody swinging at it,
  which is the commoner opening) and breaks when it acts.
- **Squirt Ink's "moves through that area" becomes the area rule**, so whoever
  Very Close reaches rolls Agility when the ink goes down. "Each **creature**" is
  the printed noun, so it catches the Octopus's own side.
- **Pinned is its own condition**, carrying the extra 1d12 that is the whole of
  what it is worth here — Restrained by itself is recorded and inert. A Restrained
  record goes on beside it so the Kneebreaker's *I've Got 'Em* can still see the
  hold, and the Restrain carries the escape roll so a PC never rolls twice.

**Spectral Suplex is the second thing in the project that cannot miss**, after
Codex's Rune Circle on the party's side: the page makes it a consequence of already
being held rather than a swing, so nothing turns it away.

### Batch 16 — two things that come back from the dead (5 stat blocks, 12 features)

**Verified against the printed page** (SRD 2.0 pp. 106-109).

| Adversary | Type | What it needed |
|---|---|---|
| **Phantom** | Standard | Incorporeal, Fear Aura, Lingering Haunt |
| **Poltergeist** | Ranged | Specter; Possessor and Ghost Storm are dismissed on their trigger |
| **Rabble Mawb** | Horde (3/HP) | Come Back Worse; Horde (1d4+1) was already generic |
| **Rugaru** | Solo | Child of Night (2), Bloodthirsty, Howl at the Moon, Flesh Ripper; Relentless (3) was already generic |
| **Sawtoothed Gillbeast** | Standard | Ka-Chomp, Feeding Frenzy, Scaly |

**No hook was needed for "when this adversary is defeated", and one was nearly
built.** Both the Phantom's *Lingering Haunt* and the Rabble Mawb's *Come Back
Worse* arm at the moment their holder dies, and `on_ally_defeated` deliberately
never tells a stat block about its own defeat — so a companion hook was proposed.
The user pointed at the Skeleton Knight's *Dig Two Graves*, which already does
this: **`on_damaged` fires after the marking has settled**, so `is_defeated` is
already true inside it. That is the Construct's *Death Quake* arrangement, and
both new features use it. Worth remembering before reaching for a hook again.

**"On the field" now means the same thing to dispatch as to the loop.**
`_gm_offers` scanned the living only, so a defeated Phantom was invisible to every
GM-side hook and its countdown could never tick. It now also includes anything
defeated that declares `spotlight_while_defeated` — which is exactly the set
`_next_adversary` already treats as spotlightable, so this is one definition rather
than a special case. Every other stat block answers False and is unaffected.

**Three new hooks:**

- **`on_party_spotlight`** — GM-side content answering a **PC** taking the
  spotlight, with one call site in `_take_pc_spotlight`, fired before the PC acts.
  The Phantom's *Fear Aura* is the reason. Registering on `convert_party_roll` and
  returning None — which fires about once per spotlight, the trick *Shallow Cuts*
  uses — was offered and **declined**: a hook is meant to name a moment somebody
  at a table would recognise, and a feature filed under one that means something
  else cannot be checked against the page.
- **`adversary_on_damaged`** — the GM-side mirror of `ally_on_damaged`, scanned
  across the living adversaries, with call sites in both `PlayerCharacter.take_damage`
  and `Adversary.take_damage`. *Feeding Frenzy* triggers on "when a creature marks
  HP" and the printed noun was ruled to reach both sides, so the school has to hear
  about a wounded ally as well as a wounded PC.
- **`reaction_roll_bonus`** — `attack_roll_bonus`'s sibling, with one call site in
  `_reaction_roll`'s d20 branch. The Rabble Mawb's *Come Back Worse* hands out "a
  bonus to **all** rolls", and an adversary makes exactly two kinds; nothing
  reached the second, so half the clause would have done nothing. Two hooks rather
  than one because most content means only the attack — the Panther's *Shadow
  Stalker* must not follow it into a save.

**No declared gaps.** Everything registered in this batch fires; where a clause was
awkward it got machinery rather than a note. Three that would otherwise have been
papered over: *Come Back Worse*'s Reaction Rolls (above), *Bloodthirsty* counting
the **standard** attack only (Flesh Ripper raises a flag around its own swing, which
Bloodthirsty reads and skips), and *Lingering Haunt*'s "immediately spotlight them",
which now really does take the Phantom's turn on the spot rather than waiting for
the next GM turn. Two older gaps were closed at the same time: the Elk's *Headbutt*
now records its target on a miss as well as a hit, and an adversary stressed to
death announces its defeat, which was previously the one route that told nobody.

Four rulings worth carrying forward:

- **Come Back Worse is uncapped.** The Fear pool is the only limit and each
  revival adds +1 to the Mawb's rolls. Capping it at one, and at a tunable
  constant, were both declined — the reasoning that left *More Where That Came
  From* unbounded. It is the first thing in the catalogue that can lengthen a
  fight without bound, and `MAX_PC_ACTIONS` is the only backstop.
- **Child of Night is parameterised**, `Flying (X)`'s treatment: `Child of Night
  (2)` carries "while in moonlight", so a daylight Rugaru is authored with a
  smaller number or drops the feature.
- **Feeding Frenzy turns on the GM's own side.** "A creature" read literally, so a
  Gillbeast fielded beside anything else is a liability to it.
- **The Poltergeist's *Possessor* and *Ghost Storm* are both dismissed on their
  trigger**, not on their clauses. Each needs loose scenery and nothing here
  represents objects; the vortex's 1d12+2 is plainly representable, which is
  exactly the point of dismissing the trigger rather than salvaging the clause.
  *Consume Kindling*'s "assume the fiction is to hand" ruling was put alongside
  them and declined — one object big enough to hide inside and durable enough to
  soak a blow is a stronger claim than kindling. It leaves the Poltergeist with
  *Specter* alone.

**Three printed names, one rule.** *Incorporeal*, *Specter* and the Skeleton
Warrior's *Only Bones* are all "resistant to physical damage", registered
separately on the same hook — one card, one place, and a coverage block should say
which one a stat block is carrying.

**A correction to the roster.** The Sawtoothed Gillbeast's Stress is **2**, not
the 3 this file's outstanding list had recorded; the page was checked.

### Batch 17 — the last of tier 1 (5 stat blocks, 11 features)

**Verified against the printed page** (SRD 2.0 pp. 110-112), and **Yufo read and
skipped** as the fourth Social.

| Adversary | Type | What it needed |
|---|---|---|
| **Soul-Shattered Mage** | Solo | Broken Magic, Feel My Pain, and the *Slowed* condition |
| **Spellbound Armor** | Bruiser | Tireless, Clatter & Recombobulate |
| **Viper** | Minion | Venomous; Minion (4) and Group Attack were already generic |
| **Waxwork Creation** | Solo | No Vital Organs, Wax Ball, Splutch!, Smothering Grapple, and three conditions |
| **Will-o'-the-Wisps** | Horde (8/HP) | Kaleidoscopic, Fascinating; Horde (1d4-1) needed a parser fix |

**Two new hooks and one new condition field:**

- **`stress_refusal`** — one call site in `Adversary.mark_stress`, asked before
  anything is marked. The Spellbound Armor prints `Stress: None`, and a
  zero-length track is not a refusal — it is a track that is always full, which
  the overflow rule turns into a Hit Point for every Stress forced on it. That is
  the opposite of what *Tireless* says, and nothing could express "ignore it".
- **`critical_refusal`** — one call site in `items/weapons.py`, where a PC's swing
  hands `roll_damage` its criticality. *No Vital Organs* denies the bonus without
  denying the critical, and no softening hook downstream could separate the bonus
  back out of a total.
- **`Condition.prevents_weapon_attack`** — read in the turn policy beside
  `prevents_action`, and the first thing to take a PC's **weapon** rather than
  their turn. The Waxwork Creation's *Splutch!* leaves a sword in the wax; the PC
  still plays their cards.

**One parser fix.** `Horde (1d4-1)` is the first printed feature parameter with a
minus in it, and `_damage_spec` split on `+` alone, so the whole string reached
`parse_dice` as one unreadable die.

Rulings worth carrying forward:

- **A stuck weapon costs the swing, not the spotlight.** Losing the turn outright
  and swinging at Disadvantage were both offered and declined. Splutch! can
  stick the weapon on either a hit or a miss; the triggering swing still resolves.
- **Kaleidoscopic is the Harpy's Toxic Aura with a different noun.** "All
  **targets**" rather than "all creatures", so it is the party only and the Wisps'
  own side is untouched — the distinction *Scorched Earth* and *Hellfire* made
  worth reading carefully.
- **Trapped's upkeep is charged on the Creation's spotlights**, not its victim's,
  which no `Condition.effect` can express — so the Creation's own hook does it.
  That is the clearest case yet for why a named state earns its own condition.
- **Broken Magic needed no usage policy at all.** The SRD prints a d6 table, so
  which of the three moves comes out is already decided; the only choice left is
  whether to spend the Stress, which the standing rule answers.

---

## Tier 2 batch 1

[#92](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/92):
five stat blocks verified against SRD 2.0 p. 114, in print order.

| Adversary | Type | Feature Coverage |
|---|---|---|
| Archer Squadron | Horde (2/HP) | **Modelled:** Horde (1d6+3), Focused Volley (Close sweep), Suppressing Fire (spotlight entry proxy until the next roll with Fear). **Movement:** forced movement and repeat crossings are not modelled. |
| Apprentice Assassin | Minion | **Modelled:** Minion (6) (existing same-stat-block spillover proxy), Group Attack (Close sweep of Apprentices, one combined attack). **Movement:** moving the Apprentices into Melee does not change tracked position. |
| Assassin Poisoner | Skulk | **Modelled:** Grindletooth Venom (HP mark until an HP is cleared), Out of Nowhere (opening Hidden), Fumigation (Dizzied until the next action roll). |
| Master Assassin | Leader | **Modelled:** Won’t See It Coming (opening Hidden), Strike as One (post-payment Stress count; regular spotlights), The Subtle Blade (fixed Severe damage replacement), Momentum. |
| Banshee | Skulk | **Modelled:** Specter (physical resistance), Terrifying, Scare Tactic (teleport delivers the scare), Wail of Despair (Presence Reaction Roll and damage). **Movement:** Specter’s passage through solid objects, Scare Tactic’s change in position, and Wail of Despair’s knockback are not modelled. |

See [Tier 2 batch 1 rulings](../SIMULATION-RULES.md#tier-2-batch-1-rulings)
for the approved policies and code pointers.

## Tier 2 batch 2

[#96](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/96):
four stat blocks verified against SRD 2.0 p. 115, in print order.

| Adversary | Type | Feature Coverage |
|---|---|---|
| Basilisk | Standard | **Modelled:** Petrify (Stiff, Petrified, and the post-victory saliva cure), CRONCH! (forced Death move). Uncured conditions are recorded at Fight end; Encounter sequences do not yet restore them in the next Fight. |
| Battle Box | Solo | **Modelled:** Relentless (2), all six Randomized Tactics results, Overcharge (an extra damage die), Death Quake (Battle Box). |
| Berserker Alpha | Leader | **Modelled:** Pack Fury (Very Close reach estimate), Bark at the Moon (sample then check both marks), Berserker Rage (6). |
| Berserker Initiate | Standard | **Modelled:** Pack Fury (same estimate as Alpha), Berserker Rage (4). |

See [Tier 2 batch 2 rulings](../SIMULATION-RULES.md#tier-2-batch-2-rulings)
for the approved policies and code pointers.

## Tier 2 batch 3

[#99](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/99):
four stat blocks verified against SRD 2.0 pp. 115–116, in print order.

| Adversary | Type | Feature Coverage |
|---|---|---|
| Centaur Warden | Ranged | **Modelled:** Flanking Maneuver, Eye of the Sage, Quick Volley, and Trample's Close path proxy. **Movement:** Trample's travel, positioning, and incidental hits on allies. |
| Chaos Skull | Ranged | **Modelled:** Levitation's immunity to Restrained, Wards, Magic Burst, and Siphon Magic (including its paid immediate Spotlight). **Movement:** Levitation's elevation. |
| Chicken-Foot Hut | Bruiser | **Modelled:** Double Strike and Pin's source-bound Restrained. **Movement:** Fast and Pin's dragging. |
| Conscript | Minion | **Modelled:** Minion (6) with the standing same-stat-block proxy, and Group Attack with flat 6 physical per participant. **Movement:** Group Attack's move into Melee. |

See [Tier 2 batch 3 rulings](../SIMULATION-RULES.md#tier-2-batch-3-rulings)
for the approved policies and code pointers.

## Tier 2 batch 4

[#103](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/103):
five stat blocks verified against SRD 2.0 pp. 116–117 and 127.

| Adversary | Type | Feature Coverage |
|---|---|---|
| Cult Adept | Support | **Modelled:** Enervating Blast, Shroud of the Fallen, Shadow Shackles' Hope cost and escape, Fear Is Fuel. **Movement:** Shadow Shackles' movement restriction. |
| Cult Fang | Skulk | **Modelled:** Pick Off the Straggler's save, forced Stress and Vulnerable. **Movement:** Shadow’s Embrace and Pick Off the Straggler's relocation. |
| Cult Initiate | Minion | **Modelled:** Minion (6) with the standing same-stat-block proxy, and Group Attack with flat 5 physical per participant. **Movement:** Group Attack's move into Melee. |
| Demonic Hound Pack | Horde | **Modelled:** Horde (2d4+1), Dreadhowl, Momentum. |
| Secret-Keeper | Leader | **Modelled:** Seize Your Moment, Our Master’s Will, Summoning Ritual, Fallen Hounds. **Movement:** The two summons' placement within Close range. |

See [Tier 2 batch 4 rulings](../SIMULATION-RULES.md#tier-2-batch-4-rulings)
for the approved policies and code pointers.

## Tier 2 batch 5

[#105](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/105):
six stat blocks verified against the August 25, 2026 SRD 2.0, pp. 117–118.

| Adversary | Type | Feature Coverage |
|---|---|---|
| Dire Pangolati | Bruiser | **Modelled:** Armor Eater, Blade Spin, Blade Fling, Keratin Scales. |
| Doppelhound | Skulk | **Modelled:** Blink Beast's decoy, dispel, and Fear-paid restoration; Double Strike. **Movement:** Duplicate placement, movement, and alternate attack origin. |
| Dragon Knight | Bruiser | **Modelled:** Leaping Strike's bonus damage and forced armor mark; Comeback. **Movement:** High Ground's elevation, Leaping Strike's repositioning. |
| Electric Eels | Horde (2/HP) | **Modelled:** Horde (2d4+1), Paralyzing Shock's sweep and Fear payout. No paralysis is printed. |
| Elephant | Bruiser | **Modelled:** Trample's Close path proxy and Toss's extra damage die. **Movement:** Trample's travel, repositioning, incidental hits on allies, and Toss's relocation. |
| Elite Soldier | Standard | **Modelled:** Reinforce and Vassal’s Loyalty, including transfer of the hit and its riders. **Movement:** The movements to the chosen ally. |

See [Tier 2 batch 5 rulings](../SIMULATION-RULES.md#tier-2-batch-5-rulings)
for the approved policies and code pointers.

## Outstanding

Counts for tiers 2–4 come from the SRD 2.0 **Adversaries by Tier** index
(printed pp. 95–96):

| Tier | Levels | Stat blocks | Index runs |
|---|---|---|---|
| 2 | 2-4 | 78 | p. 95 col. 3 → p. 96 col. 1 |
| 3 | 5-7 | 55 | p. 96 col. 1 → col. 2 |
| 4 | 8-10 | 45 | p. 96 col. 3 |

[#91](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/91) tracks
Tiers 2–4. The remaining Tier 2 work resumes at **Entombed Cat Beast** (p. 118),
skipping the already-ported Secret-Keeper, and is tracked in
[#95](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/95).

---

## Settled

- **A printed `Thresholds: None` is stored as 9999**, via
  `catalogue.py`'s `NO_THRESHOLD`. Every case found so far is an adversary with
  fewer HP than the threshold could ever matter for - a Minion is defeated by any
  damage, the Tiny Green Ooze has 2 HP - so a threshold out of reach says exactly
  the right thing and every hit lands in the lowest band. Both `null` and the
  string `"None"` are accepted.
- **A feature's name can carry a parameter.** `Relentless (3)` and
  `Relentless (2)` are one feature with an argument, so it registers once as
  `adversary:Relentless` and reads X off whichever stat block carries it. Same
  machinery will serve `Minion (X)` and `Horde (X)`.
- **`Relentless (X)` spends from the same activation budget as everyone else.**
  Its extra spotlights count against the party size + 1 cap and each costs the
  usual Fear. The cap is our simulation rule rather than a game rule - the SRD
  puts no limit on activations at all - and a feature that reached around it
  would defeat the point of having it.
- **`harden_damage` is the counterpart to `soften_damage`**, for content that
  makes a hit mark *more* HP. Both sides of the table run the pipeline, and
  hardening is always asked second so "when you mark HP" is measured against
  what the hit finally cost.

- **Conditions are records with an end condition** — `content/conditions.py`.
  Vulnerable is modelled; Restrained is ruled to have no combat effect here and
  is declared as a gap on each feature that applies it.
- **Direct damage** skips the Armor Slot and nothing else.
- **Reaction Rolls** are Duality Dice plus a trait, with the Hope/Fear outcome
  unread. A critical ignores the whole effect.
- **Adversary Experiences will not be modelled.** Ruled out rather than left
  outstanding. The SRD makes them optional and GM-facing - "the GM can spend a
  Fear to add an adversary's relevant Experience to raise their attack roll or
  increase the Difficulty of a roll made against them" - and the objection is
  the Fear economy: this simulator already commits a lot of Fear to extra
  activations, which an Experience competes with while buying a comparatively
  minor bonus on one roll. They stay in each entry's `notes` so the entry is
  still checkable against the page. Do not put this back on a list of work.
- **Machinery batch 2 built, all reusable.** `standard_damage` /
  `standard_attack_damage` swaps the dice a *printed* attack rolls, asked from
  inside the damage roll so a feature that brought its own dice is never
  touched - it serves `Horde (X)` and `Pack Tactics` at once. `on_attacked`
  belongs to whoever was hit rather than whoever swung, and is handed the
  attacker's weapon because range is what Armor-Shredding Shards keys on.
  `on_spotlight` fires on the spotlight arriving rather than on a choice, which
  is what lets the Spitter Die keep rolling however the Snake spends its turns.
  `Condition.effect` has its first user and its first announced moment,
  `BEFORE_AN_ACTION_ROLL`. `Adversary.attack` gained `direct=`, matching
  `area_attack`, for a feature whose own attack is direct without a passive
  granting it.
- **`Flying (X)` resolves into `Adversary.difficulty` at spawn time**, via
  `content/registry.py`'s `difficulty_bonus` hook - the only hook with no
  `fight` in its signature, because it never runs during one. The four places
  that read Difficulty are therefore already correct and none of them knows the
  feature exists. The "while flying" qualifier moves to the author: the number
  on the stat block is the *average* uplift, so a creature airborne half the
  time is written `Flying (1)` rather than checked every round.

## Batch 2 rules rulings

Decided before any of batch 2's feature code was written. These are rules
questions rather than usage policies — they change what a feature *is*, not when
a GM reaches for it.

- **`Minion (X)` overkill only defeats Minions of the same adversary name.** For
  every X damage a PC deals, an additional one of *that stat block* goes down.
  They share a Difficulty, so there is no per-target attack check. Non-PC damage
  can defeat the first Minion but does not spread. Extra defeats do not deal
  damage or cascade.
- **`Horde (X)` replaces the standard attack's dice**, rather than penalising the
  total. Needs a hook that swaps an adversary's attack dice; none exists yet.
- **A Group Attack is one activation.** However many Minions it sweeps in, the
  GM turn is charged once — the feature is one shared roll, so it costs one
  spotlight. How many it reaches is the feature's own rule and the area rules.
- **Poison is modelled**, and it is a *family* rather than one condition. The
  Giant Scorpion's ends on a Knowledge Roll at Difficulty 16; the Druid
  beastforms' poisons have different effects and take the default end (the GM
  spending a Fear). This is the first real use of `Condition.effect` — the
  Scorpion's is "roll a d6 before an action roll; on 4 or lower, mark a Stress".
- **`Flying` is parameterised as `Flying (X)`**, X being the Difficulty bonus, so
  it is authorable per adversary. The SRD prints the name bare; we write
  `Flying (2)` for the Giant Mosquitoes. The "while flying" qualifier is treated
  as always true for these — narratively right for the tier 1–2 fliers
  (mosquitoes, bats), and a tier 4 dragon may well want a different number rather
  than a different rule.
- **Armor-Shredding Shards keys off the attacker's weapon range.** Every attacker
  is assumed to have attacked from the greatest range their weapon allows, so a
  Melee-only weapon triggers it and a Far one doesn't. Spell reach and an
  equipped-but-unused weapon do not establish that range. The same boundary
  applies to Magical Reflection, Burning, Swashbuckler, In Your Face, Fall Back
  and Overwhelm; Archer's Bane and Splutch! explicitly require a weapon.
- **Wind Lord, Hive Mind and No Vital Organs** answer ordinary spell attacks
  too. An area's shared dice use each holder's own Disadvantage, effective
  Difficulty or critical damage refusal without changing the other targets'
  resolution. See [ordinary PC attack and damage hooks](../SIMULATION-RULES.md#ordinary-pc-attack-and-damage-hooks).
- **The Spitter Die is a real per-fight die**, rolled at each of the Snake's
  spotlights — including the extra one the feature grants — with a 2-in-6 chance
  of a Far Reaction Roll for 1d4.
- **Spitter's extra spotlight is granted once, on the turn the die is
  introduced** — not every turn the die is active, and not for rolling 5 or
  higher. Spending the Fear buys the die *and* one extra spotlight that turn;
  every turn afterwards the die keeps rolling but buys no more spotlights.

  So it is a one-off `grant_activation` (the `Overload` shape), not an
  `activation_limit` (the `Relentless` shape). It stays inside the party size + 1
  cap and the extra activation still costs the usual Fear.

## Usage policies — ruled

Implementing a feature is two jobs: the **mechanics**, which come from the SRD,
and the **usage policy** - when a GM would actually reach for it. The second is a
judgement about the game and belongs to the user.

The rulings came back as **four general rules covering classes of feature**,
rather than as a decision per feature. They live in `SIMULATION-RULES.md`; this
is the summary and the per-feature mapping.

1. **An Action costing Stress** is available once the adversary is hurt enough:
   with X Stress slots still free, when `hp_unmarked <= X**2 + 1`. So 10 or fewer
   unmarked HP at three slots, 5 at two, 2 at one - the last slot opening on the
   same near-death line the party plays to. `Adversary.will_spend_stress`.
2. **A Reaction costing Stress** fires on every trigger it can pay for. Rule 1
   deliberately does not apply: a reaction has one moment, not a choice of them.
   `Adversary.can_spend_stress`, called directly.
3. **A feature whose point is applying a condition** is used only against a
   target that doesn't already have that condition. The check lives in each such
   feature, because which ones they are is a reading of the printed text.
   Deliberately **not** gated on expected damage: a policy may not turn on a
   comparison nobody at the table performs, which is what removed
   `CONDITION_ATTACK_EV_MARGIN`.
4. **Everything else is random among the options whose costs can be paid** - the
   same rule the party already plays by. This is the standing default, so a
   feature with nothing special about it needs no policy written for it at all.

### Batch 1

| Feature | Cost | Ruled by |
|---|---|---|
| Earth Eruption | 1 Stress | rule 1 |
| Bite | 1 Stress | rule 1. The sharpest case in the catalogue: 7 HP against 2 Stress means the Bear can't Bite until 5 unmarked HP |
| Hail of Boulders | 1 Stress (+ the Ramp Up Fear already paid) | rule 1 |
| Trample | 1 Stress | rule 1 |
| Overload | 1 Stress | rule 2 - a Reaction, so all four Stress ride the Construct's first four landed attacks, from full health |
| Spit Acid | free | rule 4 |
| Ground Slam | free | rule 4 |
| Grab and Drag | 1 Fear on a hit | rule 4. The condition it applies is Restrained, which has no effect of its own here, so there is nothing for rule 3's check to protect and declining would hold back an attack over nothing |

### Batch 2

All eleven features are implemented. The policies are settled.

| Feature | Cost | Ruled by |
|---|---|---|
| Hobbling Strike (Dire Wolf) | 1 Stress | rule 1 |
| Double Strike (Scorpion) | 1 Stress | rule 1. Explicitly **no** target-count threshold, so it can be spent against a lone PC for nothing but the Stress |
| Spinning Serpent (Glass Snake) | 1 Stress | rule 1. Explicitly no "only when it reaches 2+ PCs" threshold - though the AOE rules themselves may want revisiting |
| Bloodsucker (Mosquitoes) | 1 Stress | rule 2 - a Reaction, so every hit that marked HP |
| Venomous Stinger (Scorpion) | 1 Fear on a hit | rule 3, and the only feature it acts on: the sting's point is the Poison, so it is held back against a target already Poisoned. Poison **is** modelled, so the check has something to read |
| Group Attack (Giant Rat) | 1 Fear | Used when it beats what one Minion's standard attack would do, i.e. **2 or more** of that stat block in range. **Generalised to all Minion group attacks**, not written for the Rat |
| Spitter (Glass Snake) | 1 Fear, once | Bought at the Snake's first spotlight the Fear allows - it is worth strictly more the earlier it lands |

### Batch 3

Ten features across five stat blocks, and the four rules covered every one of
them — no feature in this batch needed a policy of its own. The rulings that had
to be made were **rules readings** instead — what a feature *is*, not when a GM
reaches for it — and all four are now in `SIMULATION-RULES.md` §2.

| Feature | Cost | Ruled by |
|---|---|---|
| Fall Back (Harrier) | 1 Stress | rule 2 — a Reaction, so all three Stress ride the first three melee attackers, from full health |
| Hobbling Shot (Archer Guard) | 1 Stress, paid on a success | rule 1, which never bites here: 3 HP against two Stress puts the Archer inside the line from full health |
| Detain (Bladed Guard) | — | Movement. The standard attack remains available without the Stress cost or restraint. |
| Chaotic Flux (Hexer) | 1 Stress | rule 1, capped at three targets at Very Close |
| Curse — applying it (Hexer) | free | rule 4, with the one check that the target isn't Cursed already |
| Curse — each conversion | 1 Stress | rule 2 — every Hope roll it can pay for |
| On My Signal (Head Guard) | free | No policy: nothing about it is a choice. It arms on the first spotlight and ticks on its own |
| Momentum (Head Guard) | — | already modelled for the Bear |
| Rally Guards (Head Guard) | 2 Fear | rule 4. The proposal to hold it back below 2 allies in range — the `GROUP_ATTACK_WORTH_IT` shape — was put and declined, so a Head Guard with nobody in range will still spend 2 Fear on an activation the GM could have had for 1. Ruled, not an oversight; nothing new was added to `SIMULATION-RULES.md` because rule 4 already covers it |

The four rules readings, in short: an attack feature printing no damage deals the
adversary's **standard** damage; an interrupting Reaction **doesn't cancel** the
attack it interrupts, and its "moves into Melee range" is read off the attacker's
weapon; a countdown triggers **once**, with every Archer Guard firing at the same
PC and their successes **combined into one damage roll**; and a condition an
adversary applies to a PC lasts **until their next rest** unless the feature says
otherwise, which inside one fight means it never lifts.

**Machinery batch 3 built, all reusable.** `before_attacked` is `on_attacked`'s
earlier twin — same signature, same holder, fired before the roll instead of
after a hit — and deliberately cannot cancel what follows. `on_party_attack_roll`
and `convert_party_roll` are the GM-side mirrors of the party's reroll hooks:
both scan the living adversaries rather than a sheet, one watching a PC's roll
(the countdown) and one rewriting it (Curse). `Condition.disadvantage_on` gives a
condition a way to hobble one trait, answered by `FightState.disadvantaged_on`
and read where a roll knows its trait, and `dice/common.py`'s `combined` folds it
against whatever Advantage the roll already had. Curse's conversion itself needed
nothing new: swapping the two duality dice leaves the total, the success and the
critical exactly as they fell and flips only which die came up higher.

Two consequences worth knowing before reading any numbers. **A Curse conversion
is worth more than a Hope** — the party loses the Hope, the GM gains a Fear, and
the spotlight passes instead of staying — so the Hexer's four Stress are four
stolen turns. And **the Harrier punishes a front line specifically**: its
counterattack is 1d10+2 against its own printed 1d6+2, and a party of archers
never triggers it at all.

### Batch 4

Eleven features, and the **Lackey needed no code at all** — `Minion (3)` and
`Group Attack` were written generically in batch 2, so a whole stat block came
online the moment its entry was typed. That is what the generic-first rule buys.

The rulings were again mostly rules readings, and one of them reopened a
standing decision.

| Feature | Cost | Ruled by |
|---|---|---|
| Hold Them Down (Kneebreaker) | free | rule 4 |
| I've Got 'Em (Kneebreaker) | — | Passive. Doubles what *other* adversaries deal to a creature it has Restrained |
| Tactician (Lieutenant) | 1 Stress | rule 1, and it does **not** cost the Lieutenant its action |
| More Where That Came From (Lieutenant) | free | rule 4, with **no cap** — see below |
| Coup de Grace (Lieutenant) | 1 Fear | rule 4, plus the printed requirement that the target be Vulnerable |
| Backstab (Shadow) | — | Passive, on an attack rolled with Advantage |
| Cloaked (Shadow) | free | rule 4 |
| Sickening Flux (Elemental) | 1 **HP** | A new cost class: spent freely, never the last HP |
| Remake Reality (Elemental) | 1 Fear | rule 4 |
| Magical Reflection (Elemental) | free | Reaction, fires on every triggering hit |

**Restrained is now recorded.** The standing ruling that being Restrained has no
effect of its own is unchanged — but a condition nobody writes down is one
nothing can key on, and `I've Got 'Em` keys on it. So a feature that Restrains
applies the record, tagged with `Condition.source` so "Restrained **by the
Kneebreaker**" can be read strictly. Bite and Grab and Drag also record their
holds. Detain has no such rider and is omitted as Movement.

**A printed escape roll is modelled.** Where the SRD ends a hold on a Strength
Roll, the held PC attempts it at each announced moment, using the best of
whatever traits the text offers — the Scorpion Poison's shape, generalised into
`_breaks_free`. Where it ends on the holder taking damage, `_release_held` frees
everyone that adversary holds. Neither is a gap any more.

**Machinery batch 4 built.** `damage_multiplier` is the first hook consulted from
*neither* side of an attack — it scans the field, because `I've Got 'Em` belongs
to a third party. `attack_advantage` lets content grant Advantage to its holder's
standard attack, with `combat/policy.py`'s `adversary_attack_advantage` as the
one place both the loop and Backstab read the answer from. `standard_damage` now
receives the attack roll, so content keyed on how the attack came out doesn't
have to work it out again. `on_attacked` now carries the damage dealt, which it
and `on_damaged` previously knew only half of each. `FightState.summon` adds an
adversary mid-fight, and `Adversary.will_spend_hp` prices a feature paid for in
HP.

**Two things to watch when reading numbers.** A Kneebreaker beside anything else
roughly doubles that thing's output against whoever it is holding, so the pair is
worth far more than the two stat blocks read separately — which is the SRD's
intent and the reason a Jagged Knife band is priced the way it is. And Sickening
Flux makes most of a party Vulnerable for the rest of a fight for one HP, which
is the largest single effect in tier 1 so far.

### More Where That Came From is uncapped, deliberately

It costs nothing and can fire on any of the Lieutenant's spotlights, and it is
the only feature in the catalogue that makes the field **bigger**. A cap was
proposed — once per fight, or only below N live Lackeys — and declined: Minions
are defeated by any damage, so a summoned field clears about as fast as it
arrives, and bounding it would have priced the feature below what the page
describes.

The same ruling settled a second question that had been sitting in
`combat/fight.py`: **there is no early-victory end state**, and there will not be
one. Calling a fight over once only Minions are left would be right in a bandit
encounter and wrong in a rat plague, and nothing in the loop can tell those
apart. Fights are played to the end and the extra rounds are counted as what they
are; `MAX_PC_ACTIONS` stays as scaffolding rather than becoming a rule.

### Rule 3's expected-damage margin is gone

It was set at 2 from a sample of two, both sitting on exactly 2.0, and it has
since been struck rather than tuned: **no usage policy may turn on a comparison
of expected damage**, because nothing at a table computes one. That is the
imperfect-information principle - the one that leaves the Faerie's Wings
unmodelled - applied to the GM's side of the screen.

What survives is the visible half: a feature whose point is a condition doesn't
apply one the target already has. Nothing else changed. Venomous Stinger keeps
its check because the Poison is what the sting is for; Grab and Drag never had
one, and still doesn't, because Restrained does nothing here for the check to
protect. Neither behaves differently from before - a knob and its justification
were removed, not a decision.

### Batch 5

Twelve features across five stat blocks, and **the Minor Treant needed no code
at all** — `Minion (5)` and `Group Attack` were both written generically in batch
2, so it came online with its JSON entry exactly as the Lackey did. Four more
features were already modelled: `Relentless (2)` and `Momentum` on both Solos.

| Feature | Cost | Ruled by |
|---|---|---|
| Scorched Earth (Fire Elemental) | 1 Stress | rule 1, with no threshold on how many PCs it reaches |
| Explosion (Fire Elemental) | 1 Fear | rule 4 |
| Consume Kindling (Fire Elemental) | free, 3 per scene | **Ruled**: the flammable scenery is always to hand, so it clears on each spotlight until its uses are gone — HP first, Stress only once the HP track is clean. See `SIMULATION-RULES.md` §1 |
| All Must Fall (Demon) | free | Passive. No choice to make; it fires on any PC failure with Fear inside the band |
| Hellfire (Demon) | 1 Fear | rule 4 |
| Reaper (Demon) | 1 Stress | rule 2, plus the new general qualifier: **a Reaction whose benefit computes to zero is not taken**, so an unhurt Demon banks its Stress |
| Slow (Green Ooze) | — | Passive. Nothing about it is a choice |
| Acidic Form (both Oozes) | — | Passive |
| Envelop (Green Ooze) | free | rule 4. Rule 3 deliberately doesn't reach it — the attack deals full damage and 2 Stress whether or not the hold is already on |
| Split (Green Ooze) | 1 Fear | rule 4 |

**Three rules readings**, all in `SIMULATION-RULES.md`:

- ~~**Only PCs make Reaction Rolls.**~~ **Reversed after batch 6** — the user
  corrected it. Adversaries do make them, on a flat d20, so "all creatures"
  reaches the acting adversary's own side and they roll to save like anybody
  else. Scorched Earth therefore catches allies; see the batch 6 section.
- **A success can buy half rather than everything.** Scorched Earth and Hellfire
  are the first saves worth something short of a clean escape, so "success" and
  "critical" come apart — half rounds down, a critical still takes nothing.
- **Split removes the Ooze without defeating it.** `FightState.remove` is the
  mirror of `summon`; marking its HP would have told the reader the party had
  won something at the moment they are worse off.

**Machinery batch 5 built.** `skip_spotlight` / `skips_spotlight` is the first
hook that can spend an activation on nothing — an `action` declining just lets
the next option try, and the standard attack never declines, so nothing could
previously say "this spotlight resolves into nothing at all". `FightState.remove`
is the other half of `summon`. Two module-local helpers in
`features/adversaries.py` carry clauses the SRD prints verbatim on several stat
blocks: `_burn_an_armor_slot` (Spit Acid and Acidic Form) and `_flames`
(Scorched Earth and Hellfire).

**Two things to watch when reading numbers.** The Fire Elemental is effectively a
**12 HP Solo** once Consume Kindling is counted, on top of a Far standard attack
the area rule rarely holds back. And the Green Ooze's Slow cuts its output in
half — it acts every other spotlight, and the wasted activation still costs the
GM whatever the turn charged — which is what pays for Envelop, Acidic Form and
Split all sitting on one 5 HP stat block.

### Batch 6

Ten features across five stat blocks, and **Pirate Raiders needed no code of its
own**: `Horde (1d4+1)` was generic from batch 2 and `Swashbuckler` is shared by
all three pirates, so it registers once and reaches whichever was hit.

| Feature | Cost | Ruled by |
|---|---|---|
| Creeping Fire (Red Ooze) | — | **Ruled**: no combat effect. Movement and terrain, with no mechanical benefit attached that could be modelled in the trigger's place — unlike Consume Kindling |
| Ignite (Red Ooze) | free | rule 4, gated by **rule 3**: the point of the attack is the burn, so it isn't used on a target already Ignited |
| Split (Red Ooze) | 1 Fear | rule 4, as the Green Ooze's |
| Burning (Tiny Red Ooze) | — | Passive |
| Swashbuckler (all three pirates) | — | Passive |
| Reinforcements (Captain) | 1 Stress, once per scene | rule 1 |
| No Quarter (Captain) | 1 Fear | rule 4, plus the printed requirement of three Pirates in Melee |
| Clear the Decks (Tough) | 1 Stress on a hit | rule 1 |

**Three rules readings, one of them a reversal:**

- **Adversaries DO make Reaction Rolls**, on a **flat d20 with no modifier** —
  they have no traits to add. This corrects the batch 5 ruling, which had them
  making none at all. The consequence is that "all creatures" features reach the
  acting adversary's own side, and those allies get a real save.

  **Read the printed noun, because the SRD alternates it.** "All *creatures*"
  includes allies; "all *targets*" is the party only. *Scorched Earth* and *Earth
  Eruption* say creatures and now catch allies; *Hellfire*, two stat blocks after
  Scorched Earth, says targets and does not. All three in the same two batches,
  which is what makes the distinction hard to put down to loose wording.
- **"The Captain marks 2 or fewer HP" is the Captain marking it**, not the
  Captain making a PC mark it. That is Daggerheart's design language throughout,
  and reading it the other way would turn a defensive quirk into a second attack.
  It also settles the lower bound: adversaries have no Armor Slots, so a landed
  hit always marks 1 or 2 and the zero case cannot arise on the GM's side.
- **"Pirates" is a kind, not a stat block.** No Quarter counts any living
  adversary with "Pirate" in its name, matched canonically — the one feature that
  matches on part of a name, where On My Signal names "Archer Guard" in full. How
  many are *in range* goes through the area rule exactly as Pack Tactics does.

**Machinery batch 6 built.** `on_attacked` gained `hp_marked` alongside the
`damage` it already carried — Swashbuckler needs the attacker (for the Melee
check) *and* what the hit cost, and each of the two damage hooks knew only half
of that. The same shape as the `damage` addition in batch 4. `Split` became
**parameterised** (`Split (Tiny Green Ooze)`, `Split (Tiny Red Ooze)`): one rule
whose argument differs per stat block, so it follows `Flying (X)` in
parameterising a name the book prints bare, and the Green Ooze's batch-5 entry
was updated with it.

**Worth knowing before reading numbers.** **No Quarter cannot fire below six
pirates.** The Melee band reaches at most 3, and only on a field of
`MANY_ADVERSARIES` or more with the clustered roll — so the Captain's signature
move is dead in any small crew. That follows from the printed 3 meeting the area
rule; dropping it to 2 was offered and declined. And **a melee party pays a
Stress for nearly every swing at this crew**: focus fire aims at the most wounded
adversary, and a Raiders Horde on 4 HP with 5/11 thresholds marks 1 HP off most
tier 1 hits, which is exactly Swashbuckler's window.

### Batch 7

Ten features across five stat blocks, and **the Sellsword and the Skeleton Dredge
both needed no code at all** — `Minion (4)` and `Group Attack` were written
generically in batch 2, so two whole stat blocks came online with their JSON
entries. That is three of the last eight adversaries ported for free.

| Feature | Cost | Ruled by |
|---|---|---|
| Opportunist (Archer) | — | Passive. Doubles all damage the Archer deals to a creature two or more adversaries are crowding |
| Deadly Shot (Archer) | 1 Stress, paid on a success | rule 1 to gate, plus the printed requirement that the target be Vulnerable — the Coup de Grace shape. Rule 1 never actually bites: 3 HP against two Stress puts the Archer inside the line from full health |
| Terrifying (Knight) | — | Passive. No choice to make; it fires on any landed attack |
| Cut to the Bone (Knight) | 1 Stress | rule 1, with deliberately no threshold on how many PCs it reaches |
| Dig Two Graves (Knight) | free | rule 2 — a Reaction, and one that costs nothing at all, so there is nothing to gate |
| Only Bones (Warrior) | — | Passive |
| Won't Stay Dead (Warrior) | one activation | **Ruled**: the spotlight the page calls for is an ordinary activation, charged and capped like any other. See below |

**Four rules readings**, all in `SIMULATION-RULES.md` §2:

- **Opportunist counts every living adversary, the Archer included** — "two or
  more adversaries", not "two or more *other* adversaries", where Pack Tactics is
  explicit about "another Dire Wolf". The range half goes through the area rule
  exactly as Pack Tactics and No Quarter do.
- **Terrifying hands the GM one Fear, not one per PC.** Corroborated two entries
  down the same page: the Patchwork Zombie Hulk's *Tormented Screams* has to
  print "a Fear **for each**" to get the other reading.
- **Dig Two Graves fires however the Knight died.** It uses the actual defeat
  source, including when a forced Stress overflows into the last HP. It honors
  a legal forced target, then prioritizes a legal PC killer, then falls back to
  ordinary targeting.
- **Won't Stay Dead's spotlight is an activation, charged as usual.** It waits
  for a GM turn with one to spare and costs the usual Fear; the stricter reading,
  that re-forming *spends* that spotlight, was offered and declined. Only HP is
  cleared, and the feature is uncapped.

**Machinery batch 7 built.** `spotlight_while_defeated` /
`spotlights_while_defeated` is the first hook that can put a **defeated**
combatant back on the GM's list of candidates — until now that list was simply
`living_adversaries` and nothing could reach something that was down. It grants
permission only: the activation is charged and capped like any other, and a
defeated adversary still can't be targeted and still counts for nothing toward
victory. One hook, one call site, in `_next_adversary`.

[#62](https://github.com/bdbrwr/daggerheart-combat-simulator/issues/62) replaced
the old targeting-memory proxy with a defeat reaction. See
[Combat resolution effects](../SIMULATION-RULES.md#combat-resolution-effects)
for the order of holder and ally reactions, and the difference between defeat
and damage.

**Three things to check when reading numbers.** These are what to look *for*, not
findings — how much a mechanic matters is what a run is for, and asserting it
here would pre-empt the only thing the project is built to answer.

- **Opportunist cannot fire below six adversaries.** Very Close reaches `n // 3`
  capped at 2, so it is off entirely in a small skirmish and on above that. This
  is arithmetic rather than a prediction, and it follows from the printed 2
  meeting the band — the No Quarter situation arriving a second time. What is
  worth measuring is whether the Dredge's own feeble stat block earns its place
  by filling that band.
- **Only Bones is the first physical resistance in the catalogue.** Per hit, 9
  physical marks 2 HP where 9 magic marks 3. Whether that changes how a fight
  goes is open, and the user's early read from actually running things is that it
  matters **less** than the per-hit arithmetic suggests.
- **Two features drain Hope on the Skeleton Knight**, where the only other Hope
  drain so far (All Must Fall) needs the party to roll a failure with Fear.
  Terrifying fires on any landed attack and Dig Two Graves takes 1d4 more.
  Whether a party notices is what the HOPE block is for.

### Batch 8

Thirteen features across five stat blocks, and much the heaviest batch so far —
four of the thirteen were already generic (`Horde (1d4+1)`, `Horde (1d4+2)`,
`Minion (4)`, `Group Attack`), but for the first time a **Minion still needed
code**: the Tangle Bramble's *Drain and Multiply* merges Minions into a Horde.

| Feature | Cost | Ruled by |
|---|---|---|
| Arcane Steel (Spellblade) | — | Passive. The standard attack is both types at once |
| Suppressing Blast (Spellblade) | 1 Stress | rule 1, with no threshold on how many it reaches. 6 HP against three Stress is inside the line from full health, so the rule never holds it back |
| Move as a Unit (Spellblade) | 2 Fear | rule 4, with **no** target-count threshold — the same ruling Rally Guards got |
| In Your Face (Swarm of Rats) | — | Passive |
| Pack Tactics (Sylvan Soldier) | — | Passive. Already modelled; parameterised this batch |
| Forest Control (Sylvan Soldier) | 1 Fear | rule 4 |
| Blend In (Sylvan Soldier) | 1 Stress | rule 2 — a Reaction, so both Stress ride the first two landed attacks from full health |
| Crush (Tangle Bramble Swarm) | 1 Stress | rule 1, plus the printed requirement of three bramble tokens — the Coup de Grace shape. Rule 1 never bites (6 HP against three Stress is inside the line), so the tokens are the whole gate |
| Encumber (Tangle Bramble Swarm) | free | rule 2. A Reaction on the page despite reading like a choice |
| Drain and Multiply (Tangle Bramble) | free | rule 2, plus the printed requirement of three Minions in range |

**Six rules readings**, all in `SIMULATION-RULES.md` §2, and one of them reopened
a decision made two batches ago:

- **A hit can be both physical and magic.** Following SRD 2.0, Arcane Steel
  now follows the common damage-instance rule: the target must defend against
  both types to reduce the hit.
- **Hidden is modelled**, and this is the one that reached backwards. Blend In
  says only "become Hidden", so what that is worth had to be ruled: **every roll
  against a hidden combatant has Disadvantage**. The consequence is that the
  Jagged Knife Shadow's *Cloaked* — ported in batch 4 with the Hidden itself
  declared as a gap — now applies the condition for real and the gap is closed.
  A Shadow that cloaks is meaningfully harder to hit than it was.
- **The party spends one action roll hunting something hidden**, taken ahead of
  the shuffled options. One attempt per hiding, not one per PC.
- **Pack Tactics carries its printed difference in its parameter.**
- **Forest Control hits one creature**, not an area.
- **Drain and Multiply's Horde has the HP of the Minions combined**, not the
  Swarm's printed 6.

**Machinery batch 8 built.** Three new hooks and one new condition, each with a
single call site:

- **`party_attack_disadvantage`** hobbles a PC's attack keyed on *who they chose
  to attack*, which `Condition.disadvantage_on` cannot express — that names a
  trait, and the trait is the same whichever adversary is being swung at. The
  Weaponmaster's Goading Strike in batch 9 is the same shape.
- **`standard_damage_type`** lets content override the type its holder's printed
  attack deals. One user, Arcane Steel.
- **`Condition.found_by`** is the action roll somebody *else* can spend a turn on
  to end a condition, distinct from `end`, which the holder gets free at every
  announced moment.
- **`content/damage_types.py` gained the pair**: `BOTH`, `types_in` and
  `includes`, and the five `damage_type is DamageType.X` checks across
  `features/` now ask `includes` instead.

**Two things to check when reading numbers**, in the sense batch 7's list
settled — things to look for, not findings:

- **Blend In makes the Sylvan Soldier the first adversary that costs the party
  spotlights without attacking them.** A Soldier with two Stress can buy two
  hidings, and each one is worth up to one PC action roll plus Disadvantage on
  whatever swings land before it breaks cover. Whether that is worth more than
  two attacks is what a run is for.
- **The Tangle Bramble pair can grow.** Tokens shaken off by a Finesse Roll
  become Minions; three Minions become a Horde; the Horde applies more tokens.
  Nothing caps the cycle, on the same reasoning that left More Where That Came
  From uncapped — worth watching `MAX_PC_ACTIONS` and the fight-length
  distribution on an encounter built around it.

### Damage types, and what closed with them

Not a batch — a retrofit, and the last piece of batch 4. `content/damage_types.py`
carries the SRD's two types plus what resistance and immunity do to a hit;
`damage_resistance` / `resistance_to` is one hook for both, keyed by type, since
they differ only in how much of the hit survives.

Three rules readings came out of it, all in `SIMULATION-RULES.md` §2: halving
lands **before** thresholds (so a resistance changes the HP marked, not just the
number), several resistances fold by taking the **strongest single** one, and
**untyped damage matches nothing** — it is never resisted and satisfies no type
restriction, so a missing type can only ever fail to apply an effect.

Two declared gaps closed and a third was found and closed with them: **Weak
Structure** (Construct), **Unstoppable** (Guardian) and **Iron Will** (Stalwart)
are all physical-only on the page and now enforce it. That needed `damage_type`
added to the `severity_response` and `severity_increase` signatures — chosen over
passing a `Hit` record or filtering inside dispatch, on the grounds that the type
is a fact about the hit exactly as `amount` and `hp_to_mark` are.

**Every feature that rolls damage now states a type**, and where the page states
none the ruling is that it takes the adversary's own standard-attack type
(`Adversary.type_of_damage`). Death Quake was the case worth catching: magic out
of a physical Construct, which the fallback alone would have got wrong.

## Still open

- **Three PC cards still charge condition Fear the old way.** Slumber, Vicious
  Entangle and Tava's Armor spend the GM's Fear at the moment they apply a
  condition, rather than going through `Condition` and `when_the_gm_pays`. The
  same rule is expressed twice until they migrate.

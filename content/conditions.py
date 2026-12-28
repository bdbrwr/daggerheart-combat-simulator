"""Temporary conditions, and the moments at which they end.

Daggerheart's conditions are states a combatant is in for a while, and the "for a
while" is as much a part of the rule as the effect - `Vulnerable until they next
act` and `Vulnerable until the scene ends` are very different things attached to
the same word. So a condition here is a small record carrying both.

## What is actually modelled

**Vulnerable**, which hands every roll against its holder Advantage - a real and
large effect, so content that applies it has something to apply.

**A condition that hobbles one trait**, through `disadvantage_on`. The SRD writes
several of these without giving them a keyword - the Archer Guard's Hobbling Shot
leaves its target "with disadvantage on Agility Rolls until they clear at least
1 HP" - so the field is on `Condition` rather than being a named condition of its
own, and whoever applies one names it whatever the page calls it.

**Restrained is recorded, and does nothing by itself.** Being Restrained stops a
combatant moving, and no movement is modelled - so the condition still has no
effect of its own here, exactly as ruled. What changed is that it is now *written
down* when a feature applies one, because other content asks about it: the Jagged
Knife Kneebreaker's `I've Got 'Em` doubles the damage its allies deal to
creatures it has Restrained, and a condition nobody recorded is one nothing can
key on. So a feature that Restrains applies the record, with its own printed way
out, and the movement half stays declared as a gap where it's registered.

**Hidden**, which is Vulnerable's mirror: every roll made *against* a hidden
combatant has Disadvantage. Ruled by the user rather than read off any one
feature, since the two features that apply it both say only "become Hidden". A
condition may also carry `found_by`, the action roll somebody else can spend
their spotlight on to end it - the Sylvan Soldier's Blend In prints one and the
Shadow's Cloaked does not.

**On Fire**, which burns whoever carries it each time they act. Modelled because
the card applying it prints the whole rule itself - Arcana's *Cinder Grasp* says
"when a creature acts while On Fire, they must take an extra 2d6 magic damage if
they are still On Fire at the end of their action" - so unlike the conditions
that arrive with only a name, this one came with its own mechanic and nothing had
to be invented. The burn rides `Condition.effect` at `WHEN_THEY_ACT`.

**Stunned**, which stops its holder acting at all, and **Invisible**, which is
Hidden's effect under the SRD's own second name for it. Both arrived with Grace's
level 3 cards, and both were modelled for On Fire's reason: the card applying
each one prints what it does. *Hypnotic Shimmer* spells out "they can't use
reactions and can't take any other actions", and *Invisibility* spells out
"attack rolls against them are made with disadvantage".

Stunned blocks adversary Reaction features at registry dispatch, independently
of whose spotlight it is.

**Silenced**, from Midnight's *Hush*, is the first condition whose effect is
decided **per holder, at the moment it lands**. "They can't cast spells" has
exactly one handle here - magic damage, the only magic this simulator recognises -
so the card asks each target whether its printed attack is magic and sets
`prevents_action` accordingly. A Silenced magic adversary loses its activation
like a Stunned one; a Silenced physical adversary is recorded and inert like a
Restrained one. That is why `prevents_action` is a field on the record rather than
a property of the name.

## Why `end` is a callable

Because the answer isn't always about time. A condition may end when its holder
next acts, or when the GM pays to shake it off, and a future one may end on a
successful roll to break free. A predicate asked at each opportunity covers all
of those without this module learning what any particular condition is.

Conditions live on the `FightState` for the length of one fight, keyed by holder
and name, the same way per-fight tokens do.
"""

from dataclasses import dataclass
from typing import Callable

VULNERABLE = "Vulnerable"
RESTRAINED = "Restrained"

# **Horrified**, from Midnight's *Night Terror*: targets who fail a Reaction Roll
# "become temporarily *Horrified*. While Horrified, they're Vulnerable."
#
# A condition of its own rather than an application of Vulnerable, which is the
# standing call for a state the page names and then refers back to - the same one
# Cloaked and Frenzied got. Keeping the name is what lets a report say which card
# put an adversary in this state, and it matters more here than usual: Vulnerable
# arrives from half a dozen places and Horrified from exactly one.
#
# What it *does* is Vulnerable's effect, which is why it joins `UNNERVED` below
# rather than carrying any machinery of its own.
HORRIFIED = "Horrified"

# The conditions that make rolls against their holder Advantaged. Two names, one
# effect, and the list lives here so `FightState.is_vulnerable` stays a single
# generic reader rather than growing a branch per condition name - exactly the
# arrangement `UNSEEN` already has on the other side of the same question.
UNNERVED = (VULNERABLE, HORRIFIED)

# **Hidden**, which is modelled: every roll made *against* a hidden combatant has
# Disadvantage. The exact mirror of Vulnerable, pointed the other way, and ruled
# by the user rather than read off any one feature's text - the Sylvan Soldier's
# Blend In and the Jagged Knife Shadow's Cloaked both say only "become Hidden",
# and this is what being Hidden is worth.
#
# It was previously in the list of conditions with no representation at all,
# which is why Cloaked used to model only the Advantage its own text spelled out
# and declared the Hidden itself as a gap. That gap is closed.
HIDDEN = "Hidden"

# Poison is a *family* rather than one condition: the SRD prints several, and
# they share a name while differing in both what they do and how they end. The
# Giant Scorpion's ends on a Knowledge Roll at 16 and costs a Stress before an
# action roll; the Druid beastforms' do something else and end another way. So
# the name is shared - a target is Poisoned or not - and each source supplies its
# own `end` and `effect`.
POISONED = "Poisoned"

# **Taunted**, which fixes its holder's target to whoever taunted them. Ruled by
# the user rather than read off the page: the Weaponmaster's Goading Strike gives
# two different durations for the same clause ("until their next successful
# attack" and "the next time the Taunted target attacks"), and pinning the target
# is what the feature does at a table. Read in `combat/policy.py`, through the
# generic `forced_party_target` dispatch - nothing there knows this name.
TAUNTED = "Taunted"

# **Enraptured**, Taunted's mirror across the table: an Enraptured adversary
# swings at whoever enraptured them. Ruled by the user on exactly that reading -
# the printed text is fiction ("their attention is fixed on you, narrowing their
# field of view and drowning out any sound but your voice"), and fixing the
# target is what it comes to in a fight. Read in `combat/policy.py` through the
# generic `forced_adversary_target` dispatch; nothing there knows this name.
ENRAPTURED = "Enraptured"

# **On Fire**, the first condition whose own damage the SRD spells out on the
# card that applies it. Its holder burns each time they act, which is why it is
# the first real user of `Condition.effect` on the *acting* moment rather than
# before an action roll. How much it burns for belongs to whoever lit the fire,
# not here - Cinder Grasp's is 2d6 magic, and a future card's may not be.
ON_FIRE = "On Fire"

# **Invisible**, which the SRD prints as its own condition and which comes to
# exactly what Hidden comes to here: "attack rolls against them are made with
# disadvantage", which is Grace's *Invisibility* spelling out on its own card the
# thing Hidden had to be ruled. Kept as a separate name rather than folded into
# HIDDEN so a report says which one a combatant is under - a card called
# Invisibility announcing "Hidden" reads as the wrong card having fired.
INVISIBLE = "Invisible"

# The conditions that make rolls against their holder Disadvantaged. Two names,
# one effect, and the list lives here so `FightState.is_hidden` stays a single
# generic reader rather than growing a branch per condition name.
UNSEEN = (HIDDEN, INVISIBLE)

# **Stunned**, which stops its holder acting at all. The last of the SRD's named
# conditions to have no representation here, and it is modelled for exactly the
# reason On Fire is: the card that applies it prints the whole rule. Grace's
# *Hypnotic Shimmer* says "while Stunned, they can't use reactions and can't take
# any other actions until they clear this condition", so nothing had to be
# invented.
#
# Read through `Condition.prevents_action` and `Condition.prevents_reaction`,
# rather than by name.
STUNNED = "Stunned"

# **Silenced**, from Midnight's *Hush*: "while Silenced, they can't make noise and
# can't cast spells". The noise has no representation, and casting spells has
# exactly one - the Counterspell ruling, that **magic damage is the only magic
# this simulator recognises**. So the silence is worth something against an
# adversary whose printed attack deals magic damage and nothing against one whose
# doesn't, and *which* it is has to be decided per holder.
#
# That decision is made by whoever applies it, when it lands, and carried on
# `Condition.prevents_action` - the same field Stunned uses, and the reason it is
# a field rather than a property of the name. A Silenced physical adversary is
# recorded and inert, exactly as Restrained is, so other content can still key on
# it and the coverage report still says the card fired.
SILENCED = "Silenced"

# **Sheltered**, from Sage's *Wild Fortress*: a creature inside the dome "can't be
# targeted by attacks and can't make attacks". The second half is
# `prevents_action`, which makes this the first condition ever applied to a **PC**
# that stops them acting - and the reason `combat/fight.py` now skips a PC who
# cannot act rather than spotlighting them. The first half is the dome soaking
# what would have hit them, which is the card's own damage-reduction hook rather
# than anything this name carries.
SHELTERED = "Sheltered"

# **Cloaked**, from Arcana's *Cloaking Blast*: a PC nobody can aim at until they
# attack. Ruled by the user rather than read off the page, which describes staying
# unseen when an adversary moves to where they would normally see you - line of
# sight, which has no representation here. Their ruling is that it is **stronger
# than Hidden**: where Hidden hands rolls against its holder Disadvantage, this
# says the holder "cannot be targeted", full stop.
#
# So it is the first condition to use `untargetable`, and the first thing on the
# party's side that reaches the GM's targeting rule at all. It is deliberately its
# own name rather than a flavour of Hidden, because the two are worth different
# amounts and a report should say which one is running. The user also flagged that
# it is a Rogue feature elsewhere in the SRD, so a second registrant is expected.
CLOAKED = "Cloaked"

# **Frenzied**, from Blade's *Frenzy*: "once per long rest, you can go into a
# Frenzy until there are no more adversaries within sight. While *Frenzied*, you
# can't use Armor Slots, and you gain a +10 bonus to your damage rolls and a +8
# bonus to your Severe damage threshold."
#
# A condition rather than a token on the holder, which is the user's ruling and
# the same call they made for Cloaked: the page gives the state a name and then
# refers back to it, so the rest of the game can talk about it. All three of the
# card's clauses read this name back, and the play-by-play says what a PC is.
#
# It carries **no `end`**, which is how "until there are no more adversaries
# within sight" is expressed - a fight ends with the field cleared either way, so
# the state runs to the end of it. That makes this the first condition on a PC
# that is deliberately permanent for the fight.
#
# It is also the first user of `denies_armor`, which is the only one of the three
# clauses that needed anything new; the other two are a damage bonus and a
# damage response.
FRENZIED = "Frenzied"

# **Spectral**, from Midnight's *Specter of the Dark*: "mark a Stress to become
# Spectral until you make an action roll targeting another creature. While
# Spectral, you're immune to physical damage and can float and pass through solid
# objects."
#
# A condition rather than a token, the call Cloaked and Frenzied already got: the
# page names the state and refers back to it. What it does is read by the card's
# own damage hook rather than by anything here, so the name carries no machinery -
# it is the record that the state is on, and what a play-by-play line says the PC
# is. The floating and the solid objects have no representation, which is declared
# where the card registers.
SPECTRAL = "Spectral"

# **Transformed**, from Sage's *Force of Nature*: "mark a Stress to transform into
# a hulking nature spirit", with four clauses read back off the state and a Hope
# owed before every action roll.
#
# **The SRD gives this state no keyword**, unlike Frenzied or Spectral - the card
# describes a transformation and then lists its benefits. The name is the
# simulator's own label so a report can say what the PC is, and so the upkeep has
# somewhere to live: the Hope is charged through `Condition.effect` at
# `BEFORE_AN_ACTION_ROLL`, which is the Giant Scorpion's Poison shape and the only
# place a cost owed *per action roll* can be taken.
TRANSFORMED = "Transformed"

# **Chained**, from Dread's *Chains of Affliction*: "temporarily *Chain* a target
# within Close range. When a *Chained* creature deals damage, the target of their
# attack marks one fewer Hit Point than they would."
#
# The first condition anywhere that changes what its holder's **attacks** are
# worth. Every other one either changes how rolls against the holder go
# (Vulnerable, Hidden), stops them acting (Stunned), or is recorded and inert
# (Restrained). What it does is read by the card's own hook rather than by
# anything here; the name is the record, and what a play-by-play line says.
#
# "You can't have more than one creature *Chained* at a time" is the card's own
# limit and is enforced where it is applied, not here - a second registrant would
# have its own chain to keep track of.
CHAINED = "Chained"

# **Incorporeal**, from Dread's *Spectral Mist*: "turns you and allies of your
# choice within Close range momentarily incorporeal. While a creature is
# incorporeal, they can move through solid objects and are immune to physical
# damage."
#
# The same effect `SPECTRAL` already carries, kept as its own name for the reason
# HIDDEN and INVISIBLE are kept apart: the two arrive from different cards and a
# report saying "Spectral" when *Spectral Mist* fired would read as the wrong card
# having gone off. Neither name carries machinery - each card's own damage hook
# reads its own state - so two names cost nothing.
#
# Where it differs from Spectral is the ender, not the effect: Specter of the Dark
# lasts until its holder makes an action roll **targeting another creature**, and
# this lifts on their next action roll of any kind.
INCORPOREAL = "Incorporeal"

# **Fear-Fueled**, from Dread's *Avatar of Terror*: "mark a Stress to transform
# into a creature fueled by fear", with a Hope owed before every action roll and
# the form dropping when one cannot be paid.
#
# Mechanically Force of Nature's twin, and it would have been tempting to reuse
# `TRANSFORMED` - but a PC who multiclassed into both would then have one state
# doing two cards' work, and a play-by-play line could not say which had fired.
# The SRD gives this one no keyword either, so like TRANSFORMED the name is the
# simulator's own label.
FEAR_FUELED = "Fear-Fueled"

# **Exhausted**, from the Darkweave Crawler's *Darkweave Venom*: "the target must
# mark a Stress each time they make an action roll", until they succeed on a
# Strength Roll (9).
#
# The second condition after the Giant Scorpion's Poison whose whole effect is a
# cost taken at `BEFORE_AN_ACTION_ROLL`, and the more expensive of the two - the
# Scorpion's asks for a d6 first, and this one simply charges.
EXHAUSTED = "Exhausted"

# **Shaky**, from the Darkweave Spinner's *Shadow Fang*: "while *Shaky*, the target
# has disadvantage on attack rolls", until they succeed on an Instinct Roll (10).
#
# Vulnerable's mirror pointed at the holder's own swings rather than at rolls made
# against them, and the first condition to do that. It carries no machinery here:
# the Spinner's own `party_attack_disadvantage` hook reads the name, the same
# arrangement Dread's *Chains of Affliction* uses.
SHAKY = "Shaky"

# **Covered in Spiders**, from the Darkweave Swarmlings' *"Get 'em Off, Get 'em
# Off!"*: the holder rolls a d6 on each action roll and, on a 4 or higher, the GM
# gains a Fear.
#
# Applied "temporarily" to a PC, which is the whole fight - the standing reading.
# Its effect is at `BEFORE_AN_ACTION_ROLL` like Exhausted's, but it feeds the GM's
# pool rather than draining the PC's Stress, which makes it the first condition
# anywhere whose payload is Fear.
COVERED_IN_SPIDERS = "Covered in Spiders"

# **Enchanted**, from the Kelpie's *Enchant*: a PC who fails an Instinct Reaction
# Roll "perceives the Kelpie as a trusted friend or ally and will do what the
# Kelpie says unless it contradicts the PC's most deeply held morals", until they
# take damage.
#
# What that comes to in a fight is the user's ruling: the PC **loses their
# spotlight entirely**, carried on `prevents_action`. The two narrower readings -
# acting normally but never at the Kelpie, or turning on an ally - were both
# offered and declined. So this is the second condition after Sheltered to stop a
# *PC* acting, and the first that an adversary puts on one.
#
# Its ender is damage rather than a moment, which nothing else here needed: see
# `until_they_take_damage`. That matters for how it plays - the party's way out is
# to hit their own charmed friend, which is a real cost rather than a formality.
ENCHANTED = "Enchanted"

# **Pinned**, from the Masque Muerte's *Tag Team*: a spectral wrestler appears and
# pins the target "until they escape with a successful Strength Roll. While
# *Pinned*, the target is *Restrained* and takes an extra 1d12 magic damage from
# the Masque Muerte's attacks."
#
# Its own name rather than a Restrained tagged with a source, which is the user's
# ruling and the standing call for a state the page names and refers back to -
# Cloaked, Frenzied and Horrified all got it. A Restrained record goes on
# alongside, so the Jagged Knife Kneebreaker's *I've Got 'Em* can still see the
# hold; what this name adds is the damage rider, which is the whole of what being
# Pinned is worth here, since Restrained by itself is recorded and inert.
#
# The rider is read by the Masque Muerte's own hook rather than by anything here -
# the arrangement Chained and Shaky already use.
PINNED = "Pinned"

# **Envenomated**, from the Viper's *Venomous*: "the target must mark a Stress
# whenever they make an action roll."
#
# Mechanically the Darkweave Crawler's *Exhausted* exactly, and kept as its own
# name for the reason HIDDEN and INVISIBLE are kept apart: the two arrive from
# different stat blocks and a report saying "Exhausted" when a Viper bit somebody
# would name the wrong feature. Its effect rides `Condition.effect` at
# `BEFORE_AN_ACTION_ROLL`, as Exhausted's does.
#
# "Temporarily" on a PC is the whole fight, the standing reading, so it carries no
# ender - unlike Exhausted, which prints a Strength Roll out.
ENVENOMATED = "Envenomated"

# **Slowed**, from the Soul-Shattered Mage's *Time Dilation*: "each target is
# *Slowed* until they roll with Hope. While *Slowed*, a target is *Vulnerable* and
# must mark a Stress when they move."
#
# The Vulnerable is what it is worth here; the movement half has nothing to touch.
# Its ender is the Rugaru's *Howl at the Moon* ender - a roll with Hope, which no
# `end` predicate can see, so the Mage's own hook on the party's rolls lifts it.
SLOWED = "Slowed"

# **Trapped**, from the Waxwork Creation's *Smothering Grapple*: a target pulled
# inside the wax body is "*Restrained* and must mark a Stress and move with the
# Creation each time it's spotlighted", and is freed when the Creation takes Major
# or greater damage.
#
# Its own name rather than a sourced Restrained, the standing call for a state the
# page names - and here the name carries real weight, because the upkeep is charged
# on the **Creation's** spotlights rather than its holder's, which no condition
# effect can express. The Creation's own hook does it.
TRAPPED = "Trapped"

# **Weapon Stuck**, from the Waxwork Creation's *Splutch!*: a PC's weapon lodges in
# the wax and "can be removed only with a successful Strength Roll (15)".
#
# The SRD gives the state no keyword; the name is the simulator's own label, the
# way TRANSFORMED's is. What it does is the user's ruling: the PC **cannot make
# weapon attacks** until they pull it free, and keeps everything else - their
# domain cards, their spells. Losing the whole turn, and swinging at Disadvantage,
# were both offered and declined.
#
# It is the first condition to take a PC's *weapon* rather than their turn, which
# is why `prevents_weapon_attack` is a field of its own next to `prevents_action`.
WEAPON_STUCK = "Weapon Stuck"

# **Distracted**, from the Bard's Hope feature *Make a Scene*: "temporarily
# *Distract* a target within Close range, giving them a -2 penalty to their
# Difficulty."
#
# The SRD names the state and prints its mechanic on the same card, which is the
# On Fire shape - nothing had to be invented. What is unusual is *where* the
# mechanic lives: the penalty is written onto the adversary's own Difficulty
# through `Adversary.gain_difficulty_bonus`, so every reader of that number sees
# it - a weapon swing, a Spellcast Roll, the area rule's `area_difficulty` and
# `targets_beaten`, and Hold Them Off reusing a roll. A hook would have reached
# the first of those and declared the rest as gaps.
#
# That is why this is the first condition to carry an `on_end`: a number it moved
# has to be moved back when the GM pays to shake it off.
DISTRACTED = "Distracted"

# The moments a condition is announced at. A condition's `end` decides whether
# one of them is its cue to lift, and its `effect` whether one is its cue to
# fire. The same vocabulary serves both, so a condition that costs something at a
# particular moment and one that ends at a particular moment are written alike.
WHEN_THEY_ACT = "when they act"
ON_A_GM_TURN = "on a GM turn"
BEFORE_AN_ACTION_ROLL = "before an action roll"

# Narrower than WHEN_THEY_ACT, and announced only when the spotlight a PC just
# spent actually contained an attack. Cloaking Blast needs the distinction - a
# cloak survives a spotlight spent casting a shield or steadying an ally, and
# breaks on the one spent swinging - and nothing else in the loop could tell the
# two apart from inside a condition.
WHEN_THEY_ATTACK = "when they attack"


@dataclass(frozen=True)
class Condition:
    """One temporary condition sitting on one combatant.

    `end` is asked at every moment the loop announces and returns whether the
    condition is over. None means it lasts the rest of the fight, which is what
    "until the scene ends" comes to here.

    `effect` is for a condition that *does* something at an announced moment,
    rather than one whose effect is already asked for somewhere else. It takes
    the same `(holder, fight, moment)` as `end` and returns nothing, and it
    checks the moment itself for the same reason `end` does.

    Vulnerable doesn't use it - the one place that cares whether an attack has
    Advantage asks `FightState.is_vulnerable` directly. The Giant Scorpion's
    Poison is the first that does: it costs its holder a Stress on a d6 of 4 or
    lower before each action roll, which nothing else in the simulator was
    already asking about.

    `disadvantage_on` names the traits whose rolls this condition hobbles, in the
    lowercase spelling a character sheet writes them - `("agility",)`. Data
    rather than a callable, unlike its two neighbours, because the effect isn't
    something that *happens* at an announced moment: it is a standing fact about
    every roll of that trait, read where the roll is made. `FightState`
    answers for it, the way it already answers for Vulnerable.

    `source` is whoever applied it, when that matters. Most content only asks
    whether a condition is present, but some asks whose it is: the Jagged Knife
    Kneebreaker doubles damage against creatures **it** has Restrained, which is
    a different question from whether the target is held at all. Read through
    `FightState.condition_on` rather than `has_condition`.

    `found_by` is the trait and Difficulty of an action roll **somebody else**
    spends their spotlight on to end this - `("instinct", 14)` for the Sylvan
    Soldier's Blend In, which lifts when "a PC succeeds on an Instinct Roll (14)
    to find them". Data rather than a callable for `disadvantage_on`'s reason:
    what it describes is not something that happens at an announced moment but a
    standing fact about a roll somebody may choose to make, read where that
    choice is made (`combat/policy.py`).

    Distinct from `end`, which the *holder* is offered at each announced moment
    and which costs nobody a turn. This one costs a whole action roll, so a
    condition carrying it is one the other side has to spend something on. A
    condition with no `found_by` simply offers no such roll - the Shadow's
    Cloaked prints none, and correctly cannot be searched out.
    """

    name: str
    end: Callable[..., bool] | None = None
    effect: Callable | None = None

    # What to undo when this condition comes off, as `(holder, fight) -> None`.
    # Called by `FightState.clear_condition`, which is the one choke point every
    # removal passes through.
    #
    # **Distinct from `effect` next door, which cannot say it.** That one fires at
    # an *announced moment* and is asked on every one of them; this fires exactly
    # once, when the condition ends, whichever route ended it. Distinct from `end`
    # too, which only decides *whether* it is over.
    #
    # It exists for a condition whose effect is a number it wrote somewhere other
    # code reads - `DISTRACTED` moves an adversary's own Difficulty, so that every
    # reader of Difficulty is correct without knowing the condition exists. A
    # condition whose effect is read back off its name (Vulnerable, Chained,
    # Frenzied) needs nothing here, which is all of them but one.
    on_end: Callable | None = None
    disadvantage_on: tuple[str, ...] = ()
    source: object | None = None
    found_by: tuple[str, int] | None = None

    # Whether this condition stops its holder acting at all. Data rather than a
    # callable, for `disadvantage_on`'s reason: it isn't something that *happens*
    # at an announced moment but a standing fact about whether a spotlight can be
    # spent, read where that is decided (`combat/policy.py`).
    #
    # The activation is still spent and the Fear it cost is still gone - the GM
    # turn charges before an adversary is asked what it does, which is the same
    # weight the Green Ooze's `Slow` carries.
    prevents_action: bool = False

    # Separate from actions: Silenced can block an activation without blocking
    # Reaction features. This does not prevent making a required Reaction Roll.
    prevents_reaction: bool = False

    # Whether this condition stops its holder attacking with a weapon, while
    # leaving everything else they could do alone. Data rather than a callable, for
    # `prevents_action`'s reason: it is a standing fact about what a spotlight may
    # be spent on, read where that is decided (`combat/policy.py`).
    #
    # Deliberately narrower than `prevents_action` next door, and the Waxwork
    # Creation's *Splutch!* is why - a PC whose sword is stuck in a wax giant has
    # lost their swing and not their turn, so their domain cards still run. Ruled
    # by the user against both the wider reading (lose the turn) and the softer one
    # (swing at Disadvantage).
    prevents_weapon_attack: bool = False

    # Whether this condition puts its holder out of reach of being aimed at. Data
    # rather than a callable, for `prevents_action`'s reason: it isn't something
    # that *happens* at an announced moment but a standing fact about who an
    # attacker may choose, read where that choice is made (`combat/policy.py`).
    #
    # Deliberately separate from `prevents_action` next door, which is its exact
    # opposite number - one stops the holder acting, this stops anybody acting on
    # them - and a condition can carry either without the other. Sage's *Wild
    # Fortress* is the case that makes the pair worth having: its `SHELTERED`
    # prints both halves, and only the first is modelled, which stays a declared
    # gap on that card rather than being quietly closed here.
    untargetable: bool = False

    # Whether this condition stops its holder marking Armor Slots against damage.
    # Data rather than a callable, for the reason its three neighbours are: it
    # isn't something that *happens* at an announced moment but a standing fact
    # about what the damage pipeline may do, read where that is decided
    # (`PlayerCharacter.take_damage`, through `FightState.armor_is_denied`).
    #
    # Blade's *Frenzy* is the first and only user - "while Frenzied, you can't use
    # Armor Slots" is what the card pays for its +10 damage with. A **field rather
    # than a content hook**, because the answer belongs to the state the holder is
    # in rather than to a piece of content that has to be consulted; the same
    # argument that made `prevents_action` a field when Stunned arrived.
    #
    # It reaches the free slot and, through it, anything that marks *additional*
    # slots off the back of one - so Bone's Brace is correctly unusable while
    # Frenzied without knowing this exists.
    denies_armor: bool = False


def when_they_act(holder, fight, moment: str) -> bool:
    """Ends the next time the conditioned combatant takes the spotlight.

    The SRD's "until they next act". The loop announces the moment *after* the
    turn resolves, so a combatant is still conditioned for the action that shakes
    it off - which is the point of being knocked over.
    """
    return moment == WHEN_THEY_ACT


def when_they_attack(holder, fight, moment: str) -> bool:
    """Ends the next time the conditioned PC's spotlight contains an action roll.

    The SRD's "until you make an attack", which Cloaking Blast prints - and the
    name says what the card means rather than what the loop can see. **The loop
    cannot tell an attack roll from any other action roll**: `made_an_attack` on
    an `AttackResult` means "this action rolled", and Healing Hands, Invisibility
    and Zone of Protection all roll without attacking anybody. So a spotlight
    spent on one of those breaks the cloak too, which is declared as a gap where
    the content registers. It errs the conservative way - the cloak ends sooner
    than the page would have it, never later.

    It is still narrower than `when_they_act` next door, which fires on every
    spotlight including one spent entirely on free abilities.

    **Announced before a spotlight's outcome is spent**, which is what makes a
    cloak applied *by* that outcome survive the spotlight it was applied on. The
    order in `combat/fight.py` is: the move resolves, this moment is announced,
    and only then does `apply_on_roll` run - so Cloaking Blast, whose trigger is
    the roll having succeeded, always cloaks after the announcement rather than
    into it. Without that ordering a cloak raised off an attack spell would end on
    the very attack that raised it.
    """
    return moment == WHEN_THEY_ATTACK


def until_they_clear_hp(marked_when_applied: int):
    """Ends once the conditioned combatant has cleared any of the HP they had.

    The SRD's "until they clear at least 1 HP", which the Dire Wolf's Hobbling
    Strike uses. Unlike the other two enders this is *stateful* - "clear an HP"
    is measured against how much was marked when the condition landed - so it is
    a factory returning the predicate rather than a predicate itself.

    Reading it against the mark at application time rather than against any later
    change means a hit that marks *more* HP doesn't accidentally end it, and a
    heal that undoes any part of the damage does. Checked at whichever moments
    the loop announces, so it can outlast the heal by up to one of them; that is
    a granularity the condition machinery has everywhere, not something specific
    to this ender.
    """

    def ended(holder, fight, moment: str) -> bool:
        return holder.hp_marked < marked_when_applied

    return ended


def until_they_take_damage(hp_when_applied: int, armor_when_applied: int):
    """Ends once the conditioned combatant has taken a hit of any size.

    The SRD's "until they take damage", which the Kelpie's *Enchant* prints.
    Stateful for `until_they_clear_hp`'s reason and built the same way - the
    question is about a change since the condition landed, not about an absolute -
    so it is a factory returning the predicate.

    **Two tracks, because damage does not always mark a Hit Point.** A PC marks a
    free Armor Slot against most hits, and a hit entirely absorbed by armor is
    still damage taken; reading `hp_marked` alone would leave a PC enchanted
    through a blow their armor happened to swallow. Either track moving is the
    trigger, and a clean miss moves neither.

    **What it deliberately does not catch** is damage reduced all the way to
    nothing before either track is touched. That is rare, and erring this way
    keeps the condition on rather than lifting it for free, which is the reading
    that costs the party something.

    Checked at whichever moments the loop announces, so it can outlast the hit by
    up to one of them - the granularity every ender here has. `ON_A_GM_TURN` is
    the one that matters for a condition that stops its holder acting: a PC who
    cannot act is skipped rather than spotlighted, so `WHEN_THEY_ACT` never comes
    round for them, and the GM turn is what lifts it.
    """

    def ended(holder, fight, moment: str) -> bool:
        return (
            holder.hp_marked > hp_when_applied
            or getattr(holder, "armor_marked", 0) > armor_when_applied
        )

    return ended


def when_the_gm_pays(holder, fight, moment: str) -> bool:
    """Ends when the GM spends a Fear on their turn to clear it.

    The default for a condition the *party* puts on an adversary, and the
    simulator's long-standing stand-in for conditions it doesn't model in full:
    several of these are written to end exactly this way (Slumber says so
    outright), so draining the pool is close to what the condition costs the GM
    side, and it lands in a currency already tracked carefully.

    A GM who can't afford it doesn't clear it, which is the honest consequence -
    and the reason the old version of this rule, which charged the Fear at the
    moment the condition landed, understated conditions applied while the pool
    was empty.
    """
    if moment != ON_A_GM_TURN:
        return False
    return fight.spend_fear(1)


def stunned_by(source) -> Condition:
    """The temporary Stunned condition shared by Shimmer and Sunlight."""
    return Condition(
        name=STUNNED,
        end=when_the_gm_pays,
        source=source,
        prevents_action=True,
        prevents_reaction=True,
    )

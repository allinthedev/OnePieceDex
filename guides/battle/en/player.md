# Battle mode — player guide

Written to be posted on the server, one block at a time: every block between two lines fits in a single
Discord message. The figures in it (turn timer, heal uses, the +10% of a full set, health counted three
times, the 10 presets) are the default settings: if they are changed in the panel, change them here too.

---

## ⚔️ Battles — the short version

Challenge another player, build a deck of **characters**, arm them with **weapons** and **devil fruits**,
and fight turn by turn until one deck is down.

**1.** `/battle start` — challenge someone
**2.** `/battle add` — put your characters in
**3.** `/battle equip` — give each of them a weapon and a fruit *(or save them as a preset, once)*
**4.** Press **✔ Ready** — and fight

---

## 1 · Start a battle

```
/battle start opponent:@someone
```

A **Battle Plan** appears, showing both decks. That is all you need. The extras are all optional:

- `max_size` — how many characters each deck holds (4 by default, 10 at most).
- `wager` — berries you both put on the table. Winner takes all. They leave both wallets the moment the
  fight begins. Leave it out and you play for nothing but the win.
- `min_rarity` and `max_rarity` — the **rules** of the battle: which rarities may be played. Give one,
  both, or neither.

**Rarity rules.** A treasure's rarity is a number, and **the lower the number, the rarer the treasure**:
1 is the rarest there is. So `min_rarity` is the *rarest* treasure allowed and `max_rarity` the *most
common* one. `max_rarity:50` keeps the common treasures out; `min_rarity:50` keeps the rare ones out, for a
battle between modest decks; `min_rarity:20 max_rarity:100` allows only what sits in between.

- The rules cover **everything in a deck**: the characters, and the weapons and devil fruits they hold.
- They bind **both players**, the one who set them included, and cannot be changed once the plan is posted.
- They are written on the Battle Plan: pressing **✔ Ready** is agreeing to them.
- `/battle add` and `/battle equip` only list what the rules allow, and refuse the rest with its rarity.

You can only be in one battle at a time. **✖ Cancel** closes the plan, and so does `/battle leave`.
Invited to a battle you do not want? Press Cancel, or just start your own: that turns the invitation down.

---

## 2 · Build your deck

```
/battle add
/battle remove
```

**Only characters fight.** A sword or a devil fruit does not fight on its own: it is equipment, and that
is the next step. Ships and crews sit battles out for now, and so do treasures retired from the dex.

---

## 3 · Arm your characters

```
/battle equip item:<weapon or fruit> character:<someone in your deck>
/battle unequip item:<weapon or fruit>
```

Each character holds **one weapon** and **one devil fruit**. An item adds its own attack and health to
whoever holds it — but how much of it depends on **who** that is:

- **Their own item** — Zoro with Wado Ichimonji, Luffy with the Gomu Gomu: **200%** of its stats.
- **A kind they master** — a swordsman with somebody else's blade: **110 to 150%**.
- **Anything else** — **50%**.
- **Something they cannot use** — Luffy with a sword, Sanji with any weapon at all: even less.
- **Something that works against them** — shown as a **negative** percent with a ⚠️: that share of the item's
  stats is **taken away** from them. `/battle info character:` lists what weakens a character.

Hand a character both a weapon and a fruit and they get **+10%** on top of everything, unless one of the two
weakens them.

**Special items hit harder.** A weapon or a devil fruit wearing a special that gives a bonus in battle —
✨ Shiny all year, or the special of the current season, like ❄️ Christmas 2026 — gets **25%** of that bonus
in its own stats, and passes it on at the percent it is held at. With a special worth +1000, the item counts
**+250** more: **+500** for its rightful owner (200%), **+125** for somebody who merely carries it (50%). It
comes on top of the character's own special.

The Battle Plan shows what everybody holds, and at what percent. Putting items back in the hands of their
rightful owners is where battles are won.

---

## Presets — save a character with their gear

Tired of arming the same characters before every battle? Save them once:

```
/battle preset save name:<a name> character:<a character> weapon:<optional> fruit:<optional>
/battle preset list
/battle preset delete name:<a name>
```

Then, in any Battle Plan, one command puts the character in **and** hands them their items:

```
/battle add preset:<a name>
```

- You can keep **10** presets. Saving under a name you already use replaces that preset.
- `/battle add` takes a character **or** a preset, never both.
- A preset remembers *which cards*, not their stats: it always fights with what the cards are worth today.
- It follows the same rules as adding and equipping by hand. If an item is already held by another
  character of your deck, the character still goes in and you are told what was left out.
- The same goes for a battle with **rarity rules**: if the character is allowed but its weapon or its
  fruit is not, the character goes in with what is allowed, and you are told which item was left out and
  why. If the character itself is outside the rules, nothing is added.
- Traded a card away? The preset is not deleted: `/battle preset list` marks it ⚠️ **broken** and says
  why. Save it again under the same name to repair it.
- Your presets are yours alone, and they stay from one battle to the next.

---

## 4 · Fight

Once both players press **✔ Ready**, the battle starts. The challenger plays first, then you take turns.
Your first character still standing faces theirs.

In a battle everybody has **three times** the health written on their card, what they hold included:
a fight is an exchange of blows, not a single one.

On your turn — you have 60 seconds, after which you simply attack:

- ⚔ **Attack** — a plain hit.
- 🎲 **Crit Gamble** — a coin flip: double damage, or half.
- ❤ **Heal** — gives back 25 to 45% of your character's health. Twice per character.
- **Capacity** — your character's own special move, under its own name. Once per character.
- 🎒 **Item** — use something you bought in the 🛒 **Shop**.
- **Forfeit** — give up. Your opponent takes the win. This one works at any time, your turn or not.

Any hit can be dodged, now and then. When a character falls, the next one steps in. The last deck
standing wins.

Lost the message, or stuck waiting? `/battle leave` gets you out from anywhere: it cancels a battle that
has not started, and forfeits one that has.

---

## What changes the damage

- **Rarity** — a rarer character hits a little harder against a more common one. Never by more than 10%.
- **Who is fighting whom** — rivals hit each other harder, crewmates hold back. Akainu against Ace hurts.
  Hancock can hardly bring herself to strike Luffy.
- **What they hold** — equipment changes what hurts you. Whoever holds the Gomu Gomu shrugs off lightning
  and blunt weapons. Fire loses to magma.
- **What an item does by itself** — whoever holds the Phoenix recovers a part of the damage of every hit they
  take, and Marco recovers twice as much. Each hit of whoever holds the Yami Yami may **suppress** the
  opponent: their devil fruit is shut off for a couple of turns, its stats included. The price is that the
  Yami Yami makes its holder take more damage.
- **The special on the card** — some specials add attack and health in battle: a ✨ Shiny character is worth
  far more than a plain one. The special of what it holds counts too, for a smaller share.
- **The season** — while a battle season runs, it adds bonuses and matchups of its own. See below.

---

## Know your characters

```
/battle info character:<a character>
```

Any character of the dex, yours or not. It tells you what that character gets in a battle:

- its **rarity band**, and what it does to its hits;
- its **attack and health**, and the health it really enters a fight with;
- what its **Capacity** does;
- the **items that are its own**, the kinds it masters, and what it cannot really use, each with its percent;
- what its equipment makes it **shrug off**, and what its items do by themselves;
- its **matchups**: who it hits harder, who it holds back against, who has the edge on it;
- what a **special** adds to a card of that character, and to an item it holds;
- and whatever the **current season** changes for it.

Only you see the answer.

---

## Seasons

From time to time a **battle season** runs, with rules of its own for as long as it lasts:

- a bonus for the cards of a **special**, on top of the one they have all year (weapons and devil fruits of
  that special get their 25% share of it);
- a bonus for everything in a **group**: every character of a crew or a faction, and every weapon or devil
  fruit of a kind;
- **matchups**: one character or group hitting another harder, or holding back.

All of it comes **on top of** the usual rules, never instead of them.

A boosted **item** passes its bonus on to whoever holds it. The bonus is added to the item's own stats, so
you get it at the percent you hold the item at: with +100 on the katanas, Zoro gets **+200** out of his own
blade (200%), and somebody who merely carries one gets **+50** (50%). One more reason to put items back in
the right hands.

```
/battle info
```

With no character, `/battle info` shows the season running now: its dates, its story page by page, and on
the last pages what it changes, in plain words, and what its best players win. When no season is running it says so, and reminds you of the
rules that always apply.

A battle belongs to the season running when the fight **begins** (both players ready), and keeps it to the
end: a season that closes in the middle of your fight changes nothing for that fight. The board shows the
season under the decks.

Characters who are **in synergy** this season carry a 🤝 line in the deck as soon as they are in it together.
The bonus itself is added when the fight begins: until then, the health shown in the plan is without it.

---

## Rewards and ranking

- **The wager** — the winner takes both stakes.
- **Berries** — your first wins of the day pay a flat reward. After that, the stronger the deck you beat,
  the more you earn. Beating the same player again and again only pays once a day.

```
/battle leaderboard
/battle leaderboard scope:All time
/battle leaderboard scope:<a season>
```

The top 10, with everybody's wins and losses. While a season runs you get the **season's** ranking: the
battles finished between its two dates. When a season has rewards, they are given on their own a few minutes
after it ends, to the top of that ranking. Blacklisted players are not ranked. `scope:All time` shows the
ranking since the beginning, and is what you get anyway when no season is running. The seasons that are over
stay in the list of `scope`, so their final ranking can be read again.

### Wapocoins

```
/battle coins
```

A season can also pay **Wapocoins**, the coins King Wapol strikes in his own metal. The rewards of a season are the
only way to win some: they cannot be given, traded or claimed daily, and what you hold stays yours from one
season to the next. `/battle coins` tells what you hold and where it came from.

They buy the items priced in them:

```
/merchant global shop
/merchant global buy
```

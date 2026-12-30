# Christmas event — player guide

Written to be posted on the server. The staff guides sit beside it: [admin-panel.md](admin-panel.md)
and [admin-discord.md](admin-discord.md), with French copies in [../fr/](../fr/).

---

## Snowflakes ❄️

Snowflakes are the currency of the Christmas event. They buy boosts for the whole server, they can
fill a Secret Santa parcel, and they can be given to your crew.

**Where they come from**

- **`/daily`** — your usual daily berries now come with snowflakes on top, for as long as the event
  runs. Nothing to do differently.
- **The Christmas pass** — most of them. Its quests hand out about 2,100 snowflakes if you only do
  what each step requires, and close to 6,800 if you do everything, every day.

**Where to check**

```
/shop balance
```

What you hold.

```
/money give user:<@someone> amount:500 event_pass:Christmas 2026
```

Gives some of your snowflakes to another player. Leave `event_pass` out and the same command gives berries, the way it
always has. Whoever you send them to has to accept money from you — the same setting that guards
berries guards these.

---

## The Christmas pass

```
/pass view
```

Six steps, close to a hundred and twenty quests, from December 1st to the 26th. The first step is a tour of
the commands. The second opens when that tour is done, the third on the 5th once the second is
finished. The last three open on a date, once you have finished enough quests: the 12th (20
quests), the 18th (34) and the 23rd (48).

- Only the **mandatory** quests count towards finishing a tier. The others are extra.
- Some quests are **hidden**: you only ever see them once you have completed them. They never block
  a tier.
- Rewards can be claimed until **January 5th**, ten days after the event ends.
- The last step lets you **choose** your reward among three. Pick it on `/pass view`.
- Some battle quests ask **how** you win: with a given character or a whole team from one group, with a
  small deck, without healing, against several different players. When one names a rarity, remember the
  scale runs backwards: the **lower** the number, the **rarer** the treasure. "T20 or rarer" is rarity 20
  and below, "T100 or more common" is rarity 100 and above, and it has to hold for your whole team.

Finish every tier and the pass hands over its final reward.

---

## The advent calendar

```
/advent view
```

The grid, and which doors you have opened.

```
/advent open
```

One door a day. A day runs to **midnight UTC**, so everyone's day turns over at the same moment.

```
/advent catchup day:7
```

Missed a day? You can buy that door open, in **berries**. It is the only way to catch up.

Two things worth knowing:

- Opening doors several days in a row earns **streak rewards**, on top of what the doors give.
- A door can also fire a **surprise**. It never replaces what the door gives, it is added to it.

For the pass: a door bought open counts towards the door quests like any other. One quest is the
exception, **Every Door on Its Day**, which asks for twenty doors opened on the very day they were
meant to be.

---

## Secret Santa

You are given someone to make a present for, and someone else is making one for you. Nobody knows
who their Santa is until the parcels are opened.

**1. Sign up**

```
/santa join
```

**2. Say what you would like**

```
/santa wish slot:1 treasure:<a treasure>
/santa wishlist
```

Three slots. You cannot ask for anything **rarer than T10** — the list refuses it.

**3. Find out who you are giving to**

```
/santa target
```

Their wishlist. Keep it to yourself.

**4. Fill your parcel**, either way:

```
/santa gift card:<one of your cards>
```

You give a card of your own. **It is your choice** — it does not have to be one from their list.

```
/santa pay treasure:<a treasure>
```

Or you pay in snowflakes and name the treasure to wrap.

**5. Open yours**

```
/santa open
```

From Christmas Day. Every card in a parcel comes out with the Christmas special on it.

**Nobody is punished for not giving.** If a parcel has not been filled by the end of the wrapping
window, it gets filled anyway. You will never know which is which, and neither will anyone else.

---

## The crew sleigh

```
/giftbox view
```

How full it is, how much you have put in, and when the next wave goes out.

```
/giftbox give card:<one of your cards>
```

Put a card in. **It is consumed** — it leaves your collection for good.

```
/giftbox top
```

Which crews have given the most.

The points go to **your crew**, in the crew war. The rarer the card, the more it is worth: the
point of it is to reward being generous, not being busy. There is a limit to how many you can give
per day, and it resets at midnight UTC.

**On the 26th**, everything still in the sleigh is spawned back out, a card at a time, in several
waves spread over the day so every timezone gets a shot. Those spawns are for **everyone**, whether
or not you put anything in.

---

## The Christmas shop

It takes snowflakes and nothing else, and sells three things: boosts, Christmas cards and random
packs.

Boosts apply to the **main server**, whatever server you buy them from.

```
/merchant global shop shop:Christmas shop
/merchant global buy shop:Christmas shop
```

Four boosts:

| | |
|---|---|
| 🌨️ **Blizzard** | rarer treasures across the server, for an hour |
| 🎄 **Christmas spirit** | the Christmas special turns up more often, for an hour |
| 🎁 **Gift rain** | five treasures spawn one after another |
| 💰 **Full purse** | catches pay more berries, for an hour |

```
/shop boosts
```

What is running right now, and until when.

Two rules:

- Buying a boost of a kind that is **already running** does not start a second one — it **adds its
  time** to the one in progress.
- Boosts of **different** kinds all run at the same time.

**Christmas cards** are treasures of the season wearing the Christmas special, sold in the same
shop: from 60 snowflakes for the commonest to 2,500 for the one fruit in short supply, of which
there are ten for the whole server. Most are limited to a few per player, the rarest to one. The
shop stays open until January 5th, so snowflakes won on the last day can still be spent.

**Random packs** give **one** treasure drawn at random in a range of rarity, and that treasure
**always** wears the Christmas special. You do not choose it, which is why a pack costs less than
the cards of its range. A lower rarity number is a rarer treasure:

| | Rarity | Snowflakes | Per player |
|---|---|---|---|
| 🧦 **Stocking pack** | 200 and above, the commonest | 40 | 10 |
| 🛷 **Sleigh pack** | 75 to 199 | 70 | 10 |
| 🦌 **Reindeer pack** | 35 to 74 | 200 | 5 |
| ⭐ **Star pack** | 2 to 34, the rarest | 600 | 3 |

Inside a range, the commoner treasures come out more often, as they do when they spawn. The card
is yours to keep or trade, with attack and health bonuses rolled like those of a catch, and the
answer to your purchase names what you got. The treasures at rarity 1 are in no pack.

---

## The Winter War, the posters and the stones

```
/crew war
```

**The Winter War** runs from December 12th to the 19th, 19:00 UTC. Whatever you catch, craft, trade
or win scores for the crew you are in, and so do the day's advent door, a vote, an achievement, your
Secret Santa parcel, an augment, a sale at the auction house and a battle won with at least 5,000
berries staked. Players are paid by the points they brought, crews by the place they finish, and you
need a crew for any of it to count. The war also pays snowflakes:
`/crew rewards` shows how many on each rung.

**Wanted posters** go up seven times over the month. Each names one treasure: the first player to
catch it takes the berries, from 50,000 on the first poster to 500,000 on the last.

```
/hunt
```

**The Stones of Drum** is a hunt, from December 5th to the 26th: four stones, each asking for a set
of treasures. Two take the cards for good, two only ask to be shown them. When cards are taken and
you own several copies, you choose which ones go.

---

## Christmas frames

Treasures caught during the event can come with a Christmas frame. Some characters have **several
different frames** for the same day — which one you get is drawn at random when it spawns. Worth
collecting more than one.

---

## Quick reference

| Command | |
|---|---|
| `/pass view` | the Christmas pass and its quests |
| `/daily` | berries **and** snowflakes |
| `/shop balance` | how many snowflakes you hold |
| `/money give … event_pass:` | give snowflakes to another player |
| `/shop boosts` | what is boosted right now |
| `/advent view` · `open` · `catchup` | the calendar |
| `/santa join` · `wish` · `wishlist` · `target` · `gift` · `pay` · `open` | Secret Santa |
| `/giftbox view` · `give` · `top` | the crew sleigh |
| `/merchant global shop` · `buy` | the Christmas shop: boosts, Christmas cards and random packs |
| `/crew war` | the Winter War |
| `/hunt` | the Stones of Drum |

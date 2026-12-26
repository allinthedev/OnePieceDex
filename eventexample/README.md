# Event pass examples

Each JSON file here describes a whole event pass (its tiers, quests and rewards) that the
`load_event_pass` command builds in one go, instead of clicking it together in the admin.

- `birthday_voyage.json`: the first anniversary event, October 9 to 18, 2026.
- `halloween_2026.json`: four weekly Thriller Bark tiers, October 1 to 31, 2026. The Halloween 2026
  special has a rarity of 0: raise it for the event, or no "catch a Halloween treasure" quest can be
  finished.
- `christmas_2026.json`: six steps and close to a hundred and twenty quests from December 1 to 26, 2026, claims
  open until January 5, and the pass that carries the **Snowflakes** the Secret Santa, the advent
  calendar, the sleigh and the Christmas shop all run on. The first step is a tour of the commands;
  the others use nearly every quest type there is (the calendar, the Secret Santa, the sleigh, crews
  and their war, hunts, wanted posters, battles and what a battle quest can ask of them, chains, a
  crew-wide counter, a drawn target, a reward to choose). What those quests lean on is created by
  `scripts/setup_christmas_2026.py`: the shop, the calendar, the war, the posters and the hunt. The
  Christmas 2026 special needs a rarity above 0 for the event, or no "catch a Christmas treasure"
  quest can be finished.
- `new_year_2027.json`: three steps and 25 quests from December 30, 19:00 UTC, to January 2, 9:00 UTC, claims
  open until January 9. The countdown quest only runs during the hour before midnight in Paris. The New Year 2027
  special has to exist before the file is loaded, with a rarity above 0.
- `awakened_fruit_craft.json` + its two `.sql` scripts: not a pass, the Awakened Fruit recipes of the
  collectors, see the last section.

## Loading an event

The admin panel container doesn't have this folder, so the file is copied into it first. From the
folder of the bot (where `docker-compose.yml` is), once the code is deployed:

```bash
# 1. copy the file into the admin panel container
docker compose cp eventexample/birthday_voyage.json admin-panel:/tmp/birthday_voyage.json

# 2. check it: every treasure, special, pack and craft type must exist, nothing is saved
docker compose exec admin-panel python3 -m django load_event_pass /tmp/birthday_voyage.json --dry-run

# 3. load it for real
docker compose exec admin-panel python3 -m django load_event_pass /tmp/birthday_voyage.json
```

On Linux, steps 1 and 3 can be one command:
`docker compose exec -T admin-panel python3 -m django load_event_pass - < eventexample/birthday_voyage.json`

The pass is created as a **draft**: only staff see it in `/pass view`, and nothing progresses. Check
it in Discord and in the admin (Event passes), then publish it by setting its status to **Active**.

## Fixing it before launch

Edit the file and load it again (steps 1 to 3): the draft is updated in place, nothing is duplicated.

- If anything in the file is wrong (a misspelled treasure, a setting a quest type doesn't use...),
  every mistake is listed at once and **nothing** is saved.
- Only a draft can be reloaded. Once the pass is active, players may be on it: change it in the
  admin, or move it back to draft first.
- Quests or tiers removed from the file are not deleted from the pass: delete them in the admin.

For Christmas 2026 specifically, before it goes Active:

- The **Christmas 2026** special needs its artwork and a rarity above 0, and the same special has to
  be picked in the Secret Santa, the advent calendar, the sleigh and the shop in the admin.
- The pass is at `position: 0`, so it is the one `/pass view` opens in December. Raise it if another
  event should win.
- Only one pass at a time should carry a currency, or `/shop balance` has to ask which one: delete or clear
  the currency of any test pass left over.
- `/advent catchup` does **not** count towards the `advent open` quests, which is why the last tier
  asks for 20 doors and not 25.

For the Birthday Voyage specifically:

- `"token": "venustoken"` is a placeholder: put the name of the real Birthday token and reload.
- "The Last Present" counts any Craft for now: once the token frame collector exists, add
  `"collector": "<its name>"` to that quest and reload, or set it in the admin.

## File format

Everything is matched **by name**: treasures by their name in the Treasures section, specials,
packs (`"Gold Pack"` is enough for "Gold Pack 🥇"), craft types (`"Elemental"`, `"Tier 1"`,
`"Craft"`), collectors, merchant items and groups. Dates always carry a timezone, and the bot runs
in UTC: `"2026-10-09T00:01:00Z"`.

### The pass

| Key | Meaning |
| --- | --- |
| `name` | Name of the pass, how it is found again when reloading |
| `emoji`, `description`, `colour` | Look of the pass (`"#FDDF28"`) |
| `starts_at`, `ends_at`, `claim_until` | Dates. `claim_until` is optional |
| `token` | The treasure given by `"tokens"` in the rewards |
| `currency_name`, `currency_emoji` | The pass's own currency, like `"Snowflakes"` and `"❄️"`. Left out, the pass has no currency and its event shop cannot open |
| `daily_currency` | How much of that currency `/daily` hands out on top of the berries while the pass is live |
| `card_special` | The special put on every card given as a reward (`"Birthday"`) |
| `final_reward`, `final_message` | Given once every tier is finished |
| `position` | Which pass `/pass view` opens when no pass is named: the lowest position among those running. An event that is over never hides one that is running, whatever its position |
| `main_server_id`, `main_server_only`, `notes` | Optional, as in the admin |
| `access`, `access_logic`, `access_message` | Who is allowed on the pass, see below. Leave them out and it is open to everyone |
| `tiers` | The tiers, in order |

### A tier

| Key | Meaning |
| --- | --- |
| `name`, `emoji`, `description`, `locked_message` | As in the admin |
| `reward` | Given when the tier is finished: every mandatory quest completed |
| `requirements` | What opens it: `"finish_previous"`, `{"date": "…"}`, `{"quests_count": 12}`, `{"berries": 5000}`, `{"own": {"count": 10, "ball": "…"}}`, `{"quests": ["Quest name", …]}`, `"previous_tier"` |
| `unlock_logic` | `"all"` (default) or `"any"` of the requirements |
| `quests` | The quests, in order |

### A quest

| Key | Meaning |
| --- | --- |
| `name`, `emoji`, `description` | An empty description shows the goal generated from the settings |
| `type` — Treasures | `catch`, `obtain`, `own_treasures`, `favorite`, `own_favorites`, `complete_group`, `completion` |
| `type` — Commands and playing | `command`, `activity`, `playtime`, `vote` |
| `type` — Players | `trade`, `trade_treasures`, `trade_partners`, `give_treasures`, `give_partners`, `friend` |
| `type` — Berries | `give_currency`, `receive_currency`, `catch_currency`, `spend_currency`, `own_currency`, `currency_streak`, `leaderboard_rank` |
| `type` — Shops and crafting | `craft`, `pack_buy`, `pack_streak`, `pack_weekly`, `merchant_buy`, `event_shop_buy`, `shop_buy`, `sell`, `collectible_buy`, `augment` |
| `type` — Auction house | `auction_create`, `auction_bid`, `auction_won`, `auction_sold` |
| `type` — Fighting | `battle_win`, `battle_played`, `battle_opponents`, `battle_capacity`, `boss_played`, `boss_win` |
| `type` — Grand Line Royale | `royale_played`, `royale_win`, `royale_kill`, `royale_chest`, `royale_bounty` |
| `type` — Christmas | `advent_open`, `advent_complete`, `santa_join`, `santa_wish`, `santa_gift`, `santa_open`, `sleigh_give`, `sleigh_full` |
| `type` — Crews, hunts and posters | `crew_join`, `in_crew`, `crew_points`, `crew_rank`, `crew_war_win`, `hunt_stone`, `hunt_complete`, `bounty_claim` |
| `type` — Achievements | `achievement_unlock` |
| `goal`, `measure` | How much is needed (default 1). `"measure": "amount"` adds an amount up instead of counting: berries for most types, war points for `crew_points`, damage for the boss ones, the event's own currency for `event_shop_buy`. A `complete_group` quest naming a group ignores the goal and uses the size of the group |
| `mandatory`, `hidden` | Needed to finish the tier / secret until completed |
| `after`, `after_logic` | The quests of the same pass this one opens after, by name, and `"all"` (default) or `"any"` of them |
| `shared_with_crew` | `true` puts the counter on the crew instead of the player |
| `draw_treasure` | `true` draws one treasure out of the quest's own filters for each player |
| `reset` | `"none"` (default), `"daily"` or `"weekly"` |
| `claim_required`, `announce`, `completion_message` | As in the admin |
| `starts_at`, `ends_at`, `enabled`, `notes` | Optional |
| filters | `ball`, `special`, `any_special`, `group`, `min_rarity`, `max_rarity`, `min_attack_bonus`, `min_health_bonus`, `hex_contains`, `max_catch_seconds`, `main_server_only`, `partner` (Discord ID), `min_currency`, `must_receive_treasure`, `in_one_trade`, `command` (`"pack shop"`), `item` (pack), `merchant_item`, `collector`, `craft_type`, `with_friend`, `only_if_it_worked`, `on_time` (advent), `for_crew` (hunts), `in_crew_war` (royale), `place` (a ranking, or a royale finish), `min_rounds` (royale), `max_lost`, `min_deck_size`, `max_deck_size`, `rarer_opponent`, `max_heals`, `max_items`, `in_season`, `season`, `season_boosted` (battles, see **Battle quests** below), `unit` (`"days"`, `"months"`, `"years"`), `category` (an achievement category). Only the ones the type uses are accepted |
| `reward` | See **A reward** below |

Rarity is the value of the treasure, lower is rarer: `"max_rarity": 60` means T60 or rarer.

### A reward

`{"cards": ["Alvida"], "tokens": 2, "berries": 800}` gives all three at once, which is the default. A reward can
instead let the player pick, or draw for them:

| Key | Meaning |
| --- | --- |
| `cards`, `tokens`, `berries` | Named treasures, pass tokens, and berries |
| `currency` | The pass's own currency, so `"currency": 25` is 25 Snowflakes. Needs `currency_name` on the pass |
| `pool` | A treasure taken from everything matching it, instead of a named one. One object, or a list of them |
| `mode` | `"all"` (default, give everything), `"choice"` (the player picks) or `"random"` (drawn for them) |
| `pick` | How many are picked or drawn, default 1 |
| `offer` | How many options a choice shows when there are more. 0 offers them all, up to the 25 Discord allows |

A pool is `{"group": "Straw Hats", "regime": "…", "economy": "…", "min_rarity": 20, "max_rarity": 60, "exclude":
["Monkey D. Luffy"], "quantity": 1}` — every enabled treasure matching all of the filters given, minus the
exclusions. Rarity works as everywhere else: lower is rarer, so `"min_rarity": 20` drops everything rarer than T20.

```json
"reward": {"mode": "choice", "pick": 1, "pool": {"group": "Straw Hats", "exclude": ["Monkey D. Luffy"]}}
```

`cards` works with the three modes too, so a hand-picked list is enough for "pick one of these three" — a pool is
only needed when the list would be long or is better described by a filter. **Berries and the pass currency are never part of a
pick or a draw**: they are always given, and only the treasures are picked or drawn, so `{"mode": "random", "pick": 2,
"cards": [...], "berries": 500}` hands over the 500 berries and two of the cards.

A choice is not given right away: it is set aside for the player, who picks it from a menu on `/pass view` whenever
they want. Nothing is lost if they close the pass first, and it can never be picked twice. A draw avoids repeats
while the pool is big enough, and only repeats when it is smaller than `pick`.

### The treasure filters, and the "Frame" special

`own_treasures` also takes `craft_type`: a collector card is a treasure wearing that craft's own special, so
`{"type": "own_treasures", "goal": 3, "craft_type": "Tier 2"}` is "own three Tier 2 collector cards".

`"special": "Frame"` does not look for a special no treasure wears: like everywhere else in the bot, it picks out
the **framed** treasures, whatever special they carry. So `{"type": "catch", "special": "Frame"}` is "catch a
framed treasure" and `{"type": "own_treasures", "goal": 5, "special": "Frame"}` is "own five of them".

### Battle quests

`battle_win`, `battle_played`, `battle_opponents` (different players beaten, each counted once) and
`battle_capacity` (Capacities used, added up over the battles played) take the same settings. They combine: a
quest setting several only counts a battle that meets them all.

| Key | Only counts a battle… |
| --- | --- |
| `ball` | fought with this character in the deck |
| `group` | fought with a team made up **entirely** of this group |
| `min_rarity` | where every character's rarity is at or above the figure: `100` is "T100 or more common" |
| `max_rarity` | where every character's rarity is at or below the figure: `20` is "T20 or rarer" |
| `min_deck_size`, `max_deck_size` | fought with at least / at most this many characters |
| `rarer_opponent` | `true`: against a deck rarer than the player's own, comparing the **average** rarity of the two decks |
| `max_lost` | where the player lost at most this many treasures (`0` is a flawless fight) |
| `max_heals`, `max_items` | where the player healed, or used an item of the battle shop, at most this many times (`0` is "without") |
| `min_currency` | with at least this many berries staked by each player |
| `in_season` | `true`: fought while a battle season was running |
| `season` | fought in this one battle season, by the ID shown in the panel |
| `season_boosted` | `true`: one of the player's characters was touched by a modifier of the season |

```json
{ "name": "The Whole Crew Fights", "type": "battle_win", "goal": 2, "group": "Straw Hats" },
{ "name": "Three Against the Storm", "type": "battle_win", "max_deck_size": 3, "max_heals": 0, "max_items": 0 }
```

On a battle quest `ball` is met by one character of the deck, while `group` and the two rarity bounds have to
hold for **every** character of it; an empty deck never meets them. Rarity runs backwards, as everywhere: a
lower number is rarer, so `min_rarity` keeps the rare cards out and `max_rarity` asks for rare cards only. The
generated goal says so each time, and a description written by hand should as well. `--dry-run` refuses a
value of the wrong kind, bounds the wrong way round and a `season` that does not exist.

### Chains, crews and drawn targets

Three settings change *who the counter belongs to* and *when a quest opens*, whatever its type.

**`after` builds a chain.** A quest naming other quests of the same pass is shown locked, says what it waits
for, and does not progress until they are done — exactly like a quest in a locked tier. The names may belong to
any tier, including a later one, because the chains are linked once the whole file is read. A quest waiting on
itself, or a loop of quests waiting on each other, is refused rather than loaded.

```json
{ "name": "The First Door", "type": "command", "command": "advent view" },
{ "name": "Now Open It", "type": "advent_open", "after": ["The First Door"] },
{ "name": "Twenty Doors", "type": "advent_open", "goal": 20, "after": ["Now Open It"] }
```

A chained quest that is also `mandatory` is still needed to finish its tier: the chain only decides the order
they are done in, not whether they count.

**`shared_with_crew` hands the counter to the crew.** Every member's deeds add to one total, and it completes
for all of them:

```json
{ "name": "A Thousand Between Us", "type": "catch", "goal": 1000, "shared_with_crew": true }
```

The crew's row is the truth and each member's own progress mirrors it, so claiming, daily resets and tier
completion work exactly as they do for a quest nobody shares. A member sees the total move when they next do
something, or when they open the pass. A player **with no crew cannot move it and cannot finish it**, so a
crew-wide quest should be optional, or the pass should also hold a `crew_join` quest. It is refused on the
types that read what a player owns, holds or ranks at: those are theirs alone and cannot be added up.

**`draw_treasure` gives every player a different target.** Instead of accepting any treasure matching the
filters, one of them is drawn for each player and the quest asks for that one:

```json
{ "name": "Your Mark", "type": "catch", "group": "Logia", "max_rarity": 90, "draw_treasure": true }
```

The filters are the pool, so a group or a rarity range is required — drawing out of the whole dex hands people
a target nobody could reasonably catch. The draw is flat, not weighted by rarity, or almost everybody would get
the commonest treasure in the pool. It happens the first time the player opens the pass, it is kept on their
progress row, and it never changes: nobody can reroll a target they do not like by waiting. The pass shows them
which treasure is theirs. Only `catch`, `obtain` and `own_treasures` can draw.

### Quests that read a state

`own_treasures`, `own_favorites`, `own_currency`, `complete_group`, `completion`, `playtime`, `in_crew`,
`crew_rank` and `leaderboard_rank` do not count an action: they look at what the player has, holds, has completed
or ranks at. They are re-read whenever something happens that could have changed the answer, and always when the
player runs `/pass view`. They keep the best figure ever reached, so a quest about holding berries is not undone
by spending them, and one about a ranking is not lost to somebody overtaking them an hour later.

`playtime` is counted from the player's first catch, which is recorded by the achievements package: without it,
nobody has a first catch and the quest never moves.

### Quests that count people

`trade_partners`, `give_partners` and `battle_opponents` count **different players**, each one only once however
many times they do it together, which is the one shape of quest two friends cannot farm between them. The
Discord IDs already counted are kept on the player's progress row.

### Grand Line Royale and crew wars

A deed in a crew war raid arrives as its own event, so `"in_crew_war": true` asks for the raid and leaving it out
asks for an ordinary match. The two are never mixed. All of the royale types need the royale bridge to be
reporting matches (see `KOTS-BRIDGE.md`); nothing breaks without it, the quests simply never move.

### Who can take part

A pass with no `access` is open to everyone. With some, only the players meeting them can enter:

```json
"access": [{"max_treasures": 200}, {"role": 1234567890, "role_name": "Rookie"}],
"access_logic": "any",
"access_message": "This event is for new pirates: come back under 200 treasures, or ask for the Rookie role."
```

| Condition | Meaning |
| --- | --- |
| `{"max_treasures": 200}` / `{"min_treasures": 10}` | How many treasures the player owns |
| `{"max_berries": 5000}` / `{"min_berries": 5000}` | How many berries they have |
| `{"role": 1234567890, "role_name": "Rookie"}` | A Discord role. `role_name` only names it in the message players read |

`access_logic` is `"all"` (default, every condition) or `"any"` (one is enough).

A player is checked when they open the pass with `/pass view`, which is the only place their Discord roles can be
read, and that answer is what the quests use afterwards. Someone who stops meeting the conditions — a beginner who
grows past the treasure limit, a player who loses the role — **keeps the quests they can only do once**, so a pass
started can always be finished, but the quests that come back every day or week stop for them. That is what keeps a
beginners' pass from being farmed forever.

### Which pass opens by default

`/pass view` with no argument picks, in this order:

1. the running pass with the lowest `position` — started, not over, published;
2. failing that, a pass that is over but whose claim window (`claim_until`) is still open, so players who finished
   it can still collect;
3. for staff only, a draft, so an event can be read through before it is published.

So `position` is the knob: give the event you want players to land on the lowest number. Two passes can run side by
side — players reach the other one by naming it, `/pass view event_pass:...`.

### Frames as rewards

A reward's `frame_key` names the frame its treasures are given with. A frame can be pointed at **by its name**
("Haki Aura", case and spaces do not matter) or by the key it is stored under ("09-20-2026", "09-20-2026:3" for
the frame of one special). Naming it is the easy way: the name does not change when the event moves.

```json
"reward": { "cards": ["Perona"], "frame_key": "Haki Aura" }
```

The key applies to every treasure of that reward, the ones drawn from a pool included, and a name that no
treasure carries is reported by `--dry-run` instead of quietly giving a plain card.

**Leaving `frame_key` out is not the same as asking for a plain card.** Any new treasure with no frame on it
rolls the frame running that day, exactly like a catch does — a reward claimed while a frame covers the treasure
comes out framed. Write `"frame_key": "none"` for a card that must stay plain whatever is running:

```json
"reward": { "cards": ["Perona"], "frame_key": "none" }
```

A frame with **no date** never drops on a catch — it only exists to be given on purpose, as a pass reward or with
an admin spawn. Create one in the Frames admin by ticking "No date" and giving it a name.

From Discord, `/frames active` lists what is running today, `/frames named` the dateless ones, and
`/frames of <treasure>` everything one treasure has.

## Collector crafts

`awakened_fruit_craft.json` is a different kind of dump: the **Awakened Fruit** recipes of 114
collectors, one line each, so they can be reviewed before anything is written. Every recipe asks for
copies of the collector's own treasure:

```json
{ "collector": "Yami Yami (Dark Dark)", "treasure": "Yami Yami no Mi (Dark Dark)", "amount": 14, "tier_1": 22 }
```

`collector` is the collector the tier is attached to and `treasure` the card the recipe asks for —
they are spelled differently for a few of them, so both are written down. `listed_as` appears when
the source list wrote a name that needed correcting, and `tier_1` is that collector's existing
Tier 1 amount, kept for comparison only. The header holds the settings shared by all of them: the
tier (`id` 5, `Awakened Fruit`), whether the claimed card is tradeable (**no**), and whether the
copies are used up when claiming (**no**: they are kept, so the card is watched and taken back if
its owner lets the collection go).

Collectors have no loader command, so the dump ships with the SQL that applies it. Both scripts
refuse to write anything if one of the names doesn't exist, and both are safe to run twice.

```bash
# first load: adds the tier and its recipe, skips the collectors that already have them
docker compose exec -T postgres-db psql -U ballsdex -d ballsdex -v ON_ERROR_STOP=1 < eventexample/awakened_fruit_craft.sql

# afterwards: rewrites what is already loaded so it matches the dump again
docker compose exec -T postgres-db psql -U ballsdex -d ballsdex -v ON_ERROR_STOP=1 < eventexample/awakened_fruit_craft_rewrite.sql
```

The rewrite is the one to use after changing an amount or a setting in the dump, or to correct an
earlier load: it updates the tiers and the recipes, adds anything missing, lines up the cards players
already claimed with the tier's tradeable setting, and prints a before/after count. It never deletes
a recipe, and it stops if a collector somehow ended up with two recipes on the tier. What it cannot
undo is a claim made while the copies were being used up: those treasures are already gone.

After loading, `b.reloadcache` (or a restart) refreshes the bot's copy of the collectors.

# The bridge Franky reads

Franky, the helper bot, takes its rarity lists, Buggy's base prices, its emojis, its lines and its quizzes from this bot. The panel is the only
place they are edited in. Franky asks every five minutes; this side never calls it.

| Request | Answer |
| --- | --- |
| `GET /api/franky` | the enabled treasures of the four groups, the lines, the triggers, the quizzes. `304` with the same `ETag` |
| `GET /api/franky/art/<treasure id>` | the spawn art at 128x128, for a treasure whose emoji cannot be copied |
| `POST /api/franky/lines` | the lines and triggers Franky had before the panel held them. Taken once, then `409` |
| `POST /api/franky/quizzes` | its quizzes, the same way |

Every request carries `Authorization: Bearer <secret>`. `401`: wrong secret. `503`: switched off, no secret set, or
the emojis of the bot could not be read. Franky keeps its last lists whatever the answer.

`lines`, `triggers` and `quizzes` are `null` until Franky's own were copied, which tells it to send them.

## Turning it on

1. In the `docker-compose.override.yml` of the host, which is not in git, publish the port on the loopback only,
   next to the one of the Royale bridge:

   ```yaml
   services:
     bot:
       ports:
         - "127.0.0.1:15262:15262"
         - "127.0.0.1:15263:15263"
   ```

2. Panel, **Franky settings**: a long random secret, and `enabled`.
3. The same secret in Franky's `.env`, as `OPDEX_BRIDGE_SECRET`, then restart Franky.

Settings are read on every request: no restart of this bot is needed to change them.

"""
74. the bridge Franky reads: who is let in, the treasures and their emojis, the lines copied once, the panel.

The door is opened on a port of its own and asked over HTTP. The row of settings of the database is put back
as it was, and what is made here is named `ZZTEST t74`.
"""

import sys
from io import BytesIO
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import aiohttp  # noqa: E402
import discord  # noqa: E402
import harness as h  # noqa: E402
from auction_house_app.models import AuctionSettings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.forms.models import model_to_dict  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from franky_app.models import (  # noqa: E402
    FrankyLine,
    FrankyQuestion,
    FrankyQuiz,
    FrankyResponse,
    FrankySettings,
    FrankyTrigger,
)
from franky_app.package.webhook import FrankyDoor  # noqa: E402
from PIL import Image  # noqa: E402

from bd_models.models import Ball, BallGroup, Regime  # noqa: E402
from bd_models.treasure_value import value_of  # noqa: E402

BLOCK = 74
r = h.Report("t74_franky_bridge")
sync = h.sync_to_async
PREFIX = "ZZTEST t74 "
SECRET = "a-secret-of-the-tests"
PORT = 18263
URL = f"http://127.0.0.1:{PORT}"
GOOD = {"Authorization": f"Bearer {SECRET}"}


class Bot:
    """The two things the door asks of the bot. `fetched` is what Discord would list."""

    def __init__(self):
        self.application_emojis: dict = {}
        self.fetched: list = []
        self.asked = 0
        self.down = False

    def get_emoji(self, emoji_id: int):
        return self.application_emojis.get(emoji_id)

    async def fetch_application_emojis(self):
        self.asked += 1
        if self.down:
            raise discord.HTTPException(SimpleNamespace(status=500, reason="down"), "down")  # pyright: ignore
        return self.fetched


def clean_up():
    Ball.objects.filter(country__startswith=PREFIX).delete()
    BallGroup.objects.filter(name__startswith=PREFIX).delete()
    Regime.objects.filter(name__startswith=PREFIX).delete()


def build() -> dict:
    regime = Regime.objects.create(name=PREFIX + "regime", background="democracy.png")

    def ball(name: str, rarity: float, emoji_id: int, **more) -> Ball:
        return Ball.objects.create(
            country=PREFIX + name,
            health=1,
            attack=1,
            rarity=rarity,
            emoji_id=emoji_id,
            wild_card="democracy.png",
            collection_card="democracy.png",
            regime=regime,
            **more,
        )

    made = {
        "roger": ball("Gol D. Roger", 2, 111, catch_names="Roger; Gol D Roger ;roger", short_name="Roger"),
        "imu": ball("Imu", 1.5, 222),
        "secret": ball("Secret", 1, 333, enabled=False),
        "gomu": ball("Gomu", 3, 444),
    }
    groups = {}
    for name in ("fruit", "character", "ship", "weapon"):
        groups[name] = BallGroup.objects.create(name=PREFIX + name)
    groups["character"].countryballs.set([made["roger"], made["imu"], made["secret"]])
    groups["fruit"].countryballs.set([made["gomu"]])
    return made | {f"{name}_group": group for name, group in groups.items()}


def configure(made: dict | None = None, **values):
    FrankySettings.load()
    if made is not None:
        values |= {key: group for key, group in made.items() if key.endswith("_group")}
    FrankySettings.objects.filter(pk=1).update(**values)


async def ask(session, path="/api/franky", method="GET", headers=GOOD, **more):
    async with session.request(method, URL + path, headers=headers, **more) as answer:
        body = await answer.read()
        return SimpleNamespace(status=answer.status, body=body, headers=answer.headers, json=answer.json)


async def let_in(session, made):
    await sync(configure)(made, enabled=True, shared_secret="")
    r.check("no secret set: closed to everybody", (await ask(session)).status, 503)
    await sync(configure)(shared_secret="   ")
    r.check("a blank one is none", (await ask(session, headers={"Authorization": "Bearer "})).status, 503)
    await sync(configure)(shared_secret=SECRET)
    for title, headers in (
        ("no header", {}),
        ("a wrong secret", {"Authorization": "Bearer nope"}),
        ("another scheme", {"Authorization": f"Basic {SECRET}"}),
    ):
        r.check(f"refused: {title}", (await ask(session, headers=headers)).status, 401)
    r.check("the picture too", (await ask(session, f"/api/franky/art/{made['imu'].pk}", headers={})).status, 401)
    r.check("and the lines", (await ask(session, "/api/franky/lines", "POST", headers={}, json={})).status, 401)
    await sync(configure)(enabled=False)
    r.check("switched off", (await ask(session)).status, 503)
    await sync(configure)(enabled=True)
    r.check("switched on again, with no restart", (await ask(session)).status, 200)


async def lists(session, made, bot: Bot, door: FrankyDoor):
    door._missing.clear()
    bot.down = True
    r.check("Discord does not answer: nothing is said of the emojis", (await ask(session)).status, 503)
    bot.down = False
    bot.fetched = [SimpleNamespace(id=111, animated=False), SimpleNamespace(id=444, animated=True)]
    answer = await ask(session)
    data = (await answer.json())["treasures"]
    r.check(
        "the four lists", {key: len(rows) for key, rows in data.items()}, dict(fruit=1, character=2, ship=0, weapon=0)
    )
    names = [(row["name"].removeprefix(PREFIX), row["rarity"]) for row in data["character"]]
    r.check("rarest first, and the disabled one is not in it", names, [("Imu", 1.5), ("Gol D. Roger", 2)])

    def flat(rarity: float) -> int:
        return value_of(rarity).flat

    prices = [row["price"] for row in data["character"]]
    r.check("what Buggy pays at 0/0 stats", prices, [await sync(flat)(1.5), await sync(flat)(2)])
    hotel = await sync(AuctionSettings.load)()
    await hotel.excluded_balls.aadd(made["imu"])
    try:
        rows = (await (await ask(session)).json())["treasures"]["character"]
    finally:
        await hotel.excluded_balls.aremove(made["imu"])
    r.check("no price for one he does not buy", [row["price"] for row in rows], [None, prices[1]])
    r.ok("its name is nowhere", b"Secret" not in answer.body, "")
    imu, roger = data["character"]
    r.check("the other names, once each", roger["aliases"], ["Roger", "gol d roger"])
    wanted = {"key": "111", "animated": False, "url": "https://cdn.discordapp.com/emojis/111.png?size=128"}
    r.check("an emoji to copy", roger["emoji"], wanted)
    gomu = data["fruit"][0]["emoji"]
    r.check("an animated one", (gomu["animated"], gomu["url"]), (True, "https://cdn.discordapp.com/emojis/444.gif"))
    r.check("none to copy: the spawn art", imu["emoji"]["url"], f"/api/franky/art/{made['imu'].pk}")

    asked = bot.asked
    await ask(session)
    r.check("a missing emoji does not make it ask Discord every time", bot.asked, asked)

    bot.fetched = [*bot.fetched, SimpleNamespace(id=555, animated=False)]
    await Ball.objects.filter(pk=made["imu"].pk).aupdate(emoji_id=555)
    found = (await (await ask(session)).json())["treasures"]["character"][0]["emoji"]["key"]
    r.check("an emoji added while the bot runs is found", (found, bot.asked), ("555", asked + 1))
    await Ball.objects.filter(pk=made["imu"].pk).aupdate(emoji_id=222)
    answer = await ask(session)

    picture = await ask(session, imu["emoji"]["url"])
    size = Image.open(BytesIO(picture.body)).size
    r.check("the art comes at the size of an emoji", (picture.status, size), (200, (128, 128)))
    hidden = await ask(session, f"/api/franky/art/{made['secret'].pk}")
    r.check("not the one of a disabled treasure", hidden.status, 404)

    same = {**GOOD, "If-None-Match": answer.headers["ETag"]}
    r.check("nothing changed", (await ask(session, headers=same)).status, 304)
    await Ball.objects.filter(pk=made["imu"].pk).aupdate(rarity=7)
    answer = await ask(session, headers=same)
    data = (await answer.json())["treasures"]["character"]
    r.check("a rarity changed in the panel is sent at once", (answer.status, data[1]["rarity"]), (200, 7))


async def lines(session):
    await sync(configure)(lines_imported_at=None)
    data = await (await ask(session)).json()
    r.check("before the copy Franky is told to keep its own", (data["lines"], data["triggers"]), (None, None))
    path = "/api/franky/lines"
    before = await FrankyLine.objects.acount()
    for title, body in (
        ("nothing in it", {"lines": [], "triggers": []}),
        ("not a list", {"lines": "hello", "triggers": []}),
        ("too long a text", {"lines": ["a" * 2001], "triggers": []}),
        ("a trigger that is not one", {"lines": ["a"], "triggers": ["b"]}),
        ("not an object", []),
    ):
        answer = await ask(session, path, "POST", json=body)
        r.check(f"refused: {title}", (answer.status, await FrankyLine.objects.acount()), (409, before))
    r.check("refused: not JSON", (await ask(session, path, "POST", data=b"{")).status, 400)

    old = {
        "lines": ["Have a **SUPER** day.", "ça va ? 👂", "  "],
        "triggers": [{"words": [".collab", ".partnership"], "responses": ["one\ntwo", "three"]}],
    }
    answer = await ask(session, path, "POST", json=old)
    r.check("the copy", (answer.status, await answer.json()), (200, {"lines": 2, "triggers": 1}))
    again = await ask(session, path, "POST", json=old)
    r.check("a second one is refused", (again.status, await FrankyLine.objects.acount()), (409, before + 2))
    data = await (await ask(session)).json()
    r.check("the lines come back as they were", data["lines"][-2:], old["lines"][:2])
    r.check("and the triggers, line breaks kept", data["triggers"][-1], old["triggers"][0])

    await FrankyLine.objects.filter(text=old["lines"][0]).aupdate(enabled=False)
    await FrankyResponse.objects.filter(trigger__words__startswith=".collab").adelete()
    data = await (await ask(session)).json()
    r.ok("a line switched off is not sent", old["lines"][0] not in data["lines"], "")
    r.ok("nor a trigger with nothing to answer", all(".collab" not in t["words"] for t in data["triggers"]), "")


async def quizzes(session):
    await sync(configure)(quizzes_imported_at=None)
    r.check("before the copy", (await (await ask(session)).json())["quizzes"], None)
    path, name = "/api/franky/quizzes", PREFIX + "quiz"

    def body(questions, name=name):
        return {"quizzes": [{"name": name, "questions": questions}]}

    good = {"question": "Luffy's first bounty?", "answers": ["30 million", "30\n000 000", " "]}
    for title, bad in (
        ("nothing in it", {"quizzes": []}),
        ("no name", body([good], " ")),
        ("a name too long for a command", body([good], "a" * 101)),
        ("twice the same name", {"quizzes": body([good])["quizzes"] * 2}),
        ("a question that is not one", body(["what"])),
        ("answers that are not a list", body([{"question": "a", "answers": "b"}])),
        ("answers too long together", body([{"question": "a", "answers": ["b" * 1500, "c" * 1500]}])),
    ):
        answer = await ask(session, path, "POST", json=bad)
        exists = await FrankyQuiz.objects.filter(name__startswith=PREFIX).aexists()
        r.check(f"quizzes refused: {title}", (answer.status, exists), (409, False))
    sent = body([good, {"question": "Off?", "answers": ["x"]}, {"question": "No answer?", "answers": []}])
    sent["quizzes"].append({"name": PREFIX + "without questions", "questions": []})
    answer = await ask(session, path, "POST", json=sent)
    r.check("the quizzes are copied", (answer.status, await answer.json()), (200, {"quizzes": 2, "questions": 2}))
    r.check("once", (await ask(session, path, "POST", json=sent)).status, 409)
    await FrankyQuestion.objects.filter(question="Off?").aupdate(enabled=False)
    got = {quiz["name"]: quiz["questions"] for quiz in (await (await ask(session)).json())["quizzes"]}
    wanted = [{"question": good["question"], "answers": ["30 million", "30 000 000"]}]
    r.check("they come back, without the question switched off", got[name], wanted)
    await FrankyQuiz.objects.filter(name=name).aupdate(enabled=False)
    left = [quiz["name"] for quiz in (await (await ask(session)).json())["quizzes"]]
    r.ok("nor a quiz switched off", name not in left and PREFIX + "without questions" in left, left)


def panel(made):
    for title, words in (("no word", " \n "), ("one letter", "a"), ("taken", ".x\n.COLLAB")):
        try:
            FrankyTrigger(words=words).clean()
            refused = False
        except ValidationError:
            refused = True
        r.check(f"a trigger is refused: {title}", refused, True)
    user = get_user_model().objects.create_superuser(username="ZZTEST74", password=None)
    try:
        client = Client(SERVER_NAME="localhost")
        client.force_login(user)
        page = client.get(reverse("admin:franky_app_frankysettings_change", args=(1,)))
        r.check("the page of the settings opens", page.status_code, 200)
        r.check(
            "a second row cannot be added", client.get(reverse("admin:franky_app_frankysettings_add")).status_code, 403
        )
        for name in ("frankyline", "frankytrigger", "frankyquiz", "frankyquestion"):
            for view in ("changelist", "add"):
                status = client.get(reverse(f"admin:franky_app_{name}_{view}")).status_code
                r.check(f"{name}: the {view} opens", status, 200)
        form = {"words": ".new\n.newer", "enabled": "on", "responses-TOTAL_FORMS": "1", "responses-INITIAL_FORMS": "0"}
        form |= {"responses-0-text": "hello"}
        client.post(reverse("admin:franky_app_frankytrigger_add"), form)
        saved = FrankyTrigger.objects.filter(words__startswith=".new").first()
        r.check("a trigger saved in the panel", saved and saved.word_list, [".new", ".newer"])
        quiz = FrankyQuiz.objects.get(name=PREFIX + "quiz")
        for answers, wanted in (("Zoro\nRoronoa Zoro", True), (" \n ", False)):
            row = {"quiz": quiz.pk, "question": f"Who? {wanted}", "answers": answers, "enabled": "on"}
            client.post(reverse("admin:franky_app_frankyquestion_add"), row)
            there = FrankyQuestion.objects.filter(question=row["question"]).exists()
            r.check(f"a question saved in the panel, with an answer: {wanted}", there, wanted)
        client.post(reverse("admin:franky_app_frankytrigger_add"), form | {"words": ".empty", "responses-0-text": ""})
        r.check("one with no response is not", FrankyTrigger.objects.filter(words=".empty").exists(), False)
    finally:
        user.delete()


async def main(w: h.World):
    row = await FrankySettings.aload()
    kept = model_to_dict(row)
    dates = {"lines_imported_at": row.lines_imported_at, "quizzes_imported_at": row.quizzes_imported_at}
    had = {
        model: [pk async for pk in model.objects.values_list("pk", flat=True)]
        for model in (FrankyLine, FrankyTrigger, FrankyQuiz)
    }
    await sync(clean_up)()
    made = await sync(build)()
    bot = Bot()
    door = FrankyDoor(bot)  # pyright: ignore[reportArgumentType]
    await door.open(PORT)
    try:
        async with aiohttp.ClientSession() as session:
            await r.scenario("who is let in", let_in, session, made)
            await r.scenario("the treasures", lists, session, made, bot, door)
            await r.scenario("the lines", lines, session)
            await r.scenario("the quizzes", quizzes, session)
        await sync(panel)(made)
        second = FrankyDoor(bot)  # pyright: ignore[reportArgumentType]
        await second.open(PORT)
        r.check("a port already taken does not stop the bot", second.runner, None)
    finally:
        await door.close()
        await sync(clean_up)()
        for model, pks in had.items():
            await model.objects.exclude(pk__in=pks).adelete()
        values = {key: kept[key] for key in ("enabled", "shared_secret")} | dates
        values |= {f"{name}_group_id": kept[f"{name}_group"] for name in ("fruit", "character", "ship", "weapon")}
        await sync(configure)(**values)


h.run(BLOCK, main)
r.finish()

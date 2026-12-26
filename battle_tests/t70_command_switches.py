"""
Commands turned off and hidden from the panel: the real bot class, its real packages and its real command tree,
with only the calls to Discord replaced.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from types import SimpleNamespace  # noqa: E402

import harness as h  # noqa: E402
from discord import InteractionType, app_commands  # noqa: E402
from discord.ext import commands  # noqa: E402
from django.apps import apps  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from ballsdex.core import command_switches as cs  # noqa: E402
from ballsdex.core.bot import DEFAULT_PACKAGES, BallsDexBot  # noqa: E402
from settings.models import CommandSwitch  # noqa: E402

BLOCK = 70
r = h.Report("t70_command_switches")
STAFF = "ZZTEST70"
LIST = "admin:settings_commandswitch_changelist"


def data(name: str, *arguments) -> dict:
    """What Discord sends for this command: its subcommands are nested options."""
    first, *rest = name.split(" ")
    options = list(arguments)
    for depth, part in enumerate(reversed(rest)):
        options = [{"type": 1 if depth == 0 else 2, "name": part, "options": options}]
    return {"name": first, "type": 1, "options": options}


async def ask(bot, name: str, kind=InteractionType.application_command) -> tuple[bool, list[str]]:
    said = []

    async def send_message(text, ephemeral=False):
        said.append(text)

    interaction = SimpleNamespace(
        id=1,
        type=kind,
        client=bot,
        data=data(name, {"type": 3, "name": "x", "value": "admin"}),
        user=SimpleNamespace(id=70),
        guild_id=1,
        guild=None,
        command=None,
        response=SimpleNamespace(send_message=send_message),
    )
    return await bot.tree.interaction_check(interaction), said


def post_boxes(client, off=(), hidden=()):
    """Save the whole page the way a browser does."""
    rows = list(CommandSwitch.objects.filter(present=True).order_by("name"))
    page = client.get(reverse(LIST))
    shown = [form.instance for form in page.context_data["cl"].formset.forms]
    form = {"form-TOTAL_FORMS": len(shown), "form-INITIAL_FORMS": len(shown), "_save": "Save"}
    for i, row in enumerate(shown):
        form[f"form-{i}-id"] = row.pk
        if row.name not in off:
            form[f"form-{i}-enabled"] = "on"
        if row.name in hidden:
            form[f"form-{i}-hidden"] = "on"
    answer = client.post(reverse(LIST), form)
    return page.status_code, answer.status_code, len(shown) == len(rows)


async def main(w: h.World):
    before = [row async for row in CommandSwitch.objects.all()]
    await CommandSwitch.objects.all().adelete()
    await get_user_model().objects.filter(username=STAFF).adelete()
    bot = BallsDexBot(command_prefix="b.", disable_time_check=True)
    bot.blacklist_check = w.bot.blacklist_check
    failed = []
    # the packages start their loops when they load, and none of them has anything to do here
    from discord.ext import tasks

    start, tasks.Loop.start = tasks.Loop.start, lambda self, *a, **k: None
    packages = list(DEFAULT_PACKAGES) + [
        (app.label, app.dpy_package) for app in apps.get_app_configs() if getattr(app, "dpy_package", None)
    ]
    bot.is_ready = lambda: False
    for name, path in packages:
        try:
            await bot.load_extension(path)
        except Exception as error:
            failed.append(f"{name} ({error})")
    bot.is_ready = lambda: True
    r.note(f"{len(packages) - len(failed)} packages loaded, not loaded offline: {', '.join(failed) or 'none'}")

    sent = []

    async def upsert(application_id, payload):
        sent.append({command["name"] for command in payload})
        return []

    bot._connection.application_id = 1
    bot.tree._http = SimpleNamespace(bulk_upsert_global_commands=upsert)
    cog = cs.CommandSwitchesCog(bot)
    tick = cs.CommandSwitchesCog.tick.coro
    try:
        r.section("the list")
        await cog.update()
        await bot.tree.sync()
        names = {command.qualified_name for command in bot.tree.walk_commands()}
        names = {name for name in names if name.split(" ")[0] != "admin"}
        listed = {name async for name in CommandSwitch.objects.values_list("name", flat=True)}
        r.ok("every command and subcommand is listed, except /admin", listed == names, len(names))
        r.ok("they all fit on one page of the panel", len(names) <= 300)
        tops = {name for name in names if " " not in name}
        r.ok("everything is sent to Discord", sent[-1] >= tops, len(tops))
        r.check("everything works", (await ask(bot, "pack daily")), (True, []))

        r.section("the panel")

        def panel():
            client = Client(HTTP_HOST="localhost")
            client.force_login(get_user_model().objects.create_superuser(STAFF, "", "x"))
            done = post_boxes(client, off=("pack daily", "trade"), hidden=("santa", "shop balance"))
            return client, done

        client, done = await h.sync_to_async(panel)()
        r.check("the page opens and saves", done, (200, 302, True))
        off = {name async for name in CommandSwitch.objects.filter(enabled=False).values_list("name", flat=True)}
        hidden = {name async for name in CommandSwitch.objects.filter(hidden=True).values_list("name", flat=True)}
        r.check("the unticked ones are off", off, {"pack daily", "trade"})
        r.check("a subcommand cannot be hidden", hidden, {"santa"})

        r.section("the bot follows")
        r.check("not before it has read them", (await ask(bot, "pack daily"))[0], True)
        syncs = len(sent)
        await tick(cog)
        no = (False, [cs.DISABLED_MESSAGE])
        r.check("the subcommand is refused", await ask(bot, "pack daily"), no)
        r.check("its neighbours are not", (await ask(bot, "pack weekly"))[0], True)
        for name in sorted(n for n in names if n.startswith("trade ")):
            r.check(f"the whole group is off: {name}", await ask(bot, name), no)
        r.check("a hidden command is refused", await ask(bot, "santa join"), no)
        r.check("a subcommand that was only ticked hidden works", (await ask(bot, "shop balance"))[0], True)
        r.check("autocomplete stays silent", await ask(bot, "pack daily", InteractionType.autocomplete), (False, []))
        r.check("Discord was told once", len(sent) - syncs, 1)
        r.check("without the hidden command only", tops - sent[-1], {"santa"})
        await tick(cog)
        r.check("and is not told again", len(sent) - syncs, 1)

        r.section("text commands and /admin")
        ctx = SimpleNamespace(command=SimpleNamespace(qualified_name="pack daily"), interaction=None)
        try:
            await bot.switch_check(ctx)
            refused = False
        except commands.DisabledCommand:
            refused = True
        r.ok("the text version is refused", refused)
        await CommandSwitch.objects.acreate(name="admin", enabled=False, hidden=True)
        await bot.switches.refresh()
        r.check("/admin cannot be turned off, even by hand", (await ask(bot, "admin info status"))[0], True)
        r.ok("nor hidden", "admin" not in bot.switches.hidden)
        await CommandSwitch.objects.filter(name="admin").adelete()

        r.section("a package that does not load, then does")
        bot.tree.remove_command("trade")
        await tick(cog)
        gone = await CommandSwitch.objects.aget(name="trade")
        r.check("its commands leave the list", gone.present, False)
        r.check("the choice is kept", gone.enabled, False)
        trade = next(c for name, c in bot.cogs.items() if name == "Trade")
        bot.tree.add_command(trade.app_command)
        await tick(cog)
        back = await CommandSwitch.objects.aget(name="trade")
        r.check("back on the list, still off", (back.present, back.enabled), (True, False))

        r.section("when something fails")

        async def broken(application_id, payload):
            sent.append(None)
            raise app_commands.AppCommandError("no")

        bot.tree._http.bulk_upsert_global_commands = broken
        await CommandSwitch.objects.filter(name="advent").aupdate(hidden=True)
        syncs = len(sent)
        await tick(cog)
        await tick(cog)
        r.check("a refused sync is not hammered", len(sent) - syncs, 1)
        r.check("and the command is off meanwhile", (await ask(bot, "advent open"))[0], False)
        bot.tree._http.bulk_upsert_global_commands = upsert
        cog.retry_at = 0
        await tick(cog)
        r.check("then sent", tops - sent[-1], {"santa", "advent"})
        read, CommandSwitch.objects.exclude = CommandSwitch.objects.exclude, None
        await tick(cog)
        CommandSwitch.objects.exclude = read
        r.check("without the database, the last switches hold", (await ask(bot, "pack daily"))[0], False)

        r.section("back on")
        r.check("saved", (await h.sync_to_async(post_boxes)(client))[1], 302)
        await tick(cog)
        for name in ("pack daily", "santa join"):
            r.check(f"{name} works again", await ask(bot, name), (True, []))
        r.check("Discord has everything again", tops - sent[-1], set())
    finally:
        tasks.Loop.start = start
        await CommandSwitch.objects.all().adelete()
        await CommandSwitch.objects.abulk_create(before)
        await get_user_model().objects.filter(username=STAFF).adelete()


h.run(BLOCK, main)
r.finish()

from typing import TYPE_CHECKING

from django.contrib import admin
from django.db.models import OuterRef, QuerySet, Subquery
from django.utils import timezone
from django.utils.html import format_html

from bd_models.models import BallInstance

from . import abilities
from .models import (
    BattleItem,
    BattlePreset,
    BattleRecord,
    BattleSeason,
    BattleSeasonAbility,
    BattleSeasonBallBonus,
    BattleSeasonDodge,
    BattleSeasonGroupBonus,
    BattleSeasonMatchup,
    BattleSeasonPage,
    BattleSeasonPayout,
    BattleSeasonReward,
    BattleSeasonSpecialBonus,
    BattleSeasonSynergy,
    BattleSession,
    BattleSettings,
    BattleSpecialBonus,
    BattleTournament,
    BattleTournamentEntry,
    BattleTournamentMatch,
    BattleTournamentReward,
    Buff,
    EquipAffinity,
    EquipPassive,
    EquipResistance,
    GroupMatchup,
    Matchup,
    PlayerBattleItem,
    TournamentStatus,
)

if TYPE_CHECKING:
    from django.http import HttpRequest


def ability_table() -> str:
    """The catalogue of abilities as the panel shows it next to the fields that tune one."""
    rows = ""
    for ability in abilities.CATALOGUE:
        does = ability.text.format(
            value="POWER",
            turns="TURNS",
            chance="(CHANCE) ",
            default="the settings' ",
            slots="devil fruit, weapon or both (SHUTS OFF)",
        )
        rows += (
            f"<tr><td><b>{ability.label}</b></td><td>{does.replace('**', '')}</td><td>{ability.hint}</td>"
            f"<td>{ability.turns or '—'}</td><td>{'yes' if ability.rolls else '—'}</td></tr>"
        )
    return (
        "<details><summary><b>The abilities, and what power, turns and chance mean for each</b></summary>"
        "<table><tr><th>Ability</th><th>What it does</th><th>Power is</th><th>Usual turns</th>"
        f"<th>Reads chance</th></tr>{rows}</table></details>"
    )


@admin.register(Buff)
class BuffAdmin(admin.ModelAdmin):
    autocomplete_fields = ("ball", "special")
    list_display = ("display", "health", "attack", "capacity_summary")
    list_filter = ("capacity_effect",)
    search_fields = ("ball__country", "special__name")
    fieldsets = [
        (
            None,
            {
                "description": "Set either a treasure or a special, never both. A row on a special applies to "
                "every treasure of it that has no row of its own.",
                "fields": ["ball", "special", "health", "attack"],
            },
        ),
        (
            "Capacity",
            {
                "description": "What this treasure's Capacity does in a battle. Its <b>name</b> comes from the "
                "treasure itself (Treasures, “capacity name”) and every treasure already has one; only "
                "the effect is set here. Left on the plain special attack, Capacity hits for the default "
                "multiplier in the battle settings. An ability is tuned with three numbers: its "
                "<b>power</b>, how many <b>turns</b> what it leaves behind lasts, and the <b>chance</b> that "
                "it takes hold. Suppress reads one more setting, <b>shuts off</b>: what the opponent loses the "
                "use of for those turns." + ability_table(),
                "fields": [
                    "capacity_effect",
                    "capacity_value",
                    "capacity_turns",
                    "capacity_chance",
                    "capacity_slots",
                    "capacity_message",
                ],
            },
        ),
    ]

    @admin.display(description="Capacity")
    def capacity_summary(self, obj: Buff) -> str:
        return obj.capacity_summary


@admin.register(BattleSettings)
class BattleSettingsAdmin(admin.ModelAdmin):
    autocomplete_fields = ("character_group", "weapon_group", "fruit_group")
    fieldsets = [
        (
            "Combat",
            {
                "description": (
                    "How fast a battle goes is mostly the <b>health multiplier</b>: every treasure has "
                    "about as much attack as health, so without it a hit takes most of an equal "
                    "opponent's health. What a special card adds (Shiny, Haki Infused...) is no longer set "
                    "here: each special has its line in <b>Special bonuses</b>, and a <b>Season</b> can add "
                    "to it for a while."
                ),
                "fields": [
                    "health_multiplier",
                    "attack_variance_min",
                    "attack_variance_max",
                    "crit_chance",
                    "crit_multiplier",
                    "crit_fail_multiplier",
                    "dodge_chance",
                    "heal_percent_min",
                    "heal_percent_max",
                    "heal_uses_per_battle",
                    "capacity_uses_per_battle",
                    "default_capacity_multiplier",
                    "turn_timeout_seconds",
                    "max_deck_size",
                    "max_presets",
                ],
            },
        ),
        (
            "Tier-based damage scaling",
            {
                "description": (
                    "A tier is a band of rarities, cut by the bounds below. A lower rarity number is a rarer "
                    'card, so "enemy is a tier higher" means the enemy is rarer than your attacker. The '
                    "multipliers run from 0.9 to 1.0 by default: a gap in rarity never costs more than 10% of "
                    "the damage."
                ),
                "fields": [
                    "tier_bounds",
                    "tier_same_multiplier",
                    "tier_enemy_1_higher_multiplier",
                    "tier_enemy_2plus_higher_multiplier",
                    "tier_enemy_1_lower_multiplier",
                    "tier_enemy_2plus_lower_multiplier",
                    "tier_enemy_2plus_lower_bonus_crit_chance",
                ],
            },
        ),
        (
            "Equipment",
            {
                "description": (
                    "Only characters fight; a weapon and a devil fruit are attached to them. Which treasure "
                    "plays which part is read from its groups. The share of an item's stats each character "
                    "gets is set line by line in <b>Equip affinities</b>; the default below only applies "
                    "when no line there says anything about the pair."
                ),
                "fields": [
                    "character_group",
                    "weapon_group",
                    "fruit_group",
                    "default_equip_percent",
                    "full_set_bonus_percent",
                    "item_special_percent",
                    "resistance_floor",
                    "resistance_ceiling",
                ],
            },
        ),
        (
            "Anti-abuse earnings",
            {
                "fields": [
                    "guaranteed_daily_wins",
                    "guaranteed_win_reward",
                    "performance_base_reward",
                    "performance_scale_min",
                    "performance_scale_max",
                    "max_rewarded_wins_per_opponent_per_day",
                ]
            },
        ),
    ]

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return super().has_add_permission(request) and BattleSettings.objects.first() is None

    def has_delete_permission(self, request: "HttpRequest", obj: BattleSettings | None = None) -> bool:
        return False


@admin.register(BattleSpecialBonus)
class BattleSpecialBonusAdmin(admin.ModelAdmin):
    """
    What the cards of a special are worth in a battle, all year: one line per special. These figures used
    to sit in the battle settings, for three specials only. A season can add to them for as long as it
    runs: that is set on the season itself.
    """

    autocomplete_fields = ("special",)
    list_display = ("special", "bonus", "note")
    list_editable = ("bonus",)
    list_select_related = ("special",)
    search_fields = ("special__name", "note")
    fieldsets = [
        (
            None,
            {
                "description": "A flat bonus for every character card of one special. It is added to the "
                "attack and to the health alike, and the health is then multiplied like the rest of the "
                "card's health. A special with no line here gives nothing in a battle. A weapon or a "
                "devil fruit of the special gets a share of it, set for all specials in the battle settings "
                "(<b>special bonus on items</b>). A change applies to the characters added to a deck, and the "
                "items handed over, from then on.",
                "fields": ["special", "bonus", "note"],
            },
        )
    ]


class BattleSeasonPageInline(admin.StackedInline):
    model = BattleSeasonPage
    extra = 0
    fields = ("position", "title", "text", "image")
    verbose_name = "page"
    verbose_name_plural = (
        "Pages: what players read in /battle info, one page at a time, lowest position first. The last "
        "page, listing what the season changes, is written by the bot from the three tables below."
    )


class BattleSeasonSpecialBonusInline(admin.TabularInline):
    model = BattleSeasonSpecialBonus
    extra = 0
    autocomplete_fields = ("special",)
    verbose_name = "bonus for a special"
    verbose_name_plural = (
        "Bonuses for specials: flat ATK and HP for the character cards of a special while the season runs, "
        "on top of what that special is worth all year. E.g. Shiny +500. A weapon or a devil fruit of the "
        "special gets the share of it set in the battle settings."
    )


class BattleSeasonGroupBonusInline(admin.TabularInline):
    model = BattleSeasonGroupBonus
    extra = 0
    autocomplete_fields = ("group",)
    verbose_name = "bonus for a group"
    verbose_name_plural = (
        "Bonuses for groups: flat ATK and HP for everything in a group while the season runs, characters "
        "and items alike. A weapon or a devil fruit passes its bonus on to whoever holds it, at the percent "
        "it is held at. E.g. Marines +200, Katanas +100."
    )


class BattleSeasonMatchupInline(admin.TabularInline):
    model = BattleSeasonMatchup
    extra = 0
    autocomplete_fields = ("attacker", "attacker_group", "defender", "defender_group")
    fields = ("attacker", "attacker_group", "defender", "defender_group", "damage_multiplier", "note")
    verbose_name = "matchup"
    verbose_name_plural = (
        "Matchups: on each side one character OR one group, and what the attacking side's damage on the "
        "defending side is multiplied by. One way only: add the reverse line for a rivalry. "
        "E.g. Marines against Straw Hats at 1.5."
    )


class BattleSeasonBallBonusInline(admin.TabularInline):
    model = BattleSeasonBallBonus
    extra = 0
    autocomplete_fields = ("ball",)
    verbose_name = "bonus for a treasure"
    verbose_name_plural = (
        "Bonuses for treasures: flat ATK and HP for ONE treasure while the season runs, with no group to "
        "make for it. E.g. Buggy +2000."
    )


class BattleSeasonDodgeInline(admin.TabularInline):
    model = BattleSeasonDodge
    extra = 0
    autocomplete_fields = ("ball", "group", "equipped_item")
    verbose_name = "dodge"
    verbose_name_plural = (
        "Dodge: one character OR one group, and the points added to the dodge chance of the settings "
        "while the season runs. E.g. Logia +20. With an equipped item, only while the character wears it: "
        "Smoker with the Moku Moku +45."
    )


class BattleSeasonSynergyInline(admin.TabularInline):
    model = BattleSeasonSynergy
    extra = 0
    autocomplete_fields = ("first", "first_group", "second", "second_group")
    fields = ("first", "first_group", "second", "second_group", "percent")
    verbose_name = "synergy"
    verbose_name_plural = (
        "Synergies: on each side one character OR one group. When a deck has somebody of the first side and "
        "somebody else of the second, everybody of the deck who is on a side gets a % of their own ATK and "
        "HP. A group with the second side left empty is its members together: two of them or more. "
        "E.g. Jango + Kuro 50; Luffy + the Whitebeard Pirates 30; Straw Hats alone 20; Marines + Warlords 25."
    )


class BattleSeasonAbilityInline(admin.StackedInline):
    model = BattleSeasonAbility
    extra = 0
    autocomplete_fields = ("ball",)
    fields = ("ball", "name", "effect", "value", "turns", "chance", "slots", "message")
    verbose_name = "ability"
    verbose_name_plural = (
        "Abilities: what a character's Capacity does while the season runs, in place of the one of its "
        "Buff. It has its own back when the season ends. The list of abilities is on the Buffs page."
    )


class BattleSeasonRewardInline(admin.TabularInline):
    model = BattleSeasonReward
    extra = 0
    autocomplete_fields = ("ball", "special")
    fields = (
        "first_place",
        "last_place",
        "berries",
        "battle_coins",
        "pass_currency",
        "war_points",
        "ball",
        "special",
        "amount",
    )
    verbose_name = "reward"
    verbose_name_plural = (
        "Rewards: what the top of the season's leaderboard is given when it ends, one line per range of "
        "places. Everything filled on a line goes to each player of its places, and a place covered by two "
        "lines gets both. No line, no rewards. E.g. 1 to 1: 5000 berries; 2 to 3: 2500; 4 to 10: 1000."
    )


@admin.register(BattleSeason)
class BattleSeasonAdmin(admin.ModelAdmin):
    """
    A season and everything it changes, on one page: its card for players, its pages, and its modifiers.

    Whatever is set here comes ON TOP of the permanent rules (special bonuses, matchups, group bonds), and
    only for the battles whose fight begins while the season is running.
    """

    list_display = ("name", "enabled", "starts_at", "ends_at", "state")
    list_editable = ("enabled",)
    list_filter = ("enabled", "starts_at", "ends_at")
    search_fields = ("name", "description")
    ordering = ["-starts_at"]
    readonly_fields = ("state", "banner_preview", "rewards_given")
    autocomplete_fields = ("allowed_group", "event_pass")
    inlines = [
        BattleSeasonRewardInline,
        BattleSeasonPageInline,
        BattleSeasonSpecialBonusInline,
        BattleSeasonGroupBonusInline,
        BattleSeasonBallBonusInline,
        BattleSeasonMatchupInline,
        BattleSeasonDodgeInline,
        BattleSeasonSynergyInline,
        BattleSeasonAbilityInline,
    ]
    fieldsets = [
        (
            None,
            {
                "description": "What players see with <b>/battle info</b>: the name, the description and "
                "the banner at the top, then the pages below one at a time.",
                "fields": ["name", "description", "image", "banner_preview"],
            },
        ),
        (
            "When it runs",
            {
                "description": "A season runs while it is enabled and now is between its two dates. Only "
                "one runs at a time: if two overlap, the one that <b>started last</b> does. A battle takes "
                "the season running when both players have pressed Ready and keeps it until it is over, "
                "so a season ending in the middle of a fight changes nothing for that fight. "
                "<b>/battle leaderboard</b> shows the season's ranking by default while one runs: the "
                "wins and losses of the battles finished between the two dates.",
                "fields": ["enabled", "starts_at", "ends_at", "state"],
            },
        ),
        (
            "Who can fight",
            {
                "description": "Leave empty for a season open to every character. Equip affinities, equip "
                "resistances and battle items can be tied to this season from their own pages.",
                "fields": ["allowed_group"],
            },
        ),
        (
            "Rewards",
            {
                "description": "Given by the bot by itself, a couple of minutes after the season ends, to the "
                "top of <b>/battle leaderboard</b> as it stands then. Blacklisted players hold no place in it. "
                "They are given <b>once</b>: set every line before the end. A season that is already over and "
                "has given nothing yet pays as soon as a line is saved on it, so save all the lines together. "
                "A season switched off gives nothing. Crew war points go to players who are in a crew while a "
                "crew war is running, and are skipped otherwise. Battle coins are spent on the merchant items "
                "priced in them.",
                "fields": ["event_pass", "rewards_channel_id", "rewards_given"],
            },
        ),
    ]

    @admin.display(description="Rewards given")
    def rewards_given(self, obj: BattleSeason | None) -> str:
        if obj is None or obj.rewards_given_at is None:
            return "Not yet."
        count = BattleSeasonPayout.objects.filter(reward__season=obj).count()
        return f"On {timezone.localtime(obj.rewards_given_at):%Y-%m-%d %H:%M}, {count} in all."

    @admin.display(description="Right now")
    def state(self, obj: BattleSeason | None) -> str:
        if obj is None or obj.pk is None or obj.starts_at is None or obj.ends_at is None:
            return "Not saved yet."
        now = timezone.now()
        if not obj.enabled:
            return "Switched off"
        if now < obj.starts_at:
            return "Not started yet"
        if now >= obj.ends_at:
            return "Over"
        running = BattleSeason.running(now)
        if running is not None and running.pk != obj.pk:
            return f"Outranked by “{running}”, which started later"
        return "Running"

    @admin.display(description="Preview")
    def banner_preview(self, obj: BattleSeason | None):
        if obj is None or not obj.image:
            return "Upload a banner and it shows up here once saved."
        return format_html('<img src="/media/{}" style="max-width: 480px" />', obj.image.name)


@admin.register(EquipAffinity)
class EquipAffinityAdmin(admin.ModelAdmin):
    """
    The share of an item's stats a character gets. The most precise line wins: a character with an exact
    item, then a character with a kind of item, then a group of characters, then a kind of item for anybody.
    """

    autocomplete_fields = ("character", "character_group", "item", "item_group", "season")
    list_display = ("who", "what", "percent", "layer", "season", "note")
    list_editable = ("percent",)
    list_filter = ("season", "item_group")
    list_select_related = ("character", "character_group", "item", "item_group", "season")
    search_fields = ("character__country", "character_group__name", "item__country", "item_group__name", "note")
    list_per_page = 100

    @admin.display(description="Character", ordering="character__country")
    def who(self, obj: EquipAffinity) -> str:
        if obj.character_group_id:
            return f"any of “{obj.character_group}”"
        return obj.character.country if obj.character_id else "Anybody"  # pyright: ignore[reportOptionalMemberAccess]

    @admin.display(description="Item")
    def what(self, obj: EquipAffinity) -> str:
        return obj.item.country if obj.item_id else f"any of “{obj.item_group}”"  # pyright: ignore[reportOptionalMemberAccess]

    @admin.display(description="Layer")
    def layer(self, obj: EquipAffinity) -> str:
        if obj.character_id and obj.item_id:
            return "4 · their own item"
        if obj.character_id:
            return "3 · a kind they master"
        if obj.character_group_id:
            return "2 · a group of characters"
        return "1 · default of a kind"


@admin.register(EquipPassive)
class EquipPassiveAdmin(admin.ModelAdmin):
    """
    What an item does by itself in a fight, on top of its stats. A change counts from the next hit, battles
    being played included.
    """

    autocomplete_fields = ("item", "character")
    fieldsets = [
        (
            None,
            {
                "description": "<b>Recover</b> gives back a share of the damage each hit deals to whoever holds "
                "the item; the opponent loses nothing. <b>Suppress</b> gives each hit of whoever holds it a "
                "chance to shut off what the opponent wears for some turns; it is not rolled again while the "
                "opponent is suppressed. A line with a character is used for them in place of the line about "
                "anybody. What the item makes its holder resist, or take more of, is in <b>Equip "
                "resistances</b>: the Phoenix's half damage from weapons is a line there.",
                "fields": ["item", "character", "effect", "percent", "turns", "slots", "note"],
            },
        )
    ]
    list_display = ("item", "who", "effect", "percent", "turns", "slots", "note")
    list_editable = ("percent", "turns", "slots")
    list_filter = ("effect",)
    list_select_related = ("item", "character")
    search_fields = ("item__country", "character__country", "note")

    @admin.display(description="Held by", ordering="character__country")
    def who(self, obj: EquipPassive) -> str:
        return obj.character.country if obj.character_id else "Anybody"  # pyright: ignore[reportOptionalMemberAccess]


@admin.register(EquipResistance)
class EquipResistanceAdmin(admin.ModelAdmin):
    """What a defender's equipment does to the damage coming in, depending on what the attacker wears."""

    autocomplete_fields = (
        "character",
        "equipped_item",
        "equipped_group",
        "against_item",
        "against_group",
        "against_character_group",
        "against_character",
        "season",
    )
    fieldsets = (
        (
            "The defender",
            {
                "description": "Who takes the hit, and what they have to be wearing. Every field left empty "
                'means "anybody" or "whatever they wear"; the ones filled in all have to be true.',
                "fields": ("character", "equipped_item", "equipped_group"),
            },
        ),
        (
            "Against",
            {
                "description": "Two questions about the attacker; answer one or both. <b>What they wear</b>: "
                "an exact item or a kind of item. <b>Who they are</b>: one character or a group of characters. "
                'With both, both have to be true: "Kuina wielding the Wado Ichimonji". With only who they '
                "are, the rule holds whatever they wear, even nothing.",
                "fields": ("against_item", "against_group", "against_character", "against_character_group"),
            },
        ),
        ("The rule", {"fields": ("multiplier", "season", "note")}),
    )
    list_display = ("__str__", "multiplier", "season", "note")
    list_editable = ("multiplier",)
    list_filter = ("season", "against_group", "against_character_group")
    list_select_related = (
        "character",
        "equipped_item",
        "equipped_group",
        "against_item",
        "against_group",
        "against_character_group",
        "against_character",
        "season",
    )
    search_fields = (
        "character__country",
        "equipped_item__country",
        "against_item__country",
        "against_group__name",
        "against_character_group__name",
        "against_character__country",
        "equipped_group__name",
        "note",
    )
    list_per_page = 100


@admin.register(Matchup)
class MatchupAdmin(admin.ModelAdmin):
    """
    Who beats whom, whatever they wear: this attacker against this defender. A line here always wins over
    the bond of a group the two share.
    """

    autocomplete_fields = ("attacker", "defender")
    list_display = ("attacker", "defender", "damage_multiplier", "note")
    list_editable = ("damage_multiplier",)
    list_select_related = ("attacker", "defender")
    search_fields = ("attacker__country", "defender__country", "note")


@admin.register(GroupMatchup)
class GroupMatchupAdmin(admin.ModelAdmin):
    """A bond between the members of one group, applied when both fighters belong to it."""

    autocomplete_fields = ("group",)
    list_display = ("group", "damage_multiplier", "note")
    list_editable = ("damage_multiplier",)
    list_select_related = ("group",)
    search_fields = ("group__name", "note")


@admin.register(BattleRecord)
class BattleRecordAdmin(admin.ModelAdmin):
    autocomplete_fields = ("player1", "player2", "winner")
    list_display = ("player1", "player2", "winner", "wager_amount", "winner_earnings", "turns", "created_at")
    list_filter = ("created_at",)
    search_fields = ("player1__discord_id", "player2__discord_id", "winner__discord_id")
    ordering = ["-created_at"]


@admin.register(BattleItem)
class BattleItemAdmin(admin.ModelAdmin):
    autocomplete_fields = ("season",)
    list_display = ("name", "price", "effect_type", "effect_value", "turns", "season", "enabled")
    list_editable = ("price", "enabled")
    list_filter = ("effect_type", "season", "enabled")
    search_fields = ("name",)


@admin.register(PlayerBattleItem)
class PlayerBattleItemAdmin(admin.ModelAdmin):
    autocomplete_fields = ("player", "item")
    list_display = ("player", "item", "quantity")
    search_fields = ("player__discord_id", "item__name")


@admin.register(BattleSession)
class BattleSessionAdmin(admin.ModelAdmin):
    autocomplete_fields = ("player1", "player2")
    list_display = ("id", "channel_id", "player1", "player2", "wager_amount", "status", "updated_at")
    list_filter = ("status",)
    search_fields = ("player1__discord_id", "player2__discord_id", "channel_id")
    ordering = ["-updated_at"]


@admin.register(BattlePreset)
class BattlePresetAdmin(admin.ModelAdmin):
    """
    The characters players saved with their items, to look at and, if need be, to delete.

    Nothing is edited from here: a preset is its player's own, made with `/battle preset save`, and the
    bot checks what it is given there. A card shown as gone was traded away, deleted or is somebody
    else's now: the bot tells its player the preset is broken, and it is theirs to save again or delete.
    """

    list_display = ("name", "player", "character_card", "weapon_card", "fruit_card", "usable", "updated_at")
    list_select_related = ("player",)
    search_fields = ("name", "player__discord_id")
    ordering = ["-updated_at"]
    fields = ("player", "name", "character_card", "weapon_card", "fruit_card", "usable", "created_at", "updated_at")
    readonly_fields = fields
    list_per_page = 100

    def get_queryset(self, request: "HttpRequest") -> "QuerySet[BattlePreset]":
        # the cards are read through subqueries rather than joins: a preset whose card is gone has to stay
        # on the page, and Django's join on a column it takes for a foreign key would drop the row
        queryset = super().get_queryset(request)
        for slot in ("character", "weapon", "fruit"):
            card = BallInstance.objects.filter(pk=OuterRef(f"{slot}_id"))
            queryset = queryset.annotate(
                **{
                    f"{slot}_name": Subquery(card.values("ball__country")[:1]),
                    f"{slot}_owner": Subquery(card.values("player_id")[:1]),
                }
            )
        return queryset

    @staticmethod
    def _card(obj: BattlePreset, slot: str) -> str:
        instance_id = getattr(obj, f"{slot}_id")
        if instance_id is None:
            return "-"
        name = getattr(obj, f"{slot}_name")
        if name is None:
            return f"#{instance_id:0X} (gone)"
        theirs = getattr(obj, f"{slot}_owner") == obj.player_id
        return f"#{instance_id:0X} {name}" + ("" if theirs else " (no longer theirs)")

    @admin.display(description="Character")
    def character_card(self, obj: BattlePreset) -> str:
        return self._card(obj, "character")

    @admin.display(description="Weapon")
    def weapon_card(self, obj: BattlePreset) -> str:
        return self._card(obj, "weapon")

    @admin.display(description="Devil fruit")
    def fruit_card(self, obj: BattlePreset) -> str:
        return self._card(obj, "fruit")

    @admin.display(description="Cards still theirs", boolean=True)
    def usable(self, obj: BattlePreset) -> bool:
        # ownership only: a retired treasure or a change of group is told to the player by the bot, which
        # reads the groups from its cache
        return all(
            getattr(obj, f"{slot}_owner") == obj.player_id
            for slot in ("character", "weapon", "fruit")
            if getattr(obj, f"{slot}_id") is not None
        )

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return False

    def has_change_permission(self, request: "HttpRequest", obj: BattlePreset | None = None) -> bool:
        return False


class BattleTournamentRewardInline(admin.TabularInline):
    model = BattleTournamentReward
    extra = 0
    autocomplete_fields = ("ball", "special")
    fields = ("place", "berries", "pass_currency", "war_points", "ball", "special", "amount")
    verbose_name = "prize"
    verbose_name_plural = (
        "Prizes: one line per place, and several lines for one place if need be. Everything filled on a "
        "line is given: berries, pass currency, crew war points and a card, with or without a special."
    )


class BattleTournamentEntryInline(admin.TabularInline):
    model = BattleTournamentEntry
    extra = 0
    autocomplete_fields = ("player",)
    fields = ("player", "joined_at", "place")
    readonly_fields = ("joined_at", "place")
    verbose_name = "player"
    verbose_name_plural = "Players: whoever pressed Join. A player can be added or taken out here until the start."


class BattleTournamentMatchInline(admin.TabularInline):
    model = BattleTournamentMatch
    extra = 0
    can_delete = False
    fields = ("round", "position", "player1", "player2", "winner", "status", "note", "deadline")
    readonly_fields = fields
    verbose_name = "match"
    verbose_name_plural = "Bracket: written by the bot as the tournament is played."

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(BattleTournament)
class BattleTournamentAdmin(admin.ModelAdmin):
    """
    A knockout tournament the bot runs by itself: fill this page, tick Enabled, and it is announced, drawn,
    played and paid at the dates given.
    """

    list_display = ("name", "enabled", "announce_at", "starts_at", "status", "players", "winner")
    list_editable = ("enabled",)
    list_filter = ("status", "enabled")
    search_fields = ("name", "description")
    autocomplete_fields = ("event_pass",)
    readonly_fields = ("status", "winner", "players")
    inlines = [BattleTournamentRewardInline, BattleTournamentEntryInline, BattleTournamentMatchInline]
    fieldsets = [
        (
            None,
            {
                "description": "The bot posts the announcement in the channel at the first date, with a "
                "<b>Join</b> and a <b>Leave</b> button. At the second date registration closes, the bracket "
                "is drawn at random and each match gets its own thread with a battle plan in it. Winners "
                "meet in the next round until one is left. With an odd number of players one goes through "
                "without a match.",
                "fields": ["name", "description", "enabled", "channel_id", "announce_at", "starts_at"],
            },
        ),
        (
            "Matches",
            {
                "description": "A player who has not pressed Ready when the time is up forfeits: the one "
                "who was ready goes through, or failing that the only one who put a character in. If "
                "neither stands out, both are out. A match is an ordinary battle: the season running, the "
                "turn clock and the daily battle reward all apply. It cannot be cancelled by its players.",
                "fields": ["deck_size", "pick_minutes", "max_players"],
            },
        ),
        (
            "Prizes",
            {
                "description": "Paid when the last match is over, once. Crew war points go to players who "
                "are in a crew while a crew war is running, and are skipped otherwise.",
                "fields": ["event_pass"],
            },
        ),
        ("Where it stands", {"fields": ["status", "players", "winner"]}),
    ]

    @admin.display(description="Players")
    def players(self, obj: BattleTournament | None) -> str:
        if obj is None or obj.pk is None:
            return "Not saved yet."
        count = obj.entries.count()
        return f"{count} / {obj.max_players}" if obj.max_players else str(count)

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None and obj.status not in (TournamentStatus.DRAFT, TournamentStatus.ANNOUNCED):
            # played or being played: its dates and its rules no longer move
            fields += ["channel_id", "announce_at", "starts_at", "deck_size", "max_players"]
        return fields

"""
Every card that went to or from a few players, as one CSV, for staff to decide what goes back to whom.

Reads only: nothing is written, whatever it is given.

    docker compose exec -T -e IDS=111,222,333 admin-panel python3 -m django shell \
        < scripts/export_player_card_moves.py > card_moves.csv

`IDS` holds the Discord ids of the players looked at, separated by commas. One line per card and per move:

    trade            a card that changed hands in a trade or a give (a give is a trade with one side empty;
                     an admin transfer is written the same way). Both sides' counts and berries are on the
                     line, so a one-sided trade can be told from a fair one.
    berries          a trade that moved berries and no card on that side
    auction_sold     a listing one of them sold or bought
    auction_active   a listing one of them still has up, with the card locked in it
    auction_bid      a bid of theirs still pending, berries held
    featured         a featured auction one of them created, leads or won
    sold_to_buggy    a card one of them sold to the shop
    sleigh_gift      a card one of them put in the sleigh
    sleigh_claim     a card of the sleigh handed to one of them
    holding          a card one of them owns today, and how it got there

A card created by the staff with the admin give leaves no line of its own in the database: it shows as a
`holding` that was neither caught nor traded.

Lines that are not CSV (what the shell prints when it starts) come before the header and can be dropped.
"""

import csv
import os
import sys

from django.db.models import Q

from bd_models.models import Ball, BallInstance, BlacklistedID, Player, Special, Trade, TradeObject

COLUMNS = [
    "kind",
    "date_utc",
    "record",
    "from_discord_id",
    "to_discord_id",
    "watched_side",
    "card_id",
    "card_hex",
    "treasure_id",
    "treasure",
    "special",
    "attack_bonus",
    "health_bonus",
    "frame",
    "from_cards_in_trade",
    "to_cards_in_trade",
    "from_berries",
    "to_berries",
    "owner_now_discord_id",
    "owner_now_watched",
    "owner_now_blacklisted",
    "card_deleted",
    "card_locked",
    "note",
]

watched_ids = [int(part) for part in os.environ.get("IDS", "").replace(" ", "").split(",") if part]
if not watched_ids:
    sys.exit("Give the Discord ids to look at: -e IDS=111,222,333")

players = {player.pk: player.discord_id for player in Player.objects.filter(discord_id__in=watched_ids)}
watched = set(players)
missing = sorted(set(watched_ids) - set(players.values()))
blacklisted = set(BlacklistedID.objects.values_list("discord_id", flat=True))
ball_names = dict(Ball.objects.values_list("pk", "country"))
special_names = dict(Special.objects.values_list("pk", "name"))
discord_ids: dict[int, int] = dict(players)

out = csv.writer(sys.stdout, lineterminator="\n")
out.writerow(COLUMNS)


def discord_of(player_id):
    if player_id is None:
        return ""
    if player_id not in discord_ids:
        discord_ids[player_id] = Player.objects.filter(pk=player_id).values_list("discord_id", flat=True).first() or 0
    return discord_ids[player_id]


def stamp(moment):
    return moment.strftime("%Y-%m-%d %H:%M:%S") if moment else ""


def side(giver_id, receiver_id):
    gave, got = giver_id in watched, receiver_id in watched
    return "both" if gave and got else "from" if gave else "to" if got else ""


def card_cells(card):
    """What a line says about the card itself, and where that card is today."""
    if card is None:
        return {}
    frame = card.extra_data if isinstance(card.extra_data, dict) else {}
    owner = discord_of(card.player_id)
    return {
        "card_id": card.pk,
        "card_hex": f"{card.pk:X}",
        "treasure_id": card.ball_id,
        "treasure": ball_names.get(card.ball_id, ""),
        "special": special_names.get(card.special_id, "") if card.special_id else "",
        "attack_bonus": card.attack_bonus,
        "health_bonus": card.health_bonus,
        "frame": frame.get("name") or frame.get("id") or "",
        "owner_now_discord_id": owner,
        "owner_now_watched": "yes" if card.player_id in watched else "no",
        "owner_now_blacklisted": "yes" if owner in blacklisted else "no",
        "card_deleted": "yes" if card.deleted else "no",
        "card_locked": "yes" if card.locked else "no",
    }


def line(kind, moment, record, giver_id=None, receiver_id=None, card=None, **more):
    row = {
        "kind": kind,
        "date_utc": stamp(moment),
        "record": record,
        "from_discord_id": discord_of(giver_id),
        "to_discord_id": discord_of(receiver_id),
        "watched_side": side(giver_id, receiver_id),
    }
    row.update(card_cells(card))
    row.update(more)
    out.writerow([row.get(column, "") for column in COLUMNS])


def cards(pks):
    """Deleted cards included: a card consumed since is still a card that moved."""
    return {card.pk: card for card in BallInstance.all_objects.filter(pk__in=set(pks))}


for discord_id in missing:
    line("note", None, "", note=f"{discord_id} has no player in the database")

# ── trades and gives ─────────────────────────────────────────────────────────────────────────────────────────
trades = list(Trade.objects.filter(Q(player1_id__in=watched) | Q(player2_id__in=watched)).order_by("date", "pk"))
moved: dict[int, list] = {}
seen: set[tuple[int, int, int]] = set()
for item in TradeObject.objects.filter(trade_id__in=[trade.pk for trade in trades]).order_by("pk"):
    key = (item.trade_id, item.ballinstance_id, item.player_id)
    if key in seen:
        # the same card written twice in one trade is one move
        continue
    seen.add(key)
    moved.setdefault(item.trade_id, []).append(item)
traded = cards(item.ballinstance_id for items in moved.values() for item in items)
last_trade_of: dict[int, Trade] = {}

for trade in trades:
    items = moved.get(trade.pk, [])
    given = {
        trade.player1_id: sum(1 for item in items if item.player_id == trade.player1_id),
        trade.player2_id: sum(1 for item in items if item.player_id == trade.player2_id),
    }
    berries = {trade.player1_id: trade.player1_money, trade.player2_id: trade.player2_money}
    other_of = {trade.player1_id: trade.player2_id, trade.player2_id: trade.player1_id}
    one_sided = not all(given.values()) and not (trade.player1_money and trade.player2_money)
    for item in items:
        receiver = other_of.get(item.player_id)
        card = traded.get(item.ballinstance_id)
        if card is not None:
            last_trade_of[card.pk] = trade
        line(
            "trade",
            trade.date,
            f"trade #{trade.pk:X}",
            item.player_id,
            receiver,
            card,
            from_cards_in_trade=given.get(item.player_id, 0),
            to_cards_in_trade=given.get(receiver, 0),  # pyright: ignore[reportArgumentType, reportCallIssue]
            from_berries=berries.get(item.player_id, 0),
            to_berries=berries.get(receiver, 0),  # pyright: ignore[reportArgumentType, reportCallIssue]
            note="one-sided: nothing came back" if one_sided else "",
        )
    for giver, amount in berries.items():
        if amount and not given.get(giver):
            line(
                "berries",
                trade.date,
                f"trade #{trade.pk:X}",
                giver,
                other_of[giver],
                from_cards_in_trade=0,
                to_cards_in_trade=given.get(other_of[giver], 0),
                from_berries=amount,
                to_berries=berries.get(other_of[giver], 0),
                note="berries only on this side",
            )

# ── auction house ────────────────────────────────────────────────────────────────────────────────────────────
try:
    from auction_house_app.models import (
        AuctionListing,
        AuctionOffer,
        DirectSaleRecord,
        FeaturedAuction,
        FeaturedAuctionItem,
    )
except Exception as error:  # the package is optional
    line("note", None, "", note=f"auction house not read: {error}")
else:
    accepted = list(
        AuctionOffer.objects.filter(status=AuctionOffer.Status.ACCEPTED)
        .filter(Q(buyer_id__in=watched) | Q(listing__seller_id__in=watched))
        .select_related("listing")
        .order_by("created_at")
    )
    active = list(AuctionListing.objects.filter(status=AuctionListing.Status.ACTIVE, seller_id__in=watched))
    pending = list(
        AuctionOffer.objects.filter(status=AuctionOffer.Status.PENDING)
        .filter(Q(buyer_id__in=watched) | Q(listing__seller_id__in=watched))
        .select_related("listing")
    )
    listed = cards(
        [offer.listing.instance_id for offer in accepted + pending] + [listing.instance_id for listing in active]
    )
    for offer in accepted:
        listing = offer.listing
        line(
            "auction_sold",
            offer.created_at,
            f"listing #{listing.pk}",
            listing.seller_id,
            offer.buyer_id,
            listed.get(listing.instance_id),
            to_berries=offer.amount,
            note="date is the day of the winning bid",
        )
    for listing in active:
        line(
            "auction_active",
            listing.created_at,
            f"listing #{listing.pk}",
            listing.seller_id,
            None,
            listed.get(listing.instance_id),
            note=f"asks {listing.asking_price}, ends {stamp(listing.expires_at)}",
        )
    for offer in pending:
        listing = offer.listing
        line(
            "auction_bid",
            offer.created_at,
            f"listing #{listing.pk}",
            listing.seller_id,
            offer.buyer_id,
            listed.get(listing.instance_id),
            to_berries=offer.amount,
            note="bid pending, berries held",
        )

    featured = list(
        FeaturedAuction.objects.filter(Q(creator_id__in=watched) | Q(current_bidder_id__in=watched)).order_by(
            "created_at"
        )
    )
    featured_items: dict[int, list[int]] = {}
    for item in FeaturedAuctionItem.objects.filter(auction_id__in=[auction.pk for auction in featured]):
        featured_items.setdefault(item.auction_id, []).append(item.instance_id)
    featured_cards = cards(pk for pks in featured_items.values() for pk in pks)
    for auction in featured:
        for pk in featured_items.get(auction.pk, [None]):
            line(
                "featured",
                auction.created_at,
                f"featured #{auction.pk}",
                auction.creator_id,
                auction.current_bidder_id,
                featured_cards.get(pk),
                to_berries=auction.current_bid or 0,
                note=f"status {auction.status}, ends {stamp(auction.expires_at)}",
            )

    sales = list(DirectSaleRecord.objects.filter(player_id__in=watched).order_by("sold_at"))
    sold = cards(sale.instance_id for sale in sales)
    for sale in sales:
        line(
            "sold_to_buggy",
            sale.sold_at,
            f"sale #{sale.pk}",
            sale.player_id,
            None,
            sold.get(sale.instance_id),
            to_berries=sale.price,
            note=f"{sale.ball_name}{f' [{sale.special_name}]' if sale.special_name else ''}, paid {sale.price}",
        )

# ── sleigh ───────────────────────────────────────────────────────────────────────────────────────────────────
try:
    from sleigh_app.models import SleighCard
except Exception as error:
    line("note", None, "", note=f"sleigh not read: {error}")
else:
    for gift in SleighCard.objects.filter(Q(given_by_id__in=watched) | Q(claimed_by_id__in=watched)).order_by(
        "given_at"
    ):
        frame = gift.frame if isinstance(gift.frame, dict) else {}
        about = {
            "treasure_id": gift.ball_id,
            "treasure": ball_names.get(gift.ball_id, ""),
            "attack_bonus": gift.attack_bonus,
            "health_bonus": gift.health_bonus,
            "frame": frame.get("name") or frame.get("id") or "",
        }
        if gift.given_by_id in watched:
            line(
                "sleigh_gift",
                gift.given_at,
                f"sleigh card #{gift.pk}",
                gift.given_by_id,
                gift.claimed_by_id,
                note=f"{gift.state}, scored {gift.points} points for crew #{gift.crew_id}",
                **about,
            )
        if gift.claimed_by_id in watched:
            claimed = cards([gift.claimed_instance_id]) if gift.claimed_instance_id else {}
            cells = dict(about)
            cells.update(card_cells(claimed.get(gift.claimed_instance_id)))
            line(
                "sleigh_claim",
                gift.claimed_at,
                f"sleigh card #{gift.pk}",
                gift.given_by_id,
                gift.claimed_by_id,
                note="handed out of the sleigh by staff",
                **cells,
            )

# ── what they hold today ─────────────────────────────────────────────────────────────────────────────────────
for card in BallInstance.all_objects.filter(player_id__in=watched, deleted=False).order_by("player_id", "pk"):
    trade = last_trade_of.get(card.pk)
    if trade is not None:
        giver = trade.player2_id if trade.player1_id == card.player_id else trade.player1_id
        how, moment = f"last received in trade #{trade.pk:X}", trade.date
    elif card.trade_player_id:
        giver, how, moment = card.trade_player_id, "received from another player, no trade on record", card.catch_date
    elif card.spawned_time or card.server_id:
        giver, how, moment = None, f"caught on server {card.server_id}", card.catch_date
    else:
        giver, how = None, "neither caught nor traded: admin give, pack, craft or reward"
        moment = card.catch_date
    line("holding", moment, "", giver, card.player_id, card, note=how)

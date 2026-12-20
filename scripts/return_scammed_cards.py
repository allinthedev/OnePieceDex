"""
Undo what a few blacklisted players took: hand back the cards and berries other players gave them, set their
own special cards aside on one account, pass what is left of their berries and event currency to a staff
account, and empty their inventory.

Shows what it would do and writes nothing, unless APPLY=1 is given:

    docker compose exec -T -e IDS=111,222,333 -e KEEPER=333 -e HEIR=999 admin-panel python3 -m django shell \
        < scripts/return_scammed_cards.py

    IDS      Discord ids of the blacklisted players, separated by commas
    KEEPER   one of them: every special or framed card that was theirs ends up on this account, to be dropped
             in a channel afterwards with the admin `dropinv` command
    HEIR     who receives the berries and the event currency left once everybody was paid back
    SKIP     optional, Discord ids that get nothing back (an accomplice who was not blacklisted)
    APPLY    1 to write. Anything else is a dry run: the same code runs, then the database rolls it all back.

What it does, in this order, in one transaction:

1. Their auction listings still up are withdrawn (the bids on them go back to the bidders) and their own
   pending bids are returned to them, so that no card and no berry is left held somewhere.
2. Every card one of them holds today that came from another player, by a trade or a give, goes back to that
   player. A card passed between them first goes back to the last player who was not one of them. A card that
   came back to them some other way than a trade (bought at the auction house) is theirs. Cards already given
   away are not looked for.
   A card marked deleted that is still on one of their accounts is a card like the others: it is restored and
   goes back the same way. Marked deleted is what an admin reset does, and what the game does to a card it
   consumes (a collector recipe, the sleigh, a hunt); the database does not say which, so all of them go back,
   the ones sold to Buggy excepted. KEEP_DELETED=1 leaves them all deleted instead.
3. Every berry another player put in a trade with one of them is owed back, whatever came the other way. The
   five balances are one pot: when it cannot cover everything, everybody gets the same share of what they are
   owed.
4. The special and framed cards that are theirs move to KEEPER, the ones marked deleted included: those are
   restored first, unless they were sold to Buggy or KEEP_DELETED=1 was given. LEAVE_DELETED=venustoken
   (treasure names, comma separated) leaves theirs of those treasures deleted: spent tokens are not dropped
   again. The ones that came from another player still go back to that player.
5. What is left of the pot, and their event currency, goes to HEIR.
6. Every card they still hold is marked deleted, the special cards on KEEPER excepted.

Running it twice is harmless: the second time there is nothing left to move.
"""

import os
import sys
from collections import defaultdict

from currency_app.ledger import adjust_money
from currency_app.models import BerryTransaction
from django.db import transaction
from django.db.models import F, Q

from bd_models.models import Ball, BallInstance, BlacklistedID, Player, Special, Trade, TradeObject


def ids_of(name):
    return [int(part) for part in os.environ.get(name, "").replace(" ", "").split(",") if part]


WATCHED_IDS = ids_of("IDS")
KEEPER_ID = (ids_of("KEEPER") or [0])[0]
HEIR_ID = (ids_of("HEIR") or [0])[0]
SKIP_IDS = set(ids_of("SKIP"))
APPLY = os.environ.get("APPLY", "") == "1"
KEEP_DELETED = os.environ.get("KEEP_DELETED", "") == "1"
LEAVE_DELETED = {name.strip().lower() for name in os.environ.get("LEAVE_DELETED", "").split(",") if name.strip()}
NOTE = "Scam restitution"

if not WATCHED_IDS or not KEEPER_ID or not HEIR_ID:
    sys.exit("Give IDS=111,222 KEEPER=222 HEIR=999 (see the top of the script).")
if KEEPER_ID not in WATCHED_IDS:
    sys.exit("KEEPER must be one of IDS.")
if HEIR_ID in WATCHED_IDS:
    sys.exit("HEIR cannot be one of IDS.")


def say(text=""):
    print(text)


def restitution():
    by_discord = {player.discord_id: player for player in Player.objects.filter(discord_id__in=WATCHED_IDS)}
    for discord_id in WATCHED_IDS:
        if discord_id not in by_discord:
            say(f"!! {discord_id} has no player in the database, left out")
    if KEEPER_ID not in by_discord:
        sys.exit("KEEPER has no player in the database.")
    keeper = by_discord[KEEPER_ID]
    heir, _ = Player.objects.get_or_create(discord_id=HEIR_ID)
    watched = {player.pk: player for player in by_discord.values()}

    blacklisted_ids = set(BlacklistedID.objects.values_list("discord_id", flat=True))
    # a card is never handed back to a blacklisted player, one of the five or not, nor to a skipped one
    ring = set(watched) | set(
        Player.objects.filter(discord_id__in=blacklisted_ids | SKIP_IDS).values_list("pk", flat=True)
    )
    for discord_id in WATCHED_IDS:
        if discord_id in by_discord and discord_id not in blacklisted_ids:
            say(f"!! {discord_id} is not blacklisted: they can still move cards while this runs")

    discord_ids = {player.pk: player.discord_id for player in watched.values()}
    discord_ids[heir.pk] = heir.discord_id

    def discord_of(player_id):
        if player_id not in discord_ids:
            discord_ids[player_id] = (
                Player.objects.filter(pk=player_id).values_list("discord_id", flat=True).first() or 0
            )
        return discord_ids[player_id]

    ball_names = dict(Ball.objects.values_list("pk", "country"))
    special_names = dict(Special.objects.values_list("pk", "name"))

    def is_special(card):
        return bool(card.special_id) or (isinstance(card.extra_data, dict) and bool(card.extra_data.get("card")))

    def label(card):
        extra = card.extra_data if isinstance(card.extra_data, dict) else {}
        marks = []
        if card.special_id:
            marks.append(special_names.get(card.special_id, "special"))
        if extra.get("card"):
            marks.append(f"frame {extra.get('name') or extra.get('id') or ''}".strip())
        text = f"#{card.pk:X} {ball_names.get(card.ball_id, card.ball_id)}"
        return f"{text} [{', '.join(marks)}]" if marks else text

    # ── 1. auction house ─────────────────────────────────────────────────────────────────────────────────
    say("== 1. Auction house ==")
    try:
        from auction_house_app.models import AuctionListing, AuctionOffer, FeaturedAuction
    except Exception as error:  # the package is optional
        say(f"   not read: {error}")
    else:
        listings = AuctionListing.objects.filter(status=AuctionListing.Status.ACTIVE, seller_id__in=watched)
        for listing in listings.select_related("instance"):
            listing.status = AuctionListing.Status.CANCELLED
            listing.save(update_fields=["status"])
            BallInstance.all_objects.filter(pk=listing.instance_id).update(locked=None)
            say(f"   listing #{listing.pk} of {discord_of(listing.seller_id)} withdrawn: {label(listing.instance)}")
            for offer in AuctionOffer.objects.filter(listing=listing, status=AuctionOffer.Status.PENDING):
                adjust_money(
                    offer.buyer_id,
                    offer.amount,
                    reason=BerryTransaction.Reason.AUCTION_BID_REFUND,
                    description=f"Listing #{listing.pk} withdrawn by staff",
                    server_id=listing.server_id,
                )
                offer.status = AuctionOffer.Status.REFUNDED
                offer.save(update_fields=["status"])
                say(f"      bid of {offer.amount} returned to {discord_of(offer.buyer_id)}")
        for offer in AuctionOffer.objects.filter(status=AuctionOffer.Status.PENDING, buyer_id__in=watched):
            adjust_money(
                offer.buyer_id,
                offer.amount,
                reason=BerryTransaction.Reason.AUCTION_BID_REFUND,
                description=f"Bid on listing #{offer.listing_id} cancelled by staff",
            )
            offer.status = AuctionOffer.Status.CANCELLED
            offer.save(update_fields=["status"])
            say(f"   bid of {offer.amount} on listing #{offer.listing_id} returned to {discord_of(offer.buyer_id)}")
        for auction in FeaturedAuction.objects.filter(status=FeaturedAuction.Status.ACTIVE).filter(
            Q(creator_id__in=watched) | Q(current_bidder_id__in=watched)
        ):
            say(f"!! featured auction #{auction.pk} involves one of them and is still running: left alone")

    # ── 2. cards that came from another player ───────────────────────────────────────────────────────────
    held = list(BallInstance.all_objects.filter(player_id__in=watched, deleted=False).order_by("pk"))
    buried = []
    sold = set()
    if not KEEP_DELETED:
        buried = list(BallInstance.all_objects.filter(player_id__in=watched, deleted=True).order_by("pk"))
        try:
            from auction_house_app.models import DirectSaleRecord, HotelStock
        except Exception:
            pass
        else:
            pks = [card.pk for card in buried]
            sold = set(DirectSaleRecord.objects.filter(instance_id__in=pks).values_list("instance_id", flat=True))
            sold |= set(HotelStock.objects.filter(instance_id__in=pks).values_list("instance_id", flat=True))
            buried = [card for card in buried if card.pk not in sold]
    moves = defaultdict(list)
    items = (
        TradeObject.objects.filter(ballinstance_id__in=[card.pk for card in held + buried])
        .select_related("trade")
        .order_by("trade__date", "trade_id", "pk")
    )
    for item in items:
        trade = item.trade
        receiver = trade.player2_id if item.player_id == trade.player1_id else trade.player1_id
        moves[item.ballinstance_id].append((item.player_id, receiver))

    def came_from(card):
        """The last player outside the ring who gave this card into it, None when the card is theirs."""
        for giver, receiver in reversed(moves.get(card.pk, [])):
            if receiver not in ring:
                # it left them at that point: whatever brought it back since was not a trade
                return None
            if giver not in ring:
                return giver
        return None

    say()
    say("== 2. Cards going back to the player they came from ==")
    going_back = defaultdict(list)
    for card in held + buried:
        owner = came_from(card)
        if owner is not None:
            going_back[(card.player_id, owner)].append(card)
    returned = set()
    restored = 0
    per_owner = defaultdict(int)
    for (holder, owner), cards in sorted(going_back.items(), key=lambda pair: (discord_of(pair[0][1]), pair[0][0])):
        trade = Trade.objects.create(player1_id=holder, player2_id=owner)
        TradeObject.objects.bulk_create(
            [TradeObject(trade=trade, ballinstance=card, player_id=holder) for card in cards]
        )
        BallInstance.all_objects.filter(pk__in=[card.pk for card in cards]).update(
            player_id=owner, trade_player_id=holder, favorite=False, locked=None, deleted=False
        )
        returned.update(card.pk for card in cards)
        restored += sum(1 for card in cards if card.deleted)
        per_owner[owner] += len(cards)
        say(f"   {discord_of(holder)} -> {discord_of(owner)}: {len(cards)} card(s), trade #{trade.pk:X}")
        for card in cards:
            say(f"      {label(card)}{'  (was marked deleted, restored)' if card.deleted else ''}")
    say(f"   total: {len(returned)} card(s) to {len(per_owner)} player(s), {restored} of them restored")
    if sold:
        say(f"   {len(sold)} deleted card(s) were sold to Buggy: left deleted")
    if KEEP_DELETED:
        say("   KEEP_DELETED=1: the cards marked deleted were not looked at")

    # ── 3. berries owed ──────────────────────────────────────────────────────────────────────────────────
    say()
    say("== 3. Berries ==")
    owed = defaultdict(int)
    for trade in Trade.objects.filter(Q(player1_id__in=watched) | Q(player2_id__in=watched)).filter(
        Q(player1_money__gt=0) | Q(player2_money__gt=0)
    ):
        for giver, receiver, amount in (
            (trade.player1_id, trade.player2_id, trade.player1_money),
            (trade.player2_id, trade.player1_id, trade.player2_money),
        ):
            if amount and receiver in watched and giver not in ring:
                owed[giver] += amount

    pot = 0
    for player in watched.values():
        balance = Player.objects.values_list("money", flat=True).get(pk=player.pk)
        say(f"   {player.discord_id} holds {balance}")
        if balance:
            adjust_money(
                player.pk, -balance, reason=BerryTransaction.Reason.ADMIN_ADJUST, description=f"{NOTE}: taken back"
            )
        pot += balance
    total_owed = sum(owed.values())
    say(f"   pot: {pot}, owed to {len(owed)} player(s): {total_owed}")
    if total_owed > pot:
        say(f"   the pot does not cover it: everybody gets {pot / total_owed:.2%} of what they are owed")
    paid = 0
    for giver, amount in sorted(owed.items(), key=lambda pair: -pair[1]):
        share = amount if total_owed <= pot else amount * pot // total_owed
        if share:
            adjust_money(
                giver, share, reason=BerryTransaction.Reason.ADMIN_ADJUST, description=f"{NOTE}: berries returned"
            )
        paid += share
        say(f"   {discord_of(giver)} is owed {amount}, gets {share}")
    left = pot - paid
    if left:
        adjust_money(heir.pk, left, reason=BerryTransaction.Reason.ADMIN_ADJUST, description=f"{NOTE}: what was left")
    say(f"   paid back: {paid}. Left for {HEIR_ID}: {left} berries")

    # ── 4. their own special cards, to the keeper ────────────────────────────────────────────────────────
    say()
    say(f"== 4. Their own special and framed cards, moved to {KEEPER_ID} ==")
    theirs = [card for card in held if card.pk not in returned]
    kept = [card for card in theirs if is_special(card)]
    # theirs too, marked deleted: brought back so they are dropped with the rest
    dug_up = [card for card in buried if card.pk not in returned and is_special(card)]
    left_deleted = [card for card in dug_up if card.ball.country.lower() in LEAVE_DELETED]
    dug_up = [card for card in dug_up if card.ball.country.lower() not in LEAVE_DELETED]
    kept += dug_up
    moving = defaultdict(list)
    for card in kept:
        if card.player_id != keeper.pk:
            moving[card.player_id].append(card)
    for holder, cards in moving.items():
        trade = Trade.objects.create(player1_id=holder, player2_id=keeper.pk)
        TradeObject.objects.bulk_create(
            [TradeObject(trade=trade, ballinstance=card, player_id=holder) for card in cards]
        )
        BallInstance.all_objects.filter(pk__in=[card.pk for card in cards]).update(
            player_id=keeper.pk, trade_player_id=holder
        )
    BallInstance.all_objects.filter(pk__in=[card.pk for card in kept]).update(
        favorite=False, locked=None, deleted=False
    )
    for card in kept:
        mark = ", was marked deleted, restored" if card.deleted else ""
        say(f"   {label(card)}  (from {discord_of(card.player_id)}{mark})")
    say(f"   total: {len(kept)} card(s) on {KEEPER_ID}, {len(dug_up)} of them restored, ready for dropinv")
    if left_deleted:
        names = ", ".join(sorted({card.ball.country for card in left_deleted}))
        say(f"   {len(left_deleted)} deleted card(s) of {names} left deleted (LEAVE_DELETED)")

    # ── 5. event currency ────────────────────────────────────────────────────────────────────────────────
    say()
    say(f"== 5. Event currency, passed to {HEIR_ID} ==")
    event_given = []
    try:
        from eventpass_app import wallet
        from eventpass_app.models import PassWallet, PassWalletEntry
    except Exception as error:
        say(f"   not read: {error}")
    else:
        totals = defaultdict(int)
        names = {}
        for purse in PassWallet.objects.filter(player_id__in=watched, balance__gt=0).select_related("event_pass"):
            amount = purse.balance
            wallet.adjust(
                purse.player_id,
                purse.event_pass_id,
                -amount,
                reason=PassWalletEntry.Reason.ADMIN,
                description=f"{NOTE}: taken back",
            )
            wallet.adjust(
                heir.pk,
                purse.event_pass_id,
                amount,
                reason=PassWalletEntry.Reason.ADMIN,
                description=f"{NOTE}: from {discord_of(purse.player_id)}",
            )
            # "earned" is what the event's leaderboard reads: a confiscation is not something the heir earned
            PassWallet.objects.filter(player_id=heir.pk, event_pass_id=purse.event_pass_id).update(
                earned=F("earned") - amount
            )
            totals[purse.event_pass_id] += amount
            names[purse.event_pass_id] = f"{purse.event_pass.name} ({purse.event_pass.currency_name})"
            say(f"   {discord_of(purse.player_id)}: {amount} of {names[purse.event_pass_id]}")
        for pass_id, amount in totals.items():
            say(f"   total for {HEIR_ID}: {amount} of {names[pass_id]}")
            event_given.append(f"{amount} of {names[pass_id]}")
        if not totals:
            say("   none")

    # ── 6. the rest of their inventory ───────────────────────────────────────────────────────────────────
    say()
    say("== 6. Everything else they hold, marked deleted ==")
    kept_ids = {card.pk for card in kept}
    doomed = [card for card in theirs if card.pk not in kept_ids]
    BallInstance.all_objects.filter(pk__in=[card.pk for card in doomed]).update(deleted=True, locked=None)
    counts = defaultdict(int)
    for card in doomed:
        counts[card.player_id] += 1
    for holder, count in counts.items():
        say(f"   {discord_of(holder)}: {count} card(s)")
    say(f"   total: {len(doomed)} card(s)")

    say()
    say("== Summary ==")
    say(f"   Treasures returned to their owner: {len(returned)}, to {len(per_owner)} player(s)")
    say(f"      of which were marked deleted and restored: {restored}")
    say(f"   Berries returned: {paid} of {total_owed} owed, to {len(owed)} player(s)")
    say(f"   Given to {HEIR_ID}: {left} berries" + "".join(f", {line}" for line in event_given))
    say(f"   Treasures deleted: {len(doomed)}")
    say(f"   Left in the inventory of {KEEPER_ID}: {len(kept)} treasure(s), {len(dug_up)} of them restored")
    by_kind = defaultdict(int)
    for card in kept:
        by_kind[label(card).split(" ", 1)[1]] += 1
    for kind, count in sorted(by_kind.items()):
        say(f"      {count} x {kind}")
    remaining = BallInstance.all_objects.filter(player_id__in=watched, deleted=False).exclude(pk__in=kept_ids)
    if remaining.exists():
        say(f"!! {remaining.count()} card(s) still on their accounts that this run did not expect")

    # read back from the database rather than from what this run meant to do: it is what dropinv will find
    say()
    say(f"== Inventory of {KEEPER_ID} after this run ==")
    inventory = list(BallInstance.objects.filter(player_id=keeper.pk).order_by("ball__country", "pk"))
    for card in inventory:
        say(f"   {label(card)}  ATK {card.attack_bonus:+d}%  HP {card.health_bonus:+d}%")
    say(f"   total: {len(inventory)} treasure(s)")


with transaction.atomic():
    say("APPLYING: this is written to the database" if APPLY else "DRY RUN: nothing is written (APPLY=1 to write)")
    say()
    restitution()
    if not APPLY:
        transaction.set_rollback(True)
say()
say("Done, written." if APPLY else "Dry run over, the database is as it was.")

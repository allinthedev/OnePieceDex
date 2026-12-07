from django.core.management.base import BaseCommand

from anticheat_app.detection import scan


class Command(BaseCommand):
    help = "Look for players fed by accounts they own, and write the cases the Suspicions page lists."

    def handle(self, *args, **options) -> None:
        result = scan()
        self.stdout.write(
            f"{result.open_cases} case(s) to review: {result.created} new, {result.reopened} reopened, "
            f"{result.removed} no longer found, {result.closed} closed because the player is blacklisted. "
            f"{result.seconds:.1f} s."
        )

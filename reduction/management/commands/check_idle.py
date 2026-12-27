import sys

from django.core.management.base import BaseCommand

from reduction.models import ReductionPeriod

# EX_TEMPFAIL, with which a pre-update command tells Watchtower to skip the update for now
BUSY = 75


class Command(BaseCommand):
    help = f"Exit with code {BUSY} while a reduction is running, e.g. to keep an update from killing it."

    def handle(self, *args, **options):
        running = ReductionPeriod.objects.filter(status="RUNNING").select_related("site")
        if running:
            self.stdout.write("Running: " + ", ".join(f"{p.site.name} {p.date}" for p in running))
            sys.exit(BUSY)
        self.stdout.write("No reduction is running.")

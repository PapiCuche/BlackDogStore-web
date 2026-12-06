"""
Trade-in v2 · F — purge the private photos of assessments cancelled more than N days ago.

Dry run by default: it says how many it would purge. With `--apply` their objects leave the private storage and each
row records when (its hash stays: what was valued). It also retries the withdrawn photos whose object a failed delete
left behind: a row is marked purged only once its object is gone. Idempotent; meant for a nightly cron (its line,
with its own GO).
"""
from django.core.management.base import BaseCommand

from store import trade_in_photos


class Command(BaseCommand):
    help = 'Purga las fotos de evaluaciones de parte de pago anuladas hace más de N días (simulación por omisión).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=30)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, days, apply, **options):
        count = trade_in_photos.purge(days=max(1, days), apply=apply)
        verb = 'purgadas' if apply else 'por purgar (simulación; --apply para purgar)'
        self.stdout.write(f'TRADE_IN_PHOTOS_PURGE {count} foto(s) {verb}.')

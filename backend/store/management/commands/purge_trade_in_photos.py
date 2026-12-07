"""
Trade-in photo retention (docs/politica-conservacion-fotos-parte-de-pago.md) — purge the private photos of trade-in
assessments cancelled at least N days ago (90 by default, never fewer) that were NEVER approved.

Dry run by default: it says how many it would purge. With `--apply` their objects leave the private storage and each
row records when (its hash stays: what was valued). It also retries the withdrawn photos whose object a failed delete
left behind: a row is marked purged only once its object is gone. Never an assessment that was ever approved (itself
or any of its quotes), never one under an evidence hold (`hold_trade_in_evidence`). One run at a time: a second one
exits with code 75 and does nothing. Idempotent; meant for a nightly cron (its line, with its own GO).
"""
from django.core.management.base import BaseCommand, CommandError

from store import trade_in_photos

RC_BUSY = 75


class Command(BaseCommand):
    help = ('Purga las fotos de evaluaciones de parte de pago anuladas hace al menos N días y nunca aprobadas '
            '(simulación por omisión; --apply para purgar). Nunca toca una evaluación aprobada ni una con la '
            'evidencia retenida. Una sola pasada a la vez: otra en curso sale con código 75.')

    def add_arguments(self, parser):
        parser.add_argument(
            '--days', type=int, default=trade_in_photos.RETENTION_DAYS,
            help=(f'Días desde la anulación (por omisión y como mínimo {trade_in_photos.RETENTION_DAYS}). Un plazo '
                  f'legal o contractual más largo prevalece sobre el interno: pásalo aquí. Uno menor se rechaza.'))
        parser.add_argument('--apply', action='store_true', help='Purga de verdad (sin esto, sólo cuenta).')

    def handle(self, *args, days, apply, **options):
        if days < trade_in_photos.RETENTION_DAYS:
            raise CommandError(f'--days {days} no se admite: la conservación mínima es de '
                               f'{trade_in_photos.RETENTION_DAYS} días (un plazo legal o contractual mayor prevalece).')
        try:
            count = trade_in_photos.purge(days=days, apply=apply)
        except trade_in_photos.PurgeBusy as exc:
            raise CommandError(f'TRADE_IN_PHOTOS_PURGE {exc}', returncode=RC_BUSY) from None
        verb = 'purgadas' if apply else 'por purgar (simulación; --apply para purgar)'
        self.stdout.write(f'TRADE_IN_PHOTOS_PURGE {count} foto(s) {verb}.')

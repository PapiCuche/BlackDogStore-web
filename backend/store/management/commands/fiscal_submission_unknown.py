"""
SUNAT G5 — the uncertain send as a status, in both directions. A dry run unless `--apply`.

    python manage.py fiscal_submission_unknown --mark   [--apply]
    python manage.py fiscal_submission_unknown --unmark [--apply]

Procedure: docs/despliegue-produccion.md §6.1.3h.

`--mark`, AFTER the switch to the release that knows `submission_unknown` (until it runs, a legacy uncertain row
reads «Error de envío: se reintenta…» in the accounting views): every document without a verdict whose
send is uncertain (its last attempt was transmitted without a usable answer, or was abandoned past
`STALE_ATTEMPT_MINUTES`) gets the status. The same rule this release applies the moment somebody asks to send it;
this does it for every row at once, so the accounting and the panel say «incierto» before anyone clicks. Each row is
re-read and re-checked under its lock. Running it twice marks nothing the second time.

`--unmark`, for a code-only rollback to a release that does not know `submission_unknown` (its accounting would
answer HTTP 500 on such a row and its preflight would not see it), in this order: stop this release's backend (so it
writes no new one), run this as a one-off with THIS release's image, then start the previous release. Every
`submission_unknown` goes back to `submission_error`. Nothing is lost: that release reads the doubt from the same last attempt. Migration 0200's
reverse does the same for a schema rollback.

Writes only `status` and `updated_at`. Talks to no one, prints no identifier: only counts.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from store.fiscal_services import submission_uncertainty
from store.models import FiscalDocument, FiscalDocumentStatus

#: A verdict from SUNAT, or the status already: nothing to mark.
_SETTLED = (FiscalDocumentStatus.ACCEPTED, FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION,
            FiscalDocumentStatus.REJECTED, FiscalDocumentStatus.SUBMISSION_UNKNOWN)


def _uncertain_pks() -> list[int]:
    candidates = (FiscalDocument.objects.exclude(status__in=_SETTLED).filter(attempts__isnull=False)
                  .distinct().order_by('pk'))
    return [document.pk for document in candidates if submission_uncertainty(document)]


def _mark(pk: int) -> bool:
    with transaction.atomic():
        document = FiscalDocument.objects.select_for_update().get(pk=pk)
        if document.status in _SETTLED or not submission_uncertainty(document):
            return False
        FiscalDocument.objects.filter(pk=pk).update(
            status=FiscalDocumentStatus.SUBMISSION_UNKNOWN, updated_at=timezone.now())
        return True


class Command(BaseCommand):
    help = ('G5: --mark convierte cada envío incierto en «Envío con resultado incierto» (después del cambio de '
            'versión); --unmark lo devuelve a «Error de envío» (antes de volver atrás sólo con el código). '
            'Simulación salvo --apply.')

    def add_arguments(self, parser):
        parser.add_argument('--mark', action='store_true', help='Marcar los envíos inciertos.')
        parser.add_argument('--unmark', action='store_true', help='Devolverlos a «Error de envío».')
        parser.add_argument('--apply', action='store_true', help='Escribir. Sin esto sólo cuenta.')

    def handle(self, *args, **options):
        if options['mark'] == options['unmark']:
            raise CommandError('Indique exactamente uno: --mark o --unmark.')
        apply = options['apply']
        if options['mark']:
            pks = _uncertain_pks()
            done = sum(_mark(pk) for pk in pks) if apply else len(pks)
            verb = 'marcados como envío incierto' if apply else 'se marcarían como envío incierto'
        else:
            rows = FiscalDocument.objects.filter(status=FiscalDocumentStatus.SUBMISSION_UNKNOWN)
            done = (rows.update(status=FiscalDocumentStatus.SUBMISSION_ERROR, updated_at=timezone.now())
                    if apply else rows.count())
            verb = 'devueltos a error de envío' if apply else 'se devolverían a error de envío'
        self.stdout.write(f'{done} comprobante(s) {verb}.')
        if not apply:
            self.stdout.write('Simulación: no se escribió nada. Repita con --apply para aplicarlo.')

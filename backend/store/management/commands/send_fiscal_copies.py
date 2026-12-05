"""
FISCAL-MAIL-COPY — send the internal copies of settled electronic documents that have not gone yet.

    python manage.py send_fiscal_copies [--company <slug|id>] [--since AAAA-MM-DD] [--dry-run] [--limit 200]

Three things, in this order:

  1. CATCH UP. A settled production document, or an accepted void communication (RA), of a company with
     a copy address and NO `copy` row (the
     process died before the row was written, or writing it failed) gets one — only if it was settled
     inside the window: from `--since` (default: the last 3 days, `fiscal_mail_copy.DEFAULT_CATCH_UP_DAYS`)
     and never before the company configured the address (`fiscal_copy_email_set_at`). Configuring an
     address does not mail the years before it; the manual resend is there for an older document.
  2. SEND what is queued: the boletas of an accepted daily summary are only queued by the summary poll.
  3. RETRY automatic copies that failed (fewer than five attempts). A manual resend that failed is not
     retried: the person saw it fail.

Each row goes to the recipient sealed when it was written (the address configured then); a company that
cleared the setting since gets a SKIPPED row («correo de copia retirado»), never a guess. Safe to run twice at once (each row is claimed while it is sent). It is
at least once: see `fiscal_mail_copy`. It never raises for one bad row. No timer is installed for it.
"""
from datetime import datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from store import fiscal_mail_copy
from store.models import Company, FiscalDocumentMailDelivery as Delivery


class Command(BaseCommand):
    help = 'Envía y reintenta las copias internas de comprobantes electrónicos liquidados ante SUNAT.'

    def add_arguments(self, parser):
        parser.add_argument('--company', help='Slug o id de la empresa. Sin él, todas.')
        parser.add_argument('--since', help='AAAA-MM-DD: desde cuándo buscar comprobantes sin copia '
                                            f'(por defecto, los últimos {fiscal_mail_copy.DEFAULT_CATCH_UP_DAYS} días).')
        parser.add_argument('--dry-run', action='store_true', help='Sólo cuenta; no crea ni envía nada.')
        parser.add_argument('--limit', type=int, default=200)

    def handle(self, *args, **options):
        company = self._company(options.get('company'))
        since = self._since(options.get('since'))
        limit = max(1, options['limit'])

        found = fiscal_mail_copy.missing_copies(company=company, since=since)
        missing = {'documents': found['documents'][:limit], 'voids': found['voids'][:limit]}
        missing_count = len(missing['documents']) + len(missing['voids'])
        if options['dry_run']:
            due = fiscal_mail_copy.due_for_retry(company=company).count()
            self.stdout.write(f'Copias de comprobantes: {missing_count} sin copia, {due} por enviar o reintentar '
                              f'(simulación: no se creó ni envió nada).')
            return

        created = fiscal_mail_copy.create_missing(missing) if missing_count else []
        due = list(fiscal_mail_copy.due_for_retry(company=company).values_list('pk', flat=True)[:limit])
        ids = list(dict.fromkeys(created + due))[:limit]
        sent = failed = skipped = 0
        for delivery_id in ids:
            try:
                row = fiscal_mail_copy.attempt(delivery_id)
            except Exception as exc:  # noqa: BLE001 — one row never stops the pass
                failed += 1
                self.stderr.write(f'copia {delivery_id}: {type(exc).__name__}')
                continue
            if row is None:
                continue
            if row.status == Delivery.Status.SENT:
                sent += 1
            elif row.status == Delivery.Status.SKIPPED:
                skipped += 1
            else:
                failed += 1
        self.stdout.write(
            f'Copias de comprobantes: {missing_count} sin copia, {len(ids)} por enviar, {sent} enviadas, '
            f'{failed} fallidas, {skipped} omitidas.')

    @staticmethod
    def _company(raw):
        if not raw:
            return None
        raw = str(raw).strip()
        company = Company.objects.filter(slug=raw).first() or (
            Company.objects.filter(pk=int(raw)).first() if raw.isdigit() else None)
        if company is None:
            raise CommandError(f'No existe la empresa «{raw}».')
        return company

    @staticmethod
    def _since(raw):
        if not raw:
            return None
        try:
            day = datetime.strptime(str(raw).strip(), '%Y-%m-%d').date()
        except ValueError:
            raise CommandError('--since debe ser una fecha AAAA-MM-DD.') from None
        return timezone.make_aware(datetime.combine(day, time.min))

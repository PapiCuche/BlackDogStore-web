"""
FISCAL-MAIL-COPY — retry the internal copies of settled electronic documents that did not go.

    python manage.py send_fiscal_copies [--company <slug|id>] [--dry-run] [--limit 200]

The first attempt happens right after the transaction that settles the document. This is everything
else: a copy whose attempt failed (the mail server was down) and one left pending because the process
died before trying. Pending or failed, fewer than five attempts (`fiscal_mail_copy.MAX_ATTEMPTS`).

The address is read from the company's settings at the moment of sending: a company that removed it
since gets a SKIPPED row, never a guess. Safe to run twice at once (each row is locked while it is sent).
It never sends a copy that already went and never raises for one bad row. No timer is installed for it.
"""
from django.core.management.base import BaseCommand, CommandError

from store import fiscal_mail_copy
from store.models import Company, FiscalDocumentMailDelivery as Delivery


class Command(BaseCommand):
    help = 'Reintenta las copias internas de comprobantes electrónicos pendientes o fallidas.'

    def add_arguments(self, parser):
        parser.add_argument('--company', help='Slug o id de la empresa. Sin él, todas.')
        parser.add_argument('--dry-run', action='store_true', help='Sólo cuenta; no envía nada.')
        parser.add_argument('--limit', type=int, default=200)

    def handle(self, *args, **options):
        company = None
        if options.get('company'):
            raw = str(options['company']).strip()
            company = Company.objects.filter(slug=raw).first() or (
                Company.objects.filter(pk=int(raw)).first() if raw.isdigit() else None)
            if company is None:
                raise CommandError(f'No existe la empresa «{raw}».')

        ids = list(fiscal_mail_copy.due_for_retry(company=company).values_list('pk', flat=True)
                   [: max(1, options['limit'])])
        if options['dry_run']:
            self.stdout.write(f'Copias de comprobantes: {len(ids)} por enviar (simulación: no se envió nada).')
            return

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
            f'Copias de comprobantes: {len(ids)} por enviar, {sent} enviadas, {failed} fallidas, {skipped} omitidas.')

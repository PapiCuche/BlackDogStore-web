"""
POS-CUSTOM-01 — may the code go back to a release that knows nothing of custom lines? (docs/adr-pos-custom-lines.md §7)

Read-only. The way back from 0218 is code only, and even that is safe only when nothing the previous release
would rebuild still depends on a custom line:

  * an UNSIGNED factura or boleta (or note) of a sale with custom lines: the previous release would sign it
    with its system product's generic name and the unit `NIU`, and the typed description would be gone from
    the legal document. Sign it (or void it) first;
  * a role that still grants `sales.pos.custom_lines`: revoke it first, so nobody types a line meanwhile.

EXIT CODE is the gate: 0 when the way back is clear; 2 otherwise, with the counts and the document ids. It prints
ids and counts only — never a description, which may carry a customer's data — so its output may go into a
deployment log.
"""
from django.core.management.base import BaseCommand, CommandError

from store.models import CompanyRole, FiscalDocument, OrderItem

CAPABILITY = 'sales.pos.custom_lines'


class Command(BaseCommand):
    help = 'Read-only gate before rolling the code back past POS-CUSTOM-01.'

    def handle(self, *args, **options):
        orders = (OrderItem.objects.exclude(line_kind=OrderItem.LINE_CATALOG)
                  .values_list('order_id', flat=True).distinct())
        unsigned = list(FiscalDocument.objects.filter(order_id__in=orders, signed_xml='')
                        .order_by('pk').values_list('pk', flat=True))
        roles = sorted(role.pk for role in CompanyRole.objects.all() if CAPABILITY in (role.capabilities or []))
        lines = OrderItem.objects.exclude(line_kind=OrderItem.LINE_CATALOG).count()
        self.stdout.write(f'custom_lines={lines} unsigned_documents={len(unsigned)} roles_with_capability={len(roles)}')
        if unsigned:
            self.stdout.write(f'unsigned_document_ids={unsigned}')
        if roles:
            self.stdout.write(f'role_ids={roles}')
        if unsigned or roles:
            raise CommandError(
                'POS-CUSTOM-01: la vuelta atrás de código no es segura todavía. Revoca el permiso de los roles '
                'listados y firma (o anula) los comprobantes listados; después vuelve a ejecutar esta orden.',
                returncode=2,
            )
        self.stdout.write('CUSTOM_LINE_ROLLBACK_OK')


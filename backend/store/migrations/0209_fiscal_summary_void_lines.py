"""
FISCAL-ANNUL-01 · PR-5 — a boleta is voided by the daily summary with condition 3 («anulado», RS 097-2012 art. 14.2,
Catálogo 19), and an annulment request can point at that line.

Schema only, no data:
- `fiscal_summary_one_active_per_document` (one live line per boleta) becomes TWO partial unique indexes: one live
  line that INFORMS the boleta (condition 1, or 2) and one live line that VOIDS it (condition 3); plus a CHECK that
  the condition is 1, 2 or 3. Every line in production today is condition 1, so the new indexes hold at once. That
  a void line exists only once the boleta's condition-1 line is in an ACCEPTED summary is the service's rule, under
  the boleta's lock (a constraint cannot read another table's status).
- `FiscalAnnulmentRequest.summary_line` (nullable) and the `rc_void` mechanism; the «one artifact» CHECK covers the
  three artifacts.

NUMBERED 0209 and depending on master's leaf 0205: 0206, 0207 and 0208 are the trade-in stack's (unmerged, linear
after 0205). Whichever reaches master first, the other re-points its dependency at merge time, so the store graph
keeps ONE leaf.

CODE-ONLY ROLLBACK: the previous release ignores the column and never writes condition 3. SCHEMA REVERSE restores the
single «one live line» index, which a boleta with a live void line would break: `refuse_reverse_with_void_lines`
refuses while one exists. Nothing is dropped but the new column. THE CHAIN'S GUARDS, CARRIED HERE TOO (see 0205),
after this node's own. In production, run with
`PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
"""


import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def refuse_reverse_with_void_lines(apps, schema_editor):
    """Reverse guard: the old single index cannot hold a boleta that is both informed and voided."""
    Line = apps.get_model('store', 'FiscalDailySummaryDocument')
    held = Line.objects.filter(superseded=False, condition_code='3').count()
    if held:
        raise RuntimeError(
            f'0209: hay {held} línea(s) vivas de baja de boletas (estado 3) en resúmenes diarios; el índice anterior '
            'no las admite. Vuelva atrás sólo con el código (la versión anterior ignora la columna y no escribe el '
            'estado 3).')


def refuse_reverse_with_annulments(apps, schema_editor):
    """Reverse guard: dropping the tables loses who asked to annul what, the decision and its steps."""
    Request = apps.get_model('store', 'FiscalAnnulmentRequest')
    held = Request.objects.count()
    if held:
        raise RuntimeError(
            f'0209: hay {held} solicitud(es) de anulación o ajuste registradas; la reversa perdería quién las pidió, '
            'la decisión y su historial. Vuelva atrás sólo con el código (la versión anterior ignora las tablas).')


def refuse_reverse_with_copies(apps, schema_editor):
    """Reverse guard: dropping the table loses the record of which documents were copied, and when."""
    Delivery = apps.get_model('store', 'FiscalDocumentMailDelivery')
    held = Delivery.objects.count()
    if held:
        raise RuntimeError(
            f'0209: hay {held} copia(s) de comprobantes por correo registradas; la reversa las perdería y '
            'borraría el correo de copia configurado. Vuelva atrás sólo con el código (la versión anterior ignora '
            'la columna y la tabla).')


def refuse_reverse_with_reviews(apps, schema_editor):
    """Reverse guard of the chain (0202), asked here before this node drops anything: see 0202."""
    FiscalAdministrativeReview = apps.get_model('store', 'FiscalAdministrativeReview')
    held = FiscalAdministrativeReview.objects.count()
    if held:
        raise RuntimeError(
            f'0209: hay {held} revisión(es) administrativa(s) de comprobantes con código 1033. Son registro '
            'append-only y se perderían: vuelva atrás sólo con el código (la versión anterior ignora las tablas) '
            'o expórtelas antes (docs/adr-fiscal-1033-review.md §6).')


def refuse_reverse_with_discarded_cdrs(apps, schema_editor):
    """Reverse guard of the chain (0200), asked here before this node drops anything: see 0200_fiscal_submission_unknown."""
    from django.db.models import Q

    FiscalSubmissionAttempt = apps.get_model('store', 'FiscalSubmissionAttempt')
    kept = FiscalSubmissionAttempt.objects.filter(
        Q(discarded_cdr__isnull=False) | ~Q(discarded_cdr_sha256='')).count()
    if kept:
        raise RuntimeError(
            f'0209: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard of the chain (0201), asked here before this node drops anything: see 0201_fiscal_credential."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0209: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas); la '
            'reversa de 0201 las destruiría. Antes, revócalas o descarta los borradores en Configuración › '
            'Credenciales SUNAT (docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0209: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0209: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0205_fiscal_annulment_request'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='fiscalannulmentrequest',
            name='fiscal_annulment_one_artifact',
        ),
        migrations.RemoveConstraint(
            model_name='fiscaldailysummarydocument',
            name='fiscal_summary_one_active_per_document',
        ),
        migrations.AddField(
            model_name='fiscalannulmentrequest',
            name='summary_line',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='annulment_requests', to='store.fiscaldailysummarydocument'),
        ),
        migrations.AlterField(
            model_name='fiscalannulmentrequest',
            name='mechanism',
            field=models.CharField(choices=[('ra', 'Comunicación de baja'), ('rc_void', 'Baja por resumen diario'), ('credit_note', 'Nota de crédito'), ('blocked', 'Sin ruta automática')], max_length=16),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('void_communication__isnull', False), ('credit_note__isnull', False), _negated=True), models.Q(('void_communication__isnull', False), ('summary_line__isnull', False), _negated=True), models.Q(('credit_note__isnull', False), ('summary_line__isnull', False), _negated=True)), name='fiscal_annulment_one_artifact'),
        ),
        migrations.AddConstraint(
            model_name='fiscaldailysummarydocument',
            constraint=models.UniqueConstraint(condition=models.Q(('superseded', False), ('condition_code__in', ['1', '2'])), fields=('document',), name='fiscal_summary_one_active_report_per_document'),
        ),
        migrations.AddConstraint(
            model_name='fiscaldailysummarydocument',
            constraint=models.UniqueConstraint(condition=models.Q(('superseded', False), ('condition_code', '3')), fields=('document',), name='fiscal_summary_one_active_void_per_document'),
        ),
        migrations.AddConstraint(
            model_name='fiscaldailysummarydocument',
            constraint=models.CheckConstraint(condition=models.Q(('condition_code__in', ['1', '2', '3'])), name='fiscal_summary_condition_code_valid'),
        ),
        # On reverse these run first, bottom to top: quote tickets, trade-in tickets, 0201's credentials, 0200's
        # discarded CDRs, 0202's reviews, 0203's copies, 0205's requests, then this node's void lines. Only then is
        # the old single index restored.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_void_lines),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_annulments),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_copies),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_reviews),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_discarded_cdrs),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_fiscal_credentials),
        # Second to last.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_trade_in_tickets),
        # Last: on reverse it runs FIRST, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_quote_tickets),
    ]

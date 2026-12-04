"""
SUNAT 1033 — the administrative review of a document SUNAT answered 1033 for (docs/adr-fiscal-1033-review.md).

Schema, additive: the tables `store_fiscaladministrativereview` and `store_fiscaladministrativereviewevidence`,
with their constraints. No data. Nothing reads them to decide anything fiscal: the review never changes a document's
status, never sends and never frees a number.

DEPENDS ON 0201 (`0201_fiscal_credential`, G6-1), so the store graph keeps ONE leaf: this node.

CODE-ONLY ROLLBACK: the previous release ignores both tables; the reviews stay stored.

SCHEMA REVERSE (`migrate store 0201_fiscal_credential`) drops every review and its evidence rows (the files in the
private storage would be left without a row). `refuse_reverse_with_reviews` refuses while any review exists.

THE CHAIN'S GUARDS, CARRIED HERE TOO. A deeper reverse (to 0200 or 0199) undoes this node first, then 0201, then
0200. Each of them refuses on its own guard; refused there, the chain would stop half reversed with this node's
tables already gone. So this node asks every question of the chain BEFORE undoing anything of its own. On reverse,
in this order: quote tickets (last operation, as every node since 0189), trade-in tickets (second to last, as every
node since 0199_trade_in_quote_print), 0201's SUNAT credentials, 0200's discarded CDRs, then its own reviews, and only
then the tables are dropped. In production, run with `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def refuse_reverse_with_reviews(apps, schema_editor):
    """Reverse guard: dropping the tables would lose every administrative review and its evidence rows."""
    FiscalAdministrativeReview = apps.get_model('store', 'FiscalAdministrativeReview')
    held = FiscalAdministrativeReview.objects.count()
    if held:
        raise RuntimeError(
            f'0202: hay {held} revisión(es) administrativa(s) de comprobantes con código 1033. Son registro '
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
            f'0202: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard of the chain (0201), asked here before this node drops anything: see 0201_fiscal_credential."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0202: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas); la '
            'reversa de 0201 las destruiría. Antes, revócalas o descarta los borradores en Configuración › '
            'Credenciales SUNAT (docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0202: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0202: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0201_fiscal_credential'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='FiscalAdministrativeReview',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sequence', models.PositiveIntegerField()),
                ('outcome', models.CharField(choices=[('other_document', 'SUNAT tiene otro comprobante con este número'), ('same_document', 'SUNAT tiene este mismo comprobante'), ('inconclusive', 'No concluyente')], max_length=20)),
                ('accountant_name', models.CharField(max_length=150)),
                ('accountant_registration', models.CharField(blank=True, default='', max_length=60)),
                ('portal_result', models.TextField(max_length=2000)),
                ('notes', models.TextField(blank=True, default='', max_length=2000)),
                ('document_status', models.CharField(max_length=24)),
                ('reviewed_by_name', models.CharField(max_length=150)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='store.company')),
                ('corrects', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='corrected_by', to='store.fiscaladministrativereview')),
                ('document', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='administrative_reviews', to='store.fiscaldocument')),
                ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Revisión administrativa (1033)',
                'verbose_name_plural': 'Revisiones administrativas (1033)',
                'ordering': ['document', 'sequence'],
            },
        ),
        migrations.CreateModel(
            name='FiscalAdministrativeReviewEvidence',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('storage_key', models.CharField(max_length=300, unique=True)),
                ('mime_type', models.CharField(max_length=40)),
                ('byte_size', models.PositiveIntegerField()),
                ('sha256', models.CharField(max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='store.company')),
                ('review', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='evidence', to='store.fiscaladministrativereview')),
            ],
            options={
                'verbose_name': 'Evidencia de revisión administrativa',
                'verbose_name_plural': 'Evidencias de revisión administrativa',
                'ordering': ['review', 'pk'],
            },
        ),
        migrations.AddConstraint(
            model_name='fiscaladministrativereview',
            constraint=models.UniqueConstraint(fields=('document', 'sequence'), name='fiscal_review_unique_sequence'),
        ),
        migrations.AddConstraint(
            model_name='fiscaladministrativereview',
            constraint=models.CheckConstraint(condition=models.Q(('outcome__in', ['other_document', 'same_document', 'inconclusive'])), name='fiscal_review_outcome_valid'),
        ),
        migrations.AddConstraint(
            model_name='fiscaladministrativereview',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('accountant_name', ''), _negated=True), models.Q(('portal_result', ''), _negated=True)), name='fiscal_review_accountant_and_portal_required'),
        ),
        migrations.AddConstraint(
            model_name='fiscaladministrativereview',
            constraint=models.CheckConstraint(condition=models.Q(('sequence__gte', 1)), name='fiscal_review_sequence_positive'),
        ),
        # On reverse these run first, bottom to top: quote tickets, trade-in tickets, 0201's credentials, 0200's
        # discarded CDRs, then this node's own reviews. Only then are the tables dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_reviews),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_discarded_cdrs),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_fiscal_credentials),
        # Second to last.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_trade_in_tickets),
        # Last: on reverse it runs FIRST, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_quote_tickets),
    ]

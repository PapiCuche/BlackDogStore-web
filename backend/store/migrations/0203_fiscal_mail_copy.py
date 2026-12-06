"""
FISCAL-MAIL-COPY — the internal copy of each settled electronic document, by e-mail.

Schema, additive: the columns `store_companysettings.fiscal_copy_email` (empty by default, with a database default so
the previous release can still insert settings rows) and `fiscal_copy_email_set_at` (nullable), and the table `store_fiscaldocumentmaildelivery` (the outbox of
copies of settled documents and accepted void communications: the recipient sealed with the secret store, its mask
and keyed digest — never the address in clear). No data.

DEPENDS ON 0202 (`0202_fiscal_administrative_review`), so the store graph keeps ONE leaf: this node.

CODE-ONLY ROLLBACK: the previous release ignores the column and the table.

SCHEMA REVERSE (`migrate store 0202_fiscal_administrative_review`) drops the configured copy addresses and the history
of copies: `refuse_reverse_with_copies` refuses while any copy row exists.

THE CHAIN'S GUARDS, CARRIED HERE TOO (see 0202). On reverse, in this order: quote tickets (last operation), trade-in
tickets (second to last), 0201's SUNAT credentials, 0200's discarded CDRs, 0202's administrative reviews, then this
node's own copies; only then is anything undone. In production, run with
`PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
"""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def refuse_reverse_with_copies(apps, schema_editor):
    """Reverse guard: dropping the table loses the record of which documents were copied, and when."""
    Delivery = apps.get_model('store', 'FiscalDocumentMailDelivery')
    held = Delivery.objects.count()
    if held:
        raise RuntimeError(
            f'0203: hay {held} copia(s) de comprobantes por correo registradas; la reversa las perdería y '
            'borraría el correo de copia configurado. Vuelva atrás sólo con el código (la versión anterior ignora '
            'la columna y la tabla).')


def refuse_reverse_with_reviews(apps, schema_editor):
    """Reverse guard of the chain (0202), asked here before this node drops anything: see 0202."""
    FiscalAdministrativeReview = apps.get_model('store', 'FiscalAdministrativeReview')
    held = FiscalAdministrativeReview.objects.count()
    if held:
        raise RuntimeError(
            f'0203: hay {held} revisión(es) administrativa(s) de comprobantes con código 1033. Son registro '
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
            f'0203: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard of the chain (0201), asked here before this node drops anything: see 0201_fiscal_credential."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0203: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas); la '
            'reversa de 0201 las destruiría. Antes, revócalas o descarta los borradores en Configuración › '
            'Credenciales SUNAT (docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0203: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0203: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0202_fiscal_administrative_review'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='companysettings',
            name='fiscal_copy_email',
            field=models.EmailField(blank=True, db_default='', default='', max_length=254),
        ),
        migrations.AddField(
            model_name='companysettings',
            name='fiscal_copy_email_set_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='FiscalDocumentMailDelivery',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('copy', 'Copia automática'), ('copy_manual', 'Copia reenviada a mano')], default='copy', max_length=16)),
                ('status', models.CharField(choices=[('pending', 'Pendiente'), ('sent', 'Enviada'), ('failed', 'Fallida'), ('skipped', 'Omitida')], db_index=True, default='pending', max_length=16)),
                ('recipient_masked', models.CharField(blank=True, max_length=254)),
                ('recipient_digest', models.CharField(blank=True, max_length=64)),
                ('sealed_recipient', models.TextField(blank=True, editable=False)),
                ('seal_id', models.UUIDField(default=uuid.uuid4, editable=False)),
                ('attachments', models.JSONField(blank=True, default=list)),
                ('attempts', models.PositiveSmallIntegerField(default=0)),
                ('claimed_at', models.DateTimeField(blank=True, null=True)),
                ('last_error', models.CharField(blank=True, max_length=300)),
                ('sent_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='store.company')),
                ('document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mail_deliveries', to='store.fiscaldocument')),
                ('void_communication', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='mail_deliveries', to='store.fiscalvoidcommunication')),
                ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Copia de comprobante por correo',
                'verbose_name_plural': 'Copias de comprobantes por correo',
                'ordering': ['-pk'],
                'indexes': [models.Index(fields=['company', 'status'], name='store_fisca_company_ac7cc2_idx')],
                'constraints': [models.UniqueConstraint(condition=models.Q(('kind', 'copy')), fields=('document',), name='fiscal_mail_one_automatic_copy_per_document'), models.UniqueConstraint(condition=models.Q(('kind', 'copy')), fields=('void_communication',), name='fiscal_mail_one_automatic_copy_per_void'), models.CheckConstraint(condition=models.Q(models.Q(('document__isnull', False), ('void_communication__isnull', True)), models.Q(('document__isnull', True), ('void_communication__isnull', False)), _connector='OR'), name='fiscal_mail_one_target')],
            },
        ),
        # On reverse these run first, bottom to top: quote tickets, trade-in tickets, 0201's credentials, 0200's
        # discarded CDRs, 0202's reviews, then this node's own copies. Only then is anything undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_copies),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_reviews),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_discarded_cdrs),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_fiscal_credentials),
        # Second to last.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_trade_in_tickets),
        # Last: on reverse it runs FIRST, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_quote_tickets),
    ]

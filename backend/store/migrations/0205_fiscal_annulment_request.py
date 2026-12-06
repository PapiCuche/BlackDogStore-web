"""
FISCAL-ANNUL-01 — requests to annul or adjust an issued electronic document (docs/adr-fiscal-anulaciones-ajustes.md §4).

Schema, additive: the tables `store_fiscalannulmentrequest` (the request, its frozen decision, the RA or credit note it
created through the existing services) and `store_fiscalannulmentevent` (its steps, append-only). No data is copied.

THE CAPABILITY `sales.fiscal.annul` (owner, 2026-12-05) is an EXPLICIT grant (`capabilities.EXPLICIT_GRANT_CODES`): no
preset holds it — not `Administrador`, never `Ventas` by itself —, so at first only the platform master, who holds
every capability as today; whoever holds it may hand it on. FRESH-INSTALL REPAIR, the one 0157, 0163 and 0201 do:
0061 builds the seeded `Administrador` from the LIVE catalogue, so on a fresh install it already holds the code when
this node runs. No role of a real database can hold it before this node (the code did not exist), so `strip` only
undoes that live read, and only on a database nobody works in yet (no `Membership`). Its reverse is a no-op.

DEPENDS ON 0203 (`0203_fiscal_mail_copy`). Numbered 0205 because the trade-in branch `feat/tradein-tariff-ops` holds
`0204_trade_in_tariff_ops` (not merged yet): whichever of the two reaches master second re-points its dependency on
the other (merge migration or renumber), so the store graph keeps ONE leaf.

CODE-ONLY ROLLBACK: the previous release ignores both tables. The RA and the credit notes a request created stay
what they are (ordinary `FiscalVoidCommunication` and `FiscalDocument` rows), with their own screens.

SCHEMA REVERSE drops the requests and their history: `refuse_reverse_with_annulments` refuses while any request
exists. THE CHAIN'S GUARDS, CARRIED HERE TOO (see 0203): on reverse, in this order, quote tickets, trade-in tickets,
0201's SUNAT credentials, 0200's discarded CDRs, 0202's reviews, 0203's copies, then this node's requests; only then is
anything undone. In production, run with `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

CODE = 'sales.fiscal.annul'
#: The preset 0061 rebuilds from the live catalogue (FROZEN, as in 0061).
ADMIN_SLUG = 'administrador'


def strip(apps, schema_editor):
    """A fresh install's seeded Administrador loses the code 0061 gave it by reading the live catalogue."""
    CompanyRole = apps.get_model('store', 'CompanyRole')
    Membership = apps.get_model('store', 'Membership')

    if Membership.objects.exists():
        # Somebody works in this database: whoever holds the code was given it on purpose.
        return
    stripped = 0
    for role in CompanyRole.objects.filter(slug=ADMIN_SLUG).iterator():
        held = frozenset(role.capabilities or [])
        if CODE not in held:
            continue
        role.capabilities = sorted(held - {CODE})
        role.save(update_fields=['capabilities', 'updated_at'])
        stripped += 1
    if stripped:
        print(f'\n  FISCAL-ANNUL-01 — {stripped} rol(es) de instalación nueva sin «Anular o ajustar comprobantes»')


def refuse_reverse_with_annulments(apps, schema_editor):
    """Reverse guard: dropping the tables loses who asked to annul what, the decision and its steps."""
    Request = apps.get_model('store', 'FiscalAnnulmentRequest')
    held = Request.objects.count()
    if held:
        raise RuntimeError(
            f'0205: hay {held} solicitud(es) de anulación o ajuste registradas; la reversa perdería quién las pidió, '
            'la decisión y su historial. Vuelva atrás sólo con el código (la versión anterior ignora las tablas).')


def refuse_reverse_with_copies(apps, schema_editor):
    """Reverse guard: dropping the table loses the record of which documents were copied, and when."""
    Delivery = apps.get_model('store', 'FiscalDocumentMailDelivery')
    held = Delivery.objects.count()
    if held:
        raise RuntimeError(
            f'0205: hay {held} copia(s) de comprobantes por correo registradas; la reversa las perdería y '
            'borraría el correo de copia configurado. Vuelva atrás sólo con el código (la versión anterior ignora '
            'la columna y la tabla).')


def refuse_reverse_with_reviews(apps, schema_editor):
    """Reverse guard of the chain (0202), asked here before this node drops anything: see 0202."""
    FiscalAdministrativeReview = apps.get_model('store', 'FiscalAdministrativeReview')
    held = FiscalAdministrativeReview.objects.count()
    if held:
        raise RuntimeError(
            f'0205: hay {held} revisión(es) administrativa(s) de comprobantes con código 1033. Son registro '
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
            f'0205: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard of the chain (0201), asked here before this node drops anything: see 0201_fiscal_credential."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0205: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas); la '
            'reversa de 0201 las destruiría. Antes, revócalas o descarta los borradores en Configuración › '
            'Credenciales SUNAT (docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0205: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0205: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0203_fiscal_mail_copy'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='FiscalAnnulmentRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('environment', models.CharField(choices=[('beta', 'Pruebas (SUNAT beta)'), ('production', 'Producción')], max_length=16)),
                ('intent', models.CharField(max_length=24)),
                ('reason_text', models.CharField(max_length=100)),
                ('request_key', models.CharField(max_length=64)),
                ('mechanism', models.CharField(choices=[('ra', 'Comunicación de baja'), ('credit_note', 'Nota de crédito'), ('blocked', 'Sin ruta automática')], max_length=16)),
                ('decision_rule', models.CharField(max_length=8)),
                ('decision_inputs', models.JSONField(default=dict)),
                ('note_reason_code', models.CharField(blank=True, default='', max_length=2)),
                ('blocker_code', models.CharField(blank=True, default='', max_length=40)),
                ('blocker_detail', models.CharField(blank=True, default='', max_length=500)),
                ('intervention_code', models.CharField(blank=True, default='', max_length=40)),
                ('status', models.CharField(choices=[('solicitada', 'Solicitada'), ('validacion_pendiente', 'Validación pendiente'), ('lista_para_envio', 'Lista para envío'), ('enviada', 'Enviada'), ('pendiente_respuesta', 'Pendiente de respuesta'), ('aceptada', 'Aceptada por SUNAT'), ('rechazada', 'Rechazada por SUNAT'), ('incierta', 'Resultado incierto'), ('requiere_intervencion', 'Requiere intervención'), ('descartada', 'Descartada')], default='solicitada', max_length=24)),
                ('sunat_code', models.CharField(blank=True, default='', max_length=10)),
                ('sunat_message', models.CharField(blank=True, default='', max_length=500)),
                ('requested_by_name', models.CharField(max_length=150)),
                ('closed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('branch', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='store.branch')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='store.company')),
                ('credit_note', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='store.fiscaldocument')),
                ('document', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='annulment_requests', to='store.fiscaldocument')),
                ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('void_communication', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='annulment_requests', to='store.fiscalvoidcommunication')),
            ],
            options={
                'verbose_name': 'Solicitud de anulación o ajuste',
                'verbose_name_plural': 'Solicitudes de anulación o ajuste',
                'ordering': ['-pk'],
            },
        ),
        migrations.CreateModel(
            name='FiscalAnnulmentEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sequence', models.PositiveIntegerField()),
                ('from_status', models.CharField(blank=True, default='', max_length=24)),
                ('to_status', models.CharField(max_length=24)),
                ('actor_name', models.CharField(blank=True, default='', max_length=150)),
                ('detail', models.JSONField(default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='store.fiscalannulmentrequest')),
            ],
            options={
                'ordering': ['request', 'sequence'],
            },
        ),
        migrations.AddIndex(
            model_name='fiscalannulmentrequest',
            index=models.Index(fields=['company', 'status'], name='store_fisca_company_1bb2f7_idx'),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentrequest',
            constraint=models.UniqueConstraint(fields=('company', 'environment', 'request_key'), name='fiscal_annulment_idempotent_request'),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentrequest',
            constraint=models.UniqueConstraint(condition=models.Q(('status__in', ['solicitada', 'validacion_pendiente', 'lista_para_envio', 'enviada', 'pendiente_respuesta', 'incierta'])), fields=('document',), name='fiscal_annulment_one_open_per_document'),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('mechanism', 'blocked'), models.Q(('blocker_code', ''), _negated=True)), models.Q(models.Q(('mechanism', 'blocked'), _negated=True), ('blocker_code', '')), _connector='OR'), name='fiscal_annulment_blocked_has_a_reason'),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentrequest',
            constraint=models.CheckConstraint(condition=models.Q(('void_communication__isnull', False), ('credit_note__isnull', False), _negated=True), name='fiscal_annulment_one_artifact'),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('request_key', ''), _negated=True), models.Q(('reason_text', ''), _negated=True)), name='fiscal_annulment_key_and_reason_required'),
        ),
        migrations.AddConstraint(
            model_name='fiscalannulmentevent',
            constraint=models.UniqueConstraint(fields=('request', 'sequence'), name='fiscal_annulment_event_unique_sequence'),
        ),
        migrations.RunPython(strip, migrations.RunPython.noop),
        # On reverse these run first, bottom to top: quote tickets, trade-in tickets, 0201's credentials, 0200's
        # discarded CDRs, 0202's reviews, 0203's copies, then this node's requests. Only then is anything undone.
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

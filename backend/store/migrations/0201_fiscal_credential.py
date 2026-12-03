"""
G6 — the company's own SUNAT identity (docs/adr-g6-fiscal-credentials-per-company.md §3, §8).

Schema, additive: the table `store_fiscalcredential` and its constraints. No data: nothing is copied from the
integrations console or from the `FISCAL_*` variables (that is `manage.py fiscal_credentials_from_installation`, a
manual procedure with its own GO). With `FISCAL_COMPANY_CREDENTIALS_ENABLED` off (the default) nothing reads it.

DEPENDS ON 0200 (#467, G5, `0200_fiscal_submission_unknown`), so the store graph keeps ONE leaf: this node. It was
written on 0199 while #467 was open and re-pointed when #467 reached master.

0200's REVERSE GUARD, CARRIED HERE TOO (review of #478). A reverse to 0199 undoes this node first (dropping
`store_fiscalcredential`) and only then reaches 0200, whose reverse refuses while a discarded CDR is kept as
evidence. Refused there, the chain would stop half reversed: the credentials table already gone. So this node runs
the same question (`refuse_reverse_with_discarded_cdrs`, its 0200 copy) on reverse BEFORE undoing anything of its
own: right before its own guard in the list, which on reverse runs after the quote and trade-in guards and before the
table is dropped. `test_sunat_g6_decisions.SubmissionUnknownGuardTest` pins it on every node that depends on 0200.

P6 — ONE RUC, ONE ACTIVE ISSUING COMPANY (owner, 2026-11-30). Before anything else this node AUDITS the companies:
two active companies with the same non-blank RUC stop it (`refuse_duplicate_active_rucs`), with a message that names
no company and no RUC and a query for the operator. It never fixes data: merging, deactivating or editing a
company is the owner's decision. Production was audited read-only on 2026-11-30: one company with a RUC, no
duplicates. The constraint itself is `fiscal_credential_one_active_per_ruc` on the new table (cannot collide at
creation); the companies' records are guarded by the application, under a lock (`fiscal_credentials.claim_ruc_problem`)
— not by an index on `store_company`, whose `tax_id` is free text that test fixtures and historical rows share.

FRESH-INSTALL REPAIR (data), the one 0157, 0163 and 0194 do: 0061 builds the seeded `Administrador` from the LIVE
catalogue, so on a fresh install it already holds `sales.fiscal.credentials.view` / `.manage` (explicit grants) when this
node runs. No role of a real database can hold them before this node (the codes did not exist), so `strip` only undoes
that live read, and only on a database nobody works in yet (no `Membership`). Its reverse is a no-op.

CODE-ONLY ROLLBACK: the previous release ignores the table. With the switch on and companies issuing with their own
versions, going back leaves those companies unable to issue (refused by the RUC check), never issuing with somebody
else's identity.

SCHEMA REVERSE destroys every stored version. `refuse_reverse_with_fiscal_credentials` refuses while any row still
holds sealed secrets: revoke them first from the panel. Then, as every node since 0189 / 0199, the trade-in ticket
guard and the quote ticket guard, last. In production, run with
`PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
"""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models

#: The explicit grants this node introduces (FROZEN: `capabilities.FISCAL_CREDENTIAL_CODES` today).
CODES = frozenset({'sales.fiscal.credentials.view', 'sales.fiscal.credentials.manage'})
#: The preset 0061 rebuilds from the live catalogue (FROZEN, as in 0061).
ADMIN_SLUG = 'administrador'


def refuse_duplicate_active_rucs(apps, schema_editor):
    """P6 audit: stop if two ACTIVE companies share a non-blank RUC (trimmed). Never changes a row."""
    from collections import Counter

    Company = apps.get_model('store', 'Company')
    counts = Counter((value or '').strip()
                     for value in Company.objects.filter(is_active=True).values_list('tax_id', flat=True))
    duplicated = {ruc: count for ruc, count in counts.items() if ruc and count > 1}
    if duplicated:
        raise RuntimeError(
            f'0201 se detiene: {len(duplicated)} RUC figura(n) en más de una empresa activa '
            f'({sum(duplicated.values())} empresas). Desde G6 (P6) un RUC es de una sola empresa activa por '
            'instalación. Esta migración no corrige datos: el propietario decide qué empresa conserva el RUC. Para '
            'verlas: SELECT id, slug, tax_id FROM store_company WHERE is_active AND btrim(tax_id) IN '
            "(SELECT btrim(tax_id) FROM store_company WHERE is_active AND btrim(tax_id) <> '' "
            'GROUP BY btrim(tax_id) HAVING count(*) > 1); — y vuelve a migrar '
            '(docs/adr-g6-fiscal-credentials-per-company.md §9, P6).')


def strip(apps, schema_editor):
    """A fresh install's seeded Administrador loses the two codes 0061 gave it by reading the live catalogue."""
    CompanyRole = apps.get_model('store', 'CompanyRole')
    Membership = apps.get_model('store', 'Membership')

    if Membership.objects.exists():
        # Somebody works in this database: whoever holds a code was given it on purpose.
        return
    stripped = 0
    for role in CompanyRole.objects.filter(slug=ADMIN_SLUG).iterator():
        held = frozenset(role.capabilities or [])
        if not held & CODES:
            continue
        role.capabilities = sorted(held - CODES)
        role.save(update_fields=['capabilities', 'updated_at'])
        stripped += 1
    if stripped:
        print(f'\n  G6 — {stripped} rol(es) de instalación nueva sin las credenciales SUNAT por empresa')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard: dropping the table destroys every company's stored SUNAT credentials. Refused while any version
    still holds sealed secrets (a draft or an active one)."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0201: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas). '
            'Antes de volver atrás, revócalas o descarta los borradores en Configuración › Credenciales SUNAT '
            '(docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_discarded_cdrs(apps, schema_editor):
    """Reverse guard of the chain (0200), asked here before this node drops anything: see 0200_fiscal_submission_unknown."""
    from django.db.models import Q

    FiscalSubmissionAttempt = apps.get_model('store', 'FiscalSubmissionAttempt')
    kept = FiscalSubmissionAttempt.objects.filter(
        Q(discarded_cdr__isnull=False) | ~Q(discarded_cdr_sha256='')).count()
    if kept:
        raise RuntimeError(
            f'0201: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0201: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0201: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0200_fiscal_submission_unknown'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # P6: audit before constraining. Forward only; nothing to undo.
        migrations.RunPython(refuse_duplicate_active_rucs, migrations.RunPython.noop),
        migrations.CreateModel(
            name='FiscalCredential',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('environment', models.CharField(choices=[('beta', 'Pruebas (SUNAT beta)'), ('production', 'Producción')], default='beta', max_length=16)),
                ('provider', models.CharField(choices=[('sunat_see', 'SUNAT · SEE del contribuyente')], default='sunat_see', max_length=32)),
                ('version', models.PositiveIntegerField()),
                ('status', models.CharField(choices=[('draft', 'Borrador'), ('active', 'Activa'), ('retired', 'Reemplazada'), ('revoked', 'Revocada')], default='draft', max_length=12)),
                ('ruc', models.CharField(max_length=11)),
                ('sol_user', models.CharField(max_length=64)),
                ('seal_id', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ('sealed_secrets', models.TextField(blank=True)),
                ('secret_meta', models.JSONField(blank=True, default=dict)),
                ('certificate_fingerprint', models.CharField(blank=True, max_length=64)),
                ('certificate_not_before', models.DateTimeField(blank=True, null=True)),
                ('certificate_not_after', models.DateTimeField(blank=True, null=True)),
                ('certificate_self_signed', models.BooleanField(blank=True, null=True)),
                ('certificate_ruc_in_subject', models.BooleanField(blank=True, null=True)),
                ('validated', models.BooleanField(default=False)),
                ('last_verified_at', models.DateTimeField(blank=True, null=True)),
                ('last_verified_status', models.CharField(blank=True, max_length=20)),
                ('last_verified_message', models.CharField(blank=True, max_length=300)),
                ('row_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('activated_at', models.DateTimeField(blank=True, null=True)),
                ('ended_at', models.DateTimeField(blank=True, null=True)),
                ('end_reason', models.CharField(blank=True, max_length=20)),
                ('activated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='fiscal_credentials', to='store.company')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('ended_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Credencial fiscal de empresa',
                'verbose_name_plural': 'Credenciales fiscales de empresa',
                'constraints': [models.UniqueConstraint(fields=('company', 'environment', 'version'), name='fiscal_credential_unique_version'), models.UniqueConstraint(condition=models.Q(('status', 'active')), fields=('company', 'environment'), name='fiscal_credential_one_active'), models.UniqueConstraint(condition=models.Q(('status', 'draft')), fields=('company', 'environment'), name='fiscal_credential_one_draft'), models.UniqueConstraint(condition=models.Q(('status', 'active')), fields=('ruc', 'environment'), name='fiscal_credential_one_active_per_ruc'), models.CheckConstraint(condition=models.Q(('status__in', ['draft', 'active', 'retired', 'revoked'])), name='fiscal_credential_status_valid'), models.CheckConstraint(condition=models.Q(('environment__in', ['beta', 'production'])), name='fiscal_credential_environment_valid'), models.CheckConstraint(condition=models.Q(('provider__in', ['sunat_see'])), name='fiscal_credential_provider_valid'), models.CheckConstraint(condition=models.Q(('status__in', ['draft', 'active']), ('sealed_secrets', ''), _connector='OR'), name='fiscal_credential_ended_without_secrets')],
            },
        ),
        migrations.RunPython(strip, migrations.RunPython.noop),
        # 0200's guard, before anything of this node is undone (on reverse: after the two chain guards and this
        # node's own, before the table is dropped).
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_discarded_cdrs),
        # On reverse these run first, in this order: quote tickets, trade-in tickets, then the credentials.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_fiscal_credentials),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_trade_in_tickets),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_quote_tickets),
    ]

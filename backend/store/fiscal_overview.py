"""
Configuración › Integraciones › SUNAT — ONE picture of SUNAT for one company, read from the backend.

    GET /api/admin/fiscal-overview/?company=<id>     PLATFORM MASTER only; reads only

There is one SUNAT integration. It has two layers that already existed and are NOT duplicated here:

- the installation's console (`integrations`, provider `sunat`): environment BETA/PRODUCCIÓN, enable,
  pause, connection test; its credentials are the ones the owner typed in Integraciones › SUNAT;
- each company's own versions (G6, `fiscal_credentials`): what issuing reads once
  `FISCAL_COMPANY_CREDENTIALS_ENABLED` is on. They are filled FROM the console's credentials
  (`fiscal_credentials.import_from_installation`), never typed twice.

This module only DESCRIBES both, with the company's series and the preflight, so the panel shows one state.
It changes nothing and sends nothing to SUNAT. WHAT NEVER LEAVES IT: a secret. Credentials appear as
«configured yes/no», a masked SOL user and the certificate's public facts; preflight lines are the
preflight's own sentences, which carry no secret.

Every label says exactly what is true: a DRAFT is never «active», BETA is never «production», and the
environment issuing would use is the one `fiscal_config.resolve_environment` returns, or its refusal.
"""
from __future__ import annotations

from . import fiscal_config, fiscal_credentials, fiscal_preflight
from .models import FiscalEnvironment, FiscalSeries


def _mask(value) -> str:
    return fiscal_credentials._mask(str(value or ''))


def _console(owner: bool) -> dict:
    """
    The installation's SUNAT console as the overview shows it: state and public facts, no secret. Its RUC and
    masked SOL user only when `owner` (the company shown owns them): whose they are is no other company's business.
    """
    from .integrations import registry, service

    provider = registry.get(fiscal_config.CONSOLE_PROVIDER)
    active = service.row(provider.id)
    draft = service.row(provider.id, None, service.DRAFT)
    row = active or draft
    return {
        'state': service.state(provider.id),
        'source': service.source(provider.id),
        'configured': active is not None,
        'has_draft': draft is not None,
        'enabled': bool(active and active.enabled),
        'paused': bool(active and active.enabled and active.paused),
        'environment': fiscal_config.console_environment(active.public) if active is not None else None,
        'draft_environment': fiscal_config.console_environment(draft.public) if draft is not None else None,
        'ruc': str((row.public if row else {}).get('ruc') or '').strip() if owner else '',
        'sol_user': _mask((row.public if row else {}).get('sol_user')) if owner else '',
        'last_tested_at': row.last_tested_at.isoformat() if row and row.last_tested_at else None,
        'last_test_status': row.last_test_status if row else '',
        'last_test_message': row.last_test_message if row else '',
    }


def _effective(company) -> dict:
    """
    The environment issuing would use for `company` right now, or why it would refuse (fails closed), and
    whether issuing is switched on at all (`fiscal_config.fiscal_enabled`: the console's «enabled», else
    `FISCAL_ENABLED`). Off, nothing is issued whatever the environment says.
    """
    enabled = fiscal_config.fiscal_enabled()
    try:
        return {'environment': fiscal_config.resolve_environment(company), 'problem': '', 'issuing_enabled': enabled}
    except fiscal_config.FiscalConfigError as exc:
        return {'environment': None, 'problem': str(exc), 'issuing_enabled': enabled}


def _issuing_source(company, environment) -> str:
    """
    Whose credentials issuing would read in `environment`: `company` (its own ACTIVE version, G6 on),
    `installation` (the console's / `FISCAL_*`, only for the owner of their RUC) or `none`.
    """
    owner = fiscal_config.owns_installation_credentials(company)
    if not fiscal_config.company_credentials_enabled():
        return 'installation' if owner else 'none'
    if fiscal_credentials.active_for(company, environment) is not None:
        return 'company'
    return 'installation' if owner else 'none'


def _series(company, environment) -> list[dict]:
    rows = (FiscalSeries.objects.filter(company=company, environment=environment)
            .select_related('branch').order_by('document_type', 'series'))
    return [{'document_type': row.document_type, 'document_label': row.get_document_type_display(),
             'series': row.series, 'next_number': row.next_number, 'is_active': row.is_active,
             'branch': row.branch.name if row.branch_id else None} for row in rows]


def _preflight(company, environment) -> dict:
    checks = fiscal_preflight.run(company, target=environment)
    return {'verdict': fiscal_preflight.verdict(checks),
            'checks': [{'level': c.level, 'area': c.area, 'detail': c.detail} for c in checks]}


def overview(company, *, now=None) -> dict:
    owner = fiscal_config.owns_installation_credentials(company)
    # The installation's credentials are opened once per request, not once per environment.
    source = fiscal_credentials._load_source() if owner else (None, '')
    environments = []
    for environment, label in FiscalEnvironment.choices:
        review = fiscal_credentials.installation_review(company, environment, now=now, source=source)
        active = fiscal_credentials.active_for(company, environment)
        draft = fiscal_credentials.FiscalCredential.objects.filter(
            company=company, environment=environment, status=fiscal_credentials.DRAFT).first()
        review.pop('draft', None)
        review.pop('active', None)
        environments.append({
            'environment': environment, 'label': label,
            'own_active': fiscal_credentials.describe_row(active),
            'own_draft': fiscal_credentials.describe_row(draft),
            'import': review,
            'issuing_source': _issuing_source(company, environment),
            'series': _series(company, environment),
            'preflight': _preflight(company, environment),
        })
    return {
        'company': {'id': company.pk, 'name': company.name, 'slug': company.slug,
                    'ruc': (company.tax_id or '').strip(),
                    'has_valid_ruc': bool(fiscal_credentials._company_ruc(company)),
                    'installation_owner': owner},
        'console': _console(owner),
        'switches': {
            'production_enabled': fiscal_config.production_enabled(),
            'consult_enabled': fiscal_config.fiscal_consult_enabled(),
            'company_credentials_enabled': fiscal_config.company_credentials_enabled(),
        },
        'effective': _effective(company),
        'environments': environments,
    }

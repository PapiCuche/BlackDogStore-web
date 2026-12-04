"""
SUNAT C3b, owner decision D1 — what «Emitir» on an already-paid order would be, told to the screen BEFORE it is done.

Read only. It reserves no number, signs nothing and returns no secret: the issuing company's name and RUC (staff who
may issue already see them on every receipt), the SUNAT environment the server operates for that company, the
document type, the series that would be used, and whether it can be issued now and why not. The server decides again
on the POST, inside the operation; this only lets the person confirm what they are about to do.
"""
from __future__ import annotations

from . import fiscal_config
from .models import FiscalDocumentStatus, FiscalEnvironment

#: What each environment means for the person about to issue. No company-specific wording.
NOTICE = {
    FiscalEnvironment.BETA: ('BETA (pruebas de SUNAT): comprobante de prueba, sin validez tributaria; no '
                             'reemplaza a un comprobante real.'),
    FiscalEnvironment.PRODUCTION: ('PRODUCCIÓN: el comprobante es REAL ante SUNAT, gasta un correlativo de '
                                   'producción y no se puede deshacer (sólo anular con nota o baja).'),
    'production_unavailable': ('PRODUCCIÓN elegida, pero no disponible para esta empresa ahora: no se emite, ni '
                               'en producción ni en BETA.'),
}
LABEL = {
    FiscalEnvironment.BETA: 'BETA',
    FiscalEnvironment.PRODUCTION: 'PRODUCCIÓN',
    'production_unavailable': 'PRODUCCIÓN no disponible',
}


def issue_context(company, order) -> dict:
    from .fiscal_services import (
        RECEIPT_TYPE_TO_DOCUMENT_TYPE, FiscalError, _refuse_rehearsal_payment, original_fiscal_documents,
    )
    from .models import FiscalDocumentType

    problems: list[str] = []
    document_type = RECEIPT_TYPE_TO_DOCUMENT_TYPE.get(order.receipt_type)
    if document_type is None:
        problems.append('Esta venta no pide boleta ni factura electrónica.')
    if not order.paid or order.status != order.Status.PAID:
        problems.append('Sólo se emite comprobante de una venta pagada.')
    if not fiscal_config.fiscal_enabled():
        problems.append('La emisión fiscal no está habilitada.')
    if fiscal_config.new_documents_paused():
        problems.append(fiscal_config.PAUSED)

    try:
        environment = fiscal_config.resolve_environment(company)
    except fiscal_config.FiscalConfigError as exc:
        environment = ''
        try:
            if fiscal_config.intended_environment() == FiscalEnvironment.PRODUCTION:
                environment = 'production_unavailable'     # never shown as BETA
        except fiscal_config.FiscalConfigError:
            pass
        problems.append(str(exc))

    series = None
    if environment in (FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION) and document_type:
        try:
            series = fiscal_config.resolve_series(
                company, branch=order.fulfillment_branch, document_type=document_type).series
        except fiscal_config.FiscalConfigError as exc:
            problems.append(str(exc))
        try:
            if fiscal_config.fiscal_enabled():                         # «disabled» is said once, above
                fiscal_config.resolve_credentials(company, signing=True)   # never kept nor returned
        except fiscal_config.FiscalConfigError as exc:
            problems.append(str(exc))
        try:
            _refuse_rehearsal_payment(order, environment)            # H-11: a test payment is no real sale
        except FiscalError as exc:
            problems.append(str(exc))
    problems = list(dict.fromkeys(problems))                         # the same reason once

    existing = original_fiscal_documents(order).exclude(
        status=FiscalDocumentStatus.REJECTED).order_by('-pk').first()
    return {
        # The issuer before SUNAT is the legal name (razón social); the trade name helps recognise it.
        'company': {'name': company.name, 'legal_name': company.legal_name or company.name,
                    'tax_id': company.tax_id or ''},
        'environment': environment,
        'environment_label': LABEL.get(environment, ''),
        'environment_notice': NOTICE.get(environment, ''),
        'document_type': document_type or '',
        'document_label': dict(FiscalDocumentType.choices).get(document_type, '') if document_type else '',
        'series': series,
        'can_issue': not problems and series is not None and existing is None,
        'requires_confirmation': environment == FiscalEnvironment.PRODUCTION,
        'problems': problems,
        'document': ({'id': existing.pk, 'identifier': existing.document_id, 'environment': existing.environment}
                     if existing is not None else None),
    }

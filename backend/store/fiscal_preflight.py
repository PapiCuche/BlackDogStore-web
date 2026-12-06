"""
SUNAT-PREFLIGHT (FP-1): what stands between one company and issuing, in one read.

    python manage.py fiscal_preflight --company <slug> [--target beta|production] [--json]

`docs/sunat-estado-2026-11.md`, G4. One line per check, `GO`, `AVISO` or `NO-GO`, and
exit status 1 when any line says NO-GO, so that the production activation checklist
(section 6 of that document) has a machine answer for the items code can see.

WHAT IT NEVER DOES
------------------
- It writes nothing. It only reads rows and opens the sealed configuration in memory,
  the same way issuing does.
- It never talks to the network. Whether SUNAT accepts the SOL password, or whether the
  certificate is registered in SOL, cannot be known without asking SUNAT, so it is not
  claimed.
- It never prints a secret: not the SOL password, not the certificate password, not the
  private key. It does not print the SOL user or the credentials' RUC either. The RUC
  check says only whether they match the company.

`--target production` is NO-GO while the installation switch `FISCAL_PRODUCTION_ENABLED`
is off. With it on, a GO for production is what the console asks before a MASTER can switch
SUNAT to production (`fiscal_config.production_activation_problems`, C3).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .fiscal import rules
from .fiscal_config import (
    FiscalConfigError, fiscal_consult_enabled, fiscal_enabled, intended_environment, production_enabled,
)
from .models import (
    FISCAL_NOTE_TYPES, FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument, FiscalDocumentStatus,
    FiscalDocumentType, FiscalEnvironment, FiscalSeries, FiscalSubmissionAttempt, FiscalSummaryStatus,
    FiscalVoidCommunication, FiscalVoidStatus,
)

GO = 'GO'
WARN = 'AVISO'
NO_GO = 'NO-GO'

#: Factura and its linked notes: up to 3 calendar days from the day after issue
#: (RS 097-2012, art. 12.1 c), as worded by RS 000003-2023, art. 3). The warning comes one day earlier.
INVOICE_DEADLINE_DAYS = 3
INVOICE_WARNING_DAYS = 2
#: Boletas: the daily summary no later than the 7th calendar day after issue (RS 097-2012,
#: art. 21.1, as worded by RS 114-2019).
RECEIPT_DEADLINE_DAYS = 7
RECEIPT_WARNING_DAYS = 5
#: A summary in one of these states reached SUNAT, or may have: its boletas are informed
#: (or waiting on a verdict). GENERATED, SIGNED, SUBMISSION_ERROR and REJECTED inform nothing.
SUMMARY_REACHED_SUNAT = (
    FiscalSummaryStatus.SUBMITTED, FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION,
    FiscalSummaryStatus.SUBMISSION_UNKNOWN,
)
#: Certificate renewal takes time: under 60 days is worth knowing, under 30 blocks production.
CERT_WARNING_DAYS = 60
CERT_BLOCKING_DAYS = 30


@dataclass(frozen=True)
class Check:
    level: str
    area: str
    detail: str


def _credentials_for_diagnosis(credentials: dict | None = None, company=None,
                               target: str = FiscalEnvironment.BETA, *,
                               console_only: bool = False) -> tuple[dict | None, str, str]:
    """
    `(credentials, origin, problem)`: the configured credentials, read the way issuing
    reads them but WITHOUT the on/off switch, so a switched-off installation can still
    be diagnosed. Nothing of them leaves this module except yes/no answers and the
    certificate's public metadata.

    G6: with `FISCAL_COMPANY_CREDENTIALS_ENABLED` on, the company's own active version of
    `target` first; without one, the installation's only for the company of their RUC.
    `console_only`: the console asks about ITS OWN credentials (re-enabling or staying in
    production), never about a company's.
    """
    from . import fiscal_config

    if credentials is not None:
        # The draft a MASTER is about to activate: judged before it runs.
        return credentials, 'borrador de la consola', ''
    if company is not None and not console_only and fiscal_config.company_credentials_enabled():
        from . import fiscal_credentials

        own = fiscal_credentials.active_for(company, target)
        if own is not None:
            origin = f'credenciales propias de la empresa (versión {own.version})'
            try:
                return fiscal_credentials.open_for_issuing(own), origin, ''
            except FiscalConfigError as exc:
                return None, origin, str(exc)
        if not fiscal_config.owns_installation_credentials(company):
            return (None, 'credenciales por empresa',
                    fiscal_credentials.NO_OWN_CREDENTIALS.format(environment=target))
    active = fiscal_config._console_row()
    if active is not None:
        try:
            return fiscal_config._console_credentials(active), 'consola de integraciones', ''
        except FiscalConfigError as exc:
            return None, 'consola de integraciones', str(exc)
    ruc = (getattr(settings, 'FISCAL_SOL_RUC', '') or '').strip()
    user = (getattr(settings, 'FISCAL_SOL_USER', '') or '').strip()
    password = getattr(settings, 'FISCAL_SOL_PASSWORD', '') or ''
    if not (ruc and user and password):
        return None, 'variables del servidor', 'Faltan credenciales SOL en la configuración del servidor.'
    try:
        cert_pem, key_pem = fiscal_config._resolve_signing_material()
    except FiscalConfigError as exc:
        return None, 'variables del servidor', str(exc)
    return {'ruc': ruc, 'sol_user': user, 'sol_password': password,
            'cert_pem': cert_pem, 'key_pem': key_pem}, 'variables del servidor', ''


def _switch(target: str) -> list[Check]:
    """
    The on/off switch, the installation's production switch and the mode the console asks for.

    It never calls `resolve_environment`: the console asks this preflight before it lets
    production be chosen, so the answer cannot depend on production being chosen already.
    """
    checks = [Check(GO if fiscal_enabled() else WARN, 'interruptor',
                    'emisión encendida' if fiscal_enabled() else 'emisión apagada en este servidor')]
    try:
        intended = intended_environment()
    except FiscalConfigError as exc:
        return [*checks, Check(NO_GO, 'ambiente', str(exc))]
    if target == FiscalEnvironment.PRODUCTION:
        if production_enabled():
            checks.append(Check(GO, 'ambiente', 'la instalación permite producción (FISCAL_PRODUCTION_ENABLED)'))
        else:
            checks.append(Check(NO_GO, 'ambiente', (
                'FISCAL_PRODUCTION_ENABLED está apagado: producción exige el GO «GO activación SUNAT producción '
                '<empresa>» y que el operador lo encienda')))
        checks.append(Check(GO if intended == target else WARN, 'ambiente', (
            'la consola opera producción' if intended == target
            else 'la consola sigue en BETA: elegir producción en Integraciones › SUNAT es el último paso')))
    elif intended != target:
        checks.append(Check(NO_GO, 'ambiente', 'la consola opera producción: este servidor ya no opera BETA'))
    else:
        checks.append(Check(GO, 'ambiente', f'el servidor opera «{intended}»'))
    return checks


def _issuer(company) -> list[Check]:
    ruc = (company.tax_id or '').strip()
    checks = [Check(GO, 'emisor', 'RUC con formato válido') if rules.check_ruc(ruc)
              else Check(NO_GO, 'emisor', 'la empresa no tiene un RUC con formato válido')]
    checks.append(Check(GO, 'emisor', 'razón social registrada') if (company.legal_name or '').strip()
                  else Check(NO_GO, 'emisor', 'la empresa no tiene razón social'))
    return checks


def _issuer_problem_area(problem: str) -> str:
    """Which line a sentence of `fiscal_config.issuer_problems` belongs to."""
    if problem.startswith('La empresa'):
        return 'emisor'
    if problem.startswith('Las credenciales'):
        return 'credenciales'
    return 'certificado'


def _credentials_and_certificate(company, target: str, now, credentials: dict | None = None, *,
                                 console_only: bool = False) -> list[Check]:
    """
    The RUC, validity and RUC-in-subject rules are `fiscal_config.issuer_problems`, the
    same function that guards every signature (SUNAT-ISSUER-GATE): what this says NO-GO
    to is exactly what issuing would refuse. Only the extras live here: how many days
    are left, and whether the certificate is self-signed.
    """
    from cryptography import x509

    from .fiscal.certificate import (
        CertificateError, check_signing_pair, is_self_signed_pem, metadata_from_certificate, subject_values,
    )
    from .fiscal_config import _RUC_IN_TEXT, issuer_problems

    credentials, origin, problem = _credentials_for_diagnosis(credentials, company, target,
                                                              console_only=console_only)
    if credentials is None:
        return [Check(NO_GO, 'credenciales', f'{problem} (origen: {origin})')]
    checks = [Check(GO, 'credenciales', f'usuario y clave SOL configurados (origen: {origin})')]
    try:
        check_signing_pair(credentials['cert_pem'], credentials['key_pem'])
    except CertificateError as exc:
        return [*checks, Check(NO_GO, 'certificado', str(exc))]

    problems = issuer_problems(company, credentials, environment=target, signing=True, now=now)
    areas = {_issuer_problem_area(p) for p in problems}
    checks += [Check(NO_GO, _issuer_problem_area(p), p) for p in problems]
    if not areas & {'emisor', 'credenciales'}:
        checks.append(Check(GO, 'credenciales', 'el RUC de la Clave SOL es el de la empresa'))

    # `check_signing_pair` already proved that the PEM reads.
    meta = metadata_from_certificate(x509.load_pem_x509_certificate(credentials['cert_pem']))
    # Neither the subject nor the issuer is printed: they name people and other
    # companies. What the operator needs is the dates, a fingerprint to compare
    # with the file in hand, and whether the RUC is there (below).
    checks.append(Check(GO, 'certificado', (
        f'se lee y casa con su clave; vigente del {timezone.localtime(meta.not_before):%d/%m/%Y} '
        f'al {timezone.localtime(meta.not_after):%d/%m/%Y}, huella SHA-256 {meta.fingerprint_sha256[:16]}…')))

    production = target == FiscalEnvironment.PRODUCTION
    if meta.validity(now=now) == 'valid':
        days_left = (meta.not_after - now).days
        if days_left < CERT_BLOCKING_DAYS:
            checks.append(Check(NO_GO if production else WARN, 'certificado', f'vence en {days_left} días'))
        elif days_left < CERT_WARNING_DAYS:
            checks.append(Check(WARN, 'certificado', f'vence en {days_left} días'))
        else:
            checks.append(Check(GO, 'certificado', f'vigente por {days_left} días más'))

    if not production and is_self_signed_pem(credentials['cert_pem']):
        # In production `issuer_problems` already said NO-GO, with the same words.
        checks.append(Check(WARN, 'certificado', (
            'es autofirmado: sirve para BETA, no para producción (SUNAT exige uno emitido a nombre del RUC '
            'y registrado en SOL)')))

    ruc = (company.tax_id or '').strip()
    present = bool(ruc) and ruc in {token for value in subject_values(credentials['cert_pem'])
                                    for token in re.findall(_RUC_IN_TEXT, value)}
    if present:
        checks.append(Check(GO, 'certificado', 'RUC de la empresa presente en el certificado: sí'))
    elif not production:
        # In production `issuer_problems` already said NO-GO; BETA does not ask for it.
        checks.append(Check(WARN, 'certificado', (
            'RUC de la empresa presente en el certificado: no (BETA no lo exige; producción sí)')))
    checks.append(Check(WARN, 'certificado', (
        'el registro del certificado en SOL no se puede comprobar desde aquí: lo atestigua el propietario')))
    return checks


_NOUN = {
    FiscalDocumentType.INVOICE: 'factura', FiscalDocumentType.RECEIPT: 'boleta',
    FiscalDocumentType.CREDIT_NOTE: 'nota de crédito', FiscalDocumentType.DEBIT_NOTE: 'nota de débito',
}


def _series(company, target: str) -> list[Check]:
    """One active series per type, branch (or company) and environment; the same rule `resolve_series` applies."""
    checks = []
    active = list(FiscalSeries.objects.filter(company=company, environment=target, is_active=True)
                  .values_list('document_type', 'series', 'branch_id'))
    groups: dict[tuple, list[str]] = {}
    for document_type, series, branch_id in active:
        prefix = series[:1] if document_type in FISCAL_NOTE_TYPES else ''
        groups.setdefault((document_type, prefix, branch_id), []).append(series)
    for (document_type, prefix, branch_id), names in sorted(groups.items(), key=lambda g: (g[0][0], g[0][1], g[0][2] or 0)):
        if len(names) > 1:
            where = f'la sucursal {branch_id}' if branch_id else 'la empresa'
            checks.append(Check(NO_GO, 'series', (
                f'{len(names)} series de {_NOUN[document_type]}{" " + prefix if prefix else ""} activas en {where} '
                f'({", ".join(sorted(names))}): no hay regla para elegir')))
    # FISCAL-ANNUL-01 PR-6: a boleta's notes have their own B series (validation 2399). Missing is a warning: the
    # annulment of a delivered boleta is blocked (`boleta_note_series_missing`) until the MASTER creates it.
    for document_type, prefix in ((FiscalDocumentType.INVOICE, ''), (FiscalDocumentType.RECEIPT, ''),
                                  (FiscalDocumentType.CREDIT_NOTE, 'F'), (FiscalDocumentType.DEBIT_NOTE, 'F'),
                                  (FiscalDocumentType.CREDIT_NOTE, 'B'), (FiscalDocumentType.DEBIT_NOTE, 'B')):
        names = sorted({series for t, series, _b in active
                        if t == document_type and (not prefix or series.startswith(prefix))})
        noun = _NOUN[document_type] + {'': '', 'F': ' de factura', 'B': ' de boleta'}[prefix]
        if names:
            checks.append(Check(GO, 'series', f'{noun}: {", ".join(names)} ({target})'))
        else:
            # Production without a factura series is not an activation at all.
            blocking = target == FiscalEnvironment.PRODUCTION and document_type == FiscalDocumentType.INVOICE
            checks.append(Check(NO_GO if blocking else WARN, 'series',
                                f'sin serie de {noun} activa en «{target}»: no se emitirá'))
    return checks


def _queue(company, target: str, now) -> list[Check]:
    """What is waiting on SUNAT, and what is close to (or past) its legal deadline."""
    from .fiscal_services import STALE_ATTEMPT_MINUTES, submission_uncertainty

    checks = []
    today = timezone.localdate(now)
    documents = FiscalDocument.objects.filter(company=company, environment=target)
    production = target == FiscalEnvironment.PRODUCTION

    # G5 (0200): an uncertain send has its own status; a legacy SUBMISSION_ERROR row is
    # still read from its last attempt.
    errors = list(documents.filter(status__in=(FiscalDocumentStatus.SUBMISSION_ERROR,
                                               FiscalDocumentStatus.SUBMISSION_UNKNOWN))
                  .only('pk', 'status', 'document_type', 'series', 'issued_at'))
    uncertain_pks = {document.pk for document in errors if submission_uncertainty(document)}
    if errors:
        checks.append(Check(NO_GO if production else WARN, 'cola', (
            f'{len(errors)} comprobante(s) con error de envío o envío incierto; {len(uncertain_pks)} incierto(s): '
            f'se reconcilian por su CDR, no se reenvían')))
    attempts = FiscalSubmissionAttempt.objects.filter(
        document__company=company, document__environment=target, finished_at__isnull=True)
    stale = now - timedelta(minutes=STALE_ATTEMPT_MINUTES)
    abandoned_pks = set(attempts.filter(started_at__lt=stale).values_list('document_id', flat=True))
    # An abandoned send whose document is already in `errors` (turned `submission_unknown` when somebody asked to
    # send it or by `fiscal_submission_unknown --mark`, or left in `submission_error`) is counted there as
    # uncertain; only the rest (a document still `signed`) is reported here.
    abandoned = len(abandoned_pks - {document.pk for document in errors})
    running = attempts.filter(started_at__gte=stale).count()
    if abandoned:
        # The process died mid-send: SUNAT may have it. Same as an uncertain send.
        checks.append(Check(NO_GO if production else WARN, 'cola', (
            f'{abandoned} envío(s) abandonado(s) sin terminar: pudieron llegar a SUNAT, se reconcilian por su CDR')))
    if running:
        checks.append(Check(WARN, 'cola', f'{running} envío(s) en curso'))
    checks += _registered_elsewhere(documents, production)

    # Sent one by one: facturas and the notes of a factura. The 3 days run for every one without a verdict from
    # SUNAT, as `fiscal_production_state` counts them (G5, re-review of #467): not yet sent, refused before SUNAT
    # received it, and uncertain or abandoned too (if SUNAT never got it, it is late as well). The uncertain ones
    # are reported on their own line: their way out is the CDR, never a resend.
    individual = documents.filter(
        status__in=(FiscalDocumentStatus.PENDING, FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED,
                    FiscalDocumentStatus.SUBMISSION_ERROR, FiscalDocumentStatus.SUBMISSION_UNKNOWN),
    ).exclude(document_type=FiscalDocumentType.RECEIPT).exclude(
        document_type__in=FISCAL_NOTE_TYPES, series__startswith='B')
    doubtful = uncertain_pks | abandoned_pks
    late = soon = late_doubtful = soon_doubtful = 0
    for pk, issued_at in individual.values_list('pk', 'issued_at'):
        age = (today - timezone.localdate(issued_at)).days
        if age > INVOICE_DEADLINE_DAYS:
            if pk in doubtful:
                late_doubtful += 1
            else:
                late += 1
        elif age >= INVOICE_WARNING_DAYS:
            if pk in doubtful:
                soon_doubtful += 1
            else:
                soon += 1
    if late_doubtful:
        checks.append(Check(NO_GO if production else WARN, 'plazos', (
            f'{late_doubtful} factura(s) o nota(s) con envío incierto y más de {INVOICE_DEADLINE_DAYS} días: si '
            f'SUNAT no las recibió, están fuera del plazo; se consulta su constancia, no se reenvían')))
    if soon_doubtful:
        checks.append(Check(WARN, 'plazos', (
            f'{soon_doubtful} factura(s) o nota(s) con envío incierto a punto de vencer su plazo: consulte su '
            f'constancia; no se reenvían')))
    if late:
        checks.append(Check(NO_GO, 'plazos', (
            f'{late} factura(s) o nota(s) sin enviar con más de {INVOICE_DEADLINE_DAYS} días: fuera del plazo '
            f'(RS 097-2012, art. 12.1 c), texto de la RS 000003-2023; decisión del contador)')))
    if soon:
        checks.append(Check(WARN, 'plazos', f'{soon} factura(s) o nota(s) sin enviar a punto de vencer su plazo'))

    # Informed by the daily summary. A boleta counts as informed only when its live
    # summary line belongs to a summary that reached SUNAT (or may have): one that
    # is only generated or signed, or that failed before leaving, informs nothing.
    in_summary = FiscalDailySummaryDocument.objects.filter(
        superseded=False, summary__status__in=SUMMARY_REACHED_SUNAT).values('document_id')
    pending = documents.filter(
        document_type=FiscalDocumentType.RECEIPT,
        status__in=(FiscalDocumentStatus.PENDING, FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED),
    ).exclude(pk__in=in_summary)
    late = soon = 0
    for issued_at in pending.values_list('issued_at', flat=True):
        age = (today - timezone.localdate(issued_at)).days
        if age > RECEIPT_DEADLINE_DAYS:
            late += 1
        elif age >= RECEIPT_WARNING_DAYS:
            soon += 1
    if late:
        checks.append(Check(NO_GO, 'plazos', (
            f'{late} boleta(s) sin resumen diario con más de {RECEIPT_DEADLINE_DAYS} días '
            f'(RS 097-2012, art. 21.1, texto de la RS 114-2019)')))
    if soon:
        checks.append(Check(WARN, 'plazos', f'{soon} boleta(s) sin resumen diario a punto de vencer su plazo'))
    # PR-6: a boleta's note (07/08, series B) is informed by the same summary, with the same 7 days.
    notes = documents.filter(
        document_type__in=FISCAL_NOTE_TYPES, series__startswith='B',
        status__in=(FiscalDocumentStatus.PENDING, FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED),
    ).exclude(pk__in=in_summary)
    late_notes = sum(1 for issued_at in notes.values_list('issued_at', flat=True)
                     if (today - timezone.localdate(issued_at)).days > RECEIPT_DEADLINE_DAYS)
    if late_notes:
        checks.append(Check(NO_GO, 'plazos', (
            f'{late_notes} nota(s) de boleta sin resumen diario con más de {RECEIPT_DEADLINE_DAYS} días')))

    summaries = FiscalDailySummary.objects.filter(company=company, environment=target)
    unsent = summaries.filter(status__in=(FiscalSummaryStatus.GENERATED, FiscalSummaryStatus.SIGNED)).count()
    if unsent:
        checks.append(Check(WARN, 'cola', f'{unsent} resumen(es) diario(s) generado(s) o firmado(s) sin enviar'))
    # SUBMISSION_ERROR means it was not transmitted (it can be sent again); only
    # SUBMITTED and SUBMISSION_UNKNOWN are waiting on SUNAT.
    failed = summaries.filter(status=FiscalSummaryStatus.SUBMISSION_ERROR).count()
    if failed:
        checks.append(Check(WARN, 'cola', f'{failed} resumen(es) diario(s) con error de envío (no transmitido)'))
    waiting = summaries.filter(status__in=(FiscalSummaryStatus.SUBMITTED,
                                           FiscalSummaryStatus.SUBMISSION_UNKNOWN)).count()
    if waiting:
        checks.append(Check(WARN, 'cola', f'{waiting} resumen(es) diario(s) sin veredicto de SUNAT'))
    voids = FiscalVoidCommunication.objects.filter(company=company, environment=target)
    failed = voids.filter(status=FiscalVoidStatus.SUBMISSION_ERROR).count()
    if failed:
        checks.append(Check(WARN, 'cola', f'{failed} comunicación(es) de baja con error de envío (no transmitida)'))
    waiting = voids.filter(status__in=(FiscalVoidStatus.SUBMITTED, FiscalVoidStatus.SUBMISSION_UNKNOWN)).count()
    if waiting:
        checks.append(Check(WARN, 'cola', f'{waiting} comunicación(es) de baja sin veredicto de SUNAT'))
    if not checks:
        checks.append(Check(GO, 'cola', 'nada pendiente con SUNAT ni cerca de su plazo'))
    return checks


#: How many documents the 1033 line names; the rest are counted.
REGISTERED_ELSEWHERE_SHOWN = 10


def _registered_elsewhere(documents, production: bool) -> list[Check]:
    """
    SUNAT 1033 (docs/adr-fiscal-1033-review.md): documents SUNAT holds with OTHER content, still without a verdict.
    NO-GO in production whether or not they were reviewed: the administrative review is shown next to each one,
    for information only. It never resolves the doubt.
    """
    from .fiscal_review_services import VERDICT_STATUSES, latest_reviews
    from .fiscal_services import with_registered_with_other_data

    pending = list(with_registered_with_other_data(documents.exclude(status__in=VERDICT_STATUSES))
                   .order_by('pk').only('pk', 'document_type', 'series', 'number'))
    if not pending:
        return []
    reviewed = latest_reviews(document.pk for document in pending)
    named = []
    for document in pending[:REGISTERED_ELSEWHERE_SHOWN]:
        review = reviewed.get(document.pk)
        named.append(
            f'{document.document_id} (revisado administrativamente el '
            f'{timezone.localtime(review.created_at):%d/%m/%Y}: «{review.get_outcome_display()}»)' if review
            else f'{document.document_id} (sin revisión administrativa)')
    more = len(pending) - len(named)
    return [Check(NO_GO if production else WARN, 'cola', (
        f'{len(pending)} comprobante(s) con código 1033 de SUNAT (registrado previamente con otros datos), sin '
        f'veredicto: {", ".join(named)}{f" y {more} más" if more > 0 else ""}. La revisión administrativa es '
        f'informativa: no acepta ni rechaza, no libera el número y no autoriza reenviar'))]


def _consult(target: str) -> list[Check]:
    """The same endpoint reconciliation would use: `fiscal_config.consult_endpoint`."""
    from urllib.parse import urlparse

    from .fiscal.provider import PRODUCTION_CONSULT_ENDPOINT
    from .fiscal_config import consult_endpoint

    production = target == FiscalEnvironment.PRODUCTION
    if not fiscal_consult_enabled():
        return [Check(NO_GO if production else WARN, 'consulta', (
            'la consulta de CDR (getStatusCdr) está apagada: es la única salida ante un envío incierto, y en '
            'producción se enciende junto con la emisión. BETA no tiene ese servicio'))]
    configured = (getattr(settings, 'FISCAL_CONSULT_ENDPOINT', '') or '').strip()
    if production and configured:
        return [Check(NO_GO, 'consulta', (
            'FISCAL_CONSULT_ENDPOINT está definido: en producción la consulta sólo usa el endpoint oficial del '
            'código; quite la variable'))]
    try:
        endpoint = consult_endpoint(target)
    except FiscalConfigError as exc:
        # A bad endpoint stops everywhere; a BETA target without one is only a fact of BETA.
        bad = bool(configured) or production
        return [Check(NO_GO if bad else WARN, 'consulta', str(exc))]
    origin = 'el del código' if endpoint == PRODUCTION_CONSULT_ENDPOINT and not configured else 'configurado'
    return [Check(GO, 'consulta', f'encendida contra {urlparse(endpoint).hostname} ({origin})')]


def _sealing() -> list[Check]:
    if getattr(settings, 'APP_CONFIG_ENCRYPTION_KEY', ''):
        return [Check(GO, 'cifrado', 'hay clave de cifrado de la configuración (APP_CONFIG_ENCRYPTION_KEY)')]
    return [Check(WARN, 'cifrado', (
        'no hay APP_CONFIG_ENCRYPTION_KEY: la consola de integraciones no puede guardar credenciales cifradas'))]


def run(company, *, target: str = FiscalEnvironment.BETA, now=None, credentials: dict | None = None,
        console_only: bool = False) -> list[Check]:
    """
    Every check for `company` against `target`. Reads only.

    `credentials`: judge these instead of the configured ones (the console's draft, before
    it is activated). Never printed: only yes/no answers and public certificate metadata.
    `console_only`: judge the console's active credentials even when the company has its own (G6).
    """
    now = now or timezone.now()
    return [
        *_switch(target),
        *_issuer(company),
        *_credentials_and_certificate(company, target, now, credentials, console_only=console_only),
        *_series(company, target),
        *_queue(company, target, now),
        *_consult(target),
        *_sealing(),
    ]


def verdict(checks: list[Check]) -> str:
    return NO_GO if any(check.level == NO_GO for check in checks) else GO


def as_dict(company, target: str, checks: list[Check]) -> dict:
    return {'company': company.slug, 'target': target, 'verdict': verdict(checks),
            'checks': [asdict(check) for check in checks]}


"""
G6 — each company's own SUNAT identity (docs/adr-g6-fiscal-credentials-per-company.md).

    save a draft  →  verify it (locally, no network)  →  activate it (rotates)  →  revoke

The rows are `FiscalCredential` versions, one company and one environment each. This module
is the only place that seals or opens them, and the only place that changes their status.
Whether ISSUING uses them is `fiscal_config.resolve_credentials`, behind
`FISCAL_COMPANY_CREDENTIALS_ENABLED` (off by default).

WHAT NEVER LEAVES THIS MODULE: a secret. `describe_row` says that a secret exists, since
when and by whom; the audit trail names fields; refusals say what is missing and where it
is configured. `open_for_issuing` returns the keys in memory to the signer and to the
SOAP client, as `fiscal_config` always did: whoever calls it must not log the result.

LOCK ORDER (one, everywhere): the company row `FOR NO KEY UPDATE` → its credential rows → the P6 RUC
advisory lock (`_lock_ruc`) → the previous active row of the same company. `no_key`: an insert that only
REFERENCES the company (a document, a note, an attempt being issued meanwhile) takes `FOR KEY SHARE`, which this
lock does not block, so issuing never waits on a credential operation. Issuing takes none of these locks: it
only reads the active version.

Nothing here talks to SUNAT. «Verify» opens the certificate, checks its pair, dates and
RUC; the SOL password is checked by SUNAT the first time something is sent.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import F, Func, Value
from django.utils import timezone

from .models import AdminAuditLog, Company, FiscalCredential, FiscalCredentialStatus, FiscalEnvironment

SWITCH_SETTING = 'FISCAL_COMPANY_CREDENTIALS_ENABLED'
SECRET_FIELDS = ('sol_password', 'certificate_p12', 'certificate_password')
REQUIRED_SECRETS = ('sol_password', 'certificate_p12')
ENVIRONMENTS = (FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION)
BETA_WORD = 'ACTIVAR'
PRODUCTION_WORD = 'PRODUCCION'
REVOKE_WORD = 'REVOCAR'
MAX_CERTIFICATE_BYTES = 64 * 1024
MAX_SECRET_TEXT = 1024
_SOL_USER = re.compile(r'^[A-Za-z0-9._-]{1,64}$')

DRAFT = FiscalCredentialStatus.DRAFT
ACTIVE = FiscalCredentialStatus.ACTIVE
RETIRED = FiscalCredentialStatus.RETIRED
REVOKED = FiscalCredentialStatus.REVOKED

#: What a company without its own active version hears when it is not the owner of the
#: installation's credentials. It names no RUC: whose they are is not this company's business.
NO_OWN_CREDENTIALS = (
    'Esta empresa no tiene credenciales SUNAT propias activas para el ambiente «{environment}». Se configuran en '
    'Configuración › Credenciales SUNAT; las credenciales de la instalación sólo las usa la empresa de su RUC.'
)

#: P6 (owner, 2026-11-30): one RUC, one active issuing company per installation. The refusal is the same
#: whoever holds the RUC and says nothing about them: not their name, not their data, not even the RUC typed.
RUC_UNAVAILABLE = (
    'Ese RUC no se puede usar en esta empresa: no está disponible en esta instalación. Si es el correcto, pide al '
    'administrador de la plataforma que lo revise.'
)
INACTIVE_COMPANY = 'La empresa está desactivada: no se activan credenciales SUNAT para ella.'

#: Until G6-2, production is operated only by the issuer of the SUNAT console (ADR §4, P5).
PRODUCTION_ONLY_ISSUER = (
    'En esta fase PRODUCCIÓN sólo la opera la empresa emisora de la consola SUNAT de la instalación: unas '
    'credenciales de producción de otra empresa no se podrían usar. Producción por empresa es la fase G6-2.'
)

FIELDS = (
    {'name': 'sol_user', 'label': 'Usuario SOL', 'secret': False, 'required': True,
     'help': 'El usuario secundario creado en SOL para la facturación electrónica.'},
    {'name': 'sol_password', 'label': 'Clave SOL', 'secret': True, 'required': True, 'help': ''},
    {'name': 'certificate_p12', 'label': 'Certificado digital (.p12 / .pfx)', 'secret': True, 'required': True,
     'kind': 'file', 'max_bytes': MAX_CERTIFICATE_BYTES,
     'help': 'El PKCS#12 con el certificado y su clave privada. Se guarda cifrado y no se puede descargar.'},
    {'name': 'certificate_password', 'label': 'Contraseña del certificado', 'secret': True, 'required': False,
     'help': 'La que protege el archivo .p12. Vacía si no tiene.'},
)


#: Whatever else the PKCS#12 parser raises: never its message (it may quote the input), never a chained traceback.
UNREADABLE_CERTIFICATE = 'No se pudo leer el certificado. Comprueba el archivo .p12 y su contraseña.'


class CredentialError(Exception):
    """What is wrong, per field. Never carries a value."""

    def __init__(self, errors: dict):
        super().__init__('Revisa los campos señalados.')
        self.errors = dict(errors)


class Conflict(Exception):
    """The caller acted on something that is no longer what they read."""


class Blocked(Exception):
    """Not now, whatever is typed."""


class Forbidden(Exception):
    """Not this caller."""


class NotFound(Exception):
    pass


def switch_enabled() -> bool:
    """`FISCAL_COMPANY_CREDENTIALS_ENABLED`: whether ISSUING reads these rows. Off by default."""
    return bool(getattr(settings, SWITCH_SETTING, False))


def _check_environment(environment) -> str:
    if environment not in ENVIRONMENTS:
        raise NotFound('Ese ambiente no existe.')
    return environment


# -- sealing -----------------------------------------------------------------------------

def _context(credential: FiscalCredential) -> str:
    """Company, environment and row: the sealed text opens only for the version it was sealed for."""
    return f'fiscal_credential|{credential.company_id}|{credential.environment}|{credential.seal_id}'


def _open(credential: FiscalCredential) -> dict:
    from .integrations import secret_store

    return secret_store.open_sealed(_context(credential), credential.sealed_secrets)


def _seal(credential: FiscalCredential, secrets: dict) -> None:
    from .integrations import secret_store

    credential.sealed_secrets = secret_store.seal(_context(credential), secrets)


def _certificate_bytes(secrets: dict) -> bytes:
    from .fiscal.certificate import CertificateError

    try:
        return base64.b64decode(secrets.get('certificate_p12') or '', validate=True)
    except (ValueError, binascii.Error):
        raise CertificateError('El certificado guardado no se puede leer.') from None


def _certificate_password(secrets: dict):
    password = secrets.get('certificate_password') or ''
    return password.encode('utf-8') if password else None


def reseal_all() -> int:
    """After a root-key rotation: seal every version that still holds secrets with the current key."""
    count = 0
    with transaction.atomic():
        # The documented lock order (module docstring): companies first (FOR NO KEY UPDATE, by pk), then their
        # credential rows by (company, pk). Unordered row locks could cycle with an activation during a rotation.
        held = FiscalCredential.objects.exclude(sealed_secrets='').values_list('company_id', flat=True)
        list(Company.objects.select_for_update(no_key=True).filter(pk__in=set(held)).order_by('pk')
             .values_list('pk', flat=True))
        rows = FiscalCredential.objects.select_for_update().exclude(sealed_secrets='').order_by('company_id', 'pk')
        for credential in rows:
            _seal(credential, _open(credential))
            credential.save(update_fields=['sealed_secrets', 'updated_at'])
            count += 1
    return count


# -- P6: one RUC, one active issuing company ------------------------------------------------

def _lock_ruc(ruc: str) -> None:
    """
    Everyone about to give `ruc` to an active company (a company created, its RUC changed, a company
    reactivated, a credential activated) queues here until the first commits; the next one then reads
    what the first wrote. Transaction-scoped. A lock on a NAME, not on rows: the row that would
    collide may not exist yet. Taken AFTER the caller's own company row (one lock order everywhere).
    """
    if connection.vendor != 'postgresql':
        return
    digest = hashlib.sha256(f'fiscal-ruc|{ruc}'.encode()).digest()[:8]
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [int.from_bytes(digest, 'big', signed=True)])


def _stripped(field):
    """`field` without leading or trailing whitespace (POSIX class: space, tab, newline, CR, FF, VT)."""
    return Func(F(field), Value(r'^[[:space:]]+|[[:space:]]+$'), Value(''), Value('g'), function='REGEXP_REPLACE')


def ruc_taken(company, ruc) -> bool:
    """
    Whether `ruc` already belongs, in this installation, to ANOTHER company: an active one with it on
    its record, or any one (active or not) with a credential of it still running. Blank is nobody's.
    """
    ruc = (ruc or '').strip()
    if not ruc:
        return False
    pk = getattr(company, 'pk', None)
    # Compared without surrounding whitespace of ANY kind (spaces, tabs, newlines), as Python's `strip()` does in
    # the 0201 audit and in `claim_ruc_problem`: SQL `TRIM` alone only drops spaces.
    companies = Company.objects.annotate(trimmed_tax_id=_stripped('tax_id')).filter(is_active=True,
                                                                                    trimmed_tax_id=ruc)
    running = FiscalCredential.objects.filter(status=ACTIVE, ruc=ruc)
    if pk is not None:
        companies = companies.exclude(pk=pk)
        running = running.exclude(company_id=pk)
    return companies.exists() or running.exists()


def claim_ruc_problem(company, *, tax_id, is_active) -> str:
    """
    P6: why `company` (None while being created) may NOT end this write with `tax_id` and
    `is_active`; '' if it may. Call it INSIDE the transaction that writes the company, right before
    the write: it locks the company row and the RUC until that transaction ends.

    Only a CLAIM is judged: taking a RUC, or coming back to life with one. A company that keeps the
    RUC it has (even a historical duplicate, which is never touched automatically) is not refused
    for editing anything else.
    """
    if not connection.in_atomic_block:
        raise RuntimeError('claim_ruc_problem se llama dentro de la transacción que escribe la empresa.')
    new = (tax_id or '').strip()
    if not new or not is_active:
        return ''
    pk = getattr(company, 'pk', None)
    if pk is not None:
        current = Company.objects.select_for_update(no_key=True).filter(pk=pk).values_list('tax_id', 'is_active').first()
        if current is not None and (current[0] or '').strip() == new and current[1]:
            return ''
    _lock_ruc(new)
    return RUC_UNAVAILABLE if ruc_taken(company, new) else ''


# -- what issuing reads ------------------------------------------------------------------

def active_for(company, environment) -> FiscalCredential | None:
    if company is None or getattr(company, 'pk', None) is None:
        return None
    return FiscalCredential.objects.filter(company=company, environment=environment, status=ACTIVE).first()


def open_for_issuing(credential: FiscalCredential) -> dict:
    """
    The keys of an ACTIVE version, in memory, in the shape `fiscal_config` hands the signer:
    `ruc`, `sol_user`, `sol_password`, `cert_pem`, `key_pem`. Raises `FiscalConfigError`
    with a sentence that carries no value. The caller must not log the result.
    """
    from .fiscal.certificate import CertificateError, signing_material_from_pkcs12
    from .fiscal_config import FiscalConfigError
    from .integrations import secret_store

    try:
        secrets = _open(credential)
    except secret_store.SecretStoreError:
        raise FiscalConfigError('No se pudieron abrir las credenciales SUNAT de esta empresa.') from None
    password = secrets.get('sol_password') or ''
    if not (credential.ruc and credential.sol_user and password and secrets.get('certificate_p12')):
        raise FiscalConfigError('Las credenciales SUNAT de esta empresa están incompletas.')
    try:
        material = signing_material_from_pkcs12(_certificate_bytes(secrets), _certificate_password(secrets))
    except CertificateError as exc:
        raise FiscalConfigError(str(exc)) from None
    return {'ruc': credential.ruc, 'sol_user': credential.sol_user, 'sol_password': password,
            'cert_pem': material.cert_pem, 'key_pem': material.key_pem}


# -- the console of a company ------------------------------------------------------------

def activation_word(company, environment) -> str:
    """What has to be typed back to activate a version of `environment`."""
    if environment == FiscalEnvironment.PRODUCTION:
        return f'{PRODUCTION_WORD} {(getattr(company, "tax_id", "") or "").strip()}'
    return BETA_WORD


def _audit(action, company, actor, request, credential=None, **metadata):
    AdminAuditLog.log(
        actor=actor, action=action, target_type='fiscal_credential',
        target_id=credential.pk if credential is not None and credential.pk else '',
        metadata={'environment': getattr(credential, 'environment', metadata.pop('environment', '')),
                  'version': getattr(credential, 'version', None), **metadata},
        request=request, company=company)


def _company_ruc(company) -> str:
    from .fiscal import rules

    ruc = (getattr(company, 'tax_id', '') or '').strip()
    return ruc if rules.check_ruc(ruc) else ''


def _clean_secret(name, value, errors):
    """The value as stored, None to remove it, or an error under `name`. Never echoes it."""
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        errors[name] = 'Tiene que ser un texto.'
        return None
    if name != 'certificate_p12':
        if len(value) > MAX_SECRET_TEXT:
            errors[name] = 'Es demasiado largo.'
            return None
        return value
    text = ''.join(value.split())
    too_big = f'El archivo supera el máximo de {MAX_CERTIFICATE_BYTES // 1024} KiB.'
    if len(text) > (MAX_CERTIFICATE_BYTES + 2) // 3 * 4:
        errors[name] = too_big
        return None
    try:
        data = base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        errors[name] = 'El archivo no llegó completo. Vuelve a seleccionarlo.'
        return None
    if len(data) > MAX_CERTIFICATE_BYTES:
        errors[name] = too_big
        return None
    return text


def _certificate_facts(credential: FiscalCredential, secrets: dict, ruc: str) -> None:
    """The certificate's PUBLIC metadata onto the row, or `CredentialError` if it does not open."""
    from .fiscal.certificate import (
        CertificateError, is_self_signed_pem, metadata_from_certificate, signing_material_from_pkcs12,
        subject_values,
    )
    from .fiscal_config import _RUC_IN_TEXT

    if not secrets.get('certificate_p12'):
        credential.certificate_fingerprint = ''
        credential.certificate_not_before = credential.certificate_not_after = None
        credential.certificate_self_signed = credential.certificate_ruc_in_subject = None
        return
    try:
        material = signing_material_from_pkcs12(_certificate_bytes(secrets), _certificate_password(secrets))
        from cryptography import x509

        meta = metadata_from_certificate(x509.load_pem_x509_certificate(material.cert_pem))
        tokens = {token for value in subject_values(material.cert_pem) for token in re.findall(_RUC_IN_TEXT, value)}
    except CertificateError as exc:
        # Our own sentences (`fiscal/certificate.py`): they name neither the password nor the content.
        raise CredentialError({'certificate_p12': str(exc)}) from None
    except Exception:  # noqa: BLE001 — anything else from the parser: a generic sentence, no chain, no value
        raise CredentialError({'certificate_p12': UNREADABLE_CERTIFICATE}) from None
    credential.certificate_fingerprint = meta.fingerprint_sha256
    credential.certificate_not_before = meta.not_before
    credential.certificate_not_after = meta.not_after
    credential.certificate_self_signed = is_self_signed_pem(material.cert_pem)
    credential.certificate_ruc_in_subject = bool(ruc) and ruc in tokens


def save_draft(company, environment, *, actor, sol_user=None, secrets=None, version=None, request=None):
    """
    Create or change the draft of `company` in `environment`. A new draft starts from the
    active version (rotating only the password keeps the certificate). `secrets` maps a name
    to a value, or to None / '' to remove it; a name left out is unchanged.
    """
    from .integrations import secret_store

    _check_environment(environment)
    secrets = {} if secrets is None else secrets
    if not isinstance(secrets, dict):
        raise CredentialError({'secrets': 'Formato no válido.'})
    errors = {name: 'Este secreto no existe aquí.' for name in secrets if name not in SECRET_FIELDS}
    changes = {}
    for name in SECRET_FIELDS:
        if name in secrets:
            changes[name] = _clean_secret(name, secrets[name], errors)
    if sol_user is not None:
        if not isinstance(sol_user, str) or not _SOL_USER.match(sol_user.strip()):
            errors['sol_user'] = 'El usuario SOL son letras y dígitos, sin espacios (hasta 64).'
        else:
            sol_user = sol_user.strip()
    ruc = _company_ruc(company)
    if not ruc:
        errors['ruc'] = 'La empresa no tiene un RUC válido en su ficha (Configuración › Empresa).'
    if errors:
        raise CredentialError(errors)
    secret_store.seal('probe', {'probe': 'x'})        # no root key: fail before touching anything

    with transaction.atomic():
        Company.objects.select_for_update(no_key=True).get(pk=company.pk)
        draft = (FiscalCredential.objects.select_for_update()
                 .filter(company=company, environment=environment, status=DRAFT).first())
        if draft is not None and version != draft.row_version:
            raise Conflict('Otra persona cambió este borrador. Vuelve a cargarlo antes de guardar.')
        if draft is None and version is not None:
            raise Conflict('Este borrador ya no existe (se activó o se descartó). Vuelve a cargarlo.')
        if draft is None:
            active = (FiscalCredential.objects.select_for_update()
                      .filter(company=company, environment=environment, status=ACTIVE).first())
            current = _open(active) if active is not None else {}
            meta = dict(active.secret_meta) if active is not None else {}
            previous_user = active.sol_user if active is not None else ''
            last = (FiscalCredential.objects.filter(company=company, environment=environment)
                    .order_by('-version').values_list('version', flat=True).first()) or 0
            draft = FiscalCredential(company=company, environment=environment, version=last + 1, status=DRAFT,
                                     created_by=actor, row_version=0, sol_user=previous_user)
        else:
            current, meta, previous_user = _open(draft), dict(draft.secret_meta), draft.sol_user

        for name, value in changes.items():
            if value is None:
                current.pop(name, None)
                meta.pop(name, None)
            else:
                current[name] = value
                meta[name] = {'updated_at': timezone.now().isoformat(),
                              'updated_by': getattr(actor, 'username', '') or ''}
        if sol_user is not None:
            draft.sol_user = sol_user
        if not draft.sol_user:
            raise CredentialError({'sol_user': 'Falta el usuario SOL.'})
        draft.ruc = ruc
        _certificate_facts(draft, current, ruc)
        draft.secret_meta = meta
        _seal(draft, current)
        draft.validated = False
        draft.last_verified_at = None
        draft.last_verified_status = draft.last_verified_message = ''
        draft.row_version += 1
        draft.updated_by = actor
        try:
            with transaction.atomic():
                draft.save()
        except IntegrityError:
            raise Conflict('Otra persona acaba de guardar este borrador. Vuelve a cargarlo.') from None
        _audit('fiscal_credential_draft_saved', company, actor, request, draft,
               fields_changed=['sol_user'] if draft.sol_user != previous_user else [],
               secrets_changed=sorted(changes))
    return draft


#: What the API passes when a request named no version: never the row, whatever `required` says.
NO_ID = object()


def _same_row(row, *, credential_id, version, required: bool) -> bool:
    """
    Whether `row` is the one the caller saw: its id AND its row_version. row_version alone is per row, so a
    newer row can reach the same number; the id tells them apart. `credential_id=None` is accepted only where
    `required` is False (internal callers of activate and discard, which name the row_version); `NO_ID` (an
    API request that named none) never matches. Always asked AFTER `_master_only`.
    """
    if credential_id is NO_ID:
        return False
    if credential_id is None and not required:
        return version == row.row_version
    return credential_id == row.pk and version == row.row_version


def discard_draft(company, environment, *, actor, version, platform_admin: bool, credential_id=None,
                  request=None) -> None:
    """A PRODUCTION draft may be prepared by the company; discarding one is the master's, like activating it."""
    _check_environment(environment)
    _master_only(environment, platform_admin)
    with transaction.atomic():
        Company.objects.select_for_update(no_key=True).get(pk=company.pk)
        draft = (FiscalCredential.objects.select_for_update()
                 .filter(company=company, environment=environment, status=DRAFT).first())
        if draft is None:
            raise NotFound('No hay ningún borrador que descartar.')
        if not _same_row(draft, credential_id=credential_id, version=version, required=False):
            raise Conflict('El borrador cambió desde que lo abriste. Vuelve a cargarlo.')
        _audit('fiscal_credential_draft_discarded', company, actor, request, draft)
        draft.delete()


def _local_problems(company, credential: FiscalCredential, *, now=None) -> list[str]:
    """Everything that can be known without SUNAT. `[]` when this version could sign for `company`."""
    from .fiscal.certificate import CertificateError, check_signing_pair, signing_material_from_pkcs12
    from .fiscal_config import issuer_problems
    from .integrations import secret_store

    try:
        secrets = _open(credential)
    except secret_store.SecretStoreError as exc:
        return [str(exc)]
    missing = [label for name, label in (('sol_password', 'la clave SOL'), ('certificate_p12', 'el certificado'))
               if not secrets.get(name)]
    if not credential.sol_user:
        missing.insert(0, 'el usuario SOL')
    if missing:
        return [f'Falta {", ".join(missing)}.']
    ruc = _company_ruc(company)
    if not ruc or credential.ruc != ruc:
        return ['El RUC de la empresa cambió desde que se preparó este borrador: vuelve a guardarlo.']
    try:
        material = signing_material_from_pkcs12(_certificate_bytes(secrets), _certificate_password(secrets))
        check_signing_pair(material.cert_pem, material.key_pem)
    except CertificateError as exc:
        return [str(exc)]
    credentials = {'ruc': credential.ruc, 'sol_user': credential.sol_user, 'sol_password': secrets['sol_password'],
                   'cert_pem': material.cert_pem, 'key_pem': material.key_pem}
    return issuer_problems(company, credentials, environment=credential.environment, signing=True, now=now)


def verify(company, environment, *, actor, credential_id, version, request=None, now=None) -> dict:
    """
    Check the DRAFT locally — no network, no SUNAT — and record the result on it. Only a
    draft that passed, and has not changed since, can be activated. `version` is the
    row_version of the draft the caller saw: another one is a conflict, never checked
    in its place.
    """
    _check_environment(environment)
    with transaction.atomic():
        Company.objects.select_for_update(no_key=True).get(pk=company.pk)
        draft = (FiscalCredential.objects.select_for_update()
                 .filter(company=company, environment=environment, status=DRAFT).first())
        if draft is None:
            raise NotFound('No hay ningún borrador que comprobar: guarda primero las credenciales.')
        if not _same_row(draft, credential_id=credential_id, version=version, required=True):
            raise Conflict('El borrador cambió desde que lo abriste. Vuelve a cargarlo.')
        problems = _local_problems(company, draft, now=now)
        ok = not problems
        if ok:
            until = timezone.localtime(draft.certificate_not_after).strftime('%d/%m/%Y') \
                if draft.certificate_not_after else ''
            message = (f'Certificado vigente hasta el {until} y con su clave. Comprobación local: no se llamó a SUNAT; '
                       'la Clave SOL la comprueba SUNAT con el primer envío.')
        else:
            more = f' (y {len(problems) - 1} más)' if len(problems) > 1 else ''
            message = problems[0] + more
        draft.validated = ok
        draft.last_verified_at = timezone.now()
        draft.last_verified_status = 'ok' if ok else 'invalid'
        draft.last_verified_message = message[:300]
        draft.row_version += 1
        draft.updated_by = actor
        draft.save(update_fields=['validated', 'last_verified_at', 'last_verified_status', 'last_verified_message',
                                  'row_version', 'updated_by', 'updated_at'])
        _audit('fiscal_credential_verified', company, actor, request, draft, result=draft.last_verified_status)
    return {'ok': ok, 'status': draft.last_verified_status, 'message': draft.last_verified_message,
            'row_version': draft.row_version}


def activate(company, environment, *, actor, version, confirm, platform_admin: bool, credential_id=None,
             request=None):
    """
    The draft becomes what this company issues with in `environment`; the version that ran
    until now is RETIRED and loses its secrets in the same transaction (rotation).
    """
    _check_environment(environment)
    try:
        return _activate(company, environment, actor=actor, version=version, confirm=confirm,
                         platform_admin=platform_admin, credential_id=credential_id, request=request)
    except CredentialError as exc:
        _audit('fiscal_credential_activation_refused', company, actor, request, environment=environment,
               fields=sorted(exc.errors), detail=str(exc.errors.get('environment', ''))[:300])
        raise
    except Forbidden:
        _audit('fiscal_credential_activation_refused', company, actor, request, environment=environment,
               fields=[], detail='master_required')
        raise


def _master_only(environment, platform_admin):
    if environment == FiscalEnvironment.PRODUCTION and not platform_admin:
        raise Forbidden('Las credenciales de PRODUCCIÓN las gestiona sólo el administrador de la plataforma.')


@transaction.atomic
def _activate(company, environment, *, actor, version, confirm, platform_admin, credential_id, request):
    from .fiscal_config import PRODUCTION_SWITCH_OFF, owns_installation_credentials, production_enabled

    _master_only(environment, platform_admin)
    company = Company.objects.select_for_update(no_key=True).get(pk=company.pk)
    draft = (FiscalCredential.objects.select_for_update()
             .filter(company=company, environment=environment, status=DRAFT).first())
    if draft is None:
        raise NotFound('No hay ningún borrador que activar.')
    if not _same_row(draft, credential_id=credential_id, version=version, required=False):
        raise Conflict('El borrador cambió desde que lo abriste. Vuelve a cargarlo.')
    if not draft.validated:
        raise Conflict('Antes de activar hay que comprobar lo que está guardado.')
    word = activation_word(company, environment)
    if str(confirm or '').strip() != word:
        raise CredentialError({'confirm': f'Escribe {word} para confirmarlo.'})
    if not company.is_active:
        raise CredentialError({'environment': INACTIVE_COMPANY})
    # P6: after the company row, the RUC; then nobody else gives it to an active company meanwhile.
    _lock_ruc(draft.ruc)
    if ruc_taken(company, draft.ruc):
        raise CredentialError({'ruc': RUC_UNAVAILABLE})
    if environment == FiscalEnvironment.PRODUCTION and not production_enabled():
        raise CredentialError({'environment': PRODUCTION_SWITCH_OFF})
    if environment == FiscalEnvironment.PRODUCTION and not owns_installation_credentials(company):
        # Until G6-2 the console decides who operates production: its issuer and nobody else
        # (`resolve_environment`). A production version for another company could never be used.
        raise CredentialError({'environment': PRODUCTION_ONLY_ISSUER})
    problems = _local_problems(company, draft)
    if problems:
        # It passed when it was verified; something changed since (the RUC, the clock).
        raise CredentialError({'ruc' if problems[0].startswith('El RUC') else 'certificate_p12': problems[0]})

    now = timezone.now()
    previous = (FiscalCredential.objects.select_for_update()
                .filter(company=company, environment=environment, status=ACTIVE).first())
    if previous is not None:
        previous.status = RETIRED
        previous.sealed_secrets = ''
        previous.ended_at, previous.ended_by, previous.end_reason = now, actor, FiscalCredential.END_ROTATED
        previous.row_version += 1
        previous.save(update_fields=['status', 'sealed_secrets', 'ended_at', 'ended_by', 'end_reason',
                                     'row_version', 'updated_at'])
    draft.status = ACTIVE
    draft.activated_at, draft.activated_by = now, actor
    draft.row_version += 1
    draft.updated_by = actor
    try:
        with transaction.atomic():
            draft.save(update_fields=['status', 'activated_at', 'activated_by', 'row_version', 'updated_by',
                                      'updated_at'])
    except IntegrityError:
        # `fiscal_credential_one_active_per_ruc`: the backstop of the check above. Raising rolls the
        # whole activation back, the retirement of the previous version included: it keeps running.
        raise CredentialError({'ruc': RUC_UNAVAILABLE}) from None
    _audit('fiscal_credential_activated', company, actor, request, draft,
           previous_version=previous.version if previous is not None else None,
           certificate_fingerprint=draft.certificate_fingerprint[:16],
           certificate_not_after=draft.certificate_not_after.isoformat() if draft.certificate_not_after else None)
    if previous is not None:
        _audit('fiscal_credential_rotated', company, actor, request, draft, from_version=previous.version,
               to_version=draft.version)
    return draft


def _has_documents(company, environment) -> bool:
    """Whether anything was issued for `company` in `environment` (documents, summaries, voids)."""
    from .models import FiscalDailySummary, FiscalDocument, FiscalVoidCommunication

    return any(model.objects.filter(company=company, environment=environment).exists()
               for model in (FiscalDocument, FiscalDailySummary, FiscalVoidCommunication))


def revoke(company, environment, *, actor, credential_id, version, confirm, platform_admin: bool, request=None):
    """
    Revoke the active version the caller SAW (`version`: its row_version); every refusal is
    audited too. See `_revoke`.
    """
    _check_environment(environment)
    try:
        return _revoke(company, environment, actor=actor, credential_id=credential_id, version=version,
                       confirm=confirm, platform_admin=platform_admin, request=request)
    except CredentialError as exc:
        _audit('fiscal_credential_revoke_refused', company, actor, request, environment=environment,
               detail='confirm' if 'confirm' in exc.errors else 'invalid')
        raise
    except Forbidden:
        _audit('fiscal_credential_revoke_refused', company, actor, request, environment=environment,
               detail='master_required')
        raise
    except Blocked:
        _audit('fiscal_credential_revoke_refused', company, actor, request, environment=environment,
               detail='production_documents')
        raise
    except Conflict:
        _audit('fiscal_credential_revoke_refused', company, actor, request, environment=environment,
               detail='stale')
        raise


def _revoke(company, environment, *, actor, credential_id, version, confirm, platform_admin: bool, request=None):
    """
    The active version stops being used and loses its secrets. The company then issues with
    nothing of its own: the installation's credentials only if it is their RUC's company.
    PRODUCTION with documents issued is refused: they would be left with nobody to send,
    consult or void them.
    """
    _master_only(environment, platform_admin)
    if str(confirm or '').strip().upper() != REVOKE_WORD:
        raise CredentialError({'confirm': f'Escribe {REVOKE_WORD} para confirmarlo.'})
    with transaction.atomic():
        company = Company.objects.select_for_update(no_key=True).get(pk=company.pk)
        active = (FiscalCredential.objects.select_for_update()
                  .filter(company=company, environment=environment, status=ACTIVE).first())
        if active is None:
            raise NotFound('No hay credenciales activas que revocar.')
        if not _same_row(active, credential_id=credential_id, version=version, required=True):
            # Not the version on the caller's screen (another person rotated it meanwhile):
            # revoking "whatever is active now" could destroy one they never saw.
            raise Conflict('Las credenciales activas cambiaron desde que las abriste. Vuelve a cargarlas.')
        if environment == FiscalEnvironment.PRODUCTION and _has_documents(company, environment):
            raise Blocked('Hay comprobantes de PRODUCCIÓN de esta empresa: revocar dejaría sin credenciales su envío, '
                          'consulta y baja. Para cambiar la clave o el certificado, guarda un borrador y actívalo.')
        active.status = REVOKED
        active.sealed_secrets = ''
        active.ended_at, active.ended_by, active.end_reason = timezone.now(), actor, FiscalCredential.END_REVOKED
        active.row_version += 1
        active.save(update_fields=['status', 'sealed_secrets', 'ended_at', 'ended_by', 'end_reason', 'row_version',
                                   'updated_at'])
        _audit('fiscal_credential_revoked', company, actor, request, active)
    return active


# -- description -------------------------------------------------------------------------

def _mask(value: str) -> str:
    value = value or ''
    return value[:2] + '•' * (len(value) - 2) if len(value) > 2 else '•' * len(value)


def _iso(value):
    return value.isoformat() if value else None


def _who(user):
    return getattr(user, 'username', '') or ''


def describe_row(credential: FiscalCredential | None):
    """A version as the panel may show it: nothing that rebuilds a secret."""
    if credential is None:
        return None
    secrets = {}
    ended = credential.status in (RETIRED, REVOKED) or not credential.sealed_secrets
    for name in SECRET_FIELDS:
        # A retired or revoked version kept no secret: whatever its metadata said, nothing is there.
        meta = None if ended else credential.secret_meta.get(name)
        secrets[name] = {'configured': True, **meta} if meta else {'configured': False}
    certificate = None
    if credential.certificate_fingerprint:
        certificate = {
            'fingerprint': credential.certificate_fingerprint[:16],
            'not_before': _iso(credential.certificate_not_before),
            'not_after': _iso(credential.certificate_not_after),
            'self_signed': credential.certificate_self_signed,
            'ruc_in_subject': credential.certificate_ruc_in_subject,
        }
    return {
        'id': credential.pk, 'environment': credential.environment, 'version': credential.version,
        'status': credential.status, 'status_label': credential.get_status_display(),
        'provider': credential.provider, 'ruc': credential.ruc, 'sol_user': _mask(credential.sol_user),
        'secrets': secrets, 'certificate': certificate, 'validated': credential.validated,
        'last_verified_at': _iso(credential.last_verified_at), 'last_verified_status': credential.last_verified_status,
        'last_verified_message': credential.last_verified_message, 'row_version': credential.row_version,
        'created_at': _iso(credential.created_at), 'created_by': _who(credential.created_by),
        'activated_at': _iso(credential.activated_at), 'activated_by': _who(credential.activated_by),
        'ended_at': _iso(credential.ended_at), 'ended_by': _who(credential.ended_by),
        'end_reason': credential.end_reason,
    }


def describe(company, *, can_manage: bool, platform_admin: bool) -> dict:
    from .fiscal_config import owns_installation_credentials, production_enabled

    rows = list(FiscalCredential.objects.filter(company=company)
                .select_related('created_by', 'activated_by', 'ended_by').order_by('-version'))
    environments = []
    for environment, label in FiscalEnvironment.choices:
        mine = [row for row in rows if row.environment == environment]
        environments.append({
            'environment': environment, 'label': label,
            'active': describe_row(next((r for r in mine if r.status == ACTIVE), None)),
            'draft': describe_row(next((r for r in mine if r.status == DRAFT), None)),
            'history': [describe_row(r) for r in mine if r.status in (RETIRED, REVOKED)],
            'activation_word': activation_word(company, environment),
            'revoke_word': REVOKE_WORD,
            'master_only': environment == FiscalEnvironment.PRODUCTION,
        })
    return {
        'company': {'id': company.pk, 'name': company.name, 'has_valid_ruc': bool(_company_ruc(company))},
        'switch_enabled': switch_enabled(),
        'installation_owner': owns_installation_credentials(company),
        'production_allowed': production_enabled(),
        'can_manage': can_manage,
        'can_manage_production': can_manage and platform_admin,
        'environments': environments,
        'fields': list(FIELDS),
    }


# -- the controlled import of the installation's credentials (ADR §7) -----------------------

def installation_source():
    """
    `(origin, environment, public, secrets)` of the installation's credentials, or None. The
    console's active row first (enabled or not), then the `FISCAL_*` variables. A PEM pair from
    the environment is packed into a PKCS#12 without password, in memory.
    """
    from . import fiscal_config

    console = fiscal_config._console_row()
    if console is not None:
        secrets = fiscal_config._console_secrets(console)
        return ('consola de integraciones', fiscal_config.console_environment(console.public),
                {'ruc': str(console.public.get('ruc') or '').strip(),
                 'sol_user': str(console.public.get('sol_user') or '').strip()},
                {name: secrets.get(name) or '' for name in SECRET_FIELDS})
    ruc = (getattr(settings, 'FISCAL_SOL_RUC', '') or '').strip()
    user = (getattr(settings, 'FISCAL_SOL_USER', '') or '').strip()
    password = getattr(settings, 'FISCAL_SOL_PASSWORD', '') or ''
    if not (ruc and user and password):
        return None
    cert_pem, key_pem = fiscal_config._resolve_signing_material()
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs12

    data = pkcs12.serialize_key_and_certificates(
        b'sunat', serialization.load_pem_private_key(key_pem, password=None),
        x509.load_pem_x509_certificate(cert_pem), None, serialization.NoEncryption())
    return ('variables del servidor', FiscalEnvironment.BETA, {'ruc': ruc, 'sol_user': user},
            {'sol_password': password, 'certificate_p12': base64.b64encode(data).decode(),
             'certificate_password': ''})


def import_word(company, environment=FiscalEnvironment.BETA) -> str:
    """
    What has to be typed back to copy the installation's credentials into `company`: `MIGRAR <RUC>` for BETA,
    `MIGRAR PRODUCCION <RUC>` for PRODUCTION, so a BETA confirmation never opens a production draft.
    """
    ruc = (getattr(company, "tax_id", "") or "").strip()
    if environment == FiscalEnvironment.PRODUCTION:
        return f'MIGRAR {PRODUCTION_WORD} {ruc}'
    return f'MIGRAR {ruc}'


#: Where an import of the installation's credentials stands for one company and environment.
IMPORT_UNAVAILABLE = 'unavailable'       # the installation has no credentials to copy
IMPORT_NOT_OWNER = 'not_owner'           # they are another company's: never copied here
IMPORT_BLOCKED = 'blocked'               # they exist but cannot serve this environment (see `problems`)
IMPORT_PENDING = 'pending'               # ready to copy: nothing of this company's holds them yet
IMPORT_PREPARED = 'prepared'             # a DRAFT of this company already holds exactly them
IMPORT_ACTIVE = 'active'                 # this company's ACTIVE version already holds exactly them
IMPORT_OTHER_DRAFT = 'other_draft'       # a different draft is open: discard it first
IMPORT_OTHER_ACTIVE = 'other_active'     # a different active version: an import never replaces it

IMPORT_LABELS = {
    IMPORT_UNAVAILABLE: 'La instalación no tiene credenciales SUNAT que copiar.',
    IMPORT_NOT_OWNER: 'Las credenciales de la instalación son de otro RUC: no se copian a esta empresa.',
    IMPORT_BLOCKED: 'Las credenciales de la instalación no sirven para este ambiente.',
    IMPORT_PENDING: 'Pendiente: se pueden copiar a un borrador de esta empresa sin volver a escribirlas.',
    IMPORT_PREPARED: 'Preparada: un borrador de esta empresa ya tiene exactamente esas credenciales.',
    IMPORT_ACTIVE: 'Activa: la versión propia activa de esta empresa ya tiene exactamente esas credenciales.',
    IMPORT_OTHER_DRAFT: 'Hay otro borrador abierto con credenciales distintas: descártalo antes de copiar.',
    IMPORT_OTHER_ACTIVE: ('La empresa ya tiene una versión propia activa distinta: copiar desde la instalación '
                          'no la reemplaza. Para cambiarla, prepara un borrador nuevo y actívalo.'),
}


def _normalized(name, value) -> str:
    value = '' if value is None else str(value)
    return ''.join(value.split()) if name == 'certificate_p12' else value


def _content(secrets: dict):
    """
    What a set of credentials MEANS, comparable across encodings: the SOL password, the certificate (DER) and
    its private key (PKCS#8 DER). A PKCS#12 written twice from the same pair differs byte for byte (its MAC
    salt is random: the `FISCAL_*` origin packs one on every read), so bytes cannot decide «the same». None
    when the certificate does not open.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    from .fiscal.certificate import signing_material_from_pkcs12

    try:
        material = signing_material_from_pkcs12(_certificate_bytes(secrets), _certificate_password(secrets))
        cert = x509.load_pem_x509_certificate(material.cert_pem).public_bytes(serialization.Encoding.DER)
        key = serialization.load_pem_private_key(material.key_pem, password=None).private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    except Exception:  # noqa: BLE001 — unreadable: holds nothing; never the parser's message
        return None
    return (hashlib.sha256(str(secrets.get('sol_password') or '').encode()).digest()
            + hashlib.sha256(cert).digest() + hashlib.sha256(key).digest())


def _holds(credential: FiscalCredential | None, sol_user: str, content) -> bool:
    """Whether `credential` holds exactly `sol_user` and the credentials whose `_content` is `content`."""
    import hmac
    from .integrations import secret_store

    if content is None or credential is None or not credential.sealed_secrets or credential.sol_user != sol_user:
        return False
    try:
        mine = _content(_open(credential))
    except secret_store.SecretStoreError:
        return False
    return mine is not None and hmac.compare_digest(mine, content)


def _source_problems(company, environment, public: dict, secrets: dict, *, now=None) -> tuple[list[str], dict | None]:
    """
    Everything that stops the installation's credentials from serving `company` in `environment`, judged on
    the credentials themselves before anything is written; and the certificate's public facts (or None).
    """
    from cryptography import x509

    from .fiscal.certificate import (
        CertificateError, is_self_signed_pem, metadata_from_certificate, signing_material_from_pkcs12,
        subject_values,
    )
    from .fiscal_config import _RUC_IN_TEXT

    problems = []
    ruc = _company_ruc(company)
    if not ruc:
        problems.append('La empresa no tiene un RUC válido en su ficha (Configuración › Empresa).')
    elif (public.get('ruc') or '') != ruc:
        problems.append('El RUC de las credenciales de la instalación no es el de esta empresa.')
    if not _SOL_USER.match(public.get('sol_user') or ''):
        problems.append('Las credenciales de la instalación no tienen un usuario SOL válido.')
    if not secrets.get('sol_password'):
        problems.append('Las credenciales de la instalación no tienen la clave SOL.')
    if not secrets.get('certificate_p12'):
        problems.append('Las credenciales de la instalación no tienen certificado.')
        return problems, None
    try:
        material = signing_material_from_pkcs12(_certificate_bytes(secrets), _certificate_password(secrets))
        meta = metadata_from_certificate(x509.load_pem_x509_certificate(material.cert_pem))
        tokens = {token for value in subject_values(material.cert_pem) for token in re.findall(_RUC_IN_TEXT, value)}
        self_signed = is_self_signed_pem(material.cert_pem)
    except CertificateError as exc:
        problems.append(str(exc))
        return problems, None
    except Exception:  # noqa: BLE001 — the parser's own message may quote the input
        problems.append(UNREADABLE_CERTIFICATE)
        return problems, None
    now = now or timezone.now()
    facts = {'fingerprint': meta.fingerprint_sha256[:16], 'not_before': _iso(meta.not_before),
             'not_after': _iso(meta.not_after), 'self_signed': self_signed, 'ruc_in_subject': bool(ruc) and ruc in tokens,
             'valid_now': meta.not_before <= now <= meta.not_after}
    if not facts['valid_now']:
        problems.append('El certificado de la instalación no está vigente.')
    if environment == FiscalEnvironment.PRODUCTION:
        if self_signed:
            problems.append('El certificado de la instalación es autofirmado: no sirve para PRODUCCIÓN.')
        if not facts['ruc_in_subject']:
            problems.append('El certificado de la instalación no lleva el RUC de la empresa: no sirve para PRODUCCIÓN.')
    return problems, facts


#: What a review says when the installation's credentials cannot be read: never the reader's own message.
UNREADABLE_INSTALLATION = ('Las credenciales SUNAT de la instalación no se pueden leer. Revísalas en Configuración › '
                           'Integraciones › SUNAT.')


def _load_source():
    """`(source, problem)`: the installation's credentials as `installation_source` reads them, or why not."""
    from . import fiscal_config

    try:
        return installation_source(), ''
    except fiscal_config.FiscalConfigError as exc:
        return None, str(exc)
    except Exception:  # noqa: BLE001 — a malformed FISCAL_* PEM: a fixed sentence, never the parser's message
        return None, UNREADABLE_INSTALLATION


def _review(company, environment, source, source_problem, *, now=None) -> dict:
    from . import fiscal_config

    review = {'environment': environment, 'found': False, 'origin': '', 'source_environment': '', 'owner': False,
              'sol_user': '', 'certificate': None, 'problems': [], 'state': IMPORT_UNAVAILABLE,
              'confirm_word': import_word(company, environment)}
    owner = fiscal_config.owns_installation_credentials(company)
    review['owner'] = owner
    # For a non-owner the credentials are not even opened (`fiscal_overview` passes no reading): that the
    # installation HAS some is known from their RUC alone.
    exists = source is not None or bool(source_problem) or (not owner and bool(fiscal_config.installation_credentials_ruc()))
    if not exists:
        review['label'] = IMPORT_LABELS[IMPORT_UNAVAILABLE]
        return review
    if not owner:
        # Whose they are is not this company's business: no RUC, no user, no certificate, no reading problem.
        review['found'] = True
        review['state'] = IMPORT_NOT_OWNER
        review['label'] = IMPORT_LABELS[IMPORT_NOT_OWNER]
        return review
    if source is None:
        review.update(found=True, problems=[source_problem], state=IMPORT_BLOCKED, label=IMPORT_LABELS[IMPORT_BLOCKED])
        return review
    origin, source_environment, public, secrets = source
    review.update(found=True, origin=origin, source_environment=source_environment)
    review['sol_user'] = _mask(public.get('sol_user') or '')
    problems, facts = _source_problems(company, environment, public, secrets, now=now)
    review['certificate'] = facts
    review['problems'] = problems
    active = active_for(company, environment)
    draft = FiscalCredential.objects.filter(company=company, environment=environment, status=DRAFT).first()
    sol_user = public.get('sol_user') or ''
    content = _content(secrets)
    if _holds(active, sol_user, content):
        state = IMPORT_ACTIVE
    elif _holds(draft, sol_user, content):
        state = IMPORT_PREPARED
    elif problems:
        state = IMPORT_BLOCKED
    elif draft is not None:
        state = IMPORT_OTHER_DRAFT
    elif active is not None:
        state = IMPORT_OTHER_ACTIVE
    else:
        state = IMPORT_PENDING
    review['state'] = state
    review['label'] = IMPORT_LABELS[state]
    review['draft'] = describe_row(draft)
    review['active'] = describe_row(active)
    return review


def installation_review(company, environment, *, now=None, source=None) -> dict:
    """
    READS ONLY. What copying the installation's credentials into `company`'s own `environment` would do,
    and why not when it would not. Never a secret: yes/no answers, the masked SOL user and the
    certificate's public facts. A company that does not own them learns only that. `source`: a
    `_load_source()` result already read in this request (so the credentials are opened once).

    `state` says where the copy stands; `problems` stay listed even when it is `active` or `prepared`
    (an expired certificate in the active version is a problem, not a reason to call it something else).
    """
    _check_environment(environment)
    loaded, problem = source if source is not None else _load_source()
    return _review(company, environment, loaded, problem, now=now)


def import_from_installation(company, environment, *, actor, confirm, platform_admin: bool, request=None,
                             now=None) -> dict:
    """
    Copy the installation's credentials (the SUNAT console's, else `FISCAL_*`) into a DRAFT of `company` in
    `environment`, and check it locally. NEVER activates anything; never touches the console.

    Only the MASTER (the installation's credentials are the platform's), only for the one active company
    with their RUC, only with `import_word(company, environment)` typed back. IDEMPOTENT: when a draft or
    the active version already holds exactly these credentials nothing is written and the outcome says so
    (also when a second request wins the race). It never replaces a different draft or a different active
    version. What is saved is exactly the reading that was judged: the credentials are read once.
    """
    _check_environment(environment)
    try:
        if not platform_admin:
            raise Forbidden('Sólo el MASTER copia las credenciales de la instalación a una empresa.')
        expected = import_word(company, environment)
        if str(confirm or '').strip() != expected:
            raise CredentialError({'confirm': f'Escribe exactamente «{expected}» para copiar las credenciales.'})
        source = _load_source()
        review = _review(company, environment, *source, now=now)
        state = review['state']
        if state == IMPORT_ACTIVE:
            return {'outcome': 'already_active', 'review': review}
        if state == IMPORT_PREPARED:
            return {'outcome': 'already_prepared', 'review': review}
        if state in (IMPORT_UNAVAILABLE, IMPORT_NOT_OWNER):
            raise Blocked(review['label'])
        if state == IMPORT_BLOCKED:
            raise CredentialError({'installation': '; '.join(review['problems']) or review['label']})
        if state in (IMPORT_OTHER_DRAFT, IMPORT_OTHER_ACTIVE):
            raise Conflict(review['label'])
        origin, _source_environment, public, secrets = source[0]
        try:
            draft = save_draft(company, environment, actor=actor, sol_user=public['sol_user'],
                               secrets={name: value for name, value in secrets.items() if value}, version=None,
                               request=request)
        except Conflict:
            # Another request created the draft meanwhile: the same credentials are an answer, not an error.
            again = _review(company, environment, *source, now=now)
            if again['state'] in (IMPORT_PREPARED, IMPORT_ACTIVE):
                return {'outcome': f'already_{again["state"]}', 'review': again}
            raise
    except (Forbidden, CredentialError, Conflict, Blocked) as exc:
        detail = exc.errors if isinstance(exc, CredentialError) else str(exc)
        _audit('fiscal_credential_import_refused', company, actor, request, environment=environment,
               reason=type(exc).__name__, detail=str(detail)[:300])
        raise
    _audit('fiscal_credential_imported', company, actor, request, draft, origin=origin,
           certificate=draft.certificate_fingerprint[:16])
    checked = verify(company, environment, actor=actor, credential_id=draft.pk, version=draft.row_version,
                     request=request, now=now)
    return {'outcome': 'created', 'verified': checked, 'review': _review(company, environment, *source, now=now)}

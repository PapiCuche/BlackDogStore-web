"""
FISCAL-MAIL-COPY — an internal copy of each settled electronic document, to the address the company configured.

WHAT GOES, AND WHEN
-------------------
Only what SUNAT SETTLED, in production:

  01 / 07 / 08  accepted by its CDR (`ACCEPTED` or `ACCEPTED_WITH_OBSERVATION`), on the send or on a
                reconciliation — the two places in `fiscal_services` that stamp `cdr_accepted_at`;
  03            included (not superseded, condition «adicionar») in a daily summary SUNAT ACCEPTED —
                `fiscal_summary_services._apply_summary_cdr`. The boleta's own status does not change;
  RA            a void communication SUNAT accepted (`fiscal_void_services._apply_void_cdr`): its XML,
                its CDR and the identifiers of the documents it voided (no PDF).

THERE IS NO «SENT BEFORE THE CDR» CASE. A signed, submitted, uncertain or rejected document, or a boleta whose
summary is not accepted, produces no row and no copy, by any path (settle, catch-up or a manual resend):
`settlement` is the one gate, and it asks for the settled state itself.

A BETA document never goes: it has no tax validity. A document of a company that did not configure
`CompanySettings.fiscal_copy_email` never goes either, and no row is written for it: the address is never
guessed — not the customer's, not the sales alerts', not another company's.

ONE AUTOMATIC COPY ROW PER DOCUMENT. `FiscalDocumentMailDelivery` (kind `copy`) has a partial UNIQUE on the
document; acceptance, reconciliation, a second summary poll and the catch-up all insert with
`ignore_conflicts`, so the system never queues a document twice. A person may resend it by hand
(`send_manual_copy`, kind `copy_manual`), as many times as they ask; the command never retries those.

QUEUED IN THE SETTLING TRANSACTION, SENT AFTER IT. `enqueue` writes the PENDING row inside the transaction
that settles the document, in a savepoint of its own: a database error there is logged and rolls back only
the savepoint, never the fiscal transaction. Then:

  01 / 07 / 08  one attempt runs after the commit (`transaction.on_commit(..., robust=True)`), with no
                transaction open and no lock held: the document's status is already committed, and a mail
                server that is down, a PDF that cannot be drawn or a bug here only leave a FAILED row;
  03            nothing is drawn or sent inside the summary poll (up to 500 boletas): the rows stay PENDING
                and `send_fiscal_copies` sends them. No timer is installed by this module.

`send_fiscal_copies` retries PENDING/FAILED automatic rows (fewer than `MAX_ATTEMPTS`) and CATCHES UP: a
settled document of a company with an address and no `copy` row at all (the process died before the
commit's savepoint, the savepoint failed) gets its row — only if it was settled inside the window of
`catch_up_since`: the last `DEFAULT_CATCH_UP_DAYS` days (or `--since`), and never before
`CompanySettings.fiscal_copy_email_set_at` — the moment the address was last changed in the settings screen
(the Django admin shows it read-only, so it cannot change the address without that stamp). A company that
sets an address today gets no mail of its history; an older document goes by the manual resend.

A MANUAL RESEND THAT WENT CLOSES THE AUTOMATIC ROW of the same target, if it is still PENDING or FAILED and
no worker holds it (`_close_automatic`, one conditional UPDATE): SKIPPED «reenviada a mano».

AT LEAST ONCE, NOT EXACTLY ONCE. A row is CLAIMED with a lease (`claimed_at`, `CLAIM_LEASE`) before it is
sent, and released when the result is written — by an UPDATE that matches only while THIS claim holds, so a
worker whose lease was taken over never overwrites the new holder (it logs that). If the process dies after the mail server accepted the
message and before that write, the row stays claimed (or FAILED, if the write itself failed); once the
lease expires the command sends it again. A duplicate copy in an internal mailbox is the accepted cost; a
copy that never arrives is not.

THE RECIPIENT IS FIXED PER ROW AND SEALED (owner, 2026-12-05). When the row is written — on settle, by the
catch-up, or by a manual resend — the address configured AT THAT MOMENT is sealed with the secret store
(`integrations.secret_store`, the same Fernet root key as the integration and SUNAT credentials, bound to
this row by its `seal_id`). Every attempt of that row goes to the sealed recipient, not to whatever is
configured later; a company that CLEARED the setting since gets the row SKIPPED («correo de copia retirado»).
Without a root key the row cannot be sealed: it is written FAILED, never sent, and says why. The row keeps
the address masked and as a keyed digest (`order_document_copy.mask_email` / `recipient_digest`) for screens
and audits. `last_error` keeps the type of failure and the SMTP code, never the server's text (it quotes the
recipient). Each change of `fiscal_copy_email` is audited (`fiscal_copy_email_changed`, both masked).

WHAT IS ATTACHED. The signed XML (`RUC-TT-SERIE-N.XML`), the A4 PDF (`RUC-TT-SERIE-N.pdf`; when it cannot
be drawn the copy goes without it and says so), and SUNAT's CDR (`R-RUC-TT-SERIE-N.XML`, the exact bytes
when stored) — for a boleta, the CDR of its summary (`R-RUC-RC-….XML`). The names are those of the
download routes in `fiscal_views`. Never a certificate, a key or a credential.
"""
from __future__ import annotations

import html as _html
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from .order_document_copy import CopyAddressError, mask_email, normalise_recipient, recipient_digest

logger = logging.getLogger(__name__)

#: How many times the retry command tries one copy before leaving it FAILED for a person.
MAX_ATTEMPTS = 5
#: How long a claim on a row holds. Longer than drawing a PDF plus the mail server's timeout; a claim older
#: than this belongs to a process that died, and the row is taken again.
CLAIM_LEASE = timedelta(minutes=15)
#: The catch-up of `send_fiscal_copies`: settled documents of the last days that never got their row.
DEFAULT_CATCH_UP_DAYS = 3

COPY_TYPES = ('01', '03', '07', '08')

_SHORT_NAMES = {'01': 'Factura', '03': 'Boleta', '07': 'Nota de crédito', '08': 'Nota de débito'}
_FULL_NAMES = {
    '01': 'Factura electrónica',
    '03': 'Boleta de venta electrónica',
    '07': 'Nota de crédito electrónica',
    '08': 'Nota de débito electrónica',
}

NO_ADDRESS = ('Esta empresa no tiene configurado el correo de copia de comprobantes electrónicos '
              '(Configuración › Notificaciones).')
ADDRESS_REMOVED = 'Sin enviar: correo de copia retirado de la configuración de la empresa.'
NOT_SETTLED = ('El comprobante no está aceptado por SUNAT en producción (ni informado en un resumen diario '
               'aceptado): no se envía copia.')
VOID_NOT_SETTLED = 'La comunicación de baja no está aceptada por SUNAT en producción: no se envía copia.'
NO_ROOT_KEY = ('No se pudo cifrar el destinatario: falta la clave raíz del servidor (APP_CONFIG_ENCRYPTION_KEY). '
               'Esta copia no se envía; reenvíala cuando esté configurada.')
RESENT_BY_HAND = 'Sin enviar: reenviada a mano (la copia manual ya llegó).'
UNSEALABLE = 'No se pudo abrir el destinatario cifrado con la clave raíz de este servidor.'
PDF_MISSING = ('No se pudo generar la representación impresa (PDF) de este comprobante; '
               'esta copia va sin ella.')


class FiscalCopyUnavailable(Exception):
    """A manual copy that cannot be sent. Views map it to 400."""


# ---------------------------------------------------------------------------
# What is settled, and where it goes
# ---------------------------------------------------------------------------

class Settlement:
    """How SUNAT settled a document: by its own CDR, or by an accepted daily summary."""

    def __init__(self, *, summary=None):
        self.summary = summary


def settlement(document):
    """A `Settlement` when `document` is a production 01/03/07/08 SUNAT settled; None otherwise."""
    from .models import (
        FiscalDailySummaryDocument, FiscalEnvironment, FiscalSummaryStatus,
    )

    if document.environment != FiscalEnvironment.PRODUCTION or document.document_type not in COPY_TYPES:
        return None
    if document.is_accepted:
        return Settlement()
    line = (
        FiscalDailySummaryDocument.objects
        .filter(document=document, superseded=False, condition_code='1',
                summary__environment=FiscalEnvironment.PRODUCTION,
                summary__company_id=document.company_id,
                summary__status__in=(FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION))
        .select_related('summary').first()
    )
    return Settlement(summary=line.summary) if line is not None else None


def void_settled(void) -> bool:
    """A void communication SUNAT accepted, in production."""
    from .models import FiscalEnvironment

    return void.environment == FiscalEnvironment.PRODUCTION and void.is_accepted


def copy_address(company) -> str:
    """The copy address `company` configured, as one plain address; '' when there is none (or it is unusable)."""
    from .company_settings import get_company_settings

    row = get_company_settings(company)
    raw = (getattr(row, 'fiscal_copy_email', '') or '').strip()
    if not raw:
        return ''
    try:
        return normalise_recipient(raw)
    except CopyAddressError:
        # Written before the stricter check, or straight into the database: not an address to send to.
        logger.error('Company %s: the fiscal copy address is not one plain address; no copy is sent',
                     getattr(company, 'pk', None))
        return ''


# ---------------------------------------------------------------------------
# The sealed recipient
# ---------------------------------------------------------------------------

def _seal_context(delivery) -> str:
    """Company and row: a sealed recipient pasted into another row opens, authenticates — and is refused."""
    return f'fiscal_mail_copy|{delivery.company_id}|{delivery.seal_id}'


def _new_row(*, company_id, address, **fields):
    """An unsaved row with `address` sealed for it, or FAILED with the reason when it cannot be sealed."""
    from .integrations import secret_store
    from .models import FiscalDocumentMailDelivery as Delivery

    row = Delivery(company_id=company_id, recipient_masked=mask_email(address),
                   recipient_digest=recipient_digest(address), **fields)
    try:
        row.sealed_recipient = secret_store.seal(_seal_context(row), {'recipient': address})
    except secret_store.SecretStoreError:
        logger.error('Company %s: the fiscal copy recipient could not be sealed (no usable root key)', company_id)
        row.status, row.attempts, row.last_error = Delivery.Status.FAILED, MAX_ATTEMPTS, NO_ROOT_KEY[:Delivery.MAX_ERROR]
    return row


def open_recipient(delivery) -> str:
    """The recipient sealed for `delivery`. `SecretStoreError` when it cannot be opened (or is not this row's)."""
    from .integrations import secret_store

    if not delivery.sealed_recipient:
        raise secret_store.SecretStoreError(UNSEALABLE)
    recipient = secret_store.open_sealed(_seal_context(delivery), delivery.sealed_recipient).get('recipient', '')
    if not recipient:
        raise secret_store.SecretStoreError(UNSEALABLE)
    return recipient


def reseal_all() -> int:
    """After a root-key rotation: seal every stored recipient again with the current key."""
    from .integrations import secret_store
    from .models import FiscalDocumentMailDelivery as Delivery

    count = 0
    with transaction.atomic():
        for row in Delivery.objects.select_for_update().exclude(sealed_recipient='').order_by('pk'):
            row.sealed_recipient = secret_store.seal(_seal_context(row), {'recipient': open_recipient(row)})
            row.save(update_fields=['sealed_recipient', 'updated_at'])
            count += 1
    return count


# ---------------------------------------------------------------------------
# Queueing (called from the fiscal flow) and catching up
# ---------------------------------------------------------------------------

def _settled_q(*, since=None) -> Q:
    """Production 01/03/07/08 SUNAT settled; with `since`, settled at or after it. ONE filter call (one join)."""
    from .models import FiscalDocumentStatus, FiscalEnvironment, FiscalSummaryStatus

    by_cdr = Q(status__in=(FiscalDocumentStatus.ACCEPTED, FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION))
    by_summary = Q(
        summary_inclusions__superseded=False, summary_inclusions__condition_code='1',
        summary_inclusions__summary__environment=FiscalEnvironment.PRODUCTION,
        summary_inclusions__summary__status__in=(FiscalSummaryStatus.ACCEPTED,
                                                 FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION),
    )
    if since is not None:
        by_cdr &= Q(cdr_accepted_at__gte=since)
        # A summary has no «accepted at»; it is terminal once accepted, so its last change is when it was.
        by_summary &= Q(summary_inclusions__summary__updated_at__gte=since)
    return Q(environment=FiscalEnvironment.PRODUCTION, document_type__in=COPY_TYPES) & (by_cdr | by_summary)


def _void_settled_q(*, since=None) -> Q:
    from .models import FiscalEnvironment, FiscalVoidStatus

    q = Q(environment=FiscalEnvironment.PRODUCTION,
          status__in=(FiscalVoidStatus.ACCEPTED, FiscalVoidStatus.ACCEPTED_WITH_OBSERVATION))
    if since is not None:
        q &= Q(updated_at__gte=since)       # terminal once accepted: its last change is when it was
    return q


def _rows_for(targets, field: str) -> list:
    """Sealed `copy` rows for `targets` (documents or voids) whose company has an address."""
    from .models import FiscalDocumentMailDelivery as Delivery

    addresses: dict[int, str] = {}
    rows = []
    for target in targets:
        if target.company_id not in addresses:
            addresses[target.company_id] = copy_address(target.company)
        address = addresses[target.company_id]
        if address:
            rows.append(_new_row(company_id=target.company_id, address=address, kind=Delivery.Kind.COPY,
                                 **{f'{field}_id': target.pk}))
    return rows


def _create_rows(document_ids=(), void_ids=()) -> None:
    """A PENDING (sealed) `copy` row for each settled target whose company has an address."""
    from .models import FiscalDocument, FiscalDocumentMailDelivery as Delivery, FiscalVoidCommunication

    rows = []
    if document_ids:
        rows += _rows_for(FiscalDocument.objects.filter(_settled_q(), pk__in=list(document_ids))
                          .distinct().select_related('company').only('pk', 'company'), 'document')
    if void_ids:
        rows += _rows_for(FiscalVoidCommunication.objects.filter(_void_settled_q(), pk__in=list(void_ids))
                          .select_related('company').only('pk', 'company'), 'void_communication')
    if rows:
        # The partial UNIQUEs (one automatic copy per document / per void) turn a second settle into nothing.
        Delivery.objects.bulk_create(rows, ignore_conflicts=True)


def enqueue(document_ids=(), *, send: bool, void_ids=()) -> None:
    """
    Queue the copy of these targets INSIDE the transaction that settles them. NEVER raises.

    The rows are written in a savepoint of their own: a database error here rolls back the savepoint, never
    the settling transaction, and is only logged (the catch-up of `send_fiscal_copies` finds the target
    later). With `send`, ONE attempt per row runs after the commit, outside any transaction; without it (a
    daily summary of up to 500 boletas), nothing is drawn or sent inside the request: the command sends them.
    """
    ids = [pk for pk in document_ids if pk]
    voids = [pk for pk in void_ids if pk]
    if not ids and not voids:
        return
    try:
        with transaction.atomic():
            _create_rows(ids, voids)
    except Exception as exc:  # noqa: BLE001 — the copy never breaks the fiscal flow
        logger.error('The fiscal copy could not be queued for %d target(s) (%s)', len(ids) + len(voids),
                     type(exc).__name__)
        return
    if send:
        try:
            transaction.on_commit(lambda: _send_after_commit(ids, voids), robust=True)
        except Exception as exc:  # noqa: BLE001
            logger.error('The fiscal copy could not be scheduled (%s)', type(exc).__name__)


def _send_after_commit(document_ids, void_ids=()) -> None:
    """One attempt for each target's PENDING automatic copy. Whatever happens stays here."""
    from .models import FiscalDocumentMailDelivery as Delivery

    try:
        pending = list(Delivery.objects.filter(
            Q(document_id__in=list(document_ids)) | Q(void_communication_id__in=list(void_ids)),
            kind=Delivery.Kind.COPY, status=Delivery.Status.PENDING,
        ).values_list('pk', flat=True))
    except Exception as exc:  # noqa: BLE001
        logger.error('The fiscal copies could not be read after the commit (%s)', type(exc).__name__)
        return
    for pk in pending:
        try:
            attempt(pk)
        except Exception as exc:  # noqa: BLE001
            logger.error('Fiscal copy %s: the attempt after the commit failed (%s)', pk, type(exc).__name__)


def send_manual_copy(*, actor, document=None, void=None):
    """
    A copy asked for by a person: a new row (recipient sealed now, from the current setting), one attempt.
    `FiscalCopyUnavailable` when it cannot go.
    """
    from .models import FiscalDocumentMailDelivery as Delivery

    target = document if document is not None else void
    if document is not None and settlement(document) is None:
        raise FiscalCopyUnavailable(NOT_SETTLED)
    if void is not None and not void_settled(void):
        raise FiscalCopyUnavailable(VOID_NOT_SETTLED)
    address = copy_address(target.company)
    if not address:
        raise FiscalCopyUnavailable(NO_ADDRESS)
    row = _new_row(company_id=target.company_id, address=address, kind=Delivery.Kind.COPY_MANUAL,
                   requested_by=actor, document=document, void_communication=void)
    if not row.sealed_recipient:
        raise FiscalCopyUnavailable(NO_ROOT_KEY)
    row.save()
    delivery = attempt(row.pk)
    if delivery is not None and delivery.status == Delivery.Status.SENT:
        _close_automatic(document=document, void=void)
    return delivery


def _close_automatic(*, document=None, void=None) -> int:
    """
    A manual copy of this target went: its automatic row, if still PENDING or FAILED and not held by a worker,
    is SKIPPED («reenviada a mano»), so the command does not send the same copy again. One conditional UPDATE:
    a row a worker is sending right now is left alone (at least once).
    """
    from .models import FiscalDocumentMailDelivery as Delivery

    now = timezone.now()
    target = {'document': document} if document is not None else {'void_communication': void}
    return Delivery.objects.filter(
        _claim_is_free(now), kind=Delivery.Kind.COPY,
        status__in=(Delivery.Status.PENDING, Delivery.Status.FAILED), **target,
    ).update(status=Delivery.Status.SKIPPED, last_error=RESENT_BY_HAND[:Delivery.MAX_ERROR], updated_at=now)


def _claim_is_free(now) -> Q:
    return Q(claimed_at__isnull=True) | Q(claimed_at__lt=now - CLAIM_LEASE)


def due_for_retry(*, company=None):
    """
    The AUTOMATIC copies the command tries: pending or failed, fewer than `MAX_ATTEMPTS` tries, not held.

    A manual resend (`copy_manual`) is never retried by the command: the person saw it fail and decides.
    """
    from .models import FiscalDocumentMailDelivery as Delivery

    rows = Delivery.objects.filter(
        _claim_is_free(timezone.now()), kind=Delivery.Kind.COPY,
        status__in=(Delivery.Status.PENDING, Delivery.Status.FAILED), attempts__lt=MAX_ATTEMPTS)
    if company is not None:
        rows = rows.filter(company=company)
    return rows.order_by('pk')


def catch_up_since(settings_row, since=None):
    """
    From when the catch-up looks for settled targets without a copy, for one company.

    The later of: `since` (default: `DEFAULT_CATCH_UP_DAYS` days ago) and the moment the address was set in
    the settings screen (`fiscal_copy_email_set_at`). Configuring an address today never mails the years
    before it; the manual resend is there for an older document.
    """
    floor = since if since is not None else timezone.now() - timedelta(days=DEFAULT_CATCH_UP_DAYS)
    set_at = getattr(settings_row, 'fiscal_copy_email_set_at', None)
    return max(floor, set_at) if set_at is not None else floor


def missing_copies(*, company=None, since=None) -> dict:
    """
    `{'documents': [...], 'voids': [...]}`: settled targets inside each company's catch-up window, of
    companies with an address, that have no `copy` row at all.
    """
    from .models import CompanySettings, FiscalDocument, FiscalDocumentMailDelivery as Delivery, FiscalVoidCommunication

    rows = CompanySettings.objects.exclude(fiscal_copy_email='').select_related('company')
    if company is not None:
        rows = rows.filter(company=company)
    found = {'documents': [], 'voids': []}
    for row in rows:
        if not copy_address(row.company):
            continue
        start = catch_up_since(row, since)
        copied = Delivery.objects.filter(document_id=OuterRef('pk'), kind=Delivery.Kind.COPY)
        found['documents'] += list(
            FiscalDocument.objects.filter(_settled_q(since=start), company=row.company)
            .exclude(Exists(copied)).distinct().order_by('pk').values_list('pk', flat=True))
        voided = Delivery.objects.filter(void_communication_id=OuterRef('pk'), kind=Delivery.Kind.COPY)
        found['voids'] += list(
            FiscalVoidCommunication.objects.filter(_void_settled_q(since=start), company=row.company)
            .exclude(Exists(voided)).order_by('pk').values_list('pk', flat=True))
    return found


def create_missing(missing: dict) -> list[int]:
    """The `copy` rows of these targets (created if missing), as ids of rows still to send."""
    from .models import FiscalDocumentMailDelivery as Delivery

    documents, voids = list(missing.get('documents') or []), list(missing.get('voids') or [])
    _create_rows(documents, voids)
    return list(Delivery.objects.filter(
        Q(document_id__in=documents) | Q(void_communication_id__in=voids),
        kind=Delivery.Kind.COPY, status=Delivery.Status.PENDING,
    ).order_by('pk').values_list('pk', flat=True))


# ---------------------------------------------------------------------------
# One attempt
# ---------------------------------------------------------------------------

def _failure(exc) -> str:
    """What went wrong, without the server's words (they quote the recipient)."""
    from .models import FiscalDocumentMailDelivery as Delivery

    code = getattr(exc, 'smtp_code', None)
    text = type(exc).__name__ + (f' (SMTP {code})' if isinstance(code, int) else '')
    return text[:Delivery.MAX_ERROR]


def attempt(delivery_pk):
    """
    Try to send one row, ONCE. Never raises for a mail failure: the row says FAILED.

    NO LOCK AND NO TRANSACTION WHILE THE PDF IS DRAWN AND THE MAIL SERVER IS CALLED. The row is CLAIMED
    first by one conditional UPDATE (`claimed_at`, a lease of `CLAIM_LEASE`): a second process sees it held
    and leaves it; a process that died mid-send leaves a lease that expires and is taken again. The result is
    written by another UPDATE, which releases the claim. Returns the row as it was left, or None when another
    process holds it (or it is already sent or skipped).
    """
    from .integrations import secret_store
    from .models import FiscalDocumentMailDelivery as Delivery

    now = timezone.now()
    claimed = Delivery.objects.filter(
        _claim_is_free(now), pk=delivery_pk, status__in=(Delivery.Status.PENDING, Delivery.Status.FAILED),
    ).update(claimed_at=now, updated_at=now)
    if not claimed:
        return None

    delivery = Delivery.objects.select_related(
        'company', 'document', 'document__company', 'void_communication', 'void_communication__company',
    ).get(pk=delivery_pk)
    target = delivery.document or delivery.void_communication
    result = {'claimed_at': None}
    # The target's OWN company: the row's company is the same by construction, and checked.
    if target.company_id != delivery.company_id:
        skip = NOT_SETTLED
    elif delivery.document is not None:
        settled = settlement(delivery.document)
        skip = '' if settled is not None else NOT_SETTLED
    else:
        settled = None
        skip = '' if void_settled(delivery.void_communication) else VOID_NOT_SETTLED
    if not skip and not copy_address(target.company):
        skip = ADDRESS_REMOVED
    if skip:
        result.update(status=Delivery.Status.SKIPPED, last_error=skip[:Delivery.MAX_ERROR])
    else:
        result['attempts'] = F('attempts') + 1
        try:
            recipient = open_recipient(delivery)
        except secret_store.SecretStoreError:
            result.update(status=Delivery.Status.FAILED, last_error=UNSEALABLE[:Delivery.MAX_ERROR])
        else:
            try:
                if delivery.document is not None:
                    result['attachments'] = _send_document(delivery.document, settled, recipient)
                else:
                    result['attachments'] = _send_void(delivery.void_communication, recipient)
            except Exception as exc:  # noqa: BLE001 — a copy that did not go is a FAILED row, not an error page
                logger.error('Fiscal copy %s: not sent (%s)', delivery.pk, _failure(exc))
                result.update(status=Delivery.Status.FAILED, last_error=_failure(exc))
            else:
                result.update(status=Delivery.Status.SENT, sent_at=timezone.now(), last_error='')
    # Only while THIS claim still holds: a worker whose lease expired and was taken over never overwrites the
    # new holder's state (its mail may already have gone: at least once).
    written = Delivery.objects.filter(pk=delivery_pk, claimed_at=now).update(**result, updated_at=timezone.now())
    if not written:
        logger.warning('Fiscal copy %s: the claim was taken over by another worker before the result was written; '
                       'the result of this attempt is not recorded', delivery_pk)
    return Delivery.objects.get(pk=delivery_pk)


# ---------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------

def _safe_name(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9._-]', '', name)


def _base_name(document) -> str:
    return f'{document.issuer_tax_id}-{document.document_type}-{document.series}-{document.number}'


def _cdr_bytes(owner) -> bytes:
    return bytes(owner.cdr_raw) if owner.cdr_raw is not None else (owner.cdr_xml or '').encode('utf-8')


def _attachments(document, settled) -> tuple[list[tuple[str, bytes, str]], bool]:
    """`([(name, content, mimetype)], pdf_missing)`. The signed XML, the PDF, SUNAT's CDR."""
    from . import fiscal_pdf_services

    base = _base_name(document)
    files = [(_safe_name(f'{base}.XML'), document.signed_xml.encode('utf-8'), 'application/xml')]
    pdf_missing = False
    try:
        files.append((_safe_name(f'{base}.pdf'), fiscal_pdf_services.generate_fiscal_pdf(document),
                      'application/pdf'))
    except Exception as exc:  # noqa: BLE001 — the copy goes without the PDF, and says so
        logger.error('Fiscal document %s: the PDF for the copy could not be drawn (%s)',
                     document.pk, type(exc).__name__)
        pdf_missing = True

    if settled.summary is not None:
        owner, name = settled.summary, f'R-{document.issuer_tax_id}-{settled.summary.identifier}.XML'
    else:
        owner, name = document, f'R-{base}.XML'
    cdr = _cdr_bytes(owner)
    if cdr:
        files.append((_safe_name(name), cdr, 'application/xml'))
    return files, pdf_missing


def _money(total, currency: str) -> str:
    from .mail import format as fmt

    if (currency or 'PEN') == 'PEN':
        return fmt.money(total)
    return f'{currency} {total:,.2f}'


def _company_name(company, *fallbacks) -> str:
    from .company_settings import company_identity

    name = company_identity(company).name or next((f for f in fallbacks if f), '')
    return ' '.join((name or '').split())


def _status_phrase(document, settled) -> str:
    from .models import FiscalDocumentStatus, FiscalSummaryStatus

    if settled.summary is not None:
        observed = settled.summary.status == FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION
        return (f'informada en el resumen diario {settled.summary.identifier} aceptado por SUNAT'
                + (' con observaciones' if observed else ''))
    if document.status == FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION:
        return 'aceptada por SUNAT con observaciones'
    return 'aceptada por SUNAT'


def _reason(store: str) -> str:
    return (f'Recibes este correo porque {store or "la empresa"} configuró esta dirección como correo de '
            f'copia de sus comprobantes electrónicos.')


def _content(document, settled, attachments, pdf_missing) -> dict:
    """Everything the message says, once, for the template and the plain bodies alike."""
    from .mail import format as fmt

    store = _company_name(document.company, document.issuer_trade_name, document.issuer_legal_name)
    phrase = _status_phrase(document, settled)
    short = _SHORT_NAMES[document.document_type]
    full = _FULL_NAMES[document.document_type]
    fields = [
        ('Tipo', full),
        ('Serie y número', document.document_id),
        ('Fecha de emisión', fmt.date(document.issued_at)),
        ('Total', _money(document.total, document.currency)),
        ('Cliente', ' '.join((document.customer_legal_name or '').split())),
        ('Estado', phrase[:1].upper() + phrase[1:]),
    ]
    if document.original_document_id:
        fields.append(('Comprobante que modifica', document.original_document.document_id))
    return {
        'store': store,
        'subject': f'[{store}] {short} {document.document_id} {phrase}' if store
        else f'{short} {document.document_id} {phrase}',
        'title': f'{full} {document.document_id}',
        'intro': f'Copia interna de la {short.lower()} {document.document_id}, {phrase}.',
        'files': 'Adjuntos: ' + ', '.join(name for name, _, _ in attachments) + '.',
        'fields': [(k, v) for k, v in fields if v],
        'notice': PDF_MISSING if pdf_missing else '',
        'reason': _reason(store),
        'preheader': f'Copia interna de la {short.lower()} {document.document_id}. Los archivos van adjuntos.',
    }


def _void_message(void) -> tuple[list[tuple[str, bytes, str]], dict]:
    """The RA's XML and CDR, and what the message says: the voided documents by identifier only."""
    from .mail import format as fmt
    from .models import FiscalVoidStatus

    lines = list(void.lines.filter(superseded=False).select_related('document').order_by('line_id'))
    first = lines[0].document if lines else None
    ruc = first.issuer_tax_id if first is not None else (void.company.tax_id or '')
    files = [(_safe_name(f'{ruc}-{void.identifier}.XML'), (void.signed_xml or '').encode('utf-8'), 'application/xml')]
    cdr = _cdr_bytes(void)
    if cdr:
        files.append((_safe_name(f'R-{ruc}-{void.identifier}.XML'), cdr, 'application/xml'))
    phrase = 'aceptada por SUNAT' + (
        ' con observaciones' if void.status == FiscalVoidStatus.ACCEPTED_WITH_OBSERVATION else '')
    store = _company_name(void.company, *(
        (first.issuer_trade_name, first.issuer_legal_name) if first is not None else ()))
    voided = ', '.join(line.document.document_id for line in lines)
    fields = [
        ('Tipo', 'Comunicación de baja'),
        ('Identificador', void.identifier),
        ('Fecha de los comprobantes', fmt.date(void.reference_date)),
        ('Fecha de generación', fmt.date(void.issue_date)),
        ('Comprobantes dados de baja', voided),
        ('Estado', phrase[:1].upper() + phrase[1:]),
    ]
    content = {
        'store': store,
        'subject': (f'[{store}] ' if store else '') + f'Comunicación de baja {void.identifier} {phrase}',
        'title': f'Comunicación de baja {void.identifier}',
        'intro': f'Copia interna de la comunicación de baja {void.identifier} {phrase}. Da de baja: {voided}.',
        'files': 'Adjuntos: ' + ', '.join(name for name, _, _ in files) + '.',
        'fields': [(k, v) for k, v in fields if v],
        'notice': '',
        'reason': _reason(store),
        'preheader': f'Copia interna de la comunicación de baja {void.identifier}. Los archivos van adjuntos.',
    }
    return files, content


def _plain_bodies(content: dict) -> tuple[str, str]:
    """(text, html) without the template. Everything escaped."""
    lines = [content['title'], '', content['intro'], '']
    lines += [f'{name}: {value}' for name, value in content['fields']]
    lines += ['', content['files']]
    if content['notice']:
        lines += ['', content['notice']]
    lines += ['', content['reason']]
    h = _html.escape
    rows = ''.join(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280">{h(name)}</td><td>{h(value)}</td></tr>'
                   for name, value in content['fields'])
    notice = f'<p style="color:#b45309">{h(content["notice"])}</p>' if content['notice'] else ''
    html_body = (
        '<!DOCTYPE html><html><head><meta charset="UTF-8"></head>'
        '<body style="font-family:Arial,sans-serif;color:#111827;max-width:600px;margin:0 auto;padding:24px">'
        f'<h1 style="font-size:20px;margin:0 0 12px">{h(content["title"])}</h1>'
        f'<p>{h(content["intro"])}</p><table>{rows}</table>'
        f'<p>{h(content["files"])}</p>{notice}'
        f'<p style="color:#9ca3af;font-size:12px">{h(content["reason"])}</p>'
        '</body></html>'
    )
    return '\n'.join(lines), html_body


def _bodies(company, content: dict) -> tuple[str, str, str]:
    """(subject, text, html): the company's template when it has one, else the plain bodies."""
    from . import mail

    try:
        if mail.available(company):
            rendered = mail.render('fiscal_copy', mail.builders.fiscal_copy(content), company=company)
            return rendered.subject, rendered.text, rendered.html
    except Exception as exc:  # noqa: BLE001
        logger.error('Company %s: the e-mail template could not be filled (%s); sending the plain copy',
                     getattr(company, 'pk', None), type(exc).__name__)
    text, html_body = _plain_bodies(content)
    return content['subject'], text, html_body


def _deliver(company, content: dict, attachments, address: str) -> list[str]:
    subject, text_body, html_body = _bodies(company, content)
    message = EmailMultiAlternatives(
        subject=' '.join(subject.split()), body=text_body, from_email=settings.DEFAULT_FROM_EMAIL, to=[address])
    message.attach_alternative(html_body, 'text/html')
    for name, data, mimetype in attachments:
        message.attach(name, data, mimetype)
    if not message.send(fail_silently=False):
        raise RuntimeError('the mail backend reported nothing sent')
    return [name for name, _, _ in attachments]


def _send_document(document, settled, address: str) -> list[str]:
    """Build and send one document's copy. Raises on any failure; returns the attachment names that went."""
    attachments, pdf_missing = _attachments(document, settled)
    return _deliver(document.company, _content(document, settled, attachments, pdf_missing), attachments, address)


def _send_void(void, address: str) -> list[str]:
    """Build and send one void communication's copy (no PDF). Raises on any failure."""
    attachments, content = _void_message(void)
    return _deliver(void.company, content, attachments, address)

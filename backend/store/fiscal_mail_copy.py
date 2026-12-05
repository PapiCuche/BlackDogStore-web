"""
FISCAL-MAIL-COPY — an internal copy of each settled electronic document, to the address the company configured.

WHAT GOES, AND WHEN
-------------------
A production document of type 01, 03, 07 or 08 once SUNAT SETTLED it:

  01 / 07 / 08  accepted by its CDR (`ACCEPTED` or `ACCEPTED_WITH_OBSERVATION`), on the send or on a
                reconciliation — the two places in `fiscal_services` that stamp `cdr_accepted_at`;
  03            included (not superseded, condition «adicionar») in a daily summary SUNAT ACCEPTED —
                `fiscal_summary_services._apply_summary_cdr`. The boleta's own status does not change.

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
`catch_up_since` (the last `DEFAULT_CATCH_UP_DAYS` days, never before the address was configured).

AT LEAST ONCE, NOT EXACTLY ONCE. A row is CLAIMED with a lease (`claimed_at`, `CLAIM_LEASE`) before it is
sent, and released when the result is written. If the process dies after the mail server accepted the
message and before that write, the row stays claimed (or FAILED, if the write itself failed); once the
lease expires the command sends it again. A duplicate copy in an internal mailbox is the accepted cost; a
copy that never arrives is not.

THE ADDRESS. Read from the document's OWN company each time a copy is sent, never stored: the row keeps it
masked and as a keyed digest (`order_document_copy.mask_email` / `recipient_digest`), like the manual copy
of a sale. `last_error` keeps the type of failure and the SMTP code, never the server's text (it quotes
the recipient).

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
NOT_SETTLED = ('El comprobante no está aceptado por SUNAT en producción (ni informado en un resumen diario '
               'aceptado): no se envía copia.')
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


def _create_rows(document_ids) -> None:
    """A PENDING `copy` row for each of these documents that is settled and whose company has an address."""
    from .models import FiscalDocument, FiscalDocumentMailDelivery as Delivery

    documents = list(FiscalDocument.objects.filter(_settled_q(), pk__in=list(document_ids))
                     .distinct().select_related('company').only('pk', 'company'))
    addresses = {}
    rows = []
    for document in documents:
        if document.company_id not in addresses:
            addresses[document.company_id] = bool(copy_address(document.company))
        if addresses[document.company_id]:
            rows.append(Delivery(company_id=document.company_id, document_id=document.pk, kind=Delivery.Kind.COPY))
    if rows:
        # The partial UNIQUE (document, kind='copy') turns a second acceptance into nothing.
        Delivery.objects.bulk_create(rows, ignore_conflicts=True)


def enqueue(document_ids, *, send: bool) -> None:
    """
    Queue the copy of these documents INSIDE the transaction that settles them. NEVER raises.

    The rows are written in a savepoint of their own: a database error here rolls back the savepoint, never
    the settling transaction, and is only logged (the catch-up of `send_fiscal_copies` finds the document
    later). With `send`, ONE attempt per row runs after the commit, outside any transaction; without it (a
    daily summary of up to 500 boletas), nothing is drawn or sent inside the request: the command sends them.
    """
    ids = [pk for pk in document_ids if pk]
    if not ids:
        return
    try:
        with transaction.atomic():
            _create_rows(ids)
    except Exception as exc:  # noqa: BLE001 — the copy never breaks the fiscal flow
        logger.error('The fiscal copy could not be queued for %d document(s) (%s)', len(ids), type(exc).__name__)
        return
    if send:
        try:
            transaction.on_commit(lambda: _send_after_commit(ids), robust=True)
        except Exception as exc:  # noqa: BLE001
            logger.error('The fiscal copy could not be scheduled (%s)', type(exc).__name__)


def _send_after_commit(document_ids) -> None:
    """One attempt for each document's PENDING automatic copy. Whatever happens stays here."""
    from .models import FiscalDocumentMailDelivery as Delivery

    try:
        pending = list(Delivery.objects.filter(
            document_id__in=document_ids, kind=Delivery.Kind.COPY, status=Delivery.Status.PENDING,
        ).values_list('pk', flat=True))
    except Exception as exc:  # noqa: BLE001
        logger.error('The fiscal copies could not be read after the commit (%s)', type(exc).__name__)
        return
    for pk in pending:
        try:
            attempt(pk)
        except Exception as exc:  # noqa: BLE001
            logger.error('Fiscal copy %s: the attempt after the commit failed (%s)', pk, type(exc).__name__)


def send_manual_copy(document, *, actor):
    """A copy asked for by a person: always a new row, one attempt. `FiscalCopyUnavailable` when it cannot go."""
    from .models import FiscalDocumentMailDelivery as Delivery

    if settlement(document) is None:
        raise FiscalCopyUnavailable(NOT_SETTLED)
    if not copy_address(document.company):
        raise FiscalCopyUnavailable(NO_ADDRESS)
    delivery = Delivery.objects.create(
        company=document.company, document=document, kind=Delivery.Kind.COPY_MANUAL, requested_by=actor)
    return attempt(delivery.pk)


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
    From when the catch-up looks for settled documents without a copy, for one company.

    The later of: `since` (default: `DEFAULT_CATCH_UP_DAYS` days ago) and the moment the address was set in
    the settings screen (`fiscal_copy_email_set_at`). Configuring an address today never mails the years
    before it; the manual resend is there for an older document.
    """
    floor = since if since is not None else timezone.now() - timedelta(days=DEFAULT_CATCH_UP_DAYS)
    set_at = getattr(settings_row, 'fiscal_copy_email_set_at', None)
    return max(floor, set_at) if set_at is not None else floor


def missing_copies(*, company=None, since=None) -> list[int]:
    """Settled documents (inside each company's catch-up window) of companies with an address, and no `copy` row."""
    from .models import CompanySettings, FiscalDocument, FiscalDocumentMailDelivery as Delivery

    rows = CompanySettings.objects.exclude(fiscal_copy_email='').select_related('company')
    if company is not None:
        rows = rows.filter(company=company)
    found: list[int] = []
    for row in rows:
        if not copy_address(row.company):
            continue
        has_copy = Delivery.objects.filter(document_id=OuterRef('pk'), kind=Delivery.Kind.COPY)
        found += list(
            FiscalDocument.objects.filter(_settled_q(since=catch_up_since(row, since)), company=row.company)
            .exclude(Exists(has_copy)).distinct().order_by('pk').values_list('pk', flat=True))
    return found


def create_missing(document_ids) -> list[int]:
    """The `copy` rows of these documents (created if missing), as ids of rows still to send."""
    from .models import FiscalDocumentMailDelivery as Delivery

    _create_rows(document_ids)
    return list(Delivery.objects.filter(
        document_id__in=list(document_ids), kind=Delivery.Kind.COPY, status=Delivery.Status.PENDING,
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
    from .models import FiscalDocumentMailDelivery as Delivery

    now = timezone.now()
    claimed = Delivery.objects.filter(
        _claim_is_free(now), pk=delivery_pk, status__in=(Delivery.Status.PENDING, Delivery.Status.FAILED),
    ).update(claimed_at=now, updated_at=now)
    if not claimed:
        return None

    delivery = Delivery.objects.select_related('document', 'document__company').get(pk=delivery_pk)
    document = delivery.document
    result = {'claimed_at': None}
    # The address is ALWAYS the document's own company's: the row's company is the same by construction.
    settled = settlement(document) if delivery.company_id == document.company_id else None
    address = copy_address(document.company) if settled is not None else ''
    if settled is None or not address:
        result.update(status=Delivery.Status.SKIPPED,
                      last_error=(NOT_SETTLED if settled is None else NO_ADDRESS)[:Delivery.MAX_ERROR])
    else:
        result.update(recipient_masked=mask_email(address), recipient_digest=recipient_digest(address),
                      attempts=F('attempts') + 1)
        try:
            result['attachments'] = _send(document, settled, address)
        except Exception as exc:  # noqa: BLE001 — a copy that did not go is a FAILED row, not an error page
            logger.error('Fiscal document %s: the copy was not sent (%s)', document.pk, _failure(exc))
            result.update(status=Delivery.Status.FAILED, last_error=_failure(exc))
        else:
            result.update(status=Delivery.Status.SENT, sent_at=timezone.now(), last_error='')
    Delivery.objects.filter(pk=delivery_pk).update(**result, updated_at=timezone.now())
    return Delivery.objects.get(pk=delivery_pk)


# ---------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------

def _safe_name(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9._-]', '', name)


def _base_name(document) -> str:
    return f'{document.issuer_tax_id}-{document.document_type}-{document.series}-{document.number}'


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
    cdr = bytes(owner.cdr_raw) if owner.cdr_raw is not None else (owner.cdr_xml or '').encode('utf-8')
    if cdr:
        files.append((_safe_name(name), cdr, 'application/xml'))
    return files, pdf_missing


def _money(total, currency: str) -> str:
    from .mail import format as fmt

    if (currency or 'PEN') == 'PEN':
        return fmt.money(total)
    return f'{currency} {total:,.2f}'


def _company_name(document) -> str:
    from .company_settings import company_identity

    name = (company_identity(document.company).name or document.issuer_trade_name
            or document.issuer_legal_name or '')
    return ' '.join(name.split())


def _status_phrase(document, settled) -> str:
    from .models import FiscalDocumentStatus, FiscalSummaryStatus

    if settled.summary is not None:
        observed = settled.summary.status == FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION
        return (f'informada en el resumen diario {settled.summary.identifier} aceptado por SUNAT'
                + (' con observaciones' if observed else ''))
    if document.status == FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION:
        return 'aceptada por SUNAT con observaciones'
    return 'aceptada por SUNAT'


def _content(document, settled, attachments, pdf_missing) -> dict:
    """Everything the message says, once, for the template and the plain bodies alike."""
    from .mail import format as fmt

    store = _company_name(document)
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
        'reason': (f'Recibes este correo porque {store or "la empresa"} configuró esta dirección como correo de '
                   f'copia de sus comprobantes electrónicos.'),
        'preheader': f'Copia interna de la {short.lower()} {document.document_id}. Los archivos van adjuntos.',
    }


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


def _bodies(document, content: dict) -> tuple[str, str, str]:
    """(subject, text, html): the company's template when it has one, else the plain bodies."""
    from . import mail

    company = document.company
    try:
        if mail.available(company):
            rendered = mail.render('fiscal_copy', mail.builders.fiscal_copy(content), company=company)
            return rendered.subject, rendered.text, rendered.html
    except Exception as exc:  # noqa: BLE001
        logger.error('Fiscal document %s: the e-mail template could not be filled (%s); sending the plain copy',
                     document.pk, type(exc).__name__)
    text, html_body = _plain_bodies(content)
    return content['subject'], text, html_body


def _send(document, settled, address: str) -> list[str]:
    """Build and send one copy. Raises on any failure; returns the attachment names that went."""
    attachments, pdf_missing = _attachments(document, settled)
    content = _content(document, settled, attachments, pdf_missing)
    subject, text_body, html_body = _bodies(document, content)
    message = EmailMultiAlternatives(
        subject=' '.join(subject.split()), body=text_body, from_email=settings.DEFAULT_FROM_EMAIL, to=[address])
    message.attach_alternative(html_body, 'text/html')
    for name, data, mimetype in attachments:
        message.attach(name, data, mimetype)
    if not message.send(fail_silently=False):
        raise RuntimeError('the mail backend reported nothing sent')
    return [name for name, _, _ in attachments]

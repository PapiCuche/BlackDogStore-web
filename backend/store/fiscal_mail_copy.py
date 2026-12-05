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

ONE AUTOMATIC COPY PER DOCUMENT. `FiscalDocumentMailDelivery` (kind `copy`) has a partial UNIQUE on the
document; acceptance, reconciliation, a second summary poll and the retry command all go through
`get_or_create`, so a document is copied at most once by the system. A person may resend it by hand
(`send_manual_copy`, kind `copy_manual`), as many times as they ask.

NEVER IN THE WAY OF THE FISCAL FLOW. The copy is scheduled with `transaction.on_commit(..., robust=True)`
from inside the transaction that settles the document, and everything it does is wrapped: a mail server
that is down, a PDF that cannot be drawn, a bug here — the document stays as SUNAT left it and the request
that settled it answers as it would have. A failure is a FAILED row, retried by `send_fiscal_copies`.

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

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.utils import timezone

from .order_document_copy import CopyAddressError, mask_email, normalise_recipient, recipient_digest

logger = logging.getLogger(__name__)

#: How many times the retry command tries one copy before leaving it FAILED for a person.
MAX_ATTEMPTS = 5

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
# Scheduling (called from the fiscal flow)
# ---------------------------------------------------------------------------

def schedule(document_ids) -> None:
    """
    Copy these documents once the current transaction commits. NEVER raises.

    Called from inside the transaction that settles them, so a rollback sends nothing. `robust=True`:
    whatever happens after the commit stays after the commit.
    """
    try:
        ids = [pk for pk in document_ids if pk]
        if ids:
            transaction.on_commit(lambda: _after_commit(ids), robust=True)
    except Exception as exc:  # noqa: BLE001 — the copy never breaks the fiscal flow
        logger.error('The fiscal copy could not be scheduled (%s)', type(exc).__name__)


def _after_commit(ids) -> None:
    for pk in ids:
        try:
            copy_automatically(pk)
        except Exception as exc:  # noqa: BLE001
            logger.error('Fiscal document %s: the automatic copy failed (%s)', pk, type(exc).__name__)


def copy_automatically(document_pk):
    """
    The automatic copy of one document: its row (created once) and, while it is PENDING, the send.

    Returns the row, or None when nothing is due (not settled, no address).
    """
    from .models import FiscalDocument, FiscalDocumentMailDelivery as Delivery

    document = FiscalDocument.objects.select_related('company').filter(pk=document_pk).first()
    if document is None or settlement(document) is None or not copy_address(document.company):
        return None
    try:
        with transaction.atomic():
            delivery, _ = Delivery.objects.get_or_create(
                document=document, kind=Delivery.Kind.COPY, defaults={'company': document.company})
    except IntegrityError:
        delivery = Delivery.objects.get(document=document, kind=Delivery.Kind.COPY)
    if delivery.status != Delivery.Status.PENDING:
        # Sent, skipped, or failed and left to the retry command: never a second copy from here.
        return delivery
    return attempt(delivery.pk)


def send_manual_copy(document, *, actor):
    """A copy asked for by a person: always a new row. `FiscalCopyUnavailable` when it cannot go."""
    from .models import FiscalDocumentMailDelivery as Delivery

    if settlement(document) is None:
        raise FiscalCopyUnavailable(NOT_SETTLED)
    if not copy_address(document.company):
        raise FiscalCopyUnavailable(NO_ADDRESS)
    delivery = Delivery.objects.create(
        company=document.company, document=document, kind=Delivery.Kind.COPY_MANUAL, requested_by=actor)
    return attempt(delivery.pk)


def due_for_retry(*, company=None):
    """The rows the retry command tries: pending or failed, fewer than `MAX_ATTEMPTS` tries."""
    from .models import FiscalDocumentMailDelivery as Delivery

    rows = Delivery.objects.filter(
        status__in=(Delivery.Status.PENDING, Delivery.Status.FAILED), attempts__lt=MAX_ATTEMPTS)
    if company is not None:
        rows = rows.filter(company=company)
    return rows.order_by('pk')


# ---------------------------------------------------------------------------
# One attempt
# ---------------------------------------------------------------------------

def _failure(exc) -> str:
    """What went wrong, without the server's words (they quote the recipient)."""
    code = getattr(exc, 'smtp_code', None)
    text = type(exc).__name__ + (f' (SMTP {code})' if isinstance(code, int) else '')
    from .models import FiscalDocumentMailDelivery as Delivery

    return text[:Delivery.MAX_ERROR]


def attempt(delivery_pk):
    """
    Try to send one row. Never raises for a mail failure: the row says FAILED.

    The row is locked for the attempt (`skip_locked`): a retry and an automatic copy at the same moment
    do not both send. Returns the row as it was left, or None when another process holds it.
    """
    from .models import FiscalDocumentMailDelivery as Delivery

    with transaction.atomic():
        delivery = (Delivery.objects.select_for_update(skip_locked=True, of=('self',))
                    .select_related('document', 'document__company', 'company').filter(pk=delivery_pk).first())
        if delivery is None:
            return None
        if delivery.status in (Delivery.Status.SENT, Delivery.Status.SKIPPED):
            return delivery
        document = delivery.document
        # The address is ALWAYS the document's own company's: the row's company is the same by construction.
        if delivery.company_id != document.company_id:
            delivery.status, delivery.last_error = Delivery.Status.SKIPPED, 'Empresa distinta de la del comprobante.'
            delivery.save(update_fields=['status', 'last_error', 'updated_at'])
            return delivery
        settled = settlement(document)
        address = copy_address(document.company)
        if settled is None or not address:
            delivery.status = Delivery.Status.SKIPPED
            delivery.last_error = (NOT_SETTLED if settled is None else NO_ADDRESS)[:Delivery.MAX_ERROR]
            delivery.save(update_fields=['status', 'last_error', 'updated_at'])
            return delivery

        delivery.recipient_masked = mask_email(address)
        delivery.recipient_digest = recipient_digest(address)
        delivery.attempts += 1
        try:
            delivery.attachments = _send(document, settled, address)
        except Exception as exc:  # noqa: BLE001 — a copy that did not go is a FAILED row, not an error page
            logger.error('Fiscal document %s: the copy was not sent (%s)', document.pk, _failure(exc))
            delivery.status = Delivery.Status.FAILED
            delivery.last_error = _failure(exc)
        else:
            delivery.status = Delivery.Status.SENT
            delivery.sent_at = timezone.now()
            delivery.last_error = ''
        delivery.save(update_fields=[
            'recipient_masked', 'recipient_digest', 'attempts', 'attachments', 'status', 'last_error',
            'sent_at', 'updated_at'])
        return delivery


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

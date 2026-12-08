"""
TRADE-IN VALUATION PRO · Phase 5a — `/api/admin/trade-in/quotes/…`: the trade-in quotes for the panel.

AUTHORITY (docs/adr-trade-in-valuation.md §4):
    sales.tradein.view         list and read quotes (identifiers masked; internal estimates only with
                               `sales.tradein.tariff.view` or `costs.view`)
    sales.tradein.value        generate from an assessment, issue, record the customer's answer, cancel, revise
    sales.tradein.approve      approve or reject a quote that needs it (`approve_own` for one's own, with a reason)

The company comes from the session; a quote is reached only in a branch the caller reaches; anything else answers
404. A sales quote's price is shown only to whoever may compose quotes.
"""
from __future__ import annotations

from django.http import HttpResponse
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import trade_in_assessment as assessments
from . import trade_in_eligibility as eligibility
from . import trade_in_quote as quotes
from . import trade_in_stage as stages
from . import trade_in_tariff as tariff
from .models import TradeInAssessment, TradeInQuote
from .tenancy import has_capability, visible_branches
from .throttles import AdminSalesQuotesThrottle, AdminSalesQuoteWriteThrottle, TradeInQuoteStatusThrottle
from .trade_in_assessment_views import without_asking
from .trade_in_tariff_views import _body, _company, _error, _not_found, _person


def _money(value):
    return None if value is None else str(value)


def _public_url(q):
    from . import trade_in_quote_public as public

    if q.issued_at is None or q.valid_until is None or q.effective_status not in public.PUBLIC_STATUSES:
        return None
    return public.url_for(q)


def quote_stage(q) -> dict:
    """The owner's stage of the device this revision quotes (docs/adr-trade-in-v2-cotizador.md §3.8). A superseded
    revision reads its number's current one: «reemplazada» is never a stage."""
    if q.status != TradeInQuote.STATUS_SUPERSEDED:
        current = (q.status, q.valid_until, q.eligibility)
    elif hasattr(q, 'current_status'):          # the list's annotations (`_quotes`): no query per row
        current = (q.current_status, q.current_valid_until, q.current_eligibility)
    else:
        current = (TradeInQuote.objects.filter(company_id=q.company_id, number=q.number)
                   .exclude(status=TradeInQuote.STATUS_SUPERSEDED).order_by('-revision')
                   .values_list('status', 'valid_until', 'eligibility').first()) or (None, None, q.eligibility)
    status, valid_until, verdict = current
    return stages.payload(stages.stage_of(assessment_status=q.assessment.status, eligibility=verdict,
                                          quote_status=status, quote_valid_until=valid_until))


def quote_payload(user, company, q, *, full=True) -> dict:
    effective = q.effective_status
    check = q.assessment.device_check
    body = {
        'id': q.pk, 'number': q.label, 'revision': q.revision, 'status': effective, 'stored_status': q.status,
        'status_label': dict(TradeInQuote.STATUS_CHOICES).get(effective, effective),
        'branch': q.branch_id, 'assessment': q.assessment_id,
        'device': ' '.join(p for p in (q.assessment.brand, q.assessment.model_name, q.assessment.capacity) if p),
        'imei': eligibility.masked(check.imei_last4), 'serial': eligibility.masked(check.serial_last4),
        'eligibility': q.eligibility, 'eligibility_label': assessments.LABELS.get(q.eligibility, ''),
        'printable_eligibility': q.printable_eligibility, 'needs_approval': q.needs_approval,
        'offered_value': _money(q.offered_value), 'currency': q.currency,
        'issued_at': q.issued_at, 'valid_until': q.valid_until,
        'valid_until_display': quotes.display_valid_until(company, q),
        'created_at': q.created_at,
        **quote_stage(q),
    }
    if not full:
        return body
    from .trade_in_assessment_views import progress_of

    body['progress'] = progress_of(company, q.assessment, q.rule_set_version)
    shows_price = (not q.assessment.target_sales_quote_id
                   or has_capability(user, company, assessments.CAP_QUOTES_MANAGE))
    internal = (has_capability(user, company, tariff.CAP_VIEW) or has_capability(user, company, 'costs.view'))
    can_value = has_capability(user, company, quotes.CAP_VALUE)
    approver = has_capability(user, company, quotes.CAP_APPROVE)
    pending = q.status == TradeInQuote.STATUS_PENDING_APPROVAL
    body.update({
        'computed_value': _money(q.computed_value), 'adjustment_reason': q.adjustment_reason,
        'max_reception_value': _money(q.max_reception_value),
        'target_price': _money(q.target_price) if shows_price else None,
        'difference': _money(q.difference) if shows_price else None,
        'conditions': q.conditions,
        'calculation': without_asking(q.calculation, can_value),
        'revision_reason': q.revision_reason, 'source_quote': q.source_quote_id,
        'approval_kind': q.approval_kind, 'approved_by': _person(q.approved_by), 'approved_at': q.approved_at,
        'issued_by': _person(q.issued_by), 'decided_by': _person(q.decided_by), 'decided_at': q.decided_at,
        'decision_note': q.decision_note, 'created_by': _person(q.created_by),
        # TRADE-IN-TICKET-01: how the customer answered (staff only: never printed, never on the public page).
        'decision_channel': q.decision_channel,
        'decision_channel_label': dict(TradeInQuote.DECISION_CHANNEL_CHOICES).get(q.decision_channel, ''),
        # TRADE-IN-TICKET-01: the newest ticket of THIS revision (automatic or manual), for the panel to follow.
        'latest_print_job': latest_print_job(company, q),
        # Each sibling's EFFECTIVE status: an issued revision past its instant says «Vencida» before the cron too.
        'revisions': [{'id': r.pk, 'revision': r.revision, 'status': r.effective_status}
                      for r in TradeInQuote.objects.filter(company=company, number=q.number).order_by('revision')],
        # Phase 7: the address the paper's QR prints, for a revision that HAS a page (5c: issued once); else None.
        'public_url': _public_url(q),
        'actions': {
            'approve': pending and approver and (user.pk not in quotes._authors(q)
                                                 or has_capability(user, company, quotes.CAP_APPROVE_OWN)),
            'reject': pending and approver,
            'issue': can_value and q.status == TradeInQuote.STATUS_APPROVED,
            'decide': can_value and q.status == TradeInQuote.STATUS_ISSUED and not q.is_expired,
            'cancel': can_value and q.status in (TradeInQuote.STATUS_PENDING_APPROVAL, TradeInQuote.STATUS_APPROVED),
            'revise': can_value and (q.status in TradeInQuote.REVISABLE),
        },
    })
    if can_value:
        # E1: asked vs calculated vs maximum vs final, from this revision's own frozen columns.
        body['negotiation'] = {'customer_asking': _money(q.customer_asking_price), 'computed': _money(q.computed_value),
                               'maximum': _money(q.max_reception_value), 'offered': _money(q.offered_value)}
    if internal:
        body['internal'] = {'refurbishment_cost': _money(q.refurbishment_cost), 'resale_value': _money(q.resale_value),
                            'target_margin': _money(q.target_margin)}
    return body


def print_job_payload(job) -> dict:
    """A ticket of a revision as the panel follows it (`state`: pending, printed or failed)."""
    from .models import PrintJob

    return {'id': job.pk, 'status': job.status, 'status_label': job.get_status_display(),
            'state': quotes.print_state(job), 'auto': job.reason == PrintJob.Reason.AUTO,
            'printer_name': job.printer.name, 'created_at': job.created_at, 'printed_at': job.printed_at}


def latest_print_job(company, q):
    """The newest print job of this revision (automatic or manual), or None."""
    from .models import PrintJob

    job = (PrintJob.objects.filter(company=company, trade_in_quote=q).select_related('printer')
           .order_by('-pk').first())
    return None if job is None else print_job_payload(job)


class _Base(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        if self.request.method in ('POST', 'PATCH', 'PUT'):
            return [AdminSalesQuoteWriteThrottle()]
        return [AdminSalesQuotesThrottle()]


def _quotes(user, company):
    from django.db.models import OuterRef, Subquery

    current = (TradeInQuote.objects.filter(company=OuterRef('company'), number=OuterRef('number'))
               .exclude(status=TradeInQuote.STATUS_SUPERSEDED).order_by('-revision'))
    return (TradeInQuote.objects.filter(company=company, branch__in=visible_branches(user, company))
            .select_related('branch', 'assessment__device_check', 'approved_by', 'issued_by', 'decided_by',
                            'created_by')
            # The number's current revision, for a superseded row's stage (`quote_stage`) without a query per row.
            .annotate(current_status=Subquery(current.values('status')[:1]),
                      current_valid_until=Subquery(current.values('valid_until')[:1]),
                      current_eligibility=Subquery(current.values('eligibility')[:1])))


class AdminTradeInQuoteListView(_Base):
    def get(self, request):
        company, error = _company(request, quotes.CAP_VIEW)
        if error:
            return error
        rows = _quotes(request.user, company)
        wanted = (request.query_params.get('status') or 'current').strip()
        from django.db.models import Q
        from django.utils import timezone

        now = timezone.now()
        if wanted == 'current':
            rows = rows.exclude(status=TradeInQuote.STATUS_SUPERSEDED)
        elif wanted == TradeInQuote.STATUS_ISSUED:
            # Derived, like every read: an issued quote past its instant is «Vencida», not «Emitida».
            rows = rows.filter(status=TradeInQuote.STATUS_ISSUED, valid_until__gt=now)
        elif wanted == TradeInQuote.STATUS_EXPIRED:
            rows = rows.filter(Q(status=TradeInQuote.STATUS_EXPIRED)
                               | Q(status=TradeInQuote.STATUS_ISSUED, valid_until__lte=now))
        elif wanted in dict(TradeInQuote.STATUS_CHOICES):
            rows = rows.filter(status=wanted)
        elif wanted != 'all':
            return Response({'detail': 'Estado no reconocido.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'results': [quote_payload(request.user, company, q, full=False) for q in rows[:100]]})

    def post(self, request):
        company, error = _company(request, quotes.CAP_VALUE)
        if error:
            return error
        raw = _body(request).get('assessment')
        try:
            pk = int(raw)
        except (TypeError, ValueError):
            return Response({'detail': 'Indica la evaluación.', 'field': 'assessment'},
                            status=status.HTTP_400_BAD_REQUEST)
        found = TradeInAssessment.objects.filter(company=company, pk=pk,
                                                 branch__in=visible_branches(request.user, company)).first()
        if found is None:
            return _not_found()
        try:
            created = quotes.generate(actor=request.user, company=company, assessment=found, request=request)
        except tariff.TariffError as exc:
            return _error(exc)
        return Response(quote_payload(request.user, company, _quotes(request.user, company).get(pk=created.pk)),
                        status=status.HTTP_201_CREATED)


class AdminTradeInQuoteDetailView(_Base):
    def get(self, request, pk):
        company, error = _company(request, quotes.CAP_VIEW)
        if error:
            return error
        found = _quotes(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        return Response(quote_payload(request.user, company, found))


def _act(request, pk, capability, action):
    company, error = _company(request, capability)
    if error:
        return error
    found = _quotes(request.user, company).filter(pk=pk).first()
    if found is None:
        return _not_found()
    try:
        result = action(company, found)
    except tariff.TariffError as exc:
        return _error(exc)
    target = result.pk if isinstance(result, TradeInQuote) else pk
    if not has_capability(request.user, company, quotes.CAP_VIEW):
        return Response({'id': target})
    return Response(quote_payload(request.user, company, _quotes(request.user, company).get(pk=target)))


class AdminTradeInQuoteApproveView(_Base):
    def post(self, request, pk):
        return _act(request, pk, quotes.CAP_APPROVE, lambda c, q: quotes.approve(
            actor=request.user, company=c, quote=q, note=_body(request).get('note'), request=request))


class AdminTradeInQuoteRejectView(_Base):
    def post(self, request, pk):
        return _act(request, pk, quotes.CAP_APPROVE, lambda c, q: quotes.reject(
            actor=request.user, company=c, quote=q, note=_body(request).get('note'), request=request))


class AdminTradeInQuoteIssueView(_Base):
    """POST — issue; then (TRADE-IN-TICKET-01) its ticket on the branch's automatic printer, once per revision. The
    answer carries `print` {status, job_id, reason, printer_name}; a queue that fails never undoes the issue."""

    def post(self, request, pk):
        printed = {}

        def issue(company, quote):
            issued = quotes.issue(actor=request.user, company=company, quote=quote, request=request)
            printed.update(quotes.auto_print_issued(actor=request.user, company=company, quote=issued,
                                                    request=request))
            return issued

        response = _act(request, pk, quotes.CAP_VALUE, issue)
        if printed and response.status_code == status.HTTP_200_OK:
            # The payload was read after the job was enqueued: its `latest_print_job` already names it.
            response.data['print'] = printed
        return response


class AdminTradeInQuoteAcceptView(_Base):
    def post(self, request, pk):
        return _act(request, pk, quotes.CAP_VALUE, lambda c, q: quotes.decide(
            actor=request.user, company=c, quote=q, accepted=True, note=_body(request).get('note'),
            channel=_body(request).get('decision_channel'), request=request))


class AdminTradeInQuoteDeclineView(_Base):
    def post(self, request, pk):
        return _act(request, pk, quotes.CAP_VALUE, lambda c, q: quotes.decide(
            actor=request.user, company=c, quote=q, accepted=False, note=_body(request).get('note'),
            channel=_body(request).get('decision_channel'), request=request))


class AdminTradeInQuoteCancelView(_Base):
    def post(self, request, pk):
        return _act(request, pk, quotes.CAP_VALUE, lambda c, q: quotes.cancel(
            actor=request.user, company=c, quote=q, reason=_body(request).get('reason'), request=request))


class AdminTradeInQuoteReviseView(_Base):
    def post(self, request, pk):
        return _act(request, pk, quotes.CAP_VALUE, lambda c, q: quotes.revise(
            actor=request.user, company=c, quote=q, data=_body(request), request=request))


class AdminTradeInQuotePdfView(APIView):
    """GET /<pk>/pdf/?format=a4|ticket80 — the paper of THIS revision, from its frozen snapshot. Audited."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminSalesQuotesThrottle]

    def perform_content_negotiation(self, request, force=False):
        # `?format=a4|ticket80` names the PAPER, not a DRF renderer.
        return super().perform_content_negotiation(request, force=True)

    def get(self, request, pk):
        from . import trade_in_quote_documents as documents
        from .models import AdminAuditLog

        company, error = _company(request, quotes.CAP_VIEW)
        if error:
            return error
        found = _quotes(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        kind = (request.query_params.get('format') or 'a4').strip()
        if kind not in ('a4', 'ticket80'):
            return Response({'detail': 'Formato no reconocido: a4 o ticket80.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            show_price = documents.shows_price(found, request.user)
            pdf = (documents.render_a4_pdf(found, show_price=show_price) if kind == 'a4'
                   else documents.render_ticket_pdf(found, show_price=show_price))
        except documents.DocumentError as exc:
            return Response({'detail': str(exc), 'code': 'not_issued'}, status=status.HTTP_409_CONFLICT)
        AdminAuditLog.log(actor=request.user, action='trade_in_quote_pdf_downloaded', target_type='trade_in_quote',
                          target_id=found.pk, metadata={'company_id': company.pk, 'format': kind,
                                                        'number': found.label},
                          request=request, company=company)
        disposition = 'inline' if request.query_params.get('inline') == '1' else 'attachment'
        response = HttpResponse(pdf, content_type='application/pdf')
        response['Content-Disposition'] = f'{disposition}; filename="{documents.filename(found, kind)}"'
        response['Cache-Control'] = 'no-store'
        return response


class AdminTradeInQuotePrintView(APIView):
    """
    POST /<pk>/print/ — this revision's 80 mm roll on the branch's ticket printer, through the print queue.
    Body `{printer?}`; header `Idempotency-Key` (a double click prints once; a reprint is a new key).
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminSalesQuoteWriteThrottle]

    def post(self, request, pk):
        from . import trade_in_quote_documents as documents
        from .models import AdminAuditLog, Printer, PrintJob
        from .printing import services as printing

        company, error = _company(request, quotes.CAP_VIEW)
        if error:
            return error
        found = _quotes(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        try:
            documents.build_context(found)
        except documents.DocumentError as exc:
            return Response({'detail': str(exc), 'code': 'not_issued'}, status=status.HTTP_409_CONFLICT)
        data = _body(request)
        printers = Printer.objects.filter(company=company, branch=found.branch, is_active=True,
                                          role=Printer.Role.TICKET)
        if data.get('printer') not in (None, ''):
            try:
                printer = printers.filter(pk=int(data['printer'])).first()
            except (TypeError, ValueError):
                printer = None
        else:
            printer = printers.filter(auto_print=True).first() or printers.first()
        if printer is None:
            return Response({'detail': 'Este local no tiene una impresora de tickets disponible.'},
                            status=status.HTTP_400_BAD_REQUEST)
        key = (request.headers.get('Idempotency-Key') or '').strip()
        if not key:
            return Response({'detail': 'Falta la cabecera Idempotency-Key.'}, status=status.HTTP_400_BAD_REQUEST)
        existed = PrintJob.objects.filter(company=company, idempotency_key=f'tradein:{key}'[:120]).exists()
        try:
            job = printing.enqueue_trade_in_quote_ticket(quote=found, printer=printer, key=key, actor=request.user)
        except printing.PrintConflict as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except printing.PrintError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if not existed:
            AdminAuditLog.log(actor=request.user, action='trade_in_quote_print_requested', target_type='print_job',
                              target_id=job.pk, metadata={'company_id': company.pk, 'quote_id': found.pk,
                                                          'printer_id': printer.pk},
                              request=request, company=company)
        return Response({'id': job.pk, 'status': job.status, 'state': quotes.print_state(job),
                         'printer': printer.pk, 'printer_name': printer.name, 'trade_in_quote': found.pk},
                        status=status.HTTP_200_OK if existed else status.HTTP_201_CREATED)


class AdminTradeInQuotePrintJobView(_Base):
    """GET /<pk>/print-jobs/<job>/ — TRADE-IN-TICKET-01: ONE ticket of this revision, so the panel follows the job it
    asked for (not whichever is newer). Same reach as reading the quote; another revision's job does not exist."""

    def get(self, request, pk, job_pk):
        from .models import PrintJob

        company, error = _company(request, quotes.CAP_VIEW)
        if error:
            return error
        found = _quotes(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        job = (PrintJob.objects.filter(company=company, trade_in_quote=found, pk=job_pk).select_related('printer')
               .first())
        if job is None:
            return _not_found()
        return Response(print_job_payload(job))


# =============================================================================
# Phase 5c — the public status of a trade-in quote: `GET /api/trade-in/status/<token>/` (adr §9)
# =============================================================================

PUBLIC_NOT_FOUND = 'No encontrado.'


def _public(response):
    """Private to whoever holds the paper: never cached, never indexed, and its address is never handed on."""
    response['Cache-Control'] = 'private, max-age=0, no-store'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


class TradeInQuoteStatusView(APIView):
    """
    GET — the state and the validity of ONE issued revision, from the token in its QR. No session and no cookies:
    the token is the only thing that authorises, and a `?company=` or a signed-in user changes nothing. Whatever does
    not resolve answers the same 404 with the same body and headers.
    """

    authentication_classes: list = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [TradeInQuoteStatusThrottle]
    http_method_names = ['get', 'head', 'options']

    def finalize_response(self, request, response, *args, **kwargs):
        # Every answer of this route, also a 429 from the throttle or a 405: the same private, unindexed headers.
        return _public(super().finalize_response(request, response, *args, **kwargs))

    def get(self, request, token=None):
        from . import trade_in_quote_public as public

        quote = public.resolve(token)
        if quote is None:
            return Response({'detail': PUBLIC_NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
        return Response(public.public_view(quote))

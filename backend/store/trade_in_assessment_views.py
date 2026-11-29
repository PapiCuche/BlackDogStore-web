"""
TRADE-IN VALUATION PRO · Phase 4 — `/api/admin/trade-in/{tariff/match,assessments}/…`.

AUTHORITY (docs/adr-trade-in-valuation.md §4):
    sales.tradein.view      list and read assessments (identifiers masked); the screen's context
    sales.tradein.value     match the tariff, choose an entry by its words, open an assessment, answer, calculate,
                            cancel
    sales.tradein.approve   approve a valuation that needs it (not the one who calculated it)

The company comes from the session; an assessment is reached only in a branch the caller reaches; anything else
answers 404. The tariff's internal estimates (refurbishment, resale, margin) never appear here.
"""
from __future__ import annotations

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import trade_in_assessment as assessments
from . import trade_in_eligibility as eligibility
from . import trade_in_tariff as tariff
from .models import TradeInAssessment, TradeInTariffEntry
from .tenancy import has_capability, visible_branches
from .throttles import AdminSalesQuotesThrottle, AdminSalesQuoteWriteThrottle
from .trade_in_tariff_views import _body, _company, _error, _not_found, _person


def _money(value):
    return None if value is None else str(value)


def assessment_payload(user, company, a, *, full=True) -> dict:
    check = a.device_check
    body = {
        'id': a.pk, 'number': a.label, 'status': a.status, 'status_label': a.get_status_display(),
        'purpose': a.purpose, 'branch': a.branch_id, 'branch_name': a.branch.name,
        'device_check': check.pk, 'device': ' '.join(p for p in (a.brand, a.model_name, a.capacity, a.sim, a.region)
                                                    if p),
        'imei': eligibility.masked(check.imei_last4), 'serial': eligibility.masked(check.serial_last4),
        'tariff_entry': a.tariff_entry_id, 'customer': a.customer_id,
        'eligibility': a.eligibility, 'eligibility_label': assessments.LABELS.get(a.eligibility, ''),
        'computed_value': _money(a.computed_value), 'offered_value': _money(a.offered_value),
        'needs_approval': a.needs_approval, 'created_at': a.created_at,
    }
    if not full:
        return body
    can_value = has_capability(user, company, assessments.CAP_VALUE)
    calculated = a.status == TradeInAssessment.STATUS_CALCULATED
    # A sales quote's total is that quote's business: only whoever may compose quotes reads it here.
    shows_price = not a.target_sales_quote_id or has_capability(user, company, assessments.CAP_QUOTES_MANAGE)
    body.update({
        'target_product': a.target_product_id, 'target_sales_quote': a.target_sales_quote_id,
        'target_price': _money(a.target_price) if shows_price else None,
        'difference': _money(a.difference) if shows_price else None,
        'adjustment_reason': a.adjustment_reason,
        'answers': {ans.factor.code: ans.value for ans in a.answers.select_related('factor')},
        'calculation': a.calculation or None,
        'calculated_by': _person(a.calculated_by), 'calculated_at': a.calculated_at,
        'approved_by': _person(a.approved_by), 'approved_at': a.approved_at, 'approval_note': a.approval_note,
        'created_by': _person(a.created_by), 'cancel_reason': a.cancel_reason,
        # Phase 7: the quote a quoted assessment lives in (its latest revision), so the screen can resume it.
        'quote': (a.quotes.order_by('-revision').values_list('pk', flat=True).first()
                  if a.status == TradeInAssessment.STATUS_QUOTED else None),
        'actions': {
            'edit': can_value and a.status in TradeInAssessment.EDITABLE,
            'calculate': can_value and a.status in TradeInAssessment.EDITABLE,
            'approve': (calculated and a.eligibility == assessments.REQUIRES_APPROVAL
                        and has_capability(user, company, assessments.CAP_APPROVE)
                        and (user.pk not in assessments._authors(a)
                             or has_capability(user, company, assessments.CAP_APPROVE_OWN))),
            'cancel': can_value and a.status in (*TradeInAssessment.EDITABLE, TradeInAssessment.STATUS_APPROVED),
            # Phase 7: `POST quotes/` from this assessment (one that needs approval goes out «pending approval»). The
            # generation still re-checks freshness and the device (`calculation_stale`).
            'quote': (can_value
                      and a.status in (TradeInAssessment.STATUS_CALCULATED, TradeInAssessment.STATUS_APPROVED)
                      and a.eligibility not in ('', assessments.NOT_ELIGIBLE, assessments.PENDING_VERIFICATION)),
        },
    })
    return body


class _Base(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        if self.request.method in ('POST', 'PATCH', 'PUT'):
            return [AdminSalesQuoteWriteThrottle()]
        return [AdminSalesQuotesThrottle()]


def _assessments(user, company):
    return (TradeInAssessment.objects.filter(company=company, branch__in=visible_branches(user, company))
            .select_related('branch', 'device_check', 'tariff_entry', 'created_by', 'calculated_by', 'approved_by'))


class AdminTradeInTariffMatchView(_Base):
    """GET `?product_model=&capacity=&sim=&region=`: the tariff entry the device selector's choice is (§8.1)."""

    def get(self, request):
        company, error = _company(request, assessments.CAP_VALUE)
        if error:
            return error
        params = request.query_params
        try:
            entry = assessments.match_tariff(company, product_model=params.get('product_model'),
                                             capacity=params.get('capacity') or '', sim=params.get('sim') or '',
                                             region=params.get('region') or '')
        except tariff.TariffError as exc:
            return _error(exc)
        return Response({'id': entry.pk, 'brand': entry.brand, 'model_name': entry.model_name,
                         'capacity': entry.capacity, 'sim': entry.sim, 'region': entry.region})


class AdminTradeInAssessmentContextView(_Base):
    """
    GET — what the guided assessment (phase 7, §8 item 4) may offer this caller, before it opens: the branches they
    reach, whether the company asks for an identified customer, and which doors their capabilities open. A courtesy:
    every write is still decided by its own endpoint. No price, no identifier.
    """

    def get(self, request):
        from . import pos_payloads

        company, error = _company(request, assessments.CAP_VIEW, assessments.CAP_VALUE)
        if error:
            return error
        user = request.user
        branches = list(visible_branches(user, company).filter(is_active=True).order_by('name'))
        policy = tariff.policy_of(company)
        return Response({
            'branches': [{'id': b.pk, 'name': b.name} for b in branches],
            'default_branch': pos_payloads.default_branch_for(company, branches),
            'require_identified_customer': policy.require_identified_customer,
            'quote_validity_hours': policy.quote_validity_hours,
            'can': {
                'view': has_capability(user, company, assessments.CAP_VIEW),
                'value': has_capability(user, company, assessments.CAP_VALUE),
                'approve': has_capability(user, company, assessments.CAP_APPROVE),
                # The doors of the other screens this one borrows from, each by its own endpoint's capability.
                'search_customers': has_capability(user, company, 'service.customers.view'),
                'use_catalog': has_capability(user, company, 'products.view'),
                'manage_tariff': has_capability(user, company, tariff.CAP_MANAGE),
                'choose_target': has_capability(user, company, assessments.CAP_QUOTES_MANAGE),
            },
        })


#: At most this many entries in one answer of `tariff/choices/`.
CHOICES_LIMIT = 30


class AdminTradeInTariffChoicesView(_Base):
    """
    GET `?q=` (every word in the device's words) or `?ids=1,2` (the entries a `tariff_ambiguous` named): ACTIVE tariff
    entries of the caller's company, by their five words only. No price and no internal estimate: a valuer picks the
    device here when the selector cannot name it (§8 item 4.1, §8.1).
    """

    def get(self, request):
        from django.db.models import Q

        company, error = _company(request, assessments.CAP_VALUE)
        if error:
            return error
        rows = TradeInTariffEntry.objects.filter(company=company, is_active=True)
        raw_ids = (request.query_params.get('ids') or '').strip()
        term = ' '.join((request.query_params.get('q') or '').split())[:100]
        if raw_ids:
            try:
                ids = [int(part) for part in raw_ids.split(',') if part.strip()][:CHOICES_LIMIT]
            except ValueError:
                return Response({'detail': 'Lista de equipos no válida.', 'field': 'ids'},
                                status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(pk__in=ids)
        elif len(term) >= 2:
            for word in term.split():
                rows = rows.filter(Q(brand__icontains=word) | Q(model_name__icontains=word)
                                   | Q(capacity__icontains=word) | Q(sim__icontains=word) | Q(region__icontains=word))
        else:
            return Response({'results': []})
        rows = rows.order_by('brand', 'model_name', 'capacity', 'sim', 'region', 'pk')[:CHOICES_LIMIT]
        return Response({'results': [{'id': e.pk, 'brand': e.brand, 'model_name': e.model_name,
                                      'capacity': e.capacity, 'sim': e.sim, 'region': e.region} for e in rows]})


class AdminTradeInAssessmentListView(_Base):
    def get(self, request):
        company, error = _company(request, assessments.CAP_VIEW)
        if error:
            return error
        rows = _assessments(request.user, company)
        wanted = (request.query_params.get('status') or '').strip()
        if wanted:
            if wanted not in dict(TradeInAssessment.STATUS_CHOICES):
                return Response({'detail': 'Estado no reconocido.'}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(status=wanted)
        return Response({'results': [assessment_payload(request.user, company, a, full=False) for a in rows[:100]]})

    def post(self, request):
        company, error = _company(request, assessments.CAP_VALUE)
        if error:
            return error
        try:
            created = assessments.create_assessment(actor=request.user, company=company, data=_body(request),
                                                    request=request)
        except tariff.TariffError as exc:
            return _error(exc)
        return Response(assessment_payload(request.user, company, _assessments(request.user, company).get(
            pk=created.pk)), status=status.HTTP_201_CREATED)


class AdminTradeInAssessmentDetailView(_Base):
    def get(self, request, pk):
        company, error = _company(request, assessments.CAP_VIEW)
        if error:
            return error
        found = _assessments(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        return Response(assessment_payload(request.user, company, found))

    def patch(self, request, pk):
        return _act(request, pk, assessments.CAP_VALUE,
                    lambda company, a: assessments.update_details(actor=request.user, company=company, assessment=a,
                                                                  data=_body(request), request=request))


def _act(request, pk, capability, action):
    company, error = _company(request, capability)
    if error:
        return error
    found = _assessments(request.user, company).filter(pk=pk).first()
    if found is None:
        return _not_found()
    try:
        action(company, found)
    except tariff.TariffError as exc:
        return _error(exc)
    if not has_capability(request.user, company, assessments.CAP_VIEW):
        return Response({'id': found.pk})
    return Response(assessment_payload(request.user, company, _assessments(request.user, company).get(pk=pk)))


class AdminTradeInAssessmentQuestionsView(_Base):
    def get(self, request, pk):
        company, error = _company(request, assessments.CAP_VIEW, assessments.CAP_VALUE)
        if error:
            return error
        found = _assessments(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        try:
            return Response({'results': assessments.questions(company, found)})
        except tariff.TariffError as exc:
            return _error(exc)


class AdminTradeInAssessmentAnswersView(_Base):
    def put(self, request, pk):
        return _act(request, pk, assessments.CAP_VALUE,
                    lambda company, a: assessments.set_answers(actor=request.user, company=company, assessment=a,
                                                               data=_body(request), request=request))


class AdminTradeInAssessmentCalculateView(_Base):
    def post(self, request, pk):
        return _act(request, pk, assessments.CAP_VALUE,
                    lambda company, a: assessments.calculate(actor=request.user, company=company, assessment=a,
                                                             data=_body(request), request=request))


class AdminTradeInAssessmentApproveView(_Base):
    def post(self, request, pk):
        return _act(request, pk, assessments.CAP_APPROVE,
                    lambda company, a: assessments.approve(actor=request.user, company=company, assessment=a,
                                                           note=_body(request).get('note'), request=request))


class AdminTradeInAssessmentCancelView(_Base):
    def post(self, request, pk):
        return _act(request, pk, assessments.CAP_VALUE,
                    lambda company, a: assessments.cancel(actor=request.user, company=company, assessment=a,
                                                          reason=_body(request).get('reason'), request=request))

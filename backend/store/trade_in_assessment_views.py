"""
TRADE-IN VALUATION PRO · Phase 4 — `/api/admin/trade-in/{tariff/match,assessments}/…`.

AUTHORITY (docs/adr-trade-in-valuation.md §4):
    sales.tradein.view      list and read assessments (identifiers masked); the screen's context
    sales.tradein.value     match the tariff, choose an entry by its words, open an assessment, answer, preview,
                            calculate, cancel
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
from . import trade_in_rules as rules
from . import trade_in_stage as stages
from . import trade_in_tariff as tariff
from .models import TradeInAssessment, TradeInAssessmentAnswer, TradeInQuote, TradeInTariffEntry
from .tenancy import has_capability, visible_branches
from .throttles import AdminSalesQuotesThrottle, AdminSalesQuoteWriteThrottle, AdminTradeInPreviewThrottle
from .trade_in_tariff_views import _body, _company, _error, _not_found, _person


def _money(value):
    return None if value is None else str(value)


def _latest_quote(a):
    """(status, valid_until) of the assessment's current (non-superseded) quote revision, or (None, None). Read from
    the list's annotations when there, else asked."""
    if hasattr(a, 'latest_quote_status'):
        return a.latest_quote_status, a.latest_quote_valid_until
    row = (a.quotes.exclude(status=TradeInQuote.STATUS_SUPERSEDED).order_by('-revision')
           .values_list('status', 'valid_until').first())
    return row if row else (None, None)


def stage_payload(a) -> dict:
    """The owner's stage of an assessment (docs/adr-trade-in-v2-cotizador.md §3.8): derived, never stored."""
    quote_status, valid_until = _latest_quote(a)
    answered = a.answer_count if hasattr(a, 'answer_count') else a.answers.count()
    return stages.payload(stages.stage_of(assessment_status=a.status, eligibility=a.eligibility, answered=answered,
                                          quote_status=quote_status, quote_valid_until=valid_until))


def progress_of(company, a, version=None) -> dict:
    """How many of the questions this device must answer are answered: of the frozen rule set when there is one,
    else of the one in force (no rules in force: the total is unknown)."""
    answers = set(a.answers.values_list('factor__code', flat=True))
    version = version or a.rule_set_version or rules.effective_rule_set(company)
    if version is None:
        return {'answered': len(answers), 'total': None}
    try:
        asked = {q['code'] for q in assessments.questions(company, a, version)}
    except tariff.TariffError:
        return {'answered': len(answers), 'total': None}
    return {'answered': len(asked & answers), 'total': len(asked)}


def photo_payload(photo) -> dict:
    """F: a private condition photo — its shot, its size and its hash; the address is this API's, never the storage's."""
    from django.urls import reverse

    return {'id': photo.pk, 'view': photo.view, 'view_label': photo.get_view_display(), 'factor': photo.factor_code,
            'note': photo.note, 'mime_type': photo.mime_type, 'width': photo.width, 'height': photo.height,
            'byte_size': photo.byte_size, 'sha256': photo.sha256, 'uploaded_by': _person(photo.uploaded_by),
            'uploaded_at': photo.uploaded_at,
            'url': reverse('admin-trade-in-assessment-photo', kwargs={'pk': photo.assessment_id, 'photo_id': photo.pk})}


def without_asking(calculation, may_negotiate: bool):
    """E1: the customer's asking price is internal to whoever values; a reader gets the snapshot without it."""
    if not calculation or may_negotiate or 'negotiation' not in calculation:
        return calculation or None
    return {**calculation, 'negotiation': {k: v for k, v in calculation['negotiation'].items() if k != 'customer_asking'}}


def assessment_payload(user, company, a, *, full=True) -> dict:
    check = a.device_check
    body = {
        'id': a.pk, 'number': a.label, 'status': a.status, 'status_label': a.get_status_display(),
        'purpose': a.purpose, 'branch': a.branch_id, 'branch_name': a.branch.name,
        'device_check': check.pk, 'device': ' '.join(p for p in (a.brand, a.model_name, a.capacity, a.sim, a.region)
                                                    if p),
        'imei': eligibility.masked(check.imei_last4), 'serial': eligibility.masked(check.serial_last4),
        'tariff_entry': a.tariff_entry_id, 'customer': a.customer_id,
        # E1: the catalogue model of the tariff entry (its palette is where the colour is chosen) and the choice.
        'product_model': a.tariff_entry.product_model_id, 'device_options': list(a.device_options or []),
        'eligibility': a.eligibility, 'eligibility_label': assessments.LABELS.get(a.eligibility, ''),
        'computed_value': _money(a.computed_value), 'offered_value': _money(a.offered_value),
        'needs_approval': a.needs_approval, 'created_at': a.created_at,
        **stage_payload(a),
    }
    if not full:
        return body
    body['progress'] = progress_of(company, a)
    from . import trade_in_photos

    body['photos'] = [photo_payload(p) for p in trade_in_photos.live(a).select_related('uploaded_by')]
    body['photos_required'] = trade_in_photos.requirements(a)
    can_value = has_capability(user, company, assessments.CAP_VALUE)
    calculated = a.status == TradeInAssessment.STATUS_CALCULATED
    # A sales quote's total is that quote's business: only whoever may compose quotes reads it here.
    shows_price = not a.target_sales_quote_id or has_capability(user, company, assessments.CAP_QUOTES_MANAGE)
    if can_value:
        # E1: asked vs calculated vs the tariff's maximum vs the final offer — internal, the valuer's.
        body['customer_asking_price'] = _money(a.customer_asking_price)
        body['negotiation'] = (a.calculation or {}).get('negotiation') or {
            'customer_asking': _money(a.customer_asking_price), 'computed': None, 'maximum': None, 'offered': None}
    body.update({
        'target_product': a.target_product_id, 'target_sales_quote': a.target_sales_quote_id,
        'target_price': _money(a.target_price) if shows_price else None,
        'difference': _money(a.difference) if shows_price else None,
        'adjustment_reason': a.adjustment_reason,
        'answers': {ans.factor.code: ans.value for ans in a.answers.select_related('factor')},
        'calculation': without_asking(a.calculation, can_value),
        # NO APTO PARA RECEPCIÓN: each cause, with what can be done about it (owner's decision, 2026-12-05).
        'blocking': (assessments.reasons_of(a.calculation, check)[0]
                     if a.eligibility == assessments.NOT_ELIGIBLE and a.calculation else []),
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
    from django.db.models import Count, IntegerField, OuterRef, Subquery
    from django.db.models.functions import Coalesce

    latest = (TradeInQuote.objects.filter(assessment=OuterRef('pk'))
              .exclude(status=TradeInQuote.STATUS_SUPERSEDED).order_by('-revision'))
    answered = (TradeInAssessmentAnswer.objects.filter(assessment=OuterRef('pk')).order_by()
                .values('assessment').annotate(n=Count('pk')).values('n'))
    return (TradeInAssessment.objects.filter(company=company, branch__in=visible_branches(user, company))
            .select_related('branch', 'device_check', 'tariff_entry', 'created_by', 'calculated_by', 'approved_by')
            # The stage of each row without a query per row (`stage_payload`).
            .annotate(latest_quote_status=Subquery(latest.values('status')[:1]),
                      latest_quote_valid_until=Subquery(latest.values('valid_until')[:1]),
                      answer_count=Coalesce(Subquery(answered, output_field=IntegerField()), 0)))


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


def configuration_payload(a) -> dict:
    """
    E1 — what «Configuración» draws: the palette of the tariff entry's catalogue model (only its options), the
    combinations that exist, the option the tariff's words fix for capacity, SIM and region, and the choice so far.
    Pictures are ONLY licence-verified ones (the counter may face a customer, like the till): a colour without one has
    no picture, never another colour's. No variant, product, price or stock.
    """
    from . import finish_media, model_palette

    model = a.tariff_entry.product_model
    chosen = list(a.device_options or [])
    if model is None:
        return {'product_model': None, 'attributes': [], 'combinations': [], 'fixed': {}, 'chosen': chosen}
    data = model_palette.payload(model)
    verified = finish_media.chip_pictures(model, verified_only=True)
    words = assessments._parts(a.brand, a.model_name, a.capacity, a.sim, a.region)
    attributes, fixed = [], {}
    for attribute in data.get('attributes') or []:
        options = []
        for option in attribute['options']:
            if not option.get('in_palette'):
                continue
            options.append({'id': option['id'], 'label': option['label'],
                            'swatch_hex': option.get('shown_swatch_hex') or option.get('swatch_hex') or '',
                            'thumbnail': verified.get(option['id']) if 'thumbnail' in option else None})
            slot = assessments._FIXED_ROLES.get(attribute['role'])
            if slot is not None and words[slot] and assessments._parts(*([''] * slot), option['label'])[slot] == words[slot]:
                fixed[str(attribute['id'])] = option['id']
        if options:
            attributes.append({'id': attribute['id'], 'name': attribute['name'], 'role': attribute['role'],
                               'kind': attribute['kind'], 'options': options})
    combinations = [{'key': combo['key'], 'option_ids': combo['option_ids']} for combo in data.get('combinations') or []]
    return {'product_model': model.pk, 'attributes': attributes, 'combinations': combinations, 'fixed': fixed,
            'chosen': chosen}


class AdminTradeInAssessmentConfigurationView(_Base):
    """GET — the palette «Configuración» chooses from (E1), with verified pictures only. Same reach as reading."""

    def get(self, request, pk):
        company, error = _company(request, assessments.CAP_VIEW, assessments.CAP_VALUE)
        if error:
            return error
        found = _assessments(request.user, company).select_related('tariff_entry__product_model').filter(pk=pk).first()
        if found is None:
            return _not_found()
        return Response(configuration_payload(found))


class AdminTradeInAssessmentPhotosView(_Base):
    """
    F — GET: the live condition photos of an assessment (who may read it). POST multipart `{file, view, factor?, note?}`:
    one photo, processed and kept privately (who may value it; the assessment must be editable).
    """

    from rest_framework.parsers import FormParser, JSONParser, MultiPartParser

    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, pk):
        from . import trade_in_photos

        company, error = _company(request, assessments.CAP_VIEW, assessments.CAP_VALUE)
        if error:
            return error
        found = _assessments(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        return Response({'results': [photo_payload(p) for p in trade_in_photos.live(found).select_related('uploaded_by')],
                         'required': trade_in_photos.requirements(found),
                         'max_upload_bytes': trade_in_photos.MAX_UPLOAD_BYTES,
                         'max_photos': trade_in_photos.MAX_PER_ASSESSMENT})

    def post(self, request, pk):
        from . import trade_in_photos

        company, error = _company(request, assessments.CAP_VALUE)
        if error:
            return error
        found = _assessments(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        try:
            photo = trade_in_photos.add(actor=request.user, company=company, assessment=found,
                                        upload=request.FILES.get('file'), data=request.data, request=request)
        except tariff.TariffError as exc:
            return _error(exc)
        return Response(photo_payload(photo), status=status.HTTP_201_CREATED)


class AdminTradeInAssessmentPhotoView(_Base):
    """
    F — GET: the photo itself, to whoever may read the assessment (its company, a branch they reach). A short signed
    address of the private bucket when the storage signs, else the bytes through here; never cached, never public.
    DELETE `{reason}`: withdraw it from an editable assessment (the row and its hash stay).
    """

    def _found(self, request, pk, photo_id, *capabilities):
        from .models import TradeInAssessmentPhoto

        company, error = _company(request, *capabilities)
        if error:
            return None, None, None, error
        assessment = _assessments(request.user, company).filter(pk=pk).first()
        photo = (TradeInAssessmentPhoto.objects.filter(pk=photo_id, assessment=assessment, company=company,
                                                       deleted_at__isnull=True).first() if assessment else None)
        if photo is None:
            return None, None, None, _not_found()
        return company, assessment, photo, None

    def get(self, request, pk, photo_id):
        from django.http import HttpResponse, HttpResponseRedirect

        from . import evidence_storage as storage
        from .models import AdminAuditLog

        company, assessment, photo, error = self._found(request, pk, photo_id, assessments.CAP_VIEW,
                                                        assessments.CAP_VALUE)
        if error:
            return error
        AdminAuditLog.log(actor=request.user, action='trade_in_photo_viewed', target_type='trade_in_assessment_photo',
                          target_id=photo.pk, metadata={'company_id': company.pk, 'assessment_id': assessment.pk,
                                                        'photo_id': photo.pk},
                          request=request, company=company)
        signed = storage.temporary_url(photo.storage_key)
        if signed:
            response = HttpResponseRedirect(signed)
        else:
            try:
                with storage.open_stream(photo.storage_key) as stream:
                    content = stream.read(photo.byte_size + 1)
            except storage.EvidenceStorageError:
                return Response({'detail': 'La foto no está disponible ahora.', 'code': 'storage_unavailable'},
                                status=status.HTTP_503_SERVICE_UNAVAILABLE)
            response = HttpResponse(content, content_type=photo.mime_type)
            response['Content-Disposition'] = f'inline; filename="foto-{photo.pk}.webp"'
            response['X-Content-Type-Options'] = 'nosniff'
        response['Cache-Control'] = 'private, max-age=0, no-store'
        response['Referrer-Policy'] = 'no-referrer'
        return response

    def delete(self, request, pk, photo_id):
        from . import trade_in_photos

        company, assessment, photo, error = self._found(request, pk, photo_id, assessments.CAP_VALUE)
        if error:
            return error
        try:
            trade_in_photos.remove(actor=request.user, company=company, assessment=assessment, photo=photo,
                                   reason=_body(request).get('reason'), request=request)
        except tariff.TariffError as exc:
            return _error(exc)
        return Response({'id': photo.pk, 'removed': True})


class AdminTradeInAssessmentPreviewView(_Base):
    """
    POST `{answers?, offered_value?, adjustment_reason?}` — what «calcular» would give NOW, written nowhere
    (`trade_in_assessment.preview`). Same capability and reach as calculating; its own rate, because the guided
    assessment asks it after each answer.
    """

    def get_throttles(self):
        return [AdminTradeInPreviewThrottle()]

    def post(self, request, pk):
        company, error = _company(request, assessments.CAP_VALUE)
        if error:
            return error
        found = _assessments(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        try:
            body = assessments.preview(actor=request.user, company=company, assessment=found, data=_body(request))
        except tariff.TariffError as exc:
            return _error(exc)
        # A sales quote's total is that quote's business (as in `assessment_payload`).
        if found.target_sales_quote_id and not has_capability(request.user, company, assessments.CAP_QUOTES_MANAGE):
            body['target_price'] = body['difference'] = None
        return Response(body)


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

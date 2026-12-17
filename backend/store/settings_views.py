"""
Company configuration endpoints — SaaS Phase 3.

TWO SURFACES, TWO DIFFERENT ANSWERS TO "WHO IS ASKING"

  PUBLIC     GET /api/storefront/config/
             Anonymous. The tenant comes from the REQUEST HOST, through the same
             `resolve_storefront_company()` the catalogue and cart use — never
             from a parameter, because a public request has no identity to
             validate one against. Returns a hand-built subset: branding and
             public contact details, and nothing operational.

  INTERNAL   GET/PATCH /api/admin/company-settings/?company=<id>
             `company.view` to read, `company.manage` to write, resolved inside
             the company the caller actually acts on. The `?company=` value is
             untrusted input that can only SELECT among companies the caller
             already reaches.

WHAT THE PUBLIC ENDPOINT MUST NEVER RETURN
------------------------------------------
`order_notification_email`. It is where a tenant's sales alerts go, and
publishing it would hand every visitor an operations inbox to aim at. The public
serializer is written as an explicit dict for that reason: a `ModelSerializer`
with `exclude` would leak every field added after somebody forgot to update it.
"""

import logging

from django.db import transaction
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_control
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .company_settings import (
    company_branding,
    company_configuration_status,
    company_identity,
    get_company_settings,
)
from . import storefront_media
from .models import AdminAuditLog, Company, CompanySettings
from .storefront_content_services import (
    public_campaigns, public_list_content, public_page_settings,
)
from django.core.exceptions import ValidationError as DjangoValidationError

from .cost_services import COSTS_FORBIDDEN, states_a_cost, user_may_view_costs
from .serializers import (
    SUPPLIER_PRICING_FIELDS,
    CompanyIdentityWriteSerializer,
    CompanySettingsSerializer,
    InternalSequenceSerializer,
    InternalSequenceWriteSerializer,
)
from .tenancy import (
    CrossTenantError,
    NoTenantError,
    has_capability,
    resolve_company_for_user,
    resolve_storefront_company,
)
from .throttles import AdminUsersThrottle

logger = logging.getLogger(__name__)

CAP_COMPANY_VIEW = 'company.view'
CAP_COMPANY_MANAGE = 'company.manage'
CAP_SETTINGS_MANAGE = 'settings.manage'

#: CLIENT-SEC-01 — the two settings that decide how orders are reviewed.
ORDER_REVIEW_OPTIONS = frozenset({'risk_review_amount', 'hold_orders_pending_review'})
#: DEVICE-COMMERCE-01 (owner, 2026-10-15) — how long the web holds a device and
#: whether it sells on order while the shelf has it: they decide how the shop
#: sells, like the review options, and take `settings.manage` too.
SALES_POLICY_OPTIONS = frozenset({
    'device_cart_hold_minutes', 'device_checkout_hold_minutes', 'device_hold_ceiling_minutes',
    'web_on_order_over_stock',
    # FINANCIAL-CLOSURE (owner, 2026-10-16): who may annul a till sale alone.
    'pos_cancel_simple_days',
    # POST-DELIVERY-RETURN (owner, 2026-10-19, D5): who may register a late return alone.
    'return_simple_days',
})

#: MEDIA-OPT-01 — the sold used-device photo policy; a change is audited with its values (audit of R23, P2).
USED_PHOTO_POLICY_OPTIONS = frozenset({
    'used_photo_compact_after_sale', 'used_photo_retention_months', 'used_photo_legal_retention_months',
})

_NOT_FOUND = 'Empresa no encontrada o sin acceso.'
#: SUPPLY-MARGIN-01 — the margin of the suggested price is cost information.
MARGIN_REQUIRES_COSTS = 'Necesitas el permiso «Ver costos y márgenes» para cambiar el margen del precio sugerido.'


# ---------------------------------------------------------------------------
# Public storefront configuration
# ---------------------------------------------------------------------------

def build_storefront_config_payload(company) -> dict:
    """
    The PUBLIC configuration of one storefront.

    Extracted in M5 so the Host-resolved web view and the slug-resolved
    `/api/v1/storefront/<slug>/config/` return byte-identical bodies. Two
    builders would drift, and the drift would be a shop whose app shows one
    phone number and whose website shows another.

    Everything here is commercial identity a customer is meant to read: the name
    the business trades under, its legal name and tax id — both of which appear
    on every boleta and factura it issues — its public contact channels and its
    published policies.

    NOTHING OPERATIONAL. `order_notification_email`, branch configuration,
    payment credentials, capabilities and internal notes are not in this payload
    and must not be added to it: this is the one response the platform serves to
    anyone who asks.
    """
    identity = company_identity(company)
    branding = company_branding(company)
    settings_row = get_company_settings(company)

    return {
        'company': {
            'name': identity.name,
            'slug': company.slug,
            'legal_name': identity.legal_name,
            'tax_id': identity.tax_id,
        },
        'branding': {
            # Legado, y se queda: hay tenants que sólo tienen éste.
            'logo_url': branding.logo_url,
            # M12E — aditivo. Las claves son PREGUNTAS que hace un componente
            # («horizontal, sobre oscuro»), no nombres de columna. Vacío
            # significa «no tengo esa variante», y quien lo consume cae al
            # nombre de la empresa antes que dibujar un logo ilegible.
            'logos': branding.logos,
            'colors': branding.colors,
            'light_colors': branding.light_colors,
            'css_variables': branding.css_variables(),
        },
        'contact': {
            'email': identity.contact_email,
            'phone': identity.phone,
            'whatsapp_number': identity.whatsapp_number,
            'whatsapp_link': identity.whatsapp_link,
            'website_url': identity.website_url,
            'facebook_url': settings_row.facebook_url if settings_row else '',
            'instagram_url': settings_row.instagram_url if settings_row else '',
            'address': identity.legal_address,
            'city': identity.city,
        },
        'policies': {
            'warranty_text': identity.warranty_policy_text,
            'warranty_url': identity.warranty_policy_url,
            'terms_url': settings_row.terms_url if settings_row else '',
            'privacy_url': settings_row.privacy_url if settings_row else '',
        },
        # M12F — contenido comercial, como dato del tenant y no compilado.
        #
        # `page` es lo estable; `campaigns` lo temporal. Ambos viajan en ESTA
        # respuesta y no en un endpoint aparte porque la portada los necesita a
        # la vez que la marca: dos peticiones serían dos momentos distintos y un
        # instante con el titular nuevo y el logotipo viejo.
        #
        # `campaigns` sólo contiene lo PUBLICADO Y VIGENTE de esta empresa. Un
        # borrador no llega aquí, y una campaña caducada tampoco: la caducidad
        # es precisamente la defensa contra la preventa del año pasado.
        'page': public_page_settings(company),
        'campaigns': public_campaigns(company),
        # M12F.1 — servicios, preguntas y métricas del tenant. Listas vacías son
        # la respuesta normal: quien no ha escrito métricas no tiene métricas, y
        # el escaparate no dibuja ese bloque.
        **public_list_content(company),
    }


class StorefrontConfigView(APIView):
    """
    GET /api/storefront/config/ — branding and public contact for this storefront.

    Anonymous by design: it is what the shop's own visitors need to render the
    page. An unresolvable host returns 404 rather than a default tenant — serving
    somebody's branding under the wrong domain is exactly the failure the
    storefront resolver exists to prevent.
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    # Short cache, and VARY ON HOST. The host is what selects the tenant, so a
    # cache keyed without it would serve one company's branding to another's
    # domain — the same bug as a global cache key, one layer down. See §63.
    @method_decorator(cache_control(max_age=60, public=True))
    def get(self, request):
        company = resolve_storefront_company(request)
        if company is None or not company.is_active:
            # A deactivated company keeps its history but does not present a
            # storefront. Same answer as an unknown host: nothing to serve.
            return Response(
                {'detail': 'Tienda no encontrada.'}, status=status.HTTP_404_NOT_FOUND,
            )

        payload = build_storefront_config_payload(company)
        response = Response(payload)
        response['Vary'] = 'Host'
        return response


# ---------------------------------------------------------------------------
# Internal configuration
# ---------------------------------------------------------------------------

def _require_company_wide_scope(request, company):
    """
    WRITE-SCOPE-01. A 403 Response when the caller's branch scope does not cover
    the whole company, else None. For writes whose effect reaches every branch:
    `company.manage` says WHAT may change, not that a member restricted to some
    branches may change it for all of them. Reads are not gated by this.
    """
    from .tenancy import COMPANY_WIDE_SCOPE_REQUIRED, has_company_wide_scope

    if has_company_wide_scope(request.user, company):
        return None
    return Response(
        {'detail': COMPANY_WIDE_SCOPE_REQUIRED}, status=status.HTTP_403_FORBIDDEN,
    )


def _company_for(request, capability):
    """
    Resolve the company this request acts on and check `capability` on it.

    Returns `(company, error_response)`. The `?company=` value is untrusted:
    `resolve_company_for_user` only ever uses it to select among companies the
    caller already reaches, so it can never widen access. A company the caller
    cannot see answers exactly like one that does not exist.

    WRITES NOTHING. `_settings_context` adds the settings row on top of this;
    a read-only surface (the document preview) stops here.
    """
    raw = request.query_params.get('company')
    requested_id = None
    if raw not in (None, ''):
        try:
            requested_id = int(raw)
        except (TypeError, ValueError):
            return None, Response(
                {'detail': 'Parámetro "company" inválido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

    try:
        company = resolve_company_for_user(request.user, requested_id)
    except CrossTenantError:
        return None, Response(
            {'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND,
        )
    except NoTenantError as exc:
        return None, Response(
            {'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN,
        )

    if not has_capability(request.user, company, capability):
        return None, Response(
            {'detail': 'No tienes permisos sobre la configuración de esta empresa.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return company, None


def _settings_context(request, capability):
    """
    Resolve the company this configuration request acts on and authorise it.

    Returns `(company, settings_row, error_response)`. See `_company_for` for
    how the company is resolved.
    """
    company, error = _company_for(request, capability)
    if error is not None:
        return None, None, error

    settings_row = get_company_settings(company)
    if settings_row is None:
        # A tenant created before Phase 3 or outside provisioning. Create the row
        # on demand rather than 500-ing: it is empty configuration, not data, and
        # refusing to show a settings screen because the settings row is missing
        # would be a dead end with no way out from the UI.
        from .company_settings import NEUTRAL_THEME
        settings_row = CompanySettings.objects.create(
            company=company, currency='PEN', **NEUTRAL_THEME,
        )

    return company, settings_row, None


class AdminCompanySettingsView(APIView):
    """
    GET   /api/admin/company-settings/?company=<id>  — `company.view`
    PATCH /api/admin/company-settings/?company=<id>  — `company.manage`

    PATCH accepts the settings fields AND the three identity fields that live on
    `Company` (`name`, `legal_name`, `tax_id`), because from the business's point
    of view those are the same screen. It does NOT accept `slug` or `is_active`:
    those are routing and platform decisions, and they are not reachable from
    here at all — not excluded by a serializer, simply absent from both writers.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminUsersThrottle]

    def get(self, request):
        company, settings_row, error = _settings_context(request, CAP_COMPANY_VIEW)
        if error:
            return error

        from .tenancy import company_fulfillment_branch

        branch = company_fulfillment_branch(company)
        return Response({
            'company': {
                'id': company.pk,
                'name': company.name,
                'legal_name': company.legal_name,
                'tax_id': company.tax_id,
                'slug': company.slug,
                'is_active': company.is_active,
            },
            # SUPPLY-MARGIN-01: the margin of the suggested price only to `costs.view` (absent otherwise).
            'settings': CompanySettingsSerializer(
                settings_row, context={'with_cost': user_may_view_costs(request.user, company)}).data,
            'fulfillment_branch': (
                None if branch is None else {'id': branch.pk, 'name': branch.name}
            ),
            'status': company_configuration_status(company),
            'can_manage': has_capability(request.user, company, CAP_COMPANY_MANAGE),
            # CLIENT-SEC-01: the two order-review options take a second key.
            'can_manage_order_review': (
                has_capability(request.user, company, CAP_COMPANY_MANAGE)
                and has_capability(request.user, company, CAP_SETTINGS_MANAGE)
            ),
            # SUPPLY-MARGIN-01: the same pair, plus `costs.view` (a suggested price reveals the cost).
            'can_manage_supplier_pricing': (
                has_capability(request.user, company, CAP_COMPANY_MANAGE)
                and has_capability(request.user, company, CAP_SETTINGS_MANAGE)
                and user_may_view_costs(request.user, company)
            ),
        })

    def patch(self, request):
        company, settings_row, error = _settings_context(request, CAP_COMPANY_MANAGE)
        if error:
            return error
        error = _require_company_wide_scope(request, company)
        if error:
            return error

        payload = request.data if isinstance(request.data, dict) else {}

        # SUPPLY-MARGIN-01. Who cannot see costs cannot state the margin of the suggested price: a stated value is
        # refused whatever it is (equal or not to the current one — no oracle), an empty one changes nothing.
        # COST-WRITE-AUTHORITY / DEC-INV-05: 403 `costs_forbidden`, before anything is written.
        if any(field in payload for field in SUPPLIER_PRICING_FIELDS) \
                and not user_may_view_costs(request.user, company):
            if any(states_a_cost(payload.get(field)) for field in SUPPLIER_PRICING_FIELDS):
                return Response({'detail': MARGIN_REQUIRES_COSTS, 'code': COSTS_FORBIDDEN},
                                status=status.HTTP_403_FORBIDDEN)
            payload = {key: value for key, value in payload.items() if key not in SUPPLIER_PRICING_FIELDS}

        # Identity lives on Company; the rest on CompanySettings. Validate BOTH
        # before writing EITHER, so a rejected colour cannot leave the name
        # already changed.
        identity_ser = CompanyIdentityWriteSerializer(
            data={k: v for k, v in payload.items()
                  if k in {'name', 'legal_name', 'tax_id'}},
            partial=True, context={'company': company},
        )
        identity_ser.is_valid(raise_exception=True)
        if 'tax_id' in identity_ser.validated_data:
            from .fiscal_config import tax_id_change_problem

            problem = tax_id_change_problem(company, identity_ser.validated_data['tax_id'])
            if problem:
                # C3: before anything is written, like every other refusal of this form.
                return Response({'detail': problem, 'code': 'fiscal_issuer_locked'},
                                status=status.HTTP_409_CONFLICT)

        settings_ser = CompanySettingsSerializer(
            settings_row, data=payload, partial=True,
        )
        settings_ser.is_valid(raise_exception=True)

        # CLIENT-SEC-01. Whether orders wait for a review, and from which
        # amount one is asked for, decide how the shop sells: CHANGING either
        # takes `settings.manage` as well as this screen's own capability.
        # Asked before anything is written — a refused save keeps nothing — and
        # only of a change: a form that sends them back as they were is the
        # form it always was.
        if any(
            field in ORDER_REVIEW_OPTIONS and getattr(settings_row, field) != value
            for field, value in settings_ser.validated_data.items()
        ) and not has_capability(request.user, company, CAP_SETTINGS_MANAGE):
            return Response(
                {'detail': 'No tienes permisos para cambiar la revisión de pedidos de esta empresa.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if any(
            field in SALES_POLICY_OPTIONS and getattr(settings_row, field) != value
            for field, value in settings_ser.validated_data.items()
        ) and not has_capability(request.user, company, CAP_SETTINGS_MANAGE):
            return Response(
                {'detail': 'No tienes permisos para cambiar los apartados ni la venta bajo pedido de esta empresa.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if any(
            field in SUPPLIER_PRICING_FIELDS and getattr(settings_row, field) != value
            for field, value in settings_ser.validated_data.items()
        ) and not has_capability(request.user, company, CAP_SETTINGS_MANAGE):
            return Response(
                {'detail': 'No tienes permisos para cambiar el margen del precio sugerido de esta empresa.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        changed = []

        for field, value in identity_ser.validated_data.items():
            if getattr(company, field) != value:
                setattr(company, field, value)
                changed.append(field)
        if changed:
            with transaction.atomic():
                if 'tax_id' in changed:
                    # G6 P6: one RUC, one active company — checked under the lock, with the write.
                    from .fiscal_credentials import claim_ruc_problem

                    problem = claim_ruc_problem(company, tax_id=company.tax_id, is_active=company.is_active)
                    if problem:
                        return Response({'detail': problem, 'code': 'ruc_unavailable'},
                                        status=status.HTTP_409_CONFLICT)
                company.save(update_fields=[*changed, 'updated_at'])

        settings_changed = [
            field for field, value in settings_ser.validated_data.items()
            if getattr(settings_row, field) != value
        ]
        # Audit of R23 (P2): the sold used-device photo policy decides what is compacted and removed. Its change
        # records what it was and what it is now (small numbers and a switch, nothing personal).
        photo_policy_changes = {
            field: {'old': getattr(settings_row, field), 'new': settings_ser.validated_data[field]}
            for field in settings_changed if field in USED_PHOTO_POLICY_OPTIONS
        }
        if settings_changed:
            # El logotipo de los comprobantes es una imagen subida: se reclama
            # con la fila bloqueada antes de guardar y la anterior se libera
            # después, igual que las imágenes de la portada.
            previous_logo = settings_row.document_logo_url
            previous_copy_email = settings_row.fiscal_copy_email
            with transaction.atomic():
                if 'document_logo_url' in settings_changed:
                    try:
                        storefront_media.claim(
                            settings_ser.validated_data['document_logo_url'],
                            company=company, field='document_logo_url')
                    except DjangoValidationError as exc:
                        return Response(exc.message_dict, status=status.HTTP_400_BAD_REQUEST)
                settings_ser.save()
                if photo_policy_changes:
                    # In the same transaction as the save: a policy change never lands without its entry.
                    AdminAuditLog.log(
                        actor=request.user, action='used_photo_policy_changed',
                        target_type='company', target_id=company.pk, company=company, request=request,
                        metadata={'company_id': company.pk, 'changes': photo_policy_changes},
                    )
                if 'fiscal_copy_email' in settings_changed:
                    # FISCAL-MAIL-COPY: the catch-up of `send_fiscal_copies` never mails what was settled
                    # before the address existed.
                    from django.utils import timezone

                    from .order_document_copy import mask_email, recipient_digest

                    CompanySettings.objects.filter(pk=settings_row.pk).update(
                        fiscal_copy_email_set_at=timezone.now())
                    new_copy_email = settings_ser.validated_data['fiscal_copy_email']
                    # Owner, 2026-12-05: every change, both addresses masked and as digests, never in clear.
                    AdminAuditLog.log(
                        actor=request.user, action='fiscal_copy_email_changed',
                        target_type='company', target_id=company.pk, company=company, request=request,
                        metadata={
                            'company_id': company.pk,
                            'old_masked': mask_email(previous_copy_email) if previous_copy_email else '',
                            'old_digest': recipient_digest(previous_copy_email) if previous_copy_email else '',
                            'new_masked': mask_email(new_copy_email) if new_copy_email else '',
                            'new_digest': recipient_digest(new_copy_email) if new_copy_email else '',
                        },
                    )
                if 'document_logo_url' in settings_changed:
                    storefront_media.release(
                        [previous_logo], company=company, actor=request.user, request=request)
            changed.extend(settings_changed)


        if changed:
            AdminAuditLog.log(
                actor=request.user,
                action='company_settings_updated',
                target_type='company',
                target_id=company.pk,
                # FIELD NAMES ONLY, never values. The point of the log is who
                # changed what and when; copying a warranty policy or an address
                # into every audit row would bloat it and put the same data in a
                # second place for no gain. Logo changes record that the logo
                # changed — never the image, never a data URI.
                metadata={
                    'company_id': company.pk,
                    'changed_fields': sorted(set(changed)),
                },
                request=request,
                company=company,
            )

        company.refresh_from_db()
        settings_row.refresh_from_db()
        return self.get(request)


# ---------------------------------------------------------------------------
# Internal document sequences — SaaS Phase 2E
# ---------------------------------------------------------------------------
#
# WHY THESE ARE NOT PART OF THE CompanySettings PATCH
#
# `prefix` and `padding` are configuration and could have gone there. `next_value`
# could not: it is TRANSACTIONAL STATE, the same counter an issuance locks and
# increments. Putting a counter inside a generic settings PATCH would mean every
# save of an unrelated field carried the power to move it, and a stale form
# reloaded and re-saved would silently rewind numbering.
#
# So the whole series lives behind its own endpoint, where the rules that only
# apply to a counter — read-only after the first issuance, scope frozen after the
# first document — have somewhere to live.

class AdminSequenceListView(APIView):
    """
    GET /api/admin/sequences/?company=<id> — this company's series.

    Returns the company-level series plus, under branch scope, one row per branch
    the CALLER may operate. A user restricted to two of five shops sees two
    counters, not five: the same rule Phase 2D applies to stock applies to the
    numbers that stock generates.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminUsersThrottle]

    def get(self, request):
        company, _settings_row, error = _settings_context(request, CAP_COMPANY_VIEW)
        if error:
            return error

        from .models import InternalSequence
        from .sequences import can_change_scope, ensure_company_sequence, sequence_scope
        from .tenancy import visible_branches

        # Created on read if absent: a company that predates Phase 2E, or one
        # created outside provisioning, must still be configurable. Idempotent.
        ensure_company_sequence(company)

        scope = sequence_scope(company)
        rows = InternalSequence.objects.filter(company=company).select_related('branch')

        if scope == CompanySettings.SEQUENCE_SCOPE_BRANCH:
            visible = set(
                visible_branches(request.user, company).values_list('pk', flat=True)
            )
            rows = [r for r in rows if r.branch_id is None or r.branch_id in visible]
        else:
            # Under company scope the branch rows are dormant leftovers from a
            # previous configuration. Showing them would suggest they are in use.
            rows = [r for r in rows if r.branch_id is None]

        return Response({
            'scope': scope,
            'can_change_scope': can_change_scope(company),
            'can_manage': has_capability(request.user, company, CAP_COMPANY_MANAGE),
            'results': InternalSequenceSerializer(rows, many=True).data,
            # Restated on every response because the UI shows numbers that look
            # official and are not.
            'notice': (
                'Numeración interna. No es numeración fiscal ni una serie SUNAT.'
            ),
        })


class AdminSequenceDetailView(APIView):
    """
    PATCH /api/admin/sequences/{pk}/ — prefix, padding, next_value, is_active.

    Requires `company.manage`. Issuing a sales note requires the commercial
    capability instead: being allowed to hand out the next number is not being
    allowed to decide what the numbers look like.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminUsersThrottle]

    def _scoped(self, request, pk):
        """
        The series, if it belongs to a company the caller may configure.

        Resolved by walking DOWN from the caller's companies rather than by
        loading the row and checking it afterwards: a series id from another
        tenant is not rejected by a check that could be forgotten, it is simply
        not in the set being searched.
        """
        from .models import InternalSequence
        from .tenancy import visible_companies

        sequence = (
            InternalSequence.objects
            .filter(company__in=visible_companies(request.user))
            .select_related('company', 'branch')
            .filter(pk=pk)
            .first()
        )
        # F2 · F-BRANCH-03. The same rule as the list: a branch series the caller
        # cannot operate is not theirs to read or rewrite, and it answers exactly
        # like one that does not exist.
        if sequence is not None and sequence.branch_id is not None:
            from .tenancy import visible_branches

            if not visible_branches(request.user, sequence.company).filter(
                pk=sequence.branch_id,
            ).exists():
                sequence = None
        if sequence is None:
            return None, Response(
                {'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND,
            )
        if not has_capability(request.user, sequence.company, CAP_COMPANY_MANAGE):
            return None, Response(
                {'detail': 'Se requiere rol de administrador de la empresa.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        return sequence, None

    def get(self, request, pk):
        sequence, error = self._scoped(request, pk)
        if error:
            return error
        return Response(InternalSequenceSerializer(sequence).data)

    def patch(self, request, pk):
        from .models import InternalSequence
        from .sequences import can_edit_next_value

        sequence, error = self._scoped(request, pk)
        if error:
            return error
        # The company-level series numbers documents of every branch; a branch
        # series reached by the caller stays theirs (F-BRANCH-03 hides the rest).
        if sequence.branch_id is None:
            error = _require_company_wide_scope(request, sequence.company)
            if error:
                return error

        ser = InternalSequenceWriteSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        # The finance reference series numbers rows the system itself creates (a repair's receivable is
        # written inside the customer's quote approval). Switching it off would make every approval fail.
        if data.get('is_active') is False and sequence.document_type == InternalSequence.DOCUMENT_FINANCE_OBLIGATION:
            return Response(
                {'is_active': ['Esta serie la usa el sistema para las cuentas por cobrar y no se puede desactivar.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Nor may its prefix change: the reference is unique per company, and changing it and back (or onto a
        # prefix already used by a reference) collides inside the next quote approval, which then fails with a 500.
        if (
            'prefix' in data and data['prefix'] != sequence.prefix
            and sequence.document_type == InternalSequence.DOCUMENT_FINANCE_OBLIGATION
        ):
            return Response(
                {'prefix': ['Esta serie la usa el sistema para las cuentas por cobrar: su prefijo no se puede cambiar.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # THE COUNTER IS READ-ONLY ONCE IT HAS ISSUED.
        #
        # Before the first document it is genuinely useful — a business migrating
        # from another system starts at 5001 instead of 1. Afterwards, moving it
        # backwards reissues identifiers that are already on paper, and moving it
        # forwards is a gap somebody will have to explain. Rejected loudly rather
        # than ignored: a form that appears to save and does not is worse.
        if 'next_value' in data and data['next_value'] != sequence.next_value:
            if not can_edit_next_value(sequence):
                return Response(
                    {
                        'next_value': [
                            'Esta serie ya emitió documentos, así que su próximo '
                            'número no puede modificarse. Cambiarlo reasignaría '
                            'identificadores que ya están en documentos emitidos.',
                        ],
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        changed = []
        for field in ('prefix', 'padding', 'next_value', 'is_active'):
            if field in data and getattr(sequence, field) != data[field]:
                setattr(sequence, field, data[field])
                changed.append(field)

        if changed:
            try:
                # ONLY the fields that actually changed.
                #
                # A full save() writes `next_value` as it was read at the start of
                # this request. A note issued in the meantime — the settings page
                # is open while the shop is selling — would have its counter
                # rewound and the next document would reuse an ordinal already on
                # paper. The database constraint would refuse that write, which is
                # a 500 for whoever was making the sale.
                sequence.save(update_fields=[*changed, 'updated_at'])
            except DjangoValidationError as exc:
                return Response(exc.message_dict, status=status.HTTP_400_BAD_REQUEST)

            AdminAuditLog.log(
                actor=request.user,
                action='sequence_updated',
                target_type='internal_sequence',
                target_id=sequence.pk,
                metadata={
                    'company_id': sequence.company_id,
                    'branch_id': sequence.branch_id,
                    'document_type': sequence.document_type,
                    'changed_fields': sorted(changed),
                },
                request=request,
                company=sequence.company,
            )

        sequence.refresh_from_db()
        return Response(InternalSequenceSerializer(sequence).data)


class AdminSequenceScopeView(APIView):
    """
    PATCH /api/admin/sequences/scope/?company=<id> — company or branch numbering.

    FROZEN AFTER THE FIRST DOCUMENT, and this is a deliberate v1 limit rather
    than a missing feature.

    Switching is not a database problem — every ordinal stays unique inside its
    own series. It is a legibility one: a company that issued NV-000001..000050
    at company scope and then switched would see its next branch note numbered
    NV-000001 again. One business showing the same identifier on two documents is
    exactly what an internal correlativo exists to prevent.

    Doing it properly means deciding what happens to the numbers already out
    there, which needs a business answer this phase does not have. Recorded as
    PENDING in docs/saas-multiempresa.md.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminUsersThrottle]

    def patch(self, request):
        company, settings_row, error = _settings_context(request, CAP_COMPANY_MANAGE)
        if error:
            return error
        error = _require_company_wide_scope(request, company)
        if error:
            return error

        from .sequences import can_change_scope
        from .serializers import SequenceScopeSerializer

        ser = SequenceScopeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        scope = ser.validated_data['scope']

        # Asking for the scope it already has is not a change, so it does not
        # need to pass the "no documents issued yet" gate.
        if scope == settings_row.sales_note_sequence_scope:
            return Response({'scope': scope, 'changed': False})

        if not can_change_scope(company):
            return Response(
                {
                    'scope': [
                        'Esta empresa ya emitió notas de venta, así que el alcance '
                        'de su numeración no puede cambiarse. Cambiarlo haría que '
                        'una nota nueva repitiera un número ya emitido.',
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        settings_row.sales_note_sequence_scope = scope
        settings_row.save(update_fields=['sales_note_sequence_scope', 'updated_at'])

        AdminAuditLog.log(
            actor=request.user,
            action='sequence_scope_changed',
            target_type='company',
            target_id=company.pk,
            metadata={'company_id': company.pk, 'scope': scope},
            request=request,
            company=company,
        )
        return Response({'scope': scope, 'changed': True})

"""
La superficie interna de la factura electrónica.

QUÉ SALE Y QUÉ NO
-----------------
El JSON de detalle NO lleva el XML. Un comprobante firmado son varios kilobytes
de base64 y una firma criptográfica: meterlo en la respuesta de una lista lo
convertiría en algo que se copia, se recorta y se pega. Los artefactos tienen su
propia ruta, con su cabecera y su nombre.

Tampoco salen la Clave SOL, el certificado, la clave privada, el sobre SOAP ni
la cabecera WS-Security. No hay ningún camino desde aquí hasta ellos: viven en la
configuración del servidor y sólo los ve `fiscal_config`.

EL BACKEND MANDA
----------------
`can_submit`, `can_retry` y `can_download_pdf` viajan en la respuesta para que la
interfaz sepa qué ofrecer, pero **no son la autoridad**: cada acción vuelve a
comprobar el estado y el permiso. Ocultar un botón es cortesía, no seguridad.
"""

from __future__ import annotations

import logging

from django.http import HttpResponse
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .fiscal_config import (
    FiscalConfigError, resolve_consult_provider, resolve_credentials, resolve_provider,
)
from .fiscal_services import (
    FiscalEnvironmentChanged, FiscalEnvironmentUnavailable, FiscalError, FiscalIssuingStopped,
    FiscalSubmissionInProgress, FiscalSubmissionUncertain,
    get_or_create_fiscal_document, reconcile_fiscal_document, registered_with_other_data, sign_fiscal_document,
    submission_uncertainty, submit_fiscal_document, original_fiscal_documents,
)
from .fiscal_boleta_state import summary_state
from .inventory_views import _company_context
from .models import (
    AdminAuditLog, FISCAL_NOTE_TYPES, FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalEnvironment,
)
from .tenancy import visible_orders
from .throttles import FiscalIssueThrottle, FiscalReadThrottle

logger = logging.getLogger(__name__)

#: Ver el estado de un comprobante y descargar sus archivos.
CAP_FISCAL_VIEW = 'sales.fiscal.view'
#: Emitir, firmar, enviar y reintentar. Declarar algo ante SUNAT.
CAP_FISCAL_ISSUE = 'sales.fiscal.issue'

#: NINGÚN ROL HEREDADO CONCEDE ESTO. El concepto no existía antes de esta fase,
#: así que no hay un `admin` histórico que «siempre pudo facturar». La lista
#: vacía es deliberada y no un olvido.
_NO_LEGACY_BRIDGE: tuple[str, ...] = ()


def issuing_credentials(request, company, *, endpoint, target_type='', target_id=''):
    """
    Las credenciales de emisión, o la respuesta 503 que las niega. (H-01)

    SE LLAMA ANTES DE CREAR NADA. `resolve_credentials` mira el interruptor
    —consola o `FISCAL_ENABLED`—, que existan la SOL y el certificado, y que el par
    de firma se lea y case. Las vistas de emisión lo descubrían al firmar, con el
    correlativo ya reservado: con la emisión apagada cada clic dejaba un número
    gastado sin documento firmado (FISCAL-PROD-01, H-01).

    La negativa se AUDITA, con la empresa: «se intentó emitir y no se pudo» es un
    hecho que el responsable fiscal tiene que poder ver. El mensaje de
    `FiscalConfigError` no lleva secretos por construcción. Devuelve
    `(credenciales, None)` o `(None, respuesta)`.
    """
    try:
        return resolve_credentials(company, signing=True), None
    except FiscalConfigError as exc:
        return None, config_refusal(request, company, exc, endpoint=endpoint, target_type=target_type,
                                    target_id=target_id)


def config_code(company, exc) -> str:
    """
    C3b: the stable code of a `FiscalConfigError` (mobile contract). `environment_unavailable` when the environment
    itself cannot be decided (production chosen and not usable) — the same code the till answers — and
    `issuing_unavailable` for anything else (issuing off, credentials or certificate not usable).
    """
    from . import fiscal_config
    from .fiscal_services import FiscalEnvironmentUnavailable

    if isinstance(exc, FiscalEnvironmentUnavailable):
        return 'environment_unavailable'
    if isinstance(exc, fiscal_config.FiscalNoteSeriesMissing) and exc.code == 'boleta_note_series_missing':
        return exc.code                     # FISCAL-ANNUL-01 PR-6: the counter's own message, not «unavailable»
    if fiscal_config.fiscal_enabled():
        try:
            fiscal_config.resolve_environment(company)
        except FiscalConfigError:
            return 'environment_unavailable'
    return 'issuing_unavailable'


def config_refusal(request, company, exc, *, endpoint, target_type='', target_id=''):
    """A `FiscalConfigError` as the 503 that refuses the act: its code, audited with the company. No secret."""
    code = config_code(company, exc)
    audit_refusal(request, company, action='fiscal_issue_refused', reason=code,
                  endpoint=endpoint, detail=str(exc), target_type=target_type, target_id=target_id)
    return Response({'detail': str(exc), 'code': code}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


def provider_or_refusal(request, company, *, resolver, issuer_tax_id, endpoint, target_type, target_id,
                        environment=None):
    """
    El proveedor de envío para un documento YA firmado (RC, RA), o la respuesta 503
    que lo niega, auditada con la empresa. Compara las credenciales con el RUC del
    documento (`issuer_tax_id`) y no exige certificado vigente: no se firma nada.
    `resolver` es el `resolve_provider` del módulo que llama, para que una prueba
    pueda sustituirlo donde se usa. Devuelve `(proveedor, None)` o `(None, respuesta)`.

    `environment`: el del documento. El proveedor se niega si el servidor opera otro (C3):
    un RC o una RA de BETA no salen hacia producción, ni al revés.
    """
    try:
        return resolver(company, issuer_tax_id=issuer_tax_id or None, environment=environment), None
    except FiscalConfigError as exc:
        audit_refusal(request, company, action='fiscal_submit_refused', reason='issuing_unavailable',
                      endpoint=endpoint, detail=str(exc), target_type=target_type, target_id=target_id)
        return None, Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


def audit_refusal(request, company, *, action, reason, endpoint, detail='', target_type='', target_id=''):
    """Una negativa fiscal (503/409) queda en la bitácora de la empresa. Sin secretos."""
    AdminAuditLog.log(
        actor=request.user, action=action, target_type=target_type or 'fiscal', target_id=target_id,
        metadata={'reason': reason, 'endpoint': endpoint, 'detail': detail[:300]},
        request=request, company=company,
    )


def production_annul_refusal(request, document):
    """
    ADR Q8, DECIDED (review of #507): the old acts that annul or prepare annulling a document — `credit-notes/`,
    `void/` and the «no otorgado» attestation — ask `sales.fiscal.annul` too when the document is PRODUCTION, so
    nobody bypasses the authority the engine asks. BETA is unchanged. A 403, audited like any fiscal refusal.
    """
    from .models import FiscalEnvironment
    from .tenancy import has_capability

    if document.environment != FiscalEnvironment.PRODUCTION:
        return None
    if has_capability(request.user, document.company, 'sales.fiscal.annul'):
        return None
    audit_refusal(request, document.company, action='fiscal_annul_refused', reason='missing_capability',
                  endpoint=request.path, target_type='fiscal_document', target_id=document.pk)
    return Response({'detail': 'En producción, anular o ajustar un comprobante exige el permiso «Anular o '
                               'ajustar comprobantes electrónicos».', 'code': 'annul_capability_required'},
                    status=status.HTTP_403_FORBIDDEN)


def may_attest_not_granted(user, document) -> bool:
    """
    Whether `user` may call `not-granted/` on `document`: the rule of `AdminFiscalDocumentNotGrantedView` —
    `sales.fiscal.issue`, plus `sales.fiscal.annul` when the document is PRODUCTION (`production_annul_refusal`).
    A hint for the screen (review of #512); the endpoint still decides, and still refuses any delivery evidence.
    """
    from .models import FiscalEnvironment
    from .tenancy import has_capability

    if not has_capability(user, document.company, CAP_FISCAL_ISSUE):
        return False
    return (document.environment != FiscalEnvironment.PRODUCTION
            or has_capability(user, document.company, 'sales.fiscal.annul'))


def _fiscal_order(request, pk, capability):
    """
    La venta sobre la que actúa esta petición, dentro del tenant de quien llama.

    Un pedido de otra empresa responde exactamente igual que uno inexistente:
    un 403 confirmaría que ese identificador existe.

    H4.1.2: y uno de una sucursal que quien llama no opera, también. Tener
    `sales.fiscal.issue` es poder emitir, no poder emitir en CUALQUIER sucursal:
    el pedido se resuelve con visible_orders() ANTES de tocar serie, correlativo
    o firma, así que fuera de alcance no se gasta ningún número.
    """
    company, error = _company_context(request, capability, _NO_LEGACY_BRIDGE)
    if error:
        detail = error.data.get('detail')
        if detail and 'permiso' in str(detail).lower():
            error.data['detail'] = 'No tienes permisos sobre comprobantes electrónicos.'
        return None, None, error

    order = visible_orders(request.user, company).filter(pk=pk).first()
    if order is None:
        return None, None, Response(
            {'detail': 'No se encontró el pedido.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    return company, order, None


def _fiscal_document(request, pk, capability):
    """
    El comprobante, con el mismo criterio de tenant Y DE SUCURSAL que la venta.

    Un comprobante no tiene alcance propio: es de su pedido. Si quien llama no
    puede ver el pedido, el comprobante —su XML, su CDR, su PDF, su envío— no
    existe para él (H4.1.2).
    """
    company, error = _company_context(request, capability, _NO_LEGACY_BRIDGE)
    if error:
        return None, error
    document = (
        FiscalDocument.objects.filter(
            company=company, pk=pk,
            order__in=visible_orders(request.user, company),
        )
        .select_related('order', 'series_ref').first()
    )
    if document is None:
        return None, Response(
            {'detail': 'No se encontró el comprobante.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    return document, None


def _document_observations(document: FiscalDocument) -> list[dict]:
    """
    Las observaciones del CDR, cada una con su código (§36/§37). Derivadas del
    XML almacenado; sin columna nueva. Un CDR ilegible no rompe la respuesta:
    devuelve una lista vacía, porque esto es una pista, no la evidencia.
    """
    if not document.cdr_xml:
        return []
    from .fiscal.cdr import CdrParseError, parse_cdr

    # Los bytes EXACTOS cuando existen (H-02): el texto guardado pierde los
    # caracteres de un CDR que no es UTF-8. Una fila anterior sólo tiene el texto.
    source = bytes(document.cdr_raw) if document.cdr_raw is not None else document.cdr_xml
    try:
        rep = parse_cdr(source)
    except CdrParseError:
        return []
    return [{'code': o.code, 'text': o.text} for o in rep.observations]


def document_payload(document: FiscalDocument) -> dict:
    """
    Los metadatos del comprobante. Sin XML, sin CDR, sin secretos.

    Los importes van como CADENAS. Son `Decimal` en la base de datos y siguen
    siéndolo hasta la pantalla: entregarlos como números JSON invita al navegador
    a hacer aritmética que no coincidirá con el papel.
    """
    envio_individual = document.document_type != FiscalDocumentType.RECEIPT and not (
        document.document_type in FISCAL_NOTE_TYPES and document.series.startswith('B')
    )
    # FISCAL-PROD-02 (H-03/H-04): un envío incierto no se ofrece para reenviar,
    # sólo para reconciliar. El backend lo vuelve a comprobar bajo bloqueo.
    duda = submission_uncertainty(document) if envio_individual else ''
    puede_enviar = envio_individual and not duda and document.status in (
        FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED,
    )
    puede_reintentar = (envio_individual and not duda
                        and document.status == FiscalDocumentStatus.SUBMISSION_ERROR)
    return {
        'id': document.pk,
        'order_id': document.order_id,
        'document_type': document.document_type,
        'document_type_label': document.get_document_type_display(),
        'identifier': document.document_id,
        'series': document.series,
        'number': document.number,
        'environment': document.environment,
        'environment_label': document.get_environment_display(),
        'status': document.status,
        'status_label': document.get_status_display(),
        'issued_at': document.issued_at,
        'currency': document.currency,
        'taxable_amount': str(document.taxable_amount),
        'tax_amount': str(document.tax_amount),
        'total': str(document.total),
        'customer_doc_number': document.customer_doc_number,
        'customer_legal_name': document.customer_legal_name,
        # Si es una nota (07/08): a qué comprobante corrige y por qué. Nulo/vacío
        # en un comprobante normal, de modo que añadir estas claves no altera lo
        # que la interfaz ya leía.
        'original_document_id': document.original_document_id,
        'note_reason_code': document.note_reason_code,
        'note_reason_description': document.note_reason_description,
        # La clave de idempotencia de la nota. No es secreta: es la del propio cliente,
        # y es lo único que reanuda una nota que quedó generada sin firmar.
        'request_key': document.note_request_key,
        # El código y el mensaje de SUNAT ya vienen saneados por el adaptador.
        'response_code': document.sunat_response_code,
        'response_message': document.sunat_response_message,
        'is_accepted': document.is_accepted,
        'has_xml': bool(document.signed_xml),
        'has_cdr': bool(document.cdr_xml),
        'attempts': document.attempts.count(),
        # Observaciones del CDR con SU CÓDIGO conservado (§37): derivadas del XML,
        # no de una columna. Una observación aceptada trae datos reparables; el
        # código dice QUÉ reparar y no debe perderse tras «aceptado con
        # observaciones».
        'observations': _document_observations(document),
        # Pistas para la interfaz. El backend las vuelve a comprobar.
        'can_submit': puede_enviar,
        'can_retry': puede_reintentar,
        # Reconciliar cierra un envío incierto (SUBMISSION_UNKNOWN) o con error. El
        # backend vuelve a comprobar estado y permiso: ocultarlo es cortesía, no
        # seguridad.
        'can_reconcile': document.status in (
            FiscalDocumentStatus.SUBMISSION_ERROR, FiscalDocumentStatus.SUBMISSION_UNKNOWN,
        ) or bool(duda),
        # El último envío pudo llegar a SUNAT: se consulta el CDR, no se reenvía.
        'submission_uncertain': bool(duda),
        # SUNAT contestó 1033: tiene este número con OTROS datos. Ningún veredicto
        # se aplica solo (G5, revisión de #467): lo revisa una persona.
        'registered_with_other_data': registered_with_other_data(document),
        # Se puede imprimir desde que está firmado: antes no hay valor resumen
        # y por tanto no hay QR. El papel dice el estado real, así que
        # «pendiente de envío» no se confunde con «aceptada».
        'can_download_pdf': document.status in (
            FiscalDocumentStatus.SIGNED, FiscalDocumentStatus.SUBMITTED,
            FiscalDocumentStatus.ACCEPTED,
            FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION,
            FiscalDocumentStatus.REJECTED,
            FiscalDocumentStatus.SUBMISSION_ERROR,
            FiscalDocumentStatus.SUBMISSION_UNKNOWN,
        ),
        # FISCAL-BOLETA-STATE: a boleta (or a boleta's note) stays «Firmado» for ever; SUNAT learns of it through
        # its Resumen Diario. `daily_summary` names that summary and `sunat_state_label` says, in one sentence,
        # where it stands and what the 23:30 run will do. Read only; None for a factura.
        **summary_state(document),
    }


def _environment_refused(request, company, order, expected, current, *, reason='environment_changed', document=None):
    """
    C3b: 409 `environment_changed` (or `environment_missing` when the screen said none), audited with the company.
    Only environment names, whitelisted (a client-supplied value is never echoed): no secret.
    """
    from .fiscal_services import environment_word

    shown = environment_word(expected) if expected else ''
    audit_refusal(request, company, action='fiscal_issue_refused', reason=reason,
                  endpoint='order_fiscal_document', detail=f'{shown or "-"} -> {current}',
                  target_type='order', target_id=order.pk)
    if reason == 'environment_missing':
        detail = ('No se indicó el ambiente de SUNAT (BETA o PRODUCCIÓN) del comprobante. No se emitió nada: '
                  'revisa el ambiente que muestra la pantalla y vuelve a emitir.')
    else:
        detail = (f'El ambiente de SUNAT no es el que se mostró (se mostró «{shown or "ninguno"}» y es '
                  f'«{current}»). No se emitió nada: revisa el ambiente y vuelve a emitir.')
    body = {'detail': detail, 'code': reason, 'environment': current}
    if document is not None:
        # C3b (re-review of #476): the sale already has a document of another environment; the screen shows it.
        body['detail'] = (f'Esta venta ya tiene el comprobante {document.document_id} de '
                          f'{"PRODUCCIÓN" if document.environment == FiscalEnvironment.PRODUCTION else "BETA"}: no '
                          f'se emitió ni se firmó nada bajo tu confirmación.')
        body['document_environment'] = document.environment
        body['document'] = {'id': document.pk, 'identifier': document.document_id,
                            'environment': document.environment}
    return Response(body, status=status.HTTP_409_CONFLICT)


class AdminOrderFiscalIssueContextView(APIView):
    """
    GET /api/admin/orders/{pk}/fiscal-document/context/ — what «Emitir» would be, BEFORE it is done (D1).

    Company and RUC, SUNAT environment, document type, series and whether it can be issued now. Read only: no
    number reserved, no secret. Only for whoever may issue, inside their company and branches (`_fiscal_order`).
    """

    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        return [FiscalReadThrottle()]

    def get(self, request, pk):
        company, order, error = _fiscal_order(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error
        from .fiscal_issue_context import issue_context

        return Response(issue_context(company, order))


class AdminOrderFiscalDocumentView(APIView):
    """
    GET  /api/admin/orders/{pk}/fiscal-document/ — el comprobante de esta venta.
    POST /api/admin/orders/{pk}/fiscal-document/ — emitirlo. Idempotente.

    Emitir NO toca el pago ni el inventario, y NO habla con SUNAT: deja el
    documento numerado y firmado. Enviarlo es otra llamada, para que un fallo de
    red no se confunda con un fallo al emitir.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        return [FiscalIssueThrottle()] if self.request.method == 'POST' \
            else [FiscalReadThrottle()]

    def get(self, request, pk):
        _company, order, error = _fiscal_order(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        document = (
            original_fiscal_documents(order).order_by('-pk').first()
        )
        if document is None:
            return Response(
                {'detail': 'Esta venta todavía no tiene comprobante electrónico.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(document_payload(document))

    def post(self, request, pk):
        company, order, error = _fiscal_order(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error

        # Looked up on the module, like `resolve_series` inside the fiscal service: the pin and the series
        # are decided by the same resolver (a by-name import would freeze another one under a test patch).
        from . import fiscal_config

        def environment_now():
            try:
                return fiscal_config.resolve_environment(company), None
            except FiscalConfigError as exc:
                audit_refusal(request, company, action='fiscal_issue_refused', reason='environment_unavailable',
                              endpoint='order_fiscal_document', detail=str(exc), target_type='order',
                              target_id=order.pk)
                return None, Response({'detail': str(exc), 'code': 'environment_unavailable'},
                                      status=status.HTTP_503_SERVICE_UNAVAILABLE)

        # C3b: whether a console is there, sampled at THIS first check (see `issuing_still_running`).
        had_console = fiscal_config._console_row() is not None

        # H-01: el interruptor y las credenciales, antes de reservar el número.
        credentials, refused = issuing_credentials(
            request, company, endpoint='order_fiscal_document', target_type='order', target_id=order.pk)
        if refused:
            return refused

        # C3b + G6: the environment is PINNED to the one the credentials were resolved and vetted for (ONE read,
        # `credentials['environment']`), and the document is issued in it or not at all: a console switched before
        # the number is reserved is a 409 (series check and the re-read under the environment lock), never a
        # document in an environment nobody issued for. A credentials double without the mark reads it once here.
        pinned = credentials.get('environment')
        if pinned is None:
            pinned, refused = environment_now()
            if refused:
                return refused
        # D1 (owner, 2026-11-30): a NEW document is issued only in the environment the screen showed and, in
        # PRODUCTION, only with the explicit confirmation of a real emission. An existing one (signing it, a
        # retry) keeps its identity and asks nothing: it already has its environment and its number.
        data = request.data if isinstance(request.data, dict) else {}
        expected = data.get('expected_environment')
        expected = None if expected in (None, '') else expected
        existing = (original_fiscal_documents(order).exclude(status=FiscalDocumentStatus.REJECTED)
                    .order_by('-pk').first())
        if existing is not None and expected is not None and expected != existing.environment:
            # The screen showed one environment and the sale already has a document of another (created meanwhile
            # by somebody else): it is not signed under this person's click. The 409 says what the server
            # operates now, as every other one (review 2 of #476).
            return _environment_refused(request, company, order, expected, pinned, document=existing)
        if existing is None:
            if expected is None:
                # C3b, owner decision 2026-11-30: a NEW document says which environment it was shown in, BETA too.
                # Silence (an old tab, a client that does not send it) is never an authorization for BETA, nor
                # «whatever the server operates» for a real receipt.
                return _environment_refused(request, company, order, '', pinned, reason='environment_missing')
            if expected != pinned:
                return _environment_refused(request, company, order, expected, pinned)
            if pinned == FiscalEnvironment.PRODUCTION and data.get('confirm_real_emission') is not True:
                audit_refusal(request, company, action='fiscal_issue_refused', reason='production_not_confirmed',
                              endpoint='order_fiscal_document', target_type='order', target_id=order.pk)
                return Response({
                    'detail': ('Este comprobante sería REAL ante SUNAT (producción). Confirma expresamente la '
                               'emisión real antes de emitir.'),
                    'code': 'production_confirmation_required', 'environment': pinned,
                }, status=status.HTTP_409_CONFLICT)
        # A new document: in the pinned environment, and an existing one met meanwhile (another click, the
        # one-live-per-order race) only if it is of that environment. An existing one seen here: itself, compared
        # with what the screen said if it said something.
        confirmed = pinned if existing is None else expected
        try:
            document, created = get_or_create_fiscal_document(order, expected_environment=confirmed,
                                                              had_console=had_console)
        except FiscalEnvironmentChanged as exc:
            # What the server operates now, read without a second audit entry; the exception's value otherwise.
            try:
                current = fiscal_config.resolve_environment(company)
            except FiscalConfigError:
                current = exc.current
            other = (original_fiscal_documents(order).exclude(status=FiscalDocumentStatus.REJECTED)
                     .order_by('-pk').first())
            return _environment_refused(request, company, order, exc.expected, current,
                                        document=other if other is not None and other.environment != confirmed
                                        else None)
        except FiscalIssuingStopped as exc:
            # C3b (re-review of #476): paused or switched off, also after the checks above (read under the lock).
            audit_refusal(request, company, action='fiscal_issue_refused', reason=exc.code,
                          endpoint='order_fiscal_document', target_type='order', target_id=order.pk)
            return Response({'detail': str(exc), 'code': exc.code},
                            status=(status.HTTP_400_BAD_REQUEST if exc.code == 'issuing_paused'
                                    else status.HTTP_503_SERVICE_UNAVAILABLE))
        except FiscalEnvironmentUnavailable as exc:
            audit_refusal(request, company, action='fiscal_issue_refused', reason='environment_unavailable',
                          endpoint='order_fiscal_document', detail=str(exc), target_type='order', target_id=order.pk)
            return Response({'detail': str(exc), 'code': 'environment_unavailable'},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if confirmed is not None and document.environment != confirmed:
            # Defence in depth: never sign, under this click, a document of an environment it did not confirm.
            return _environment_refused(request, company, order, confirmed, pinned, document=document)

        if created:
            AdminAuditLog.log(
                actor=request.user, action='fiscal_document_created',
                target_type='fiscal_document', target_id=document.pk,
                metadata={
                    'identifier': document.document_id,
                    'order_id': order.pk,
                    'environment': document.environment,
                    'series_id': document.series_ref_id,
                },
                request=request, company=company,
            )

        # Firmar aquí y no en el envío: si el certificado falla, el usuario se
        # entera al emitir y no cuando ya hay un correlativo esperando.
        if not document.signed_xml:
            unsigned = document
            try:
                document = sign_fiscal_document(
                    document, key_pem=credentials['key_pem'],
                    cert_pem=credentials['cert_pem'],
                    credentials_environment=credentials.get('environment'),
                )
            except FiscalConfigError as exc:
                # C3b: an environment that cannot be decided while signing has its own code (never BETA instead),
                # audited like every other refusal of «Emitir».
                return config_refusal(request, company, exc, endpoint='order_fiscal_document',
                                      target_type='order', target_id=order.pk)
            except FiscalError as exc:
                # ERP-FISCAL-1E. Regla fiscal incumplida al firmar (p. ej. un
                # descuadre de redondeo, VEN-02A): 400 de dominio, no 500.
                return Response(
                    {'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST,
                )
            except Exception:
                logger.exception('Fiscal signing failed for %s', document.pk)
                return Response(
                    {'detail': 'No se pudo firmar el comprobante.'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
            # Sólo si ESTA llamada guardó la firma: `sign_fiscal_document` devuelve el mismo
            # objeto cuando firma, y el documento ya guardado cuando otro (la pasada
            # programada del resumen) firmó antes. Esa firma ya está en la bitácora.
            if document is unsigned:
                AdminAuditLog.log(
                    actor=request.user, action='fiscal_document_signed',
                    target_type='fiscal_document', target_id=document.pk,
                    metadata={
                        'identifier': document.document_id,
                        # El hash, NO el XML: una bitácora no es un archivo de
                        # documentos, y un comprobante entero por entrada la haría
                        # ilegible además de pesada.
                        'xml_sha256': document.signed_xml_sha256,
                    },
                    request=request, company=company,
                )

        return Response(
            document_payload(document),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


def full_credit_note_refusal(exc) -> Response:
    """
    H4 dicho con la nota que lo causa. Una NC GENERADA sin firmar es 409
    `credit_note_pending_signature`, con su id, número, clave y motivo: el cliente la
    reanuda repitiendo ESA clave (nunca se firma en una petición que trajo otra). Una
    firmada o posterior mantiene el 400 de siempre, ahora con su id y número.
    """
    return Response({'detail': str(exc), 'code': exc.code, 'note': exc.note_payload()},
                    status=(status.HTTP_409_CONFLICT if exc.pending_signature
                            else status.HTTP_400_BAD_REQUEST))


def _parse_note_amount(raw) -> "Decimal | None":
    """Un importe del cuerpo, si viene. Vacío = ausente. Basura = error."""
    from decimal import Decimal, InvalidOperation

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    # SEC-MONEY-01: a number or a decimal text, nothing else (a boolean, a list or an object is not an amount).
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise FiscalError('Importe de la nota inválido.')
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise FiscalError('Importe de la nota inválido.')
    # Finite, greater than zero and in céntimos, before the service reserves anything (it checks again).
    if not value.is_finite() or value <= 0 or value != value.quantize(Decimal('0.01')):
        raise FiscalError('Importe de la nota inválido: un monto mayor que cero, con dos decimales como máximo.')
    return value


class _AdminFiscalNoteView(APIView):
    """
    Emitir una nota sobre un comprobante YA EMITIDO, dentro del tenant y de la
    sucursal de quien llama.

    LA IDENTIDAD SALE DEL ORIGINAL, NO DEL CUERPO (§40/§46/§47)
    ----------------------------------------------------------
    El `pk` de la URL es el comprobante ORIGINAL, resuelto con el mismo criterio
    de tenant y de sucursal que cualquier otra acción fiscal (`_fiscal_document`).
    La empresa, la sucursal, la serie de la nota, el adquirente y —en una
    anulación total— los importes se DERIVAN de ese original. Del cuerpo sólo se
    aceptan el motivo, su descripción, una clave de idempotencia y, para una nota
    de débito, el importe del cargo. Nada que identifique un comprobante ajeno.

    Emitir NO habla con SUNAT: deja la nota numerada y firmada. Enviarla es la
    llamada `submit/` de siempre —una nota es un `FiscalDocument`—, de modo que un
    fallo de red no se confunde con un fallo al emitir.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]
    #: '07' o '08'. Lo fija la subclase; NUNCA llega del cliente.
    note_type: str = ''

    def post(self, request, pk):
        from .fiscal_note_services import (
            FiscalNoteConflict, FullCreditNoteExists, create_fiscal_note, sign_fiscal_note,
        )

        original, error = _fiscal_document(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error
        if self.note_type == FiscalDocumentType.CREDIT_NOTE:
            refused = production_annul_refusal(request, original)
            if refused:
                return refused

        # H-01: antes de reservar el correlativo de la nota.
        credentials, refused = issuing_credentials(
            request, original.company, endpoint=f'fiscal_note_{self.note_type}',
            target_type='fiscal_document', target_id=original.pk)
        if refused:
            return refused

        body = request.data if isinstance(request.data, dict) else {}
        reason_code = str(body.get('reason_code', '')).strip()
        reason_description = str(body.get('reason_description', '')).strip()
        request_key = str(body.get('request_key', '')).strip()[:64]
        if not reason_code or not reason_description:
            return Response(
                {'detail': 'Una nota necesita un motivo y su descripción.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if self.note_type == FiscalDocumentType.CREDIT_NOTE and not request_key:
            # Revisión de #502: sin clave, una NC que quedara generada (la firma falló
            # después del número) no se podría reanudar. El servicio lo niega también.
            return Response(
                {'detail': 'Una nota de crédito exige una clave de idempotencia (request_key): '
                           'sin ella, un reintento no puede reanudar la nota ya numerada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # El importe del cuerpo sólo lo lee la NOTA DE DÉBITO (un cargo nuevo). Una
        # nota de crédito es, en esta fase, una anulación total: sus importes salen
        # del original y un `taxable_amount`/`tax_amount` del cuerpo NO se reenvía
        # —así el importe de una NC nunca depende del cliente (anti-IDOR, §40/§47)—.
        taxable = tax = None
        if self.note_type == FiscalDocumentType.DEBIT_NOTE:
            try:
                taxable = _parse_note_amount(body.get('taxable_amount'))
                tax = _parse_note_amount(body.get('tax_amount'))
            except FiscalError as exc:
                return Response(
                    {'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            if (taxable is None) != (tax is None):
                return Response(
                    {'detail': 'Para un importe explícito indique base e impuesto '
                               'juntos.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            note, created = create_fiscal_note(
                original, note_type=self.note_type, reason_code=reason_code,
                reason_description=reason_description, request_key=request_key,
                taxable_amount=taxable, tax_amount=tax,
                # C3b + G6: numbered only in the environment its credentials were resolved and vetted for.
                credentials_environment=credentials.get('environment'),
            )
        except FiscalIssuingStopped as exc:
            # C3b: paused or switched off, also between the first check and the number (read under the lock).
            audit_refusal(request, original.company, action='fiscal_issue_refused', reason=exc.code,
                          endpoint=f'fiscal_note_{self.note_type}', target_type='fiscal_document', target_id=original.pk)
            return Response({'detail': str(exc), 'code': exc.code},
                            status=(status.HTTP_400_BAD_REQUEST if exc.code == 'issuing_paused'
                                    else status.HTTP_503_SERVICE_UNAVAILABLE))
        except FiscalEnvironmentChanged as exc:
            audit_refusal(request, original.company, action='fiscal_issue_refused', reason='environment_changed',
                          endpoint=f'fiscal_note_{self.note_type}', detail=f'{exc.expected} -> {exc.current}',
                          target_type='fiscal_document', target_id=original.pk)
            return Response({'detail': str(exc), 'code': 'environment_changed', 'environment': exc.current},
                            status=status.HTTP_409_CONFLICT)
        except FiscalEnvironmentUnavailable as exc:
            return config_refusal(request, original.company, exc, endpoint=f'fiscal_note_{self.note_type}',
                                  target_type='fiscal_document', target_id=original.pk)
        except FiscalNoteConflict as exc:
            # La clave ya atendió otra petición: no es un error del contenido, es un choque.
            return Response({'detail': str(exc), 'code': 'request_key_conflict'},
                            status=status.HTTP_409_CONFLICT)
        except FullCreditNoteExists as exc:
            return full_credit_note_refusal(exc)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except FiscalConfigError as exc:
            return config_refusal(request, original.company, exc, endpoint=f'fiscal_note_{self.note_type}',
                                  target_type='fiscal_document', target_id=original.pk)

        if created:
            AdminAuditLog.log(
                actor=request.user, action='fiscal_note_created',
                target_type='fiscal_document', target_id=note.pk,
                metadata={
                    'identifier': note.document_id,
                    'note_type': note.document_type,
                    'original_id': original.pk,
                    'original_identifier': original.document_id,
                    'reason_code': reason_code,
                    'series_id': note.series_ref_id,
                },
                request=request, company=note.company,
            )

        if not note.signed_xml:
            try:
                note = sign_fiscal_note(
                    note, key_pem=credentials['key_pem'],
                    cert_pem=credentials['cert_pem'],
                    credentials_environment=credentials.get('environment'))
            except FiscalConfigError as exc:
                return config_refusal(request, note.company, exc, endpoint=f'fiscal_note_{self.note_type}',
                                      target_type='fiscal_document', target_id=note.pk)
            except FiscalError as exc:
                return Response(
                    {'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            except Exception:
                logger.exception('Fiscal note signing failed for %s', note.pk)
                return Response(
                    {'detail': 'No se pudo firmar la nota.'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR)
            AdminAuditLog.log(
                actor=request.user, action='fiscal_note_signed',
                target_type='fiscal_document', target_id=note.pk,
                metadata={'identifier': note.document_id,
                          'xml_sha256': note.signed_xml_sha256},
                request=request, company=note.company,
            )

        return Response(
            document_payload(note),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class AdminFiscalDocumentCreditNoteView(_AdminFiscalNoteView):
    """POST /api/admin/fiscal-documents/{pk}/credit-notes/ — Nota de Crédito (07)."""

    note_type = FiscalDocumentType.CREDIT_NOTE


class AdminFiscalDocumentDebitNoteView(_AdminFiscalNoteView):
    """POST /api/admin/fiscal-documents/{pk}/debit-notes/ — Nota de Débito (08)."""

    note_type = FiscalDocumentType.DEBIT_NOTE


class AdminFiscalDocumentSubmitView(APIView):
    """
    POST /api/admin/fiscal-documents/{pk}/submit/ — enviar o reintentar.

    El MISMO documento, la misma serie, el mismo correlativo y el mismo XML. Un
    reintento no emite nada nuevo: sólo añade un intento.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error

        if document.is_accepted:
            # Reenviar algo ya aceptado sólo consigue que SUNAT lo rechace por
            # duplicado. Se responde con el estado en vez de con un error.
            return Response(document_payload(document))

        try:
            provider = resolve_provider(document.company, issuer_tax_id=document.issuer_tax_id,
                                        environment=document.environment)
        except FiscalConfigError as exc:
            audit_refusal(request, document.company, action='fiscal_submit_refused',
                          reason='issuing_unavailable', endpoint='fiscal_document_submit',
                          detail=str(exc), target_type='fiscal_document', target_id=document.pk)
            return Response(
                {'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            document = submit_fiscal_document(document, provider)
        except FiscalSubmissionInProgress as exc:
            # 409: no es un error del usuario, es que ya hay uno en marcha.
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except FiscalSubmissionUncertain as exc:
            # 409 también: el último envío pudo llegar. Se reconcilia, no se reenvía.
            audit_refusal(request, document.company, action='fiscal_submit_refused',
                          reason='submission_uncertain', endpoint='fiscal_document_submit',
                          detail=str(exc), target_type='fiscal_document', target_id=document.pk)
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        AdminAuditLog.log(
            actor=request.user, action=f'fiscal_document_{document.status}',
            target_type='fiscal_document', target_id=document.pk,
            metadata={
                'identifier': document.document_id,
                'environment': document.environment,
                'response_code': document.sunat_response_code,
                'attempts': document.attempts.count(),
                'cdr_sha256': document.cdr_sha256,
                # Cómo terminó ESTE envío: un CDR que no respondía por el
                # comprobante (H-06) queda nombrado en la bitácora, no sólo como
                # «error de envío».
                'attempt_result': (document.attempts.order_by('-attempt_number')
                                   .values_list('result', flat=True).first() or ''),
            },
            request=request, company=document.company,
        )
        return Response(document_payload(document))


class AdminFiscalDocumentReconcileView(APIView):
    """
    POST /api/admin/fiscal-documents/{pk}/reconcile/ — cerrar un envío incierto.

    Cuando un envío quedó incierto (`SUBMISSION_UNKNOWN`, o una fila antigua en
    `SUBMISSION_ERROR`: un timeout, un corte, no sabemos si SUNAT lo recibió), esto consulta el CDR del comprobante YA EMITIDO
    (`getStatusCdr`) y, si SUNAT ya tiene un veredicto, lo aplica. NO reenvía, NO
    reserva otro correlativo, NO crea otro documento.

    POR QUÉ EXIGE `sales.fiscal.issue` Y NO `.view` (§40)
    ----------------------------------------------------
    Reconciliar no es leer: puede llevar un comprobante a ACEPTADO o RECHAZADO
    —su estado tributario— y sale a un servicio externo. Es del mismo tenor que
    emitir y reintentar, no de consultar. Ver es mirar; reconciliar es declarar
    que el asunto quedó zanjado con SUNAT.

    EL IDENTIFICADOR LO PONE EL BACKEND (§42/§44)
    ---------------------------------------------
    El RUC, el tipo, la serie y el número se derivan del `FiscalDocument` local
    autorizado, NUNCA del cuerpo de la petición: aceptar esos datos del cliente
    sería consultar un comprobante ajeno (IDOR) o inyectar una consulta arbitraria.
    El cuerpo de la petición se ignora.
    """

    permission_classes = [permissions.IsAuthenticated]
    #: Sale a la red igual que el envío: mismo cubo, no uno nuevo (§45).
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error

        try:
            provider = resolve_consult_provider(document.company, environment=document.environment,
                                                issuer_tax_id=document.issuer_tax_id)
        except FiscalConfigError as exc:
            audit_refusal(request, document.company, action='fiscal_reconcile_refused',
                          reason='consult_unavailable', endpoint='fiscal_document_reconcile',
                          detail=str(exc), target_type='fiscal_document', target_id=document.pk)
            return Response(
                {'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        old_status = document.status
        try:
            outcome = reconcile_fiscal_document(document, provider)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        AdminAuditLog.log(
            actor=request.user, action='fiscal_document_reconciled',
            target_type='fiscal_document', target_id=document.pk,
            metadata={
                'identifier': document.document_id,
                'environment': document.environment,
                # La evidencia cruda, sin normalizar (§20/§39): qué pidió el
                # operador, qué dijo SUNAT y a qué llevó.
                'reconcile_action': outcome.action,
                'old_status': old_status,
                'new_status': outcome.document.status,
                # El veredicto que trajo la consulta. En un conflicto (§28) NO es
                # el estado que queda guardado: se registra para poder auditar la
                # discrepancia por nombre, no sólo por el código crudo.
                'sunat_verdict': outcome.new_status,
                'response_code': outcome.sunat_code,
                # Un CDR de la consulta que no respondía por el comprobante: su huella.
                'discarded_cdr_sha256': outcome.discarded_cdr_sha256,
                # El `DocumentHash` del CDR que un 1033 dejó sin aplicar.
                'cdr_document_hash': outcome.cdr_document_hash,
            },
            request=request, company=document.company,
        )
        # `reconcile_action` dice a la pantalla qué contestó SUNAT cuando el estado no
        # cambia (sin constancia todavía, una constancia ajena…): vocabulario cerrado.
        return Response({**document_payload(outcome.document), 'reconcile_action': outcome.action})


def _artifact_response(content: str, filename: str) -> HttpResponse:
    """
    Un artefacto para descargar, con el nombre saneado.

    El nombre se construye de datos que ya validó `packaging.document_name`, pero
    se filtra otra vez aquí: una cabecera HTTP con un salto de línea dentro es
    inyección de cabeceras, y la garantía tiene que estar del lado que escribe.
    """
    import re

    safe = re.sub(r'[^A-Za-z0-9._-]', '', filename) or 'documento.xml'
    response = HttpResponse(content, content_type='application/xml; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{safe}"'
    response['Cache-Control'] = 'no-store'
    return response


def _internal_download(request, document, fmt: str) -> None:
    """DOCUMENT_DOWNLOADED_INTERNAL: who took which file, audited; never a delivery. A HEAD records nothing."""
    if request.method != 'GET':
        return
    from .fiscal_delivery import DOCUMENT_DOWNLOADED_INTERNAL, log_event

    log_event(document, DOCUMENT_DOWNLOADED_INTERNAL, actor=request.user, request=request, format=fmt)


class AdminOrderFiscalDeliveryView(APIView):
    """
    POST /api/admin/orders/{pk}/fiscal-document/delivery/ — the till says whether the receipt was handed over.

    `{"delivered": true}` is DOCUMENT_DELIVERED_TO_CUSTOMER: the grant at the counter (first one wins), audited with
    the company. `{"delivered": false}` records that the till did NOT hand it over: audited, never a grant and never
    the signed «no otorgado» attestation a void needs (that is a separate act, with its reason). The document is the
    sale's live electronic receipt; company and branch come from the order (`_fiscal_order`), so another company's
    or an invisible branch's sale answers 404. Authority: `sales.pos.use`, the till's own.

    ONLY A COUNTER SALE, AND ONLY WITHIN 24 HOURS OF IT (review of #506). The hand-over happens at the counter, right
    after the sale: a web order (400) is delivered by other channels, and a confirmation a day later is not the
    cashier watching it happen. 24 hours from the payment (`paid_at`, or the order's creation) rather than «the same
    business day»: one rule that does not depend on the shop's opening hours or time zone edges.
    """

    WINDOW_HOURS = 24

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        from . import fiscal_delivery as delivery
        from .order_cancellation import live_fiscal_document

        _company, order, error = _fiscal_order(request, pk, 'sales.pos.use')
        if error:
            return error
        flag = (request.data if isinstance(request.data, dict) else {}).get('delivered')
        if not isinstance(flag, bool):
            return Response({'detail': 'Indique si el comprobante se entregó al cliente (delivered: true o false).'},
                            status=status.HTTP_400_BAD_REQUEST)
        from datetime import timedelta

        from django.utils import timezone

        from .models import SalesChannel

        if order.sales_channel != SalesChannel.POS:
            return Response({'detail': 'La entrega en mostrador sólo se confirma para ventas de caja.'},
                            status=status.HTTP_400_BAD_REQUEST)
        sold_at = order.paid_at or order.created_at
        if sold_at is None or timezone.now() - sold_at > timedelta(hours=self.WINDOW_HOURS):
            return Response({'detail': f'La entrega en mostrador se confirma dentro de las {self.WINDOW_HOURS} '
                                       f'horas de la venta.'}, status=status.HTTP_400_BAD_REQUEST)
        document = live_fiscal_document(order)
        if document is None:
            return Response({'detail': 'Esta venta no tiene un comprobante electrónico vigente.'},
                            status=status.HTTP_404_NOT_FOUND)
        if flag:
            delivery.record_customer_event(
                document, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER, actor=request.user, request=request,
                evidence={'source': 'pos_counter', 'branch_id': order.fulfillment_branch_id})
        else:
            delivery.log_event(document, delivery.DOCUMENT_NOT_DELIVERED_REPORTED, actor=request.user,
                               request=request, source='pos_counter', branch_id=order.fulfillment_branch_id)
        document.refresh_from_db(fields=['granted_at', 'granted_method'])
        return Response({'document_id': document.pk, 'identifier': document.document_id, 'delivered': flag,
                         'granted_at': document.granted_at, 'granted_method': document.granted_method})


class AdminFiscalDocumentXmlView(APIView):
    """
    GET /api/admin/fiscal-documents/{pk}/xml/ — el XML FIRMADO.

    Sólo el firmado. El borrador sin firmar no es un comprobante y publicarlo
    invitaría a confundirlo con uno.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    def get(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        if not document.signed_xml:
            return Response(
                {'detail': 'El comprobante todavía no está firmado.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        name = (
            f'{document.issuer_tax_id}-{document.document_type}-'
            f'{document.series}-{document.number}.XML'
        )
        _internal_download(request, document, 'xml')
        return _artifact_response(document.signed_xml, name)


class AdminFiscalDocumentCdrView(APIView):
    """GET /api/admin/fiscal-documents/{pk}/cdr/ — la constancia de SUNAT."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    def get(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        if not document.cdr_xml:
            return Response(
                {'detail': 'Este comprobante todavía no tiene constancia de SUNAT.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        name = (
            f'R-{document.issuer_tax_id}-{document.document_type}-'
            f'{document.series}-{document.number}.XML'
        )
        _internal_download(request, document, 'cdr')
        if document.cdr_raw is not None:
            # H-02: los bytes EXACTOS de SUNAT, que reproducen `cdr_sha256`. Sin
            # `charset`: la codificación la declara el propio XML.
            response = _artifact_response(bytes(document.cdr_raw), name)
            response['Content-Type'] = 'application/xml'
            response['X-CDR-Evidence'] = 'original'
            return response
        # Una fila anterior a H-02 sólo tiene el texto, y se dice (revisión de #179):
        # si el CDR no era UTF-8, este texto ya no reproduce `cdr_sha256`.
        response = _artifact_response(document.cdr_xml, name)
        response['X-CDR-Evidence'] = 'text-only'
        return response


def _send_copy_response(request, company, target, *, document=None, void=None):
    """
    FISCAL-MAIL-COPY. One manual copy of a document or a void communication, audited, answered.

    To the address the target's company has configured NOW (sealed on the new row), never to one written in the
    request: the body is not read. The audit row and the answer carry the address masked, never in clear.
    """
    from . import fiscal_mail_copy
    from .models import FiscalDocumentMailDelivery as Delivery

    try:
        delivery = fiscal_mail_copy.send_manual_copy(actor=request.user, document=document, void=void)
    except fiscal_mail_copy.FiscalCopyUnavailable as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    if delivery is None:
        return Response({'detail': 'Ya se está enviando esta copia. Inténtalo en un momento.'},
                         status=status.HTTP_409_CONFLICT)

    sent = delivery.status == Delivery.Status.SENT
    AdminAuditLog.log(
        actor=request.user,
        action='fiscal_document_copy_sent' if sent else 'fiscal_document_copy_failed',
        target_type='fiscal_document' if document is not None else 'fiscal_void_communication',
        target_id=target.pk,
        company=company,
        metadata={
            **({'document_id': document.pk, 'document': document.document_id,
                'document_type': document.document_type} if document is not None
               else {'void_communication_id': void.pk, 'void_communication': void.identifier}),
            'delivery_id': delivery.pk,
            'recipient_masked': delivery.recipient_masked,
            'recipient_digest': delivery.recipient_digest,
            'attachments': delivery.attachments,
            'result': delivery.status,
            'error': delivery.last_error,
        },
        request=request,
    )
    body = {
        'delivery_id': delivery.pk,
        'status': delivery.status,
        'recipient_masked': delivery.recipient_masked,
        'attachments': delivery.attachments,
    }
    if sent:
        return Response({**body, 'detail': f'Copia enviada a {delivery.recipient_masked}.'})
    if delivery.status == Delivery.Status.SKIPPED:
        return Response({**body, 'detail': delivery.last_error}, status=status.HTTP_400_BAD_REQUEST)
    return Response(
        {**body, 'code': 'smtp_failed',
         'detail': 'El servidor de correo no aceptó el envío. Revisa la configuración de correo e '
                   'inténtalo de nuevo.'},
        status=status.HTTP_502_BAD_GATEWAY,
    )


class AdminFiscalDocumentSendCopyView(APIView):
    """
    POST /api/admin/fiscal-documents/{pk}/send-copy/ — FISCAL-MAIL-COPY: volver a enviar la copia interna.

    A la dirección que la EMPRESA DEL COMPROBANTE tiene configurada (`fiscal_copy_email`), sellada en la fila
    nueva (`copy_manual`); nunca a una que se escriba aquí. `company.manage`, porque esa dirección es parte de
    la configuración de la empresa. Otra empresa u otra sucursal: 404, como uno que no existe. Auditado con la
    dirección ENMASCARADA y su huella.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        document, error = _fiscal_document(request, pk, 'company.manage')
        if error:
            return error
        return _send_copy_response(request, document.company, document, document=document)


class AdminFiscalVoidSendCopyView(APIView):
    """
    POST /api/admin/fiscal-void-communications/{pk}/send-copy/ — la copia interna de una baja ACEPTADA.

    Igual que la del comprobante: `company.manage`, la dirección configurada ahora (sellada), auditada
    enmascarada. Una baja de otra empresa o de otra sucursal: 404.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        from .fiscal_void_views import _void

        company, void, error = _void(request, pk, 'company.manage')
        if error:
            return error
        return _send_copy_response(request, company, void, void=void)


class AdminFiscalCopiesView(APIView):
    """
    GET /api/admin/fiscal-copies/?company=<id> — «Copias fiscales por correo».

    `company.view`. The address MASKED unless the caller holds `company.manage`; the counts (sent today,
    pending, failed), the last send, and the last 20 pending or failed copies — of documents the caller can
    see (`visible_orders`) and of void communications of those documents. Never the sealed recipient.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    ROWS = 20

    def get(self, request):
        from django.db.models import Q
        from django.utils import timezone

        from .company_settings import get_company_settings
        from .models import FiscalDocumentMailDelivery as Delivery
        from .order_document_copy import mask_email
        from .tenancy import has_capability

        company, error = _company_context(request, 'company.view', _NO_LEGACY_BRIDGE)
        if error:
            return error
        may_manage = has_capability(request.user, company, 'company.manage')
        visible = visible_orders(request.user, company)
        scoped = Delivery.objects.filter(company=company).filter(
            Q(document__order__in=visible)
            | Q(void_communication__lines__document__order__in=visible)).distinct()

        row = get_company_settings(company)
        raw = (getattr(row, 'fiscal_copy_email', '') or '').strip()
        today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        last = (scoped.filter(status=Delivery.Status.SENT, sent_at__isnull=False)
                .select_related('document', 'void_communication').order_by('-sent_at').first())
        rows = list(scoped.filter(status__in=(Delivery.Status.PENDING, Delivery.Status.FAILED))
                    .select_related('document', 'void_communication').order_by('-pk')[:self.ROWS])
        return Response({
            'address': raw if may_manage else (mask_email(raw) if raw else ''),
            'address_configured': bool(raw),
            'can_resend': may_manage,
            'counts': {
                'sent_today': scoped.filter(status=Delivery.Status.SENT, sent_at__gte=today).count(),
                'pending': scoped.filter(status=Delivery.Status.PENDING).count(),
                'failed': scoped.filter(status=Delivery.Status.FAILED).count(),
            },
            'last_sent': None if last is None else {
                'sent_at': last.sent_at, **self._target(last),
            },
            'rows': [{
                'id': delivery.pk,
                'kind': delivery.kind,
                'status': delivery.status,
                'attempts': delivery.attempts,
                'last_error': delivery.last_error,
                'recipient_masked': delivery.recipient_masked,
                'created_at': delivery.created_at,
                **self._target(delivery),
            } for delivery in rows],
        })

    @staticmethod
    def _target(delivery) -> dict:
        if delivery.document_id:
            return {'target_type': 'document', 'target_id': delivery.document_id,
                    'target_label': delivery.document.document_id,
                    'resend_url': f'/admin/fiscal-documents/{delivery.document_id}/send-copy/'}
        return {'target_type': 'void', 'target_id': delivery.void_communication_id,
                'target_label': delivery.void_communication.identifier,
                'resend_url': f'/admin/fiscal-void-communications/{delivery.void_communication_id}/send-copy/'}


#: CUÁNDO SE PUEDE IMPRIMIR, y es conservador a propósito.
#:
#: Antes de firmar no hay `DigestValue`, así que no hay QR y no hay
#: representación impresa posible. Después de firmar sí puede imprimirse, pero el
#: papel dice el estado real: «pendiente de envío» no es «aceptada».
#:
#: Un RECHAZADO también se imprime, y a propósito: el papel dice que fue
#: rechazado y que no tiene validez tributaria. Ocultarlo dejaría al operador sin
#: forma de enseñarle al cliente qué pasó.
_PRINTABLE_STATES = (
    FiscalDocumentStatus.SIGNED,
    FiscalDocumentStatus.SUBMITTED,
    FiscalDocumentStatus.ACCEPTED,
    FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION,
    FiscalDocumentStatus.REJECTED,
    FiscalDocumentStatus.SUBMISSION_ERROR,
    FiscalDocumentStatus.SUBMISSION_UNKNOWN,
)


class AdminFiscalDocumentPdfView(APIView):
    """
    GET /api/admin/fiscal-documents/{pk}/pdf/ — la representación impresa.

    `?formato=ticket80` devuelve el rollo de 80 mm. Sin parámetro, el A4.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    FORMATS = ('a4', 'ticket80')

    def get(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error

        if document.status not in _PRINTABLE_STATES:
            return Response(
                {'detail': 'El comprobante todavía no se puede imprimir: '
                           'sin firma no hay valor resumen y sin valor resumen '
                           'no hay código QR.'},
                status=status.HTTP_409_CONFLICT,
            )

        wanted = (request.query_params.get('formato') or 'a4').strip().lower()
        if wanted not in self.FORMATS:
            return Response(
                {'detail': f'Formato no reconocido. Use: {", ".join(self.FORMATS)}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .fiscal_pdf_services import (
            FiscalPdfError, generate_fiscal_pdf, generate_fiscal_ticket_pdf,
        )

        try:
            content = (generate_fiscal_ticket_pdf(document) if wanted == 'ticket80'
                       else generate_fiscal_pdf(document))
        except FiscalPdfError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except Exception:
            logger.exception('Fiscal PDF failed for %s', document.pk)
            return Response(
                {'detail': 'No se pudo generar la representación impresa.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        import re

        sufijo = '-ticket80' if wanted == 'ticket80' else ''
        name = re.sub(
            r'[^A-Za-z0-9._-]', '',
            f'{document.issuer_tax_id}-{document.document_type}-'
            f'{document.series}-{document.number}{sufijo}.pdf',
        )
        # FISCAL-ANNUL-01 PR-4: una descarga del personal o del contador es INTERNA, nunca una
        # entrega al cliente (propietario, 2026-12-05). Una petición HEAD no registra nada.
        _internal_download(request, document, wanted)

        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{name}"'
        response['Cache-Control'] = 'no-store'
        return response

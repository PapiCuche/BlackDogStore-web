"""
La frontera con SUNAT. El dominio no conoce SOAP.

POR QUÉ UN ADAPTADOR Y NO LLAMADAS DIRECTAS
-------------------------------------------
Mañana esto puede ir por SUNAT directo, por un PSE o por un OSE. Si el dominio
supiera de sobres SOAP, cambiar de proveedor obligaría a tocar el dominio — y el
dominio es lo que no debe cambiar cuando cambia el transporte.

Hacia afuera se devuelve un objeto plano con el resultado ya interpretado. Nunca
un `Response`, nunca un árbol XML de SUNAT. Quien lo recibe no debería tener que
saber qué es un `faultstring`.

UN ERROR DE TRANSPORTE NO ES UN RECHAZO
---------------------------------------
Es la distinción que gobierna este módulo. Un timeout, un 500 o una conexión
cortada dejan la venta en un estado INCIERTO: puede que SUNAT la haya recibido.
Tratarlos como rechazo llevaría a emitir un segundo documento por una venta que
quizá ya está registrada — y un correlativo gastado no se recicla.

Por eso `ProviderOutcome` separa `TRANSPORT_ERROR` de `REJECTED`, y sólo hay
rechazo cuando SUNAT lo dice con un CDR o con un código de su rango.

DOS SERVICIOS, DOS CONTRATOS (ERP-FISCAL-3)
-------------------------------------------
El Manual del programador expone DOS servicios SOAP distintos:

- `billService` — ENVÍO: `sendBill` (síncrono, devuelve el CDR), `sendSummary`
  (asíncrono, devuelve un ticket) y `getStatus(ticket)` (estado del proceso
  asíncrono, con el CDR cuando termina).
- `billConsultService` — CONSULTA: `getStatusCdr(ruc, tipo, serie, número)`,
  que recupera el CDR de un comprobante YA emitido.

Se modelan como contratos SEPARADOS —`FiscalProvider` (envío) frente a
`FiscalConsultProvider` (consulta)— aunque compartan la infraestructura (sobre
WS-Security, POST acotado, parseo endurecido, lectura del CDR). Enviar y
reconciliar son capacidades distintas: mezclarlas en un `sunat_request` genérico
haría que un cambio en una arrastrase a la otra.

QUÉ NO SALE DE AQUÍ
-------------------
Ni la Clave SOL, ni la contraseña del certificado, ni la cabecera WS-Security.
`safe_message` está saneado para poder guardarse en una bitácora.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum

from lxml import etree

from .packaging import extract_cdr
from .xmlsafe import MAX_UNTRUSTED_XML_BYTES, UntrustedXmlError, parse_untrusted

#: `http://service.sunat.gob.pe` es el espacio de nombres del servicio.
SERVICE_NS = 'http://service.sunat.gob.pe'
WSSE_NS = (
    'http://docs.oasis-open.org/wss/2004/01/'
    'oasis-200401-wss-wssecurity-secext-1.0.xsd'
)
SOAP_NS = 'http://schemas.xmlsoap.org/soap/envelope/'

#: Los endpoints de `billService` (sendBill, sendSummary, getStatus) de SEE-Del
#: contribuyente. FUENTE OFICIAL: SUNAT, «Manual del programador» v2.1
#: (12/05/2021), §2.1 «Web Services», pp. 12 y 22
#: (https://cpe.sunat.gob.pe/sites/default/files/inline-files/manual_programador%20(1).pdf),
#: y «Servicios Web Disponibles» de cpe.sunat.gob.pe (copia del 2026-06-13); ver
#: docs/sunat-estado-2026-11.md, F1. Se declaran SIN `?wsdl`: el POST va al servicio.
#:
#: SON CONSTANTES DEL CÓDIGO y lo seguirán siendo: ningún ajuste, empresa ni
#: petición elige la URL a la que se envía un comprobante (`fiscal_config.resolve_provider`).
#: Que producción esté declarada NO la habilita: `fiscal_config.resolve_environment`
#: sólo la devuelve con `FISCAL_PRODUCTION_ENABLED`, la consola en modo producción
#: (activada con el preflight en GO) y el RUC de la empresa igual al de la Clave SOL.
BETA_ENDPOINT = 'https://e-beta.sunat.gob.pe/ol-ti-itcpfegem-beta/billService'
PRODUCTION_ENDPOINT = 'https://e-factura.sunat.gob.pe/ol-ti-itcpfegem/billService'

#: `billConsultService` — servicio de CONSULTA de `getStatusCdr`. El Manual del
#: programador lo publica SÓLO en producción; no hay endpoint beta documentado.
#: Se declara aquí para tenerlo en un solo sitio, pero ERP-FISCAL-3 NO lo invoca:
#: la consulta real vive tras su propia bandera (`fiscal_consult_enabled`), que
#: está apagada en esta fase. Ver ADR-22 y `fiscal_config.resolve_consult_provider`.
PRODUCTION_CONSULT_ENDPOINT = (
    'https://e-factura.sunat.gob.pe/ol-it-wsconscpegem/billConsultService'
)


class ProviderOutcome(str, Enum):
    """
    Lo que pasó al ENVIAR, ya interpretado.

    `TRANSPORT_ERROR` y `REJECTED` son estados distintos y la diferencia importa:
    del primero se sale reintentando EL MISMO documento; del segundo, corrigiendo
    y emitiendo otro.
    """

    ACCEPTED = 'accepted'
    ACCEPTED_WITH_OBSERVATION = 'accepted_with_observation'
    REJECTED = 'rejected'
    #: SUNAT contestó pero la respuesta no permite decidir. No es rechazo.
    UNKNOWN_RESPONSE = 'unknown_response'
    #: Se DEMOSTRÓ que la petición no salió (fallo en la fase de conexión) o
    #: SUNAT contestó con una excepción 0100-1999: reintentable con el mismo XML.
    TRANSPORT_ERROR = 'transport_error'
    #: La petición se transmitió y no hubo respuesta utilizable: timeout de
    #: lectura, corte tras enviar, 5xx. SUNAT pudo registrarlo. NO se reenvía;
    #: se pregunta por el CDR (FISCAL-PROD-02, H-04; misma regla que ADR-28/39).
    TRANSPORT_UNKNOWN = 'transport_unknown'


@dataclass(frozen=True)
class ProviderResult:
    """El resultado de un envío (o de un CDR ya leído), sin rastro de SOAP."""

    outcome: ProviderOutcome
    #: Código de SUNAT cuando lo hay. `'0'` es aceptado.
    response_code: str = ''
    #: Mensaje ya saneado, apto para bitácora.
    safe_message: str = ''
    #: Observaciones que no impiden la validez del comprobante.
    notes: tuple[str, ...] = field(default_factory=tuple)
    #: El XML del CDR tal cual llegó, para archivarlo. Puede ser `None`.
    cdr_xml: bytes | None = None
    cdr_filename: str = ''
    #: El ZIP que devolvió SUNAT, byte a byte (FISCAL-PROD-02, H-02). Es la
    #: evidencia original: el XML de arriba sale de él.
    cdr_zip: bytes | None = None
    #: Huellas para correlacionar sin guardar los cuerpos.
    request_sha256: str = ''
    response_sha256: str = ''


class ReconcileOutcome(str, Enum):
    """
    Lo que dijo una CONSULTA de `getStatusCdr`, ya interpretado.

    Es un vocabulario DISTINTO del envío (ERP-FISCAL-3 §18): una consulta no
    «rechaza» ni «acepta» por sí misma; recupera —o no— el CDR que sí lo dice.

    - `RESOLVED`: llegó un CDR. El veredicto terminal (aceptado / con
      observaciones / rechazado) está en `.cdr`, leído con la MISMA lógica que
      `sendBill` (no hay un segundo intérprete de CDR).
    - `NOT_AVAILABLE`: SUNAT contestó pero no entregó CDR (no consta todavía, o
      la consulta no lo devuelve). NO es «no existe» afirmado: sin un código
      oficial que lo diga, no se concluye. El comprobante queda NO TERMINAL y no
      se reenvía nada.
    - `TRANSPORT_ERROR`: no hubo respuesta utilizable. No terminal.
    - `UNKNOWN_RESPONSE`: SUNAT contestó algo que no se sabe interpretar. No
      terminal. El código crudo se conserva para mirarlo.
    - `AUTH_FAILED`: SUNAT rechazó el usuario o la Clave SOL (HTTP 401/403, sin
      SOAP). No dice nada del comprobante: no terminal, nada se reenvía.
    """

    RESOLVED = 'resolved'
    NOT_AVAILABLE = 'not_available'
    TRANSPORT_ERROR = 'transport_error'
    UNKNOWN_RESPONSE = 'unknown_response'
    AUTH_FAILED = 'auth_failed'


@dataclass(frozen=True)
class DocumentCdrResult:
    """El resultado de consultar el CDR de un comprobante ya emitido."""

    outcome: ReconcileOutcome
    #: El `statusCode` CRUDO de `getStatusCdr` (o el `faultcode`), sin traducir.
    status_code: str = ''
    safe_message: str = ''
    #: El CDR ya interpretado, presente SÓLO cuando `outcome == RESOLVED`.
    cdr: ProviderResult | None = None
    request_sha256: str = ''
    response_sha256: str = ''


class SummaryOutcome(str, Enum):
    """
    Lo que dijo `sendSummary`. Un TICKET no es una aceptación.

    `TICKET` sólo prueba que SUNAT recibió el resumen PARA PROCESARLO de forma
    asíncrona; el veredicto llega después con `getStatus(ticket)`. Un fallo de
    transporte deja el envío incierto: puede que SUNAT lo haya recibido, así que
    NO se reenvía a ciegas (§49).
    """

    TICKET = 'ticket'
    #: Fallo ANTES de transmitir (fase de conexión): SUNAT no lo recibió. Seguro
    #: reintentar.
    TRANSPORT_ERROR = 'transport_error'
    #: Se transmitió pero no llegó respuesta ni ticket: resultado remoto INCIERTO.
    #: Puede existir un ticket que no recibimos. NO se reintenta a ciegas.
    TRANSPORT_UNKNOWN = 'transport_unknown'
    UNKNOWN_RESPONSE = 'unknown_response'


@dataclass(frozen=True)
class SummarySubmissionResult:
    """El resultado de enviar un resumen: un ticket, o por qué no lo hubo."""

    outcome: SummaryOutcome
    ticket: str = ''
    status_code: str = ''
    safe_message: str = ''
    request_sha256: str = ''
    response_sha256: str = ''


class TicketStatus(str, Enum):
    """
    Estado de un proceso asíncrono (`getStatus(ticket)` sobre `billService`).

    Códigos oficiales del Manual del programador: `0` procesó correctamente,
    `98` en proceso, `99` proceso con errores. Se conservan crudos.

    Fundación para FISCAL-4 (Resumen Diario / Comunicación de Baja); hoy el
    contrato existe y se prueba con mocks, pero no se emite ningún resumen.
    """

    COMPLETED = 'completed'
    PROCESSING = 'processing'
    ERROR = 'error'
    TRANSPORT_ERROR = 'transport_error'
    UNKNOWN_RESPONSE = 'unknown_response'


@dataclass(frozen=True)
class TicketStatusResult:
    """El estado de un ticket asíncrono. `cdr` presente cuando el proceso acabó."""

    status: TicketStatus
    status_code: str = ''
    safe_message: str = ''
    cdr: ProviderResult | None = None
    request_sha256: str = ''
    response_sha256: str = ''


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize(text: str, *, limit: int = 500) -> str:
    """
    Recorta y limpia un mensaje de SUNAT para poder guardarlo.

    Los `faultstring` traen un «ticket» y trazas internas. Se conservan porque
    sirven para correlacionar con SUNAT, pero se acota la longitud: un mensaje
    de kilobytes en una columna de bitácora no es evidencia, es ruido.
    """
    clean = re.sub(r'\s+', ' ', text or '').strip()
    return clean[:limit]


def _provably_unsent(exc: BaseException) -> bool:
    """
    ¿Prueba esta excepción que NI UN BYTE de la petición HTTP salió? (FISCAL-PROD-02)

    Sólo tres cosas lo prueban, y se reconocen por su TIPO, nunca por su texto:

    - `ConnectTimeout`: la conexión TCP no llegó a establecerse a tiempo.
    - `NewConnectionError` (y su hija `NameResolutionError`) de urllib3: el nombre
      no resolvió o la conexión fue rechazada. Sin conexión no hay petición.
    - Un `ssl.SSLError` lanzado DENTRO de `do_handshake`: la petición HTTP se
      escribe sólo después de un apretón de manos TLS completo. Un error de TLS al
      LEER la respuesta tiene el mismo tipo; lo que lo distingue es el marco donde
      nació, y por eso se mira el marco y no el tipo.

    Todo lo demás es INCIERTO. En particular, un par que se queda callado durante
    el apretón de manos llega como `ReadTimeout`, igual que un timeout esperando
    la respuesta: no se puede probar en qué fase ocurrió, así que no se reintenta.
    """
    import ssl
    import traceback

    import requests
    from urllib3.exceptions import NewConnectionError

    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    seen, pending = set(), [exc]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, NewConnectionError):
            return True
        if isinstance(current, ssl.SSLError):
            frames = {frame.name for frame in traceback.extract_tb(current.__traceback__)}
            if 'do_handshake' in frames:
                return True
        # `MaxRetryError.reason` es la excepción de fondo; `ssl.SSLError.reason` es
        # un TEXTO. Sólo se siguen excepciones.
        reason = getattr(current, 'reason', None)
        pending.extend([current.__cause__, current.__context__,
                        reason if isinstance(reason, BaseException) else None])
    return False


#: El texto EXACTO que `http.client.HTTPConnection._tunnel` (y las copias que
#: urllib3 trae para Python antiguos) pone en su `OSError` cuando el proxy no
#: contesta 200 al CONNECT: f"Tunnel connection failed: {code} {message.strip()}".
#: `code` es el entero que ya leyó `_read_status`; el resto es la frase del proxy.
_TUNNEL_REFUSED = re.compile(r'Tunnel connection failed: ([1-5][0-9]{2})(?: [^\r\n]*)?')


# SÓLO VALE CON UN INTENTO POR ENVÍO. `MaxRetryError.reason` es el ÚLTIMO intento; hoy `_post` usa
# `requests.post` sin adaptador de reintentos (Retry(0)), así que es el único. Si algún día se reintenta, un primer
# POST entregado y un túnel rechazado en el reintento parecerían «no enviado». Lo vigila
# `OneAttemptPerSendTest` (revisión de #491).
def _refused_tunnel_status(exc: BaseException) -> int | None:
    """
    El estado HTTP con que el proxy de salida RECHAZÓ el CONNECT, o None. (FISCAL-PROXY-01)

    Detrás de un proxy, el túnel hacia SUNAT se abre con CONNECT ANTES del TLS y
    antes de escribir la petición. Si el proxy no contesta 200, la biblioteca
    estándar cierra el socket y lanza `OSError('Tunnel connection failed: 403 …')`;
    urllib3 lo envuelve en SU `ProxyError` (aún no había conexión con el destino),
    luego en `MaxRetryError`, y requests lo entrega como `ProxyError`. Del sobre
    SOAP no salió un byte: el TLS con SUNAT ni siquiera empezó.

    Ninguna excepción tipada distingue este caso; la única señal es el texto del
    `OSError`. Por eso la regla es estricta y exige TODA la forma que producen
    las bibliotecas, no sólo el texto:

    - `requests.exceptions.ProxyError` cuyo primer argumento es un
      `MaxRetryError` con `reason` = `urllib3.exceptions.ProxyError` (o ese
      `ProxyError` de urllib3 directamente, que requests también propaga);
    - cuya causa es un `OSError` de tipo EXACTO (no una subclase como
      `ConnectionResetError`), sin `errno`, con un único argumento de texto, que
      es también el segundo argumento del `ProxyError` (así lo arma
      `urllib3.connection._wrap_proxy_error`);
    - cuyo texto completo es `Tunnel connection failed: <NNN>[ <frase>]`, con un
      estado de tres cifras entre 100 y 599 y FUERA de 2xx.

    Cualquier otra forma —un `ProxyError` sin estado, uno que envuelve un
    timeout o un corte, el mismo texto dentro de un `ProtocolError`— devuelve
    None, y el envío sigue siendo INCIERTO.
    """
    import requests
    from urllib3.exceptions import MaxRetryError
    from urllib3.exceptions import ProxyError as Urllib3ProxyError

    if not isinstance(exc, requests.exceptions.ProxyError) or not exc.args:
        return None
    inner = exc.args[0]
    if isinstance(inner, MaxRetryError):
        inner = inner.reason
    if not isinstance(inner, Urllib3ProxyError):
        return None
    cause = inner.__cause__
    if type(cause) is not OSError or cause.errno is not None:
        return None
    if len(inner.args) < 2 or inner.args[1] is not cause:
        return None
    if len(cause.args) != 1 or not isinstance(cause.args[0], str):
        return None
    match = _TUNNEL_REFUSED.fullmatch(cause.args[0])
    if match is None:
        return None
    status = int(match.group(1))
    if 200 <= status <= 299:
        return None
    return status


def _carries_fault(body: bytes) -> bool:
    """
    ¿Trae esta respuesta un SOAP Fault legible? (FISCAL-PROD-02, revisión de #176)

    SOAP 1.1 entrega los faults con HTTP 500. Mirar el estado antes que el cuerpo
    convertía un rechazo (2000–3999) o una excepción reintentable (0100–1999) en
    «incierto», y el comprobante quedaba varado. El 5xx sólo manda cuando el
    cuerpo no trae un fault que se pueda leer.
    """
    try:
        doc = parse_untrusted(body)
    except UntrustedXmlError:
        return False
    return any(e.tag.endswith('faultstring') for e in doc.iter())


class _TransportError(Exception):
    """
    Interno: la red no dejó una respuesta utilizable. Nunca es un rechazo.

    `never_sent` es True SÓLO cuando se puede DEMOSTRAR que la petición no llegó a
    transmitirse (un fallo en la fase de CONEXIÓN): entonces reintentar es seguro.
    Ante cualquier duda —un timeout de lectura, un corte tras enviar el cuerpo— es
    False: el resultado remoto queda INCIERTO y no se reintenta a ciegas (§16).
    """

    def __init__(self, message: str, *, never_sent: bool = False):
        super().__init__(message)
        self.never_sent = never_sent


class _SunatSoapClient:
    """
    Infraestructura SOAP compartida por envío y consulta.

    Comparten sobre WS-Security, POST acotado, hashing y lectura del CDR — pero
    NO comparten operación: cada subclase declara su propio contrato. El endpoint
    entra por el constructor y NUNCA desde una petición: un inquilino que pudiera
    elegir la URL de SUNAT tendría un SSRF servido.
    """

    def __init__(self, *, endpoint: str, ruc: str, sol_user: str, sol_password: str,
                 timeout: float = 60.0, environment: str | None = None):
        if not endpoint.startswith('https://'):
            raise ValueError('El endpoint fiscal debe ser HTTPS.')
        self._endpoint = endpoint
        #: El ambiente fiscal del endpoint (`beta`/`production`), cuando lo eligió
        #: `fiscal_config`. Quien envía compara con el del documento y se niega si
        #: no coinciden: un comprobante BETA nunca sale hacia producción ni al revés.
        self.environment = environment
        self._username = f'{ruc}{sol_user}'
        self._password = sol_password
        self._timeout = timeout

    def _envelope_skeleton(self) -> tuple[etree._Element, etree._Element]:
        """
        Devuelve (envelope, body) con la cabecera WS-Security ya puesta.

        Se construye con lxml y no con una plantilla de texto porque los datos
        que van dentro (nombre de archivo, base64, identificadores) son datos:
        interpolarlos en una cadena es cómo se inyecta XML. La contraseña entra
        aquí y no sale de aquí.
        """
        env = etree.Element(f'{{{SOAP_NS}}}Envelope', nsmap={
            'soapenv': SOAP_NS, 'ser': SERVICE_NS,
        })
        header = etree.SubElement(env, f'{{{SOAP_NS}}}Header')
        security = etree.SubElement(header, f'{{{WSSE_NS}}}Security',
                                    nsmap={'wsse': WSSE_NS})
        token = etree.SubElement(security, f'{{{WSSE_NS}}}UsernameToken')
        etree.SubElement(token, f'{{{WSSE_NS}}}Username').text = self._username
        etree.SubElement(token, f'{{{WSSE_NS}}}Password').text = self._password
        body = etree.SubElement(env, f'{{{SOAP_NS}}}Body')
        return env, body

    def _post(self, envelope: bytes, soap_action: str) -> tuple[bytes, int]:
        """
        POST del sobre, con lectura ACOTADA. Levanta `_TransportError` si la red
        no deja una respuesta utilizable o si la respuesta excede el tope.
        """
        import requests

        try:
            response = requests.post(
                self._endpoint, data=envelope,
                headers={'Content-Type': 'text/xml; charset=utf-8',
                         'SOAPAction': soap_action},
                timeout=self._timeout, stream=True,
            )
            # Lectura ACOTADA: la respuesta pesa kilobytes; no se carga a memoria
            # un cuerpo ilimitado. Se lee un byte de más para saber si excede el
            # tope, decodificando gzip si lo hubiera.
            with response:
                status_code = response.status_code
                body = response.raw.read(MAX_UNTRUSTED_XML_BYTES + 1, decode_content=True)
        except Exception as exc:  # noqa: BLE001 — cualquier fallo de red es incierto
            # Sólo un fallo ANTES de escribir la petición prueba que no se
            # transmitió (reintentar es seguro): ver `_provably_unsent`. Un
            # `ReadTimeout` o un corte tras enviar dejan el resultado INCIERTO (§16).
            refused = _refused_tunnel_status(exc)
            if refused is not None:
                # Sólo el estado entra en el mensaje: la frase del proxy y su URL
                # (que puede llevar usuario y clave) no se guardan.
                raise _TransportError(
                    f'{type(exc).__name__} al contactar con el servicio: el proxy de '
                    f'salida rechazó el túnel CONNECT (HTTP {refused}); la petición '
                    f'no se transmitió', never_sent=True) from exc
            never_sent = _provably_unsent(exc)
            raise _TransportError(
                f'{type(exc).__name__} al contactar con el servicio',
                never_sent=never_sent) from exc
        if len(body) > MAX_UNTRUSTED_XML_BYTES:
            # Se recibió respuesta (se transmitió): un cuerpo enorme no es «no
            # enviado». Incierto respecto de si SUNAT procesó, no seguro.
            raise _TransportError('Respuesta del servicio demasiado grande')
        return body, status_code

    #: Excepciones 0100-1999 que NO significan «no llegó»: SUNAT ya tiene el comprobante.
    #: Hoja «CódigosRetorno» de AjustesValidacionesCPEv20250421.xlsx (SUNAT):
    #: 1032 «El comprobante ya esta informado y se encuentra con estado anulado o
    #: rechazado»; 1033 «El comprobante fue registrado previamente con otros datos».
    #: Reenviar no lo resuelve: se reconcilia por su CDR (FP-4, seguimiento de #176 en
    #: docs/adr-fiscal-c22a1.md). Nunca se dan por rechazo: el CDR lo dirá.
    ALREADY_IN_SUNAT_CODES = frozenset({1032, 1033})

    @staticmethod
    def _classify(code: str, *, from_cdr: bool) -> ProviderOutcome:
        """
        Traduce un código de SUNAT. `from_cdr` cambia lo que se puede concluir.

        Rangos, según el Manual del programador y la hoja de códigos de retorno:
        0100-1999 excepción reintentable · 2000-3999 rechazo · 4000+ observación.
        Salvo 1032/1033 (`ALREADY_IN_SUNAT_CODES`): SUNAT ya lo registró, así que
        es incierto (se reconcilia), no reintentable.

        «ACEPTADA» EXIGE UN CDR. Un código 4000+ sólo significa «aceptada con
        observaciones» cuando viene DENTRO de una constancia de recepción: la
        constancia es la prueba de que SUNAT registró el comprobante. El mismo
        número llegando en un `faultstring`, sin constancia, no demuestra
        registro alguno — y afirmarlo pondría «ACEPTADA POR SUNAT» en una
        pantalla sobre un documento que quizá no existe para ellos.

        Sin CDR, un 4000+ es `UNKNOWN_RESPONSE`: hay que mirarlo, no celebrarlo.

        Un código que no encaje en ningún rango tampoco es rechazo: inventarse la
        semántica de un código desconocido convierte un error transitorio en un
        documento tirado a la basura.
        """
        if not code.isdigit():
            return ProviderOutcome.UNKNOWN_RESPONSE
        value = int(code)
        if value in _SunatSoapClient.ALREADY_IN_SUNAT_CODES:
            return ProviderOutcome.UNKNOWN_RESPONSE
        if 100 <= value <= 1999:
            return ProviderOutcome.TRANSPORT_ERROR
        if 2000 <= value <= 3999:
            return ProviderOutcome.REJECTED
        if value >= 4000:
            return (ProviderOutcome.ACCEPTED_WITH_OBSERVATION if from_cdr
                    else ProviderOutcome.UNKNOWN_RESPONSE)
        return ProviderOutcome.UNKNOWN_RESPONSE

    @staticmethod
    def _read_cdr(cdr_b64: str, **base) -> ProviderResult:
        """
        Interpreta el CDR: `ResponseCode` `0` es aceptado; con `cbc:Note`, con
        observaciones.

        Recibe el base64 crudo del `applicationResponse`/`content` y lo decodifica
        aquí, bajo la misma guarda que el ZIP y el XML: cualquier fallo (base64
        malformado, ZIP ilegible, XML rechazado) es UNKNOWN_RESPONSE, nunca una
        excepción que suba como 500.

        ES EL ÚNICO INTÉRPRETE DE CDR. Lo usan el envío (`sendBill`) y la consulta
        (`getStatusCdr`, `getStatus(ticket)`): un CDR significa lo mismo llegue por
        donde llegue (ERP-FISCAL-3 §23).
        """
        try:
            cdr_zip = base64.b64decode(cdr_b64)
        except Exception as exc:  # noqa: BLE001 — base64 externo no confiable
            return ProviderResult(
                outcome=ProviderOutcome.UNKNOWN_RESPONSE,
                safe_message=f'CDR ilegible: {type(exc).__name__}', **base,
            )
        try:
            name, xml = extract_cdr(cdr_zip)
            doc = parse_untrusted(xml)
        except Exception as exc:  # noqa: BLE001 — CDR/ZIP externo no confiable
            # El ZIP llegó de SUNAT aunque no se pueda abrir: se ENTREGA como
            # evidencia (revisión de #179). No hay CDR —`cdr_xml` queda vacío— y
            # nada de él decide un estado: sigue siendo UNKNOWN_RESPONSE.
            return ProviderResult(
                outcome=ProviderOutcome.UNKNOWN_RESPONSE,
                safe_message=f'CDR ilegible: {type(exc).__name__}', cdr_zip=cdr_zip, **base,
            )
        code = next((e.text for e in doc.iter() if e.tag.endswith('ResponseCode')), '')
        description = next(
            (e.text for e in doc.iter() if e.tag.endswith('Description')), '',
        )
        notes = tuple(
            _sanitize(e.text, limit=200) for e in doc.iter()
            if e.tag.endswith('}Note') and e.text
        )

        if code == '0':
            # `ResponseCode 0` con observaciones sigue siendo válido
            # tributariamente, pero hay datos reparables: se distingue para que
            # la pantalla pueda decirlo en vez de callarlo.
            outcome = (ProviderOutcome.ACCEPTED_WITH_OBSERVATION if notes
                       else ProviderOutcome.ACCEPTED)
        else:
            outcome = _SunatSoapClient._classify(code or '', from_cdr=True)

        return ProviderResult(
            outcome=outcome, response_code=code or '',
            safe_message=_sanitize(description or ''), notes=notes,
            cdr_xml=xml, cdr_filename=name, cdr_zip=cdr_zip, **base,
        )


class FiscalProvider:
    """
    Lo que el dominio necesita para ENVIAR, y nada más.

    Implementarla no exige hablar SOAP: un PSE con API REST encajaría igual, que
    es justamente el motivo de que esta clase exista.
    """

    def submit_invoice(self, *, filename: str, zip_bytes: bytes) -> ProviderResult:
        raise NotImplementedError


class FiscalConsultProvider:
    """
    Lo que el dominio necesita para CONSULTAR el CDR de un comprobante emitido.

    Contrato SEPARADO del envío (ERP-FISCAL-3 §13): consultar no emite. Un mismo
    proveedor concreto puede implementar ambas, pero el dominio pide una u otra
    según lo que vaya a hacer, nunca «una llamada genérica a SUNAT».
    """

    def get_document_cdr(self, *, issuer_ruc: str, document_type: str,
                         series: str, number: int) -> DocumentCdrResult:
        raise NotImplementedError


class SunatSoapProvider(_SunatSoapClient, FiscalProvider):
    """
    SUNAT `billService` por SOAP, con WS-Security UsernameToken.

    Envía (`sendBill`) y consulta el estado de procesos asíncronos por ticket
    (`getStatus`). La consulta de CDR de un comprobante emitido NO vive aquí:
    ésa es `billConsultService`, otro servicio y otro contrato.
    """

    def _envelope(self, filename: str, zip_bytes: bytes) -> bytes:
        env, body = self._envelope_skeleton()
        call = etree.SubElement(body, f'{{{SERVICE_NS}}}sendBill')
        etree.SubElement(call, 'fileName').text = filename
        etree.SubElement(call, 'contentFile').text = base64.b64encode(zip_bytes).decode()
        return etree.tostring(env, xml_declaration=True, encoding='UTF-8')

    def submit_invoice(self, *, filename: str, zip_bytes: bytes) -> ProviderResult:
        envelope = self._envelope(filename, zip_bytes)
        # La huella se calcula sobre el ZIP, no sobre el sobre: el sobre lleva la
        # contraseña dentro y su hash no debe existir en ninguna parte.
        request_hash = _sha(zip_bytes)
        try:
            body, status = self._post(envelope, 'urn:sendBill')
        except _TransportError as exc:
            # Sólo un fallo de CONEXIÓN prueba que el cuerpo no salió. Cualquier
            # otro —lectura, corte, respuesta enorme— es incierto (H-04).
            return ProviderResult(
                outcome=(ProviderOutcome.TRANSPORT_ERROR if exc.never_sent
                         else ProviderOutcome.TRANSPORT_UNKNOWN),
                safe_message=str(exc), request_sha256=request_hash,
            )
        return self._interpret(body, status, request_hash)

    def _interpret(self, body: bytes, status: int, request_hash: str) -> ProviderResult:
        """
        Traduce la respuesta de `sendBill` a un resultado del dominio.

        Ante la duda NUNCA se devuelve `REJECTED`. Un rechazo obliga a corregir y
        volver a emitir; darlo por bueno sobre una respuesta que no lo demuestra
        produciría documentos duplicados por una venta que sí se registró.
        """
        response_hash = _sha(body)
        base = {'request_sha256': request_hash, 'response_sha256': response_hash}

        if status >= 500 and not _carries_fault(body):
            # Hubo respuesta, luego hubo transmisión: un 5xx no prueba que SUNAT
            # no lo procesara (H-04).
            return ProviderResult(
                outcome=ProviderOutcome.TRANSPORT_UNKNOWN,
                safe_message=f'HTTP {status} del servicio', **base,
            )

        try:
            doc = parse_untrusted(body)
        except UntrustedXmlError:
            return ProviderResult(
                outcome=ProviderOutcome.UNKNOWN_RESPONSE,
                safe_message='La respuesta no es XML válido o fue rechazada', **base,
            )

        cdr_b64 = next(
            (e.text for e in doc.iter() if e.tag.endswith('applicationResponse')), None,
        )
        if cdr_b64:
            return self._read_cdr(cdr_b64, **base)

        fault = next((e.text for e in doc.iter() if e.tag.endswith('faultstring')), None)
        if fault is not None:
            code = next((e.text for e in doc.iter() if e.tag.endswith('faultcode')), '')
            # `soap-env:Client.3244` → el código numérico va tras el punto.
            numeric = (code or '').rsplit('.', 1)[-1]
            return ProviderResult(
                # Sin CDR: un fault no puede significar «aceptada».
                outcome=self._classify(numeric, from_cdr=False),
                response_code=numeric,
                safe_message=_sanitize(fault), **base,
            )

        return ProviderResult(
            outcome=ProviderOutcome.UNKNOWN_RESPONSE,
            safe_message='Respuesta sin CDR ni fault reconocible', **base,
        )

    # -- getStatus(ticket): fundación asíncrona para FISCAL-4 -----------------

    def get_ticket_status(self, *, ticket: str) -> TicketStatusResult:
        """
        Estado de un proceso asíncrono por ticket (Resumen Diario / Baja).

        Contrato reusable para FISCAL-4. Hoy no se emite ningún resumen, así que
        no hay tickets propios que consultar; existe y se prueba con mocks.
        """
        env, body = self._envelope_skeleton()
        call = etree.SubElement(body, f'{{{SERVICE_NS}}}getStatus')
        etree.SubElement(call, 'ticket').text = str(ticket)
        envelope = etree.tostring(env, xml_declaration=True, encoding='UTF-8')
        # El ticket no es secreto; sirve para correlacionar la consulta.
        request_hash = _sha(str(ticket).encode('utf-8'))
        try:
            resp, status = self._post(envelope, 'urn:getStatus')
        except _TransportError as exc:
            return TicketStatusResult(
                status=TicketStatus.TRANSPORT_ERROR,
                safe_message=str(exc), request_sha256=request_hash,
            )
        return self._interpret_ticket(resp, status, request_hash)

    def _interpret_ticket(self, body: bytes, status: int,
                          request_hash: str) -> TicketStatusResult:
        response_hash = _sha(body)
        base = {'request_sha256': request_hash, 'response_sha256': response_hash}
        if status >= 500 and not _carries_fault(body):
            return TicketStatusResult(
                status=TicketStatus.TRANSPORT_ERROR,
                safe_message=f'HTTP {status} del servicio', **base)
        try:
            doc = parse_untrusted(body)
        except UntrustedXmlError:
            return TicketStatusResult(
                status=TicketStatus.UNKNOWN_RESPONSE,
                safe_message='La respuesta no es XML válido', **base)

        fault = next((e.text for e in doc.iter() if e.tag.endswith('faultstring')), None)
        if fault is not None:
            code = next((e.text for e in doc.iter() if e.tag.endswith('faultcode')), '')
            # SUNAT ANSWERED (e.g. 0127 «El ticket no existe»): not a transport failure to retry in a
            # loop, but an answer somebody has to read. Not terminal either: a fault proves nothing about
            # the summary's verdict, so nothing is rejected by inference (FISCAL-SUMMARY-OPS).
            return TicketStatusResult(
                status=TicketStatus.UNKNOWN_RESPONSE,
                status_code=(code or '').rsplit('.', 1)[-1],
                safe_message=_sanitize(fault), **base)

        status_code = next(
            (e.text for e in doc.iter() if e.tag.endswith('statusCode')), '') or ''
        content = next(
            (e.text for e in doc.iter() if e.tag.endswith('content')), None)
        # Códigos oficiales: 0 procesó, 98 en proceso, 99 con errores. El CDR
        # llega en `content` con 0 (y con 99 para el resultado con errores).
        cdr = self._read_cdr(content, **base) if content else None
        if status_code == '0':
            estado = TicketStatus.COMPLETED
        elif status_code == '98':
            estado = TicketStatus.PROCESSING
        elif status_code == '99':
            estado = TicketStatus.ERROR
        else:
            estado = TicketStatus.UNKNOWN_RESPONSE
        return TicketStatusResult(
            status=estado, status_code=status_code, cdr=cdr,
            safe_message=_sanitize(next(
                (e.text for e in doc.iter()
                 if e.tag.endswith('statusMessage')), '') or ''),
            **base)

    # -- sendSummary: envío asíncrono de un Resumen Diario --------------------

    def send_summary(self, *, filename: str, zip_bytes: bytes) -> SummarySubmissionResult:
        """
        Envía un Resumen Diario. Devuelve un TICKET (no una aceptación).

        El ticket se consulta luego con `get_ticket_status`. Un fallo de red deja
        el envío INCIERTO: puede existir un ticket que no recibimos, así que el
        dominio no reenvía automáticamente (§49).
        """
        env, body = self._envelope_skeleton()
        call = etree.SubElement(body, f'{{{SERVICE_NS}}}sendSummary')
        etree.SubElement(call, 'fileName').text = filename
        etree.SubElement(call, 'contentFile').text = base64.b64encode(zip_bytes).decode()
        envelope = etree.tostring(env, xml_declaration=True, encoding='UTF-8')
        request_hash = _sha(zip_bytes)
        try:
            resp, status = self._post(envelope, 'urn:sendSummary')
        except _TransportError as exc:
            # Sólo un fallo demostrable de conexión es «no transmitido» (seguro);
            # cualquier otra cosa deja el envío INCIERTO (§11/§16).
            outcome = (SummaryOutcome.TRANSPORT_ERROR if exc.never_sent
                       else SummaryOutcome.TRANSPORT_UNKNOWN)
            return SummarySubmissionResult(
                outcome=outcome, safe_message=str(exc), request_sha256=request_hash)
        return self._interpret_summary(resp, status, request_hash)

    def _interpret_summary(self, body: bytes, status: int,
                           request_hash: str) -> SummarySubmissionResult:
        response_hash = _sha(body)
        base = {'request_sha256': request_hash, 'response_sha256': response_hash}
        if status >= 500 and not _carries_fault(body):
            # Hubo respuesta (se transmitió) pero el servidor erró: no sabemos si
            # llegó a encolar. INCIERTO, no «seguro reintentar».
            return SummarySubmissionResult(
                outcome=SummaryOutcome.TRANSPORT_UNKNOWN,
                safe_message=f'HTTP {status} del servicio', **base)
        try:
            doc = parse_untrusted(body)
        except UntrustedXmlError:
            return SummarySubmissionResult(
                outcome=SummaryOutcome.UNKNOWN_RESPONSE,
                safe_message='La respuesta no es XML válido', **base)

        fault = next((e.text for e in doc.iter() if e.tag.endswith('faultstring')), None)
        if fault is not None:
            # Un fault en el envío del resumen NO da ticket. No se reenvía a
            # ciegas: se conserva el código y el operador decide.
            code = next((e.text for e in doc.iter() if e.tag.endswith('faultcode')), '')
            return SummarySubmissionResult(
                outcome=SummaryOutcome.UNKNOWN_RESPONSE,
                status_code=(code or '').rsplit('.', 1)[-1],
                safe_message=_sanitize(fault), **base)

        ticket = next((e.text for e in doc.iter() if e.tag.endswith('ticket')), None)
        if ticket:
            return SummarySubmissionResult(
                outcome=SummaryOutcome.TICKET, ticket=ticket.strip(), **base)
        return SummarySubmissionResult(
            outcome=SummaryOutcome.UNKNOWN_RESPONSE,
            safe_message='Respuesta sin ticket reconocible', **base)


class SunatConsultProvider(_SunatSoapClient, FiscalConsultProvider):
    """
    SUNAT `billConsultService` por SOAP: `getStatusCdr`.

    Recupera el CDR de un comprobante YA emitido a partir de su identificador. Se
    usa para RECONCILIAR un envío cuyo resultado no conocemos con certeza (un
    timeout deja el estado incierto): consultar es un acto de lectura, no
    reenvía nada.
    """

    def get_document_cdr(self, *, issuer_ruc: str, document_type: str,
                         series: str, number: int) -> DocumentCdrResult:
        env, body = self._envelope_skeleton()
        call = etree.SubElement(body, f'{{{SERVICE_NS}}}getStatusCdr')
        etree.SubElement(call, 'rucComprobante').text = issuer_ruc
        etree.SubElement(call, 'tipoComprobante').text = document_type
        etree.SubElement(call, 'serieComprobante').text = series
        etree.SubElement(call, 'numeroComprobante').text = str(number)
        envelope = etree.tostring(env, xml_declaration=True, encoding='UTF-8')
        # La huella se calcula sobre el identificador (no secreto), NUNCA sobre el
        # sobre, que lleva la contraseña.
        request_hash = _sha(
            f'{issuer_ruc}-{document_type}-{series}-{number}'.encode('utf-8'))
        try:
            resp, status = self._post(envelope, 'urn:getStatusCdr')
        except _TransportError as exc:
            return DocumentCdrResult(
                outcome=ReconcileOutcome.TRANSPORT_ERROR,
                safe_message=str(exc), request_sha256=request_hash)
        return self._interpret_cdr(resp, status, request_hash)

    def _interpret_cdr(self, body: bytes, status: int,
                       request_hash: str) -> DocumentCdrResult:
        """
        Traduce `getStatusCdr` a un resultado de reconciliación.

        La verdad está en el CDR (`content`), no en el `statusCode`: el Manual del
        programador NO publica la tabla de códigos de `getStatusCdr`, así que NO
        se inventan sus significados. Si viene CDR, se lee con el mismo intérprete
        que `sendBill` (§23). Si no, el comprobante queda NO TERMINAL y se
        conserva el código crudo para mirarlo — jamás se concluye «no existe» ni
        se reenvía a ciegas (§24).
        """
        response_hash = _sha(body)
        base = {'request_sha256': request_hash, 'response_sha256': response_hash}
        if status in (401, 403) and not _carries_fault(body):
            # SUNAT's gateway answers a wrong user or Clave SOL with a bare 401
            # «Authentication Failed», before any SOAP: it says nothing about the
            # document, only that the credentials did not open the service.
            return DocumentCdrResult(
                outcome=ReconcileOutcome.AUTH_FAILED,
                safe_message=(f'SUNAT rechazó el usuario o la Clave SOL (HTTP {status}): '
                              'revisa las credenciales de la empresa. No se envió nada.'), **base)
        if status >= 500 and not _carries_fault(body):
            return DocumentCdrResult(
                outcome=ReconcileOutcome.TRANSPORT_ERROR,
                safe_message=f'HTTP {status} del servicio', **base)
        try:
            doc = parse_untrusted(body)
        except UntrustedXmlError:
            return DocumentCdrResult(
                outcome=ReconcileOutcome.UNKNOWN_RESPONSE,
                safe_message='La respuesta no es XML válido', **base)

        fault = next((e.text for e in doc.iter() if e.tag.endswith('faultstring')), None)
        if fault is not None:
            # Un fault en la consulta es SUNAT contestando, no un fallo de red;
            # pero sin tabla de códigos verificada no se concluye «no existe». Se
            # deja no terminal, con el código crudo, para que un humano lo mire.
            code = next((e.text for e in doc.iter() if e.tag.endswith('faultcode')), '')
            return DocumentCdrResult(
                outcome=ReconcileOutcome.UNKNOWN_RESPONSE,
                status_code=(code or '').rsplit('.', 1)[-1],
                safe_message=_sanitize(fault), **base)

        status_code = next(
            (e.text for e in doc.iter() if e.tag.endswith('statusCode')), '') or ''
        content = next(
            (e.text for e in doc.iter() if e.tag.endswith('content')), None)
        message = _sanitize(next(
            (e.text for e in doc.iter() if e.tag.endswith('statusMessage')), '') or '')

        if content:
            cdr = self._read_cdr(content, **base)
            return DocumentCdrResult(
                outcome=ReconcileOutcome.RESOLVED, status_code=status_code,
                safe_message=message, cdr=cdr, **base)

        return DocumentCdrResult(
            outcome=ReconcileOutcome.NOT_AVAILABLE, status_code=status_code,
            safe_message=message, **base)

"""
FISCAL-PROXY-01 — a CONNECT the egress proxy refused never carried the SOAP request.

Owner decision (2026-12-04): register as independent technical debt the false
«uncertain» status when the network filter proves it blocked the connection before
any data was transmitted, without altering R18. Only unequivocal technical evidence
classifies a send as provably not transmitted; any doubt keeps SUBMISSION_UNKNOWN.

Behind an HTTP CONNECT proxy the TLS tunnel to SUNAT is opened first. When the proxy
answers the CONNECT with anything but 200, the standard library closes the socket and
raises `OSError('Tunnel connection failed: <status> <reason>')` from
`HTTPConnection._tunnel`; urllib3 wraps it in its `ProxyError` (the connection never
reached the target), then `MaxRetryError`, and requests surfaces
`requests.exceptions.ProxyError`. Not a byte of the SOAP envelope existed on the wire:
TLS with SUNAT had not even started.

The exceptions below are built exactly as urllib3 and requests build them (urllib3's
own `_wrap_proxy_error`), and the live tests run a real local proxy.
"""
import socket
import ssl
import struct
import tempfile
import threading
from unittest import mock

from django.test import SimpleTestCase, override_settings

from store.fiscal.testing import self_signed_pem
from store.fiscal_services import submit_fiscal_document
from store.test_fiscal_prod02 import KEY, ON, RUC, _Base

ENDPOINT = 'https://e-beta.sunat.gob.pe/ol-ti-itcpfegem-beta/billService'
#: A proxy credential that must never reach a stored message.
PROXY_SECRET = 'proxy-s3cr3t'


def _tunnel_refused(code, reason='Forbidden'):
    """The chain urllib3 2.x + requests raise when the proxy refuses CONNECT."""
    from urllib3.connection import _wrap_proxy_error

    # `http.client.HTTPConnection._tunnel` (and urllib3's backports of it).
    refused = OSError(f'Tunnel connection failed: {code} {reason.strip()}')
    return _requests_proxy_error(_wrap_proxy_error(refused, 'http'))


def _requests_proxy_error(urllib3_error):
    """
    Raised the way the libraries raise it, so `__cause__`/`__context__` are real:
    `Retry.increment` does `raise MaxRetryError(...) from reason`, and
    `HTTPAdapter.send` does `raise ProxyError(e, request=request)` inside
    `except MaxRetryError as e` when `isinstance(e.reason, _ProxyError)`.
    """
    import requests
    from urllib3.exceptions import MaxRetryError

    try:
        try:
            raise MaxRetryError(None, '/ol-ti-itcpfegem-beta/billService', reason=urllib3_error) from urllib3_error
        except MaxRetryError as retry:
            raise requests.exceptions.ProxyError(retry)
    except requests.exceptions.ProxyError as exc:
        return exc


def _wrapped(cause):
    from urllib3.connection import _wrap_proxy_error

    return _requests_proxy_error(_wrap_proxy_error(cause, 'http'))


class _ProviderCase(SimpleTestCase):
    def provider(self, **kw):
        from store.fiscal.provider import SunatSoapProvider

        return SunatSoapProvider(endpoint=ENDPOINT, ruc=RUC, sol_user='MODDATOS', sol_password='moddatos', **kw)

    def send(self, exc):
        with mock.patch('requests.post', side_effect=exc):
            return self.provider().submit_invoice(filename='X.ZIP', zip_bytes=b'PK')


class ProxyRefusedTheTunnelTest(_ProviderCase):
    """CONNECT answered with a non-2xx status: provably not transmitted, retryable."""

    def test_connect_403_was_never_sent(self):
        from store.fiscal.provider import ProviderOutcome

        self.assertEqual(self.send(_tunnel_refused(403)).outcome, ProviderOutcome.TRANSPORT_ERROR)

    def test_connect_407_was_never_sent(self):
        from store.fiscal.provider import ProviderOutcome

        result = self.send(_tunnel_refused(407, 'Proxy Authentication Required'))
        self.assertEqual(result.outcome, ProviderOutcome.TRANSPORT_ERROR)

    def test_other_refusals_were_never_sent(self):
        from store.fiscal.provider import ProviderOutcome

        for code, reason in ((301, 'Moved Permanently'), (502, 'Bad Gateway'), (503, ''), (403, '')):
            with self.subTest(code=code, reason=reason):
                self.assertEqual(self.send(_tunnel_refused(code, reason)).outcome, ProviderOutcome.TRANSPORT_ERROR)

    def test_the_reason_is_recorded_without_the_proxy_text(self):
        result = self.send(_tunnel_refused(407, f'Proxy Authentication Required {PROXY_SECRET}'))
        self.assertIn('407', result.safe_message)
        self.assertIn('CONNECT', result.safe_message)
        self.assertNotIn(PROXY_SECRET, result.safe_message)
        self.assertNotIn('moddatos', result.safe_message)
        self.assertLessEqual(len(result.safe_message), 500)

    def test_the_summary_send_uses_the_same_rule(self):
        from store.fiscal.provider import SummaryOutcome

        with mock.patch('requests.post', side_effect=_tunnel_refused(403)):
            result = self.provider().send_summary(filename='X.ZIP', zip_bytes=b'PK')
        self.assertEqual(result.outcome, SummaryOutcome.TRANSPORT_ERROR)


class AnythingElseThroughTheProxyStaysUncertainTest(_ProviderCase):
    """Without unequivocal evidence of a refused CONNECT, the send stays uncertain."""

    def assert_uncertain(self, exc):
        from store.fiscal.provider import ProviderOutcome

        result = self.send(exc)
        self.assertEqual(result.outcome, ProviderOutcome.TRANSPORT_UNKNOWN)
        self.assertNotIn('CONNECT', result.safe_message)

    def test_a_proxy_error_wrapping_a_read_timeout(self):
        from urllib3.exceptions import ReadTimeoutError

        self.assert_uncertain(_wrapped(ReadTimeoutError(None, ENDPOINT, 'Read timed out. (read timeout=60)')))

    def test_a_proxy_error_wrapping_a_reset(self):
        self.assert_uncertain(_wrapped(ConnectionResetError(54, 'Connection reset by peer')))

    def test_a_reset_that_happens_to_carry_the_tunnel_text(self):
        """Only the exact `OSError` `_tunnel` raises counts, never a subclass."""
        self.assert_uncertain(_wrapped(ConnectionResetError('Tunnel connection failed: 403 Forbidden')))

    def test_an_oserror_with_an_errno(self):
        self.assert_uncertain(_wrapped(OSError(13, 'Tunnel connection failed: 403 Forbidden')))

    def test_a_generic_proxy_error_without_a_tunnel_status(self):
        import requests

        self.assert_uncertain(requests.exceptions.ProxyError('proxy'))
        self.assert_uncertain(_wrapped(OSError('Unable to connect')))

    def test_a_2xx_answer_to_connect_is_not_a_refusal(self):
        self.assert_uncertain(_tunnel_refused(200, 'Connection established'))
        self.assert_uncertain(_tunnel_refused(204, 'No Content'))

    def test_a_malformed_status(self):
        for text in ('Tunnel connection failed: abc Forbidden', 'Tunnel connection failed: 4033 Forbidden',
                     'Tunnel connection failed: 999 Weird', 'Tunnel connection failed:403 Forbidden',
                     'xTunnel connection failed: 403 Forbidden', 'Tunnel connection failed: 403 Forbidden\nmore'):
            with self.subTest(text=text):
                self.assert_uncertain(_wrapped(OSError(text)))

    def test_the_tunnel_text_outside_a_proxy_error(self):
        """The same text after the tunnel was up arrives as a ProtocolError: uncertain."""
        import requests
        from urllib3.exceptions import MaxRetryError, ProtocolError

        refused = OSError('Tunnel connection failed: 403 Forbidden')
        aborted = ProtocolError('Connection aborted.', refused)
        self.assert_uncertain(requests.exceptions.ConnectionError(MaxRetryError(None, '/', reason=aborted)))
        self.assert_uncertain(refused)

    def test_a_proxy_error_without_the_retry_wrapper(self):
        """requests also raises ProxyError(urllib3 ProxyError) directly; same rule, same shape."""
        import requests
        from urllib3.connection import _wrap_proxy_error

        self.assert_uncertain(requests.exceptions.ProxyError(
            _wrap_proxy_error(ConnectionResetError(54, 'reset'), 'http')))


class OneAttemptPerSendTest(SimpleTestCase):
    """
    The refusal rule reads `MaxRetryError.reason`, which is only the LAST attempt. It is sound only while every send
    is ONE attempt: `requests.post` with requests' default `Retry(0, read=False)`. With a retrying adapter, a first
    POST could be delivered, answered 503 and retried; a refused tunnel on the retry would then hide a delivered
    document. If this test fails, the rule in `_refused_tunnel_status` must be revisited first (review of #491).
    """

    def test_the_provider_sends_with_plain_requests_post_and_no_retry_adapter(self):
        import inspect
        import io
        import tokenize

        from store.fiscal import provider

        # Code names only: comments and docstrings may mention them.
        names = {tok.string for tok in tokenize.generate_tokens(io.StringIO(inspect.getsource(provider)).readline)
                 if tok.type == tokenize.NAME}
        for forbidden in ('HTTPAdapter', 'Retry', 'Session', 'max_retries', 'mount'):
            self.assertNotIn(forbidden, names, forbidden)
        self.assertIn('requests.post(', inspect.getsource(provider.SunatSoapProvider._post))


class ProxyItselfUnreachableIsUnchangedTest(_ProviderCase):
    """R18 already proves these unsent (`NewConnectionError` in the chain): unchanged."""

    def test_a_refused_connection_to_the_proxy(self):
        from urllib3.connection import HTTPConnection
        from urllib3.exceptions import NewConnectionError

        from store.fiscal.provider import ProviderOutcome

        error = NewConnectionError(HTTPConnection('127.0.0.1', 9), 'Failed to establish a new connection')
        self.assertEqual(self.send(_wrapped(error)).outcome, ProviderOutcome.TRANSPORT_ERROR)

    def test_a_proxy_name_that_does_not_resolve(self):
        from urllib3.connection import HTTPConnection
        from urllib3.exceptions import NameResolutionError

        from store.fiscal.provider import ProviderOutcome

        error = NameResolutionError('proxy.invalid', HTTPConnection('proxy.invalid', 3128), socket.gaierror(8, 'x'))
        self.assertEqual(self.send(_wrapped(error)).outcome, ProviderOutcome.TRANSPORT_ERROR)


# ---------------------------------------------------------------------------
# Against a real local proxy: what urllib3 actually raises.
# ---------------------------------------------------------------------------

class _LocalProxy:
    """A local CONNECT proxy whose `answer(conn, request)` decides what happens."""

    def __init__(self, answer):
        self.requests = []
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(('127.0.0.1', 0))
        self._sock.listen(5)
        self.port = self._sock.getsockname()[1]

        def serve():
            while True:
                try:
                    conn, _ = self._sock.accept()
                except OSError:
                    return
                threading.Thread(target=self._handle, args=(conn, answer), daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()

    def _handle(self, conn, answer):
        data = b''
        while b'\r\n\r\n' not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        self.requests.append(data)
        answer(conn)

    def close(self):
        self._sock.close()


def _refuse(status):
    def answer(conn):
        conn.sendall(f'HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'.encode())
        conn.close()
    return answer


def _open_tunnel_then_reset(files):
    """Answers 200, terminates TLS itself, reads the request, then resets."""
    key, cert = self_signed_pem(RUC)
    for data in (cert, key):
        handle = tempfile.NamedTemporaryFile(suffix='.pem')
        handle.write(data)
        handle.flush()
        files.append(handle)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(files[0].name, files[1].name)

    def answer(conn):
        conn.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
        try:
            tls = context.wrap_socket(conn, server_side=True)
            tls.recv(65536)
            tls.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
            tls.close()
        except (OSError, ssl.SSLError):
            conn.close()
    return answer


class RealProxyTest(_ProviderCase):
    def through(self, answer, *, insecure=False):
        import requests

        proxy = _LocalProxy(answer)
        self.addCleanup(proxy.close)
        real = requests.post
        extra = {'proxies': {'https': f'http://user:{PROXY_SECRET}@127.0.0.1:{proxy.port}'}}
        if insecure:
            extra['verify'] = False
        with mock.patch('requests.post', side_effect=lambda *a, **kw: real(*a, **extra, **kw)):
            result = self.provider(timeout=3).submit_invoice(filename='X.ZIP', zip_bytes=b'PK')
        return result, proxy

    def test_a_real_403_to_connect_was_never_sent(self):
        from store.fiscal.provider import ProviderOutcome

        result, proxy = self.through(_refuse('403 Forbidden'))
        self.assertEqual(result.outcome, ProviderOutcome.TRANSPORT_ERROR)
        self.assertEqual(len(proxy.requests), 1)
        self.assertTrue(proxy.requests[0].startswith(b'CONNECT e-beta.sunat.gob.pe:443 '))
        self.assertNotIn(b'sendBill', proxy.requests[0])
        self.assertNotIn(PROXY_SECRET, result.safe_message)

    def test_a_real_407_to_connect_was_never_sent(self):
        from store.fiscal.provider import ProviderOutcome

        result, _ = self.through(_refuse('407 Proxy Authentication Required'))
        self.assertEqual(result.outcome, ProviderOutcome.TRANSPORT_ERROR)

    def test_a_reset_after_the_tunnel_was_up_stays_uncertain(self):
        from store.fiscal.provider import ProviderOutcome

        files = []
        self.addCleanup(lambda: [handle.close() for handle in files])
        result, _ = self.through(_open_tunnel_then_reset(files), insecure=True)
        self.assertEqual(result.outcome, ProviderOutcome.TRANSPORT_UNKNOWN)


@override_settings(**ON)
class TheDocumentAndItsAttemptTest(_Base):
    """In the domain: a refused CONNECT is SUBMISSION_ERROR (retryable), recorded on the attempt."""

    def submit(self, exc):
        from store.fiscal.provider import SunatSoapProvider

        provider = SunatSoapProvider(endpoint=ENDPOINT, ruc=RUC, sol_user='MODDATOS', sol_password='moddatos')
        with mock.patch('requests.post', side_effect=exc):
            return submit_fiscal_document(self.signed(self.order()), provider)

    def test_a_refused_connect_is_a_retryable_submission_error(self):
        from store.models import FiscalDocumentStatus

        document = self.submit(_tunnel_refused(403, f'Forbidden {PROXY_SECRET}'))
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_ERROR)
        attempt = document.attempts.get()
        self.assertIsNotNone(attempt.finished_at)
        self.assertIn('403', attempt.safe_message)
        self.assertIn('CONNECT', attempt.safe_message)
        for secret in (PROXY_SECRET, 'moddatos', KEY.decode()[:40]):
            self.assertNotIn(secret, attempt.safe_message)

    def test_an_ambiguous_proxy_error_stays_submission_unknown(self):
        from urllib3.exceptions import ReadTimeoutError

        from store.models import FiscalDocumentStatus

        document = self.submit(_wrapped(ReadTimeoutError(None, ENDPOINT, 'Read timed out.')))
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)

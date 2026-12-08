"""
TRADE-IN VALUATION PRO · Phase 5c — the public status of a trade-in quote (docs/adr-trade-in-valuation.md §9).

What these tests hold: the QR of an issued revision opens `GET /api/trade-in/status/<token>/` with no session; the
token is the revision's `public_uid` plus a MAC under a key of its own; the answer says only the company's name, the
number and revision, the state (VENCIDA derived before the cron, REEMPLAZADA for an older revision) and the exact
validity — never an amount, the device, an identifier, the customer, an internal estimate or a database id; a
forged, altered, foreign, unissued or switched-off token answers the same 404, byte for byte; the route is throttled
per address, session or not; reading writes nothing; the three papers carry the QR of their own revision.
"""
import base64
import hashlib
import hmac
import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from store import trade_in_quote_documents as documents
from store.models import AdminAuditLog, Company, TradeInQuote
from store.test_trade_in_quote_documents import DocumentsBase, papers

PUBLIC = '/api/trade-in/status/'
NOT_FOUND = {'detail': 'No encontrado.'}


def token_with_key(uid: str, prefix: bytes) -> str:
    key = hashlib.sha256(prefix + settings.SECRET_KEY.encode('utf-8')).digest()
    mac = hmac.new(key, bytes.fromhex(uid), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(bytes.fromhex(uid) + mac).rstrip(b'=').decode('ascii')


class PublicBase(DocumentsBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.anon = APIClient()

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def token(self, quote_id) -> str:
        from store import trade_in_quote_public as public

        return public.token_for(TradeInQuote.objects.get(pk=quote_id))

    def status_of(self, token, client=None, **extra):
        return (client or self.anon).get(f'{PUBLIC}{token}/', **extra)


class PublicStatusTest(PublicBase):
    def test_an_issued_quote_shows_only_company_number_state_and_validity(self):
        check = self.clear_check()
        issued = self.issued(check=check, data={'offered_value': '800.00', 'adjustment_reason': 'Rayón profundo'})
        res = self.status_of(self.token(issued['id']))

        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body, {
            'company': {'name': 'Evaluaciones A'},
            'quote': {'number': 'CRE-000001', 'status': 'valid', 'status_label': 'Vigente',
                      'valid_until': body['quote']['valid_until'],
                      'valid_until_display': issued['valid_until_display']},
        })
        row = TradeInQuote.objects.get(pk=issued['id'])
        self.assertEqual(timezone.datetime.fromisoformat(body['quote']['valid_until']), row.valid_until)
        text = res.content.decode()
        for hidden in ('800.00', '850.00', '1000.00', '1200.00', '1777.77', '111.11', '222.22', 'Rayón',
                       check.imei_last4, check.imei_digest, 'Cliente', '45678912', 'Centro', 'Modelo X 12',
                       'Marca Uno', row.public_uid, 'APTO', '"id"', 'PEN'):
            self.assertNotIn(hidden, text, hidden)

    def test_the_answer_is_private_uncached_and_never_indexed(self):
        res = self.status_of(self.token(self.issued()['id']))
        self.assertEqual(res.status_code, 200)
        missing = self.status_of('x' * 43)
        for response in (res, missing):
            with self.subTest(code=response.status_code):
                self.assertIn('no-store', response['Cache-Control'])
                self.assertEqual(response['Referrer-Policy'], 'no-referrer')
                self.assertEqual(response['X-Robots-Tag'], 'noindex, nofollow')

    def test_the_state_follows_the_revision_and_expiry_is_derived_before_the_cron(self):
        created = self.quote()
        self.act(created['id'], 'issue')
        token = self.token(created['id'])
        later = timezone.now() + timedelta(hours=97)
        with mock.patch('django.utils.timezone.now', return_value=later):
            self.assertEqual(TradeInQuote.objects.get(pk=created['id']).status, 'issued')
            quote = self.status_of(token).json()['quote']
            self.assertEqual((quote['status'], quote['status_label']), ('expired', 'Vencida'))
            call_command('expire_trade_in_quotes', stdout=StringIO())
            self.assertEqual(self.status_of(token).json()['quote']['status'], 'expired')

    def test_an_older_revision_says_superseded_and_the_new_one_opens_only_once_issued(self):
        created = self.quote()
        self.act(created['id'], 'issue')
        first = self.token(created['id'])
        revised = self.act(created['id'], 'revise')
        second = self.token(revised['id'])
        self.assertNotEqual(first, second)

        old = self.status_of(first).json()['quote']
        self.assertEqual((old['number'], old['status'], old['status_label']),
                         ('CRE-000001', 'superseded', 'Reemplazada'))
        self.assertEqual(self.status_of(second).status_code, 404)
        if revised['status'] == 'pending_approval':
            self.act(revised['id'], 'approve', user=self.approver)
        self.act(revised['id'], 'issue')
        quote = self.status_of(second).json()['quote']
        self.assertEqual((quote['number'], quote['status']), ('CRE-000001-R2', 'valid'))

    def test_the_customers_answer_is_shown_as_a_state(self):
        accepted, declined = self.issued(), self.issued()
        self.act(accepted['id'], 'accept', decision_channel='presencial')
        self.act(declined['id'], 'decline')
        for quote_id, expected in ((accepted['id'], ('accepted', 'Aceptada')),
                                   (declined['id'], ('declined', 'No aceptada'))):
            with self.subTest(expected=expected):
                quote = self.status_of(self.token(quote_id)).json()['quote']
                self.assertEqual((quote['status'], quote['status_label']), expected)

    def test_reading_writes_nothing(self):
        issued = self.issued()
        token = self.token(issued['id'])
        before = (AdminAuditLog.objects.count(),
                  TradeInQuote.objects.filter(pk=issued['id']).values_list('updated_at', 'status').get())
        for _n in range(3):
            self.assertEqual(self.status_of(token).status_code, 200)
        self.status_of('y' * 43)
        self.assertEqual(before, (AdminAuditLog.objects.count(),
                                  TradeInQuote.objects.filter(pk=issued['id'])
                                  .values_list('updated_at', 'status').get()))


class NotFoundParityTest(PublicBase):
    def test_every_token_that_does_not_open_a_paper_answers_the_same_404(self):
        issued = self.issued()
        good = self.token(issued['id'])
        row = TradeInQuote.objects.get(pk=issued['id'])
        not_issued = self.quote()                           # approved, never issued
        superseded_unissued = self.quote()
        self.act(superseded_unissued['id'], 'revise')       # superseded without ever being issued
        flipped = ('A' if good[5] != 'A' else 'B')
        # The last character of 43 carries two unused bits: another character decodes to the same bytes.
        alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
        alias = good[:-1] + alphabet[alphabet.index(good[-1]) ^ 1]
        self.assertEqual(base64.urlsafe_b64decode(alias + '='), base64.urlsafe_b64decode(good + '='))
        candidates = {
            'short': 'abc',
            'long': good + 'A',
            'not base64': '!' * 43,
            'random': 'Q' * 43,
            'altered': good[:5] + flipped + good[6:],
            'non-canonical': alias,
            'repair tracking key': token_with_key(row.public_uid, b'repair-tracking-link|'),
            'raw uid': row.public_uid,
            'approved, not issued': self.token(not_issued['id']),
            'superseded, never issued': self.token(superseded_unissued['id']),
        }
        bodies = set()
        for name, token in candidates.items():
            with self.subTest(name=name):
                res = self.status_of(token)
                self.assertEqual(res.status_code, 404, res.content)
                self.assertEqual(res.json(), NOT_FOUND)
                bodies.add(res.content)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(self.status_of(good).status_code, 200)

    def test_a_switched_off_company_has_no_public_page(self):
        token = self.token(self.issued()['id'])
        Company.objects.filter(pk=self.company.pk).update(is_active=False)
        res = self.status_of(token)
        self.assertEqual((res.status_code, res.json()), (404, NOT_FOUND))

    def test_a_session_or_a_company_selector_changes_nothing(self):
        token = self.token(self.issued()['id'])
        plain = self.status_of(token).json()
        stranger = APIClient()
        stranger.force_authenticate(self.stranger)
        self.assertEqual(stranger.get(f'{PUBLIC}{token}/', {'company': self.other.pk}).json(), plain)
        self.assertEqual(plain['company'], {'name': 'Evaluaciones A'})
        self.assertNotIn('Evaluaciones B', json.dumps(plain))

    def test_the_token_is_deterministic_and_under_its_own_key(self):
        from store import trade_in_quote_public as public

        row = TradeInQuote.objects.get(pk=self.issued()['id'])
        token = public.token_for(row)
        self.assertEqual(len(token), 43)
        self.assertEqual(token, public.token_for(row))
        self.assertEqual(token, token_with_key(row.public_uid, b'trade-in-quote-status|'))
        self.assertNotEqual(token, token_with_key(row.public_uid, b'repair-tracking-link|'))
        self.assertEqual(public.resolve(token).pk, row.pk)


class ThrottleTest(PublicBase):
    def test_the_route_has_its_own_budget_per_address(self):
        from store.throttles import TradeInQuoteStatusThrottle

        token = self.token(self.issued()['id'])
        with mock.patch.dict(TradeInQuoteStatusThrottle.THROTTLE_RATES, {'trade_in_quote_status': '2/min'}):
            cache.clear()
            # Unknown tokens spend the same budget: guessing is throttled too.
            codes = [self.status_of('Z' * 43).status_code, self.status_of(token).status_code,
                     self.status_of(token).status_code]
            other_address = self.status_of(token, REMOTE_ADDR='203.0.113.9').status_code
            signed_in = APIClient()
            signed_in.force_login(self.reader)          # a real session cookie, as a browser would send it
            with_session = self.status_of(token, client=signed_in)
            other_method = self.anon.post(f'{PUBLIC}{token}/', {}, REMOTE_ADDR='203.0.113.10')
        self.assertEqual(codes, [404, 200, 429])
        # The throttle's 429 and a refused method carry the route's private headers too.
        for response in (with_session, other_method):
            with self.subTest(code=response.status_code):
                self.assertIn('no-store', response['Cache-Control'])
                self.assertEqual(response['Referrer-Policy'], 'no-referrer')
                self.assertEqual(response['X-Robots-Tag'], 'noindex, nofollow')
        self.assertEqual(other_method.status_code, 405)
        with_session = with_session.status_code
        self.assertEqual(other_address, 200)
        self.assertEqual(with_session, 429)

    def test_the_configured_budget_is_a_real_one(self):
        self.assertEqual(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['trade_in_quote_status'], '30/min')


@override_settings(FRONTEND_URL='https://tienda.example.test/')
class PaperQrTest(PublicBase):
    def test_every_paper_carries_the_qr_of_its_own_revision(self):
        issued = self.issued()
        token = self.token(issued['id'])
        url = f'https://tienda.example.test/cotizacion-equipo/{token}'
        ctx = documents.build_context(TradeInQuote.objects.get(pk=issued['id']))
        self.assertEqual(ctx['public_url'], url)
        self.assertTrue(ctx['qr_png'].startswith(b'\x89PNG'))

        out = papers(issued['id'])
        self.assertIn(url.encode('utf-8'), out['escpos'])
        for kind in ('a4', 'ticket80'):
            with self.subTest(kind=kind):
                self.assertIn(b'/Subtype /Image', out[kind])
        # The QR leads to the page: the token in it opens this revision.
        self.assertEqual(self.status_of(url.rsplit('/', 1)[1]).json()['quote']['number'], 'CRE-000001')

    def test_without_the_qr_the_paper_has_no_image(self):
        # A guard on the test above: these papers have no logo, so the image IS the QR.
        issued = self.issued()
        ctx = documents.build_context(TradeInQuote.objects.get(pk=issued['id']))
        self.assertIsNone(ctx['logo_png'])
        bare = {**ctx, 'qr_png': None, 'public_url': ''}
        self.assertNotIn(b'/Subtype /Image', documents.ticket_pdf_from_ctx(bare))
        from store import document_layout

        self.assertNotIn(b'/Subtype /Image', document_layout.render_a4(documents.quote_document(bare)))
        self.assertNotIn(b'cotizacion-equipo', documents.escpos_from_ctx(bare))

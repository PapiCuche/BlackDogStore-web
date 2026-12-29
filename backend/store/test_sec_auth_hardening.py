"""
SEC-AUTH-01 · hardening of the ways into an account.

What these tests hold:

  * the limits on registering, coupons, verification, recovery and Google
    sign-in count a caller by address WITH or without a session, and the limit
    on writing a review counts the signed-in account;
  * a recovery link is spent once, even when two requests present it at the
    same moment, and setting a new password — by a link or from the account —
    spends every other recovery link of that account;
  * an account cannot be registered without an e-mail address;
  * the web login and registration refuse a request that a browser sent from
    another site; a request without `Origin` (the app, scripts) is unaffected;
  * production asks for e-mail verification unless it is told otherwise.
"""
import json
import os
import subprocess
import sys
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models.query import QuerySet
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from store import throttles
from store.models import AccountToken
from store.test_production_settings import BACKEND_DIR, PRODUCTION

User = get_user_model()

PASSWORD = 'Una-clave-larga-91'
NEW_PASSWORD = 'Otra-clave-larga-73'


def _register_payload(username, email='ana@example.invalid'):
    data = {
        'username': username, 'first_name': 'Ana', 'last_name': 'Torres',
        'password': PASSWORD, 'password_confirm': PASSWORD,
    }
    if email is not None:
        data['email'] = email
    return data


# --- 1. Limits that also count a caller with a session ----------------------

class ThrottlesCountSignedInCallersTest(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='secauth_signed', email='signed@example.invalid', password=PASSWORD,
        )

    def _signed_in(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        return client

    def test_every_open_door_limit_has_a_bucket_for_a_signed_in_request(self):
        factory = APIRequestFactory()
        for throttle_class in (
            throttles.RegisterThrottle,
            throttles.CouponThrottle,
            throttles.ResendVerificationThrottle,
            throttles.VerifyEmailCodeThrottle,
            throttles.PasswordResetRequestThrottle,
            throttles.PasswordResetConfirmThrottle,
            throttles.GoogleSignInThrottle,
            throttles.ReviewCreateThrottle,
        ):
            with self.subTest(throttle=throttle_class.__name__):
                request = Request(factory.post('/', REMOTE_ADDR='203.0.113.7'))
                request.user = self.user
                self.assertIsNotNone(
                    throttle_class().get_cache_key(request, None),
                    f'{throttle_class.__name__} no cuenta a quien llega con sesión',
                )

    def test_registering_with_a_session_is_still_limited(self):
        client = self._signed_in()
        statuses = [
            client.post('/api/auth/register/', {}, format='json').status_code
            for _ in range(7)
        ]
        self.assertIn(429, statuses, str(statuses))

    def test_writing_reviews_is_limited_per_account(self):
        client = self._signed_in()
        statuses = [
            client.post('/api/reviews/', {}, format='json').status_code
            for _ in range(7)
        ]
        self.assertIn(429, statuses, str(statuses))

    def test_validating_coupons_with_a_session_is_still_limited(self):
        client = self._signed_in()
        statuses = [
            client.post('/api/coupons/validate/', {'code': 'NOEXISTE'}, format='json').status_code
            for _ in range(22)
        ]
        self.assertIn(429, statuses, str(statuses))

    def test_the_anonymous_limit_on_registering_still_holds(self):
        client = APIClient()
        statuses = [
            client.post('/api/auth/register/', {}, format='json').status_code
            for _ in range(7)
        ]
        self.assertIn(429, statuses, str(statuses))


# --- 2. Recovery links: once, and all of them when the password changes -----

class RecoveryLinksAreSingleUseTest(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='secauth_reset', email='reset@example.invalid', password=PASSWORD,
        )

    def _issue(self):
        raw, _ = AccountToken.make(self.user, AccountToken.PURPOSE_PASSWORD_RESET, ttl_hours=1)
        return raw

    def _reset(self, raw, password=NEW_PASSWORD):
        return APIClient().post(
            '/api/auth/password-reset/confirm/',
            {'token': raw, 'new_password': password}, format='json',
        )

    def test_a_link_read_twice_at_the_same_moment_is_spent_once(self):
        """
        Both requests read the row before either marks it: the second one must
        still find it spent when it tries to mark it.
        """
        raw = self._issue()
        real_get = QuerySet.get

        def read_then_lose_the_race(queryset, *args, **kwargs):
            found = real_get(queryset, *args, **kwargs)
            if queryset.model is AccountToken:
                # The other request marks it between this read and this write.
                AccountToken.objects.filter(pk=found.pk).update(used_at=timezone.now())
            return found

        with mock.patch.object(QuerySet, 'get', autospec=True, side_effect=read_then_lose_the_race):
            with self.assertRaisesMessage(ValueError, 'Este token ya fue utilizado.'):
                AccountToken.consume(raw, AccountToken.PURPOSE_PASSWORD_RESET)

    def test_the_known_refusals_keep_their_words(self):
        with self.assertRaisesMessage(ValueError, 'Token inválido.'):
            AccountToken.consume('no-existe', AccountToken.PURPOSE_PASSWORD_RESET)

        raw = self._issue()
        AccountToken.objects.filter(token_hash__isnull=False).update(
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        with self.assertRaisesMessage(ValueError, 'El token ha expirado.'):
            AccountToken.consume(raw, AccountToken.PURPOSE_PASSWORD_RESET)

        raw = self._issue()
        AccountToken.consume(raw, AccountToken.PURPOSE_PASSWORD_RESET)
        with self.assertRaisesMessage(ValueError, 'Este token ya fue utilizado.'):
            AccountToken.consume(raw, AccountToken.PURPOSE_PASSWORD_RESET)

    def test_resetting_with_one_link_spends_the_others(self):
        first, second = self._issue(), self._issue()

        self.assertEqual(self._reset(first).status_code, 200)

        refused = self._reset(second, password='Tercera-clave-larga-55')
        self.assertEqual(refused.status_code, 400, refused.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_changing_the_password_spends_every_recovery_link(self):
        raw = self._issue()
        client = APIClient()
        client.force_authenticate(user=self.user)
        changed = client.post(
            '/api/auth/change-password/',
            {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}, format='json',
        )
        self.assertEqual(changed.status_code, 200, changed.data)

        refused = self._reset(raw, password='Tercera-clave-larga-55')
        self.assertEqual(refused.status_code, 400, refused.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_other_kinds_of_link_are_left_alone(self):
        raw_verify, _ = AccountToken.make(
            self.user, AccountToken.PURPOSE_EMAIL_VERIFICATION, ttl_hours=24,
        )
        self.assertEqual(self._reset(self._issue()).status_code, 200)
        AccountToken.consume(raw_verify, AccountToken.PURPOSE_EMAIL_VERIFICATION)


# --- 3. An account has an address --------------------------------------------

class RegistrationNeedsAnAddressTest(TestCase):

    def setUp(self):
        cache.clear()

    def test_without_email_nothing_is_created(self):
        response = APIClient().post(
            '/api/auth/register/', _register_payload('secauth_noemail', email=None), format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('email', response.data)
        self.assertFalse(User.objects.filter(username='secauth_noemail').exists())

    def test_a_blank_email_is_refused_too(self):
        response = APIClient().post(
            '/api/auth/register/', _register_payload('secauth_blank', email='  '), format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('email', response.data)
        self.assertFalse(User.objects.filter(username='secauth_blank').exists())


# --- 4. Web login and registration refuse another site's browser -------------

TRUSTED = 'https://tienda.example'


@override_settings(CSRF_TRUSTED_ORIGINS=[TRUSTED], REQUIRE_EMAIL_VERIFICATION=False)
class ForeignOriginIsRefusedTest(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='secauth_login', email='login@example.invalid', password=PASSWORD,
        )

    def _login(self, **headers):
        return APIClient().post(
            '/api/auth/login/', {'username': 'secauth_login', 'password': PASSWORD},
            format='json', **headers,
        )

    def _register(self, username, **headers):
        return APIClient().post(
            '/api/auth/register/', _register_payload(username, f'{username}@example.invalid'),
            format='json', **headers,
        )

    def test_login_from_a_foreign_site_is_refused_and_signs_nobody_in(self):
        for origin in ('https://otro-sitio.example', 'null', 'http://tienda.example'):
            with self.subTest(origin=origin):
                cache.clear()
                response = self._login(HTTP_ORIGIN=origin)
                self.assertEqual(response.status_code, 403)
                self.assertNotIn('blackdog_access', response.cookies)
                self.assertNotIn('blackdog_refresh', response.cookies)

    def test_login_from_the_shop_its_own_host_or_without_origin_works(self):
        for headers in ({'HTTP_ORIGIN': TRUSTED}, {'HTTP_ORIGIN': 'http://testserver'}, {}):
            with self.subTest(headers=headers):
                cache.clear()
                response = self._login(**headers)
                self.assertEqual(response.status_code, 200, response.data)

    def test_registering_from_a_foreign_site_is_refused_and_creates_nothing(self):
        response = self._register('secauth_foreign', HTTP_ORIGIN='https://otro-sitio.example')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username='secauth_foreign').exists())

    def test_registering_from_the_shop_or_without_origin_works(self):
        self.assertEqual(self._register('secauth_trusted', HTTP_ORIGIN=TRUSTED).status_code, 201)
        self.assertEqual(self._register('secauth_plain').status_code, 201)


# --- 5. Production verifies addresses by default -----------------------------

PROBE = 'import json\nfrom backend import settings as s\nprint(json.dumps(s.REQUIRE_EMAIL_VERIFICATION))\n'


def _require_email_verification(**overrides):
    env = {k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'LANG', 'LC_ALL', 'SYSTEMROOT')}
    env.update(PRODUCTION)
    env.setdefault('JWT_COOKIE_SAMESITE', 'Lax')
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    result = subprocess.run(
        [sys.executable, '-c', PROBE], cwd=BACKEND_DIR, env=env,
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr[-800:]
    return json.loads(result.stdout.strip().splitlines()[-1])


class EmailVerificationDefaultTest(SimpleTestCase):

    def test_production_requires_it_unless_told_otherwise(self):
        self.assertIs(_require_email_verification(REQUIRE_EMAIL_VERIFICATION=None), True)
        self.assertIs(_require_email_verification(REQUIRE_EMAIL_VERIFICATION='0'), False)

    def test_development_keeps_it_off_by_default(self):
        self.assertIs(
            _require_email_verification(DEBUG='1', REQUIRE_EMAIL_VERIFICATION=None), False,
        )

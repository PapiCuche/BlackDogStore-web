"""
TRADE-IN V2 · PR B — `Idempotency-Key` on `POST /api/admin/trade-in/checks/` (docs/adr-trade-in-v2-cotizador.md §5.1).

Why: registering a device twice (a double tap, a lost answer retried) opened a SECOND check of the same IMEI, which
the server rightly marks as a duplicate of an open check — NOT ELIGIBLE — and the counter is left with two checks of
one device. With a key, a retry of the same request answers the ORIGINAL check; the same key on a different request
is a conflict. The key is per person and per company, it holds for `IDEMPOTENCY_WINDOW`, and only its keyed digest
is kept (in the audit of the creation: no migration). The request is «the same» when the check it would create is the
one already there (branch, identifiers' digests, «no IMEI», description): no fingerprint of the identifiers is
stored anywhere new.

WITHOUT a key nothing changes: a double submit still opens a second check, marked a duplicate (documented below).
"""
import json
import threading
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from store import finance_test_support as fx
from store import trade_in_eligibility as eligibility
from store.models import AdminAuditLog, TradeInDeviceCheck
from store import test_trade_in_assessment as base

VIEW, VALUE = 'sales.tradein.view', 'sales.tradein.value'
URL, imei = base.URL, base.imei
IMEI_A = imei('35693803564381')
IMEI_B = imei('35693803564399')


class KeyBase(base.AssessmentBase):
    def register(self, body=None, key=None, user=None, expect=None):
        headers = {'HTTP_IDEMPOTENCY_KEY': key} if key is not None else {}
        res = self.api(user or self.valuer).post(f'{URL}checks/', body or {'branch': self.branch.pk, 'imei': IMEI_A},
                                                 format='json', **headers)
        if expect is not None:
            self.assertEqual(res.status_code, expect, res.content)
        return res


class SameKeyTest(KeyBase):
    def test_a_retry_with_the_same_key_answers_the_original_check(self):
        first = self.register(key='alta-1', expect=201).json()
        again = self.register(key='alta-1', expect=200).json()
        self.assertEqual((again['id'], again['replayed']), (first['id'], True))
        self.assertNotIn('replayed', first)
        self.assertEqual(TradeInDeviceCheck.objects.filter(company=self.company).count(), 1)
        self.assertEqual(again['eligibility'], first['eligibility'])
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_device_check_created').count(), 1)

    def test_the_same_request_written_another_way_is_the_same_request(self):
        first = self.register({'branch': self.branch.pk, 'imei': IMEI_A, 'description': 'Equipo  gris'},
                              key='alta-2', expect=201).json()
        spaced = f'{IMEI_A[:5]} {IMEI_A[5:10]}-{IMEI_A[10:]}'
        again = self.register({'branch': str(self.branch.pk), 'imei': spaced, 'description': ' Equipo gris '},
                              key='alta-2', expect=200).json()
        self.assertEqual(again['id'], first['id'])

    def test_the_same_key_with_another_body_is_a_conflict(self):
        self.register(key='alta-3', expect=201)
        for body in ({'branch': self.branch.pk, 'imei': IMEI_B},
                     {'branch': self.far.pk, 'imei': IMEI_A},
                     {'branch': self.branch.pk, 'imei': IMEI_A, 'imei2': IMEI_B},
                     {'branch': self.branch.pk, 'imei': IMEI_A, 'description': 'Otro texto'}):
            with self.subTest(body=body):
                res = self.register(body, key='alta-3', expect=409)
                self.assertEqual(res.json()['code'], 'idempotency_conflict')
        self.assertEqual(TradeInDeviceCheck.objects.filter(company=self.company).count(), 1)

    def test_a_closed_original_is_still_the_answer(self):
        first = self.register(key='alta-4', expect=201).json()
        eligibility.close_check(actor=self.valuer, company=self.company,
                                check=TradeInDeviceCheck.objects.get(pk=first['id']), reason='Se fue')
        again = self.register(key='alta-4', expect=200).json()
        self.assertEqual((again['id'], again['status']), (first['id'], 'closed'))


class KeyScopeTest(KeyBase):
    def test_a_key_belongs_to_one_person(self):
        other = fx.member(self.company, 'tia_valua_2', [VIEW, VALUE])
        first = self.register(key='compartida', expect=201).json()
        second = self.register(key='compartida', user=other, expect=201).json()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(TradeInDeviceCheck.objects.get(pk=second['id']).duplicate_of, 'open_check')

    def test_a_key_belongs_to_one_company(self):
        self.register(key='misma', expect=201)
        far_branch = fx.branch(self.other, 'Otra sede')
        res = self.register({'branch': far_branch.pk, 'imei': IMEI_A}, key='misma', user=self.stranger, expect=201)
        self.assertEqual(TradeInDeviceCheck.objects.get(pk=res.json()['id']).company, self.other)

    def test_after_the_window_the_key_is_new_again(self):
        first = self.register(key='ventana', expect=201).json()
        later = timezone.now() + eligibility.IDEMPOTENCY_WINDOW + timedelta(minutes=1)
        with mock.patch('store.trade_in_eligibility.timezone.now', return_value=later):
            second = self.register(key='ventana', expect=201).json()
        self.assertNotEqual(first['id'], second['id'])

    def test_an_original_in_a_branch_no_longer_reached_answers_404(self):
        first = self.register({'branch': self.far.pk, 'imei': IMEI_A}, key='lejos', expect=201).json()
        from django.core.cache import cache

        from store.models import Membership, MembershipBranchAccess

        membership = Membership.objects.get(user=self.valuer, company=self.company)
        membership.branch_access_mode = Membership.ACCESS_MODE_SELECTED
        membership.save(update_fields=['branch_access_mode'])
        MembershipBranchAccess.objects.create(membership=membership, branch=self.branch)
        cache.clear()
        res = self.register({'branch': self.far.pk, 'imei': IMEI_A}, key='lejos')
        self.assertEqual(res.status_code, 404, res.content)
        self.assertEqual(TradeInDeviceCheck.objects.filter(pk=first['id']).count(), 1)


class KeyHygieneTest(KeyBase):
    def test_only_the_keys_digest_is_kept_and_never_an_identifier(self):
        self.register(key='clave-privada-123', expect=201)
        row = AdminAuditLog.objects.get(action='trade_in_device_check_created')
        text = json.dumps(row.metadata)
        self.assertNotIn('clave-privada-123', text)
        self.assertNotIn(IMEI_A, text)
        self.assertNotIn(IMEI_A[-4:], text)
        self.assertRegex(row.metadata['idempotency_key'], r'^[0-9a-f]{64}$')

    def test_a_malformed_key_is_refused_never_repaired(self):
        for key in ('x' * 101, 'con espacios', 'ñandú', '   '):
            with self.subTest(key=key):
                res = self.register(key=key, expect=400)
                self.assertEqual(res.json()['field'], 'idempotency_key')
        self.assertEqual(TradeInDeviceCheck.objects.count(), 0)

    def test_without_a_key_a_double_submit_still_opens_a_duplicate(self):
        """Documented, unchanged: the second check is a duplicate of the open first one (NOT ELIGIBLE)."""
        first = self.register(expect=201).json()
        second = self.register(expect=201).json()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(TradeInDeviceCheck.objects.get(pk=second['id']).duplicate_of, 'open_check')
        self.assertIn('imei_duplicate', second['blocked'])

    def test_a_refused_request_spends_no_key(self):
        self.register({'branch': self.branch.pk}, key='fallida', expect=400)
        self.register(key='fallida', expect=201)


class SameKeyAtOnceTest(TransactionTestCase):
    """Two taps of one request at the same instant: one check, both answers name it."""

    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Only PostgreSQL has the advisory locks this test is about.')
        self.company = fx.company('tik-race', 'Carrera clave')
        self.branch = fx.branch(self.company, 'Centro')
        self.user = fx.member(self.company, 'tik_race', [VIEW, VALUE])

    def test_one_check_for_two_requests(self):
        start = threading.Barrier(2)
        outcomes = []

        def register():
            try:
                start.wait(5)
                check = eligibility.create_check(actor=self.user, company=self.company,
                                                 data={'branch': self.branch.pk, 'imei': IMEI_A},
                                                 idempotency_key='doble-toque')
                outcomes.append((check.pk, getattr(check, 'replayed', False)))
            except Exception as exc:  # noqa: BLE001 — the test reads it
                outcomes.append(repr(exc))
            finally:
                connection.close()

        threads = [threading.Thread(target=register) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(len(outcomes), 2, outcomes)
        ids = {outcome[0] for outcome in outcomes if isinstance(outcome, tuple)}
        self.assertEqual(len(ids), 1, outcomes)
        self.assertEqual(sorted(outcome[1] for outcome in outcomes), [False, True])
        self.assertEqual(TradeInDeviceCheck.objects.filter(company=self.company).count(), 1)

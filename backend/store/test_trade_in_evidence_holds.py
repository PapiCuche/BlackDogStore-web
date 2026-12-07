"""
TRADE-IN PHOTO RETENTION · owner's decisions of 2026-12-07 (docs/politica-conservacion-fotos-parte-de-pago.md).

What these tests hold:
  * placing and releasing an evidence hold needs `sales.tradein.evidence_hold`: an EXPLICIT grant, like
    `sales.fiscal.annul` — no preset (Administrador, Ventas, Servicio Técnico…) and no legacy role holds it, the
    platform MASTER resolves it, whoever holds it may hand it on by name;
  * the screen's API (`/api/admin/trade-in/evidence-holds/`) lists, places and releases holds only for whoever holds
    it, in their company and in a branch they reach (the rest is 404); the audit keeps `has_reason` and its length,
    never the text; a reason with an IMEI, an e-mail or a phone is refused and the refusal is said;
  * the purge never takes the photos of an assessment with an approved quote, a device received (a «reception» hold,
    or a trade-towards sale already converted), a dispute, a legal obligation or an administrative hold.
"""
import json
from datetime import timedelta
from decimal import Decimal
from importlib import import_module
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from store import finance_test_support as fx
from store import test_trade_in_photo_retention as retention
from store import trade_in_photos as photos
from store import trade_in_quote as quotes
from store import trade_in_tariff as tariff
from store.models import AdminAuditLog, SalesQuote, TradeInAssessment

CAP = 'sales.tradein.evidence_hold'
HOLDS = '/api/admin/trade-in/evidence-holds/'
KINDS = ('reception', 'dispute', 'legal', 'administrative')


class CapabilityTest(SimpleTestCase):
    def test_it_is_an_explicit_grant_that_no_preset_or_legacy_role_holds(self):
        from store.capabilities import (
            CAPABILITIES, DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES, MASTER_GRANT_ONLY_CODES,
        )
        from store.company_provisioning import PRESET_ROLES
        from store.tenancy import LEGACY_ROLE_CAPABILITIES

        self.assertTrue(CAPABILITIES[CAP].is_assignable)
        self.assertIn(CAP, EXPLICIT_GRANT_CODES)
        self.assertNotIn(CAP, DEFAULT_ADMIN_CAPABILITY_CODES)
        self.assertNotIn(CAP, MASTER_GRANT_ONLY_CODES, 'quien la tiene puede delegarla por nombre')
        slugs = set()
        for _name, slug, _description, codes in PRESET_ROLES:
            slugs.add(slug)
            self.assertNotIn(CAP, codes, slug)
        self.assertTrue({'administrador', 'ventas', 'servicio-tecnico', 'supervisor-tecnico'} <= slugs)
        for role, codes in LEGACY_ROLE_CAPABILITIES.items():
            self.assertNotIn(CAP, codes, role)


class MigrationTest(SimpleTestCase):
    NODE = '0213_trade_in_evidence_hold'

    def module(self):
        return import_module(f'store.migrations.{self.NODE}')

    def test_a_fresh_install_administrador_loses_the_code_and_a_used_database_keeps_it(self):
        role = mock.Mock(capabilities=[CAP, 'sales.tradein.view'])
        roles, memberships = mock.Mock(), mock.Mock()
        roles.objects.filter.return_value.iterator.return_value = [role]
        apps = mock.Mock()
        apps.get_model.side_effect = lambda app, name: {'CompanyRole': roles, 'Membership': memberships}[name]
        memberships.objects.exists.return_value = True
        self.module().strip(apps, None)
        role.save.assert_not_called()
        memberships.objects.exists.return_value = False
        self.module().strip(apps, None)
        self.assertEqual(role.capabilities, ['sales.tradein.view'])
        roles.objects.filter.assert_called_with(slug='administrador')


def _preset(slug):
    from store.company_provisioning import PRESET_ROLES

    return next(list(codes) for _n, s, _d, codes in PRESET_ROLES if s == slug)


class HoldApiBase(retention.RetentionBase):
    def setUp(self):
        super().setUp()
        self.keeper = fx.member(self.company, 'tie_guarda', [CAP])
        self.keeper_near = fx.member(self.company, 'tie_guarda_cerca', [CAP], branches=[self.branch])
        self.foreign_keeper = fx.member(self.other, 'tie_guarda_otro', [CAP])
        self.default_admin = fx.member(self.company, 'tie_admin', _preset('administrador'))
        self.seller = fx.member(self.company, 'tie_ventas', _preset('ventas'))
        self.technician = fx.member(self.company, 'tie_tecnico', _preset('servicio-tecnico'))
        self.supervisor = fx.member(self.company, 'tie_supervisor', _preset('supervisor-tecnico'))

    def holds(self, user, expect=200, query=''):
        res = self.api(user).get(f'{HOLDS}{query}')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def place(self, user, data, expect=201, query=''):
        res = self.api(user).post(f'{HOLDS}{query}', data, format='json')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def lift(self, user, pk, data, expect=200, query=''):
        res = self.api(user).post(f'{HOLDS}{pk}/release/{query}', data, format='json')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def label(self, assessment_id):
        return TradeInAssessment.objects.get(pk=assessment_id).label


class HoldAccessTest(HoldApiBase):
    def test_sales_technicians_and_the_default_admin_never_list_place_or_release(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        self.hold(assessment_id)
        for user in (self.seller, self.technician, self.supervisor, self.default_admin, self.valuer, self.boss):
            with self.subTest(user=user.username):
                self.holds(user, expect=403)
                self.place(user, {'assessment': self.label(assessment_id), 'kind': 'dispute', 'reason': 'Reclamo'},
                           expect=403)
                self.lift(user, assessment_id, {'reason': 'Cerrado'}, expect=403)
        self.assertTrue(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold)
        self.assertEqual(AdminAuditLog.objects.filter(action__startswith='trade_in_evidence_hold').count(), 1)

    def test_whoever_was_granted_it_by_name_and_the_master_may(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        body = self.place(self.keeper, {'assessment': self.label(assessment_id), 'kind': 'legal',
                                        'reason': 'Plazo contractual de garantía'})
        self.assertTrue(body['held'])
        query = f'?company={self.company.pk}'
        self.assertEqual([row['id'] for row in self.holds(self.master, query=query)['results']], [assessment_id])
        self.assertFalse(self.lift(self.master, assessment_id, {'reason': 'Plazo vencido'}, query=query)['held'])

    def test_another_company_or_a_branch_out_of_reach_is_not_found(self):
        far_check = self.clear_check(branch=self.far)
        created = self.opened(check=far_check)
        self.post(f'assessments/{created["id"]}/cancel/', {'reason': 'El cliente se fue'}, expect=200)
        for user in (self.keeper_near, self.foreign_keeper):
            with self.subTest(user=user.username):
                res = self.place(user, {'assessment': self.label(created['id']), 'kind': 'dispute',
                                         'reason': 'Reclamo'}, expect=404)
                self.assertEqual(res['field'], 'assessment')
        self.hold(created['id'])
        self.assertEqual(self.holds(self.keeper_near)['results'], [])
        self.assertEqual(self.holds(self.foreign_keeper)['results'], [])
        self.lift(self.keeper_near, created['id'], {'reason': 'Cerrado'}, expect=404)
        self.lift(self.foreign_keeper, created['id'], {'reason': 'Cerrado'}, expect=404)
        self.assertTrue(TradeInAssessment.objects.get(pk=created['id']).evidence_hold)


class HoldFlowTest(HoldApiBase):
    def test_place_list_and_release_with_every_field_and_an_audit_without_the_text(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        body = self.place(self.keeper, {'assessment': self.label(assessment_id), 'kind': 'dispute',
                                        'reason': 'Reclamo del cliente por la pantalla'})
        self.assertEqual((body['id'], body['number'], body['held'], body['kind'], body['reason'], body['held_by']),
                         (assessment_id, self.label(assessment_id), True, 'dispute',
                          'Reclamo del cliente por la pantalla', 'tie_guarda'))
        self.assertTrue(body['held_at'])
        self.assertEqual(body['kind_label'], 'Caso en disputa')
        self.assertEqual((body['released_at'], body['release_reason'], body['released_by']), (None, '', None))
        active = self.holds(self.keeper)
        self.assertEqual([row['id'] for row in active['results']], [assessment_id])
        self.assertEqual(self.holds(self.keeper, query='?state=released')['results'], [])
        released = self.lift(self.keeper, assessment_id, {'reason': 'Reclamo cerrado'})
        self.assertEqual((released['held'], released['release_reason'], released['released_by']),
                         (False, 'Reclamo cerrado', 'tie_guarda'))
        self.assertTrue(released['released_at'])
        self.assertEqual(released['reason'], 'Reclamo del cliente por la pantalla')     # the last hold stays
        self.assertEqual(self.holds(self.keeper)['results'], [])
        self.assertEqual([row['id'] for row in self.holds(self.keeper, query='?state=released')['results']],
                         [assessment_id])
        self.assertEqual([row['id'] for row in self.holds(self.keeper, query='?state=all')['results']],
                         [assessment_id])
        rows = AdminAuditLog.objects.filter(action__startswith='trade_in_evidence_hold').order_by('pk')
        self.assertEqual([row.action for row in rows], ['trade_in_evidence_hold_set',
                                                        'trade_in_evidence_hold_released'])
        for row in rows:
            self.assertEqual((row.company_id, row.actor_id, row.metadata['has_reason']),
                             (self.company.pk, self.keeper.pk, True))
            self.assertIn('reason_length', row.metadata)
            self.assertNotIn('Reclamo', json.dumps(row.metadata))
        self.assertEqual(rows[0].metadata['kind'], 'dispute')

    def test_every_refusal_is_said(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        number = self.label(assessment_id)
        check = TradeInAssessment.objects.get(pk=assessment_id).device_check
        refusals = {
            # Identifiers: said as identifiers (the identifier rule runs first), never as a phone.
            'IMEI 356938035643809': 'identifier_in_text', 'Serie 356938/035643/809': 'identifier_in_text',
            'Equipo C02XG0FDH7JY': 'identifier_in_text',
            f'IMEI que termina en {check.imei_last4} y empieza 35693803564': 'identifier_in_text',
            # Contact data.
            'Escribir a persona@ejemplo.invalid': 'contact_in_reason', 'Llamar al 999 888 777': 'contact_in_reason',
            'Llamar al +51 999-888-777': 'contact_in_reason', 'Fijo (01) 234-5678': 'contact_in_reason',
            '': 'reason_required',
        }
        for reason, code in refusals.items():
            with self.subTest(reason=reason[:24]):
                res = self.place(self.keeper, {'assessment': number, 'kind': 'dispute', 'reason': reason}, expect=400)
                self.assertEqual((res['field'], res['code']), ('reason', code))
                self.assertTrue(res['detail'])
        res = self.place(self.keeper, {'assessment': number, 'kind': 'otra', 'reason': 'Reclamo'}, expect=400)
        self.assertEqual(res['field'], 'kind')
        for missing in ('EVA-999999', '', '999999'):
            with self.subTest(missing=missing):
                res = self.place(self.keeper, {'assessment': missing, 'kind': 'dispute', 'reason': 'Reclamo'},
                                 expect=404)
                self.assertEqual(res['field'], 'assessment')
        self.assertEqual(self.lift(self.keeper, assessment_id, {'reason': 'Nada'}, expect=409)['code'], 'not_held')
        self.place(self.keeper, {'assessment': number, 'kind': 'dispute', 'reason': 'Reclamo'})
        self.assertEqual(self.place(self.keeper, {'assessment': number, 'kind': 'legal', 'reason': 'Otro'},
                                    expect=409)['code'], 'already_held')
        res = self.lift(self.keeper, assessment_id, {'reason': 'Escribir a persona@ejemplo.invalid'}, expect=400)
        self.assertEqual(res['field'], 'reason')
        self.assertFalse(AdminAuditLog.objects.filter(action='trade_in_evidence_hold_released').exists())


class HoldReasonAndLookupTest(HoldApiBase):
    def test_dates_times_and_legal_references_are_everyday_reasons(self):
        for reason in ('Reclamo 2026-12-07 10:30', 'Visita 07.12.2026 15:40', 'Carta notarial 2026-001234',
                       'Hoja de reclamación 2026-000045', 'Reclamo del 2026-12-07 sobre EVA-000123'):
            with self.subTest(reason=reason):
                assessment_id, _photo = self.cancelled_with_photo(400)
                body = self.place(self.keeper, {'assessment': self.label(assessment_id), 'kind': 'legal',
                                                'reason': reason})
                self.assertEqual(body['reason'], reason)

    def test_bare_digits_are_the_number_the_screen_shows_never_the_database_id(self):
        first, _photo = self.cancelled_with_photo(400)
        second, _photo = self.cancelled_with_photo(400)
        number = TradeInAssessment.objects.get(pk=second).number
        # A number that is the OTHER assessment's id must not reach it.
        TradeInAssessment.objects.filter(pk=first).update(number=900000 + first)
        body = self.place(self.keeper, {'assessment': str(number), 'kind': 'dispute', 'reason': 'Reclamo'})
        self.assertEqual(body['id'], second)
        self.assertFalse(TradeInAssessment.objects.get(pk=first).evidence_hold)
        body = self.place(self.keeper, {'assessment': f'eva-{900000 + first}', 'kind': 'dispute', 'reason': 'Reclamo'})
        self.assertEqual(body['id'], first)

    def test_the_list_says_how_many_there_are_and_each_rows_stored_photos(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        self.hold(assessment_id)
        body = self.holds(self.keeper)
        self.assertEqual((body['count'], body['results'][0]['photos_stored']), (1, 1))


class ServiceBranchScopeTest(HoldApiBase):
    """The service refuses a holder out of the assessment's branch too (the command calls it with no view in front)."""

    def test_a_holder_limited_to_another_branch_cannot_hold_or_release_through_the_service(self):
        far = self.opened(check=self.clear_check(branch=self.far))
        self.post(f'assessments/{far["id"]}/cancel/', {'reason': 'El cliente se fue'}, expect=200)
        assessment = TradeInAssessment.objects.get(pk=far['id'])
        with self.assertRaises(photos.EvidenceHoldError) as caught:
            photos.hold_evidence(actor=self.keeper_near, assessment=assessment, kind='dispute', reason='Reclamo')
        self.assertEqual(caught.exception.status, 404)
        self.hold(far['id'])
        with self.assertRaises(photos.EvidenceHoldError):
            photos.release_evidence(actor=self.keeper_near, assessment=TradeInAssessment.objects.get(pk=far['id']),
                                    reason='Cerrado')
        self.assertTrue(TradeInAssessment.objects.get(pk=far['id']).evidence_hold)
        self.assertTrue(photos.release_evidence(actor=self.keeper, reason='Cerrado',
                                                assessment=TradeInAssessment.objects.get(pk=far['id'])).pk)

    def test_the_master_reaches_a_hold_in_a_deactivated_branch(self):
        far = self.opened(check=self.clear_check(branch=self.far))
        self.post(f'assessments/{far["id"]}/cancel/', {'reason': 'El cliente se fue'}, expect=200)
        self.hold(far['id'])
        type(self.far).objects.filter(pk=self.far.pk).update(is_active=False)
        query = f'?company={self.company.pk}'
        self.assertEqual([row['id'] for row in self.holds(self.master, query=query)['results']], [far['id']])
        self.assertFalse(self.lift(self.master, far['id'], {'reason': 'Cerrado'}, query=query)['held'])


class PurgeIsBlockedTest(HoldApiBase):
    """Owner's decision 4: one test per cause; each keeps the photos of an assessment cancelled long ago."""

    def assert_kept(self, photo_id):
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--days', '365', '--apply'))
        self.assertTrue(self.stored(photo_id))
        self.assertFalse(self.purged(photo_id))

    def test_an_approved_quote_ever(self):
        assessment, photo = self.calculated_with_photo(retention.NEEDS_APPROVAL)
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        quote = quotes.approve(actor=self.approver, company=self.company, quote=quote)
        quotes.cancel(actor=self.valuer, company=self.company, quote=quote, reason='El cliente no volvió')
        self.backdate(assessment.pk, 3650)
        self.assert_kept(photo)

    def test_each_kind_of_hold_reception_dispute_legal_and_administrative(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                assessment_id, photo = self.cancelled_with_photo(3650)
                self.hold(assessment_id, kind=kind)
                self.assert_kept(photo)

    def test_a_device_received_through_a_completed_sale(self):
        """The one real link today: a trade-towards assessment whose sales quote was converted into a sale."""
        assessment_id, photo = self.cancelled_with_photo(3650)
        today = tariff.company_today(self.company)
        sale = SalesQuote.objects.create(company=self.company, branch=self.branch, number='COT-000777',
                                         sequence_value=777, status=SalesQuote.STATUS_APPROVED,
                                         valid_until=today + timedelta(days=5), total=Decimal('10.00'))
        TradeInAssessment.objects.filter(pk=assessment_id).update(purpose='trade_towards', target_sales_quote=sale)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--days', '365'))       # not converted yet: due
        SalesQuote.objects.filter(pk=sale.pk).update(status=SalesQuote.STATUS_CONVERTED)
        self.assert_kept(photo)

    def test_a_released_hold_lets_the_term_run_again(self):
        assessment_id, photo = self.cancelled_with_photo(3650)
        self.hold(assessment_id, kind='administrative')
        self.assert_kept(photo)
        self.release(assessment_id)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--apply'))
        self.assertFalse(self.stored(photo))
        self.assertIsNotNone(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold_released_at)
        self.assertLess(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold_released_at,
                        timezone.now() + timedelta(seconds=1))


#: The columns 0213 adds to `store_tradeinassessment` (R21). R20 code never names them.
NEW_COLUMNS = {'evidence_hold', 'evidence_hold_kind', 'evidence_hold_reason', 'evidence_hold_by_id', 'evidence_hold_at',
               'evidence_hold_release_reason', 'evidence_hold_released_by_id', 'evidence_hold_released_at'}


class PreviousReleaseWritesTest(retention.RetentionBase):
    """Code-only rollback to R20 (8d57a5a0) over the 0213 schema: R20 inserts and updates assessments naming only the
    columns it knows. The database fills the new ones (`db_default` or NULL) and the hold check accepts the row."""

    def r20_columns(self):
        from django.db.migrations.loader import MigrationLoader

        state = MigrationLoader(None, ignore_no_migrations=True).project_state(('store', '0212_trade_in_photos'))
        model = state.apps.get_model('store', 'TradeInAssessment')
        return [field.column for field in model._meta.concrete_fields if field.column != 'id']

    def test_an_insert_and_an_update_naming_only_r20_columns_succeed(self):
        from django.db import connection

        columns = self.r20_columns()
        self.assertFalse(NEW_COLUMNS & set(columns))
        live = {field.column for field in TradeInAssessment._meta.concrete_fields}
        self.assertEqual(live - set(columns) - {'id'}, NEW_COLUMNS)
        assessment_id, _photo = self.cancelled_with_photo(1)
        # A copy of a cancelled row (the one-live-per-check index ignores cancelled ones) under a new number.
        names = ', '.join(columns)
        picks = ', '.join('number + 1000' if column == 'number' else column for column in columns)
        with connection.cursor() as cursor:
            cursor.execute(f'INSERT INTO store_tradeinassessment ({names}) SELECT {picks} FROM store_tradeinassessment '
                           f'WHERE id = %s RETURNING id', [assessment_id])
            copied = cursor.fetchone()[0]
            cursor.execute('UPDATE store_tradeinassessment SET cancel_reason = %s, updated_at = now() WHERE id = %s',
                           ['Corregido por la versión anterior', copied])
        row = TradeInAssessment.objects.get(pk=copied)
        self.assertEqual((row.evidence_hold, row.evidence_hold_kind, row.evidence_hold_reason,
                          row.evidence_hold_release_reason), (False, '', '', ''))
        self.assertEqual((row.evidence_hold_by_id, row.evidence_hold_at, row.evidence_hold_released_by_id,
                          row.evidence_hold_released_at), (None, None, None, None))
        self.assertEqual(row.cancel_reason, 'Corregido por la versión anterior')

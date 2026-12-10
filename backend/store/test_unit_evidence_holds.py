"""
UNIT-HOLD-01 — the API of the photo hold of ONE device (`UnitEvidenceHold`, MEDIA-OPT-01; docs/adr-media-retention.md
§4, check 6). While a hold is active the sold-used-device photo policy keeps every photo of the device.

    GET  /api/admin/inventory/units/<pk>/evidence-holds/           the device's holds (active first, then history)
    POST /api/admin/inventory/units/<pk>/evidence-holds/           place one: {kind, reason}
    POST /api/admin/inventory/units/<pk>/evidence-holds/release/   release the active one: {reason}
    GET  /api/admin/inventory/evidence-holds/?state=active|released|all   the company's holds (the screen)

What these tests hold:
  * reading a device's holds is for whoever sees the device (`inventory.view`); `can_manage` is true only with
    `inventory.units.evidence_hold` (an explicit grant: the default admin does not hold it), and only then may one
    place or release (403 otherwise, nothing written);
  * placing and releasing go through `used_photo_retention.hold/release`: the rules (a reason, one active hold per
    device, the company) and the audit are the service's, and its refusal is answered in its words and status;
  * a device of another company, or of a branch the caller does not reach, answers 404 like one that does not
    exist — for reading, placing, releasing and in the company list;
  * the company list needs the capability, filters by state, and the company comes from the session;
  * no payload carries a full IMEI: the device is named by its product, its internal code and the last 4 digits.
"""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from store import finance_test_support as fx
from store import stock_unit_services as units
from store.models import AdminAuditLog, UnitEvidenceHold
from store.test_device_commerce import DeviceShop
from store.test_stock_units import imei

CAP = 'inventory.units.evidence_hold'
VIEW = 'inventory.view'
UNITS = '/api/admin/inventory/units/'
LIST = '/api/admin/inventory/evidence-holds/'


def _preset(slug):
    from store.company_provisioning import PRESET_ROLES

    return next(list(codes) for _n, s, _d, codes in PRESET_ROLES if s == slug)


class UnitHoldApiBase(DeviceShop, TestCase):
    def setUp(self):
        self.build('uh-tienda')
        [self.unit] = self.receive(self.used128)
        self.far = fx.branch(self.company, 'Lejos')
        [self.far_unit] = units.receive_units(branch=self.far, product=self.used128, actor=self.staff,
                                              reason='Compra', units=[{'imei': next(self._imei)}])
        self.keeper = fx.member(self.company, 'uh_guarda', [VIEW, CAP])
        self.keeper_near = fx.member(self.company, 'uh_guarda_cerca', [VIEW, CAP], branches=[self.branch])
        self.viewer = fx.member(self.company, 'uh_mirada', [VIEW])
        self.default_admin = fx.member(self.company, 'uh_admin', _preset('administrador'))
        self.nobody = fx.member(self.company, 'uh_nadie', ['company.view'])
        self.master = get_user_model().objects.create_superuser('uh_master', None, 'Pass123!')

        other = DeviceShop()
        other.build('uh-otra')
        other._imei = iter(imei(f'35693803599{n:03d}') for n in range(10))
        self.other = other.company
        [self.foreign_unit] = other.receive(other.used128)
        self.foreign_keeper = fx.member(self.other, 'uh_guarda_otro', [VIEW, CAP])

    # -- helpers -----------------------------------------------------------------------------------------------------

    def api(self, user):
        return fx.client_for(user)

    def holds(self, user, unit=None, expect=200, query=''):
        res = self.api(user).get(f'{UNITS}{(unit or self.unit).pk}/evidence-holds/{query}')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def place(self, user, data, unit=None, expect=201, query=''):
        res = self.api(user).post(f'{UNITS}{(unit or self.unit).pk}/evidence-holds/{query}', data, format='json')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def lift(self, user, data, unit=None, expect=200, query=''):
        res = self.api(user).post(f'{UNITS}{(unit or self.unit).pk}/evidence-holds/release/{query}', data,
                                  format='json')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def listing(self, user, expect=200, query=''):
        res = self.api(user).get(f'{LIST}{query}')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def audit(self):
        return list(AdminAuditLog.objects.filter(action__startswith='unit_evidence_hold')
                    .order_by('pk').values_list('action', flat=True))


class AccessTest(UnitHoldApiBase):
    def test_whoever_sees_the_device_reads_its_holds_but_only_the_capability_manages(self):
        self.place(self.keeper, {'kind': 'dispute', 'reason': 'Reclamo por la pantalla'})
        for user, manages in ((self.viewer, False), (self.default_admin, False), (self.keeper, True)):
            with self.subTest(user=user.username):
                body = self.holds(user)
                self.assertIs(body['can_manage'], manages)
                self.assertEqual(body['active']['reason'], 'Reclamo por la pantalla')

    def test_without_inventory_view_the_device_holds_are_not_read(self):
        self.holds(self.nobody, expect=403)

    def test_without_the_capability_nobody_places_releases_or_lists(self):
        for user in (self.viewer, self.default_admin, self.nobody):
            with self.subTest(user=user.username):
                self.place(user, {'kind': 'legal', 'reason': 'Oficio'}, expect=403)
                self.lift(user, {'reason': 'Cerrado'}, expect=403)
                self.listing(user, expect=403)
        self.assertFalse(UnitEvidenceHold.objects.exists())
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Oficio'})
        self.lift(self.viewer, {'reason': 'Cerrado'}, expect=403)
        self.assertTrue(UnitEvidenceHold.objects.filter(released_at__isnull=True).exists())
        self.assertEqual(self.audit(), ['unit_evidence_hold_set'])

    def test_the_master_places_and_releases_naming_the_company(self):
        query = f'?company={self.company.pk}'
        self.place(self.master, {'kind': 'administrative', 'reason': 'Revisión interna'}, query=query)
        self.assertEqual([row['unit']['id'] for row in self.listing(self.master, query=query)['results']],
                         [self.unit.pk])
        self.lift(self.master, {'reason': 'Revisión cerrada'}, query=query)


class TenantIsolationTest(UnitHoldApiBase):
    def test_a_device_of_another_company_is_not_found(self):
        self.place(self.keeper, {'kind': 'dispute', 'reason': 'Reclamo'})
        self.holds(self.foreign_keeper, expect=404)
        self.place(self.foreign_keeper, {'kind': 'legal', 'reason': 'Ajeno'}, expect=404)
        self.lift(self.foreign_keeper, {'reason': 'Ajeno'}, expect=404)
        self.holds(self.keeper, unit=self.foreign_unit, expect=404)
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Ajeno'}, unit=self.foreign_unit, expect=404)
        self.assertEqual(self.listing(self.foreign_keeper)['results'], [])
        self.assertEqual(UnitEvidenceHold.objects.filter(released_at__isnull=True).count(), 1)

    def test_naming_another_company_does_not_switch_tenant(self):
        query = f'?company={self.other.pk}'
        res = self.api(self.keeper).get(f'{LIST}{query}')
        self.assertEqual(res.status_code, 403, res.content)
        self.assertNotIn('results', res.json())
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Ajeno'}, unit=self.foreign_unit, expect=403,
                   query=query)

    def test_a_branch_out_of_reach_is_not_found(self):
        self.place(self.keeper, {'kind': 'warranty', 'reason': 'Garantía abierta'}, unit=self.far_unit)
        self.holds(self.keeper_near, unit=self.far_unit, expect=404)
        self.lift(self.keeper_near, {'reason': 'Cerrado'}, unit=self.far_unit, expect=404)
        self.assertEqual(self.listing(self.keeper_near)['results'], [])
        self.assertEqual([row['unit']['id'] for row in self.listing(self.keeper)['results']], [self.far_unit.pk])


class FlowTest(UnitHoldApiBase):
    def test_place_read_and_release_with_every_field_and_the_audit(self):
        placed = self.place(self.keeper, {'kind': 'dispute', 'reason': 'Reclamo por la pantalla'})
        self.assertEqual((placed['kind'], placed['kind_label'], placed['reason'], placed['placed_by'], placed['active']),
                         ('dispute', 'Disputa o reclamo', 'Reclamo por la pantalla', 'uh_guarda', True))
        self.assertTrue(placed['placed_at'])
        self.assertEqual((placed['released_at'], placed['released_by'], placed['release_reason']), (None, None, ''))
        body = self.holds(self.keeper)
        self.assertEqual(body['active']['id'], placed['id'])
        self.assertEqual([row['id'] for row in body['results']], [placed['id']])
        self.assertEqual({k['value'] for k in body['kinds']}, {'dispute', 'legal', 'warranty', 'administrative'})

        released = self.lift(self.keeper, {'reason': 'Reclamo cerrado'})
        self.assertEqual((released['id'], released['active'], released['release_reason'], released['released_by']),
                         (placed['id'], False, 'Reclamo cerrado', 'uh_guarda'))
        self.assertTrue(released['released_at'])
        self.assertIsNone(self.holds(self.keeper)['active'])

        again = self.place(self.keeper, {'kind': 'legal', 'reason': 'Oficio fiscal'})
        body = self.holds(self.keeper)
        self.assertEqual([row['id'] for row in body['results']], [again['id'], placed['id']], 'activa primero')
        self.assertEqual(body['active']['id'], again['id'])

        rows = AdminAuditLog.objects.filter(action__startswith='unit_evidence_hold').order_by('pk')
        self.assertEqual([r.action for r in rows], ['unit_evidence_hold_set', 'unit_evidence_hold_released',
                                                    'unit_evidence_hold_set'])
        for row in rows:
            self.assertEqual((row.company_id, row.actor_id, row.target_type, row.target_id),
                             (self.company.pk, self.keeper.pk, 'stock_unit', str(self.unit.pk)))

    def test_a_second_active_hold_is_refused_in_the_services_words(self):
        self.place(self.keeper, {'kind': 'dispute', 'reason': 'Reclamo'})
        body = self.place(self.keeper, {'kind': 'legal', 'reason': 'Otra'}, expect=409)
        self.assertEqual(body['detail'], 'El equipo ya tiene una retención activa.')
        self.assertEqual(UnitEvidenceHold.objects.count(), 1)

    def test_a_blank_reason_or_an_unknown_kind_is_refused(self):
        body = self.place(self.keeper, {'kind': 'legal', 'reason': '   '}, expect=400)
        self.assertEqual(body['detail'], 'Escribe el motivo de la retención.')
        body = self.place(self.keeper, {'kind': 'otro', 'reason': 'Oficio'}, expect=400)
        self.assertEqual(body['detail'], 'Elige el tipo de retención.')
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Oficio'})
        body = self.lift(self.keeper, {'reason': ''}, expect=400)
        self.assertEqual(body['detail'], 'Escribe el motivo de la liberación.')
        self.assertTrue(UnitEvidenceHold.objects.filter(released_at__isnull=True).exists())
        self.assertEqual(self.audit(), ['unit_evidence_hold_set'])

    def test_releasing_without_an_active_hold_is_refused(self):
        body = self.lift(self.keeper, {'reason': 'Nada'}, expect=409)
        self.assertEqual(body['detail'], 'El equipo no tiene una retención activa.')

    def test_no_payload_carries_the_full_imei(self):
        self.place(self.keeper, {'kind': 'dispute', 'reason': 'Reclamo'})
        payloads = [self.holds(self.keeper), self.listing(self.keeper), self.listing(self.keeper, query='?state=all')]
        for body in payloads:
            self.assertNotIn(self.unit.imei, json.dumps(body))
        row = payloads[1]['results'][0]
        self.assertEqual(row['unit']['imei_last4'], self.unit.imei[-4:])
        self.assertEqual(row['unit']['product_id'], self.used128.pk)
        self.assertEqual(row['unit']['condition_line'], 'used')


class CompanyListTest(UnitHoldApiBase):
    def test_filters_by_state(self):
        [second] = self.receive(self.used128)
        self.place(self.keeper, {'kind': 'dispute', 'reason': 'Reclamo'})
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Oficio'}, unit=second)
        self.lift(self.keeper, {'reason': 'Cerrado'})
        active = self.listing(self.keeper)
        self.assertEqual(([r['unit']['id'] for r in active['results']], active['count']), ([second.pk], 1))
        released = self.listing(self.keeper, query='?state=released')
        self.assertEqual([r['unit']['id'] for r in released['results']], [self.unit.pk])
        self.assertEqual(released['results'][0]['release_reason'], 'Cerrado')
        every = self.listing(self.keeper, query='?state=all')
        self.assertEqual(([r['unit']['id'] for r in every['results']], every['count']), ([second.pk, self.unit.pk], 2))
        self.assertEqual(len(every['kinds']), 4)
        self.listing(self.keeper, query='?state=todo', expect=400)


class ReviewFixesTest(UnitHoldApiBase):
    """Independent review of #536 (P2-1, P2-3, P2-4, P2-5)."""

    def test_a_malformed_body_is_a_400_never_a_500(self):
        for data in ({'kind': ['legal'], 'reason': 'Oficio'}, {'kind': {'k': 1}, 'reason': 'Oficio'},
                     {'kind': 'legal', 'reason': 5}, {'kind': 'legal', 'reason': ['Oficio']}):
            with self.subTest(data=data):
                self.assertTrue(self.place(self.keeper, data, expect=400)['detail'])
        res = self.api(self.keeper).post(f'{UNITS}{self.unit.pk}/evidence-holds/', ['legal'], format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Oficio'})
        for data in ({'reason': {'r': 1}}, {'reason': 7}, {'reason': ['Cerrado']}):
            with self.subTest(data=data):
                self.assertTrue(self.lift(self.keeper, data, expect=400)['detail'])
        self.assertEqual(self.audit(), ['unit_evidence_hold_set'])

    def test_the_service_refuses_what_is_not_text(self):
        from store import used_photo_retention as retention

        for kind, reason in ((['legal'], 'Oficio'), ('legal', 5), ('legal', {'r': 1})):
            with self.subTest(kind=kind, reason=reason), self.assertRaises(retention.UnitHoldError) as caught:
                retention.hold(actor=self.keeper, unit=self.unit, kind=kind, reason=reason)
            self.assertEqual(caught.exception.status, 400)

    def test_only_a_used_device_takes_a_new_hold_but_an_old_one_is_still_listed_and_released(self):
        from store import used_photo_retention as retention

        [new] = self.receive(self.new128)
        body = self.place(self.keeper, {'kind': 'legal', 'reason': 'Oficio'}, unit=new, expect=400)
        self.assertEqual(body['detail'], 'Sólo se retienen las fotos de un equipo seminuevo.')
        self.assertFalse(UnitEvidenceHold.objects.exists())
        retention.hold(actor=self.keeper, unit=new, kind='legal', reason='Anterior')        # held before this rule
        self.assertEqual([row['unit']['id'] for row in self.listing(self.keeper)['results']], [new.pk])
        self.assertFalse(self.lift(self.keeper, {'reason': 'Cerrado'}, unit=new)['active'])

    def test_a_hold_on_a_deactivated_branch_stays_listed_and_releasable_company_wide(self):
        from store.models import Branch

        self.place(self.keeper, {'kind': 'warranty', 'reason': 'Garantía abierta'}, unit=self.far_unit)
        Branch.objects.filter(pk=self.far.pk).update(is_active=False)
        rows = self.listing(self.keeper)['results']
        self.assertEqual([row['unit']['id'] for row in rows], [self.far_unit.pk])
        self.assertIs(rows[0]['unit']['branch_active'], False)
        # A member limited to some branches keeps their branch scope.
        self.assertEqual(self.listing(self.keeper_near)['results'], [])
        self.lift(self.keeper_near, {'reason': 'Cerrado'}, unit=self.far_unit, expect=404)
        # Another company never sees it.
        self.assertEqual(self.listing(self.foreign_keeper)['results'], [])
        self.lift(self.foreign_keeper, {'reason': 'Ajeno'}, unit=self.far_unit, expect=404)
        released = self.lift(self.keeper, {'reason': 'Sucursal cerrada'}, unit=self.far_unit)
        self.assertFalse(released['active'])
        # Placing still needs a branch where work happens.
        self.place(self.keeper, {'kind': 'legal', 'reason': 'Otra'}, unit=self.far_unit, expect=404)

    def test_the_ficha_a_link_opens_is_read_with_inventory_view_in_reach(self):
        res = self.api(self.viewer).get(f'{UNITS}{self.unit.pk}/')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()['id'], res.json()['product_id']), (self.unit.pk, self.used128.pk))
        self.assertEqual(self.api(self.nobody).get(f'{UNITS}{self.unit.pk}/').status_code, 403)
        self.assertEqual(self.api(self.foreign_keeper).get(f'{UNITS}{self.unit.pk}/').status_code, 404)
        self.assertEqual(self.api(self.keeper_near).get(f'{UNITS}{self.far_unit.pk}/').status_code, 404)

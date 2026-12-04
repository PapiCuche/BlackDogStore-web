"""
SUNAT C3b, owner decision D1 (2026-11-30) — «Emitir» on an already-paid order SHOWS the SUNAT environment and,
in PRODUCTION, REQUIRES an explicit confirmation of a real emission.

- `GET admin/orders/<id>/fiscal-document/context/` tells the screen what an emission would be: issuing company and
  RUC, environment, document type, the series it would use and whether it can be issued now. Read only: no number
  is reserved, no secret is returned, only for whoever may issue, only inside the caller's company.
- `POST admin/orders/<id>/fiscal-document/` re-verifies on the server, inside the operation:
  * the environment the screen confirmed (`expected_environment`), with C3b's 409 `environment_changed`, audited;
  * in PRODUCTION a new document needs `confirm_real_emission: true` (409 `production_confirmation_required`);
  * no silent downgrade (PRODUCTION→BETA) nor upgrade (BETA→PRODUCTION): a missing environment is a 409
    `environment_missing` in ANY environment (owner decision 2026-11-30), never «whatever the server operates»;
  * an existing document (signing it, a retry) keeps its identity: same document, same number, no confirmation.

No network: the base class refuses `socket.connect`.
"""
import json

from django.test import override_settings

from store.models import AdminAuditLog, FiscalDocument, FiscalEnvironment, FiscalSeries
from store.test_sunat_production import P12_PASSWORD, READY, SOL_PASSWORD, _Base
from store.tests import _c1_product, _p2d_member, _p3_company


def _no_secret(test, text):
    for secret in (SOL_PASSWORD, P12_PASSWORD, 'BEGIN', 'PRIVATE KEY', 'sol_password', 'certificate_p12'):
        test.assertNotIn(secret, text)


@override_settings(**READY)
class _IssueBase(_Base):
    def context(self, order, client=None):
        return (client or self.cashier).get(f'/api/admin/orders/{order.pk}/fiscal-document/context/')

    def issue(self, order, **body):
        return self.cashier.post(f'/api/admin/orders/{order.pk}/fiscal-document/', body, format='json')

    def numbers(self):
        return sorted(FiscalSeries.objects.filter(company=self.company).values_list('environment', 'next_number'))

    def refusals(self):
        return list(AdminAuditLog.objects.filter(action='fiscal_issue_refused', company=self.company))


class TheScreenIsToldWhatAnEmissionWouldBeTest(_IssueBase):
    def test_beta(self):
        self.go_live('beta')
        order = self.order()
        before = self.numbers()
        response = self.context(order)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body['company'], {'name': 'Empresa Producción', 'legal_name': 'EMPRESA PROD SAC',
                                           'tax_id': '20100066603'})
        self.assertEqual((body['environment'], body['document_type'], body['document_label'], body['series']),
                         ('beta', '01', 'Factura electrónica', 'F001'))
        self.assertTrue(body['can_issue'])
        self.assertFalse(body['requires_confirmation'])
        self.assertIn('sin validez tributaria', body['environment_notice'])
        self.assertIsNone(body['document'])
        self.assertEqual(self.numbers(), before)            # reading reserves nothing
        _no_secret(self, response.content.decode())

    def test_production(self):
        self.production_series()
        self.go_live('production')
        response = self.context(self.order())
        body = response.json()
        self.assertEqual((body['environment'], body['series']), ('production', 'F001'))
        self.assertTrue(body['can_issue'])
        self.assertTrue(body['requires_confirmation'])
        self.assertIn('REAL', body['environment_notice'])
        _no_secret(self, response.content.decode())

    def test_production_chosen_and_not_usable_is_never_shown_as_beta(self):
        self.production_series()
        self.go_live('production')
        with override_settings(FISCAL_PRODUCTION_ENABLED=False):
            body = self.context(self.order()).json()
        self.assertEqual(body['environment'], 'production_unavailable')
        self.assertFalse(body['can_issue'])
        self.assertTrue(body['problems'])
        self.assertIsNone(body['series'])

    def test_no_series_is_explained(self):
        self.production_series()
        self.go_live('production')
        FiscalSeries.objects.filter(environment='production').update(is_active=False)   # retired after going live
        body = self.context(self.order()).json()
        self.assertEqual(body['environment'], 'production')
        self.assertFalse(body['can_issue'])
        self.assertIsNone(body['series'])
        self.assertTrue(any('serie' in p for p in body['problems']))

    def test_an_existing_document_is_reported_with_its_own_environment(self):
        self.go_live('beta')
        order = self.order()
        created = self.issue(order, expected_environment='beta')
        self.assertEqual(created.status_code, 201, created.data)
        body = self.context(order).json()
        self.assertEqual(body['document'], {'id': created.data['id'], 'identifier': 'F001-500',
                                            'environment': 'beta'})

    def test_only_whoever_may_issue_and_only_inside_the_company(self):
        self.go_live('beta')
        order = self.order()
        viewer, _ = _p2d_member(self.company, 'solo_ver', ['company.view', 'sales.fiscal.view'])
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(viewer)
        self.assertIn(self.context(order, client).status_code, (403, 404))
        other = _p3_company('otra-c3b', 'Otra Empresa', tax_id='20999999991', legal_name='OTRA SAC')
        foreign = self.order(company=other, branch=other.default_inventory_branch,
                             product=_c1_product(other, 'Ajeno', '118.00'))
        self.assertEqual(self.context(foreign).status_code, 404)


class IssuingConfirmsTheEnvironmentTest(_IssueBase):
    def test_beta_issues_with_the_environment_shown_and_no_confirmation(self):
        self.go_live('beta')
        response = self.issue(self.order(), expected_environment='beta')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.BETA)

    def test_production_without_the_confirmation_is_a_409_and_writes_nothing(self):
        self.production_series()
        self.go_live('production')
        before = self.numbers()
        for body in ({'expected_environment': 'production'},
                     {'expected_environment': 'production', 'confirm_real_emission': 'true'},
                     {'expected_environment': 'production', 'confirm_real_emission': False}):
            response = self.issue(self.order(), **body)
            self.assertEqual(response.status_code, 409, response.data)
            self.assertEqual(response.data['code'], 'production_confirmation_required')
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(self.numbers(), before)
        refusals = self.refusals()
        self.assertEqual({r.metadata['reason'] for r in refusals}, {'production_not_confirmed'})
        _no_secret(self, json.dumps([r.metadata for r in refusals]))

    def test_production_confirmed_issues_a_production_document(self):
        self.production_series()
        self.go_live('production')
        response = self.issue(self.order(), expected_environment='production', confirm_real_emission=True)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.PRODUCTION)

    def test_production_without_the_environment_is_never_issued_silently(self):
        self.production_series()
        self.go_live('production')
        response = self.issue(self.order(), confirm_real_emission=True)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_missing', 'production'))
        self.assertFalse(FiscalDocument.objects.exists())

    def test_the_screen_showed_beta_and_the_server_operates_production(self):
        self.production_series()
        self.go_live('production')
        before = self.numbers()
        response = self.issue(self.order(), expected_environment='beta', confirm_real_emission=True)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_changed', 'production'))
        self.assertEqual(self.numbers(), before)
        self.assertEqual(self.refusals()[0].metadata['reason'], 'environment_changed')

    def test_the_screen_showed_production_and_the_server_operates_beta(self):
        self.production_series()
        self.go_live('beta')
        before = self.numbers()
        response = self.issue(self.order(), expected_environment='production', confirm_real_emission=True)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_changed', 'beta'))
        self.assertEqual(self.numbers(), before)
        self.assertFalse(FiscalDocument.objects.exists())

    def test_an_existing_document_keeps_its_identity_without_asking_again(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        first = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual(first.status_code, 201, first.data)
        again = self.issue(order)                           # a retry, or «Firmar» on the same document
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data['id'], first.data['id'])
        self.assertEqual(FiscalDocument.objects.count(), 1)
        self.assertEqual(FiscalSeries.objects.get(environment='production').next_number, 2)

    def test_a_refusal_leaves_the_paid_sale_as_it_was(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        before = (order.status, order.paid, order.total, order.items.count())
        self.issue(order, expected_environment='beta')
        order.refresh_from_db()
        self.assertEqual((order.status, order.paid, order.total, order.items.count()), before)


class SecondReviewTest(_IssueBase):
    """Review 2 of #476: an existing document of another environment, the legal name, branches, echoes, H-11."""

    def test_a_document_of_another_environment_created_meanwhile_is_not_signed_under_this_click(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        first = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual(first.status_code, 201, first.data)
        stale = self.issue(order, expected_environment='beta')        # a screen that still showed BETA
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertEqual((stale.data['code'], stale.data['environment']), ('environment_changed', 'production'))
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_the_issuer_is_shown_with_its_legal_name(self):
        self.go_live('beta')
        body = self.context(self.order()).json()
        self.assertEqual(body['company']['legal_name'], 'EMPRESA PROD SAC')

    def test_a_user_of_another_branch_does_not_see_the_context(self):
        from rest_framework.test import APIClient
        from store.tests import _saas_branch

        self.go_live('beta')
        order = self.order()
        elsewhere = _saas_branch(self.company, 'Otra sucursal')
        user, _ = _p2d_member(self.company, 'otra_sucursal', ['company.view', 'sales.fiscal.view',
                                                                'sales.fiscal.issue'], branches=[elsewhere])
        client = APIClient()
        client.force_authenticate(user)
        self.assertEqual(self.context(order, client).status_code, 404)

    def test_a_client_value_is_never_echoed_nor_audited(self):
        self.production_series()
        self.go_live('production')
        response = self.issue(self.order(), expected_environment='<script>x</script>', confirm_real_emission=True)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertNotIn('script', response.data['detail'])
        self.assertNotIn('script', json.dumps([r.metadata for r in self.refusals()]))

    def test_a_missing_environment_in_production_is_audited_as_missing(self):
        self.production_series()
        self.go_live('production')
        self.issue(self.order(), confirm_real_emission=True)
        self.assertEqual([r.metadata['reason'] for r in self.refusals()], ['environment_missing'])

    def test_the_context_says_a_test_payment_is_not_issued_in_production_and_names_no_secret(self):
        from django.utils import timezone

        from store.models import PaymentTransaction

        self.production_series()
        self.go_live('production')
        order = self.order()
        PaymentTransaction.objects.create(
            order=order, provider='izipay', transaction_id='TX-test', order_number=f'ORD-{order.pk}',
            amount=order.total, currency='PEN', environment='test',
            status=PaymentTransaction.Status.AUTHORIZED, confirmed_at=timezone.now())
        response = self.context(order)
        body = response.json()
        self.assertFalse(body['can_issue'])
        self.assertTrue(any('prueba' in p for p in body['problems']), body['problems'])
        _no_secret(self, response.content.decode())

    def test_with_issuing_off_the_reason_is_said_once(self):
        with override_settings(FISCAL_ENABLED=False):
            body = self.context(self.order()).json()
        self.assertEqual(len(body['problems']), len(set(body['problems'])))
        self.assertEqual(sum('habilitada' in p for p in body['problems']), 1, body['problems'])

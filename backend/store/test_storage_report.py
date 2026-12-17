"""MEDIA-OPT-01 · E — Configuración › Almacenamiento: the company's own figures, read-only, `company.manage` only."""
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from store import used_photo_retention as retention
from store.models import AdminAuditLog, CompanySettings, MediaRetentionRun, OrderUnit, StorefrontImage, UnitPhoto
from store.test_used_photo_retention import _ROOT, RetentionBase
from store.tests import _p2d_member, _p3_company

URL = '/api/admin/storage/'


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class StorageReportTest(RetentionBase):
    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'stor_admin', ['company.view', 'company.manage'])

    def get(self, user=None, company=None):
        client = APIClient()
        client.force_authenticate(user or self.manager)
        return client.get(f'{URL}?company={(company or self.company).pk}')

    def test_the_simulation_says_what_would_happen_and_writes_nothing(self):
        before = (StorefrontImage.objects.count(), AdminAuditLog.objects.count(), UnitPhoto.objects.count())
        files = {p.pk: (p.image_url, self.stored(p).storage_key) for p in (self.primary, self.back, self.defect)}
        res = self.get()
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual((body['simulation']['purge'], body['simulation']['thumbnail']), (1, 1))
        self.assertIn('evidence_defect', [row['code'] for row in body['simulation']['kept_by_reason']])
        self.assertGreater(body['storage']['commercial']['bytes'], 0)
        self.assertIsNone(body['last_run'])
        self.assertEqual(before, (StorefrontImage.objects.count(), AdminAuditLog.objects.count(),
                                  UnitPhoto.objects.count()))
        self.assertFalse(MediaRetentionRun.objects.exists())
        for photo in (self.primary, self.back, self.defect):
            url, key = files[photo.pk]
            photo.refresh_from_db()
            self.assertEqual((photo.image_url, photo.retention_stage), (url, 'original'))
            self.assertTrue(self.exists(key), 'the simulation must leave every file on disk')

    def test_after_a_pass_it_shows_the_saving_and_the_last_run(self):
        OrderUnit.objects.filter(unit=self.unit).update(left_at=timezone.now() - timedelta(days=10))
        with self.captureOnCommitCallbacks(execute=True):
            retention.run(apply=True, company=self.company)
        body = self.get().json()
        self.assertEqual(body['optimised']['photos'], 2)
        self.assertGreater(body['optimised']['bytes_saved'], 0)
        self.assertEqual(body['last_run']['done'], {'compacted': 2})
        self.assertEqual(body['last_run']['errors'], 0)

    def test_only_a_manager_of_the_company_reads_it(self):
        reader, _ = _p2d_member(self.company, 'stor_reader', ['company.view'])
        self.assertEqual(self.get(reader).status_code, 403)
        other = _p3_company('stor-otra', 'Otra')
        stranger, _ = _p2d_member(other, 'stor_stranger', ['company.view', 'company.manage'])
        body = self.get(stranger, company=other).json()
        self.assertEqual(body['storage']['commercial'], {'count': 0, 'bytes': 0})
        self.assertEqual(body['simulation']['purge'], 0)
        self.assertNotEqual(self.get(stranger).status_code, 200)


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class PhotoPolicyAuditTest(RetentionBase):
    """Audit of R23 (P2): a change to the photo policy says what it was and what it is now."""

    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'pol_admin', ['company.view', 'company.manage'])
        self.set_policy(compact=False, months=None, legal=None, warranty=90)

    def patch(self, body):
        client = APIClient()
        client.force_authenticate(self.manager)
        return client.patch(f'/api/admin/company-settings/?company={self.company.pk}', body, format='json')

    def test_a_policy_change_records_the_old_and_new_values(self):
        res = self.patch({'used_photo_compact_after_sale': True, 'used_photo_retention_months': 6})
        self.assertEqual(res.status_code, 200, res.content)
        log = AdminAuditLog.objects.get(action='used_photo_policy_changed')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertEqual(log.metadata['changes'], {
            'used_photo_compact_after_sale': {'old': False, 'new': True},
            'used_photo_retention_months': {'old': None, 'new': 6},
        })

    def test_the_legal_term_is_recorded_too(self):
        res = self.patch({'used_photo_legal_retention_months': 24})
        self.assertEqual(res.status_code, 200, res.content)
        log = AdminAuditLog.objects.get(action='used_photo_policy_changed')
        self.assertEqual(log.metadata['changes'], {'used_photo_legal_retention_months': {'old': None, 'new': 24}})

    def test_the_entry_and_the_change_are_saved_together(self):
        with mock.patch.object(AdminAuditLog, 'log', side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                self.patch({'used_photo_retention_months': 6})
        self.assertIsNone(CompanySettings.objects.get(company=self.company).used_photo_retention_months)

    def test_other_settings_leave_no_policy_entry(self):
        res = self.patch({'phone': '+51 999 111 222', 'used_photo_retention_months': None})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(AdminAuditLog.objects.filter(action='used_photo_policy_changed').exists())

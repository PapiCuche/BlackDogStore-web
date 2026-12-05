"""
SUNAT 1033 — the administrative review (docs/adr-fiscal-1033-review.md; migration 0202).

After a 1033 («registrado previamente con otros datos») SUNAT holds THIS number with OTHER content. G5 (#467) keeps
the document `submission_unknown`, never resends it and applies no CDR verdict without proof of content. This
procedure only RECORDS that a person reviewed it with the accountant: what was seen on SUNAT's portal, the outcome,
the evidence. It is not a fiscal acceptance or rejection, it never changes the document, never sends, never frees the
number, and the production preflight stays NO-GO.

No test here talks to SUNAT: every provider is a fake.
"""
import atexit
import shutil
import tempfile
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from store.fiscal.provider import ProviderOutcome, ProviderResult
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import (
    get_or_create_fiscal_document, reconcile_fiscal_document, sign_fiscal_document, submit_fiscal_document,
)
from store.models import (
    AdminAuditLog, FiscalAdministrativeReview, FiscalAdministrativeReviewEvidence, FiscalDocument,
    FiscalDocumentStatus, FiscalDocumentType, FiscalSeries, FiscalSubmissionAttempt, Order, OrderItem,
)
from store.tests import (
    _FakeConsultProvider, _FakeProvider, _accepted, _c1_product, _c1_stock, _p2d_member, _p3_company,
    _resolved_cdr,
)

RUC = '20100066603'
KEY, CERT = self_signed_pem(RUC)
ON = dict(FISCAL_ENABLED=True, FISCAL_SOL_RUC=RUC, FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos',
          FISCAL_CERT_PEM=CERT.decode(), FISCAL_KEY_PEM=KEY.decode())
_ROOT = tempfile.mkdtemp(prefix='rev1033-')
# Only the creating process removes it: `--parallel` workers share it (test_parallel_tempdir_guard).
atexit.register(shutil.rmtree, _ROOT, True)
STORAGE = dict(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT)

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32

User = get_user_model()


@override_settings(**ON, **STORAGE)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.company = _p3_company('rev1033', 'Empresa 1033', tax_id=RUC, legal_name='EMPRESA 1033 SAC')
        self.branch = self.company.default_inventory_branch
        self.series = FiscalSeries.objects.create(
            company=self.company, document_type=FiscalDocumentType.INVOICE, series='F001')
        self.product = _c1_product(self.company, 'Articulo 1033', '118.00')
        _c1_stock(self.branch, self.product, 20)
        self.issuer, _ = _p2d_member(self.company, 'rev1033_emisor',
                                     ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue'])
        self.master = User.objects.create_superuser('rev1033_master', 'master@example.com', 'x')

    def order(self):
        order = Order.objects.create(
            company=self.company, customer_name='CLIENTE SAC', document_type=Order.DocumentType.RUC,
            document_number='20000000001', receipt_type=Order.ReceiptType.FACTURA, total=Decimal('118.00'),
            discount_amount=Decimal('0.00'), subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'),
            tax_amount=Decimal('18.00'), tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN',
            status=Order.Status.PAID, paid=True, paid_at=timezone.now(), fulfillment_branch=self.branch)
        OrderItem.objects.create(order=order, product=self.product, quantity=1, price=Decimal('118.00'))
        return order

    def sent(self, result):
        document, _ = get_or_create_fiscal_document(self.order(), expected_environment='beta')
        document = sign_fiscal_document(document, key_pem=KEY, cert_pem=CERT)
        submit_fiscal_document(document, _FakeProvider(result))
        return FiscalDocument.objects.get(pk=document.pk)

    def registered_elsewhere(self):
        return self.sent(ProviderResult(outcome=ProviderOutcome.UNKNOWN_RESPONSE, response_code='1033',
                                        safe_message='El comprobante fue registrado previamente con otros datos'))

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def url(self, document, suffix=''):
        return f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/{suffix}?company={self.company.pk}'

    def body(self, document, **overrides):
        data = {
            'confirm': document.document_id,
            'outcome': 'other_document',
            'accountant_name': 'CPC Ana Pérez',
            'accountant_registration': 'Matrícula 12345',
            'portal_result': 'Consulta de validez: F001-1 figura con otro importe y otro adquirente.',
            'notes': 'Se conserva la captura.',
        }
        data.update(overrides)
        return data

    def record(self, document, user=None, files=(), **overrides):
        data = self.body(document, **overrides)
        if files:
            data['evidence'] = list(files)
        return self.client_for(user or self.master).post(self.url(document), data, format='multipart')

    def snapshot(self, document):
        row = FiscalDocument.objects.get(pk=document.pk)
        return (row.status, row.series, row.number, row.sunat_response_code, row.signed_xml, row.updated_at,
                FiscalSeries.objects.get(pk=self.series.pk).next_number,
                FiscalSubmissionAttempt.objects.filter(document=row).count())


class OnlyTheMasterRecordsTest(_Base):
    def test_the_master_records_a_review(self):
        document = self.registered_elsewhere()
        response = self.record(document)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        review = FiscalAdministrativeReview.objects.get()
        self.assertEqual(review.document_id, document.pk)
        self.assertEqual(review.company_id, self.company.pk)
        self.assertEqual(review.sequence, 1)
        self.assertEqual(review.outcome, 'other_document')
        self.assertEqual(review.accountant_name, 'CPC Ana Pérez')
        self.assertEqual(review.reviewed_by, self.master)
        self.assertEqual(review.reviewed_by_name, 'rev1033_master')
        self.assertEqual(review.document_status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertEqual(response.data['review']['outcome_label'], 'SUNAT tiene otro comprobante con este número')

    def test_a_company_member_with_every_fiscal_capability_is_refused_and_audited(self):
        document = self.registered_elsewhere()
        response = self.record(document, user=self.issuer)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.data)
        self.assertFalse(FiscalAdministrativeReview.objects.exists())
        refusal = AdminAuditLog.objects.get(action='fiscal_1033_review_refused')
        # Platform-only row (P3, review I1): the company travels in the metadata, never in the row's company.
        self.assertIsNone(refusal.company_id)
        self.assertEqual(refusal.metadata['company_id'], self.company.pk)
        self.assertEqual(refusal.metadata['reason'], 'not_master')

    def test_a_company_administrator_is_refused_too(self):
        document = self.registered_elsewhere()
        admin, _ = _p2d_member(self.company, 'rev1033_admin', [
            'company.view', 'company.manage', 'roles.manage', 'sales.fiscal.view', 'sales.fiscal.issue'])
        self.assertEqual(self.record(document, user=admin).status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(FiscalAdministrativeReview.objects.exists())

    def test_another_companys_member_sees_no_such_document(self):
        document = self.registered_elsewhere()
        other = _p3_company('rev1033-otra', 'Otra empresa', tax_id='20100066604', legal_name='OTRA SAC')
        outsider, _ = _p2d_member(other, 'rev1033_otro', ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue'])
        client = self.client_for(outsider)
        for response in (
            client.get(f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/'),
            client.post(f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/',
                        self.body(document), format='multipart'),
        ):
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.data)
        self.assertFalse(FiscalAdministrativeReview.objects.exists())

    def test_the_master_operating_another_company_does_not_reach_it(self):
        document = self.registered_elsewhere()
        other = _p3_company('rev1033-otra2', 'Otra empresa 2', tax_id='20100066605', legal_name='OTRA 2 SAC')
        response = self.client_for(self.master).post(
            f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/?company={other.pk}',
            self.body(document), format='multipart')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_without_fiscal_view_the_history_is_refused(self):
        document = self.registered_elsewhere()
        nobody, _ = _p2d_member(self.company, 'rev1033_nadie', ['company.view'])
        response = self.client_for(nobody).get(f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_only_the_master_may_record(self):
        document = self.registered_elsewhere()
        viewer = self.client_for(self.issuer).get(
            f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/')
        self.assertEqual(viewer.status_code, status.HTTP_200_OK, viewer.data)
        self.assertTrue(viewer.data['applies'])
        self.assertFalse(viewer.data['can_record'])
        self.assertFalse(viewer.data['can_download_evidence'])
        self.assertIn('no es una aceptación ni un rechazo', viewer.data['notice'])
        master = self.client_for(self.master).get(self.url(document))
        self.assertTrue(master.data['can_record'])
        self.assertTrue(master.data['can_download_evidence'])


class OnlyTheMasterSeesTheHistoryTest(_Base):
    """
    Owner decision P3 (2026-12-03): the full history (accountant, notes, portal text, evidence, corrections, who
    recorded it) is the MASTER's. Whoever holds `sales.fiscal.view` reads a SUMMARY of the incident, enforced by the
    endpoint, not by the screen.
    """

    PRIVATE = ('CPC Ana Pérez', 'Matrícula 12345', 'otro importe', 'Se conserva la captura', 'rev1033_master',
               'reviews', 'accountant', 'sha256', 'corrects', 'storage', '.pdf')

    def test_a_fiscal_viewer_reads_only_the_summary(self):
        document = self.registered_elsewhere()
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        self.record(document, outcome='same_document', corrects=str(FiscalAdministrativeReview.objects.get().pk))
        response = self.client_for(self.issuer).get(
            f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(set(response.data), {'identifier', 'applies', 'can_record', 'can_download_evidence',
                                              'notice', 'summary'})
        summary = response.data['summary']
        self.assertTrue(summary['reviewed'])
        self.assertEqual(summary['last_outcome'], 'same_document')
        self.assertIn('1033 — revisión administrativa registrada el', summary['text'])
        self.assertIn('SUNAT tiene este mismo comprobante', summary['text'])
        rendered = str(response.data)
        for private in self.PRIVATE:
            with self.subTest(private=private):
                self.assertNotIn(private, rendered)

    def test_without_a_review_the_summary_says_so(self):
        document = self.registered_elsewhere()
        summary = self.client_for(self.issuer).get(
            f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/').data['summary']
        self.assertFalse(summary['reviewed'])
        self.assertEqual(summary['text'], '1033 — sin revisión administrativa')

    def test_the_master_reads_the_full_history_and_the_summary(self):
        document = self.registered_elsewhere()
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        data = self.client_for(self.master).get(self.url(document)).data
        self.assertEqual(len(data['reviews']), 1)
        self.assertEqual(data['reviews'][0]['accountant_name'], 'CPC Ana Pérez')
        self.assertEqual(data['reviews'][0]['reviewed_by'], 'rev1033_master')
        self.assertEqual(len(data['reviews'][0]['evidence']), 1)
        self.assertTrue(data['summary']['reviewed'])
        self.assertEqual(len(data['outcomes']), 3)

    def test_another_companys_viewer_downloads_nothing(self):
        document = self.registered_elsewhere()
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        evidence = FiscalAdministrativeReviewEvidence.objects.get()
        other = _p3_company('rev1033-otra3', 'Otra empresa 3', tax_id='20100066606', legal_name='OTRA 3 SAC')
        outsider, _ = _p2d_member(other, 'rev1033_otro3', ['company.view', 'sales.fiscal.view'])
        response = self.client_for(outsider).get(
            f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/evidence/{evidence.pk}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class TheTypedConfirmationTest(_Base):
    def test_a_missing_or_different_identifier_is_refused_and_audited(self):
        document = self.registered_elsewhere()
        for confirm in ('', 'F001-999', document.document_id.lower(), 'si'):
            with self.subTest(confirm=confirm):
                response = self.record(document, confirm=confirm)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertFalse(FiscalAdministrativeReview.objects.exists())
        reasons = set(AdminAuditLog.objects.filter(action='fiscal_1033_review_refused')
                      .values_list('metadata__reason', flat=True))
        self.assertEqual(reasons, {'confirmation_mismatch'})

    def test_surrounding_spaces_are_forgiven(self):
        document = self.registered_elsewhere()
        response = self.record(document, confirm=f'  {document.document_id} ')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)


class WhatTheReviewRequiresTest(_Base):
    def test_required_fields_and_a_known_outcome(self):
        document = self.registered_elsewhere()
        for field, value in (('accountant_name', ''), ('portal_result', '   '), ('outcome', 'rejected'),
                             ('outcome', ''), ('accountant_name', 'x' * 151), ('portal_result', 'x' * 2001),
                             ('notes', 'x' * 2001), ('accountant_registration', 'x' * 61)):
            with self.subTest(field=field, value=value[:10]):
                response = self.record(document, **{field: value})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
                self.assertIn(field, response.data['errors'])
        self.assertFalse(FiscalAdministrativeReview.objects.exists())
        refusal = AdminAuditLog.objects.filter(action='fiscal_1033_review_refused').first()
        self.assertEqual(refusal.metadata['reason'], 'invalid')
        # The values are never in the audit, only which fields failed.
        self.assertNotIn('xxxxxxxx', str(refusal.metadata))

    def test_the_three_outcomes(self):
        document = self.registered_elsewhere()
        for outcome in ('other_document', 'same_document', 'inconclusive'):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.record(document, outcome=outcome).status_code, status.HTTP_201_CREATED)
        self.assertEqual(list(FiscalAdministrativeReview.objects.order_by('sequence')
                              .values_list('sequence', flat=True)), [1, 2, 3])

    def test_a_document_without_1033_is_refused(self):
        document = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        # The procedure does not apply: said first (409), whatever was typed as confirmation.
        response = self.record(document, confirm='otra cosa')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.data)
        self.assertEqual(AdminAuditLog.objects.get(action='fiscal_1033_review_refused').metadata['reason'],
                         'not_registered_elsewhere')
        listing = self.client_for(self.master).get(self.url(document))
        self.assertFalse(listing.data['applies'])
        self.assertFalse(listing.data['can_record'])

    def test_a_document_with_a_verdict_is_refused(self):
        document = self.registered_elsewhere()
        FiscalDocument.objects.filter(pk=document.pk).update(status=FiscalDocumentStatus.ACCEPTED)
        response = self.record(document)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.data)
        self.assertEqual(AdminAuditLog.objects.get(action='fiscal_1033_review_refused').metadata['reason'],
                         'has_verdict')


class AppendOnlyTest(_Base):
    def test_a_review_is_never_modified_nor_deleted(self):
        document = self.registered_elsewhere()
        self.record(document)
        review = FiscalAdministrativeReview.objects.get()
        review.notes = 'otra cosa'
        with self.assertRaises(ValueError):
            review.save()
        with self.assertRaises(ValueError):
            review.delete()
        with self.assertRaises(ValueError):
            FiscalAdministrativeReview.objects.filter(pk=review.pk).update(notes='x')
        with self.assertRaises(ValueError):
            FiscalAdministrativeReview.objects.filter(pk=review.pk).delete()
        self.assertEqual(FiscalAdministrativeReview.objects.get().notes, 'Se conserva la captura.')

    def test_no_route_edits_or_deletes(self):
        document = self.registered_elsewhere()
        self.record(document)
        client = self.client_for(self.master)
        for method in ('put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(client, method)(self.url(document), {}, format='json')
                self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(FiscalAdministrativeReview.objects.count(), 1)

    def test_a_correction_is_a_new_review_that_names_the_previous_one(self):
        document = self.registered_elsewhere()
        first = self.record(document, outcome='inconclusive').data['review']
        response = self.record(document, outcome='other_document', corrects=str(first['id']))
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['review']['corrects'], first['id'])
        self.assertEqual(response.data['review']['corrects_sequence'], 1)
        self.assertEqual(FiscalAdministrativeReview.objects.get(pk=first['id']).outcome, 'inconclusive')

    def test_a_correction_must_name_a_review_of_the_same_document(self):
        document = self.registered_elsewhere()
        other = self.registered_elsewhere()
        foreign = self.record(other).data['review']
        for corrects in (str(foreign['id']), '999999', 'abc'):
            with self.subTest(corrects=corrects):
                response = self.record(document, corrects=corrects)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
                self.assertIn('corrects', response.data['errors'])

    def test_the_audit_records_the_review_without_the_free_text(self):
        document = self.registered_elsewhere()
        self.record(document)
        entry = AdminAuditLog.objects.get(action='fiscal_1033_review_recorded')
        self.assertIsNone(entry.company_id)
        self.assertEqual(entry.metadata['company_id'], self.company.pk)
        self.assertEqual(entry.target_type, 'fiscal_document')
        self.assertEqual(entry.target_id, str(document.pk))
        self.assertEqual(entry.metadata['identifier'], document.document_id)
        self.assertEqual(entry.metadata['outcome'], 'other_document')
        self.assertEqual(entry.metadata['sequence'], 1)
        self.assertNotIn('Ana', str(entry.metadata))
        self.assertNotIn('otro importe', str(entry.metadata))


class TheReviewChangesNothingFiscalTest(_Base):
    def test_the_document_and_its_series_stay_exactly_as_they_were(self):
        document = self.registered_elsewhere()
        before = self.snapshot(document)
        for outcome in ('other_document', 'same_document', 'inconclusive'):
            self.assertEqual(self.record(document, outcome=outcome).status_code, status.HTTP_201_CREATED)
        self.assertEqual(self.snapshot(document), before)

    def test_after_a_review_the_document_is_never_sent_again(self):
        document = self.registered_elsewhere()
        self.record(document, outcome='other_document')
        self.record(document, outcome='same_document')
        provider = _FakeProvider(_accepted())
        with mock.patch('store.fiscal_views.resolve_provider', return_value=provider):
            response = self.client_for(self.issuer).post(f'/api/admin/fiscal-documents/{document.pk}/submit/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.data)
        self.assertEqual(provider.calls, 0)
        self.assertEqual(FiscalSubmissionAttempt.objects.filter(document=document).count(), 1)

    def test_after_a_review_issuing_returns_the_same_document_and_number(self):
        document = self.registered_elsewhere()
        self.record(document, outcome='other_document')
        next_number = FiscalSeries.objects.get(pk=self.series.pk).next_number
        again, created = get_or_create_fiscal_document(document.order, expected_environment=document.environment)
        self.assertFalse(created)
        self.assertEqual((again.pk, again.number), (document.pk, document.number))
        self.assertEqual(FiscalSeries.objects.get(pk=self.series.pk).next_number, next_number)
        self.assertEqual(FiscalDocument.objects.filter(order=document.order).count(), 1)

    def test_after_a_review_the_lookup_still_applies_no_verdict_without_proof(self):
        document = self.registered_elsewhere()
        self.record(document, outcome='same_document')
        for verdict, code in ((ProviderOutcome.ACCEPTED, '0'), (ProviderOutcome.REJECTED, '2335')):
            with self.subTest(verdict=verdict):
                outcome = reconcile_fiscal_document(
                    FiscalDocument.objects.get(pk=document.pk),
                    _FakeConsultProvider(_resolved_cdr(reference_id=document.document_id, outcome=verdict,
                                                       response_code=code)))
                self.assertEqual(outcome.action, 'content_unverified')
                self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status,
                                 FiscalDocumentStatus.SUBMISSION_UNKNOWN)

    def test_the_payload_still_offers_no_send_and_no_retry(self):
        from store.fiscal_views import document_payload

        document = self.registered_elsewhere()
        self.record(document, outcome='other_document')
        payload = document_payload(FiscalDocument.objects.get(pk=document.pk))
        self.assertFalse(payload['can_submit'])
        self.assertFalse(payload['can_retry'])
        self.assertTrue(payload['registered_with_other_data'])
        self.assertEqual(payload['status'], FiscalDocumentStatus.SUBMISSION_UNKNOWN)


class ThePreflightStaysNoGoTest(_Base):
    def queue(self, target):
        from store import fiscal_preflight

        return [check for check in fiscal_preflight._queue(self.company, target, timezone.now())
                if '1033' in check.detail]

    def test_production_stays_no_go_and_says_it_was_reviewed(self):
        from store import fiscal_preflight

        document = self.registered_elsewhere()
        FiscalDocument.objects.filter(pk=document.pk).update(environment='production')
        before = self.queue('production')
        self.assertEqual([check.level for check in before], [fiscal_preflight.NO_GO])
        self.assertIn(document.document_id, before[0].detail)
        self.assertIn('sin revisión administrativa', before[0].detail)

        self.record(document, outcome='same_document')
        after = self.queue('production')
        self.assertEqual([check.level for check in after], [fiscal_preflight.NO_GO])
        self.assertIn('revisado administrativamente', after[0].detail)
        self.assertIn('SUNAT tiene este mismo comprobante', after[0].detail)
        self.assertIn('no acepta ni rechaza', after[0].detail)
        self.assertEqual(fiscal_preflight.verdict(fiscal_preflight._queue(self.company, 'production',
                                                                          timezone.now())), fiscal_preflight.NO_GO)

    def test_beta_only_warns(self):
        from store import fiscal_preflight

        document = self.registered_elsewhere()
        self.record(document)
        self.assertEqual([check.level for check in self.queue(document.environment)], [fiscal_preflight.WARN])

    def test_the_latest_review_is_the_one_shown(self):
        document = self.registered_elsewhere()
        self.record(document, outcome='inconclusive')
        self.record(document, outcome='other_document')
        detail = self.queue(document.environment)[0].detail
        self.assertIn('SUNAT tiene otro comprobante con este número', detail)
        self.assertNotIn('No concluyente', detail)

    def test_a_document_with_a_verdict_is_not_listed(self):
        document = self.registered_elsewhere()
        FiscalDocument.objects.filter(pk=document.pk).update(status=FiscalDocumentStatus.ACCEPTED)
        self.assertEqual(self.queue(document.environment), [])


class TheEvidenceIsPrivateTest(_Base):
    def test_evidence_is_stored_privately_with_its_hash(self):
        import hashlib

        document = self.registered_elsewhere()
        response = self.record(document, files=[
            SimpleUploadedFile('consulta DNI 12345678.pdf', PDF, content_type='application/pdf'),
            SimpleUploadedFile('captura.png', PNG, content_type='image/png'),
        ])
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        rows = list(FiscalAdministrativeReviewEvidence.objects.order_by('pk'))
        self.assertEqual([row.mime_type for row in rows], ['application/pdf', 'image/png'])
        self.assertEqual(rows[0].sha256, hashlib.sha256(PDF).hexdigest())
        self.assertEqual(rows[0].byte_size, len(PDF))
        self.assertTrue(rows[0].storage_key.startswith(
            f'companies/{self.company.pk}/fiscal/{document.pk}/review/'))
        # The uploader's file name (which may carry personal data) is not kept anywhere.
        self.assertNotIn('12345678', rows[0].storage_key)
        self.assertNotIn('12345678', str(response.data))
        self.assertNotIn('url', response.data['review']['evidence'][0])
        audit = AdminAuditLog.objects.get(action='fiscal_1033_review_recorded')
        self.assertEqual(audit.metadata['evidence_sha256'], [row.sha256 for row in rows])

    def test_the_type_is_decided_by_the_bytes(self):
        document = self.registered_elsewhere()
        response = self.record(document, files=[
            SimpleUploadedFile('consulta.pdf', b'MZ\x90\x00 not a pdf', content_type='application/pdf')])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('evidence', response.data['errors'])
        self.assertFalse(FiscalAdministrativeReview.objects.exists())

    def test_size_and_count_are_bounded(self):
        document = self.registered_elsewhere()
        with override_settings(FISCAL_REVIEW_EVIDENCE_MAX_BYTES=16):
            big = self.record(document, files=[SimpleUploadedFile('a.pdf', PDF, content_type='application/pdf')])
        self.assertEqual(big.status_code, status.HTTP_400_BAD_REQUEST, big.data)
        many = self.record(document, files=[
            SimpleUploadedFile(f'{index}.pdf', PDF, content_type='application/pdf') for index in range(4)])
        self.assertEqual(many.status_code, status.HTTP_400_BAD_REQUEST, many.data)
        self.assertFalse(FiscalAdministrativeReview.objects.exists())
        self.assertFalse(FiscalAdministrativeReviewEvidence.objects.exists())

    def test_only_the_master_downloads_it_and_it_is_audited(self):
        document = self.registered_elsewhere()
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        evidence = FiscalAdministrativeReviewEvidence.objects.get()
        path = f'evidence/{evidence.pk}/'
        refused = self.client_for(self.issuer).get(
            f'/api/admin/fiscal-documents/{document.pk}/administrative-reviews/{path}')
        self.assertEqual(refused.status_code, status.HTTP_403_FORBIDDEN)
        served = self.client_for(self.master).get(self.url(document, path))
        self.assertEqual(served.status_code, status.HTTP_200_OK)
        self.assertEqual(served.content, PDF)
        self.assertEqual(served['Content-Type'], 'application/pdf')
        self.assertIn('attachment;', served['Content-Disposition'])
        self.assertIn(document.document_id, served['Content-Disposition'])
        self.assertIn('no-store', served['Cache-Control'])
        self.assertEqual(served['X-Content-Type-Options'], 'nosniff')
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_1033_review_evidence_downloaded', company=None,
                                                     metadata__company_id=self.company.pk).exists())

    def test_an_evidence_of_another_document_is_not_found(self):
        document = self.registered_elsewhere()
        other = self.registered_elsewhere()
        self.record(other, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        evidence = FiscalAdministrativeReviewEvidence.objects.get()
        response = self.client_for(self.master).get(self.url(document, f'evidence/{evidence.pk}/'))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_a_failed_save_leaves_no_orphan_in_storage(self):
        import os

        def stored():
            # The whole shared root: ids repeat between tests, so a path by id could hold an earlier test's file.
            return {os.path.join(folder, name) for folder, _sub, names in os.walk(_ROOT) for name in names}

        document = self.registered_elsewhere()
        before = stored()
        saved = []
        real_save = __import__('store.evidence_storage', fromlist=['save']).save

        def spy(key, content):
            saved.append(key)
            return real_save(key, content)

        with mock.patch('store.fiscal_review_services.storage.save', side_effect=spy), \
                mock.patch('store.fiscal_review_services._next_sequence', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        self.assertEqual(len(saved), 1)               # it did reach the storage before failing
        self.assertEqual(stored(), before)            # and removed what it wrote


class TheEvidenceIntegrityTest(_Base):
    """Owner decision P4: the stored SHA-256 is checked on every download; a file that changed is never served."""

    def test_a_file_changed_in_storage_is_refused_and_audited(self):
        import os

        document = self.registered_elsewhere()
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        evidence = FiscalAdministrativeReviewEvidence.objects.get()
        with open(os.path.join(_ROOT, evidence.storage_key), 'wb') as handle:
            handle.write(PDF.replace(b'1.4', b'1.7'))
        response = self.client_for(self.master).get(self.url(document, f'evidence/{evidence.pk}/'))
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertNotIn(b'%PDF', response.content)
        failure = AdminAuditLog.objects.get(action='fiscal_1033_review_evidence_integrity_failed')
        self.assertIsNone(failure.company_id)
        self.assertEqual(failure.metadata['company_id'], self.company.pk)
        self.assertEqual(failure.metadata['expected_sha256'], evidence.sha256)
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_1033_review_evidence_downloaded').exists())


class NoReviewLiftsTheNoGoTest(_Base):
    """
    Owner decision P2: no administrative review removes the NO-GO by itself; fiscal and administrative states stay
    apart. Only reconciliation with a CDR that proves the content settles the document.
    """

    def production_1033_levels(self):
        from store import fiscal_preflight

        return [check.level for check in fiscal_preflight._queue(self.company, 'production', timezone.now())
                if '1033' in check.detail]

    def test_every_outcome_and_every_correction_keeps_it_no_go(self):
        from store import fiscal_preflight

        document = self.registered_elsewhere()
        FiscalDocument.objects.filter(pk=document.pk).update(environment='production')
        previous = None
        for outcome in ('inconclusive', 'other_document', 'same_document', 'same_document'):
            with self.subTest(outcome=outcome):
                extra = {'corrects': str(previous)} if previous else {}
                previous = self.record(document, outcome=outcome, **extra).data['review']['id']
                self.assertEqual(self.production_1033_levels(), [fiscal_preflight.NO_GO])
                self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status,
                                 FiscalDocumentStatus.SUBMISSION_UNKNOWN)

    def test_the_level_does_not_read_the_reviews(self):
        from store import fiscal_preflight

        document = self.registered_elsewhere()
        FiscalDocument.objects.filter(pk=document.pk).update(environment='production')
        with mock.patch('store.fiscal_review_services.latest_reviews', return_value={}):
            without = self.production_1033_levels()
        self.record(document, outcome='same_document')
        self.assertEqual(self.production_1033_levels(), without)
        self.assertEqual(without, [fiscal_preflight.NO_GO])

    def test_only_a_cdr_that_proves_the_content_settles_it(self):
        from store.test_sunat_submission_unknown import _cdr_with_hash

        document = self.registered_elsewhere()
        self.record(document, outcome='same_document')
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(
            _cdr_with_hash(document.document_id, document.digest_value)))
        self.assertEqual(outcome.action, 'reconciled')
        self.assertTrue(FiscalDocument.objects.get(pk=document.pk).is_accepted)

    def test_no_module_decides_anything_from_a_review(self):
        """The reviews are read only by their own module, their views, the preflight's text and the models."""
        import re
        from pathlib import Path

        store = Path(__file__).resolve().parent
        allowed = {'models.py', 'fiscal_review_services.py', 'fiscal_review_views.py', 'fiscal_preflight.py',
                   'urls.py', 'request_limits.py'}
        pattern = re.compile(r'FiscalAdministrativeReview|administrative_reviews|fiscal_review_services')
        readers = {path.name for path in store.rglob('*.py')
                   if 'migrations' not in path.parts and not path.name.startswith('test')
                   and pattern.search(path.read_text(encoding='utf-8'))}
        self.assertEqual(readers - allowed, set())
        preflight = (store / 'fiscal_preflight.py').read_text(encoding='utf-8')
        # In the preflight the reviews only feed the sentence: the level is decided before they are read.
        block = preflight[preflight.index('def _registered_elsewhere'):preflight.index('def _consult')]
        self.assertIn('NO_GO if production else WARN', block)
        self.assertNotRegex(block, r'if [^\n]*review[^\n]*:\n[^\n]*NO_GO|GO if [^\n]*review')


class TheAuditStaysWithThePlatformTest(_Base):
    """
    Review I1 (P3): the review's audit rows name the reviewer, the sequence, the evidence hashes. A company member
    with `memberships.view` reads the company's audit log; these rows must not be in it. They are written without a
    company (platform-only rows, as `AdminAuditLogListView` already treats them), the company id in the metadata.
    """

    def test_a_company_member_who_reads_the_audit_log_does_not_see_them(self):
        document = self.registered_elsewhere()
        self.record(document, user=self.issuer)                   # refused: audited
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        evidence = FiscalAdministrativeReviewEvidence.objects.get()
        self.client_for(self.master).get(self.url(document, f'evidence/{evidence.pk}/'))
        actions = {'fiscal_1033_review_refused', 'fiscal_1033_review_recorded',
                   'fiscal_1033_review_evidence_downloaded'}
        self.assertEqual(set(AdminAuditLog.objects.filter(action__in=actions).values_list('action', flat=True)),
                         actions)
        auditor, _ = _p2d_member(self.company, 'rev1033_auditor', ['company.view', 'memberships.view'])
        response = self.client_for(auditor).get('/api/admin/audit-logs/?page_size=200')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        seen = {row['action'] for row in response.data['results']}
        self.assertFalse(seen & actions, seen)
        self.assertNotIn('rev1033_master', str(response.data))
        listing = self.client_for(self.master).get('/api/admin/audit-logs/?page_size=200&action=fiscal_1033')
        self.assertEqual({row['action'] for row in listing.data['results']}, actions)


class AMissingEvidenceFileTest(_Base):
    """Review I2: a file gone from storage is an integrity failure (409, audited); a storage that cannot answer is 503,
    audited too."""

    def setUp(self):
        super().setUp()
        self.document = self.registered_elsewhere()
        self.record(self.document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        self.evidence = FiscalAdministrativeReviewEvidence.objects.get()

    def download(self):
        return self.client_for(self.master).get(self.url(self.document, f'evidence/{self.evidence.pk}/'))

    def test_a_deleted_file_is_an_audited_integrity_failure(self):
        import os

        os.remove(os.path.join(_ROOT, self.evidence.storage_key))
        response = self.download()
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.data)
        self.assertNotIn('imagen', response.data['detail'])
        failure = AdminAuditLog.objects.get(action='fiscal_1033_review_evidence_integrity_failed')
        self.assertTrue(failure.metadata['missing'])
        self.assertIsNone(failure.metadata['found_sha256'])
        self.assertEqual(failure.metadata['expected_sha256'], self.evidence.sha256)
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_1033_review_evidence_downloaded').exists())

    def test_a_storage_that_cannot_answer_is_503_and_audited(self):
        from store import evidence_storage

        with mock.patch.object(evidence_storage, 'open_stream',
                               side_effect=evidence_storage.EvidenceStorageError('No se pudo leer la imagen.')):
            response = self.download()
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE, response.data)
        self.assertNotIn('imagen', response.data['detail'])
        self.assertTrue(AdminAuditLog.objects.filter(
            action='fiscal_1033_review_evidence_storage_unavailable').exists())
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_1033_review_evidence_integrity_failed').exists())

    def test_a_failed_save_speaks_of_a_file_not_an_image(self):
        from store import evidence_storage

        with mock.patch.object(evidence_storage, 'save',
                               side_effect=evidence_storage.EvidenceStorageError('No se pudo guardar la imagen.')):
            response = self.record(self.document, files=[
                SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE, response.data)
        self.assertNotIn('imagen', response.data['detail'])
        self.assertIn('archivo', response.data['detail'])


class TheDatabaseKeepsItAppendOnlyTest(_Base):
    """
    Review I3: the ORM guards (`save`, `delete`, the default queryset) are not the only line. `bulk_create` refuses,
    and a PostgreSQL trigger refuses any UPDATE or DELETE of a review or an evidence row — even through
    `_base_manager` or raw SQL — except the one Django needs: `reviewed_by` set to NULL when that user is deleted.
    """

    def reviewed(self):
        document = self.registered_elsewhere()
        self.record(document, files=[SimpleUploadedFile('c.pdf', PDF, content_type='application/pdf')])
        return document, FiscalAdministrativeReview.objects.get(), FiscalAdministrativeReviewEvidence.objects.get()

    def test_bulk_create_is_refused_on_both_models(self):
        document, review, evidence = self.reviewed()
        clone = FiscalAdministrativeReview(
            company_id=review.company_id, document=document, sequence=1, outcome='inconclusive',
            accountant_name='x', portal_result='y', document_status='submission_unknown', reviewed_by_name='m')
        for kwargs in ({}, {'ignore_conflicts': True},
                       {'update_conflicts': True, 'unique_fields': ['document', 'sequence'],
                        'update_fields': ['outcome']}):
            with self.subTest(kwargs=sorted(kwargs)):
                with self.assertRaises(ValueError):
                    FiscalAdministrativeReview.objects.bulk_create([clone], **kwargs)
        with self.assertRaises(ValueError):
            FiscalAdministrativeReviewEvidence.objects.bulk_create([FiscalAdministrativeReviewEvidence(
                company_id=evidence.company_id, review=review, storage_key='k', mime_type='application/pdf',
                byte_size=1, sha256='0' * 64)])
        self.assertEqual(FiscalAdministrativeReview.objects.get().outcome, 'other_document')

    def test_the_database_refuses_updates_and_deletes(self):
        from django.db import DatabaseError, connection, transaction

        _document, review, evidence = self.reviewed()
        attempts = (
            lambda: FiscalAdministrativeReview._base_manager.filter(pk=review.pk).update(outcome='same_document'),
            lambda: FiscalAdministrativeReview._base_manager.filter(pk=review.pk)._raw_delete(connection.alias),
            lambda: FiscalAdministrativeReviewEvidence._base_manager.filter(pk=evidence.pk).update(sha256='0' * 64),
            lambda: FiscalAdministrativeReviewEvidence._base_manager.filter(pk=evidence.pk)._raw_delete(
                connection.alias),
        )
        for index, attempt in enumerate(attempts):
            with self.subTest(attempt=index):
                with self.assertRaises(DatabaseError):
                    with transaction.atomic():
                        attempt()
        with self.assertRaises(DatabaseError):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute('UPDATE store_fiscaladministrativereview SET notes = %s', ['reescrito'])
        self.assertEqual(FiscalAdministrativeReview.objects.get().notes, 'Se conserva la captura.')
        self.assertEqual(FiscalAdministrativeReviewEvidence.objects.get().sha256, evidence.sha256)

    def test_the_database_refuses_clearing_the_reviewer_together_with_anything_else(self):
        from django.db import DatabaseError, transaction

        _document, review, _evidence = self.reviewed()
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                FiscalAdministrativeReview._base_manager.filter(pk=review.pk).update(
                    reviewed_by=None, reviewed_by_name='otro')

    def test_deleting_the_reviewer_keeps_the_review_and_its_name(self):
        _document, review, _evidence = self.reviewed()
        self.master.delete()
        row = FiscalAdministrativeReview.objects.get(pk=review.pk)
        self.assertIsNone(row.reviewed_by_id)
        self.assertEqual(row.reviewed_by_name, 'rev1033_master')
        self.assertEqual(row.outcome, 'other_document')

    def test_the_document_and_the_company_cannot_be_deleted_from_under_a_review(self):
        from django.db.models import ProtectedError

        document, review, _evidence = self.reviewed()
        for victim in (FiscalDocument.objects.get(pk=document.pk), self.company):
            with self.subTest(victim=type(victim).__name__):
                with self.assertRaises(ProtectedError) as caught:
                    victim.delete()
                self.assertIn(review, caught.exception.protected_objects)
        self.assertTrue(FiscalAdministrativeReview.objects.filter(pk=review.pk).exists())


class TheUploadRouteHasItsOwnTierTest(SimpleTestCase):
    """Three evidence files of 5 MB do not fit the 1 MB default: the route has its own tier (and the proxy too)."""

    def test_three_full_files_fit_and_the_rest_of_the_api_keeps_the_default(self):
        from store import fiscal_review_services as svc
        from store import request_limits

        limit = request_limits.limit_for('/api/admin/fiscal-documents/7/administrative-reviews/')
        self.assertGreater(limit, svc.MAX_EVIDENCE_FILES * svc.evidence_max_bytes())
        self.assertEqual(request_limits.limit_for('/api/admin/fiscal-documents/7/submit/'),
                         request_limits.default_max_bytes())
        self.assertEqual(request_limits.limit_for('/api/admin/fiscal-documents/7/administrative-reviews/evidence/1/'),
                         request_limits.default_max_bytes())


class TheMigrationTest(SimpleTestCase):
    NODE = '0202_fiscal_administrative_review'

    def module(self):
        from importlib import import_module

        return import_module(f'store.migrations.{self.NODE}')

    def test_one_leaf(self):
        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(None, ignore_no_migrations=True)
        # One leaf, and this node under it (later nodes, e.g. 0203, depend on it).
        leaves = loader.graph.leaf_nodes('store')
        self.assertEqual(len(leaves), 1)
        self.assertIn(('store', self.NODE), loader.graph.forwards_plan(leaves[0]))

    def test_the_chain_guards_in_order(self):
        operations = self.module().Migration.operations
        names = [getattr(op.reverse_code, '__name__', '') for op in operations[-5:]]
        # The append-only trigger is created right before the guards (so, on reverse, dropped after them).
        self.assertEqual(getattr(operations[-6].code, '__name__', ''), 'create_append_only_triggers')
        self.assertEqual(getattr(operations[-6].reverse_code, '__name__', ''), 'drop_append_only_triggers')
        self.assertEqual(names, ['refuse_reverse_with_reviews', 'refuse_reverse_with_discarded_cdrs',
                                 'refuse_reverse_with_fiscal_credentials', 'refuse_reverse_with_trade_in_tickets',
                                 'refuse_reverse_with_quote_tickets'])

    def test_the_reverse_refuses_while_a_review_exists(self):
        model = mock.Mock()
        model.objects.count.return_value = 1
        apps = mock.Mock()
        apps.get_model.return_value = model
        with self.assertRaises(RuntimeError) as caught:
            self.module().refuse_reverse_with_reviews(apps, None)
        self.assertIn('0202', str(caught.exception))
        model.objects.count.return_value = 0
        self.assertIsNone(self.module().refuse_reverse_with_reviews(apps, None))

    def test_the_inherited_guards_refuse_too(self):
        module = self.module()
        credentials = mock.Mock()
        credentials.objects.exclude.return_value.count.return_value = 1
        apps = mock.Mock()
        apps.get_model.return_value = credentials
        with self.assertRaises(RuntimeError):
            module.refuse_reverse_with_fiscal_credentials(apps, None)
        attempts = mock.Mock()
        attempts.objects.filter.return_value.count.return_value = 1
        apps.get_model.return_value = attempts
        with self.assertRaises(RuntimeError):
            module.refuse_reverse_with_discarded_cdrs(apps, None)

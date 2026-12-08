"""
TRADE-IN-TICKET-01 — the trade-in quote's ticket: the owner's legend, the colour and the live status on the paper,
the automatic print when a quote is issued, and the channel through which the customer accepted.

What these tests hold:
  * the legend is the owner's sentence, word for word, on the A4, the 80 mm PDF and the ESC/POS roll; the validity is
    said by the exact instants, never by the legend; the other papers' legends did not move;
  * the device line carries the colour chosen in «Configuración» (its label only) and never a full IMEI; a current,
    unexpired issued or accepted revision prints «Estado: VIGENTE hasta …» in the company's zone; VENCIDA, REEMPLAZADA
    and NO ACEPTADA are unchanged and never say VIGENTE;
  * issuing enqueues ONE ticket on the branch's automatic ticket printer when its agent is connected (a retried or
    repeated issue never makes a second job); no printer, an offline agent or a failing queue never undo the issue
    and the answer says what happened; nothing but issuing prints by itself;
  * accepting needs the channel (presencial, WhatsApp, teléfono, correo, otro), recorded with who and when, shown to
    staff and never on the public page.
"""
from datetime import timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.utils import timezone

from store import document_legends as legends
from store import finance_test_support as fx
from store import trade_in_quote as quotes
from store import trade_in_quote_documents as documents
from store.models import (
    AdminAuditLog,
    ModelOption,
    PrintAgent,
    Printer,
    PrintJob,
    TradeInQuote,
    VariantAttribute,
    VariantOption,
)
from store.printing import services as printing
from store.test_trade_in_assessment import VALUE, imei
from store.test_trade_in_quote_documents import URL, DocumentsBase, papers, readable

OWNER_LEGEND = ('Cotización referencial sujeta a inspección y aprobación final. No constituye comprobante de pago ni '
                'aceptación definitiva del equipo.')


def status_line(quote_payload) -> str:
    return f"Estado: VIGENTE hasta {quote_payload['valid_until_display']}"


class LegendTest(DocumentsBase):
    def test_the_legend_is_the_owners_sentence_on_every_paper(self):
        self.assertEqual(legends.TRADE_IN_RECEPTION_LEGEND, OWNER_LEGEND)
        issued = self.issued()
        for kind, paper in papers(issued['id']).items():
            with self.subTest(kind=kind):
                text = readable(kind, paper)
                self.assertIn(OWNER_LEGEND, text)
                self.assertEqual(text.count('Cotización referencial'), 1)
                # The validity is the exact instants, never the legend's words.
                for gone in ('cuatro días', 'válida durante', 'verificación final'):
                    self.assertNotIn(gone, text)
                self.assertIn(issued['valid_until_display'], text)

    def test_another_validity_prints_the_same_legend(self):
        from store import trade_in_tariff as tariff

        tariff.update_policy(actor=self.boss, company=self.company, data={'quote_validity_hours': 48})
        issued = self.issued()
        for kind, paper in papers(issued['id']).items():
            with self.subTest(kind=kind):
                text = readable(kind, paper)
                self.assertIn(OWNER_LEGEND, text)
                self.assertNotIn('válida hasta el', text)
                self.assertIn(issued['valid_until_display'], text)

    def test_the_other_papers_keep_their_legends(self):
        self.assertEqual(legends.SALES_QUOTE_LEGEND, 'No es comprobante de pago.')
        self.assertEqual(legends.QUOTE_DISCLAIMER, 'No es un comprobante de pago ni un documento tributario.')
        self.assertEqual(legends.TRADE_IN_QUOTE_LEGEND, 'Valorización referencial sujeta a inspección; no es crédito, '
                                                        'pago ni compra. No es comprobante de pago.')
        self.assertEqual(legends.ORDER_RECEIPT_COPY_NOTE,
                         'Documento interno del pedido. No es un comprobante electrónico.')


class ColourAndStatusTest(DocumentsBase):
    def setUp(self):
        super().setUp()
        colour = VariantAttribute.objects.create(company=self.company, name='Color', kind='color', role='color')
        self.black = VariantOption.objects.create(company=self.company, attribute=colour, label='Negro Medianoche')
        ModelOption.objects.create(company=self.company, model=self.model, option=self.black)

    def coloured(self, **over):
        done = self.calculated(**over)
        self.post(f'assessments/{done["id"]}/', {'device_options': [self.black.pk]}, method='patch', expect=200)
        created = self.post('quotes/', {'assessment': done['id']})
        return self.act(created['id'], 'issue')

    def test_the_device_line_carries_the_colour_and_never_a_full_imei(self):
        check = self.clear_check()
        full = imei(f'{35693803564300 + self.counter}')
        issued = self.coloured(check=check)
        for kind, paper in papers(issued['id']).items():
            with self.subTest(kind=kind):
                text = readable(kind, paper)
                self.assertIn('Marca Uno Modelo X 12 128 GB eSIM - Negro Medianoche', text)
                self.assertIn(f'****{check.imei_last4}', text)
                self.assertNotIn(full, text)
                self.assertNotIn(full[:-4], text)

    def test_without_a_colour_the_device_line_is_as_before(self):
        issued = self.issued()
        for kind, paper in papers(issued['id']).items():
            with self.subTest(kind=kind):
                text = readable(kind, paper)
                self.assertIn('Marca Uno Modelo X 12 128 GB eSIM', text)
                self.assertNotIn('eSIM - ', text)

    def test_a_current_issued_or_accepted_revision_says_it_is_valid_until_its_instant(self):
        issued = self.issued()
        accepted = self.issued()
        self.act(accepted['id'], 'accept', decision_channel='presencial')
        for quote in (issued, accepted):
            for kind, paper in papers(quote['id']).items():
                with self.subTest(quote=quote['id'], kind=kind):
                    self.assertIn(status_line(quote), readable(kind, paper))

    def test_the_status_line_reads_the_companys_time_zone(self):
        settings = self.company.settings
        settings.timezone = 'Asia/Tokyo'
        settings.save(update_fields=['timezone'])
        issued = self.issued()
        row = TradeInQuote.objects.get(pk=issued['id'])
        tokyo = timezone.localtime(row.valid_until, ZoneInfo('Asia/Tokyo')).strftime('%d/%m/%Y %H:%M')
        self.assertEqual(documents.build_context(row)['status_line'], f'Estado: VIGENTE hasta {tokyo}')

    def test_expired_superseded_and_declined_keep_their_stamps_and_never_say_valid(self):
        expired, declined = self.issued(), self.issued()
        self.act(declined['id'], 'decline')
        later = timezone.now() + timedelta(hours=97)
        with mock.patch('django.utils.timezone.now', return_value=later):
            for kind, paper in papers(expired['id']).items():
                with self.subTest(kind=kind, state='expired'):
                    text = readable(kind, paper)
                    self.assertIn('VENCIDA', text)
                    self.assertNotIn('VIGENTE', text)
        superseded = self.issued()
        self.act(superseded['id'], 'revise')
        for quote_id, stamp in ((superseded['id'], 'REEMPLAZADA'), (declined['id'], 'NO ACEPTADA')):
            for kind, paper in papers(quote_id).items():
                with self.subTest(kind=kind, stamp=stamp):
                    text = readable(kind, paper)
                    self.assertIn(stamp, text)
                    self.assertNotIn('VIGENTE', text)

    def test_an_accepted_revision_past_its_instant_no_longer_says_valid(self):
        accepted = self.issued()
        self.act(accepted['id'], 'accept', decision_channel='whatsapp')
        later = timezone.now() + timedelta(hours=97)
        with mock.patch('django.utils.timezone.now', return_value=later):
            self.assertEqual(documents.build_context(TradeInQuote.objects.get(pk=accepted['id']))['status_line'], '')


class AutoPrintBase(DocumentsBase):
    def online_agent(self, branch=None):
        agent, _token = printing.create_agent(company=self.company, branch=branch or self.branch, name='PC caja',
                                              actor=self.boss)
        PrintAgent.objects.filter(pk=agent.pk).update(last_seen_at=timezone.now())
        return agent


class AutoPrintOnIssueTest(AutoPrintBase):
    def test_issuing_enqueues_one_ticket_on_the_default_printer(self):
        printer = self.printer()
        self.online_agent()
        issued = self.issued()
        self.assertEqual(issued['status'], 'issued')
        job = PrintJob.objects.get()
        self.assertEqual(issued['print'], {'status': 'pending', 'job_id': job.pk, 'reason': '',
                                           'printer_name': printer.name})
        self.assertEqual((job.kind, job.reason, job.trade_in_quote_id, job.printer_id, job.idempotency_key),
                         ('trade_in_quote_ticket', 'auto', issued['id'], printer.pk, f'auto:tradein:{issued["id"]}'))
        self.assertIn(b'CRE-000001', printing.render(job))
        self.assertTrue(AdminAuditLog.objects.filter(action='trade_in_quote_print_requested',
                                                     metadata__auto=True).exists())

    def test_a_retried_or_repeated_issue_never_makes_a_second_job(self):
        self.printer()
        self.online_agent()
        issued = self.issued()
        self.assertEqual(self.act(issued['id'], 'issue', expect=409)['code'], 'not_approved')
        row = TradeInQuote.objects.get(pk=issued['id'])
        again = quotes.auto_print_issued(actor=self.valuer, company=self.company, quote=row)
        self.assertEqual(again['job_id'], issued['print']['job_id'])
        self.assertEqual(PrintJob.objects.count(), 1)
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_quote_print_requested').count(), 1)

    def test_the_manual_print_stays_its_own_job(self):
        self.printer()
        self.online_agent()
        issued = self.issued()
        res = self.api(self.reader).post(f'{URL}quotes/{issued["id"]}/print/', {}, format='json',
                                         HTTP_IDEMPOTENCY_KEY='tiq-manual-1')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(PrintJob.objects.count(), 2)
        self.assertEqual(set(PrintJob.objects.values_list('reason', flat=True)), {'auto', 'manual'})

    def test_without_a_default_printer_the_quote_is_issued_and_says_so(self):
        self.printer(auto_print=False)
        Printer.objects.create(company=self.company, branch=self.branch, name='Etiquetas', host='192.168.1.60',
                               port=9100, role=Printer.Role.LABEL)
        self.printer(branch=self.far, name='Otra sede', host='192.168.1.61')
        self.online_agent()
        self.online_agent(branch=self.far)
        issued = self.issued()
        self.assertEqual(issued['status'], 'issued')
        self.assertEqual(issued['print'], {'status': 'none', 'job_id': None, 'reason': 'no_printer',
                                           'printer_name': ''})
        self.assertFalse(PrintJob.objects.exists())

    def test_an_offline_agent_leaves_the_quote_issued_and_reports_the_failure(self):
        printer = self.printer()
        agent = self.online_agent()
        PrintAgent.objects.filter(pk=agent.pk).update(last_seen_at=timezone.now() - timedelta(hours=1))
        issued = self.issued()
        self.assertEqual(TradeInQuote.objects.get(pk=issued['id']).status, 'issued')
        self.assertEqual(issued['print'], {'status': 'failed', 'job_id': None, 'reason': 'agent_offline',
                                           'printer_name': printer.name})
        self.assertFalse(PrintJob.objects.exists())

    def test_a_failing_queue_never_undoes_the_issue(self):
        self.printer()
        self.online_agent()
        with mock.patch.object(printing, 'enqueue_trade_in_quote_auto', side_effect=RuntimeError('cola caída')):
            issued = self.issued()
        self.assertEqual(issued['status'], 'issued')
        self.assertEqual(TradeInQuote.objects.get(pk=issued['id']).status, 'issued')
        self.assertEqual((issued['print']['status'], issued['print']['job_id'], issued['print']['reason']),
                         ('failed', None, 'enqueue_error'))
        self.assertFalse(PrintJob.objects.exists())

    def test_nothing_but_issuing_prints_by_itself(self):
        self.printer()
        self.online_agent()
        pending = self.quote({'pantalla': 'not_working', 'bateria': '90'})
        self.assertEqual(pending['status'], 'pending_approval')
        approved = self.act(pending['id'], 'approve', user=self.approver)
        self.assertEqual(approved['status'], 'approved')
        self.assertNotIn('print', approved)
        self.assertFalse(PrintJob.objects.exists())
        row = TradeInQuote.objects.get(pk=pending['id'])
        self.assertEqual(quotes.auto_print_issued(actor=self.valuer, company=self.company, quote=row),
                         {'status': 'none', 'job_id': None, 'reason': 'not_issued', 'printer_name': ''})
        self.assertFalse(PrintJob.objects.exists())

    def test_who_may_not_print_issues_without_a_ticket(self):
        self.printer()
        self.online_agent()
        issuer = fx.member(self.company, 'tia_solo_emite', [VALUE])
        created = self.quote()
        res = self.api(issuer).post(f'{URL}quotes/{created["id"]}/issue/', {}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['print']['reason'], 'no_permission')
        self.assertFalse(PrintJob.objects.exists())

    def test_the_detail_shows_the_latest_print_job(self):
        unissued = self.quote()
        self.assertIsNone(self.api(self.reader).get(f'{URL}quotes/{unissued["id"]}/').json()['latest_print_job'])
        self.printer()
        self.online_agent()
        issued = self.issued()
        detail = self.api(self.reader).get(f'{URL}quotes/{issued["id"]}/').json()
        self.assertEqual((detail['latest_print_job']['id'], detail['latest_print_job']['state'],
                          detail['latest_print_job']['auto']), (issued['print']['job_id'], 'pending', True))
        PrintJob.objects.filter(pk=issued['print']['job_id']).update(status='printed', printed_at=timezone.now())
        detail = self.api(self.reader).get(f'{URL}quotes/{issued["id"]}/').json()
        self.assertEqual(detail['latest_print_job']['state'], 'printed')
        PrintJob.objects.filter(pk=issued['print']['job_id']).update(status='failed')
        self.assertEqual(self.api(self.reader).get(f'{URL}quotes/{issued["id"]}/').json()['latest_print_job']['state'],
                         'failed')
        self.assertNotIn('latest_print_job', self.api(self.reader).get(f'{URL}quotes/').json()['results'][0])


class DecisionChannelTest(DocumentsBase):
    def test_accepting_needs_the_channel(self):
        issued = self.issued()
        res = self.act(issued['id'], 'accept', expect=400)
        self.assertEqual((res['code'], res['field']), ('channel_required', 'decision_channel'))
        res = self.act(issued['id'], 'accept', decision_channel='paloma', expect=400)
        self.assertEqual((res['code'], res['field']), ('invalid_channel', 'decision_channel'))
        self.assertEqual(TradeInQuote.objects.get(pk=issued['id']).status, 'issued')
        done = self.act(issued['id'], 'accept', decision_channel='whatsapp', note='Confirmó por chat')
        row = TradeInQuote.objects.get(pk=issued['id'])
        self.assertEqual((done['status'], done['decision_channel'], done['decision_channel_label']),
                         ('accepted', 'whatsapp', 'WhatsApp'))
        self.assertEqual((row.decision_channel, row.decided_by_id), ('whatsapp', self.valuer.pk))
        self.assertIsNotNone(row.decided_at)
        audit = AdminAuditLog.objects.get(action='trade_in_quote_accepted')
        self.assertEqual(audit.metadata['channel'], 'whatsapp')

    def test_every_channel_is_accepted(self):
        for channel in ('presencial', 'whatsapp', 'telefono', 'correo', 'otro'):
            with self.subTest(channel=channel):
                issued = self.issued()
                self.assertEqual(self.act(issued['id'], 'accept', decision_channel=channel)['decision_channel'],
                                 channel)

    def test_declining_may_name_the_channel(self):
        plain, named = self.issued(), self.issued()
        self.assertEqual(self.act(plain['id'], 'decline')['decision_channel'], '')
        self.assertEqual(self.act(named['id'], 'decline', decision_channel='telefono')['decision_channel'],
                         'telefono')

    def test_an_expired_quote_is_refused_before_the_channel_is_asked(self):
        issued = self.issued()
        later = timezone.now() + timedelta(hours=97)
        with mock.patch('django.utils.timezone.now', return_value=later):
            self.assertEqual(self.act(issued['id'], 'accept', expect=409)['code'], 'expired')

    def test_another_company_never_reaches_the_quote(self):
        issued = self.issued()
        res = self.api(self.stranger).post(f'{URL}quotes/{issued["id"]}/accept/', {'decision_channel': 'presencial'},
                                           format='json')
        self.assertEqual(res.status_code, 404)
        self.assertEqual(TradeInQuote.objects.get(pk=issued['id']).decision_channel, '')

    def test_the_public_page_never_shows_the_channel_the_value_or_the_identifier(self):
        from store import trade_in_quote_public as public

        check = self.clear_check()
        issued = self.issued(check=check)
        self.act(issued['id'], 'accept', decision_channel='correo')
        token = public.token_for(TradeInQuote.objects.get(pk=issued['id']))
        res = self.client.get(f'/api/trade-in/status/{token}/')
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(set(body['quote']), {'number', 'status', 'status_label', 'valid_until',
                                              'valid_until_display'})
        text = res.content.decode()
        full = imei(f'{35693803564300 + self.counter}')
        for hidden in ('correo', 'channel', 'Correo', '850.00', f'****{check.imei_last4}', full, 'Marca Uno'):
            self.assertNotIn(hidden, text, hidden)


class MigrationGuardTest(DocumentsBase):
    def test_0216_refuses_its_reverse_while_a_channel_is_recorded(self):
        from importlib import import_module

        from django.apps import apps as live

        module = import_module('store.migrations.0216_trade_in_ticket')
        self.assertIsNone(module.refuse_reverse_with_decision_channels(live, None))
        issued = self.issued()
        self.act(issued['id'], 'accept', decision_channel='presencial')
        with self.assertRaises(RuntimeError) as caught:
            module.refuse_reverse_with_decision_channels(live, None)
        self.assertIn('0216:', str(caught.exception))


class FrozenPaperTest(ColourAndStatusTest):
    """Review P1 («reimpresión histórica consistente»): the colour is frozen with the revision and the legend when it is
    issued; renaming the option, moving the colour role or changing the legend in code never alters an old reprint."""

    def test_renaming_the_option_or_moving_the_role_leaves_every_paper_byte_identical(self):
        from store import device_catalog

        issued = self.coloured()
        row = TradeInQuote.objects.get(pk=issued['id'])
        self.assertEqual(row.device_colour, 'Negro Medianoche')
        before = papers(issued['id'])
        device_catalog.update_option(self.black, label='Grafito', actor=self.boss)
        self.assertEqual(before, papers(issued['id']))
        device_catalog.update_attribute(self.black.attribute, role='other', actor=self.boss)
        self.assertEqual(before, papers(issued['id']))

    def test_a_revision_takes_the_current_label(self):
        from store import device_catalog

        issued = self.coloured()
        device_catalog.update_option(self.black, label='Grafito', actor=self.boss)
        revised = self.act(issued['id'], 'revise')
        self.assertEqual(TradeInQuote.objects.get(pk=revised['id']).device_colour, 'Grafito')
        self.assertEqual(TradeInQuote.objects.get(pk=issued['id']).device_colour, 'Negro Medianoche')
        if revised['status'] == 'pending_approval':
            self.act(revised['id'], 'approve', user=self.approver)
        self.act(revised['id'], 'issue')
        self.assertIn('eSIM - Grafito', readable('escpos', papers(revised['id'])['escpos']))

    def test_a_legend_changed_in_code_never_alters_an_issued_revision(self):
        issued = self.issued()
        self.assertEqual(TradeInQuote.objects.get(pk=issued['id']).legend_text, OWNER_LEGEND)
        before = papers(issued['id'])
        with mock.patch.object(legends, 'TRADE_IN_RECEPTION_LEGEND', 'Otra leyenda futura.'):
            self.assertEqual(before, papers(issued['id']))
            later = self.issued()
            self.assertEqual(TradeInQuote.objects.get(pk=later['id']).legend_text, 'Otra leyenda futura.')
            self.assertIn('Otra leyenda futura.', readable('escpos', papers(later['id'])['escpos']))

    def test_a_row_issued_before_0216_reads_the_current_legend_and_no_colour(self):
        issued = self.coloured()
        TradeInQuote.objects.filter(pk=issued['id']).update(legend_text='', device_colour='')
        text = readable('escpos', papers(issued['id'])['escpos'])
        self.assertIn(OWNER_LEGEND, text)
        self.assertNotIn('Negro Medianoche', text)

    def test_the_frozen_colour_and_legend_are_never_rewritten(self):
        from django.core.exceptions import ValidationError

        issued = self.coloured()
        row = TradeInQuote.objects.get(pk=issued['id'])
        for field, value in (('device_colour', 'Rojo'), ('legend_text', 'Otra')):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                setattr(row, field, value)
                row.save(update_fields=[field, 'updated_at'])


class AutoPrintSkippedAuditTest(AutoPrintBase):
    """Review P2-2: a ticket that did not go out on issue leaves a trace with its reason (and nothing personal)."""

    def skipped(self):
        return list(AdminAuditLog.objects.filter(action='trade_in_quote_auto_print_skipped')
                    .values_list('metadata', flat=True))

    def test_no_printer_an_offline_agent_or_a_failing_queue_are_audited(self):
        self.issued()
        self.assertEqual([m['reason'] for m in self.skipped()], ['no_printer'])
        printer = self.printer()
        self.issued()
        self.assertEqual(sorted(m['reason'] for m in self.skipped()), ['agent_offline', 'no_printer'])
        self.online_agent()
        with mock.patch.object(printing, 'enqueue_trade_in_quote_auto', side_effect=RuntimeError('cola caída')):
            self.issued()
        rows = self.skipped()
        self.assertEqual(sorted(m['reason'] for m in rows), ['agent_offline', 'enqueue_error', 'no_printer'])
        self.assertTrue(all(m['company_id'] == self.company.pk for m in rows))
        self.assertIn(printer.pk, [m.get('printer_id') for m in rows])
        text = str(rows)
        self.assertNotIn('Cliente', text)
        self.assertNotIn('cola caída', text)

    def test_a_ticket_that_went_out_is_not_a_skip(self):
        self.printer()
        self.online_agent()
        self.issued()
        self.assertEqual(self.skipped(), [])


class PrintJobReadTest(AutoPrintBase):
    """Review P2-3: the panel follows ONE job by its id, whatever other job of the revision is newer."""

    def test_a_job_of_the_revision_is_read_by_its_id(self):
        self.printer()
        self.online_agent()
        issued = self.issued()
        auto_id = issued['print']['job_id']
        manual = self.api(self.reader).post(f'{URL}quotes/{issued["id"]}/print/', {}, format='json',
                                            HTTP_IDEMPOTENCY_KEY='tiq-follow-1').json()
        self.assertEqual(manual['state'], 'pending')
        PrintJob.objects.filter(pk=auto_id).update(status='printed', printed_at=timezone.now())
        res = self.api(self.reader).get(f'{URL}quotes/{issued["id"]}/print-jobs/{auto_id}/')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()['id'], res.json()['state'], res.json()['auto']), (auto_id, 'printed', True))
        latest = self.api(self.reader).get(f'{URL}quotes/{issued["id"]}/').json()['latest_print_job']
        self.assertEqual((latest['id'], latest['state']), (manual['id'], 'pending'))

    def test_another_quote_branch_or_company_does_not_reach_the_job(self):
        self.printer()
        self.online_agent()
        issued, other = self.issued(), self.issued()
        job_id = issued['print']['job_id']
        for user, quote_id in ((self.reader, other['id']), (self.stranger, issued['id'])):
            with self.subTest(user=user.username, quote=quote_id):
                self.assertEqual(self.api(user).get(f'{URL}quotes/{quote_id}/print-jobs/{job_id}/').status_code, 404)
        nobody = fx.member(self.company, 'tia_sin_ver', ['sales.orders.view'])
        self.assertEqual(self.api(nobody).get(f'{URL}quotes/{issued["id"]}/print-jobs/{job_id}/').status_code, 403)

"""
USED-INSPECTION-BULK-01 — the per-device inspection (USED-INTAKE-01, 0217) in the bulk device load and the exports.

What #534 made editable on the reception and on the device sheet — «Pantalla», «Face ID / Touch ID», «Cámaras»,
«Reparaciones» and «Detalle de reparaciones» — travels in the files too:

  * the device exports (to reload and the report) and the «Stock de seminuevos» export write them in the screen's
    words, only for a used device; a new device leaves them empty;
  * the device template and the used stock template carry them as optional columns («Estado de la pantalla»…), with a
    note naming the allowed words and a drop-down for the closed vocabularies; the new stock template does not carry
    them; a company's own «Pantalla», «Cámaras» or «Reparaciones» column of an older file stays unread, as before;
  * a file whose IMEI and serial are hidden leaves «Detalle de reparaciones» (unchecked free text) empty;
  * the load reads the screen's words (case and accents aside) or the codes, by the SAME cleaners as the reception
    (`stock_unit_services`): anything else is an error of the row, and a file with an error registers nothing;
  * a value on a NEW device is an error of the row (`clean_used_details`, `not_used_line`), never stored;
  * «Detalle de reparaciones» follows the service's own rule (staff text, up to 300 characters, used devices only):
    no other rule is invented here;
  * an older file without the columns loads as it did: the device enters «por inspeccionar»;
  * none of it inspects or publishes, and another company's devices never appear.
"""
import io

from django.test import SimpleTestCase, TestCase
from openpyxl import load_workbook

from store import stock_unit_services as units
from store import unit_import_services
from store.models import StockUnit
from store.test_cost_imports import upload
from store.test_stock_template_exports import MASK, _Stock, _cells
from store.test_used_ready import UNIT_HEADERS as OLD_UNIT_HEADERS
from store.test_used_ready import UsedShop

#: The template's headers: the screen's words, qualified so that a company's own «Pantalla» (6,1") or «Cámaras» (48 MP)
#: column of an older file is never read as an inspection.
SCREEN, BIOMETRICS, CAMERAS = 'Estado de la pantalla', 'Estado de Face ID / Touch ID', 'Estado de las cámaras'
REPAIRS, DETAIL = 'Historial de reparaciones', 'Detalle de reparaciones (interno)'
#: header -> the screen's label of the part, which a refusal names (`stock_unit_services._choice_cleaner`).
LABEL = {SCREEN: 'Pantalla', BIOMETRICS: 'Face ID / Touch ID', CAMERAS: 'Cámaras', REPAIRS: 'Reparaciones'}
INSPECTION_HEADERS = [SCREEN, BIOMETRICS, CAMERAS, REPAIRS, DETAIL]
READING = {'screen_state': 'works', 'biometrics_state': 'not_working', 'cameras_state': 'detail',
           'repairs': 'repaired', 'repairs_detail': 'Batería cambiada en servicio técnico'}
WORDS = {SCREEN: 'Funciona', BIOMETRICS: 'No funciona', CAMERAS: 'Con detalle',
         REPAIRS: 'Con reparaciones', DETAIL: 'Batería cambiada en servicio técnico'}
EMPTY = dict.fromkeys(INSPECTION_HEADERS)


def reading(device):
    return {name: getattr(device, name) for name in units.USED_INSPECTION_FIELDS}


class ColumnRegistryTest(SimpleTestCase):
    def test_the_columns_are_the_services_inspection_fields_in_the_screens_words(self):
        self.assertEqual(list(unit_import_services.INSPECTION_COLUMNS), list(units.USED_INSPECTION_FIELDS))
        self.assertEqual(list(unit_import_services.INSPECTION_COLUMNS.values()), INSPECTION_HEADERS)

    def test_both_device_templates_end_with_them_and_the_new_stock_template_never_carries_them(self):
        self.assertEqual(unit_import_services.HEADERS[-5:], INSPECTION_HEADERS)
        used = [h for h, _f in unit_import_services.STOCK_TEMPLATES[unit_import_services.LINE_USED]['columns']]
        new = [h for h, _f in unit_import_services.STOCK_TEMPLATES[unit_import_services.LINE_NEW]['columns']]
        self.assertTrue(set(INSPECTION_HEADERS) <= set(used))
        self.assertFalse(set(INSPECTION_HEADERS) & set(new))
        self.assertTrue(set(units.USED_INSPECTION_FIELDS) <= unit_import_services.USED_TEMPLATE_FIELDS)

    def test_every_header_is_read_back_as_its_field(self):
        columns = unit_import_services._columns(unit_import_services.HEADERS)
        for field, header in unit_import_services.INSPECTION_COLUMNS.items():
            self.assertEqual(unit_import_services.HEADERS[columns[field]], header)


# ---------------------------------------------------------------------------
# The empty templates
# ---------------------------------------------------------------------------

class TemplateTest(SimpleTestCase):
    def notes_and_lists(self, content, sheet_name=None):
        book = load_workbook(io.BytesIO(content))
        sheet = book[sheet_name] if sheet_name else book.active
        headers = [cell.value for cell in sheet[1]]
        notes = {cell.value: cell.comment.text if cell.comment else '' for cell in sheet[1]}
        lists = {}
        for rule in sheet.data_validations.dataValidation:
            for ref in str(rule.sqref).split():
                letter = ''.join(ch for ch in ref.split(':')[0] if ch.isalpha())
                from openpyxl.utils import column_index_from_string
                lists[headers[column_index_from_string(letter) - 1]] = rule.formula1
        return headers, notes, lists

    def assert_help_and_choices(self, notes, lists):
        for header in (SCREEN, BIOMETRICS, CAMERAS):
            for label in StockUnit.InspectionCheck.labels:
                self.assertIn(f'«{label}»', notes[header])
                self.assertIn(label, lists[header])
        for label in StockUnit.RepairHistory.labels:
            self.assertIn(f'«{label}»', notes[REPAIRS])
            self.assertIn(label, lists[REPAIRS])
        self.assertIn(str(units.MAX_REPAIRS_DETAIL), notes[DETAIL])
        for header in INSPECTION_HEADERS:
            self.assertIn('seminuevo', notes[header].lower(), header)

    def test_the_device_template_explains_them_and_offers_the_closed_vocabularies(self):
        headers, notes, lists = self.notes_and_lists(unit_import_services.template_bytes())
        self.assertEqual(headers[-5:], INSPECTION_HEADERS)
        self.assert_help_and_choices(notes, lists)

    def test_the_used_stock_template_explains_them_and_the_help_sheet_lists_them(self):
        content = unit_import_services.stock_template_bytes(unit_import_services.LINE_USED)
        headers, notes, lists = self.notes_and_lists(content, 'Equipos seminuevos')
        self.assertTrue(set(INSPECTION_HEADERS) <= set(headers))
        self.assert_help_and_choices(notes, lists)
        help_rows = [row[0] for row in load_workbook(io.BytesIO(content))[unit_import_services.HELP_SHEET]
                     .iter_rows(values_only=True)]
        self.assertTrue(set(INSPECTION_HEADERS) <= set(help_rows))

    def test_the_new_stock_template_has_none_of_them(self):
        content = unit_import_services.stock_template_bytes(unit_import_services.LINE_NEW)
        headers, _notes, _lists = self.notes_and_lists(content, 'Equipos nuevos')
        self.assertFalse(set(INSPECTION_HEADERS) & set(headers))


# ---------------------------------------------------------------------------
# The exports
# ---------------------------------------------------------------------------

class ExportTest(_Stock):
    """`_Stock`: SER-U001 is the used device (Centro); SER-0001…3 are new; another shop holds SER-AJENA."""

    def setUp(self):
        super().setUp()
        StockUnit.objects.filter(serial_number='SER-U001').update(**READING)
        # The foreign device carries a reading of its own that must never appear.
        StockUnit.objects.filter(serial_number='SER-AJENA').update(repairs='repaired',
                                                                    repairs_detail='Detalle ajeno secreto')

    def by_serial(self, response):
        return {row['Número de serie']: row for row in self.records(response)}

    def test_the_device_file_to_reload_writes_the_reading_of_a_used_device_and_blanks_for_a_new_one(self):
        rows = self.by_serial(self.get('units'))
        self.assertEqual({h: rows['SER-U001'][h] for h in INSPECTION_HEADERS}, WORDS)
        for serial in ('SER-0001', 'SER-0002', 'SER-0003'):
            self.assertEqual({h: rows[serial][h] for h in INSPECTION_HEADERS}, EMPTY, serial)

    def test_the_device_report_writes_them_too(self):
        rows = self.by_serial(self.get('units', mode='report'))
        self.assertEqual({h: rows['SER-U001'][h] for h in INSPECTION_HEADERS}, WORDS)
        self.assertEqual({h: rows['SER-0001'][h] for h in INSPECTION_HEADERS}, EMPTY)

    def test_a_new_device_with_a_stray_reading_still_exports_blanks(self):
        """Written past the service (the database allows the codes on any device): the file says nothing of it."""
        StockUnit.objects.filter(serial_number='SER-0001').update(screen_state='works', repairs_detail='x')
        rows = self.by_serial(self.get('units'))
        self.assertEqual({h: rows['SER-0001'][h] for h in INSPECTION_HEADERS}, EMPTY)

    def test_the_used_stock_export_writes_them_and_the_new_one_has_no_such_column(self):
        _title, headers, rows = self.data(self.get('units_used', mode='full'))
        self.assertTrue(set(INSPECTION_HEADERS) <= set(headers))
        [row] = rows
        self.assertEqual({h: row[h] for h in INSPECTION_HEADERS}, WORDS)
        _title, headers, _rows = self.data(self.get('units_new', mode='full'))
        self.assertFalse(set(INSPECTION_HEADERS) & set(headers))

    def test_a_device_not_read_yet_exports_empty_cells(self):
        StockUnit.objects.filter(serial_number='SER-U001').update(**dict.fromkeys(READING, ''))
        rows = self.by_serial(self.get('units'))
        self.assertEqual({h: rows['SER-U001'][h] for h in INSPECTION_HEADERS}, EMPTY)

    def test_the_masked_review_copy_leaves_the_repairs_detail_blank(self):
        """
        Review of #538: free text is never checked for identifiers, so a copy that hides the IMEI and the serial does
        not carry it. The closed-vocabulary readings stay.
        """
        _title, _headers, [row] = self.data(self.get('units_used', mode='masked'))
        self.assertEqual({h: row[h] for h in INSPECTION_HEADERS}, {**WORDS, DETAIL: None})

    def test_a_device_file_with_hidden_identifiers_leaves_the_repairs_detail_blank(self):
        reader = self.member('insp_bulk_lectora', 'inventory.view', 'products.view')
        for query in ({}, {'mode': 'report'}):
            with self.subTest(**query):
                [row] = [r for r in self.records(self.get('units', reader, **query)) if r['Número de serie']
                         and r['Número de serie'].endswith('U001')]
                self.assertIn(MASK, row['Número de serie'])
                self.assertEqual({h: row[h] for h in INSPECTION_HEADERS}, {**WORDS, DETAIL: None})

    def test_another_companys_reading_never_appears(self):
        for kind, query in (('units', {}), ('units', {'mode': 'report'}), ('units_used', {'mode': 'full'})):
            with self.subTest(kind=kind, **query):
                self.assertNotIn('Detalle ajeno secreto', _cells(self.get(kind, **query).content))


# ---------------------------------------------------------------------------
# The load
# ---------------------------------------------------------------------------

HEADERS = unit_import_services.HEADERS


def unit_row(serial, imei, *, line='Seminuevo', colour='Azul', **cells):
    """One row of the device template under its own headers; `cells` by header."""
    values = {'Número de serie': serial, 'IMEI': imei, 'Motivo / referencia': 'Compra', 'Modelo': 'Teléfono X',
              'Capacidad': '128 GB', 'Color': colour, 'Línea': line, **cells}
    return [values.get(header, '') for header in HEADERS]


class ImportTest(UsedShop, TestCase):
    def setUp(self):
        self.build('used-insp-bulk')

    def preview(self, rows, headers=HEADERS, title='Equipos'):
        job = unit_import_services.preview_units(
            company=self.company, actor=self.staff,
            upload=upload(headers, rows, title=title), filename='equipos.xlsx',
            reachable_branch_ids=[self.branch.pk], default_branch=self.branch.pk, default_reason='Compra',
        )
        return job, list(job.rows.order_by('row_number'))

    def assert_nothing_written(self, job):
        before = StockUnit.objects.count()
        with self.assertRaises(unit_import_services.UnitImportError):
            unit_import_services.apply_units(job=job, actor=self.staff)
        self.assertEqual(StockUnit.objects.count(), before)

    def test_the_screens_words_any_case_or_accents_are_stored_as_codes(self):
        job, rows = self.preview([unit_row('INSPB0001', next(self._imei), **{
            SCREEN: 'FUNCIONA', BIOMETRICS: '  no   funciona ', CAMERAS: 'con DETALLE',
            REPAIRS: 'con reparaciones', DETAIL: 'Batería cambiada en servicio técnico'})])
        self.assertEqual([row.errors for row in rows], [[]])
        unit_import_services.apply_units(job=job, actor=self.staff)
        device = StockUnit.objects.get(serial_number='INSPB0001')
        self.assertEqual(reading(device), READING)
        # It never inspects or publishes.
        self.assertEqual((device.inspection_status, device.published_online), ('pending', False))

    def test_the_codes_are_read_too_and_accents_aside(self):
        job, rows = self.preview([
            unit_row('INSPB0002', next(self._imei), **{
                SCREEN: 'replaced', BIOMETRICS: 'not_applicable', CAMERAS: 'not_verified',
                REPAIRS: 'none'}),
            unit_row('INSPB0003', next(self._imei), **{SCREEN: 'Reemplazádo', REPAIRS: 'Sin verificar'}),
        ])
        self.assertEqual([row.errors for row in rows], [[], []])
        unit_import_services.apply_units(job=job, actor=self.staff)
        self.assertEqual(reading(StockUnit.objects.get(serial_number='INSPB0002')), {
            'screen_state': 'replaced', 'biometrics_state': 'not_applicable', 'cameras_state': 'not_verified',
            'repairs': 'none', 'repairs_detail': ''})
        self.assertEqual(reading(StockUnit.objects.get(serial_number='INSPB0003')), {
            'screen_state': 'replaced', 'biometrics_state': '', 'cameras_state': '', 'repairs': 'not_verified',
            'repairs_detail': ''})

    def test_an_unknown_value_is_an_error_of_its_row_naming_the_column_and_nothing_is_written(self):
        for header, bad in ((SCREEN, 'Rota'), (BIOMETRICS, 'quizá'), (CAMERAS, 'ok'),
                            (REPAIRS, 'Sí')):
            with self.subTest(header=header):
                job, rows = self.preview([
                    unit_row('INSPB0010', next(self._imei), **{SCREEN: 'Funciona'}),
                    unit_row('INSPB0011', next(self._imei), **{header: bad}),
                ])
                self.assertEqual(rows[0].errors, [])
                self.assertEqual(len(rows[1].errors), 1, rows[1].errors)
                self.assertIn(f'{LABEL[header]}: ', rows[1].errors[0])
                self.assertIn('no válido', rows[1].errors[0])
                self.assertEqual(job.rows_error, 1)
                self.assert_nothing_written(job)
        self.assertFalse(StockUnit.objects.filter(serial_number__startswith='INSPB001').exists())

    def test_a_value_on_a_new_device_is_an_error_of_its_row_and_nothing_is_written(self):
        field_of = {header: field for field, header in unit_import_services.INSPECTION_COLUMNS.items()}
        for header, value in WORDS.items():
            with self.subTest(header=header):
                job, rows = self.preview([
                    unit_row('INSPB0020', next(self._imei), **{SCREEN: 'Funciona'}),
                    unit_row('INSPB0021', next(self._imei), line='Nuevo', colour='Negro', **{header: value}),
                ])
                self.assertEqual(rows[0].errors, [])
                self.assertEqual(len(rows[1].errors), 1, rows[1].errors)
                self.assertIn('no es seminuevo', rows[1].errors[0])
                self.assertNotIn(field_of[header], rows[1].normalized_data)
                self.assert_nothing_written(job)

    def test_the_repairs_detail_follows_the_services_rule(self):
        """
        `stock_unit_services.clean_repairs_detail`: staff text, spaces folded, up to 300 characters, used only. The
        service ties it to nothing else (the reception accepts it beside any «Reparaciones»), so neither does the load.
        """
        too_long = 'x' * (units.MAX_REPAIRS_DETAIL + 1)
        job, rows = self.preview([unit_row('INSPB0030', next(self._imei), **{DETAIL: too_long})])
        self.assertIn('«Detalle de reparaciones»', rows[0].errors[0])
        self.assert_nothing_written(job)

        cases = (('Con reparaciones', '  Pantalla   cambiada '), ('Sin verificar', 'Dice el cliente: batería'), ('', 'Tapa'))
        for index, (repairs, detail) in enumerate(cases):
            with self.subTest(repairs=repairs):
                expected = units.clean_used_details(self.used128, {'repairs': repairs, 'repairs_detail': detail})
                serial = f'INSPB004{index}'
                job, rows = self.preview([unit_row(serial, next(self._imei), **{
                    REPAIRS: repairs, DETAIL: detail})])
                self.assertEqual(rows[0].errors, [])
                unit_import_services.apply_units(job=job, actor=self.staff)
                device = StockUnit.objects.get(serial_number=serial)
                self.assertEqual((device.repairs, device.repairs_detail),
                                 (expected['repairs'], expected['repairs_detail']))

    def test_empty_cells_keep_todays_behaviour(self):
        job, rows = self.preview([unit_row('INSPB0050', next(self._imei), **dict.fromkeys(INSPECTION_HEADERS, '  '))])
        self.assertEqual(rows[0].errors, [])
        for field in units.USED_INSPECTION_FIELDS:
            self.assertNotIn(field, rows[0].normalized_data)
        unit_import_services.apply_units(job=job, actor=self.staff)
        self.assertEqual(reading(StockUnit.objects.get(serial_number='INSPB0050')),
                         dict.fromkeys(units.USED_INSPECTION_FIELDS, ''))

    def test_an_older_file_without_the_columns_still_loads(self):
        row = ['', '', '', 'INSPB0060', next(self._imei), '', 'Usado', '', 'Compra', 'Teléfono X', '128 GB', 'Azul',
               '', '', 'Seminuevo', '', '90', '1899.90', '60', 'Con fallas', 'Botón lateral duro', 'Caja']
        job, rows = self.preview([row], headers=OLD_UNIT_HEADERS)
        self.assertEqual(rows[0].errors, [])
        unit_import_services.apply_units(job=job, actor=self.staff)
        device = StockUnit.objects.get(serial_number='INSPB0060')
        self.assertEqual((device.functional_state, device.defects), ('with_faults', 'Botón lateral duro'))
        self.assertEqual(reading(device), dict.fromkeys(units.USED_INSPECTION_FIELDS, ''))

    def test_the_used_stock_template_loads_them(self):
        columns = unit_import_services.STOCK_TEMPLATES[unit_import_services.LINE_USED]['columns']
        headers = [header for header, _field in columns]
        values = {'model': 'Teléfono X', 'capacity': '128 GB', 'colour': 'Azul', 'imei': next(self._imei),
                  'serial_number': 'INSPB0070', 'screen_state': 'Funciona', 'biometrics_state': 'No funciona',
                  'cameras_state': 'Con detalle', 'repairs': 'Con reparaciones',
                  'repairs_detail': 'Batería cambiada en servicio técnico'}
        job, rows = self.preview([[values.get(field, '') for _h, field in columns]], headers=headers,
                                 title='Equipos seminuevos')
        self.assertEqual(rows[0].errors, [])
        unit_import_services.apply_units(job=job, actor=self.staff)
        self.assertEqual(reading(StockUnit.objects.get(serial_number='INSPB0070')), READING)

    def test_a_companys_own_pantalla_camaras_or_reparaciones_column_is_ignored_as_before(self):
        """Review of #538: only the template's own headers are read; a generic column of an older file stays unread."""
        headers = [*OLD_UNIT_HEADERS, 'Pantalla', 'Cámaras', 'Reparaciones', 'Face ID', 'Detalle de reparaciones']
        used = ['', '', '', 'INSPB0100', next(self._imei), '', 'Usado', '', 'Compra', 'Teléfono X', '128 GB', 'Azul',
                '', '', 'Seminuevo', '', '', '', '', '', '', '']
        new = ['', '', '', 'INSPB0101', next(self._imei), '', '', '', 'Compra', 'Teléfono X', '128 GB', 'Negro',
               '', '', 'Nuevo', '', '', '', '', '', '', '']
        extra = ['6,1"', '48 MP', 'Cambio de batería', 'Sí', 'Pantalla original']
        job, rows = self.preview([used + extra, new + extra], headers=headers)
        self.assertEqual([row.errors for row in rows], [[], []])
        for row in rows:
            for field in units.USED_INSPECTION_FIELDS:
                self.assertNotIn(field, row.normalized_data)
        unit_import_services.apply_units(job=job, actor=self.staff)
        for serial in ('INSPB0100', 'INSPB0101'):
            self.assertEqual(reading(StockUnit.objects.get(serial_number=serial)),
                             dict.fromkeys(units.USED_INSPECTION_FIELDS, ''))

    def test_the_new_stock_template_ignores_a_generic_pantalla_column_as_before(self):
        columns = unit_import_services.STOCK_TEMPLATES[unit_import_services.LINE_NEW]['columns']
        headers = [header for header, _field in columns] + ['Pantalla']
        values = {'model': 'Teléfono X', 'capacity': '128 GB', 'colour': 'Negro', 'imei': next(self._imei),
                  'serial_number': 'INSPB0102'}
        job, rows = self.preview([[values.get(field, '') for _h, field in columns] + ['6,1"']], headers=headers,
                                 title='Equipos nuevos')
        self.assertEqual(rows[0].errors, [])

    def test_the_template_headers_are_read_whatever_their_case_accents_or_spaces(self):
        headers = [*OLD_UNIT_HEADERS, 'ESTADO DE LA PANTALLA', ' estado de face id /  touch id ',
                   'estado de las camaras', 'Historial  de reparaciones', 'DETALLE DE REPARACIONES (INTERNO)']
        row = ['', '', '', 'INSPB0103', next(self._imei), '', 'Usado', '', 'Compra', 'Teléfono X', '128 GB', 'Azul',
               '', '', 'Seminuevo', '', '', '', '', '', '', '',
               'Funciona', 'No funciona', 'Con detalle', 'Con reparaciones', 'Batería cambiada en servicio técnico']
        job, rows = self.preview([row], headers=headers)
        self.assertEqual(rows[0].errors, [])
        unit_import_services.apply_units(job=job, actor=self.staff)
        self.assertEqual(reading(StockUnit.objects.get(serial_number='INSPB0103')), READING)

    def test_the_new_stock_template_refuses_an_inspection_column_whole(self):
        columns = unit_import_services.STOCK_TEMPLATES[unit_import_services.LINE_NEW]['columns']
        headers = [header for header, _field in columns] + [SCREEN]
        with self.assertRaises(unit_import_services.UnitImportError) as caught:
            self.preview([['' for _ in headers]], headers=headers, title='Equipos nuevos')
        self.assertIn(SCREEN, str(caught.exception))

    def test_a_row_found_by_model_with_no_line_and_a_reading_is_not_guessed_new(self):
        job, rows = self.preview([unit_row('INSPB0080', next(self._imei), line='', colour='Negro',
                                           **{SCREEN: 'Funciona'})])
        self.assertIn(unit_import_services.LINE_UNSAID, rows[0].errors)
        self.assert_nothing_written(job)

    def test_another_companys_model_is_not_found_and_its_devices_are_untouched(self):
        other = UsedShop()
        other.build('used-insp-bulk-otra')
        other_unit = other.receive(other.used128, condition='used', screen_state='works')[0]
        # This company's file naming the model resolves inside this company only: the device lands here.
        job, rows = self.preview([unit_row('INSPB0090', next(self._imei), **{SCREEN: 'No funciona'})])
        self.assertEqual(rows[0].errors, [])
        unit_import_services.apply_units(job=job, actor=self.staff)
        device = StockUnit.objects.get(serial_number='INSPB0090')
        self.assertEqual((device.company_id, device.product_id, device.screen_state),
                         (self.company.pk, self.used128.pk, 'not_working'))
        other_unit.refresh_from_db()
        self.assertEqual(other_unit.screen_state, 'works')

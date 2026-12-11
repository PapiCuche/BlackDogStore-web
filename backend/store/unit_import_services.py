"""
UNIT-IMPORT — the device upload: many devices in one file.

    ONE ROW = ONE PHYSICAL UNIT.

The stock importer writes QUANTITIES, and a serialized product has no quantity
anybody writes: it has units. That importer therefore refuses those products,
and until now the only way in was one device at a time on screen.

THIS IS NOT ANOTHER WRITER. Every row ends in
`stock_unit_services.receive_units` — the same function behind «Registrar
equipo». The serial and IMEI rules, the Kardex line and the invariant
(`BranchStock.quantity == available units`) are that function's, so a device
that arrives in a spreadsheet is exactly a device that arrived at the counter.

What this module adds is the rehearsal: stage every row, say what is wrong with
each, write nothing — and at apply time, all of the file or none of it.

NO QUANTITY COLUMN, ON PURPOSE. A row saying "iPhone 16, quantity 2" names no
device. A file that carries one is refused whole rather than read as two units
with one serial.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
from decimal import Decimal, InvalidOperation
from collections import OrderedDict

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import cost_services, device_catalog, label_batches, stock_unit_services, xlsx_reader
from .import_exports import _autosize, _header_row, _workbook, report_sheet_refusal
from .import_formats import SERIAL_HEADERS, counts_stock, normalize_header
from .import_services import CatalogueIndex, _safe_filename, _sha256
from .models import (
    AdminAuditLog, Branch, BranchStock, BulkImportJob, BulkImportRow, Product, StockMovement, StockUnit, Supplier,
)

logger = logging.getLogger(__name__)

TEMPLATE_FILENAME = 'carga-masiva-equipos.xlsx'
SHEET = 'Equipos'
HELP_SHEET = 'Instrucciones'

#: One file, one sitting. Above this the preview stops being something a person
#: reads, and the reception is better split by purchase document anyway.
MAX_UNITS = 1000

HEADERS = ['Código', 'Producto', 'Sucursal', 'Número de serie', 'IMEI', 'IMEI 2', 'Condición', 'Costo',
           'Motivo / referencia',
           # DC2 — optional, after everything else so older files keep their columns. A1b added «SIM» and
           # «Región» after «Color», optional too: columns are read by header, never by position.
           'Modelo', 'Capacidad', 'Color', 'SIM', 'Región', 'Línea', 'Estado estético', 'Batería %',
           'Precio de venta',
           # INV-LOAD-01 — optional, at the end too: who sold it, when it entered, and two kinds of notes.
           'Proveedor', 'Fecha de ingreso', 'Notas internas', 'Detalles para el comprador',
           # USED-READY-01 — optional, for used devices; after everything else, as always.
           'Garantía (días)', 'Estado funcional', 'Defectos', 'Accesorios',
           # USED-INSPECTION-BULK-01 — the inspection part by part (USED-INTAKE-01), optional, used devices only.
           'Estado de la pantalla', 'Estado de Face ID / Touch ID', 'Estado de las cámaras',
           'Historial de reparaciones', 'Detalle de reparaciones (interno)']

#: field -> the headers it answers to, already folded by `normalize_header`.
_ALIASES = {
    'code': ('codigo', 'codigo de barras', 'codigo del producto', 'sku', 'codigo sku', 'codigo producto'),
    'name': ('producto', 'producto modelo', 'modelo', 'nombre', 'nombre del producto'),
    'branch': ('sucursal', 'tienda', 'almacen', 'local'),
    # «Nº de serie», «No. de serie», «Nro. de serie», «S/N»: one column, however it is headed.
    'serial_number': (*SERIAL_HEADERS, 'serie', 'serial', 'ns'),
    'imei': ('imei', 'imei 1', 'imei1'),
    'imei2': ('imei 2', 'imei2', 'segundo imei'),
    'condition': ('condicion', 'estado'),
    'cost': ('costo', 'costo unitario', 'costo de compra'),
    'reason': ('motivo referencia', 'motivo', 'referencia', 'documento', 'motivo o documento de ingreso',
               'documento de ingreso'),
    # DC2. «Modelo» is ALSO a heading of the product name in older files: when
    # it is the only one, it stays the name (and is tried as a model only if
    # no product has that name).
    'model': ('modelo', 'modelo catalogo'),
    'capacity': ('capacidad', 'almacenamiento'),
    'colour': ('color', 'colour'),
    'sim': ('sim', 'tipo de sim'),
    # INV-LOAD-02 — the stock templates head it «Versión (región / país de venta)»: only that heading, so a generic
    # «Versión» of an older file stays unread.
    'region': ('region', 'version region pais de venta', 'version region'),
    'line': ('linea', 'linea nuevo seminuevo', 'linea nuevo o seminuevo'),
    'grade': ('estado estetico', 'estado cosmetico', 'grado estetico'),
    'battery': ('bateria', 'bateria porcentaje', 'salud de bateria', 'salud de la bateria'),
    'sale_price': ('precio de venta', 'precio venta'),
    # INV-LOAD-01.
    # Only headers that name THESE columns: a generic «Fecha», «Notas» or «Observaciones» of an older file stays
    # unread (as before), so a file that loaded yesterday does not start failing — nor a footer row come alive.
    'supplier': ('proveedor', 'proveedor nombre o ruc', 'ruc del proveedor', 'ruc proveedor'),
    'received_on': ('fecha de ingreso', 'fecha ingreso', 'fecha de entrada'),
    # INV-LOAD-02 — «Observaciones (notas internas)» of the stock templates; a bare «Observaciones» stays unread.
    'notes': ('notas internas', 'nota interna', 'observaciones notas internas'),
    'public_notes': ('detalles para el comprador', 'detalles comprador', 'notas publicas'),
    # USED-READY-01. NO column inspects or publishes: every device enters pending and unpublished.
    'warranty_days': ('garantia dias', 'garantia', 'garantia en dias', 'dias de garantia'),
    'functional_state': ('estado funcional', 'funcionamiento'),
    'defects': ('defectos', 'fallas'),
    'accessories': ('accesorios', 'incluye'),
    # USED-INSPECTION-BULK-01 — ONLY the template's own headers (`INSPECTION_COLUMNS`), case, accents and spaces aside.
    # A company's own «Pantalla» (6,1"), «Cámaras» (48 MP) or «Reparaciones» column of an older file stays unread, as it
    # always was: read as an inspection it would turn every row of that file into an error (review of #538).
    'screen_state': ('estado de la pantalla',),
    'biometrics_state': ('estado de face id touch id',),
    'cameras_state': ('estado de las camaras',),
    'repairs': ('historial de reparaciones',),
    'repairs_detail': ('detalle de reparaciones interno',),
}
#: USED-READY-01 — the used-only columns: field -> the header named in a warning.
_USED_COLUMNS = {'warranty_days': 'Garantía (días)', 'functional_state': 'Estado funcional',
                 'defects': 'Defectos', 'accessories': 'Accesorios'}
#: USED-INSPECTION-BULK-01 — the inspection part by part: field -> its header, built on the reception screen's words
#: (`UnitInspectionFields`: «Pantalla», «Face ID / Touch ID», «Cámaras», «Reparaciones», «Detalle de reparaciones
#: (interno)») so that no generic column of an older file is mistaken for one (`_ALIASES`), and never with «inspección»
#: in it: no column inspects (`test_stock_load`). In the order of `stock_unit_services.USED_INSPECTION_FIELDS`.
#: Unlike the four above, a value on a NEW device is an error of the row, never ignored: the row goes through
#: `clean_used_details`, which refuses it (`not_used_line`) exactly as the reception and the device sheet do.
INSPECTION_COLUMNS = {'screen_state': 'Estado de la pantalla', 'biometrics_state': 'Estado de Face ID / Touch ID',
                      'cameras_state': 'Estado de las cámaras', 'repairs': 'Historial de reparaciones',
                      'repairs_detail': 'Detalle de reparaciones (interno)'}
#: The closed vocabularies of the inspection: field -> the model's choices (the words the screen shows).
INSPECTION_CHOICES = {'screen_state': StockUnit.InspectionCheck, 'biometrics_state': StockUnit.InspectionCheck,
                      'cameras_state': StockUnit.InspectionCheck, 'repairs': StockUnit.RepairHistory}


def _quoted_words(choices) -> str:
    return ', '.join(f'«{label}»' for label in choices.labels)


def _inspection_notes() -> dict:
    """field -> the note on its header: what it is and, for a closed vocabulary, every word the load accepts."""
    checks = _quoted_words(StockUnit.InspectionCheck)
    common = ('Opcional, sólo para seminuevos (en un equipo nuevo es un error de la fila). Vacía = «Por '
              'inspeccionar». No aprueba la inspección ni publica el equipo.')
    return {
        'screen_state': f'{common} Cómo está la pantalla: {checks}.',
        'biometrics_state': f'{common} Face ID o Touch ID, el que tenga: {checks}.',
        'cameras_state': f'{common} Las cámaras: {checks}.',
        'repairs': f'{common} Su historial de reparaciones: {_quoted_words(StockUnit.RepairHistory)}.',
        'repairs_detail': (f'{common} Qué se reparó o cambió, en palabras del taller. Sólo lo ve el personal. Hasta '
                           f'{stock_unit_services.MAX_REPAIRS_DETAIL} caracteres.'),
    }


def _inspection_lists(sheet, column) -> None:
    """The drop-downs of the closed vocabularies; `column(field)` is the field's letter."""
    from .import_exports import add_cell_list, cell_list

    for field, choices in INSPECTION_CHOICES.items():
        add_cell_list(sheet, column(field), cell_list(choices.labels))


#: A header that says HOW MANY refuses the file: «Cantidad», «Cantidad inicial»,
#: «Stock inicial - Almacén 1», «Nº de unidades». What counts stock is decided in
#: one place (`import_formats.counts_stock`); «Stock mínimo», «Unidades de
#: medida» or «Costo unitario» do not.

#: What marked the example row of the PREVIOUS template. The template is now one
#: sheet with nothing under its headers, but files made with the old one are
#: still uploaded, and that row is not a device.
EXAMPLE_SERIAL_PREFIX = 'EJEMPLO'


class UnitImportError(Exception):
    """The file, or the job, cannot be used. The message is for the operator; `code` when the screen acts on it."""

    def __init__(self, detail='', *, code=''):
        super().__init__(detail)
        self.code = code


# ---------------------------------------------------------------------------
# Template
# ---------------------------------------------------------------------------

def _conditions() -> dict[str, str]:
    """What a person may write in «Condición» -> the stored value."""
    known = {}
    for value, label in StockUnit.Condition.choices:
        known[normalize_header(label)] = value
        known[normalize_header(value)] = value
    return known


def _header_notes() -> dict:
    labels = ', '.join(label for _value, label in StockUnit.Condition.choices)
    return {
        'Código': (
            'Una fila es UN equipo físico: dos teléfonos iguales son dos filas. No hay columna de cantidad. '
            'Aquí va el código del producto (o su código de barras). El producto debe existir y estar marcado '
            '«con número de serie» en Inventario › Equipos.'
        ),
        'Producto': 'Sólo si no hay código: el nombre exacto del producto.',
        'Sucursal': 'La sucursal donde entra el equipo, con su nombre tal como aparece en el sistema.',
        'Número de serie': (
            'Obligatorio, salvo en un producto marcado «lleva IMEI» cuya fila trae un IMEI válido: ahí es opcional. '
            'No se repite dentro del mismo producto.'
        ),
        'IMEI': (
            '15 dígitos. Obligatorio si el producto está marcado «lleva IMEI»; en los demás, vacío '
            'salvo que el equipo tenga uno. No se repite en ningún equipo de la empresa.'
        ),
        'IMEI 2': 'Opcional, sólo para equipos con dos líneas y con el primer IMEI indicado. Distinto del primero.',
        'Condición': f'{labels}. Vacío = Nuevo.',
        'Costo': (
            'Opcional. Lo que costó ese equipo, sin IGV ni símbolo de moneda: es su costo específico, '
            'con el que se calcula el margen cuando se vende.'
        ),
        'Motivo / referencia': (
            'El documento con el que entró: factura de compra, guía, inventario inicial. '
            'Queda en el Kardex de cada equipo.'
        ),
        'Modelo': (
            'Opcional. En vez de «Código» o «Producto»: el modelo del catálogo de equipos, con «Capacidad», '
            '«Color», «SIM», «Región» y «Línea», dice de qué variante es el equipo.'
        ),
        'Capacidad': 'Opcional, con «Modelo»: una opción que ya existe (por ejemplo «128 GB»).',
        'Color': 'Opcional, con «Modelo»: una opción de color que ya existe.',
        'SIM': 'Opcional, con «Modelo»: la opción de SIM de la variante, si el modelo la lleva.',
        'Región': 'Opcional, con «Modelo»: la opción de región de la variante, si el modelo la lleva.',
        'Línea': 'Opcional: «Nuevo» o «Seminuevo». Vacío = Nuevo.',
        'Estado estético': 'Opcional, para seminuevos: uno de los estados de la escala de la empresa.',
        'Batería %': 'Opcional: la salud de la batería MEDIDA, de 0 a 100. Vacío = «no informado».',
        'Precio de venta': (
            'Sólo para seminuevos: el precio de ESTE equipo en la tienda. Un seminuevo sin precio no se '
            'ofrece en línea. Un equipo nuevo se vende al precio de su variante.'
        ),
        'Proveedor': (
            'Opcional: quien te vendió el equipo, con su nombre o su RUC tal como está en Proveedores. '
            'Un proveedor que no existe en tu empresa es un error de la fila.'
        ),
        'Fecha de ingreso': (
            'Opcional: el día en que el equipo entró a la tienda (AAAA-MM-DD o DD/MM/AAAA). '
            'Vacía = hoy. No puede ser futura ni anterior al año 2000.'
        ),
        'Notas internas': f'Opcional: sólo las ve el personal. Hasta {stock_unit_services.MAX_NOTES} caracteres.',
        'Detalles para el comprador': (
            'Opcional, sólo para seminuevos: lo que el comprador lee del equipo (rayones, accesorios). '
            'Hasta 500 caracteres.'
        ),
        'Garantía (días)': (
            'Opcional, para seminuevos: los días de garantía de ESTE equipo. Vacío = la política de garantía de '
            'la empresa; 0 = sin garantía.'
        ),
        'Estado funcional': 'Opcional, para seminuevos: «Sin fallas» o «Con fallas» (con «Defectos»).',
        'Defectos': 'Opcional, para seminuevos: lo que no funciona o está dañado. Lo lee el comprador.',
        'Accesorios': 'Opcional, para seminuevos: lo que trae (caja, cargador, cable…). Lo lee el comprador.',
        **{INSPECTION_COLUMNS[field]: note for field, note in _inspection_notes().items()},
    }


def template_bytes(branches=()) -> bytes:
    """
    The device template: ONE sheet, «Equipos», its headers and nothing under them.

    IMPORT-SPLIT-01. The example row and the sheet of instructions are gone from
    what we hand out; what they said is on the screen and in a note on each
    header. A file made with the previous template is still read (`_pick_sheet`,
    `EXAMPLE_SERIAL_PREFIX`).

    `branches`: the names offered under «Sucursal» — the ones THIS person can
    load into, so the list never names a branch they do not operate. «Condición»
    is the list the system knows. Both lists offer and neither blocks, as in the
    owner's file: the upload is what accepts or refuses a row.
    """
    from .import_exports import add_cell_list, cell_list, header_notes, number_columns, text_columns

    workbook = _workbook()
    sheet = workbook.active
    sheet.title = SHEET
    _header_row(sheet, HEADERS)
    header_notes(sheet, _header_notes())
    sheet.freeze_panes = 'A2'
    _autosize(sheet, [20, 43, 25, 27, 22, 22, 23, 18, 48, 30, 16, 16, 14, 12, 16, 20, 14, 18, 28, 18, 36, 40, 16, 20, 40, 32,
                      20, 30, 20, 24, 40])
    text_columns(sheet, ('A', 'D', 'E', 'F'))

    from openpyxl.utils import get_column_letter

    def column(header):
        return get_column_letter(HEADERS.index(header) + 1)

    # By header, never by letter: A1b moved «Línea» and what follows it two columns to the right.
    number_columns(sheet, (column('Costo'), column('Batería %'), column('Precio de venta'), column('Garantía (días)')))
    text_columns(sheet, (column('Proveedor'),))     # a RUC is a code: its digits are kept as typed
    add_cell_list(sheet, column('Línea'), cell_list(['Nuevo', 'Seminuevo']))
    add_cell_list(sheet, column('Estado funcional'), cell_list(['Sin fallas', 'Con fallas']))
    add_cell_list(sheet, 'C', cell_list(branches))
    add_cell_list(sheet, 'G', cell_list(label for _value, label in StockUnit.Condition.choices))
    _inspection_lists(sheet, lambda field: column(INSPECTION_COLUMNS[field]))

    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# INV-LOAD-02 — the two stock templates: new devices and used ones
# ---------------------------------------------------------------------------
#
# Built from THIS module's column registry (`_ALIASES`): every header below is read by `_columns` as the field next to
# it, and every field the importer reads is either in the template of its line or in `NOT_IN_STOCK_TEMPLATES` with
# the reason. `test_stock_load` holds the three to each other, so a column the importer would silently ignore cannot
# enter a template, nor a new importer column stay out of one unnoticed.
#
# THE LINE IS THE TEMPLATE'S. Its data sheet is named after it («Equipos nuevos» / «Equipos seminuevos»): a row is
# looked up among the variants of that line only, and a row of the other line is an error of the row.

LINE_NEW, LINE_USED = Product.CONDITION_NEW, Product.CONDITION_USED
LINE_LABELS = {LINE_NEW: 'equipos nuevos', LINE_USED: 'seminuevos'}
_LINE_WORD = {LINE_NEW: 'Nuevo', LINE_USED: 'Seminuevo'}

_STOCK_BASE = [
    ('Sucursal', 'branch'), ('Modelo', 'model'), ('Capacidad', 'capacity'), ('Color', 'colour'), ('SIM', 'sim'),
    ('Versión (región / país de venta)', 'region'), ('IMEI 1', 'imei'), ('IMEI 2', 'imei2'), ('Serie', 'serial_number'),
    ('Proveedor', 'supplier'), ('Costo', 'cost'),
    # NEW-TEMPLATE-PRICE (owner, 2026-11-24) — in BOTH templates, right after «Costo». In the used one it is the
    # device's own price (as always); in the new one it is only a PROPOSAL for the variant's price: compared in the
    # preview, never applied unless a person with `products.manage` confirms it when registering (`apply_units`).
    ('Precio de venta', 'sale_price'),
]
_STOCK_TAIL = [('Fecha de ingreso', 'received_on'), ('Observaciones (notas internas)', 'notes')]
_STOCK_USED = [
    ('Estado estético', 'grade'), ('Salud de batería (%)', 'battery'),
    ('Estado funcional', 'functional_state'), ('Defectos', 'defects'), ('Accesorios', 'accessories'),
    ('Garantía (días)', 'warranty_days'), ('Detalles para el comprador', 'public_notes'),
]
#: USED-INSPECTION-BULK-01 — the inspection part by part, under the device template's headers. At the END of the used
#: template, so every column it had keeps its place.
_STOCK_INSPECTION = [(header, field) for field, header in INSPECTION_COLUMNS.items()]
STOCK_TEMPLATES = {
    LINE_NEW: {'filename': 'stock-equipos-nuevos.xlsx', 'sheet': 'Equipos nuevos',
               'title': 'Stock de equipos nuevos', 'columns': [*_STOCK_BASE, *_STOCK_TAIL]},
    LINE_USED: {'filename': 'stock-seminuevos.xlsx', 'sheet': 'Equipos seminuevos',
                'title': 'Stock de seminuevos',
                'columns': [*_STOCK_BASE, *_STOCK_USED, *_STOCK_TAIL, *_STOCK_INSPECTION]},
}
#: The columns only the used template carries. A file of the NEW template that brings one is refused whole: what it
#: says would otherwise be ignored on every row («ignorado en un equipo nuevo»). «Precio de venta» is no longer one of
#: them (NEW-TEMPLATE-PRICE): in the new template it proposes the variant's price, and is never stored on the device.
USED_TEMPLATE_FIELDS = frozenset(field for _header, field in (*_STOCK_USED, *_STOCK_INSPECTION))
#: What says «this is a used device» in a row whose line nobody said (INV-LOAD-02 review, #409): the used-only columns
#: AND «Precio de venta». A new device sells at its variant's price, so a row priced on its own without a line is never
#: guessed new (its price would be dropped): LINE_UNSAID.
LINE_SIGNAL_FIELDS = USED_TEMPLATE_FIELDS | {'sale_price'}
#: What the importer reads that neither stock template carries, and why.
NOT_IN_STOCK_TEMPLATES = {
    'code': 'El equipo se identifica por «Modelo» y sus opciones, no por un código de producto.',
    'name': '«Modelo» es el modelo del catálogo, nunca el nombre de un producto.',
    'condition': 'La condición es la de la línea de la variante (nuevo o usado): no se escribe.',
    'reason': 'El motivo o documento de ingreso se indica una vez, al subir el archivo.',
    'line': 'La línea la fija la plantilla.',
}
#: Sheet name (folded) -> the line it loads.
_TEMPLATE_SHEETS = {normalize_header(spec['sheet']): line for line, spec in STOCK_TEMPLATES.items()}

#: A Luhn-valid synthetic IMEI for the example row (never a real device's). The row is skipped by its «Serie».
#: STOCK-REAL-READY: 3500000… so nobody mistakes it for a real device's (the old one began with a plausible TAC).
_EXAMPLE_IMEI = '350000000000006'


def clean_line_option(value) -> str:
    """The line a caller asked for (`new` / `used`), or '' for none. Anything else is refused."""
    value = str(value or '').strip()
    if value and value not in STOCK_TEMPLATES:
        raise UnitImportError('La línea debe ser «new» (equipos nuevos) o «used» (seminuevos).')
    return value


def _stock_notes(line) -> dict:
    """field -> the note on its header in the stock template of `line`."""
    variant = 'NUEVA' if line == LINE_NEW else 'SEMINUEVA'
    return {
        'branch': 'Obligatoria (o elige una sucursal al subir el archivo): su nombre tal como aparece en el sistema.',
        'model': (f'Obligatorio: el modelo del catálogo (Catálogo › Modelos), por ejemplo «iPhone 16 Pro». Con las '
                  f'columnas siguientes dice de qué variante {variant} es el equipo. La variante debe existir.'),
        'capacity': 'La capacidad de la variante, si el modelo la lleva (por ejemplo «256 GB»).',
        'colour': 'El color de la variante, tal como está en el catálogo.',
        'sim': 'La opción de SIM de la variante, si el modelo la lleva (por ejemplo «eSIM»). Vacía si no.',
        'region': ('La versión de la variante: la región o el país de venta del equipo (por ejemplo «USA»), si el '
                   'modelo la distingue. Vacía si no.'),
        'imei': ('15 dígitos, sin espacios. Obligatorio si la variante está marcada «lleva IMEI». No se repite en '
                 'ningún equipo de la empresa.'),
        'imei2': 'Opcional: el segundo IMEI de un equipo con dos líneas. Distinto del primero.',
        'serial_number': ('El número de serie del fabricante. Opcional si la fila trae un IMEI válido y la variante '
                          '«lleva IMEI»; obligatorio en los demás. No se repite dentro de la misma variante.'),
        'supplier': ('Opcional: quien te vendió el equipo, con su nombre o su RUC tal como está en Proveedores. '
                     'Sólo puede llenarla quien ve proveedores.'),
        'cost': ('Opcional: lo que costó ESTE equipo, sin IGV ni símbolo de moneda (1234.50). Sólo puede llenarla '
                 'quien ve costos; si no, déjala vacía.'),
        'received_on': ('Opcional: el día en que el equipo entró a la tienda (AAAA-MM-DD o DD/MM/AAAA). Vacía = hoy. '
                        'No puede ser futura ni anterior al año 2000.'),
        'notes': (f'Opcional: notas internas, sólo para el personal (ubicación, observaciones). Hasta '
                  f'{stock_unit_services.MAX_NOTES} caracteres.'),
        'sale_price': (
            ('El precio de ESTE equipo en la tienda, mayor que cero. Sin precio no se vende en línea ni en caja. Sólo '
             'lo fija quien administra productos.') if line == LINE_USED else
            ('Opcional: el precio de venta que esperas para la variante, mayor que cero (3499.90). Un equipo nuevo se '
             'vende al precio de su variante: este valor NO lo cambia solo. Si es distinto, la vista previa muestra la '
             'diferencia y quien administra productos puede confirmar el cambio al registrar. Nunca se toma del '
             'costo: vacía = no se propone nada.')),
        'grade': 'Opcional: uno de los estados de la escala de la empresa (por ejemplo «Excelente»).',
        'battery': 'Opcional: la salud de la batería MEDIDA, de 0 a 100. Vacía = «no informado».',
        'functional_state': 'Opcional: «Sin fallas» o «Con fallas» (entonces llena «Defectos»).',
        'defects': 'Opcional: lo que no funciona o está dañado. Lo lee el comprador.',
        'accessories': 'Opcional: lo que trae (caja, cargador, cable…). Lo lee el comprador.',
        'warranty_days': ('Opcional: los días de garantía de ESTE equipo. Vacía = la política de garantía de la '
                          'empresa; 0 = sin garantía. Sólo la fija quien administra productos.'),
        'public_notes': 'Opcional: lo que el comprador lee del equipo (rayones, detalles). Hasta 500 caracteres.',
        **_inspection_notes(),
    }


def _stock_example(line, branches) -> dict:
    """The example row: skipped at upload by its «Serie» (`EXAMPLE_SERIAL_PREFIX`), and it says so twice."""
    from .xlsx_reader import looks_like_formula

    branch = next((name for name in branches if not looks_like_formula(name)), 'Tienda principal')
    row = {'branch': branch, 'model': 'iPhone 16', 'capacity': '128 GB',
           'colour': 'Negro', 'imei': _EXAMPLE_IMEI, 'serial_number': f'{EXAMPLE_SERIAL_PREFIX}-BORRA-ESTA-FILA',
           'cost': 2500, 'received_on': '2026-01-15',
           'notes': 'FILA DE EJEMPLO: no se carga. Escribe tus equipos desde la fila 3.'}
    if line == LINE_USED:
        row.update(colour='Azul', sale_price=1999, grade='Excelente', battery=88, functional_state='Sin fallas',
                   accessories='Caja y cable', warranty_days=90, public_notes='Rayón leve en el marco.',
                   screen_state='Funciona', biometrics_state='Funciona', cameras_state='Funciona',
                   repairs='Sin reparaciones')
    return row


def _stock_help(line) -> list[list[str]]:
    """The «Instrucciones» sheet: read-only, never read by the upload (`_pick_sheet` skips it)."""
    spec = STOCK_TEMPLATES[line]
    other = STOCK_TEMPLATES[LINE_USED if line == LINE_NEW else LINE_NEW]['title']
    notes = _stock_notes(line)
    lines = [
        [spec['title']],
        [],
        ['UNA FILA = UN EQUIPO FÍSICO. Dos teléfonos iguales son dos filas, cada uno con su IMEI o su serie.'],
        [f'Esta plantilla carga sólo {LINE_LABELS[line]}. Para los otros usa «{other}».'],
        ['La fila 2 es un EJEMPLO: no se carga aunque la dejes. Escribe tus equipos desde la fila 3.'],
        [f'No cambies los encabezados ni el nombre de la hoja «{spec["sheet"]}»: el sistema los lee para saber qué '
         f'es cada columna y qué línea carga.'],
        ['El tipo de ingreso (inventario inicial o compra) y el motivo se eligen al subir el archivo.'],
        ['Subir el archivo sólo PREVISUALIZA: nada se registra hasta que confirmes, y entra todo el archivo o nada.'],
        [],
        ['Columna', 'Qué escribir'],
        *[[header, notes[field]] for header, field in spec['columns']],
    ]
    if line == LINE_NEW:
        lines += [
            [],
            ['¿Y el precio?', 'Un equipo nuevo se vende al precio de su variante (Catálogo › Modelos). «Precio de '
                              'venta» es opcional y no cambia solo el precio de la variante.'],
            ['Si coincide', 'No pasa nada: la variante ya tiene ese precio.'],
            ['Si es distinto', 'La vista previa muestra la variante, su precio actual, el del archivo, la diferencia, '
                               'cuántos equipos entran y cuántos ya hay en stock. Quien administra productos puede '
                               'marcar «Actualizar el precio de la variante» y confirmarlo al registrar; sin esa '
                               'confirmación el precio de la variante no cambia.'],
            ['Dos precios distintos', 'Si el archivo trae dos precios para la misma variante, no se propone ninguno: '
                                      'corrige el archivo o cambia el precio en Catálogo › Modelos.'],
            ['¿Y el costo?', 'El costo nunca se usa como precio de venta.'],
        ]
    else:
        lines += [
            [],
            ['DESPUÉS DE CARGAR (no son columnas: la carga nunca los cambia)'],
            ['Estado de inspección', 'Todo seminuevo entra «Pendiente de inspección». Quien tiene el permiso de '
                                     'inspeccionar lo aprueba o lo rechaza en la ficha del equipo. Sin inspección '
                                     'aprobada no se vende ni en caja ni en la web.'],
            ['Fotografías de la unidad', 'Se suben en la ficha del equipo (Inventario › Equipos). La web exige al '
                                         'menos una foto real del equipo.'],
            ['Estado de publicación', 'Todo seminuevo entra SIN PUBLICAR. Se publica en su ficha cuando tiene precio, '
                                      'inspección aprobada y al menos una foto.'],
        ]
    return lines


def stock_template_bytes(line, branches=(), grades=()) -> bytes:
    """
    INV-LOAD-02 — «Stock de equipos nuevos» or «Stock de seminuevos»: the data sheet (its name fixes the line) with a
    note on each header, ONE example row that the upload skips, the lists that are cheap to offer, and a read-only
    «Instrucciones» sheet. `branches`: the names THIS person may load into; `grades`: the company's cosmetic scale.
    """
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    from .import_exports import add_cell_list, cell_list, header_notes, number_columns, text_columns

    spec = STOCK_TEMPLATES[line]
    fields = [field for _header, field in spec['columns']]
    notes = _stock_notes(line)

    workbook = _workbook()
    sheet = workbook.active
    sheet.title = spec['sheet']
    _header_row(sheet, [header for header, _field in spec['columns']])
    header_notes(sheet, {header: notes[field] for header, field in spec['columns']})
    example = _stock_example(line, branches)
    grey = Font(italic=True, color='6B7280')
    for index, field in enumerate(fields, start=1):
        sheet.cell(row=2, column=index, value=example.get(field)).font = grey
    sheet.freeze_panes = 'A2'
    widths = {'branch': 22, 'model': 26, 'region': 30, 'imei': 19, 'imei2': 19, 'serial_number': 28,
              'supplier': 26, 'notes': 40, 'defects': 32, 'accessories': 28, 'public_notes': 40,
              'received_on': 16, 'functional_state': 16, 'grade': 16, 'battery': 18, 'warranty_days': 16,
              'sale_price': 16, 'screen_state': 20, 'biometrics_state': 30, 'cameras_state': 20, 'repairs': 24,
              'repairs_detail': 40}
    _autosize(sheet, [widths.get(field, 14) for field in fields])

    def column(field):
        return get_column_letter(fields.index(field) + 1)

    text_columns(sheet, [column(f) for f in ('imei', 'imei2', 'serial_number', 'supplier')])
    number_columns(sheet, [column(f) for f in ('cost', 'sale_price', 'battery', 'warranty_days') if f in fields])
    add_cell_list(sheet, column('branch'), cell_list(branches))
    if line == LINE_USED:
        add_cell_list(sheet, column('functional_state'), cell_list(['Sin fallas', 'Con fallas']))
        add_cell_list(sheet, column('grade'), cell_list(grades))
        _inspection_lists(sheet, column)

    help_sheet = workbook.create_sheet(HELP_SHEET)
    for row in _stock_help(line):
        help_sheet.append(row)
    help_sheet['A1'].font = Font(bold=True, size=13)
    help_sheet.column_dimensions['A'].width = 34
    help_sheet.column_dimensions['B'].width = 110
    help_sheet.protection.sheet = True          # read-only: it informs, it is never filled

    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def template_line_of(sheet_name) -> str:
    """The line a stock template's data sheet fixes, or '' for any other sheet."""
    return _TEMPLATE_SHEETS.get(normalize_header(sheet_name), '')


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------

def _columns(headers, *, template_line: str = '') -> dict[str, int]:
    """
    field -> column index, from the header row. Refuses a file that is not this template.

    `template_line` (INV-LOAD-02): the file is a stock template of that line. Its «Modelo» is the catalogue model only
    (never a product name), and the NEW template refuses a used-only column instead of ignoring it on every row.
    """
    folded = [normalize_header(header) for header in headers]
    columns = {}
    for field, aliases in _ALIASES.items():
        for index, key in enumerate(folded):
            if key in aliases:
                columns[field] = index
                break
    if template_line:
        if 'name' in columns and columns['name'] == columns.get('model'):
            del columns['name']
        if 'model' not in columns and 'code' not in columns and 'name' not in columns:
            raise UnitImportError('No se encontró la columna «Modelo». Descarga la plantilla y úsala tal cual.')
        if template_line == LINE_NEW:
            extra = [str(headers[columns[field]]) for field in _ALIASES
                     if field in USED_TEMPLATE_FIELDS and field in columns]
            if extra:
                raise UnitImportError(
                    f'La plantilla de equipos nuevos no lleva la columna «{extra[0]}»: es de seminuevos. Quítala, '
                    f'o carga esos equipos con la plantilla «{STOCK_TEMPLATES[LINE_USED]["title"]}».'
                )
    if 'serial_number' not in columns:
        raise UnitImportError(
            'No se encontró la columna «Número de serie». Descarga la plantilla de equipos y úsala tal cual.'
        )
    if 'code' not in columns and 'name' not in columns and not (template_line and 'model' in columns):
        raise UnitImportError('No se encontró la columna «Código» ni «Producto».')
    # An older file that heads the product name «Modelo» maps it to both: the
    # name is tried first, as it always was.
    extra = sorted({str(headers[i]) for i, key in enumerate(folded) if counts_stock(key)})
    if extra:
        raise UnitImportError(
            f'Esta plantilla no lleva la columna «{extra[0]}»: una fila es un equipo. '
            f'Para dos equipos iguales escribe dos filas, cada una con su número de serie.'
        )
    return columns


def _pick_sheet(workbook) -> str:
    names = list(workbook.sheetnames)
    for name in names:
        if normalize_header(name) == normalize_header(SHEET):
            return name
    for name in names:
        if normalize_header(name) != normalize_header(HELP_SHEET):
            return name
    raise UnitImportError('El archivo no tiene una hoja de equipos.')


ZERO_PRICE = 'El precio de venta debe ser mayor que cero; déjalo vacío si aún no tiene precio.'
WARRANTY_IGNORED = 'Garantía (días) ignorada: sólo quien administra productos fija la garantía.'
_FLOAT_NOISE = 1e-9  # Excel noise is ~1e-13; a typed 1899.9999999 is not noise


def _sheet_price(text: str, *, numeric: bool) -> str:
    """
    INV-RECEIVE-PRICE-03 (review B, P2) — the sale price as the sheet MEANT it.

    Excel keeps amounts as binary floats, so a cell showing 1180 can hold 1179.9999999999998. When the source cell
    was a NUMBER and it is within float noise of two decimals, it is that amount («1180.00»); a real third decimal
    (1899.999) — or the same digits typed as text — is passed through as written and refused by the price rule.
    """
    if not numeric or not text:
        return text
    try:
        value = float(text)
    except ValueError:
        return text
    if math.isfinite(value) and abs(value - round(value, 2)) < _FLOAT_NOISE:
        return f'{round(value, 2):.2f}'
    return text


#: The device cost errors of a row, as `import_exports._COST_MESSAGE_PREFIXES` knows them (SEC-IMPORT-01).
COST_MESSAGE_PREFIX = 'Costo del equipo: '


def _sheet_cost(text: str, *, numeric: bool):
    """
    B1-0b-1 — the «Costo» cell as the sheet MEANT it. A TEXT cell is what a person typed: it goes on as text and
    `stock_unit_services._money` reads it by B1-0's policy («5.500» is ambiguous). A NUMBER cell is a number, never
    re-read as text («12.345» is twelve and a third decimal, not twelve thousand): within float noise of two decimals
    it is that amount; otherwise the float goes on and is refused for its third decimal, never rounded in silence.
    """
    if not numeric or not text:
        return text
    try:
        value = float(text)
    except ValueError:
        return text
    if math.isfinite(value) and abs(value - round(value, 2)) < _FLOAT_NOISE:
        return Decimal(f'{round(value, 2):.2f}') + Decimal('0.00')      # «-0» is zero
    return value


def _is_zero(text: str) -> bool:
    try:
        return Decimal(text.strip()) == 0
    except (InvalidOperation, ValueError):
        return False


#: STOCK-EXISTING-01 — `existing`: devices the shop already had, on a shelf whose opening is closed. Written as
#: PURCHASE_ENTRY with the mark `existing_stock` (receipt_services), counted apart in the simulation.
ENTRY_PURCHASE, ENTRY_OPENING, ENTRY_EXISTING = 'purchase', 'opening', 'existing'


def existing_reason(reason: str) -> str:
    """
    STOCK-EXISTING-01 review — the Kardex reason of existing stock reads «Inventario existente · <motivo>», like
    «Recibir mercadería»'s (`receipt_services.reason_for`), cut to what `receive_units` accepts.
    """
    text = f'Inventario existente · {reason}' if reason else 'Inventario existente'
    limit = stock_unit_services.MAX_REASON
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _entry_kind(value) -> str:
    if value in (None, ''):
        return ENTRY_PURCHASE
    if value not in (ENTRY_PURCHASE, ENTRY_OPENING, ENTRY_EXISTING):
        raise UnitImportError('Indica si es una compra, inventario inicial o inventario existente.')
    return value


def _folded(text) -> str:
    return ' '.join(str(text or '').split()).lower()


class _SupplierIndex:
    """
    INV-LOAD-01 — «Proveedor» as a person writes it: the supplier's name (case and spaces aside) or its document
    number (RUC/DNI). Only `company`'s suppliers are read, so one of another company is simply not found.
    """

    def __init__(self, company):
        self.by_name, self.by_document = {}, {}
        for supplier in Supplier.objects.filter(company=company).order_by('pk'):
            self.by_name.setdefault(_folded(supplier.name), supplier)
            document = ''.join(supplier.document_number.split())
            if document:
                self.by_document.setdefault(document, supplier)

    def find(self, text) -> tuple:
        """(supplier, '') or (None, the row's error)."""
        supplier = self.by_name.get(_folded(text)) or self.by_document.get(''.join(str(text).split()))
        if supplier is None:
            return None, (f'No existe el proveedor «{str(text)[:60]}» en esta empresa. Escríbelo como está en '
                          f'Proveedores (nombre o RUC) o déjalo vacío.')
        if not supplier.is_active:
            return None, f'El proveedor «{supplier.name}» está desactivado: actívalo o déjalo vacío.'
        return supplier, ''


def _reception_key(values: dict) -> tuple:
    """
    One reception per (branch, product, document, supplier, entry day): a Kardex line a person can read, and one
    supplier and one date per `receive_units` call. The preview's simulation and the apply group by THIS key, so the
    movements the preview announces are the movements the apply writes.
    """
    return (values.get('branch_id') or 0, values.get('product_id') or 0, values.get('reason') or '',
            values.get('supplier_id') or 0, values.get('received_on') or '')


def _chunks(count: int) -> int:
    return -(-count // stock_unit_services.MAX_BATCH)


def simulate(company, staged: list[dict], *, entry_kind: str) -> dict:
    """
    INV-LOAD-01 — what the file would do if it were registered now: per branch × product, the available devices and the
    shelf quantity before and after, and how many Kardex lines of each type it writes. Reads only.

    Built from the rows that WILL be registered, grouped exactly as `apply_units` groups them (`_reception_key`,
    `MAX_BATCH`): the test suite holds the two to the same numbers.
    """
    # STOCK-EXISTING-01 — the counts are keyed by what a person reads: opening, purchase, or existing stock (a
    # PURCHASE_ENTRY with its mark, never counted as a purchase).
    counted = (StockMovement.INITIAL_STOCK if entry_kind == ENTRY_OPENING
               else StockMovement.EXISTING_STOCK if entry_kind == ENTRY_EXISTING
               else StockMovement.PURCHASE_ENTRY)
    movement_type = StockMovement.INITIAL_STOCK if entry_kind == ENTRY_OPENING else StockMovement.PURCHASE_ENTRY
    receptions: dict[tuple, int] = {}
    shelves: dict[tuple, int] = {}
    names: dict[tuple, tuple] = {}
    for values in staged:
        receptions[_reception_key(values)] = receptions.get(_reception_key(values), 0) + 1
        shelf = (values.get('branch_id'), values.get('product_id'))
        shelves[shelf] = shelves.get(shelf, 0) + 1
        names.setdefault(shelf, (values.get('branch') or '', values.get('name') or ''))

    branch_ids = {branch for branch, _ in shelves}
    product_ids = {product for _, product in shelves}
    stock = {
        (row['branch_id'], row['product_id']): row['quantity']
        for row in BranchStock.objects.filter(
            branch__company=company, branch_id__in=branch_ids, product_id__in=product_ids,
        ).values('branch_id', 'product_id', 'quantity')
    }
    available: dict[tuple, int] = {}
    for branch_id, product_id in StockUnit.objects.filter(
            company=company, status=StockUnit.Status.AVAILABLE, branch_id__in=branch_ids,
            product_id__in=product_ids).values_list('branch_id', 'product_id'):
        available[(branch_id, product_id)] = available.get((branch_id, product_id), 0) + 1

    rows = []
    for (branch_id, product_id), adds in sorted(shelves.items(), key=lambda item: (names[item[0]], item[0])):
        units_before = available.get((branch_id, product_id), 0)
        stock_before = stock.get((branch_id, product_id), 0)
        rows.append({
            'branch_id': branch_id, 'branch': names[(branch_id, product_id)][0],
            'product_id': product_id, 'product': names[(branch_id, product_id)][1],
            'adds': adds, 'units_before': units_before, 'units_after': units_before + adds,
            'stock_before': stock_before, 'stock_after': stock_before + adds,
        })
    movements = sum(_chunks(count) for count in receptions.values())
    kinds = (StockMovement.PURCHASE_ENTRY, StockMovement.INITIAL_STOCK, StockMovement.EXISTING_STOCK)
    return {
        'entry_type': movement_type,
        'entry_kind': entry_kind,
        'movements': {kind: movements if kind == counted else 0 for kind in kinds},
        'units': {kind: len(staged) if kind == counted else 0 for kind in kinds},
        'shelves': rows,
    }


def shelves_now(company, pairs) -> dict[tuple, dict]:
    """
    INV-LOAD-02 — (branch_id, product_id) -> {'units': available devices, 'stock': `BranchStock.quantity`}, as the
    database says NOW (inside the caller's transaction). Reads only.
    """
    pairs = set(pairs)
    branch_ids = {branch for branch, _ in pairs}
    product_ids = {product for _, product in pairs}
    found = {pair: {'units': 0, 'stock': 0} for pair in pairs}
    for row in BranchStock.objects.filter(branch__company=company, branch_id__in=branch_ids,
                                          product_id__in=product_ids).values('branch_id', 'product_id', 'quantity'):
        pair = (row['branch_id'], row['product_id'])
        if pair in found:
            found[pair]['stock'] = row['quantity']
    for pair in StockUnit.objects.filter(company=company, status=StockUnit.Status.AVAILABLE, branch_id__in=branch_ids,
                                         product_id__in=product_ids).values_list('branch_id', 'product_id'):
        if pair in found:
            found[pair]['units'] += 1
    return found


def _opening_problem(branch, product) -> str:
    # INV-OPENING-01 — the same rule as «Recibir mercadería» (lazy import: receipt_services imports this module's peers).
    from .receipt_services import opening_problem
    return opening_problem(branch, product)


LINE_UNSAID = ('La fila trae datos de seminuevo y no dice si el equipo es nuevo o seminuevo: elige la línea al subir '
               'el archivo, usa la plantilla de su línea o llena «Línea».')

SUPPLIERS_FORBIDDEN = ('No tienes permiso para ver proveedores: deja vacía la columna «Proveedor» (lo completa quien '
                       'los administra).')


# ---------------------------------------------------------------------------
# NEW-TEMPLATE-PRICE — «Precio de venta» of the new template: a proposal, never an automatic change
# ---------------------------------------------------------------------------
#
# The owner's rules (2026-11-24): a price in the file that differs from the variant's commercial price is NOT applied
# by itself. The preview says the difference, its reach and a proposal; changing the price needs `products.manage`
# AND an explicit confirmation when registering, tied to THIS job (the proposed price is the file's, and the variant's
# price is still the one the preview saw). The acquisition cost is never a price.

#: The apply refused the price updates for want of `products.manage` (403). Nothing was written.
PRICES_FORBIDDEN = 'prices_forbidden'
#: IMPORT-WARRANTY-AUTHORITY — the apply of a job that carries a warranty or a device's own price, by somebody without
#: `products.manage` (403 `PRICES_FORBIDDEN`). Nothing was written.
COMMERCIAL_TERMS_IN_JOB = ('Esta carga trae garantías o precios de venta de equipos y tu usuario no puede fijarlos: '
                           'pide que quien administra productos apruebe esos precios y garantías, o registra los '
                           'equipos sin precios ni garantías. No se registró nada.')


def _staged_rows_carry_commercial_terms(rows) -> list[int]:
    """The file rows (`row_number`) whose staged data carries a warranty or a device's own sale price."""
    found = []
    for row in rows:
        data = row.normalized_data if isinstance(row.normalized_data, dict) else {}
        price = data.get('sale_price')
        if stock_unit_services.states_a_warranty(data) or not (
                price is None or (isinstance(price, str) and not price.strip())):
            found.append(row.row_number)
    return found


# ---------------------------------------------------------------------------
# IMPORT-TERMS-APPROVAL — the explicit approval of a job's commercial terms
# ---------------------------------------------------------------------------
#
# The owner's decision (2026-11-25): devices may always come in operationally without `products.manage`, but never
# with the file's prices or warranties by implication. A job that stages them is registered by somebody without that
# authority only after the EXPLICIT approval of somebody who holds it in the job's company — bound to what was approved
# (`terms_digest`) and to its author still holding the authority when the load is registered — or with the terms
# dropped (`without_commercial_terms`). Who prepared (`created_by`), approved and registered (`applied_by`) is kept.
# The approval covers the devices' OWN terms only: a variant price proposal (NEW-TEMPLATE-PRICE) changes the price of
# every device of the variant, in the shop and on the web, and still needs `products.manage` from whoever applies.

#: The terms changed since they were approved (409). Nothing was written.
TERMS_APPROVAL_STALE = 'terms_approval_stale'
#: An approval of a job without commercial terms (400).
NO_COMMERCIAL_TERMS = 'no_commercial_terms'
#: An approval of a job that is no longer a preview (400).
JOB_NOT_PREVIEWED = 'job_not_previewed'

#: `commercial_terms` of an applied load (summary and audit): what happened to the file's prices and warranties.
TERMS_APPLIED, TERMS_DROPPED, TERMS_NONE = 'applied', 'dropped', 'none'


def _term_text(data, name):
    """A staged price or warranty as canonical text; None when the row states none (0 days is one)."""
    if name == 'warranty_days':
        return str(data['warranty_days']).strip() if stock_unit_services.states_a_warranty(data) else None
    value = data.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return str(value).strip()


def terms_digest(rows) -> str:
    """
    sha256 of the commercial terms of a job's CREATE rows, in file order: per row its number, variant and identifiers
    (a price approved for one device never moves to another) and its sale price and warranty. What an approval binds.
    """
    canonical = []
    for row in sorted(rows, key=lambda r: (r.row_number, r.pk)):
        data = row.normalized_data if isinstance(row.normalized_data, dict) else {}
        canonical.append([row.row_number, data.get('product_id'), data.get('serial_number') or '',
                          data.get('imei') or '', _term_text(data, 'sale_price'), _term_text(data, 'warranty_days')])
    return hashlib.sha256(json.dumps(canonical, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


def _create_rows(job):
    return list(job.rows.filter(action=BulkImportRow.CREATE).order_by('row_number', 'pk'))


def _person(user) -> str:
    if user is None:
        return ''
    return (user.get_full_name() or '').strip() or user.get_username()


def _approval_problem(job, rows):
    """(code, message) when the job's approval does not cover its terms now; None when it does."""
    if not job.terms_approved_digest:
        return None, None
    name = _person(job.terms_approved_by) or 'Quien la aprobó'
    if terms_digest(rows) != job.terms_approved_digest:
        return TERMS_APPROVAL_STALE, (
            f'Los precios o garantías de esta carga cambiaron desde que {name} los aprobó. No se registró nada: pide '
            f'que los aprueben otra vez, o registra los equipos sin precios ni garantías.')
    # Asked of the approver NOW, like of whoever applies. Known race (accepted, review of #434): a role change that
    # commits between this read and the end of the apply is not seen — memberships and roles are not locked here,
    # as nowhere else a capability is asked.
    if not device_catalog.user_may_manage_products(job.terms_approved_by, job.company):
        return PRICES_FORBIDDEN, (
            f'{name} aprobó los precios y garantías de esta carga, pero ya no administra productos. No se registró '
            f'nada: pide la aprobación de quien administre productos ahora, o registra los equipos sin precios ni '
            f'garantías.')
    # The reach the approval asked (the job's branches, `import_access`), asked again.
    from .import_access import _job_within_reach

    if not _job_within_reach(job.terms_approved_by, job.company, job):
        return PRICES_FORBIDDEN, (
            f'{name} aprobó los precios y garantías de esta carga, pero ya no tiene acceso a todas sus sucursales. No '
            f'se registró nada: pide la aprobación de quien administre productos en esas sucursales, o registra los '
            f'equipos sin precios ni garantías.')
    return None, None


def terms_state(job) -> dict:
    """What the screen needs: whether the job stages commercial terms, and its approval (`valid` now)."""
    rows = _create_rows(job)
    carrying = _staged_rows_carry_commercial_terms(rows)
    approval = None
    if job.terms_approved_digest:
        code, _message = _approval_problem(job, rows)
        approval = {'by_name': _person(job.terms_approved_by), 'at': job.terms_approved_at,
                    'valid': bool(carrying) and code is None}
    return {'carries_commercial_terms': bool(carrying), 'commercial_terms_rows': carrying,
            'terms_approval': approval}


@transaction.atomic
def approve_terms(*, job, actor, request=None):
    """
    Approve the devices' own sale prices and warranties this job stages. Returns `(job, changed)`.

    Only somebody holding `products.manage` in the job's company (`PRICES_FORBIDDEN`), only a preview that can still be
    registered, only a job that stages terms (`NO_COMMERCIAL_TERMS`). The preparer may approve their own job: allowed,
    and said in the audit (`self_approval`). The same approver approving the same terms again changes nothing; anybody
    else, or other terms, replaces the approval.
    """
    from . import import_freshness

    job = BulkImportJob.objects.select_for_update().get(pk=job.pk)
    if job.import_type != BulkImportJob.UNITS:
        raise UnitImportError('Este trabajo no es una carga de equipos.')
    if not device_catalog.user_may_manage_products(actor, job.company):
        raise UnitImportError('Sólo quien administra productos puede aprobar precios y garantías.',
                              code=PRICES_FORBIDDEN)
    if job.status != BulkImportJob.PREVIEWED:
        raise UnitImportError('Esta carga ya no está en vista previa: no hay nada que aprobar.', code=JOB_NOT_PREVIEWED)
    if job.rows_error:
        raise UnitImportError(
            f'Hay {job.rows_error} fila(s) con error: esta carga no se puede registrar ni aprobar.')
    import_freshness.refuse_if_expired(job, UnitImportError)
    rows = _create_rows(job)
    carrying = _staged_rows_carry_commercial_terms(rows)
    if not carrying:
        raise UnitImportError('Esta carga no trae precios ni garantías de equipos: no hay nada que aprobar.',
                              code=NO_COMMERCIAL_TERMS)
    digest = terms_digest(rows)
    if job.terms_approved_by_id == actor.pk and job.terms_approved_digest == digest:
        return job, False
    replaced = job.terms_approved_by_id if job.terms_approved_digest else None
    job.terms_approved_by = actor
    job.terms_approved_at = timezone.now()
    job.terms_approved_digest = digest
    job.save(update_fields=['terms_approved_by', 'terms_approved_at', 'terms_approved_digest'])
    self_approval = job.created_by_id == actor.pk
    if self_approval:
        logger.info('unit import %s: commercial terms approved by the user who prepared it (%s)', job.pk, actor.pk)
    AdminAuditLog.log(
        actor=actor, action='unit_import_terms_approved', target_type='bulk_import_job', target_id=job.pk,
        metadata={'company_id': job.company_id, 'job_id': job.pk, 'rows': len(carrying), 'digest': digest[:12],
                  'prepared_by_id': job.created_by_id, 'self_approval': self_approval,
                  'replaced_approver_id': replaced},
        request=request, company=job.company,
    )
    return job, True


#: `price_updates` is not a confirmed copy of a proposal of this job (400). Nothing was written.
PRICE_UPDATE_INVALID = 'price_update_invalid'


def _soles(amount: Decimal) -> str:
    return f'S/ {amount:.2f}'


def _price_note(product, file_price: Decimal) -> str:
    """The row's warning when the file's price is not the variant's, or '' when they agree."""
    current = product.price
    if file_price == current:
        return ''
    if current <= 0:
        return (f'«{product.name}» aún no tiene precio de venta; el archivo propone {_soles(file_price)}. No se aplica '
                f'solo: revisa la propuesta antes de registrar.')
    difference = file_price - current
    sign = '+' if difference > 0 else '-'
    return (f'Precio del archivo {_soles(file_price)} distinto del de la variante «{product.name}» '
            f'({_soles(current)}; diferencia {sign}{abs(difference):.2f}). No se aplica solo: revisa la propuesta '
            f'antes de registrar.')


def price_review(company, staged: list[dict], *, products: dict, branch_ids) -> list[dict]:
    """
    Per variant whose file price is not its price: the price now, the file's price(s), the proposal (one price only;
    two or more is a conflict, and nothing is proposed), how many devices of it the file brings and how many are
    already available in `branch_ids` (the job's branches), and whether it is published and sold online. Reads only.
    """
    per_variant: dict[int, dict] = {}
    for values in staged:
        product_id = values.get('product_id')
        if product_id is None:
            continue
        entry = per_variant.setdefault(product_id, {'units': 0, 'priced': 0, 'prices': set()})
        entry['units'] += 1
        if values.get('file_price'):
            entry['priced'] += 1
            entry['prices'].add(Decimal(values['file_price']))
    wanted = {pk: entry for pk, entry in per_variant.items()
              if entry['prices'] and entry['prices'] != {products[pk].price}}
    if not wanted:
        return []
    in_stock: dict[int, int] = {}
    for product_id in StockUnit.objects.filter(company=company, status=StockUnit.Status.AVAILABLE,
                                               product_id__in=wanted, branch_id__in=set(branch_ids)).values_list(
                                                   'product_id', flat=True):
        in_stock[product_id] = in_stock.get(product_id, 0) + 1
    review = []
    for product_id, entry in sorted(wanted.items(), key=lambda item: (products[item[0]].name, item[0])):
        product = products[product_id]
        prices = sorted(entry['prices'])
        proposal = prices[0] if len(prices) == 1 else None
        review.append({
            'variant_id': product.pk, 'name': product.name, 'current_price': f'{product.price:.2f}',
            'has_price': product.price > 0, 'file_prices': [f'{price:.2f}' for price in prices],
            'conflict': len(prices) > 1,
            'proposed_price': f'{proposal:.2f}' if proposal is not None else None,
            'difference': f'{proposal - product.price:.2f}' if proposal is not None else None,
            'units_in_file': entry['units'], 'rows_with_price': entry['priced'],
            'units_in_stock': in_stock.get(product_id, 0),
            'is_published_online': product.is_published_online, 'is_sold_online': product.is_sold_online,
            'pending_draft': product.is_pending_draft,
        })
    return review


def clean_price_updates(job, actor, raw) -> list[dict]:
    """
    The confirmed price updates of an apply, checked against THIS job's proposals. Reads only. [] when none was sent.

    Refused whole: without `products.manage` (`PRICES_FORBIDDEN`, asked of whoever APPLIES — a preview made by somebody
    who holds it is no way in for somebody who does not), or when an update is not a confirmed copy of a proposal
    (`PRICE_UPDATE_INVALID`): not a list, `confirm` other than true, a variant the review did not propose (another
    company's included), a conflict, a price other than the file's, or the same variant twice.
    """
    if raw in (None, '', []):
        return []
    if not device_catalog.user_may_manage_products(actor, job.company):
        raise UnitImportError('Sólo quien administra productos puede cambiar el precio de una variante. No se registró '
                              'nada: registra el archivo sin actualizar precios.', code=PRICES_FORBIDDEN)
    invalid = UnitImportError('La actualización de precios no coincide con la propuesta de esta vista previa. No se '
                              'registró nada: vuelve a revisarla.', code=PRICE_UPDATE_INVALID)
    if not isinstance(raw, list):
        raise invalid
    proposals = {entry['variant_id']: entry for entry in (job.summary or {}).get('price_review') or []
                 if isinstance(entry, dict) and not entry.get('conflict') and entry.get('proposed_price')}
    cleaned, seen = [], set()
    for update in raw:
        if not isinstance(update, dict) or update.get('confirm') is not True:
            raise invalid
        variant_id = update.get('variant_id')
        if isinstance(variant_id, bool) or not isinstance(variant_id, int) or variant_id in seen:
            raise invalid
        proposal = proposals.get(variant_id)
        try:
            price = stock_unit_services.clean_sale_price(update.get('price') if not isinstance(
                update.get('price'), float) else None)
        except stock_unit_services.StockUnitError:
            price = None
        if proposal is None or price is None or price != Decimal(proposal['proposed_price']):
            raise invalid
        seen.add(variant_id)
        cleaned.append({'variant_id': variant_id, 'price': price, 'seen_price': Decimal(proposal['current_price'])})
    return cleaned


def _messages(detail) -> list[str]:
    """The sentences of a DRF error detail (a dict of lists, a list or one message), in order."""
    if isinstance(detail, dict):
        return [message for value in detail.values() for message in _messages(value)]
    if isinstance(detail, (list, tuple)):
        return [message for value in detail for message in _messages(value)]
    return [str(detail)]


def apply_price_updates(job, actor, updates: list[dict], *, request=None) -> list[dict]:
    """
    Write the confirmed updates, inside the caller's transaction, AFTER the load's devices: their movements already
    hold each variant's row (shelf → product, the order of every sale; locking the product before its shelf deadlocked
    a concurrent sale). Each variant is locked again (pk order, `of=('self',)`) and must still be this company's, not
    archived, and at the price the preview saw; otherwise `preview_stale` (409) and nothing is written. The price goes through the product's own
    write (`write_product_fields`: its validation and audit fields), never the sale switch: a draft stays a draft.
    """
    if not updates:
        return []
    from rest_framework.exceptions import ValidationError

    from .admin_views import write_product_fields
    from .import_freshness import PREVIEW_STALE

    locked = {product.pk: product for product in Product.objects.select_for_update(of=('self',)).filter(
        company=job.company, pk__in=[update['variant_id'] for update in updates]).order_by('pk')}
    done = []
    for update in sorted(updates, key=lambda item: item['variant_id']):
        product = locked.get(update['variant_id'])
        if product is None or product.archived_at is not None or product.price != update['seen_price']:
            now = f' (ahora {_soles(product.price)})' if product is not None else ''
            raise UnitImportError(
                f'El precio de «{getattr(product, "name", "la variante")}» cambió desde la vista previa{now}. No se '
                f'registró nada: sube el archivo otra vez para revisar la propuesta con el precio de ahora.',
                code=PREVIEW_STALE)
        old = product.price
        try:
            product, changed = write_product_fields(job.company, product, {'price': f'{update["price"]:.2f}'})
        except ValidationError as exc:               # the product's own rule: the refusal of the whole apply, with why
            reason = ' '.join(_messages(exc.detail)) or 'el producto no admite el cambio.'
            raise UnitImportError(f'No se pudo cambiar el precio de «{product.name}»: {reason} No se registró nada.',
                                  code=PRICE_UPDATE_INVALID) from None
        AdminAuditLog.log(
            actor=actor, action='product_updated', target_type='product', target_id=product.pk,
            request=request, company=job.company,
            metadata={'product_name': product.name, 'product_id': product.pk, 'changed_fields': changed,
                      'via': 'stock_import', 'job_id': job.pk},
        )
        done.append({'variant_id': product.pk, 'old_price': f'{old:.2f}', 'new_price': f'{product.price:.2f}'})
    return done


@transaction.atomic
def preview_units(*, company, actor, upload, filename, reachable_branch_ids,
                  default_branch=None, default_reason: str = '', entry_kind=None,
                  suppliers_allowed: bool = False, line=None) -> BulkImportJob:
    """
    Stage a workbook of devices. Writes NO unit and NO movement.

    `reachable_branch_ids` are the branches this caller may write to. A row for
    any other branch of the company is an error on that row; a branch of another
    company is not found at all, because the lookup starts from this company.

    `suppliers_allowed` (D-F-3, INV-LOAD-01 review): whether this caller may read who sold a device. Without it a filled
    «Proveedor» is a row error with one sentence whatever it says, so a RUC is never turned into a name.

    `line` (INV-LOAD-02): the line the caller says the file loads (`new` / `used`). A stock template says it by its
    sheet; the two must agree. With a line, every row is looked up among the variants of that line only.
    """
    entry_kind = _entry_kind(entry_kind)
    line = clean_line_option(line)
    data = xlsx_reader.check_upload(upload, filename=filename)
    workbook, _notes = xlsx_reader.load_workbook(data)
    sheet_name = _pick_sheet(workbook)
    refusal = report_sheet_refusal(sheet_name)
    if refusal:
        # INVENTORY-UNIFIED-01: a report is read, not loaded. Before anything is staged.
        raise UnitImportError(refusal)
    try:
        headers, rows, _truncated = xlsx_reader.read_rows(
            workbook, sheet_name, header_row=1, limit=MAX_UNITS + 1, mode=xlsx_reader.FULL_IMPORT,
        )
    except xlsx_reader.XlsxError:
        raise UnitImportError(f'Se cargan hasta {MAX_UNITS} equipos por archivo. Divide el archivo.') from None
    template_line = template_line_of(sheet_name)
    if line and template_line and line != template_line:
        raise UnitImportError(
            f'Este archivo es la plantilla de {LINE_LABELS[template_line]} y elegiste cargar {LINE_LABELS[line]}. '
            f'Sube la plantilla que corresponde.'
        )
    line = line or template_line
    columns = _columns(headers, template_line=template_line)
    # STOCK-TEMPLATE-EXPORT — a hidden IMEI or serial is a review copy, whatever its sheet says: never loaded.
    from .identifier_masking import cells_refusal
    refusal = cells_refusal(rows, [columns.get(field) for field in ('imei', 'imei2', 'serial_number')])
    if refusal:
        raise UnitImportError(refusal)

    reachable = set(reachable_branch_ids)
    branches = {
        ' '.join(branch.name.split()).lower(): branch
        for branch in Branch.objects.filter(company=company)
    }
    fallback = None
    if default_branch is not None:
        fallback = next((b for b in branches.values() if b.pk == default_branch), None)
        if fallback is None:
            raise UnitImportError('La sucursal indicada no pertenece a esta empresa.')
    default_reason = ' '.join(str(default_reason or '').split())

    # DC2 review — a device's sale price is the catalogue's decision.
    prices_allowed = device_catalog.user_may_manage_products(actor, company)
    # COST-WRITE-AUTHORITY (owner's decision C) — a device's cost is written only by `costs.view`.
    costs_allowed = cost_services.user_may_view_costs(actor, company)
    index = CatalogueIndex(company)
    products = {product.pk: product for product in Product.objects.filter(company=company)}
    conditions = _conditions()
    # INV-UNIT-CORRECT-01: a voided device frees its identifiers.
    live_units = StockUnit.objects.filter(company=company).exclude(status=StockUnit.Status.VOIDED)
    in_stock_serials = set(live_units.values_list('product_id', 'serial_number'))
    # DC1 — a SOLD device is history: its sale was valued at its cost.
    sold_serials = set(StockUnit.objects.filter(
        company=company, status=StockUnit.Status.SOLD).values_list('product_id', 'serial_number'))
    # INV-SERIAL-01 / INV-LOAD-01 — a serial already on ANOTHER product of the company: a warning, as in the receipt.
    serial_products: dict[str, dict[int, str]] = {}
    for serial, product_pk, product_name in live_units.exclude(serial_number__isnull=True).exclude(
            serial_number='').values_list('serial_number', 'product_id', 'product__name'):
        serial_products.setdefault(serial, {})[product_pk] = product_name
    # INV-LOAD-01 — «Proveedor» by name or RUC, only among THIS company's suppliers.
    suppliers = _SupplierIndex(company)
    in_stock_imeis = set()
    for imei, imei2 in live_units.filter(
        Q(imei__isnull=False) | Q(imei2__isnull=False),
    ).values_list('imei', 'imei2'):
        in_stock_imeis.update(value for value in (imei, imei2) if value)

    job = BulkImportJob.objects.create(
        company=company, import_type=BulkImportJob.UNITS,
        original_filename=_safe_filename(filename), file_sha256=_sha256(data),
        mapping_snapshot={'sheet_name': sheet_name, 'mapping': columns,
                          'headers': [str(header) for header in headers]},
        options_snapshot={'default_branch': getattr(fallback, 'pk', None), 'default_reason': default_reason,
                          'entry_kind': entry_kind, 'line': line},
        created_by=actor,
    )

    staged, counts = [], dict(create=0, skip=0, error=0)
    seen_serials: dict[tuple[int, str], int] = {}
    unmarked = 0
    seen_imeis: dict[str, int] = {}
    seen_serial_products: dict[str, dict[int, str]] = {}
    seen_serial_rows: dict[str, int] = {}
    branch_ids = set()

    def stage(row_number, action, *, key='', data=None, errors=None, warnings=None):
        staged.append(BulkImportRow(
            job=job, sheet_name=sheet_name, row_number=row_number, action=action, match_key=key[:120],
            normalized_data=data or {}, errors=errors or [], warnings=warnings or [],
        ))
        counts[action] += 1

    catalog_cache: dict = {}     # A2: models, palettes and the vocabulary, read once per pass
    for row_number, values, _numeric in rows:
        def cell(field):
            raw = values.get(columns.get(field)) if field in columns else None
            if raw is xlsx_reader.FORMULA:
                return raw
            return '' if raw is None else str(raw).strip()

        fields = {field: cell(field) for field in _ALIASES}
        if not any(value for value in fields.values() if value is not xlsx_reader.FORMULA):
            if any(value is xlsx_reader.FORMULA for value in fields.values()):
                stage(row_number, BulkImportRow.ERROR, errors=['La fila tiene fórmulas: escribe los valores.'])
            else:
                stage(row_number, BulkImportRow.SKIP, warnings=['Fila vacía.'])
            continue
        if any(value is xlsx_reader.FORMULA for value in fields.values()):
            stage(row_number, BulkImportRow.ERROR, errors=['La fila tiene fórmulas: escribe los valores.'])
            continue
        if fields['serial_number'].upper().startswith(EXAMPLE_SERIAL_PREFIX):
            stage(row_number, BulkImportRow.SKIP, key=fields['serial_number'],
                  warnings=['Fila de ejemplo de la plantilla: no se carga. Reemplázala por tus equipos.'])
            continue

        errors, warnings, imei_unmarked = [], [], False
        data = {'name': fields['name'] or fields['code']}

        # -- which product ----------------------------------------------------
        if template_line and not (fields['code'] or fields['name']):
            # INV-LOAD-02 — a stock template names the model and its options, never a product.
            product_id, match_error, match_warnings = None, None, []
            if not fields['model']:
                match_error = 'Indica el «Modelo» del equipo.'
        else:
            product_id, match_error, _matched_by, match_warnings = index.match(
                code=fields['code'], name=fields['name'],
            )
        line_text, errors_line, by_model = fields['line'], '', False
        if line:
            # INV-LOAD-02 — the line of the template (or of the screen) decides; a «Línea» cell may only agree.
            try:
                if device_catalog.clean_line(fields['line'], default=line) != line:
                    errors_line = f'Este archivo carga {LINE_LABELS[line]}: la fila dice «{fields["line"][:20]}».'
            except device_catalog.CatalogError as exc:
                errors_line = str(exc)
            line_text = _LINE_WORD[line]
        # DC2 — no product by code or name, and the row names a model: the
        # variant of that model with these options in that line.
        if (product_id is None or match_error) and fields['model']:
            try:
                notes = []
                spec = device_catalog.resolve_variant_spec(
                    company, model_name=fields['model'], line_text=line_text,
                    labels=[fields['capacity'], fields['colour'], fields['sim'], fields['region']],
                    cache=catalog_cache, notes=notes,
                )
            except device_catalog.CatalogError as exc:
                if not match_error:
                    match_error = str(exc)
            else:
                variant = device_catalog.find_variant(company, spec)
                if variant is not None and variant.archived_at is not None:
                    # VARIANT-SAFE-01: devices are never loaded into an archived variant.
                    from .variant_lifecycle import archived_refusal

                    match_error = archived_refusal(variant)
                elif variant is None:
                    match_error = (f'«{spec["model_name"]}» no tiene esa variante. '
                                   f'Créala en Catálogo › Modelos.')
                else:
                    # A2 (P8): what the company's vocabulary read (an alias, «256gb», a folded label) is said.
                    product_id, match_error, match_warnings = variant.pk, None, list(notes)
                    by_model = True
        warnings.extend(match_warnings)
        product = products.get(product_id)
        if errors_line:
            errors.append(errors_line)
        if match_error:
            errors.append(match_error)
        elif product is None:
            errors.append('No existe un producto con ese código o nombre en esta empresa.')
        elif product.archived_at is not None:
            from .variant_lifecycle import archived_refusal

            errors.append(archived_refusal(product))
            product = None
        elif not product.is_serialized:
            errors.append(
                f'«{product.name}» no se controla por número de serie. Actívalo en Inventario › Equipos '
                f'antes de cargar sus equipos.'
            )
            product = None
        elif line and product.condition_line != line:
            # INV-LOAD-02 — a code or a name that points at a variant of the OTHER line.
            word = _LINE_WORD.get(product.condition_line, product.condition_line)
            errors.append(f'«{product.name}» es de la línea «{word}»: este archivo carga {LINE_LABELS[line]}.')
            product = None
        if product is not None:
            data.update(product_id=product.pk, name=product.name)

        # -- which branch -----------------------------------------------------
        branch = None
        if fields['branch']:
            branch = branches.get(' '.join(fields['branch'].split()).lower())
            if branch is None:
                errors.append(f'No existe la sucursal «{fields["branch"][:60]}» en esta empresa.')
        elif fallback is not None:
            branch = fallback
        else:
            errors.append('Indica la sucursal del equipo.')
        if branch is not None:
            if not branch.is_active:
                errors.append(f'La sucursal {branch.name} está inactiva.')
                branch = None
            elif branch.pk not in reachable:
                errors.append(f'No tienes acceso a la sucursal {branch.name}.')
                branch = None
        if branch is not None and product is not None and entry_kind == ENTRY_OPENING:
            problem = _opening_problem(branch, product)
            if problem:
                errors.append(problem)
        if branch is not None:
            data.update(branch_id=branch.pk, branch=branch.name)
            # Counted even if the row ends in error: an error row still carries
            # the serial and the IMEI, and they belong to this branch.
            branch_ids.add(branch.pk)

        # -- the device itself ------------------------------------------------
        condition = ''
        if fields['condition']:
            condition = conditions.get(normalize_header(fields['condition']), '')
            if not condition:
                labels = ', '.join(label for _value, label in StockUnit.Condition.choices)
                errors.append(f'Condición desconocida: «{fields["condition"][:40]}». Usa {labels}.')

        if product is not None and fields['line']:
            try:
                wanted_line = device_catalog.clean_line(fields['line'])
            except device_catalog.CatalogError as exc:
                errors.append(str(exc))
            else:
                if wanted_line != product.condition_line:
                    errors.append(f'«{product.name}» no es de la línea «{fields["line"][:20]}».')
        sale_price = _sheet_price(fields['sale_price'], numeric=columns.get('sale_price') in _numeric)
        if sale_price and template_line == LINE_NEW:
            # NEW-TEMPLATE-PRICE — a PROPOSAL for the variant's price, read by the device price's own rule. Never
            # stored on the device and never applied here: compared, said on the row, and summed up per variant.
            try:
                file_price = stock_unit_services.clean_sale_price(sale_price)
            except stock_unit_services.StockUnitError as exc:
                errors.append(ZERO_PRICE if _is_zero(sale_price) else str(exc))
            else:
                if product is not None:
                    data['file_price'] = str(file_price)
                    note = _price_note(product, file_price)
                    if note:
                        warnings.append(note)
            sale_price = ''
        elif sale_price and product is not None and product.condition_line != 'used':
            warnings.append('Precio de venta ignorado: un equipo nuevo se vende al precio de su variante.')
            sale_price = ''
        elif sale_price and not prices_allowed:
            warnings.append('Precio de venta ignorado: sólo quien administra productos fija precios.')
            sale_price = ''
        elif sale_price and _is_zero(sale_price):
            # The owner's rule: a price is greater than zero. An empty cell is «no price yet», never a zero.
            errors.append(ZERO_PRICE)
            sale_price = ''

        # INV-LOAD-01 — the buyer reads details only of a used device; a new one is described by its variant.
        public_notes = fields['public_notes']
        if public_notes and product is not None and product.condition_line != 'used':
            warnings.append('Detalles para el comprador ignorados: sólo se indican en equipos seminuevos.')
            public_notes = ''

        # INV-LOAD-01 — who sold it and when it entered.
        if fields['supplier'] and not suppliers_allowed:
            errors.append(SUPPLIERS_FORBIDDEN)
        elif fields['supplier']:
            supplier, problem = suppliers.find(fields['supplier'])
            if problem:
                errors.append(problem)
            else:
                data.update(supplier_id=supplier.pk, supplier=supplier.name)
        try:
            # A date cell arrives as its ISO text (`xlsx_reader.normalize_scalar`); a typed one as written.
            received_on = stock_unit_services.clean_received_on(fields['received_on'])
        except stock_unit_services.StockUnitError as exc:
            errors.append(str(exc))
        else:
            if received_on is not None:
                data['received_on'] = received_on.isoformat()

        # COST-WRITE-AUTHORITY — without `costs.view` a filled «Costo» is an error of the row, the same
        # sentence whatever it says: the value is not read, and a file with errors registers nothing.
        cost_cell = fields['cost']
        if cost_cell and not costs_allowed:
            errors.append(cost_services.COSTS_IN_FILE)
            cost_cell = ''
        cost_cell = _sheet_cost(cost_cell, numeric=columns.get('cost') in _numeric)

        # USED-READY-01 — warranty, functional state, defects and accessories are a used device's: in a new one they
        # are ignored and said, like its price.
        # INV-LOAD-02 review — a row found by its MODEL whose line nobody said (no template, no line chosen on screen,
        # no «Línea» cell) took the default, NEW. With a used device's data on it, that is a guess: never loaded.
        stated = [name for name in sorted(LINE_SIGNAL_FIELDS) if fields[name]]
        if not line and not fields['line'] and stated and fields['model'] and (
                product is None or (by_model and product.condition_line != LINE_USED)):
            errors.append(LINE_UNSAID)
        used_details = {name: fields[name] for name in _USED_COLUMNS if fields[name]}
        if used_details and product is not None and product.condition_line != 'used':
            warnings.append(f'{", ".join(_USED_COLUMNS[n] for n in used_details)}: ignorado en un equipo nuevo.')
            used_details = {}
        elif 'warranty_days' in used_details and not prices_allowed:
            # IMPORT-WARRANTY-AUTHORITY — the warranty is a commercial promise to the buyer: the price's authority, as
            # on the device sheet (`stock_unit_views`). Without `products.manage` it is ignored and said, like the price.
            warnings.append(WARRANTY_IGNORED)
            used_details.pop('warranty_days')

        # USED-INSPECTION-BULK-01 — only the cells that say something: an empty one is «not stated» and changes
        # nothing. Read by the reception's own cleaners (words or codes); on a new device `clean_used_details`
        # refuses them (`not_used_line`): an error of the row, never ignored.
        inspection = {name: fields[name] for name in INSPECTION_COLUMNS if fields[name]}

        cleaned = None
        if product is not None:
            try:
                cleaned = stock_unit_services.clean_unit(product, {
                    **used_details, **inspection,
                    'serial_number': fields['serial_number'], 'imei': fields['imei'], 'imei2': fields['imei2'],
                    # INV-INTAKE-GUARD-01: an empty «Condición» takes the variant's line («Usado» in a used one), and a
                    # condition that contradicts it is refused by the cleaning itself (a row error).
                    'condition': condition, 'cost': cost_cell,
                    # DC2 — optional; cleaned by the same rules as the screen.
                    'battery_health': fields['battery'], 'cosmetic_grade': fields['grade'],
                    'sale_price': sale_price,
                    # INV-LOAD-01 — cleaned by the same rules as the screen: too long is an error, never a cut.
                    'notes': fields['notes'], 'public_notes': public_notes,
                })
            except stock_unit_services.StockUnitError as exc:
                # B1-0b-1: a cost that cannot be read may repeat the cell («7,391» es ambiguo…). The prefix lets
                # `import_exports.cost_free_message` hide the amount from a reader without `costs.view`.
                errors.append(f'{COST_MESSAGE_PREFIX}{exc}' if exc.field == 'cost' else str(exc))
            else:
                warning = stock_unit_services.condition_line_warning(product, condition=cleaned['condition'])
                if warning:
                    warnings.append(warning[0].upper() + warning[1:])
                # IMPORT-SPLIT-01. The rule of the screen stands — an IMEI is
                # optional for a product not marked as carrying one — but a
                # file is where a row lands under the wrong product, so it says so.
                if not product.requires_imei and cleaned['imei']:
                    imei_unmarked = True
                    warnings.append(
                        f'«{product.name}» no está marcado «lleva IMEI»: el IMEI se guarda, pero no se exigirá '
                        f'al vender. Si la fila es de otro producto, corrígela antes de cargar.'
                    )
        elif not fields['serial_number'] and not fields['imei']:
            # The product is unknown (its own error says so): with an IMEI the serial may be optional once it is
            # found (SERIAL-OPTIONAL-01), so only a row with neither is told about the serial here.
            errors.append('Cada equipo lleva su número de serie.')

        if cleaned is not None:
            serial_key = (product.pk, cleaned['serial_number'])
            imeis = [value for value in (cleaned['imei'], cleaned['imei2']) if value]
            if not cleaned['serial_number']:
                # SERIAL-OPTIONAL-01 — a device that entered by its IMEI alone: the IMEI checks below tell it apart.
                pass
            elif serial_key in seen_serials:
                errors.append(
                    f'Este número de serie está repetido en el archivo (fila {seen_serials[serial_key]}).')
            elif serial_key in sold_serials:
                errors.append(
                    f'El equipo {cleaned["serial_number"]} ya fue vendido: no se vuelve a cargar y su costo '
                    f'no se puede cambiar.')
            elif serial_key in in_stock_serials:
                errors.append(
                    f'El número de serie {cleaned["serial_number"]} ya está registrado para este producto.')
            for value in imeis:
                if value in seen_imeis:
                    errors.append(f'El IMEI {value} está repetido en el archivo (fila {seen_imeis[value]}).')
                elif value in in_stock_imeis:
                    errors.append(f'El IMEI {value} ya está registrado en otro equipo de la empresa.')
                # SCAN-TO-STOCK-01 review H1 — one value is never a serial on one device and an IMEI on another.
                elif value in seen_serial_rows:
                    errors.append(f'El IMEI {value} es la serie de otro equipo del archivo '
                                  f'(fila {seen_serial_rows[value]}).')
                elif value in serial_products:
                    errors.append(f'El IMEI {value} es la serie de otro equipo de la empresa.')
            serial_value = cleaned['serial_number']
            if serial_value and serial_value in seen_imeis:
                errors.append(f'La serie {serial_value} es el IMEI de otro equipo del archivo '
                              f'(fila {seen_imeis[serial_value]}).')
            elif serial_value and serial_value in in_stock_imeis:
                errors.append(f'La serie {serial_value} es el IMEI de otro equipo de la empresa.')
            if cleaned['serial_number']:
                # INV-SERIAL-01 — the same serial on ANOTHER product (in stock, or earlier in this file): a WARNING.
                # The database keys a serial per product; a device without an IMEI could enter twice under two
                # variants, and only the person can tell whether it is the same device.
                serial = cleaned['serial_number']
                elsewhere = [name for pk, name in serial_products.get(serial, {}).items() if pk != product.pk]
                in_file = [name for pk, name in seen_serial_products.get(serial, {}).items() if pk != product.pk]
                if elsewhere:
                    warnings.append(f'Ese número de serie ya está registrado en «{elsewhere[0]}». Si es el mismo '
                                    f'equipo, no lo cargues otra vez.')
                elif in_file:
                    warnings.append(f'Ese número de serie aparece también en «{in_file[0]}» en este archivo.')
                seen_serial_products.setdefault(serial, {})[product.pk] = product.name
                seen_serials.setdefault(serial_key, row_number)
                seen_serial_rows.setdefault(serial, row_number)
            for value in imeis:
                seen_imeis.setdefault(value, row_number)
            data.update(
                # INV-INTAKE-GUARD-01: the line this row was checked against (the apply tells a changed catalogue
                # from a job previewed before the rule).
                checked_line=product.condition_line,
                serial_number=cleaned['serial_number'], imei=cleaned['imei'] or '',
                imei2=cleaned['imei2'] or '', condition=cleaned['condition'],
                cost=str(cleaned['cost']) if cleaned['cost'] is not None else '',
            )
            if 'battery_health' in cleaned:
                data['battery_health'] = cleaned['battery_health']
            if cleaned.get('cosmetic_grade') is not None:
                data['cosmetic_grade'] = cleaned['cosmetic_grade'].pk
                data['cosmetic_grade_label'] = cleaned['cosmetic_grade'].label
            if cleaned.get('sale_price') is not None:
                data['sale_price'] = str(cleaned['sale_price'])
            if cleaned.get('notes'):
                data['notes'] = cleaned['notes']
            if cleaned.get('public_notes'):
                data['public_notes'] = cleaned['public_notes']
            for name in (*_USED_COLUMNS, *INSPECTION_COLUMNS):
                if name in cleaned:
                    data[name] = cleaned[name]
        else:
            data.update(serial_number=fields['serial_number'][:64])

        # -- why it came in ---------------------------------------------------
        try:
            reason = stock_unit_services.clean_reason(fields['reason'] or default_reason)
            data['reason'] = reason
        except stock_unit_services.StockUnitError:
            errors.append('Indica el motivo o el documento de ingreso (en la columna o al subir el archivo).')

        if errors:
            stage(row_number, BulkImportRow.ERROR, key=fields['serial_number'], data=data,
                  errors=errors, warnings=warnings)
            continue
        stage(row_number, BulkImportRow.CREATE, key=cleaned['serial_number'] or cleaned['imei'] or '', data=data,
              warnings=warnings)
        unmarked += imei_unmarked            # only the rows that will be registered

    BulkImportRow.objects.bulk_create(staged, batch_size=500)
    simulation = simulate(company, [row.normalized_data for row in staged if row.action == BulkImportRow.CREATE],
                          entry_kind=entry_kind)
    review = {}
    if template_line == LINE_NEW:
        review['price_review'] = price_review(
            company, [row.normalized_data for row in staged if row.action == BulkImportRow.CREATE],
            # The JOB's branches (`mapping_snapshot.branch_ids`): whoever may read the job reaches all of them (`_Reach`),
            # so its summary never counts the stock of a branch a reader of the job does not operate.
            products=products, branch_ids=branch_ids)
    job.rows_total = len(staged)
    job.rows_create = counts['create']
    job.rows_skip = counts['skip']
    job.rows_error = counts['error']
    job.mapping_snapshot = {**job.mapping_snapshot, 'branch_ids': sorted(branch_ids)}
    # How many rows carried an IMEI under a product not marked as carrying one:
    # kept, said on each row, and counted here so the load's audit line can say it.
    job.summary = {'units': counts['create'], 'imei_on_unmarked_products': unmarked, 'simulation': simulation,
                   **review}
    job.save(update_fields=['rows_total', 'rows_create', 'rows_skip', 'rows_error',
                            'mapping_snapshot', 'summary'])
    return job


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

@transaction.atomic
def apply_units(*, job, actor, request=None, price_updates=None, without_commercial_terms=False):
    """
    Register every staged device. ALL OF THE FILE OR NONE OF IT.

    The preview is a photograph; the stock kept moving after it was taken. So
    nothing staged is trusted to still be true: each batch goes through
    `receive_units`, which checks every serial and IMEI again against what is
    in stock NOW. The first row that can no longer enter aborts the transaction
    and names its row, and the job stays previewed.

    `price_updates` (NEW-TEMPLATE-PRICE): the variant prices the person CONFIRMED, each a copy of a proposal of this
    job (`clean_price_updates`). Written in the same transaction as the devices: all of it or nothing.

    `without_commercial_terms` (IMPORT-TERMS-APPROVAL): only `True` registers the devices WITHOUT the file's own sale
    prices and warranties (unpriced, under the company's warranty policy) — the operational entry of somebody who may
    not set them. Otherwise a job that stages them is registered only by somebody holding `products.manage`, or under
    a still-valid explicit approval (`approve_terms`).

    Returns `(job, changed)`. A second apply of an applied job changes nothing (its proposals included).
    """
    job = BulkImportJob.objects.select_for_update().get(pk=job.pk)
    if job.status == BulkImportJob.APPLIED:
        return job, False
    if job.import_type != BulkImportJob.UNITS:
        raise UnitImportError('Este trabajo no es una carga de equipos.')
    if job.rows_error:
        raise UnitImportError(
            f'Hay {job.rows_error} fila(s) con error. Corrige el archivo y vuelve a subirlo.')
    # IMPORT-STALE-01 — the age is the only new check: every serial and IMEI is
    # re-validated below, under lock, by `receive_units`.
    from . import import_freshness

    import_freshness.refuse_if_expired(job, UnitImportError)

    rows = list(job.rows.filter(action=BulkImportRow.CREATE).order_by('row_number', 'pk'))
    if not rows:
        raise UnitImportError('El archivo no tiene equipos que registrar.')
    # COST-WRITE-AUTHORITY — asked again of whoever APPLIES: a job previewed with costs by somebody who
    # holds `costs.view` is not a way to write them for somebody who does not. Nothing is written.
    if not cost_services.user_may_view_costs(actor, job.company) and cost_services.staged_rows_carry_cost(
            rows, ('cost',)):
        raise UnitImportError(cost_services.COSTS_IN_JOB, code=cost_services.COSTS_FORBIDDEN)
    # IMPORT-WARRANTY-AUTHORITY — a device's warranty and its own sale price are the catalogue's (`products.manage`),
    # asked again of whoever APPLIES like the cost: a job staged by somebody who holds it is no way in for somebody
    # who does not. Refused whole (403 `prices_forbidden`), nothing written.
    # IMPORT-TERMS-APPROVAL — …unless an explicit approval still covers them (its digest, its author's authority), or
    # the person registers the devices WITHOUT them. A preview reused by somebody else is never an approval.
    may_set_terms = device_catalog.user_may_manage_products(actor, job.company)
    carrying = _staged_rows_carry_commercial_terms(rows)
    drop_terms = without_commercial_terms is True and bool(carrying)
    terms_authority = None
    if carrying and not drop_terms:
        if may_set_terms:
            terms_authority = 'applier'
        elif job.terms_approved_digest:
            code, message = _approval_problem(job, rows)
            if code:
                raise UnitImportError(message, code=code)
            terms_authority = 'approval'
        else:
            shown = ', '.join(str(n) for n in carrying[:10]) + (' …' if len(carrying) > 10 else '')
            raise UnitImportError(f'{COMMERCIAL_TERMS_IN_JOB} Filas con garantía o precio: {shown}.',
                                  code=PRICES_FORBIDDEN)
    commercial_terms = TERMS_DROPPED if drop_terms else TERMS_APPLIED if carrying else TERMS_NONE
    # Review of #434 — the reviewer is recorded whenever a valid approval covers these terms, whoever applies.
    # Nobody's approval is recorded for terms that were dropped (second review of #434).
    approved = not drop_terms and (terms_authority == 'approval' or bool(
        carrying and job.terms_approved_digest and _approval_problem(job, rows)[0] is None))
    # NEW-TEMPLATE-PRICE — asked of whoever APPLIES, before anything is written.
    price_updates = clean_price_updates(job, actor, price_updates)

    def data(row):
        return row.normalized_data or {}

    branches = {b.pk: b for b in Branch.objects.filter(
        company=job.company, is_active=True, pk__in={data(r).get('branch_id') for r in rows})}
    products = {p.pk: p for p in Product.objects.filter(
        company=job.company, pk__in={data(r).get('product_id') for r in rows})}
    # INV-LOAD-01 — the suppliers named by the file, still this company's and still active.
    suppliers = {s.pk: s for s in Supplier.objects.filter(
        company=job.company, is_active=True, pk__in={data(r).get('supplier_id') for r in rows} - {None})}

    # One reception per (branch, product, document): a Kardex line a person can
    # read. Sorted, so two uploads at once take their locks in the same order.
    groups: OrderedDict[tuple, list] = OrderedDict()
    for row in sorted(rows, key=lambda r: (_reception_key(data(r)), r.row_number)):
        values = data(row)
        if branches.get(values.get('branch_id')) is None or products.get(values.get('product_id')) is None or (
                values.get('supplier_id') and suppliers.get(values['supplier_id']) is None):
            raise UnitImportError(
                f'El catálogo o las sucursales cambiaron desde la previsualización (fila {row.row_number}). '
                f'Vuelve a subir el archivo.'
            )
        # INV-INTAKE-GUARD-01 — asked again: the variant's line may have changed since the preview, or the job was
        # previewed before the line rule existed (it has no `checked_line`): each is told as what it is.
        product = products[values['product_id']]
        problem = stock_unit_services.condition_line_problem(
            product, condition=values.get('condition') or StockUnit.Condition.NEW,
            graded=values.get('cosmetic_grade') not in (None, ''))
        if problem:
            if values.get('checked_line') in (None, product.condition_line):
                raise UnitImportError(
                    f'Las reglas de condición cambiaron desde la previsualización: vuelve a subir el archivo. '
                    f'No se cargó ningún equipo (fila {row.row_number}). {problem[1]}'
                )
            raise UnitImportError(
                f'No se cargó ningún equipo: el catálogo cambió desde la previsualización (fila {row.row_number}). '
                f'{problem[1]} Vuelve a subir el archivo.'
            )
        groups.setdefault(_reception_key(values), []).append(row)

    # INV-OPENING-01 — a job staged before the option has none: a purchase, as it was.
    opening = (job.options_snapshot or {}).get('entry_kind') == ENTRY_OPENING
    movement_type = StockMovement.INITIAL_STOCK if opening else StockMovement.PURCHASE_ENTRY
    # STOCK-EXISTING-01 — devices the shop already had: the purchase entry carries the mark.
    marks = ({'entry_kind': StockMovement.EXISTING_STOCK}
             if (job.options_snapshot or {}).get('entry_kind') == ENTRY_EXISTING else None)
    if opening:
        # INV-LOAD-01 review — every shelf of the file is locked BEFORE the check (rows created where missing), so a
        # sale, a hold or a write-off cannot commit between the check and the INITIAL_STOCK lines.
        from .receipt_services import lock_shelves

        shelves = sorted({(key[0], key[1]) for key in groups})
        lock_shelves((branches[branch_id], products[product_id]) for branch_id, product_id in shelves)
        for branch_id, product_id in shelves:
            problem = _opening_problem(branches[branch_id], products[product_id])
            if problem:
                raise UnitImportError(f'No se cargó ningún equipo: el estante cambió desde la previsualización. {problem}')

    registered, movements, unmarked = 0, 0, 0
    received_units = []
    for (branch_id, product_id, reason, supplier_id, received_on), members in groups.items():
        for start in range(0, len(members), stock_unit_services.MAX_BATCH):
            chunk = members[start:start + stock_unit_services.MAX_BATCH]
            try:
                created = stock_unit_services.receive_units(
                    branch=branches[branch_id], product=products[product_id],
                    units=[{
                        'serial_number': data(row).get('serial_number'), 'imei': data(row).get('imei'),
                        'imei2': data(row).get('imei2'), 'condition': data(row).get('condition'),
                        'cost': data(row).get('cost'),
                        # DC2 — absent keys in a job staged before them: nothing.
                        'battery_health': data(row).get('battery_health'),
                        'cosmetic_grade': data(row).get('cosmetic_grade'),
                        # IMPORT-TERMS-APPROVAL — the operational entry: no own price, the company's warranty.
                        'sale_price': None if drop_terms else data(row).get('sale_price'),
                        # INV-LOAD-01 — absent in a job staged before them: nothing, as before.
                        'notes': data(row).get('notes'), 'public_notes': data(row).get('public_notes'),
                        # USED-READY-01 — never an inspection or a publication: they enter pending, unpublished.
                        **{name: data(row)[name] for name in _USED_COLUMNS
                           if name in data(row) and not (drop_terms and name == 'warranty_days')},
                        # USED-INSPECTION-BULK-01 — the reading of THIS device; absent in a job staged before it.
                        **{name: data(row)[name] for name in INSPECTION_COLUMNS if name in data(row)},
                    } for row in chunk],
                    actor=actor, reason=existing_reason(reason) if marks else reason, movement_type=movement_type,
                    request=request, supplier=suppliers.get(supplier_id), received_on=received_on or None,
                    may_set_warranty=may_set_terms or terms_authority == 'approval',
                    metadata=marks,
                )
            except stock_unit_services.StockUnitError as exc:
                where = (
                    f'fila {chunk[exc.line - 1].row_number}' if exc.line and exc.line <= len(chunk)
                    else f'filas {chunk[0].row_number}–{chunk[-1].row_number}'
                )
                raise UnitImportError(
                    f'No se cargó ningún equipo: cambió algo desde la previsualización ({where}). {exc}'
                ) from None
            registered += len(created)
            received_units.extend(created)
            # Counted from what was STORED: «lleva IMEI» may have been switched since the preview.
            if not products[product_id].requires_imei:
                unmarked += sum(1 for unit in created if unit.imei)
            movements += 1

    # NEW-TEMPLATE-PRICE — AFTER the devices (DEC-LOCK-SCOPE-01 · NEW-TEMPLATE-PRICE in 05_): every movement above
    # locked its shelf and then wrote the product row (`inventory_services`, `inventory = F(...)`), like a sale does, so
    # each proposed variant (it has devices in this file) is already held here: shelf → product, never the reverse.
    price_changes = apply_price_updates(job, actor, price_updates, request=request)

    # LABEL-A — one batch per branch, only here: a second apply returned above, on the APPLIED state.
    label_failed = sum(batch is label_batches.FAILED
                       for batch in label_batches.create_for_import_job(job, received_units, actor=actor))

    # INV-LOAD-02 — which devices this load created (the batch annulment acts on exactly these, never on a guess) and
    # what each shelf it touched holds right after it (the «after» of the before/after report).
    after = shelves_now(job.company, {(key[0], key[1]) for key in groups})
    job.status = BulkImportJob.APPLIED
    job.applied_by = actor
    job.applied_at = timezone.now()
    job.summary = {**(job.summary or {}), 'applied': {
        'units': registered, 'movements': movements, 'imei_on_unmarked_products': unmarked,
        'unit_ids': sorted(unit.pk for unit in received_units),
        **({'price_updates': price_changes} if price_changes else {}),
        # IMPORT-TERMS-APPROVAL — what happened to the file's own prices and warranties.
        'commercial_terms': commercial_terms,
        'shelves': [{'branch_id': branch_id, 'product_id': product_id, **counts}
                    for (branch_id, product_id), counts in sorted(after.items())],
        # Only when something failed, so the answer of a repeated apply can say so too.
        **({'label_failed': label_failed} if label_failed else {})}}
    job.save(update_fields=['status', 'applied_by', 'applied_at', 'summary'])

    AdminAuditLog.log(
        actor=actor, action='stock_units_import_applied', target_type='bulk_import_job', target_id=job.pk,
        # How many and where. The identifiers are on the units themselves.
        metadata={'company_id': job.company_id, 'job_id': job.pk, 'units': registered,
                  'movements': movements, 'branch_ids': sorted({key[0] for key in groups}),
                  'file_sha256': job.file_sha256,
                  # IMEIs stored under a product not marked «lleva IMEI»: how many, never which.
                  'imei_on_unmarked_products': unmarked,
                  # NEW-TEMPLATE-PRICE — how many variant prices changed; each has its own `product_updated` line.
                  **({'price_updates': len(price_changes)} if price_changes else {}),
                  # IMPORT-TERMS-APPROVAL — who prepared, who approved the terms (a valid approval of them, whoever
                  # applied) and who registered; and what happened to the file's own prices and warranties.
                  'prepared_by_id': job.created_by_id,
                  'terms_approved_by_id': job.terms_approved_by_id if approved else None,
                  'terms_digest': job.terms_approved_digest[:12] if approved else None,
                  'executed_by_id': actor.pk,
                  'commercial_terms': commercial_terms, 'terms_authority': terms_authority,
                  **({'terms_rows_dropped': len(carrying)} if drop_terms else {})},
        request=request, company=job.company,
    )
    return job, True

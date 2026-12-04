"""
USED-DEVICES-FLOW — which used devices and photos carry, in a text the BUYER reads, an IMEI-like number or a part of
the device's own IMEI or serial (`unit_privacy`). For texts written before the rule existed.

    python manage.py check_unit_public_texts [--company <slug>] [--json]

READ-ONLY: it writes nothing and audits nothing. It prints ids and field names only — never the text itself, an IMEI
or a serial. Fields read: a device's «Detalles para el comprador» (`public_notes`), «Defectos» and «Accesorios»; a
photo's alternative text and defect note. Fixing them is a person's edit on the panel.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from store.models import Company, StockUnit, UnitPhoto
from store.unit_privacy import private_identifier_in

UNIT_FIELDS = ('public_notes', 'defects', 'accessories')
PHOTO_FIELDS = ('alt_text', 'defect_note')


class Command(BaseCommand):
    help = 'Lista (sólo ids) los seminuevos y fotos cuyos textos públicos llevan un IMEI o parte de su serie.'

    def add_arguments(self, parser):
        parser.add_argument('--company', help='Slug de la empresa (sin él, todas).')
        parser.add_argument('--json', action='store_true', help='Salida en JSON.')

    def handle(self, *args, **options):
        company = None
        if options.get('company'):
            company = Company.objects.filter(slug=options['company']).first()
            if company is None:
                raise CommandError(f'No existe la empresa «{options["company"]}».')
        units = StockUnit.objects.order_by('pk')
        photos = UnitPhoto.objects.select_related('unit').order_by('pk')
        if company is not None:
            units, photos = units.filter(company=company), photos.filter(company=company)
        unit_rows = []
        for unit in units.only('pk', 'serial_number', 'imei', 'imei2', *UNIT_FIELDS).iterator():
            own = (unit.serial_number, unit.imei, unit.imei2)
            fields = [name for name in UNIT_FIELDS if private_identifier_in(getattr(unit, name), identifiers=own)]
            if fields:
                unit_rows.append({'id': unit.pk, 'fields': fields})
        photo_rows = []
        for photo in photos.iterator():
            own = (photo.unit.serial_number, photo.unit.imei, photo.unit.imei2)
            fields = [name for name in PHOTO_FIELDS if private_identifier_in(getattr(photo, name), identifiers=own)]
            if fields:
                photo_rows.append({'id': photo.pk, 'unit_id': photo.unit_id, 'fields': fields})
        report = {'company': company.slug if company else None, 'units_count': len(unit_rows),
                  'photos_count': len(photo_rows), 'units': unit_rows, 'photos': photo_rows}
        if options['json']:
            self.stdout.write(json.dumps(report))
            return
        scope = company.slug if company else 'todas las empresas'
        self.stdout.write(f'{scope}: {len(unit_rows)} equipo(s) y {len(photo_rows)} foto(s) con un texto público que '
                          'lleva un IMEI o parte de su serie.')
        for row in unit_rows:
            self.stdout.write(f'  equipo {row["id"]}: {", ".join(row["fields"])}')
        for row in photo_rows:
            self.stdout.write(f'  foto {row["id"]} (equipo {row["unit_id"]}): {", ".join(row["fields"])}')

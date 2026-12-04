"""
CATALOG-VISUAL (docs/auditoria-catalogo-visual-2026-12.md) — the photo inventory of ONE company's device catalogue.

    python manage.py catalog_photo_inventory --company <slug> [--json]

READ-ONLY, a fixed number of queries whatever the size of the catalogue. Per model: its name and slug, whether it is
published, whether it came from the manufacturers' reference catalogue, its capacities, colours, SIMs and regions (from
its palette and its variants), its variants counted (new, used, active, published, with stock), where its cover lives
(none, an upload of the shop, or an external host — only the host) and, per finish (model × colour, the colour
dimension of `finish_media.colour_attribute_ids`, D-PRC-8), how many photos it has, how many the shop shows (licence
verified, owner 2026-11-23), how many wait for the check, their provenance counted by source kind and by which
provenance fields are filled — never the text of a licence, an attribution, a source address, a picture's address or
a person — and its status: `ok` (the shop shows a photo), `demo_only` (only demo resources on the shop),
`pending_verification` (photos nobody verified yet: the shop shows «Imagen pendiente») or `missing` (none).

`report_finish_coverage` answers «which finishes are covered» for the whole catalogue; this report adds the model's
options, variants and publication around them, so the owner sees what to photograph and what to verify.
"""
from __future__ import annotations

import re

from urllib.parse import urlsplit

from .finish_media import colour_attribute_ids
from .models import (
    BranchStock, ModelFinishImage, ModelOption, Product, ProductModel, ProductVariantOption, StorefrontImage,
    VariantAttribute,
)

#: The provenance a finish photo carries (on its `StorefrontImage`). Reported as presence counts, never as text.
PROVENANCE_FIELDS = ('source_kind', 'license', 'attribution', 'source_url', 'license_verified_at')
SOURCE_KINDS = (
    StorefrontImage.SOURCE_OWN_PHOTO, StorefrontImage.SOURCE_SUPPLIER_AUTHORIZED, StorefrontImage.SOURCE_LICENSED_STOCK,
    StorefrontImage.SOURCE_DEMO, StorefrontImage.SOURCE_UNKNOWN,
)
_ROLE_KEYS = {
    VariantAttribute.ROLE_CAPACITY: 'capacities', VariantAttribute.ROLE_SIM: 'sims',
    VariantAttribute.ROLE_REGION: 'regions',
}


#: What the shop itself serves (review of #489): an address that STARTS with the shop's own image path. The same
#: path under another host (`https://elsewhere/api/storefront/images/<id>`) is that host's picture, never ours. The
#: SQL script uses the same pattern.
_SHOP_ADDRESS = re.compile(r'^/api/storefront/images/([0-9a-f]{32})(?:/|$|[?#])')
#: The ASCII whitespace `urlsplit` drops at both ends; the SQL trims exactly these characters. (Whitespace INSIDE an
#: address is not normalised on either side: the panel strips what it saves.)
_TRIM = ' \t\n\r\f\v'


def shop_public_id(address) -> str | None:
    """The public id of an address the shop itself serves, or None (anchored, unlike the sweep's `managed_public_id`)."""
    match = _SHOP_ADDRESS.match(str(address or '').strip(_TRIM))
    return match.group(1) if match else None


def _cover(address: str) -> dict:
    """Where the cover lives: nothing, an upload of the shop, or an external host (its name only, never the path)."""
    address = str(address or '').strip(_TRIM)
    if not address:
        return {'kind': 'none', 'host': ''}
    if shop_public_id(address):
        return {'kind': 'managed', 'host': ''}
    try:
        host = (urlsplit(address).hostname or '').lower()
    except ValueError:
        host = ''
    return {'kind': 'external' if host else 'other', 'host': host}


def _labels(options: dict[int, tuple[str, int]]) -> list[str]:
    # lower(), then the label itself: what the SQL's `ORDER BY sort_order, lower(label), label` (code-point order) does.
    return [label for label, _sort in sorted(options.values(), key=lambda item: (item[1], item[0].lower(), item[0]))]


def inventory(company) -> dict:
    dimension = colour_attribute_ids(company.pk)
    models = list(ProductModel.objects.filter(company=company)
                  .values_list('pk', 'name', 'slug', 'is_published_online', 'is_active', 'reference_key', 'image_url')
                  .order_by('name', 'pk'))
    # model id -> role key -> option id -> (label, sort order); colours kept apart, with where they come from.
    options: dict[int, dict[str, dict[int, tuple[str, int]]]] = {pk: {} for pk, *_rest in models}
    palette_colours: dict[int, set[int]] = {}
    labels: dict[int, tuple[str, int]] = {}

    def note(model_id, option_id, label, sort, attribute_id, role):
        labels[option_id] = (label, sort)
        if attribute_id in dimension:
            key = 'colours'
        else:
            key = _ROLE_KEYS.get(role)
            if key is None:
                return
        options.setdefault(model_id, {}).setdefault(key, {})[option_id] = (label, sort)

    for model_id, option_id, label, sort, attribute_id, role in ModelOption.objects.filter(company=company).values_list(
            'model_id', 'option_id', 'option__label', 'option__sort_order', 'option__attribute_id',
            'option__attribute__role'):
        note(model_id, option_id, label, sort, attribute_id, role)
        if attribute_id in dimension:
            palette_colours.setdefault(model_id, set()).add(option_id)

    products = {pk: (model_id, line, active, published) for pk, model_id, line, active, published in
                Product.objects.filter(company=company, product_model__isnull=False).values_list(
                    'pk', 'product_model_id', 'condition_line', 'is_active', 'is_published_online')}
    #: product id -> its colour option (the colour dimension).
    colour_of: dict[int, int] = {}
    for product_id, model_id, option_id, label, sort, attribute_id, role in ProductVariantOption.objects.filter(
            company=company, product__product_model__isnull=False).values_list(
            'product_id', 'product__product_model_id', 'option_id', 'option__label', 'option__sort_order',
            'attribute_id', 'attribute__role'):
        if not products.get(product_id, (None, None, False))[2]:
            continue        # an inactive variant does not offer its options
        note(model_id, option_id, label, sort, attribute_id, role)
        if attribute_id in dimension:
            colour_of[product_id] = option_id
    stocked = set(BranchStock.objects.filter(product__company=company, product__product_model__isnull=False,
                                             quantity__gt=0).values_list('product_id', flat=True).distinct())

    images = list(ModelFinishImage.objects.filter(company=company).values_list(
        'model_id', 'color_option_id', 'color_option__label', 'color_option__sort_order', 'image_url', 'is_primary',
        'view'))
    ids = {shop_public_id(url) for *_rest, url, _primary, _view in images} - {None}
    stored = ({row[0]: row[1:] for row in StorefrontImage.objects.filter(company=company, public_id__in=ids).values_list(
        'public_id', 'source_kind', 'license', 'attribution', 'source_url', 'license_verified_at')} if ids else {})
    pictures: dict[tuple[int, int], list] = {}
    for model_id, option_id, label, sort, url, primary, view in images:
        labels.setdefault(option_id, (label, sort))
        pictures.setdefault((model_id, option_id), []).append((stored.get(shop_public_id(url)), primary, view))

    rows = []
    summary = {'models': 0, 'published_models': 0, 'finishes': 0, 'finishes_with_public_photo': 0,
               'finishes_missing_public_photo': 0, 'photos': 0, 'photos_unverified': 0, 'covers_external': 0}
    for model_id, name, slug, published, active, reference_key, cover in models:
        own = [pk for pk, (owner, *_rest) in products.items() if owner == model_id]
        new = [pk for pk in own if products[pk][1] == Product.CONDITION_NEW]
        colours = set(options.get(model_id, {}).get('colours', {})) | {
            option_id for (owner, option_id) in pictures if owner == model_id}
        finishes = []
        for option_id in sorted(colours, key=lambda pk: (labels[pk][1], labels[pk][0].lower(), labels[pk][0], pk)):
            found = pictures.get((model_id, option_id), [])
            by_source = dict.fromkeys(SOURCE_KINDS, 0)
            public = demo_public = with_license = with_attribution = with_source_url = 0
            for file, _primary, _view in found:
                kind, license_text, attribution, source_url, verified_at = (
                    file if file is not None else (StorefrontImage.SOURCE_UNKNOWN, '', '', '', None))
                by_source[kind if kind in by_source else StorefrontImage.SOURCE_UNKNOWN] += 1
                with_license += bool(license_text)
                with_attribution += bool(attribution)
                with_source_url += bool(source_url)
                if file is not None and verified_at is not None:
                    public += 1
                    demo_public += kind == StorefrontImage.SOURCE_DEMO
            status = ('missing' if not found else 'pending_verification' if not public
                      else 'demo_only' if demo_public == public else 'ok')
            finishes.append({
                'colour': labels[option_id][0],
                'option_id': option_id,
                'in_palette': option_id in palette_colours.get(model_id, set()),
                # NEW and active variants of this colour (`colour_of` holds active variants only); used devices
                # show their own photos, never the finish's.
                'new_variants': sum(1 for pk in new if colour_of.get(pk) == option_id),
                'published_new_variants': sum(1 for pk in new if colour_of.get(pk) == option_id
                                              and products[pk][2] and products[pk][3]),
                'photos': len(found),
                'public_photos': public,
                'unverified': len(found) - public,
                'by_source': by_source,
                'with_license_text': with_license,
                'with_attribution': with_attribution,
                'with_source_url': with_source_url,
                'has_primary': any(primary for _file, primary, _view in found),
                'views': sorted({view for _file, _primary, view in found if view}),
                'status': status,
            })
        cover_place = _cover(cover)
        rows.append({
            'model_id': model_id,
            'name': name,
            'slug': slug,
            'published': bool(published and active),
            'from_reference': bool(reference_key),
            'capacities': _labels(options.get(model_id, {}).get('capacities', {})),
            'colours': _labels(options.get(model_id, {}).get('colours', {})),
            'sims': _labels(options.get(model_id, {}).get('sims', {})),
            'regions': _labels(options.get(model_id, {}).get('regions', {})),
            'variants': {
                'total': len(own), 'new': len(new), 'used': len(own) - len(new),
                'active': sum(1 for pk in own if products[pk][2]),
                'published': sum(1 for pk in own if products[pk][2] and products[pk][3]),
                'with_stock': sum(1 for pk in own if pk in stocked),
            },
            'cover': cover_place,
            'finishes': finishes,
            'missing_colours': [row['colour'] for row in finishes if row['status'] != 'ok'],
        })
        summary['models'] += 1
        summary['published_models'] += bool(published and active)
        summary['finishes'] += len(finishes)
        summary['finishes_with_public_photo'] += sum(1 for row in finishes if row['public_photos'])
        summary['finishes_missing_public_photo'] += sum(1 for row in finishes if not row['public_photos'])
        summary['photos'] += sum(row['photos'] for row in finishes)
        summary['photos_unverified'] += sum(row['unverified'] for row in finishes)
        summary['covers_external'] += cover_place['kind'] == 'external'
    return {
        'company': company.slug,
        'read_only': True,
        'provenance_fields': list(PROVENANCE_FIELDS),
        'summary': summary,
        'models': rows,
    }


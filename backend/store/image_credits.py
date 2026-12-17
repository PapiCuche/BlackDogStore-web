"""
R25 · IMAGE-CREDITS-01 (D-PRC-9) — the visible credit of a picture whose licence requires attribution.

WHAT IT IS. A picture licensed CC BY or CC BY-SA may be shown only with its author, its licence (with a link) and,
for BY-SA, a note that the adaptation is shared under the same licence. Provenance lives on the `StorefrontImage`
(`finish_media`, D-PRC-2): `license` (free text typed by staff), `attribution` (the author, as staff wrote it) and
`source_url` (the page the picture came from, already validated as http/https).

A STRICT ALLOWLIST. The licence text is recognised only when it says CC BY or CC BY-SA, version 2.0, 2.5, 3.0 or 4.0
(case, spaces, hyphens and the Spanish or English long names tolerated; the deed address may follow, but then it must
be the same licence's on creativecommons.org). The deed address the shop links to is BUILT from the allowlist, never
copied from what staff typed. Anything else gives no credit: CC0, an own photo, a supplier's authorisation, Unsplash.
NC (non-commercial) and ND (no derivatives) forms are NOT in the allowlist: a shop is commercial use and its pictures
are adapted (background removed, re-encoded), so they cannot be used at all (`verification_refusal`).

ONLY WHAT THE SHOP ALREADY SHOWS. A credit is built only for a file whose licence a person verified. Nothing here
verifies, publishes or edits a licence. And a file of the Creative Commons attribution family that cannot be credited
(no author, no source, NC/ND or an unrecognised form) is never on the shop (`blocks_shop`), even if somebody verified
it before this guard existed.
"""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple
from urllib.parse import urlsplit

#: The versions of CC BY and CC BY-SA the shop knows how to credit.
VERSIONS = ('2.0', '2.5', '3.0', '4.0')

_BY = r'(?:by|attribution|atribucion|reconocimiento)'
_SA = r'(?:sa|share ?alike|compartir ?igual)'
_NAME = re.compile(
    rf'^(?:cc|creative commons) {_BY}(?: ({_SA}))? v?({"|".join(re.escape(v) for v in VERSIONS)})'
    r'(?: (?:international|internacional|unported|generic|generica))?$'
)
#: The deed address that may follow the name, in parentheses or not: only creativecommons.org, only this licence.
_DEED_PATH = re.compile(r'^/licenses/(by|by-sa)/(\d\.\d)/(?:(?:deed|legalcode)(?:\.[a-z]{2}(?:[-_][a-z]{2,4})?)?)?$')
_TRAILING_URL = re.compile(r'^(.*?)\s*(?:\((\S+)\)|(\S+://\S*))\s*$', re.S)

_FAMILY = re.compile(r'\bcc[\s_-]*(?:by|attribution|atribucion|reconocimiento)\b|\bcreative\s*commons\b|'
                     r'creativecommons\.org|\bcc\b')
_NO_ATTRIBUTION = re.compile(r'\bcc0\b|\bcc[\s_-]*zero\b|creative\s*commons\s*zero|publicdomain|public\s*domain|'
                             r'dominio\s*publico')
_RESTRICTED = re.compile(r'\bnc\b|\bnd\b|non[\s_-]*commercial|no[\s_-]*comercial|no[\s_-]*deriv|sin[\s_-]*deriv|'
                         r'sinobraderivada|noderiv')


class Licence(NamedTuple):
    name: str          # «CC BY-SA 4.0»
    url: str           # https://creativecommons.org/licenses/by-sa/4.0/
    share_alike: bool


def _plain(text) -> str:
    """Lower case, without accents, spaces collapsed."""
    decomposed = unicodedata.normalize('NFKD', str(text or ''))
    return ' '.join(''.join(c for c in decomposed if not unicodedata.combining(c)).lower().split())


def recognise(license_text) -> Licence | None:
    """The licence of the allowlist `license_text` names, or None (see the module's docstring)."""
    text = str(license_text or '').strip()
    found = _TRAILING_URL.match(text)
    head, deed = (found.group(1), found.group(2) or found.group(3)) if found else (text, None)
    words = re.sub(r'[\s_-]+', ' ', _plain(head)).strip()
    match = _NAME.match(words)
    if not match:
        return None
    share_alike, version = bool(match.group(1)), match.group(2)
    slug = 'by-sa' if share_alike else 'by'
    if deed is not None:
        try:
            parts = urlsplit(deed)
        except ValueError:
            return None
        deed_path = _DEED_PATH.match(parts.path or '')
        if (parts.scheme.lower() not in ('http', 'https') or parts.netloc.lower() not in (
                'creativecommons.org', 'www.creativecommons.org') or parts.query or parts.fragment
                or deed_path is None or deed_path.groups() != (slug, version)):
            return None
    return Licence(name=f'CC {slug.upper()} {version}', url=f'https://creativecommons.org/licenses/{slug}/{version}/',
                   share_alike=share_alike)


def is_creative_commons_attribution(license_text) -> bool:
    """
    Whether `license_text` speaks of a Creative Commons licence that requires attribution — recognised or not (CC BY*,
    NC/ND forms, other versions, a bare «Creative Commons»). CC0 and public-domain marks are not.
    """
    if recognise(license_text) is not None:
        return True
    text = _plain(license_text)
    return bool(text) and bool(_FAMILY.search(text)) and not _NO_ATTRIBUTION.search(text)


def is_restricted(license_text) -> bool:
    """A Creative Commons attribution licence with NC (non-commercial) or ND (no derivatives)."""
    return is_creative_commons_attribution(license_text) and bool(
        _RESTRICTED.search(re.sub(r'[-_/]+', ' ', _plain(license_text))))


def _web_address(value) -> str | None:
    address = str(value or '').strip()
    if not address:
        return None
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    return address if parts.scheme.lower() in ('http', 'https') and parts.netloc else None


def blocks_shop(license_text, attribution, source_url) -> bool:
    """
    A Creative Commons attribution file the shop cannot credit — not recognised (NC/ND, another version, an odd form),
    or without its author or its source: it is never on the shop, verified or not.
    """
    if not is_creative_commons_attribution(license_text):
        return False
    return (recognise(license_text) is None or not str(attribution or '').strip()
            or _web_address(source_url) is None)


def verification_refusal(license_text, attribution, source_url) -> tuple[str, str, str] | None:
    """
    Why a person may not verify this licence yet — `(field, code, message)` — or None. Only Creative Commons
    attribution licences are concerned; every other licence verifies as before.
    """
    if not is_creative_commons_attribution(license_text):
        return None
    if is_restricted(license_text):
        return ('license', 'license_restricted',
                'Esta licencia Creative Commons no permite el uso comercial (NC) o las adaptaciones (ND) que hace la '
                'tienda: no se puede verificar. Usa otra imagen.')
    if recognise(license_text) is None:
        return ('license', 'license_unrecognised',
                'Escribe la licencia Creative Commons como «CC BY 4.0» o «CC BY-SA 4.0» (versiones 2.0, 2.5, 3.0 '
                'o 4.0) para que la tienda pueda mostrar su crédito.')
    if not str(attribution or '').strip():
        return ('attribution', 'credit_required',
                'Las licencias CC BY y CC BY-SA exigen el crédito: escribe el autor en «Atribución» antes de '
                'verificarla.')
    if _web_address(source_url) is None:
        return ('source_url', 'credit_required',
                'Las licencias CC BY y CC BY-SA exigen el crédito: escribe la dirección de origen (la página de la '
                'foto) antes de verificarla.')
    return None


def credit_of(stored) -> dict | None:
    """
    The public credit of a `StorefrontImage`, or None: only for a file whose licence a person verified and whose
    licence is a recognised CC BY / CC BY-SA. The author text is the attribution as staff wrote it (trimmed); the
    licence address comes from the allowlist; the source address only when it is a web page.
    """
    if stored is None or stored.license_verified_at is None:
        return None
    return credit_from(stored.license, stored.attribution, stored.source_url)


def credit_from(license_text, attribution, source_url) -> dict | None:
    licence = recognise(license_text)
    if licence is None:
        return None
    return {
        'author_text': str(attribution or '').strip(),
        'license_name': licence.name,
        'license_url': licence.url,
        'source_url': _web_address(source_url),
        'share_alike': licence.share_alike,
    }


def public_credits(company) -> list[dict]:
    """
    Every credited picture the shop of `company` shows, for the public page «Créditos de imágenes»: the pictures of its
    published models' NEW variants (the shop's rule, `device_catalog.variant_galleries`: own, finish or cover) and the
    covers of its published models (`device_catalog.public_cover_files`). Only those with a credit; each address once
    per model. `company` is the storefront's, resolved by the caller from the request — never from the client.

    Not here: used devices (their photos are the shop's own) and products without a model (their pictures are not
    licence-gated; out of scope of IMAGE-CREDITS-01).
    """
    from . import device_catalog
    from .finish_media import colour_attribute_ids
    from .models import Product, ProductModel, ProductVariantOption
    from .tenancy import company_storefront_products

    if company is None:
        return []
    models = list(ProductModel.objects.filter(company=company, is_published_online=True, is_active=True)
                  .order_by('sort_order', 'name', 'pk'))
    if not models:
        return []
    products = list(company_storefront_products(company).filter(
        product_model__in=models, condition_line=Product.CONDITION_NEW).order_by('pk'))
    galleries = device_catalog.variant_galleries(products)
    colour_of: dict[int, str] = {}
    dimension = colour_attribute_ids(company.pk)
    if dimension and products:
        for product_id, label in (ProductVariantOption.objects.filter(
                product_id__in=[p.pk for p in products], attribute_id__in=dimension)
                .order_by('product_id', 'pk').values_list('product_id', 'option__label')):
            colour_of.setdefault(product_id, label)
    covers = device_catalog.public_cover_files(models)

    found: dict[int, dict[str, dict]] = {model.pk: {} for model in models}
    for model in models:
        address, _demo, credit = covers[model.pk]
        if credit:
            found[model.pk][address] = {'colour': '', 'url': address, 'credit': credit}
    for product in products:
        for picture in galleries.get(product.pk, {}).get('gallery', ()):
            credit = picture.get('credit')
            if credit and picture['url'] not in found[product.product_model_id]:
                found[product.product_model_id][picture['url']] = {
                    'colour': colour_of.get(product.pk, ''), 'url': picture['url'], 'credit': credit}
    return [
        {'model_name': model.name, 'model_slug': model.slug, **entry}
        for model in models
        for entry in sorted(found[model.pk].values(), key=lambda entry: (entry['colour'], entry['url']))
    ]

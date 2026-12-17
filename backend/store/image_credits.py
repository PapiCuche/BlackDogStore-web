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

from django.db.models import Q

#: The versions of CC BY and CC BY-SA the shop knows how to credit.
VERSIONS = ('2.0', '2.5', '3.0', '4.0')

_BY = r'(?:by|attribution|atribucion|reconocimiento)'
_SA = r'(?:sa|share ?alike|compartir ?igual)'
_NAME = re.compile(
    # Review of #553: the «CC» / «Creative Commons» prefix is optional («BY-SA 4.0», «Attribution 4.0 International»).
    rf'^(?:(?:cc|creative commons) )?{_BY}(?: ({_SA}))? v?({"|".join(re.escape(v) for v in VERSIONS)})'
    r'(?: (?:international|internacional|unported|generic|generica))?$'
)
#: The deed address that may follow the name, in parentheses or not: only creativecommons.org, only this licence.
_DEED_PATH = re.compile(r'^/licenses/(by|by-sa)/(\d\.\d)/(?:(?:deed|legalcode)(?:\.[a-z]{2}(?:[-_][a-z]{2,4})?)?)?$')
_TRAILING_URL = re.compile(r'^(.*?)\s*(?:\((\S+)\)|(\S+://\S*))\s*$', re.S)

_MODIFIER = (r'(?:share ?alike|non ?commercial|no ?derivs?|no ?derivatives|compartir ?igual|no ?comercial|'
             r'sin ?obra ?derivada|sa|nc|nd)')
#: The Creative Commons ATTRIBUTION family, read FAIL-SAFE on `_words` (reviews of #553). A STRONG signal names
#: attribution explicitly: «CC BY…», a creativecommons.org/licenses/by… address, a bare «BY(-SA|-NC|-ND) <x.y>» anywhere
#: (the x.y version is what tells it from «by 2/2026»), or a long name («Attribution», «Atribución», «Reconocimiento») IMMEDIATELY
#: followed by a version or a ShareAlike / NonCommercial / NoDerivatives word. Free text in between («reconocimiento
#: de marca … 2.0», «atribución: no exigida 2.0») and «by» before a date or a count («by 2/2026», «by 3 años») are not.
_STRONG = re.compile(
    r'\bcc ?(?:by|attribution|atribucion|reconocimiento)\b|creativecommons\.org licenses by\b|'
    rf'\bby(?: (?:sa|nc|nd))* v?\d\.\d\b|'
    rf'\b(?:attribution|atribucion|reconocimiento) (?:{_MODIFIER}\b|v?\d\.\d\b)')
#: A WEAK signal only says «Creative Commons»; the CC0 / public-domain veto applies to it alone, never to a strong one
#: («Public domain / CC BY-SA 4.0» is still the attribution family).
_WEAK = re.compile(r'\bcreative ?commons\b|creativecommons\.org')
_NO_ATTRIBUTION = re.compile(r'\bcc0\b|\bcc ?zero\b|creative ?commons ?zero|publicdomain|public ?domain|'
                             r'dominio ?publico')
_RESTRICTED = re.compile(r'\bnc\b|\bnd\b|non ?commercial|no ?comercial|no ?deriv|sin ?deriv|sin ?obra ?derivada|'
                         r'noderiv')
#: Typographic dashes (U+2010…U+2015) and the minus sign (U+2212), read as a hyphen.
_DASHES = {code: '-' for code in (*range(0x2010, 0x2016), 0x2212)}


class Licence(NamedTuple):
    name: str          # «CC BY-SA 4.0»
    url: str           # https://creativecommons.org/licenses/by-sa/4.0/
    share_alike: bool


def _plain(text) -> str:
    """Lower case, without accents, typographic dashes as «-», spaces collapsed."""
    decomposed = unicodedata.normalize('NFKD', str(text or '')).translate(_DASHES)
    return ' '.join(''.join(c for c in decomposed if not unicodedata.combining(c)).lower().split())


def _words(text) -> str:
    """`_plain`, with hyphens, underscores and slashes as spaces: «cc by sa 4.0», «creativecommons.org licenses by»."""
    return re.sub(r'[\s_/-]+', ' ', _plain(text)).strip()


def recognise(license_text) -> Licence | None:
    """The licence of the allowlist `license_text` names, or None (see the module's docstring)."""
    text = str(license_text or '').strip().translate(_DASHES)
    found = _TRAILING_URL.match(text)
    head, deed = (found.group(1), found.group(2) or found.group(3)) if found else (text, None)
    match = _NAME.match(_words(head))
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
    text = _words(license_text)
    if not text:
        return False
    return bool(_STRONG.search(text)) or (bool(_WEAK.search(text)) and not _NO_ATTRIBUTION.search(text))


def is_restricted(license_text) -> bool:
    """A Creative Commons attribution licence with NC (non-commercial) or ND (no derivatives)."""
    return is_creative_commons_attribution(license_text) and bool(_RESTRICTED.search(_words(license_text)))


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


def credit_from(license_text, attribution, source_url) -> dict | None:
    """
    The public credit of a file's provenance, or None when its licence is not a recognised CC BY / CC BY-SA. Callers
    ask only for a file the shop shows (`finish_media.shop_files`: licence verified, `blocks_shop` false). The author
    text is the attribution as staff wrote it (trimmed); the licence address comes from the allowlist; the source
    address only when it is a web page.
    """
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
    Every credited picture the shop of `company` serves, for the public page «Créditos de imágenes». Review of #553:
    the set is what the shop actually serves, whatever the state of the model —

      * the NEW device variants the storefront sells (`tenancy.company_storefront_products`, the source of
        `/api/products/`, of the cards and of the model pages), with the shop's picture rule
        (`device_catalog.variant_galleries`: own, finish or cover);
      * the covers of the published, active models (the model list and the model page).

    Only pictures with a credit; each address once per model. A row links to its model page (`model_slug`) only when
    the model is published and active; otherwise `model_slug` is None and the row is named by the variant, whose name
    the shop already shows (the model's own name is not public then). `company` is the storefront's, resolved by the
    caller from the request — never from the client. A fixed number of queries whatever the size of the catalogue.

    Not here: used devices (their photos are the shop's own) and products without a model (their pictures are not
    licence-gated; out of scope of IMAGE-CREDITS-01).
    """
    from . import device_catalog
    from .finish_media import colour_attribute_ids
    from .models import Product, ProductModel, ProductVariantOption
    from .tenancy import company_storefront_products

    if company is None:
        return []
    products = list(company_storefront_products(company).filter(
        product_model__isnull=False, condition_line=Product.CONDITION_NEW).order_by('pk'))
    models = {model.pk: model for model in ProductModel.objects.filter(company=company).filter(
        Q(pk__in={product.product_model_id for product in products}) | Q(is_published_online=True, is_active=True))}
    if not models:
        return []
    public_models = {pk for pk, model in models.items() if model.is_published_online and model.is_active}
    galleries = device_catalog.variant_galleries(products)
    colour_of: dict[int, str] = {}
    dimension = colour_attribute_ids(company.pk)
    if dimension and products:
        for product_id, label in (ProductVariantOption.objects.filter(
                product_id__in=[p.pk for p in products], attribute_id__in=dimension)
                .order_by('product_id', 'pk').values_list('product_id', 'option__label')):
            colour_of.setdefault(product_id, label)

    #: (model id, address) -> the row, in the order found.
    found: dict[tuple[int, str], dict] = {}
    covers = device_catalog.public_cover_files([models[pk] for pk in sorted(public_models)])
    for model_id, (address, _demo, credit) in covers.items():
        if credit:
            found[(model_id, address)] = {'name': models[model_id].name, 'colour': '', 'url': address,
                                          'credit': credit}
    for product in products:
        for picture in galleries.get(product.pk, {}).get('gallery', ()):
            key = (product.product_model_id, picture['url'])
            if picture.get('credit') and key not in found:
                model = models[product.product_model_id]
                found[key] = {'name': model.name if model.pk in public_models else product.name,
                              'colour': colour_of.get(product.pk, ''), 'url': picture['url'],
                              'credit': picture['credit']}

    def order(item):
        (model_id, _address), row = item
        model = models[model_id]
        return (model.sort_order, row['name'].casefold(), model_id, row['colour'].casefold(), row['url'])

    return [
        {'model_name': row['name'], 'model_slug': models[model_id].slug if model_id in public_models else None,
         'colour': row['colour'], 'url': row['url'], 'credit': row['credit']}
        for (model_id, _address), row in sorted(found.items(), key=order)
    ]

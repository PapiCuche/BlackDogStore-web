"""
USED-DEVICES-FLOW — what the shop writes for the BUYER about one device never carries its full identity.

The public card of a used device shows only the last four digits of its IMEI (`device_catalog.mask_imei`) and never
its serial. The texts staff type for the buyer — a photo's alternative text and defect note, «Detalles para el
comprador», «Defectos», «Accesorios» — would undo that if they carried the number itself. So each of them is refused
when it holds:

    a full IMEI or MEID   any run of 14 or more digits, also written with spaces, dots, dashes or slashes between
                          them («35 693803 564380 9»). No ordinary sentence about a phone needs one;
    the device's serial   its own serial (or IMEI) as stored, ignoring case and separators, when it is long enough
                          (`MIN_IDENTIFIER`) not to be an ordinary word.

The pixels of a photo are not read here: whether a photo shows the IMEI (the «Información» screen, the SIM tray, the
box's label) is what the inspector checks before confirming it (`UnitPhotoManager`).
"""
from __future__ import annotations

import re

#: The refusal's code, on every door that writes a buyer's text.
PRIVATE_IDENTIFIER = 'private_identifier'
#: Shorter stored identifiers are not searched: they could be an ordinary word.
MIN_IDENTIFIER = 8
_LONG_NUMBER = re.compile(r'(?<!\d)\d(?:[ .\-/]?\d){13,}(?!\d)', re.ASCII)
_SEPARATORS = re.compile(r'[\s.\-/:_]+')


def _folded(value) -> str:
    return _SEPARATORS.sub('', str(value or '')).upper()


def private_identifier_in(text, *, identifiers=()) -> bool:
    """True when `text` carries a full IMEI/MEID-like number or one of `identifiers` (the device's own)."""
    if not text:
        return False
    text = str(text)
    if _LONG_NUMBER.search(text):
        return True
    folded = _folded(text)
    return any(len(own) >= MIN_IDENTIFIER and own in folded for own in map(_folded, identifiers) if own)


def message(label: str) -> str:
    return (f'{label} lo lee el comprador: no escribas el IMEI ni el número de serie completos (la tienda sólo '
            'muestra los últimos 4 dígitos del IMEI).')

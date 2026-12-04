"""
USED-DEVICES-FLOW — what the shop writes for the BUYER about one device never carries its identity.

The public card of a used device shows only the last four digits of its IMEI (`device_catalog.mask_imei`) and never
its serial. The texts staff type for the buyer — a photo's alternative text and defect note, «Detalles para el
comprador», «Defectos», «Accesorios» — would undo that if they carried the number. So each is refused when it holds
(`private_identifier_reason`):

    long_number      a number shaped like an IMEI / MEID / IMEISV of ANY device:
                       · 14–16 digits written together («356938035643809»; also «S/ 12345678901234»: no price of a
                         phone has 14 digits, so it is refused too);
                       · or 2–4 groups of digits joined by at most two separators from ` . , - / _ : |` (spaces of
                         any kind, line breaks) that add up to 14–16 digits, when one group has 6+ digits
                         («35-209900-176148-1», «35 693803 564380 9») or the 15 digits pass the Luhn check
                         («3569 3803 5643 809»). Lists of small numbers — prices, capacities, dates, phones — have
                         short groups or more than four of them, and pass.
    own_identifier   a PART of this device's own identity: 7+ digits in a row of its IMEI or second IMEI, or 6+
                     characters in a row of its serial with at least one digit — after removing every character that
                     is not a letter or a digit («F2LX-K0AB», «3569380 35643809»).

DEFAULT THRESHOLDS (7 digits of the IMEI, 6 characters of the serial): the owner decides the final ones.

Before any check the text is normalised: NFKC (full-width digits become digits, a non-breaking space a space) and
invisible format characters (zero-width spaces and joiners, Unicode category Cf) removed.

The pixels of a photo are not read here: whether a photo shows the IMEI (the «Información» screen, the SIM tray, the
box's label) is what the inspector checks before confirming it (`UnitPhotoManager`).
"""
from __future__ import annotations

import re
import unicodedata

#: The refusal's code, on every door that writes a buyer's text.
PRIVATE_IDENTIFIER = 'private_identifier'
LONG_NUMBER = 'long_number'
OWN_IDENTIFIER = 'own_identifier'
#: Default thresholds (the owner decides the final ones).
OWN_IMEI_DIGITS = 7
OWN_SERIAL_CHARS = 6
_MIN_DIGITS, _MAX_DIGITS = 14, 16
_MAX_GROUPS = 4
#: A run of digits, its groups joined by at most two separator characters.
_RUN = re.compile(r'\d+(?:[\s.,\-/_:|]{1,2}\d+)*', re.ASCII)
_DIGITS = re.compile(r'\d+', re.ASCII)
_NOT_ALNUM = re.compile(r'[^0-9A-Z]+')


def normalise(text) -> str:
    """NFKC, without invisible format characters (Cf)."""
    folded = unicodedata.normalize('NFKC', str(text or ''))
    return ''.join(ch for ch in folded if unicodedata.category(ch) != 'Cf')


def _alnum(text) -> str:
    return _NOT_ALNUM.sub('', normalise(text).upper())


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        digit = int(char)
        if index % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _long_number(text: str) -> bool:
    for run in _RUN.finditer(text):
        groups = _DIGITS.findall(run.group())
        if any(_MIN_DIGITS <= len(group) <= _MAX_DIGITS for group in groups):
            return True
        for start in range(len(groups)):
            for end in range(start + 2, min(start + _MAX_GROUPS, len(groups)) + 1):
                window = groups[start:end]
                digits = ''.join(window)
                if not _MIN_DIGITS <= len(digits) <= _MAX_DIGITS:
                    continue
                if any(len(group) >= 6 for group in window) or (len(digits) == 15 and _luhn(digits)):
                    return True
    return False


def _windows(value: str, size: int):
    return (value[index:index + size] for index in range(len(value) - size + 1))


def _own_identifier(text: str, identifiers) -> bool:
    folded = _alnum(text)
    if not folded:
        return False
    for own in map(_alnum, identifiers):
        if not own:
            continue
        if own.isdigit():
            if any(window in folded for window in _windows(own, OWN_IMEI_DIGITS)):
                return True
        elif any(window in folded for window in _windows(own, OWN_SERIAL_CHARS)
                 if any(char.isdigit() for char in window)):
            return True
    return False


def private_identifier_reason(text, *, identifiers=()) -> str:
    """'' when `text` may be shown to the buyer; else `long_number` or `own_identifier`."""
    if not text:
        return ''
    clean = normalise(text)
    if _long_number(clean):
        return LONG_NUMBER
    if _own_identifier(clean, identifiers):
        return OWN_IDENTIFIER
    return ''


def private_identifier_in(text, *, identifiers=()) -> bool:
    """True when `text` carries an IMEI-like number or a part of this device's own IMEI or serial."""
    return bool(private_identifier_reason(text, identifiers=identifiers))


def message(label: str, reason: str = LONG_NUMBER) -> str:
    what = ('el texto contiene parte del IMEI o de la serie de este equipo' if reason == OWN_IDENTIFIER
            else 'el texto contiene un número largo que parece un IMEI o una serie')
    return f'{label} lo lee el comprador y {what}. La tienda sólo muestra los últimos 4 dígitos del IMEI.'

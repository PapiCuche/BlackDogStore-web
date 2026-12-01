"""
TRADE-IN VALUATION PRO · Phase 5c — the public status of a trade-in quote (docs/adr-trade-in-valuation.md §9).

    THE QR OF THE PAPER IS THE CREDENTIAL, AND ONLY OF THAT REVISION.

THE TOKEN IS NOT STORED. The revision keeps `public_uid` (128 random bits, written in 5a, one per revision). What the
paper carries is that uid plus a MAC under a key derived for this use only — not the repair tracking key:

    token = base64url( uid  ‖  HMAC-SHA256(sha256('trade-in-quote-status|' ‖ SECRET_KEY), uid)[:16] )

so it can be neither guessed nor listed, a copy of the table is not a list of working links, and a reprint draws the
same QR. Rotating SECRET_KEY switches every printed QR off (it answers 404); nothing else does.

ONLY A REVISION THAT WAS ISSUED HAS A PAGE: issuing is what hands the paper to the customer (adr §5.3). A draft, a
pending or approved revision, a rejected or cancelled one — and one superseded before it was ever issued — answers the
same 404 as a forged, altered or foreign token, and as a company that was switched off. Never why.

WHAT THE PAGE SAYS IS A CLOSED LIST: the company's public name, the number and revision (both printed on the paper the
holder already has), the state (VIGENTE, VENCIDA derived as every read derives it even before the cron stamps it,
REEMPLAZADA, ACEPTADA, NO ACEPTADA) and the exact validity, shown in the company's zone. Never the value offered (V7:
the paper shows it, a forwarded link does not), the device, an IMEI or serial even masked, the customer, an internal
estimate, a branch or a database id. A read writes nothing.
"""
from __future__ import annotations

import base64
import hashlib
import hmac

from django.conf import settings

from .models import TradeInQuote

_UID_BYTES = 16
_MAC_BYTES = 16
#: 32 bytes in base64url without padding.
TOKEN_LENGTH = 43
PATH_PREFIX = '/cotizacion-equipo/'

#: The state a holder of the paper may read, from the revision's effective state. Anything else has no page.
PUBLIC_STATUSES = {
    TradeInQuote.STATUS_ISSUED: ('valid', 'Vigente'),
    TradeInQuote.STATUS_EXPIRED: ('expired', 'Vencida'),
    TradeInQuote.STATUS_SUPERSEDED: ('superseded', 'Reemplazada'),
    TradeInQuote.STATUS_ACCEPTED: ('accepted', 'Aceptada'),
    TradeInQuote.STATUS_DECLINED: ('declined', 'No aceptada'),
}


def _key() -> bytes:
    # Derived, never the secret itself: one use, one key (as `tracking_services._key`, with a prefix of its own).
    return hashlib.sha256(b'trade-in-quote-status|' + settings.SECRET_KEY.encode('utf-8')).digest()


def _mac(uid: str) -> bytes:
    return hmac.new(_key(), bytes.fromhex(uid), hashlib.sha256).digest()[:_MAC_BYTES]


def _token(uid: str) -> str:
    return base64.urlsafe_b64encode(bytes.fromhex(uid) + _mac(uid)).rstrip(b'=').decode('ascii')


def token_for(quote) -> str:
    return _token(quote.public_uid)


def url_for(quote) -> str:
    """The full address, for the QR. There is no domain per company yet (as `tracking_services.url_for`)."""
    return f'{settings.FRONTEND_URL.rstrip("/")}{PATH_PREFIX}{token_for(quote)}'


def resolve(token) -> TradeInQuote | None:
    """The issued revision `token` opens, or None. Never says why."""
    text = str(token or '')
    if len(text) != TOKEN_LENGTH:
        return None
    try:
        raw = base64.urlsafe_b64decode(text + '=')
    except (ValueError, TypeError):
        return None
    if len(raw) != _UID_BYTES + _MAC_BYTES:
        return None
    uid = raw[:_UID_BYTES].hex()
    # The MAC first: a forged token never reaches the database.
    if not hmac.compare_digest(raw[_UID_BYTES:], _mac(uid)):
        return None
    # ONE SPELLING. The last of 43 characters carries two unused bits, so three other characters decode the same:
    # only the token as it was printed opens the page.
    if not hmac.compare_digest(_token(uid).encode(), text.encode()):
        return None
    quote = (
        TradeInQuote.objects
        .filter(public_uid=uid, issued_at__isnull=False, valid_until__isnull=False, company__is_active=True)
        .select_related('company')
        .first()
    )
    if quote is None or quote.effective_status not in PUBLIC_STATUSES:
        return None
    return quote


def public_view(quote) -> dict:
    """The revision as the holder of its paper may read it. A CLOSED LIST: nothing else leaves."""
    from .company_settings import company_identity
    from .trade_in_quote import display_valid_until

    company = quote.company
    status, label = PUBLIC_STATUSES[quote.effective_status]
    return {
        'company': {'name': company_identity(company).name},
        'quote': {
            'number': quote.label,
            'status': status,
            'status_label': label,
            'valid_until': quote.valid_until.isoformat(),
            'valid_until_display': display_valid_until(company, quote),
        },
    }

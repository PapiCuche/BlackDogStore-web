"""
Security event log — AUTH-LOGGING-01.

No login channel recorded an attempt, failed or successful. A burst of wrong
passwords against one account, or a sign-in from somewhere new, left no trace
anywhere: the throttle answered 429 and that was the only evidence, and it was
gone as soon as the window closed.

These are log records, not database rows. The audit log (`AdminAuditLog`) is
for what an authenticated member DID inside a company; a failed login belongs to
no company and to no user, and writing a row for each one would hand an
anonymous caller a way to fill a table.

NEVER LOGGED: the password, a token, or a cookie — nor a typed name that does
not look like one (it may be the password in the wrong field).
"""
import logging
import re

from .client_ip import get_client_ip

logger = logging.getLogger('store.security')

_MAX_IDENTIFIER = 150


def _clean(value) -> str:
    """
    What the caller typed as their name, made safe to put on one log line.

    Control characters are dropped: a line break inside a value would let an
    anonymous caller write records that look like they came from the system.
    """
    text = '' if value is None else str(value)
    text = ''.join(ch for ch in text if ch.isprintable())
    return text[:_MAX_IDENTIFIER]


# The characters Django accepts in a username (`UnicodeUsernameValidator`),
# which also covers an ordinary e-mail address. No spaces, nothing else.
_IDENTIFIER_SHAPE = re.compile(r'[\w.@+-]{1,%d}' % _MAX_IDENTIFIER)


def _identifier(value) -> str:
    """
    What goes on the line for the name the caller typed — SEC-INFRA-01.

    People sometimes type their password into the name field. What does not
    look like a username or an e-mail address is therefore not written: only a
    marker and how long it was, which is enough to see a burst of attempts.
    """
    text = '' if value is None else str(value)
    if not text or _IDENTIFIER_SHAPE.fullmatch(text):
        return repr(_clean(text))
    return f'<no válido len={len(text)}>'


def login_failed(request, *, channel: str, identifier) -> None:
    logger.warning(
        'login_failed channel=%s ip=%s identifier=%s',
        channel, get_client_ip(request) or '-', _identifier(identifier),
    )


def verify_code_exhausted(request, *, user) -> None:
    """
    A verification code was tried the five times it allows and is dead.

    Somebody mistyping does this once. Somebody guessing does it to the same
    account again and again, and this line is the only trace. The account id,
    never the address and never what was typed.
    """
    logger.warning(
        'verify_code_exhausted ip=%s user_id=%s',
        get_client_ip(request) or '-', user.pk,
    )


def login_succeeded(request, *, channel: str, user) -> None:
    logger.info(
        'login_ok channel=%s ip=%s user_id=%s',
        channel, get_client_ip(request) or '-', user.pk,
    )

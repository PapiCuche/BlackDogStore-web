"""
Opening image bytes with ONLY the Pillow decoders their pipeline accepts (R25 IMG-FORMAT-STRICT-01).

WHY. `Image.open(raw)` without `formats=` hands the bytes to every registered plugin — PSD, TIFF, FLI, ICO, EPS,
DDS… — until one claims them, and a few (TGA, IM, SPIDER, PCD, IPTC) claim without any magic-byte check, so their
parsers ran on every file nobody else recognised. The pipelines looked at `image.format` only AFTER that, so a
format they were going to refuse had already been parsed by its decoder. Here each caller names its decoders, and
nothing else parses the file.

The type is still decided by the decoder, never by the name or the Content-Type (AGENTS.md §8): the allowlist only
narrows WHICH decoders may decide. Each pipeline keeps its own post-decode check (`storefront_media._FORMATS`,
`evidence_images.ACCEPTED_INPUT_FORMATS`) as a second lock.

DECODER IDS, NOT REPORTED FORMATS. A camera's MPO comes out of the JPEG decoder, and a HEIC out of pillow-heif's
'HEIF' one; neither 'MPO' nor 'HEIC' is a key of `Image.OPEN`, and asking `Image.open` for an id that is not
registered raises KeyError. `decoders()` keeps only the registered ones: without pillow-heif, 'HEIF' is simply absent
and a HEIC is unidentified, as it always was without the plugin.

NAMING A REFUSED FORMAT. So that the pipelines keep their messages («Formato no admitido para evidencias: GIF.»), a
file no allowed decoder takes is named by the other plugins' `accept` checks: each sees the first 16 bytes and
compares a signature. No decoder runs.
"""
from __future__ import annotations

import io
from typing import Iterable

from PIL import Image, UnidentifiedImageError

#: What an upload may be decoded as (panel, catalogue, finishes, unit photos, imports, service evidence, trade-in).
#: JPEG also yields MPO; HEIF (pillow-heif) also yields HEIC. Both pipelines check the result again after decoding.
UPLOAD_DECODERS = ('JPEG', 'PNG', 'WEBP', 'HEIF')
#: What `storefront_media.process` writes, and so what a stored `StorefrontImage` file is.
STOREFRONT_STORED_DECODERS = ('PNG', 'JPEG', 'WEBP')
#: The document logo copy `fiscal_logo` freezes is always a PNG; labels and the thermal roll read only that.
LOGO_DECODERS = ('PNG',)
#: What `evidence_images` writes.
EVIDENCE_STORED_DECODERS = ('WEBP',)

#: As many bytes as Pillow itself gives a plugin's `accept`.
_PREFIX = 16


class RefusedFormat(UnidentifiedImageError):
    """A format Pillow knows, but not one the caller allowed. `format` is its name; its decoder never ran."""

    def __init__(self, format: str):
        super().__init__(f'image format not allowed here: {format}')
        self.format = format


def decoders(formats: Iterable[str]) -> tuple[str, ...]:
    """The registered Pillow decoder ids among `formats`, in their order, upper-case, without repeats."""
    Image.init()
    out = []
    for name in formats:
        name = name.upper()
        if name in Image.OPEN and name not in out:
            out.append(name)
    return tuple(out)


def identify(raw: bytes, *, exclude: Iterable[str] = ()) -> str | None:
    """The first plugin, outside `exclude`, whose signature check claims `raw`'s first bytes. No decoder runs."""
    Image.init()
    prefix = raw[:_PREFIX]
    skip = {name.upper() for name in exclude}
    for name in Image.ID:
        if name in skip:
            continue
        accept = Image.OPEN.get(name, (None, None))[1]
        if accept is None:
            continue
        try:
            claimed = accept(prefix)
        except Exception:  # noqa: BLE001 - a signature check that cannot answer does not name the file
            continue
        # A str is Pillow's «recognised, but this build cannot read it» (e.g. AVIF without libavif): still named.
        if claimed:
            return name
    return None


def open_image(raw: bytes, formats: Iterable[str]) -> Image.Image:
    """
    `Image.open` on `raw` with only the registered decoders among `formats`. Lazy, as `Image.open` is: the caller
    still checks the size and calls `load()`.

    Raises `RefusedFormat` for a file another plugin recognises, `UnidentifiedImageError` for one nobody does, and
    whatever `Image.open` raises otherwise (`Image.DecompressionBombError` among them).
    """
    allowed = decoders(formats)
    try:
        return Image.open(io.BytesIO(raw), formats=allowed)
    except UnidentifiedImageError:
        name = identify(raw, exclude=allowed)
        if name:
            raise RefusedFormat(name) from None
        raise

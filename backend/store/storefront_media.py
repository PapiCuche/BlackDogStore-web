"""
Imágenes públicas de la tienda: lo que se sube desde el panel.

EN QUÉ SE DIFERENCIA DE UNA EVIDENCIA. Las evidencias del servicio técnico son
privadas, se aplanan sobre blanco y se convierten a WebP: son fotos de un
mostrador. Una imagen de la tienda es lo contrario — pública, y a menudo un
RECORTE: un producto en PNG sin fondo para que se apoye sobre el color de la
página. Aplanarla o pasarla a JPEG le pondría un rectángulo detrás. Aquí el
formato y la transparencia de lo que se sube se conservan.

LO QUE SÍ SE HACE CON CADA ARCHIVO:
  - decide el tipo el decodificador, nunca el nombre ni el Content-Type;
  - sólo PNG, JPEG, WebP y HEIC/HEIF (el formato del iPhone; se guarda como
    JPEG), de un solo fotograma: nada que el navegador pueda ejecutar (SVG) ni
    animar;
  - se vuelve a codificar desde los píxeles, así no sale ningún metadato (GPS,
    cámara, miniaturas) ni nada escondido tras el final de la imagen;
  - se reduce si es más grande de lo que una portada necesita, nunca se amplía.

MEDIA-OPT-01 (docs/adr-media-retention.md §3). La calidad y el lado mayor son los
de la empresa (`CompanySettings.image_quality`, `image_max_edge`) dentro de los
límites de la plataforma. Las galerías y los huecos sólo web (`prefer_webp`)
guardan un PNG como WebP SIN PÉRDIDA cuando pesa menos: los mismos píxeles
visibles y la misma transparencia. El logotipo de los comprobantes no: viaja en
correos y papel, y no todos los clientes de correo muestran WebP.
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from PIL import Image, ImageOps, UnidentifiedImageError

from . import evidence_storage as storage
from . import image_formats
# Registers the HEIC/HEIF opener (pillow-heif) once, for every pipeline. Without the plugin a HEIC is refused
# with the same message as any unknown format, and nothing else changes.
from .evidence_images import HEIF_SUPPORTED  # noqa: F401
from .models import AdminAuditLog, CompanySettings, StorefrontImage, validate_asset_url

#: formato del decodificador -> (formato de salida, tipo, extensión)
_FORMATS = {
    'PNG': ('PNG', 'image/png', 'png'),
    'JPEG': ('JPEG', 'image/jpeg', 'jpg'),
    'MPO': ('JPEG', 'image/jpeg', 'jpg'),
    'WEBP': ('WEBP', 'image/webp', 'webp'),
    # MEDIA-OPT-01 (D-MED-1): an iPhone's photo. Never stored as such: JPEG (or lossless WebP with transparency).
    'HEIF': ('JPEG', 'image/jpeg', 'jpg'),
    'HEIC': ('JPEG', 'image/jpeg', 'jpg'),
}
#: Formats that may carry more than one picture in one file and are read by their first (primary) one: a camera's
#: MPO and a HEIC (depth, thumbnails). Any other multi-frame file is an animation, and is refused.
_PRIMARY_FRAME_FORMATS = frozenset({'MPO', 'HEIF', 'HEIC'})

_WEBP = ('WEBP', 'image/webp', 'webp')
#: The platform's encoding when the company says nothing (D-MED-3). A company's own values are bounded by
#: `CompanySettings.image_quality` / `image_max_edge` (70–95, 1200–2400 px).
DEFAULT_JPEG_QUALITY = 88
DEFAULT_WEBP_QUALITY = 90


class StorefrontImageError(Exception):
    """El archivo no sirve como imagen de la tienda. El mensaje es para quien lo subió."""


@dataclass(frozen=True)
class ProcessedImage:
    content: bytes
    mime_type: str
    extension: str
    width: int
    height: int
    has_alpha: bool


def _setting(name: str, default: int) -> int:
    return int(getattr(settings, name, default))


def max_upload_bytes() -> int:
    return _setting('STOREFRONT_IMAGE_MAX_UPLOAD_BYTES', 8 * 1024 * 1024)


def max_pixels() -> int:
    return _setting('STOREFRONT_IMAGE_MAX_PIXELS', 40_000_000)


def max_edge_default() -> int:
    """The platform's longest side: a company's value never goes above it."""
    return _setting('STOREFRONT_IMAGE_MAX_EDGE', 2400)


def read_upload(uploaded) -> bytes:
    """
    Los bytes del archivo, con el tope aplicado ANTES de tenerlos en memoria.

    El tamaño declarado rechaza pronto; la lectura se corta un byte después del
    tope, porque el tamaño declarado es lo que dice quien envía.
    """
    limit = max_upload_bytes()
    megabytes = max(1, limit // (1024 * 1024))
    too_large = StorefrontImageError(f'La imagen pesa más de {megabytes} MB.')
    declared = getattr(uploaded, 'size', None)
    if isinstance(declared, int) and declared > limit:
        raise too_large
    raw = uploaded.read(limit + 1)
    if len(raw) > limit:
        raise too_large
    if not raw:
        raise StorefrontImageError('El archivo está vacío.')
    return raw


def _open(raw: bytes) -> Image.Image:
    # Only the decoders of the formats below parse the file (R25 IMG-FORMAT-STRICT-01); `_FORMATS` checks it again.
    try:
        image = image_formats.open_image(raw, image_formats.UPLOAD_DECODERS)
    except image_formats.RefusedFormat:
        raise StorefrontImageError('Sube la imagen en PNG, JPEG, WebP o HEIC.') from None
    except UnidentifiedImageError:
        raise StorefrontImageError('Ese archivo no es una imagen que podamos leer.') from None
    except Exception:
        raise StorefrontImageError('No se pudo leer la imagen.') from None

    if (image.format or '').upper() not in _FORMATS:
        raise StorefrontImageError('Sube la imagen en PNG, JPEG, WebP o HEIC.')
    if getattr(image, 'n_frames', 1) > 1 and (image.format or '').upper() not in _PRIMARY_FRAME_FORMATS:
        raise StorefrontImageError('No se admiten imágenes animadas.')

    width, height = image.size
    if width < 1 or height < 1:
        raise StorefrontImageError('La imagen no tiene dimensiones válidas.')
    if width * height > max_pixels():
        # De la cabecera: todavía no se ha reservado la memoria que esto evita.
        raise StorefrontImageError('La imagen tiene dimensiones desproporcionadas.')
    try:
        image.load()
    except Exception:
        raise StorefrontImageError('La imagen está incompleta o dañada.') from None
    return image


def _carries_transparency(image: Image.Image) -> bool:
    # Con canal alfa, o declarando un color como transparente (tRNS), que PNG
    # admite también en RGB y en escala de grises, no sólo con paleta.
    return image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info


def _lossless_webp(image: Image.Image) -> bytes:
    """
    The same VISIBLE pixels and the same alpha, as WebP. `quality` is the effort here, not a loss. libwebp drops the
    colour under a fully transparent pixel (nobody sees it): measured on the pilot's 11 cut-outs, identical where
    visible, 37 % lighter, ~1.5 s for the largest (docs/adr-media-retention.md §7).
    """
    buffer = io.BytesIO()
    image.save(buffer, 'WEBP', lossless=True, quality=80, method=4)
    return buffer.getvalue()


def company_encoding(company) -> dict:
    """The company's quality and longest side (D-MED-3); a missing value means the platform's."""
    if company is None:
        return {}
    row = CompanySettings.objects.filter(company=company).values('image_quality', 'image_max_edge').first() or {}
    return {'quality': row.get('image_quality'), 'max_edge': row.get('image_max_edge')}


def process(raw: bytes, *, prefer_webp: bool = False, quality: int | None = None,
            max_edge: int | None = None) -> ProcessedImage:
    """
    Re-encode `raw` from its pixels. `quality` and `max_edge` are a company's (None = the platform's); the longest
    side is also capped by the platform's. `prefer_webp` (the galleries): a PNG becomes lossless WebP when smaller.
    """
    image = _open(raw)
    source_format = (image.format or '').upper()
    out_format, mime_type, extension = _FORMATS[source_format]

    try:
        image = ImageOps.exif_transpose(image) or image
    except Exception:  # pragma: no cover - EXIF corrupto
        pass

    # JPEG no tiene canal alfa; en PNG y WebP se conserva si de verdad se usa. Un HEIC con transparencia (raro) va a
    # PNG en vez de perderla.
    has_alpha = False
    if (out_format != 'JPEG' or source_format in ('HEIF', 'HEIC')) and _carries_transparency(image):
        image = image.convert('RGBA')
        has_alpha = image.getchannel('A').getextrema()[0] < 255
    if has_alpha and out_format == 'JPEG':
        # A HEIC with transparency: PNG keeps it everywhere (the document logo never becomes WebP — review of #528);
        # the PNG branch below turns it into lossless WebP only when the caller asks for it.
        out_format, mime_type, extension = _FORMATS['PNG']
    mode = 'RGBA' if has_alpha else 'RGB'
    if image.mode != mode:
        image = image.convert(mode)

    limit = min(max_edge or max_edge_default(), max_edge_default())
    width, height = image.size
    if max(width, height) > limit:
        scale = limit / max(width, height)
        image = image.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))), Image.LANCZOS,
        )

    # Píxeles nuevos y nada más: ningún metadato sobrevive a esto.
    clean = Image.frombytes(mode, image.size, image.tobytes())

    buffer = io.BytesIO()
    if out_format == 'PNG':
        clean.save(buffer, 'PNG', optimize=True)
        if prefer_webp:
            webp = _lossless_webp(clean)
            if len(webp) < buffer.tell():
                buffer = io.BytesIO(webp)
                out_format, mime_type, extension = _WEBP
    elif out_format == 'JPEG':
        clean.save(buffer, 'JPEG', quality=quality or DEFAULT_JPEG_QUALITY, optimize=True)
    else:
        clean.save(buffer, 'WEBP', quality=quality or DEFAULT_WEBP_QUALITY, method=4)
    return ProcessedImage(
        content=buffer.getvalue(), mime_type=mime_type, extension=extension,
        width=clean.size[0], height=clean.size[1], has_alpha=has_alpha,
    )


def upload(*, company, actor, uploaded, request=None, prefer_webp: bool = False) -> StorefrontImage:
    """Procesa, guarda y registra una imagen de la tienda de `company`."""
    return store(company=company, actor=actor, raw=read_upload(uploaded), request=request, prefer_webp=prefer_webp)


def store(*, company, actor, raw: bytes, request=None, audit: bool = True,
          provenance: dict | None = None, prefer_webp: bool = False,
          quality: int | None = None, max_edge: int | None = None) -> StorefrontImage:
    """
    Lo mismo que `upload`, a partir de los bytes ya leídos.

    Para quien ya tiene el archivo en la mano —la galería de producto, que
    calcula su huella; la carga masiva, que lo saca de un ZIP—. `audit=False`
    es para la carga masiva: registra una fila por importación, no una por
    imagen.

    `provenance` (CATALOG-REFERENCE-01 · PR C): de dónde sale la imagen
    (`source_kind`, `license`, `source_url`, `attribution`), ya validado por
    quien llama (`finish_media.clean_provenance`). Sin él queda `unknown`.

    `prefer_webp` (MEDIA-OPT-01, D-MED-2): sólo las galerías; un PNG se guarda
    como WebP sin pérdida cuando pesa menos.
    """
    encoding = company_encoding(company)
    # MEDIA-OPT-01 · C: the compact copy of a sold device's photo asks for its own size and quality.
    if quality is not None:
        encoding['quality'] = quality
    if max_edge is not None:
        encoding['max_edge'] = max_edge
    processed = process(raw, prefer_webp=prefer_webp, **encoding)

    public_id = uuid.uuid4().hex
    # La ruta la genera el servidor: un identificador aleatorio y nada del
    # nombre original, que es lo que controla quien sube el archivo.
    key = f'companies/{company.pk}/storefront/{public_id}.{processed.extension}'
    try:
        stored = storage.save(key, processed.content)
    except storage.EvidenceStorageError:
        raise StorefrontImageError('No se pudo guardar la imagen.') from None

    try:
        with transaction.atomic():
            image = StorefrontImage.objects.create(
                company=company, public_id=public_id, storage_key=stored.key,
                mime_type=processed.mime_type, byte_size=stored.byte_size,
                width=processed.width, height=processed.height,
                has_alpha=processed.has_alpha, uploaded_by=actor,
                **(provenance or {}),
            )
            if audit:
                AdminAuditLog.log(
                    actor=actor, action='storefront_image_uploaded',
                    target_type='storefront_image', target_id=image.pk,
                    metadata={
                        'public_id': public_id, 'mime_type': processed.mime_type,
                        'byte_size': stored.byte_size,
                        'width': processed.width, 'height': processed.height,
                        'source_kind': image.source_kind,
                    },
                    request=request, company=company,
                )
    except Exception:
        # Sin fila no hay forma de llegar al objeto: no se deja huérfano.
        storage.delete_quietly(stored.key)
        raise
    return image


def payload(image: StorefrontImage) -> dict:
    return {
        'id': image.public_id,
        'url': image.url,
        'mime_type': image.mime_type,
        'byte_size': image.byte_size,
        'width': image.width,
        'height': image.height,
        'has_alpha': image.has_alpha,
    }


# ---------------------------------------------------------------------------
# STOREFRONT-IMAGE-CLEANUP — retirar lo que ya nadie muestra
# ---------------------------------------------------------------------------
#
# Una imagen subida ocupa almacenamiento para siempre si nadie la retira. Hay
# dos formas de que una quede sin uso:
#
#   1. un hueco deja de apuntar a ella (se sustituye o se quita);
#   2. se subió y nunca se colocó (se cerró el formulario sin guardar).
#
# LA REGLA ES LA MISMA EN LAS DOS: se borra sólo si NO QUEDA NINGUNA REFERENCIA
# en toda la plataforma. Las referencias no son claves foráneas, son direcciones
# escritas en campos de texto, así que se cuentan buscando el identificador en
# TODOS los campos que pueden llevar una dirección, de todas las empresas. Es
# deliberadamente amplio: una imagen que alguien todavía muestra no se toca.
#
# Y PARA QUE EL RECUENTO VALGA, lo que se coloca en un hueco tiene que existir
# (`claim`). `claim` y `release` bloquean la misma fila, así que no pueden
# cruzarse: o el borrado ve la referencia nueva, o quien coloca ve que la imagen
# ya no existe y se lo dice a quien guarda.

#: Una dirección de esta tubería, relativa o absoluta, con o sin barra final.
_MANAGED_ADDRESS = re.compile(r'/api/storefront/images/([0-9a-f]{32})(?:/|$|[?#])')

_NO_LONGER_EXISTS = 'Esa imagen ya no existe. Súbela de nuevo.'


def managed_public_id(value) -> str | None:
    """
    El identificador, si `value` NOMBRA una imagen subida aquí, esté donde esté la ruta dentro de la dirección.

    Es la lectura del barrido y de las comprobaciones de propiedad: una dirección que nombra un archivo lo mantiene
    vivo. NO decide qué muestra la tienda: para eso, `shop_public_id` (revisión de #489).
    """
    match = _MANAGED_ADDRESS.search(str(value or ''))
    return match.group(1) if match else None


#: Lo que la tienda SIRVE (revisión de #489): una dirección que EMPIEZA por la ruta propia de las imágenes. La misma ruta
#: bajo otro host (`https://otro/api/storefront/images/<id>`) es una imagen de ese host, nunca nuestra, aunque el
#: identificador sea de un archivo verificado.
_SHOP_ADDRESS = re.compile(r'^/api/storefront/images/([0-9a-f]{32})(?:/|$|[?#])')
#: The ASCII whitespace `urlsplit` drops at both ends (the inventory SQL trims exactly these characters).
SHOP_ADDRESS_TRIM = ' \t\n\r\f\v'


def shop_public_id(value) -> str | None:
    """El identificador de una imagen que la tienda puede SERVIR: sólo su propia ruta, al principio de la dirección."""
    match = _SHOP_ADDRESS.match(str(value or '').strip(SHOP_ADDRESS_TRIM))
    return match.group(1) if match else None


def shop_address(public_id: str) -> str:
    """La dirección canónica que la tienda sirve para un archivo: nunca la cadena guardada (revisión de #489)."""
    return f'/api/storefront/images/{public_id}'


def reference_fields() -> list[tuple[type[models.Model], str]]:
    """
    Todos los campos de la plataforma que pueden llevar una dirección.

    SE CALCULA, NO SE ESCRIBE A MANO. Una lista escrita a mano se queda corta el
    día que alguien añade un hueco nuevo, y un recuento al que le falta un campo
    borra una imagen en uso. Entra cualquier campo de texto que valide una
    dirección de imagen o cuyo nombre diga que lleva una dirección: de más no
    hace daño —sólo se busca un identificador de 32 caracteres—; de menos, sí.
    """
    found = []
    for model in apps.get_app_config('store').get_models():
        if model is StorefrontImage:
            # The image's own row is not a slot: its `source_url` says where the file came from, and an identifier
            # written there must never keep another image (or itself) from being deleted.
            continue
        for field in model._meta.get_fields():
            if not isinstance(field, (models.CharField, models.TextField)):
                continue
            name = field.name.lower()
            if (
                validate_asset_url in field.validators
                or name.endswith('_url') or 'image' in name or 'logo' in name
            ):
                found.append((model, field.name))
    return found


def reference_count(public_id: str) -> int:
    """Cuántas filas, de cualquier empresa, llevan esta imagen en algún campo."""
    return sum(
        model._default_manager.filter(**{f'{field}__contains': public_id}).count()
        for model, field in reference_fields()
    )


def claim(value, *, company, field: str) -> None:
    """
    Comprueba que lo que se va a colocar en un hueco existe y es de la tienda.

    Se llama DENTRO de la transacción que guarda el hueco y bloquea la fila de
    la imagen hasta que esa transacción termina: un borrado simultáneo espera, y
    al reanudarse ya ve la referencia nueva.

    Una dirección que no es de esta tubería —un recurso del sitio, una URL
    externa— no se comprueba: no es nuestra para seguirle la pista.

    La imagen de OTRA tienda responde igual que una que no existe: confirmar que
    existe ya sería decir algo de otra empresa.
    """
    public_id = managed_public_id(value)
    if public_id is None:
        return
    image = (
        StorefrontImage.objects.select_for_update()
        .filter(public_id=public_id, company=company).first()
    )
    if image is None:
        raise ValidationError({field: [_NO_LONGER_EXISTS]})


def _delete_if_unreferenced(image_id: int, *, actor=None, request=None, reason: str) -> bool:
    """
    Borra la imagen si no queda NINGUNA referencia. Devuelve si la borró.

    El orden importa: primero el bloqueo de la fila, después el recuento. Así el
    recuento se hace cuando ya nadie puede estar colocándola (`claim` espera a
    este mismo bloqueo). El archivo se borra al confirmarse la transacción: si
    ésta se deshace, la fila vuelve y el archivo nunca se fue.
    """
    with transaction.atomic():
        image = StorefrontImage.objects.select_for_update().filter(pk=image_id).first()
        if image is None or reference_count(image.public_id) > 0:
            return False
        key, company, public_id = image.storage_key, image.company, image.public_id
        byte_size, pk = image.byte_size, image.pk
        image.delete()
        AdminAuditLog.log(
            actor=actor, action='storefront_image_deleted',
            target_type='storefront_image', target_id=pk,
            metadata={'public_id': public_id, 'byte_size': byte_size, 'reason': reason},
            request=request, company=company,
        )
        transaction.on_commit(lambda: storage.delete_quietly(key))
    return True


def release(values, *, company, actor=None, request=None, reason: str = 'replaced') -> int:
    """
    Un hueco de `company` dejó de apuntar a estas direcciones.

    Se llama después de guardar, dentro de la misma transacción: el recuento ya
    ve el hueco con su valor nuevo. Sólo se consideran imágenes de la propia
    empresa; la de otra nunca se borra desde aquí, aunque un dato antiguo
    apuntara a ella.
    """
    deleted = 0
    for public_id in {managed_public_id(value) for value in values} - {None}:
        image = StorefrontImage.objects.filter(public_id=public_id, company=company).first()
        if image is not None and _delete_if_unreferenced(
            image.pk, actor=actor, request=request, reason=reason,
        ):
            deleted += 1
    return deleted


def unplaced(older_than_hours: int):
    """
    Imágenes que nadie muestra y que llevan subidas más del plazo.

    El plazo existe porque subir no coloca: una imagen recién subida puede estar
    en un formulario abierto, a punto de guardarse. El recuento aquí es sólo una
    primera criba; quien borra vuelve a contar con la fila bloqueada.
    """
    from datetime import timedelta
    from django.utils import timezone

    cutoff = timezone.now() - timedelta(hours=older_than_hours)
    return [
        image for image in StorefrontImage.objects.filter(created_at__lt=cutoff).order_by('pk')
        if reference_count(image.public_id) == 0
    ]


def delete_unplaced(image: StorefrontImage) -> bool:
    return _delete_if_unreferenced(image.pk, reason='never_placed')

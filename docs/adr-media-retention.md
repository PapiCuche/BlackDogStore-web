# ADR MEDIA-OPT-01 — Optimización de imágenes y limpieza de fotos comerciales de seminuevos vendidos

Estado: **PROPUESTA aprobada por el propietario en su alcance** (pedido «Optimización de imágenes y limpieza
automática», 2026-12-08). Las decisiones marcadas «D-MED» son los valores por defecto que este ADR fija; el
propietario puede cambiarlos antes de activar nada en producción. Ninguna limpieza nueva se activa en producción
sin su GO específico.

Relacionados: `docs/imagenes-y-evidencias.md` (tubería y evidencias), `docs/politica-conservacion-fotos-parte-de-pago.md`
(purga de parte de pago, R21), `docs/adr-trade-in-v2-cotizador.md` §3.4, DEC-MEDIA-01 y DEC-EVIDENCE-01 en
`05_DECISIONES_TECNICAS.md`.

## 1. Auditoría (Fase 0) — qué existía, sobre `master` `4efd4916` (R21, esquema `0213`)

| Pieza | Estado | Dónde |
|---|---|---|
| Tubería única de imágenes públicas (tienda, galería de producto, acabados, fotos de equipo) | IMPLEMENTADO | `store/storefront_media.py` (`process`, `store`, `claim`, `release`) |
| Corrección de orientación EXIF | IMPLEMENTADO | `ImageOps.exif_transpose` en `process` |
| Reducción de dimensiones (lado mayor 2400 px, nunca amplía) | IMPLEMENTADO | `STOREFRONT_IMAGE_MAX_EDGE` |
| Recodificación desde los píxeles: sin EXIF, GPS, miniaturas ni datos tras el final | IMPLEMENTADO | `Image.frombytes(...)` |
| Tipo decidido por el decodificador; PNG, JPEG, WebP; sin SVG ni animadas | IMPLEMENTADO | `_open` |
| Tope antes de leer (8 MB) y de píxeles (40 MP, desde la cabecera) | IMPLEMENTADO | `read_upload`, `max_pixels` |
| Transparencia conservada (PNG/WebP), sólo si se usa | IMPLEMENTADO | `_carries_transparency` |
| HEIC/HEIF (formato por defecto del iPhone) en imágenes públicas | **PENDIENTE** | sólo lo admiten las evidencias (`evidence_images.py`, `pillow-heif`) |
| Formato moderno al guardar | **PARCIAL** | se guarda en el formato recibido: un PNG queda PNG aunque WebP sin pérdida pese menos |
| Compresión adaptativa | **PARCIAL** | calidad fija (JPEG 88, WebP 90, PNG `optimize`) |
| Calidad y resolución por empresa | **PENDIENTE** | sólo variables de entorno de la plataforma |
| Variantes responsivas (`srcset`, `sizes`), WebP al vuelo, carga diferida | IMPLEMENTADO | `next/image` vía `components/ProductImage.tsx` (PERF-LCP, `localPatterns`); todas las vistas públicas pasan por él con `sizes` propios |
| Miniaturas guardadas | No hace falta | el optimizador de Next las genera bajo demanda y las guarda en su caché: no se duplican archivos en el almacén |
| Limpieza de imágenes públicas sin referencia (24 h) | IMPLEMENTADO | `cleanup_storefront_images` (diario en producción); cuenta referencias en todos los campos de dirección de todas las empresas, bloqueo `claim`/`release` |
| Fotos públicas de un equipo (`UnitPhoto`) | IMPLEMENTADO | `store/unit_media.py`; vista, defecto con nota, principal, atestación |
| Reducción de fotos comerciales tras la venta | **PENDIENTE** | un equipo vendido conserva sus fotos a tamaño completo para siempre |
| Eliminación a N meses de la venta | **PENDIENTE** | — |
| Retención (bloqueo) sobre un equipo vendido | **PENDIENTE** | existe sólo en parte de pago (`TradeInAssessment.evidence_hold`, R21) |
| Fotos privadas de parte de pago y su purga a 90 días | IMPLEMENTADO (purga **sin programar**, espera su GO) | `store/trade_in_photos.py`, `purge_trade_in_photos` |
| Evidencias del servicio técnico | IMPLEMENTADO; **nunca se limpian** | `RepairEvidence`, `evidence_images.py` (WebP, aplanadas) |
| Panel de almacenamiento | **PENDIENTE** | — |

**Medido en producción (prod-02, sólo lectura, 2026-12-08):** el almacén ocupa 14 MB. 16 imágenes públicas (13,0 MB):
11 PNG con transparencia (12,6 MB), 4 JPEG (0,4 MB), 1 WebP. 3 superan 1600 px de lado. 3 fotos de galería de
producto, 2 fotos de equipo (2 equipos usados: 1 disponible, 1 dado de baja), 0 fotos de parte de pago, 0 evidencias.
`CompanySettings.used_warranty_days` del piloto: vacío.

## 2. Cuatro grupos, cuatro reglas (Fase 3)

| Grupo | Qué es en el código | Regla |
|---|---|---|
| A. Fotos comerciales de publicación | `UnitPhoto` (públicas) de un equipo | Optimizadas al subir. Tras la venta concluida, compactadas. A los N meses, eliminables si pasan todas las comprobaciones de §4 |
| B. Fotos privadas de inspección y recepción | `TradeInAssessmentPhoto` | **Sólo** la purga de parte de pago de R21 (90 días, sus reglas). Esta política nunca las toca |
| C. Evidencias de garantía, daños y controversias | `RepairEvidence`; una `UnitPhoto` de vista «Defecto» | Nunca se compactan ni se eliminan por esta política |
| D. Documentos sujetos a conservación legal | XML, CDR, PDF fiscales, expedientes | Fuera de esta política, sin excepción |

Una `UnitPhoto` de vista **Defecto** es lo que el comprador vio del daño: es prueba del estado vendido (grupo C) aunque
sea pública. **D-MED-4:** no se compacta ni se elimina por esta política.

## 3. Optimización de lo que se sube (Fase 1)

- **D-MED-1 · HEIC/HEIF entra por la misma tubería pública.** Se decodifica con `pillow-heif` (ya instalado) y se guarda
  como JPEG (opaca) o WebP sin pérdida (con transparencia). El formato de entrada nunca llega al almacén.
- **D-MED-2 · PNG se guarda como WebP sin pérdida cuando pesa menos**, en las galerías (producto y equipo) y en los
  huecos sólo web de la tienda (hero, servicios, ubicación, campañas y categorías: la subida genérica con
  `purpose=web`). Mismos píxeles visibles y misma transparencia; si el WebP no es menor, queda PNG. **No** en el
  logotipo de los comprobantes (viaja en correos y papel; no todos los clientes de correo muestran WebP) ni en la carga
  masiva (hasta 200 imágenes en una petición, ~1 s cada una en WebP sin pérdida). JPEG no se recomprime.
- **D-MED-3 · Calidad y lado mayor por empresa**, dentro de límites de la plataforma: calidad 70–95 (por defecto 88),
  lado mayor 1200–2400 px (por defecto 2400). Sin valor, mandan los de la plataforma. Nunca bajan la calidad de una
  evidencia: las evidencias tienen su propia tubería.
- No se guardan miniaturas ni copias: las variantes las sirve el optimizador de Next desde el único archivo.
- Sin AVIF: un solo servidor pequeño, y su codificación cuesta varias veces la de WebP.

## 4. Seminuevos vendidos: compactar y eliminar (Fases 3 y 4)

**Venta concluida** = el equipo está `sold` y su `OrderUnit` tiene `left_at` (entregado o retirado) en un pedido
pagado que no está reembolsado ni cancelado, y no hay devolución abierta (`OrderReturn` solicitada o recibida) que lo
nombre.

**Compactar (tras la venta concluida):** cada foto comercial (no Defecto) se recodifica a lado mayor 1600 px
(D-MED-5) y la calidad compacta de la empresa (por defecto 80). La dirección de la foto cambia a la nueva imagen y la
anterior se retira sólo si nada más la nombra (`release`). No se compacta con una retención activa ni con un caso
abierto (§4, comprobaciones 3–6).

**Eliminar a los N meses** (`CompanySettings.used_photo_retention_months`; vacío = nunca; **D-MED-6:** el piloto usará
6, que el propietario escribe en Configuración; nunca es un valor de la plataforma). La fecha es por **meses de
calendario** desde `left_at`, en hora de la empresa (31 de agosto + 6 meses = 28 o 29 de febrero). Antes de eliminar se
comprueba, y si cualquiera falla la foto se conserva y queda escrito el motivo:

1. Venta concluida (definición de arriba).
2. Equipo entregado (`left_at`).
3. Sin reversión: pedido no reembolsado ni cancelado, equipo todavía `sold`.
4. Garantía vencida: `left_at` + días de garantía del equipo, o los de la empresa para usados. **D-MED-7:** sin plazo
   conocido (ni del equipo ni de la empresa), no se elimina («garantía sin plazo definido»). Sin casos abiertos: una
   orden de servicio no cerrada sobre un equipo con su serie o IMEI.
5. Sin reclamación ni disputa: ninguna devolución abierta que lo nombre.
6. Sin retención administrativa o legal sobre el equipo (nueva: `StockUnit.photo_hold`, mismo patrón que R21).
7. No es evidencia: vista distinta de Defecto.
8. No compartida: ninguna otra fila de la plataforma nombra el archivo (`reference_count`).
9. Plazo de conservación cumplido (N meses, y uno legal mayor si la empresa lo configura).
10. Sin obligación superior: la retención de 6 cubre una orden legal, una disputa o una decisión administrativa.

**D-MED-8 · La foto principal no se elimina: queda una versión de 480 px** para el historial del pedido (la línea del
pedido muestra la foto del equipo). Las demás fotos comerciales se eliminan: la fila `UnitPhoto` se borra, la imagen se
retira si nada más la nombra, y un registro guarda qué había.

Una pasada a la vez (candado de sesión de PostgreSQL; ocupada sale con 75). Simulación por omisión. Cada foto en su
transacción, con el equipo bloqueado: una retención puesta durante la pasada gana. Idempotente y reanudable: una
interrupción deja hechas las fotos ya confirmadas y la siguiente pasada sigue.

## 5. Auditoría y panel (Fases 7 y 8)

- Registro por foto y pasada (`MediaRetentionEvent`): empresa, equipo, foto, archivo, bytes antes y después, fecha de
  venta, fecha de elegibilidad, resultado (`compacted`, `purged`, `kept`, `error`) y motivo, espacio liberado. Nunca la
  dirección de un archivo privado ni datos del cliente. Además, `AdminAuditLog` con empresa.
- Panel › Configuración › Almacenamiento (`company.manage`): espacio por grupo, ahorro, elegibles, bloqueadas y por qué,
  última pasada y errores; simulación sin escribir. Sólo la empresa del contexto.

## 6. Entregas (Fase 10)

| PR | Contenido | Migración |
|---|---|---|
| docs | Este ADR | — |
| A · #528 | HEIC, PNG→WebP sin pérdida, calidad y lado mayor por empresa | `0214_company_image_encoding` |
| B | Variantes responsivas | **ninguno**: ya implementado (§1) |
| C + D · #529 | Compactar tras la venta, retención de equipo, eliminación a N meses, registro, comando `retain_used_unit_photos` | `0215_used_photo_retention` |
| E · #530 | Panel de almacenamiento con simulación; ajustes en Configuración | — |
| pendiente | Pantalla (y su API) para poner y liberar la retención de fotos de un equipo | — |

Nada se programa en producción: el comando del PR C+D necesita «GO alta limpieza fotos seminuevos vendidos prod-02»
después de su simulación en producción.

## 7. Ahorro esperado

Hoy es pequeño (14 MB en total). **Medido en producción** (sólo lectura, en memoria, 2026-12-08): los 11 PNG con
transparencia del piloto (12,6 MB) pesan 8,0 MB como WebP sin pérdida (−37 %), con los píxeles visibles idénticos en
11/11 y ~1,5 s la mayor (2000×2000). Sólo aplica a lo que se suba de nuevo. Por equipo vendido, la compactación a
1600 px quita en las pruebas entre la mitad y dos tercios de cada foto, y la eliminación deja sólo la miniatura de
480 px de la principal.

## 8. Riesgos

- Una foto compactada de un equipo cuya venta se revierte después: la versión compacta sigue sirviendo para publicarlo
  de nuevo, pero con menos detalle. Por eso la compactación espera a la venta concluida sin devolución abierta.
- Un plazo de garantía vacío bloquea toda eliminación (D-MED-7): es lo seguro; el propietario lo resuelve escribiendo
  los días de garantía de usados.
- Las referencias son direcciones en campos de texto: la comprobación 8 usa el mismo recuento amplio que el barrido.

## 9. Revisión independiente y cierre (2026-12-08)

La revisión independiente encontró un defecto bloqueante, corregido en #529 con pruebas que fallan sin la corrección:

- **Venta vigente, nunca una anterior.** Un equipo devuelto tras su entrega conserva la fila de esa entrega, y ese pedido
  sigue pagado. Vendido otra vez, la venta anterior contaba como concluida antes de entregar la nueva. Ahora sólo cuenta
  la entrega del pedido actual del equipo (`StockUnit.order`). Un equipo vendido sin pedido se conserva.

Pruebas añadidas por la lista del propietario: reventa abierta (se conserva todo), reventa entregada (el plazo cuenta
desde la nueva entrega), devolución recibida (bloquea), y una devolución o una reventa que llega entre la simulación y la
aplicación (gana: la aplicación vuelve a decidir con el equipo bloqueado).

Otras correcciones: el hash de las fotos de la carga por color usa los ajustes de la empresa; un HEIC con transparencia
queda en PNG salvo en huecos web; sustituir una foto reinicia su etapa; un fallo a mitad de la compactación borra la
copia; el panel no repite comprobaciones en fotos terminadas y comprueba cada equipo una vez, no una vez por foto.

Aceptado sin cambio: una devolución registrada en el mismo instante en que se confirma la compactación de una foto
puede dejarla compacta. Compactar no elimina, y la siguiente pasada ya ve la devolución.

**D-MED-9 · Pendiente del propietario: ¿compactación reversible?** Hoy compactar re-codifica la foto a 1600 px y
libera el original cuando nada más lo nombra: ahorra espacio en cuanto se entrega el equipo, pero no se puede deshacer.
Las tres operaciones están separadas (compactar, eliminar fotos comerciales, y nunca evidencias), y compactar está
apagado por omisión. Si se quiere reversible, la alternativa es conservar el original durante un periodo de gracia
(por ejemplo, hasta la eliminación o N días) a costa de no ahorrar hasta entonces. No se cambia sin decisión.

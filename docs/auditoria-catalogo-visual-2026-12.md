# Auditoría del catálogo visual de equipos nuevos (CATALOG-VISUAL, 2026-12)

Fotos por acabado (modelo × color), galería, selector de color y fotos de seminuevos. Código auditado: `master`
`b79ed7b6` (2026-12-03). Fuera de la release R18 (congelada en `c1f76641`); los cambios van en PR propios.

**Punto de partida.** Casi todo ya existía: Fase 1 (PR C/D/E/G del ADR `docs/adr-catalog-reference.md` §4) y Fase 1.2
(§11). Esta auditoría verificó cada pieza en el código y en un navegador real, y cerró sólo los huecos reales. No hubo
cambios en el modelo de datos ni en el contrato de la API.

**Regla de imágenes (se mantiene).** No se descargan ni copian imágenes de apple.com, de otro fabricante ni de
internet; nada de raspado; nada generado por IA presentado como un producto real. El propietario pidió usar fotos de la
web de Apple o de internet: se rechazó (no hay licencia demostrada; ADR D-C-1, AGENTS §9). Las pruebas usan sólo
**dibujos sintéticos generados en la corrida** (un teléfono esquemático rayado con el texto «PRUEBA1/2/3»), nunca
versionados. Las fotos que faltan se informan (§5) y la tienda muestra «Imagen pendiente».

Estados: `IMPLEMENTADO` · `PARCIAL` · `PENDIENTE` · `BLOCKED` (AGENTS §4).

## 1. Capacidades (fase 1)

| Capacidad | Estado | Evidencia (archivo:línea en `b79ed7b6`) | Permisos y contrato | Pruebas | Pantalla |
|---|---|---|---|---|---|
| Galería por acabado (`ModelFinishImage`: empresa, modelo, color, orden, principal única, vista) | IMPLEMENTADO | `backend/store/models.py:13342`; migraciones 0182 y 0185 (`view`) | — | `test_finish_images.FinishImageModelTest` | — |
| Procedencia y licencia del archivo (`source_kind`, `source_url`, `license`, `attribution`, `license_verified_by/at`) | IMPLEMENTADO | `backend/store/models.py:10552`–`10585` | De la procedencia sólo `is_demo` es público | `ProvenanceFieldsTest`, `PublicFinishLicenceTest` | Panel: «Revisé la licencia o la autorización» (`FinishImagesManager.tsx:706`) |
| Subir, reemplazar, editar, ordenar y quitar fotos de un acabado | IMPLEMENTADO | `finish_media.py:424` (`add_image`), `:456` (`replace_image`), `finish_media_views.py:58` | Ver = `products.view`, escribir = `products.manage`; empresa del contexto; modelo, foto o color ajenos = 404; tope `FINISH_IMAGE_MAX_PER_COLOUR` (`finish_media.py:72`) | `FinishUploadTest`, `FinishEditTest`, `FinishPermissionsTest` | `/admin/products/models/<id>` · «Imágenes por acabado» |
| Validación de archivos (decodificador decide el tipo; sólo PNG/JPEG/WebP de un fotograma; tope antes de leer; recodificado desde los píxeles) | IMPLEMENTADO · **pruebas en la ruta de acabados añadidas (#484)** | `storefront_media.py:75` (`read_upload`), `:96` (`_open`), `:154` (píxeles nuevos); `finish_media_views.py:90` (413); `next.config.ts:129` (`dangerouslyAllowSVG: false`) | — | antes sólo en la ruta de imágenes de la tienda (`test_storefront_media`); ahora también `test_catalog_photo_inventory.FinishUploadHardeningTest` y E2E A | — |
| Regla pública: la variante muestra sus fotos verificadas → las verificadas de su acabado → «Imagen pendiente»; nunca otro color ni la portada (salvo modelo sin color) | IMPLEMENTADO | `device_catalog.py:1514` (`variant_galleries`), `:1657` (`public_model`), `:1790` (sólo licencia verificada, propietario 2026-11-23); `finish_media.py:86` (dimensión de color, D-PRC-8), `:160` (`is_public`) | `GET /api/catalog/models/<slug>/`: `gallery`, `image_pending`, `finish_images` | `PublicFinishGalleryTest`, `CoverOnlyForAColourlessModelTest` | Ficha `/modelo/<slug>` |
| Configurador: elegir una opción conserva lo compatible y dice lo que movió; preferencia recordada | IMPLEMENTADO | `catalog-models.ts:542` (`chooseOption`), `:583` (`choiceOutcome`); `model-configurator.ts:259` | — | `storefront-v4-*.test.tsx`, E2E `storefront-v4-configurator` (simulado) | Ficha |
| `?variante=` (abre la variante en el primer HTML; `replaceState` al elegir; OpenGraph y JSON-LD con la foto de la variante) | IMPLEMENTADO | `model-configurator.ts:392`; `app/modelo/[slug]/page.tsx:60`, `:118` | Canónica sin parámetro | `storefront-v4-variant-url.test.tsx`, E2E `catalog-f12` | Ficha |
| Cambio de foto sin mostrar otro color (`CrossfadeStage`: otro acabado vacía la caja al instante; 1,2 s máximo de espera) | IMPLEMENTADO | `components/v4/CrossfadeStage.tsx:63`, `:32` | — | unitarias; **E2E C nueva** con observador de fotogramas | Ficha |
| «Imagen pendiente» en la misma caja, con nombre accesible | IMPLEMENTADO | `components/ImagePending.tsx:14`; `model-configurator.ts:289` | — | `finish-gallery.test.tsx`; E2E C y E | Ficha, carrito, checkout |
| Chips de color con miniatura del acabado → muestra → sólo nombre; nombre del color elegido junto al título | **PARCIAL → corregido en #485** | Antes los chips miraban sólo el **tipo** `color` (`ModelConfiguratorV4.tsx`, `isColor = attribute.kind === "color"`), mientras servidor y `variantGallery` usan el **rol** primero (D-PRC-8). Ahora `isFinish = colourIds.includes(attribute.id)` (`ModelConfiguratorV4.tsx:211` en #485) | — | 2 pruebas nuevas en `finish-gallery.test.tsx` (rojas antes) | Ficha |
| Navegación táctil de la galería | **PENDIENTE → corregido en #485** | Sólo las miniaturas cambiaban de foto. Ahora un deslizamiento horizontal sobre la foto pasa a la siguiente o anterior del mismo acabado (`SWIPE_MIN_PX = 40`, sin dar la vuelta; vertical = desplazar la página) | — | 2 pruebas nuevas (rojas antes); E2E D | Ficha (móvil y tableta) |
| Foto del carrito y del checkout = la de la ficha | IMPLEMENTADO | `device_catalog.variant_pictures` | — | `CartPictureTest`, E2E `catalog-f12` | Carrito, checkout |
| Fotos propias de una variante (galería de producto) con la misma compuerta de licencia | IMPLEMENTADO (IMG-GATE-01) | `product_media.py:183`; `device_catalog.py:1514` | `products.manage` | `test_product_images`, `PublicFinishLicenceTest.test_a_variants_own_pictures_are_gated_too` | Ficha del producto en el panel |
| Fotos individuales de seminuevos («esta foto es de este equipo exacto») | IMPLEMENTADO | `unit_media.py:93` (`public_photos_q`: atestada + foto propia + licencia verificada), `:125`, `:483` (`attest`) | Panel de equipos | `test_unit_photos` | Línea seminuevos de la ficha |
| Importar fotos por manifiesto, idempotente | IMPLEMENTADO | `management/commands/import_finish_images.py` | Comando; nunca marca una licencia como verificada | `test_finish_manifest` | — |
| Cobertura de acabados (`report_finish_coverage`, informe F4 `licensing`) | IMPLEMENTADO | `catalog_image_sources.py:208`, `:281` | `products.view` | `test_finish_coverage`, `LicensingReportTest` | «Fotos por acabado y licencias» |
| Inventario por modelo con opciones, variantes, publicación y procedencia | **PENDIENTE → #484** | `catalog_photo_inventory` (comando) y `backend/scripts/catalog_photo_inventory.sql` | Sólo lectura, sin personas ni textos de licencia ni direcciones | `test_catalog_photo_inventory` (13) | — |
| E2E autocontenida en CI (Chromium y WebKit) | **PENDIENTE → #485** | `catalog-f12` exige la copia de la base de desarrollo y no corre en CI. Nueva `e2e/catalog-visual.spec.ts` + workflow `e2e-catalog-visual.yml` | — | 5 escenarios × 2 motores | — |
| Fotos autorizadas por color | **BLOCKED: LICENSING** | ADR §11: 0 de 205 acabados con foto en producción (2026-11-22) | Propietario | — | «Imagen pendiente» en la tienda |
| Códigos de color aprobados | **BLOCKED: propietario** | ADR §11, D-F12-5 | — | — | Chips muestran la muestra de la empresa o sólo el nombre |

**Observaciones sin cambio (decisiones del propietario):**

- **Portada del modelo en listas.** `public_model` devuelve `image_url` del modelo tal cual (`device_catalog.py:1827`),
  sin la compuerta de licencia que sí pasa una portada dentro de la galería de una variante. Según el ADR §11, en
  producción hay productos con la foto enlazada a sitios ajenos (incluido el CDN de un fabricante). El inventario
  nuevo informa el **host** de cada portada externa (`cover`). Reemplazarlas es decisión del propietario
  (`BLOCKED: LICENSING`).
- **Cabecera V3 con un nombre de tienda largo.** A 390 px en emulación móvil, un nombre de texto largo («Tienda visual de
  prueba») empuja el carrito fuera de la pantalla. Es la cabecera V3 del propietario y está fuera de este alcance
  (`PENDIENTE`, sin PR). La E2E usa un nombre corto.

## 2. Requisitos de la elección de color (fase 2)

Verificados en código y en navegador real (build de producción de Next, Django y PostgreSQL aislados, datos y fotos
sintéticos): `frontend/e2e/catalog-visual.spec.ts` (#485).

| # | Requisito | Código | Navegador (escenario) | Estado |
|---|---|---|---|---|
| 1 | Elegir un color cambia la variante al instante | `chooseOption` + `matchVariant` (`useNewLineConfigurator`) | C: chip `aria-checked`, resumen y precio de la variante | IMPLEMENTADO |
| 2 | Muestra las fotos de ese acabado | `variant.gallery` del servidor | C: sólo `negro1/2`, `plata1/2`, `azul1` según el color | IMPLEMENTADO |
| 3 | Galería y miniaturas se actualizan | `Gallery` (miniaturas `aria-pressed`; una sola foto = sin tira) | C: dos miniaturas en Negro y Plata, ninguna en Azul; vuelve a la principal al cambiar de color | IMPLEMENTADO |
| 4 | Conserva capacidad, SIM y región si hay variante compatible | `chooseOption` con preferencia | C: 256 GB conserva Azul; «Chip y eSIM · EE. UU.» se conservan de Negro a Plata y, en Azul (sin esa variante), cambian y se dice | IMPLEMENTADO |
| 5 | Precio y disponibilidad se actualizan | resumen y `ChoiceAnnouncement` | C: precio exacto y «En stock»/«Agotado» en cada paso; botón deshabilitado si está agotada | IMPLEMENTADO |
| 6 | Mantiene `?variante=` | `useVariantInUrl` | C: la dirección sigue a cada elección; recargar con `?variante=` restaura la elección | IMPLEMENTADO |
| 7 | Nunca muestra fotos de otro color | `CrossfadeStage` + regla pública | C: un `MutationObserver` registra cada cambio con el color marcado y las fotos en pantalla: ningún fotograma empareja un color con la foto de otro. B: la foto de otra empresa con el mismo slug nunca llega | IMPLEMENTADO |
| 8 | «Imagen pendiente» sin foto autorizada | `imagePending`, licencia verificada | C: Dorado (sin foto) y Verde (foto sin licencia verificada); E: modelo sin stock | IMPLEMENTADO |
| 9 | Móvil y escritorio | grid V4; caja de proporción fija | C a 1280 px; D a 390 px táctil (sin desborde, chips ≥ 44 px) | IMPLEMENTADO |

## 3. Revisión de experiencia (fase 4)

Respeta los tokens del frontend (V3 global; el bloque del configurador usa `v4.css`, ADR §4.3). El Manual de Marca V4
no está adoptado formalmente (`docs/black-dog-store-brand-master.md`): no se inventa marca ni se copia la identidad de
un fabricante.

| Aspecto | Hallazgo | Estado |
|---|---|---|
| Imagen grande y nítida | Caja 1:1 en móvil y 5:4 desde `sm`; `sizes` acotado (`ModelConfiguratorV4.tsx:246`); optimizador AVIF/WebP sólo para `/api/storefront/images/*` (`next.config.ts:126`) | Bien |
| Miniaturas | 72 px, `sizes="72px"`, diferidas (`loading="lazy"`, comprobado en E2E D), `aria-pressed` y «Ver imagen N de M» | Bien |
| Contraste del selector | Elegido con borde y peso, agotado tachado y discontinuo, nunca sólo color; el nombre del color se escribe junto al título | Bien (ahora también con rol `color` y tipo `text`, #485) |
| Proporción sin deformar | `object-fit: contain`; E2E D comprueba la proporción original 480×600 | Bien |
| Carga | Primera foto con prioridad; la siguiente `eager`; otras fotos de acabado sólo a tamaño de chip (≤ 96 px, E2E D) | Bien |
| Táctil | No se podía deslizar la foto | Corregido (#485) |
| Teclado y ARIA | Un tabulador por grupo, flechas, Inicio/Fin; foco visible; anuncio único y educado del cambio | Bien (E2E D) |
| Texto alternativo | Alt del acabado o «Modelo Color» del servidor | Bien (E2E C) |
| Cambio de acabado suave | Mismo acabado: fundido de 240 ms; otro acabado: sale al instante (D-C-1); movimiento reducido sin transición | Bien |
| Móvil, tableta, escritorio | Sin desborde a 390 px; revisado a 390, 768 y 1440 px, claro y oscuro (capturas fuera del repositorio) | Bien |
| Cabecera V3 con nombre largo | Ver §1, observaciones | Fuera de alcance |

## 4. Pruebas (fase 8)

`frontend/e2e/catalog-visual.spec.ts` (#485), autocontenida sobre una base recién migrada, en CI con
`.github/workflows/e2e-catalog-visual.yml` (Chromium y después WebKit):

- A · subir sin permiso: anónimo 401/403, sólo `products.view` 403, persona de otra empresa 404, color de otra empresa
  404. Archivos maliciosos: texto con nombre y tipo PNG, SVG con script (con su tipo y disfrazado de PNG), HTML con tipo
  PNG, cabecera PNG seguida de HTML, GIF → 400; más de 8 MB → 413; ninguno deja archivo. Políglota PNG+HTML: sólo píxeles
  recodificados, `image/png` con `nosniff`, sin el HTML.
- B · aislamiento entre empresas con el mismo slug de modelo; la API pública sólo trae `alt_text, height, is_demo,
  is_primary, url, view, width`.
- C · escritorio (Negro → Plata → Azul y lo de §2).
- D · móvil táctil (desborde, 44 px, proporción, deslizar, teclado, peso de imágenes).
- E · modelo sin stock.

Resultado local (Next `next start` en :3190, Django en :8190, PostgreSQL `catvis_e2e`): **Chromium 5/5, WebKit 5/5**.
En CI (workflow `E2E catalog visual`, sobre la cabeza de #485): Chromium 5/5 y WebKit 5/5. El primer intento se canceló
a los 30 min esperando un espejo de paquetes lento en `playwright install --with-deps`; el trabajo tiene ahora 45 min.
Backend completo de #484 (`Django tests on PostgreSQL`, 6 fragmentos): verde.
Backend: `test_catalog_photo_inventory` 13 pruebas; con `test_finish_images` y `test_finish_coverage`, 100 OK.
Frontend: 337 suites, 5436 pruebas; `tsc`, `lint` y `build` OK.

## 5. Inventario de fotos de sólo lectura (fase 3)

Comando (#484, cuando esté desplegado):

```
python manage.py catalog_photo_inventory --company <slug> [--json]
```

Sin desplegar nada, el mismo informe en SQL (una fila por modelo × acabado), en una transacción `READ ONLY` que termina
en `ROLLBACK`:

```
psql "$DATABASE_URL" --csv -v company=<slug> -f backend/scripts/catalog_photo_inventory.sql
```

Informa por modelo: nombre, slug, publicado, si viene del catálogo de referencia, capacidades, colores, SIM, regiones,
variantes (nuevas, seminuevas, publicadas, con stock) y dónde vive la portada (sólo el host si es externa); por acabado:
fotos, visibles en la tienda, sin verificar, por origen, con licencia escrita, principal y estado (`ok`, `demo_only`,
`pending_verification`, `missing`). No imprime personas, textos de licencia o atribución, direcciones de origen ni
direcciones de imágenes.

**Procedencia:** los campos existen (`StorefrontImage`, 0182); no hace falta añadir ninguno. Si se quisiera la fecha de
vencimiento de una licencia o el documento de la autorización, sería una propuesta aparte (`PROPUESTA`, no implementada).

## 6. Dependencias del propietario

1. Fotos por acabado con licencia demostrable (propias, de proveedor autorizado o de banco con licencia), subidas desde el
   panel con su procedencia y verificadas por una persona. Sin ellas, «Imagen pendiente» (`BLOCKED: LICENSING`).
2. Qué hacer con las portadas enlazadas a sitios ajenos (el inventario las lista por host).
3. Códigos de color aprobados (`BLOCKED: propietario`).
4. GO para desplegar #484 y #485 en una release futura (no entran en R18). Ejecutar el inventario en producción es una
   lectura: no necesita GO ni candado (AGENTS §10).
5. Cabecera V3 con nombres largos a 390 px, si se quiere abordar.

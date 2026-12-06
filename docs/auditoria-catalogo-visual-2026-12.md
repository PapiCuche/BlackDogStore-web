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
| Subir, reemplazar, editar, ordenar y quitar fotos de un acabado | IMPLEMENTADO | `finish_media.py:424` (`add_image`), `:456` (`replace_image`); `finish_media_views.py:58` (empresa y permiso), `:79` (subida, `POST`) | Ver = `products.view`, escribir = `products.manage`; empresa del contexto; modelo, foto o color ajenos = 404; tope `FINISH_IMAGE_MAX_PER_COLOUR` (`finish_media.py:72`) | `FinishUploadTest`, `FinishEditTest`, `FinishPermissionsTest` | `/admin/products/models/<id>` · «Imágenes por acabado» |
| Validación de archivos (decodificador decide el tipo; sólo PNG/JPEG/WebP de un fotograma; tope antes de leer; recodificado desde los píxeles) | IMPLEMENTADO · **pruebas en la ruta de acabados añadidas (#484)** | `storefront_media.py:75` (`read_upload`), `:96` (`_open`), `:154` (píxeles nuevos); `finish_media_views.py:90` (413); `next.config.ts:129` (`dangerouslyAllowSVG: false`) | — | antes sólo en la ruta de imágenes de la tienda (`test_storefront_media`); ahora también `test_catalog_photo_inventory.FinishUploadHardeningTest` y E2E A | — |
| Regla pública: la variante muestra sus fotos verificadas → las verificadas de su acabado → «Imagen pendiente»; nunca otro color ni la portada (salvo modelo sin color) | IMPLEMENTADO | `device_catalog.py:1514` (`variant_galleries`), `:1657` (`public_model`), `:1790` (sólo licencia verificada, propietario 2026-11-23); `finish_media.py:86` (dimensión de color, D-PRC-8), `:160` (`is_public`) | `GET /api/catalog/models/<slug>/`: `gallery`, `image_pending`, `finish_images` | `PublicFinishGalleryTest`, `CoverOnlyForAColourlessModelTest` | Ficha `/modelo/<slug>` |
| Configurador: elegir una opción conserva lo compatible y dice lo que movió; preferencia recordada | IMPLEMENTADO | `catalog-models.ts:542` (`chooseOption`), `:583` (`choiceOutcome`); `model-configurator.ts:259` | — | `storefront-v4-*.test.tsx`, E2E `storefront-v4-configurator` (simulado) | Ficha |
| `?variante=` (abre la variante en el primer HTML; `replaceState` al elegir; OpenGraph y JSON-LD con la foto de la variante) | IMPLEMENTADO | `model-configurator.ts:392`; `app/modelo/[slug]/page.tsx:60`, `:118` | Canónica sin parámetro | `storefront-v4-variant-url.test.tsx`, E2E `catalog-f12` | Ficha |
| Cambio de foto sin mostrar otro color (`CrossfadeStage`: otro acabado vacía la caja al instante; 1,2 s máximo de espera) | IMPLEMENTADO | `components/v4/CrossfadeStage.tsx:63`, `:32` | — | unitarias; **E2E C nueva** con observador de fotogramas | Ficha |
| «Imagen pendiente» en la misma caja, con nombre accesible | IMPLEMENTADO | `components/ImagePending.tsx:14`; `model-configurator.ts:289` | — | `finish-gallery.test.tsx`; E2E C y E | Ficha, carrito, checkout |
| Chips de color con miniatura del acabado → muestra → sólo nombre; nombre del color elegido junto al título | **PARCIAL → corregido en #485** (fusionado, `2b5f7fff`, sin desplegar) | Antes los chips miraban sólo el **tipo** `color` (`ModelConfiguratorV4.tsx:203` en `master`, `isColor = attribute.kind === "color"`), mientras servidor y `variantGallery` usan el **rol** primero (D-PRC-8). Ahora `isFinish = colourIds.includes(attribute.id)` (`ModelConfiguratorV4.tsx:211` en #485) | — | 2 pruebas nuevas en `finish-gallery.test.tsx` (rojas antes) | Ficha |
| Navegación táctil de la galería | **PENDIENTE → corregido en #485** (fusionado, `2b5f7fff`, sin desplegar) | Sólo las miniaturas cambiaban de foto. Ahora un deslizamiento horizontal sobre la foto pasa a la siguiente o anterior del mismo acabado (`SWIPE_MIN_PX = 40`, sin dar la vuelta; vertical = desplazar la página) | — | 2 pruebas nuevas (rojas antes); E2E D | Ficha (móvil y tableta) |
| Foto del carrito y del checkout = la de la ficha | IMPLEMENTADO | `device_catalog.variant_pictures` | — | `CartPictureTest`, E2E `catalog-f12` | Carrito, checkout |
| Fotos propias de una variante (galería de producto) con la misma compuerta de licencia | IMPLEMENTADO (IMG-GATE-01) | `product_media.py:183`; `device_catalog.py:1514` | `products.manage` | `test_product_images`, `PublicFinishLicenceTest.test_a_variants_own_pictures_are_gated_too` | Ficha del producto en el panel |
| Fotos individuales de seminuevos («esta foto es de este equipo exacto») | IMPLEMENTADO | `unit_media.py:93` (`public_photos_q`: atestada + foto propia + licencia verificada), `:125`, `:483` (`attest`) | Panel de equipos | `test_unit_photos` | Línea seminuevos de la ficha |
| Importar fotos por manifiesto, idempotente | IMPLEMENTADO | `management/commands/import_finish_images.py` | Comando; nunca marca una licencia como verificada | `test_finish_manifest` | — |
| Cobertura de acabados (`report_finish_coverage`, informe F4 `licensing`) | IMPLEMENTADO | `catalog_image_sources.py:208`, `:281` | `products.view` | `test_finish_coverage`, `LicensingReportTest` | «Fotos por acabado y licencias» |
| Inventario por modelo con opciones, variantes, publicación y procedencia | **PENDIENTE → #484** (fusionado, `2b5f7fff`, sin desplegar) | `catalog_photo_inventory` (comando) y `backend/scripts/catalog_photo_inventory.sql` | Sólo lectura, sin personas ni textos de licencia ni direcciones | `test_catalog_photo_inventory` (19, el archivo SQL ejecutado con `psql` y comparado columna a columna con el comando) | — |
| E2E autocontenida en CI (Chromium y WebKit) | **PENDIENTE → #485** (fusionado, `2b5f7fff`, sin desplegar) | `catalog-f12` exige la copia de la base de desarrollo y no corre en CI. Nueva `e2e/catalog-visual.spec.ts` + workflow `e2e-catalog-visual.yml` | — | 5 escenarios × 2 motores | — |
| Fotos autorizadas por color | **BLOCKED: LICENSING** | ADR §11: 0 de 205 acabados con foto en producción (2026-11-22) | Propietario | — | «Imagen pendiente» en la tienda |
| Códigos de color aprobados | **BLOCKED: propietario** | ADR §11, D-F12-5 | — | — | Chips muestran la muestra de la empresa o sólo el nombre |

**Portada del modelo sin compuerta de licencia — PARCIAL → corregido en #489 (revisión independiente de #488).**
Toda foto de un equipo pasa la regla del propietario del 2026-11-23 (sólo un archivo subido a la tienda con la licencia
verificada) salvo la **portada del modelo**, que salía tal como se guardó:

- Origen: `public_model` (ficha, `device_catalog.py:1827`) y la lista pública (`device_catalog_views.py:139`) devuelven
  `ProductModel.image_url` sin mirar la licencia; la portada sólo pasa la compuerta dentro de la galería de una variante
  de un modelo sin color (`variant_galleries`).
- Dónde se ve: tarjetas del catálogo V3 (`CatalogModels.tsx:105`) y de la portada V4 (`HomeV4.tsx:110`–`120`), vista
  previa al compartir (`app/modelo/[slug]/page.tsx:62`), JSON-LD `ProductGroup.image` (`structured-data.ts:257`) y la
  galería de un modelo sin línea que mostrar (`ModelConfiguratorV4.tsx:760`).
- El panel acepta cualquier dirección externa como portada: `_claim_cover` (`device_catalog.py:320`–`331`) llama a
  `storefront_media.claim`, que no comprueba lo que no es una imagen de la tienda (`storefront_media.py:323`–`325`).
- Una portada subida a la tienda sin licencia verificada se mostraba sin rótulo (como foto propia).
- Producción (lectura del 2026-12-04, §5): las portadas externas apuntan a `store.storeimages.cdn-apple.com` (95),
  `images.openai.com` (19), `flexmobile.ca` (6), `www.apple.com` (6) y `cdsassets.apple.com` (1).

Corrección (#489, PR propio sobre `master` con #485, abierto, sin desplegar): la portada sigue la misma regla que las fotos de
acabado. El servidor la manda (`image_url`) sólo si es un archivo de la propia empresa con la licencia verificada, y
`image_is_demo: true` si es un recurso demostrativo; si no, `''` y cada superficie muestra su marcador. La vista previa al
compartir cae al logotipo de la tienda (el valor por omisión del sitio), nunca a otra foto; el JSON-LD nunca lleva un
recurso demostrativo. El panel sigue guardando cualquier portada (una dirección de referencia puede quedarse mientras se
consigue la licencia) y dice si la tienda la muestra (`cover_public`) y cómo hacerlo: «Usar como portada del modelo»
sobre una foto verificada de una variante. Al desplegarse, las portadas externas de producción dejan de verse hasta que
se reemplacen (GO propio).

**Dirección de otro host con nuestra ruta — corregido en #489 (segunda revisión).** `managed_public_id`
(`storefront_media.py:262`) encuentra `/api/storefront/images/<id>` en cualquier parte de la dirección; lo necesitan el
barrido y las comprobaciones de propiedad. Pero se usaba también para decidir qué sirve la tienda, así que
`https://otro-host/api/storefront/images/<id verificado>` pasaba por «nuestra» y se servía tal cual, no sólo como
portada sino también como foto de acabado, foto propia de una variante o miniatura del chip (esto ya ocurre en
`master`). En #489 la tienda sirve sólo la ruta propia al principio de la dirección (`shop_public_id`) y siempre la
dirección canónica (`shop_address`). El inventario (#484) clasifica igual: esa dirección es `external <host>`.

Verificación de #489 (dos hallazgos más, corregidos en #489): el panel ya no **guarda** como portada una imagen de la
tienda escrita con un dominio delante (cualquier dominio, también el propio: 400 con un mensaje que explica cómo
elegirla; producción tenía 0 filas así); la que empieza por la ruta propia se guarda en su forma canónica. Y el
informe de salud de imágenes (`image_health`) lee lo que la tienda sirve como la tienda: la portada ya no figura como
«sin verificar pero visible» y nuestra ruta bajo otro host es un enlace externo de ese host.

**Observación sin cambio:**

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
| Imagen grande y nítida | Caja 1:1 en móvil y 5:4 desde `sm`; `sizes` acotado (`ModelConfiguratorV4.tsx:237` en `master`); optimizador AVIF/WebP sólo para `/api/storefront/images/*` (`next.config.ts:126`) | Bien |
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
Backend: `test_catalog_photo_inventory` 19 pruebas (incluida la ejecución del archivo SQL con `psql` y la prueba de que la
transacción READ ONLY rechaza una escritura). Frontend: 337 suites y 5441 pruebas en #485; `tsc`, `lint` y `build` OK.
Portada (#489): `test_cover_licence_gate` (10), Jest `cover-licence-gate*.test.tsx` (10) y escenario F de la E2E
(Chromium y WebKit).

## 5. Inventario de fotos de sólo lectura (fase 3)

Comando (#484, en `master` desde `2b5f7fff`; en producción cuando se despliegue):

```
python manage.py catalog_photo_inventory --company <slug> [--json]
```

Sin desplegar nada, el mismo informe en SQL (una fila por modelo × acabado), en una transacción `READ ONLY` que termina
en `ROLLBACK`; un slug desconocido es un error, nunca un informe vacío:

```
psql "$DATABASE_URL" --csv -v company=<slug> -f backend/scripts/catalog_photo_inventory.sql
```

En producción (prod-02), con la sesión también de sólo lectura:

```
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' blackdog-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" --csv -v company=<slug> -f -' \
  < backend/scripts/catalog_photo_inventory.sql
```

**Resultado en producción** (lectura de la sesión principal, 2026-12-04, empresa piloto): 52 modelos, 30 publicados;
**205 acabados, los 205 `missing`** (ninguna foto por acabado); portadas externas: `store.storeimages.cdn-apple.com` 95,
`images.openai.com` 19, `flexmobile.ca` 6, `www.apple.com` 6, `cdsassets.apple.com` 1 (§1).

Informa por modelo: nombre, slug, publicado, si viene del catálogo de referencia, capacidades, colores, SIM, regiones,
variantes (nuevas, seminuevas, publicadas, con stock) y dónde vive la portada (sólo el host si es externa); por acabado:
fotos, visibles en la tienda, sin verificar, por origen, con licencia escrita, principal y estado (`ok`, `demo_only`,
`pending_verification`, `missing`). No imprime personas, textos de licencia o atribución, direcciones de origen ni
direcciones de imágenes.

**Portadas que oculta #489 (CATALOG-COVER-GAP).** `catalog_hidden_covers` lista, en CSV y por prioridad de reemplazo,
cada portada que la tienda deja de mostrar: nivel (`modelo`; `variante` o `acabado` sólo si las oculta la regla del host
de #489), modelo, color, publicado, origen (host o «subida al panel»), estado de licencia, tipo de archivo, unidades en
stock y vendidas en 90 días (Kardex: ventas menos anulaciones y devoluciones). Prioridad 1 = publicado con stock o
ventas, 2 = publicado, 3 = el resto. El resumen en español sale por `stderr`. Sólo lectura (transacción `READ ONLY`);
no imprime personas, textos de licencia ni direcciones. Importa sólo lo que producción ya tenía antes de #489, así que
corre hoy sin desplegar, pasado por `manage.py shell` (en la raíz de este repositorio, en el Mac):

```
{ cat backend/store/management/commands/catalog_hidden_covers.py
  printf '\nfrom django.core.management import call_command\ncall_command(Command(), company="black-dog-store")\n'
} | ssh -i ~/.ssh/blackdogstore_prod_ed25519 -o IdentitiesOnly=yes deploy@56.127.0.236 \
  'cd /srv/blackdogstore && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T \
   -e PGOPTIONS="-c default_transaction_read_only=on" backend python manage.py shell -v 0' \
  > portadas-ocultas-489.csv
```

Desplegado este comando: `docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend
python manage.py catalog_hidden_covers --company black-dog-store > portadas-ocultas-489.csv`.

**Procedencia:** los campos existen (`StorefrontImage`, 0182); no hace falta añadir ninguno. Si se quisiera la fecha de
vencimiento de una licencia o el documento de la autorización, sería una propuesta aparte (`PROPUESTA`, no implementada).

## 6. Dependencias del propietario

1. Fotos por acabado con licencia demostrable (propias, de proveedor autorizado o de banco con licencia), subidas desde el
   panel con su procedencia y verificadas por una persona. Sin ellas, «Imagen pendiente» (`BLOCKED: LICENSING`).
2. Reemplazar las portadas enlazadas a sitios ajenos (el inventario las lista por host) por fotos con licencia, y el GO
   para desplegar #489 (con él dejan de verse hasta reemplazarlas).
3. Códigos de color aprobados (`BLOCKED: propietario`).
4. GO para desplegar #484, #485 y #489 en una release futura (no entran en R18). Ejecutar el inventario en producción es una
   lectura: no necesita GO ni candado (AGENTS §10).
5. Cabecera V3 con nombres largos a 390 px, si se quiere abordar.

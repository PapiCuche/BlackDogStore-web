# ADR — Catálogo maestro de referencia de fabricantes (CATALOG-REFERENCE-01)

Estado: **APROBADO por el propietario (orden «FASE 1 AMPLIADA», 2026-11-20). PR A–F en master `33513cc2`; PR G (cierre) en rama. Sin desplegar. (PR B: §4.1; PR C: §4.2; PR D: §4.3; PR E: §4.4; PR F: §4.5; PR G: §4.6; release: §7.)**
Fecha: 2026-11-20. Base: master `d34df6b`.

## 1. Requisito

El propietario pidió un catálogo completo y administrable de iPhone, con:
- modelos y generaciones;
- capacidades y colores oficiales de cada modelo;
- configuraciones SIM, regiones y números de modelo.

Debe servir de base común a la tienda web, al panel y a la caja. Su objetivo es dejar de crear a mano modelos y variantes para cada venta.

Además:
- cada empresa activa, oculta y personaliza lo que vende;
- el maestro nunca se convierte en stock.

## 2. Excepción a AGENTS.md §2 (SaaS)

AGENTS.md §2 prohíbe «Apple/iPhone» en código global. Con esta orden, el propietario aprueba una excepción acotada, que AGENTS.md recoge desde ahora:

- **Qué entra:** un **catálogo de referencia de fabricantes**, con **datos factuales** verificados en fuentes oficiales: modelos, generaciones, capacidades, colores, SIM, regiones y números de modelo.
- **Dónde vive:** archivos de datos versionados en `backend/catalog_reference/`, fuera de `backend/store/`. Es uno por fabricante y familia, con un esquema común, así que otro fabricante se añade con otro archivo.
- **El motor no nombra nada.** El validador (PR A), el importador y los servicios del catálogo (PR B en adelante) no contienen nombres de fabricante, modelo ni color. Cada PR añade su módulo al test guardián: `NoVocabularyInValidatorTest`, del mismo estilo que `NoVocabularyInCodeTest`.
- **Qué no entra:**
  - precios, stock ni disponibilidad;
  - imágenes;
  - textos comerciales y garantías;
  - nada propio de la tienda piloto.
- **Prueba mínima intacta:** una empresa que no importa el catálogo no ve nada de él. Importarlo crea el modelo, sus opciones y su paleta, todo **oculto**, y nunca crea variantes vendibles, stock ni unidades.

## 3. Decisiones (la orden del propietario resuelve las abiertas en la auditoría)

| ID | Decisión |
|---|---|
| D-REF-1 | Se aprueba la excepción del §2. |
| D-REF-2 | Alcance: **todas** las generaciones documentadas por Apple hasta noviembre de 2026. Primero las comercialmente relevantes y después el histórico. Cada modelo lleva `completeness` (`complete` / `partial` / `pending_review`). Mientras quede alguno sin verificar no se habla de «todos los iPhone». |
| D-REF-3 | Colores: el maestro guarda el nombre oficial en inglés y en español (es-419 si existe; si no, es-ES). La empresa puede cambiar la etiqueta comercial (`VariantOption.label`). Ambas quedan unidas por `reference_key`, así que una reimportación no duplica opciones renombradas. |
| D-B-1 | El importador crea **sólo** modelo, opciones y paleta, nunca variantes (`Product`). Las variantes nacen bajo demanda: «Crear variante» del panel o la llegada de un equipo en caja (PR F). |
| D-C-1 | Imágenes, por orden de prioridad: fotos propias, material autorizado por proveedor o distribuidor, banco con licencia comercial y, por último, recurso demostrativo identificado como tal. **Ninguna imagen entra al repositorio** (AGENTS §9). Se suben desde el panel con procedencia y licencia. No se copian imágenes de apple.com ni se recolorea una foto. Si falta la del acabado, se muestra un marcador neutro «Imagen pendiente», nunca la de otro color. |
| D-D-1 | Variantes enlazables con `?variante=` y canonical al modelo: la variante se puede enlazar sin generar contenido duplicado. |
| D-D-2 | «Bajo pedido» sólo se muestra cuando ya existe una oferta comprable (DC3). La disponibilidad de un proveedor nunca se presenta como stock propio. |
| D-F-3 | La unidad recibida guarda su proveedor (campo nulo y aditivo, PR F). |
| D-F-1/2 | Se definen en PR F con su ADR corto. La variante creada en caja respeta DEC-CATALOG-VARIANT-DRAFT-01: no se publica en la web sin autorización. |

## 4. Modelo de datos (PR B y C; todo aditivo)

**Plataforma** (sin `company`; los tenants sólo los leen; los escribe únicamente el comando de carga, con auditoría):
- `ReferenceModel`: `key` único, fabricante, familia, línea, generación, fecha de anuncio, orden, `completeness`, `sources`, `verified_at`, `dataset_version`.
- `ReferenceOption`: modelo, `role` (el mismo vocabulario que `VariantAttribute.ROLE_*`), `key`, etiquetas y orden.
- `ReferenceModelNumber`: número de modelo, SIM y regiones. Define qué pares SIM × región existen.

**Empresa:**
- `ProductModel.reference_key` y `VariantOption.reference_key`, con `db_default=''` y únicos parciales por empresa;
- `ModelOptionExclusion` para los pares imposibles. Un modelo sin exclusiones se comporta exactamente como hoy.
- `ModelFinishImage`: galería por modelo y color.
- Procedencia y licencia en `StorefrontImage`.

Se descartó una «empresa de referencia» oculta: rompería el aislamiento entre empresas y metería filas `Product` en Kardex, en la tienda y en el barrido de imágenes.

### 4.1 Decisiones de implementación de PR B (2026-11-20)

| ID | Decisión |
|---|---|
| D-PRB-1 | **SIM y región.** El archivo no trae una lista de regiones propia: cada entrada `sim` dice qué configuración existe en qué regiones, con el texto de Apple. Por eso: una `ReferenceOption` de rol `sim` por cada `sim.key` del modelo (etiqueta en español = `label_es` de la entrada, p. ej. «nano-SIM y eSIM», «Solo eSIM»; si el archivo no la trae, la clave en palabras; los textos exactos de configuración en `official.config`); una de rol `region` por cada grupo de regiones, que es el texto de `regions` hasta el primer paréntesis (lo demás cita la fuente; «default (other countries…)» → «default»), con clave derivada (`catalog_reference.region_key`: slug, recortado a 64 con un hash cuando es más largo), etiqueta en español = `region_label_es` de la entrada (p. ej. «Internacional (otros países)», «EE. UU. y Puerto Rico»; si falta, el texto del archivo recortado a 60) y los textos completos en `official.regions`. `label_es` y `region_label_es` son opcionales en el esquema, deben ser texto no vacío si están, y dentro de un modelo una misma SIM o un mismo grupo de regiones se escribe igual; el archivo de iPhone los lleva en todas las entradas (lo prueba un test). Las claves no dependen de esas etiquetas: cambiarlas no rompe enlaces ni reimportaciones, y una opción que la empresa ya renombró no se toca. Cada entrada `sim` es un par SIM × región que **existe**; `ReferenceModel.sim_entries` guarda las entradas tal cual con su `region_key`. |
| D-PRB-2 | **Números de modelo.** `ReferenceModelNumber` guarda número y texto de regiones, sólo como referencia: el dataset v1 no une un número con una entrada SIM, así que los pares los define `sim_entries` (no el número de modelo, como decía el §4). |
| D-PRB-3 | **Exclusiones.** Al importar, cada par SIM × región del modelo que no está en `sim_entries` se guarda como `ModelOptionExclusion` (par ordenado, por empresa y modelo). Capacidad × color: el dataset no trae exclusiones, no se crea ninguna. `check_variant` las rechaza (`combination_excluded`) también en lecturas parciales que nombran las dos opciones; `payload` no ofrece esas combinaciones y añade `excluded_pairs` **sólo** si el modelo tiene alguna. La consulta de la paleta lleva un `EXISTS` y los pares se leen sólo si hay: un modelo sin exclusiones hace las mismas consultas que antes. |
| D-PRB-4 | **Retirada.** La carga nunca borra: lo que salió del archivo (modelo, opción o número del mismo fabricante y familia) queda `in_dataset=False`, se informa como candidato a retirar y el importador deja de ofrecerlo; si vuelve al archivo, vuelve a `True`. |
| D-PRB-5 | **Estados de la vista previa.** `new` / `reused` / `conflict` / `pending_review`. Conflicto (nunca se aplica; `apply` responde 400 `conflict` y no escribe nada): un modelo o una opción con el mismo nombre que ya están unidos a **otra** referencia, un alias de proveedor con ese texto, un atributo con el nombre del rol pero sin el rol, dos referencias que caerían en una misma opción. `pending_review` = `completeness` distinta de `complete`: sólo se aplica con la clave en `approve` (si no, 400 `approval_required`). |
| D-PRB-6 | **Reutilizar y unir.** Modelo: por `reference_key` y, si no, por nombre plegado (`model_name_holder`); entonces sólo se le escribe `reference_key`. Opción: por `reference_key` y, si no, por etiqueta plegada como compara `create_option` (capacidad también «256GB» / «1 TB»); entonces sólo se le escribe `reference_key`. Nombre, etiqueta, muestra, precio, fotos, publicación y variantes de lo existente no se tocan. La paleta de un modelo reutilizado sólo crece (`add_to_palette`, o `set_palette` si no tenía); sus variantes que no encajen se informan, nunca se reescriben. |
| D-PRB-7 | **Atributos.** Por rol; capacidad por nombre y color por tipo como en la lista pegada; si falta, se crea con el nombre del rol («Capacidad», «Color», «SIM», «Región»). Un color nuevo lleva la muestra neutra de `catalog_proposal`. |
| D-PRB-8 | **Permisos y contrato.** Ver y previsualizar = `products.view`; aplicar = `products.manage` (no crea variantes, así que no pide `inventory.adjust`). Huella, `Idempotency-Key` y candado de empresa son los de `catalog_proposal` (helpers compartidos `request_fingerprint`, `replay`). Las tablas de plataforma sólo las escribe el comando, con `AdminAuditLog` sin empresa ni actor y `source: command`. |
| D-PRB-9 | **Revisión independiente de #371 (2026-11-20).** (1) El candado de empresa de `catalog_reference_import.apply` y de `catalog_proposal.apply` es `select_for_update(no_key=True)` (como `import_services`): con `FOR UPDATE`, una pantalla que bloqueaba un modelo y luego escribía una fila que apunta a la empresa (auditoría, `FOR KEY SHARE`) se trababa con la importación que esperaba ese modelo (deadlock reproducido; ahora con prueba de dos hilos). (2) La paleta leída sin el candado del modelo se escribe con `expected_option_ids`: si alguien la guardó entre medio, 409 `stale` y no se escribe nada; la paleta sólo crece. (3) Dos referencias nunca toman la misma opción existente: dentro de un plan, la segunda que llegue por etiqueta a una opción ya tomada (o unida a otra referencia) es conflicto. (4) La vista previa avisa cuando un modelo reutilizado con variantes recibe un rol que su paleta no tiene (quedarán «incompleta» y las nuevas deberán llevarlo). (5) En `payload`, una variante que ya es una combinación excluida no cuenta en `existing`: va en `summary.excluded_existing` (sólo si el modelo tiene exclusiones), y `existing` + `valid_without_variant` = `combinations`. (6) El validador exige UNA etiqueta en español por clave en todo el archivo (color, SIM y grupo de regiones, agrupado con el mismo `region_key` del cargador); en los datos, el negro de iPhone 7 y 7 Plus pasa a «Negro» (las cadenas oficiales «Negro mate» se conservan). (7) «Cero cambios» en una segunda aplicación significa cero filas de catálogo (modelos, atributos, opciones, paleta, exclusiones y enlaces): la aplicación sí deja su propia fila de auditoría `catalog_reference_applied`, a propósito. |

### 4.2 Decisiones de implementación de PR C (2026-11-20)

| ID | Decisión |
|---|---|
| D-PRC-1 | **Galería por acabado.** `ModelFinishImage` (migración aditiva `0182_catalog_finish_images`): empresa, modelo, opción de color, dirección de la imagen, texto alternativo, ancho, alto, orden, principal (una por modelo y color, único parcial), quién la subió. Su `save()` exige una sola empresa, una opción de la dimensión de color (D-PRC-8) y, si el modelo tiene paleta, un color de esa paleta (sólo al colocarla: un color que sale después de la paleta conserva sus fotos). Escritor único: `store/finish_media.py`. El color de otra empresa responde 404. |
| D-PRC-2 | **Procedencia en `StorefrontImage`.** `source_kind` (`own_photo` · `supplier_authorized` · `licensed_stock` · `demo` · `unknown`, `db_default='unknown'` para lo ya subido), `source_url`, `license`, `attribution` (`db_default=''`), `license_verified_by` y `license_verified_at` (nulos). Es del archivo, no del hueco. Subir a un acabado exige el origen (nunca `unknown`) y el texto de la licencia o autorización salvo foto propia; `source_url` es opcional, http/https y nunca una dirección de nuestras imágenes (el barrido no lee los campos de `StorefrontImage`). Cambiar la procedencia borra la verificación. Verificar = `PATCH … {"license_verified": true}`, queda quién y cuándo, auditado. |
| D-PRC-3 | **Regla pública** (`device_catalog.public_model`). Cada variante trae `gallery` e `image_pending`: sus fotos (su galería o, si no tiene, su dirección propia anterior a las galerías) → si no, las de su acabado → si no, vacía e `image_pending: true`. Nunca la foto de otro color ni la portada del modelo (que sigue para listas, para un modelo sin variantes y para uno sin color, D-PRC-8). `finish_images` = color → fotos, sólo de colores que tiene alguna variante pública. De la procedencia sólo sale `is_demo`; la tienda rotula ese recurso «Imagen referencial». Dos consultas fijas. `images` e `image_url` no cambian. |
| D-PRC-4 | **API del panel** `/api/admin/catalog/models/<id>/finish-images/` (lista por color con `image_pending`, subir multipart), `<imagen>/` (texto, principal, procedencia, verificación, quitar) y `order/`. Ver = `products.view`, escribir = `products.manage`; empresa del contexto; modelo o imagen ajenos = 404. Bloquea sólo la fila del modelo. Tope por acabado: `FINISH_IMAGE_MAX_PER_COLOUR` (12). Quitar la última referencia borra el archivo con el barrido de siempre. |
| D-PRC-5 | **Informe F4** (`GET /api/admin/catalog/image-sources/`) añade `licensing`: acabados sin fotos (color de la paleta o de una variante activa; se nombran hasta 200) y subidas mostradas en el catálogo según su origen (`unknown_source`, `unverified_license` = con origen, no foto propia y sin verificar, `demo`). Sólo lectura, consultas fijas. |
| D-PRC-6 | **Frontend.** `variantGallery` usa `variant.gallery` del servidor y aplica la misma regla con una respuesta antigua; ya no cae a `model.image_url`. V4 y V3 dibujan `ImagePending` («Imagen pendiente», un nombre accesible, tokens del tema, dentro de la caja de la foto: sin salto de diseño). |
| D-PRC-8 | **Dimensión de color (decisión del coordinador tras la revisión de #372).** El color de una empresa es su atributo con el rol `color`; si no tiene ninguno, sus atributos del tipo (`kind`) `color` (producción conserva su atributo de color con el rol `other` desde `0165`: no debe empeorar). La misma regla en todas partes (`finish_media.colour_attribute_ids`): colocar una foto, la lista del panel, la página pública, el informe F4 y `variantGallery` del frontend. La portada sólo puede aparecer en la galería de una variante de un modelo **sin color**: ninguna de sus variantes (publicada o no, de cualquier línea) tiene opción de un atributo con el rol `color` **o** el tipo `color` (difieren sólo por capacidad o SIM); esa portada no es la foto de otro color. Esta condición es más amplia que la dimensión de color a propósito (re-revisión de #372): un modelo que usa un atributo de color antiguo (`kind=color`, rol `other`) en una empresa que ya tiene otro con el rol `color` nunca cae a la portada, muestra «Imagen pendiente». El frontend aplica la misma condición. Revisión de #372, además: el color y la paleta se comprueban sólo al colocar la foto (la empresa siempre), así que cambiar después el rol o el tipo de un atributo no rompe editar, reordenar ni quitar; la lista del panel sigue mostrando esas fotos con `not_colour: true` y una escritura rechazada responde 400, nunca 500. El barrido de referencias ya no lee los campos de `StorefrontImage` (un identificador en `source_url` no retiene otra imagen). |
| D-PRC-7 | **Fuera de PR C:** carga masiva por nombre de archivo `modelo__color` (opcional en el plan; se prioriza la corrección); pantallas del panel para subir fotos de acabado (PR E); imagen por variante en el JSON-LD (PR D). Las fotos de prensa de fabricantes siguen `BLOCKED: LICENSING`: el sistema funciona entero con «Imagen pendiente». |
| D-PRC-9 | **Créditos visibles CC BY / CC BY-SA (R25 IMAGE-CREDITS-01, 2026-12-17; D-PRC-6 ya estaba usado).** `store/image_credits.py` reconoce la licencia escrita con una lista cerrada: CC BY y CC BY-SA, versiones 2.0, 2.5, 3.0 y 4.0 (mayúsculas, espacios, guiones —también los tipográficos—, con o sin el prefijo «CC» y los nombres largos en español o inglés, como «Attribution-ShareAlike 4.0 International»; si sigue la dirección de la licencia, debe ser la de esa misma licencia en creativecommons.org). La dirección de la licencia que ve el público se construye desde la lista, nunca se copia de lo escrito. **Crédito** (`credit`, `null` si no hace falta) sólo para una foto que la tienda ya muestra (licencia verificada por una persona): `{author_text, license_name, license_url, source_url, share_alike}`; `author_text` es la atribución tal como se escribió (incluye la adaptación), `source_url` sólo http/https. Va junto a `is_demo` en `finish_images`, `gallery` de cada variante e `images` de `/api/products/`; la portada lo lleva como `image_credit` sólo cuando existe. En `/api/v1/` (app móvil) cada imagen AÑADE `credit` (nulo si no hace falta) y conserva todas sus claves. CC0, foto propia, autorización de proveedor y Unsplash: sin crédito (el crédito de cortesía de Unsplash queda fuera). **Guarda:** `finish_media.apply_provenance` (acabados y galería propia de una variante) rechaza verificar una licencia de la familia Creative Commons de atribución (detección a prueba de fallos: «CC BY…», «Creative Commons», una dirección de creativecommons.org, «BY-SA 4.0» suelto o los nombres largos seguidos inmediatamente de la versión o de CompartirIgual/NoComercial/SinObraDerivada; una mención explícita de CC BY cuenta aunque el texto nombre también dominio público o CC0; «cc» suelto, «by 2/2026» o «reconocimiento de marca … 2.0» no cuentan) atribución sin autor (`attribution`) o sin dirección de origen (`source_url`), y rechaza siempre las formas NC/ND (la tienda es uso comercial y adapta las fotos) y las no reconocidas (otra versión, adaptaciones nacionales, «Creative Commons» a secas), con el mensaje bajo su campo; subir y editar siguen igual y nada se verifica solo. Un archivo CC de atribución que no se puede acreditar no se muestra aunque se hubiera verificado antes (`image_credits.blocks_shop`, en `shop_states`, `is_public` y el informe de cobertura `verified_photo`); el panel dice por qué (`hidden_reason`). La ficha del modelo y la del producto muestran el crédito bajo la foto mostrada; las tarjetas y listas enlazan desde el pie a `/creditos-imagenes`, que lee `GET /api/storefront/image-credits/` (empresa del Host, nunca del cliente; consultas fijas). La lista es lo que la tienda sirve: las variantes nuevas que vende (`company_storefront_products`, la fuente de `/api/products/`), aunque su modelo no esté publicado, y las portadas de los modelos publicados; enlaza a la ficha sólo si el modelo está publicado y, si no, nombra la variante. El panel avisa antes de verificar. Nada de esto verifica, publica ni cambia licencias existentes. |

### 4.3 Decisiones de implementación de PR D (2026-11-20)

| ID | Decisión |
|---|---|
| D-PRD-1 | **V3 / V4: el configurador premium en la ficha pública, sólo en su bloque.** `/modelo/<slug>` (la tienda en V3) pinta el configurador de la vista previa (`ModelConfiguratorV4`) dentro de `data-design="v4" data-v4-scope="block"`, con Montserrat aplicada por clase (`app/fonts/montserrat-v4.ts`, compartida con `app/v4/layout.tsx`). Es seguro porque **todas** las reglas de `v4.css` empiezan por `[data-design="v4"]` (lo comprueba `storefront-v4-route.test.tsx`): cargar la hoja en la ruta no cambia nada fuera del bloque. La cabecera, el pie y las demás páginas siguen en V3; `globals.css` no se toca. El Manual V4 sigue sin adoptarse para todo el sitio y `/v4` sigue siendo la vista previa sin indexar; el interruptor por empresa (P2 · F5a) no cambia. Identidad: la del Manual V4 de Black Dog Store (negro, blanco cálido de la marca, dorado sólo como acento, Montserrat), con la claridad de elección de un configurador de fabricante pero sin copiar su identidad visual. Los colores salen de `--brand-*` de cada empresa, nunca escritos. |
| D-PRD-2 | **Tema.** En la vista previa la V4 es siempre clara. En la ficha pública el bloque **sigue el tema del visitante**, porque la cabecera y el pie de la V3 lo siguen: un bloque claro dentro de una página oscura rompía la página. En oscuro usa los neutros del manual desde los colores oscuros de cada empresa (`--brand-background`, `--brand-surface`, `--brand-text`) y los estados de la V3 oscura. Contraste medido en `contrast.test.ts` (texto 4,5:1, foco y bordes 3:1, botón y estados), para el piloto y para una empresa sin configurar. |
| D-PRD-3 | **Elección (`chooseOption`).** Se puede elegir cualquier opción que tenga alguna variante, aunque no exista con lo ya elegido (un color que sólo existe en otra capacidad). Lo demás se conserva mientras exista una variante con ello (la capacidad se conserva aunque en ese color esté agotada: compatible no es disponible); si no, pasa a la opción **más cercana** que se pueda comprar, si no a la más cercana que exista (a igual distancia, la menor). Lo que se movió solo se dice: visible bajo los selectores y en la región `aria-live` educada, junto con la variante, el precio y la disponibilidad («Capacidad cambió a 512 GB: 128 GB no está disponible en Rojo.»). El resultado es siempre una variante existente: un par imposible (exclusiones SIM × región de PR B) nunca se alcanza. Una opción que ninguna variante nueva tiene (p. ej. una que sólo trae un seminuevo) se ve deshabilitada y las flechas la saltan. Grupos de radios con una sola parada de tabulación, flechas, Inicio/Fin y foco visible (ya en V4). |
| D-PRD-4 | **Exclusiones en la API pública: no hacen falta.** La ficha sólo ofrece combinaciones de variantes publicadas, así que un par excluido sin variante no se puede elegir. `excluded_pairs` sigue sólo en la paleta del panel. Una variante antigua que ya cae en un par excluido sigue vendible (DEC-CATALOG-PALETTE-01) y la ficha la muestra. **Sin cambios de backend en PR D.** |
| D-PRD-5 | **Disponibilidad (D-D-2).** «Bajo pedido» sólo con una oferta comprable (`availability: supplier` **y** `on_order`); sin oferta, «Agotado» y nada que comprar, nunca «En stock». El plazo de entrega sólo si el dato lo trae («Bajo pedido — entrega en 5 días»); sin él, «Bajo pedido» a secas, nunca un plazo inventado. Botón: «Agregar al carrito» (stock propio), «Pedir bajo pedido» (oferta) o «Agotado» deshabilitado. La garantía sólo si la empresa la configuró; las características son la descripción del modelo. |
| D-PRD-6 | **Foto (regla de PR C).** La foto principal es la del acabado elegido (`variant.gallery`), con sus miniaturas; sin foto, «Imagen pendiente» al instante, nunca la de otro color. Transición (`CrossfadeStage`): la foto anterior se queda hasta que la nueva carga y la nueva aparece encima (240 ms; sin animación con movimiento reducido); si no carga en 1,2 s se muestra igual, para no dejar el color anterior; sólo la entrante tiene nombre accesible. Una caja de proporción fija para foto, marcador o inicial: elegir no mueve la página. Rendimiento: `next/image` con `sizes` y el optimizador existente (AVIF/WebP); prioridad sólo para la primera foto (la del HTML del servidor), la siguiente carga en el acto (`eager`) y las miniaturas en diferido; sólo se piden las fotos del acabado elegido. |
| D-PRD-7 | **Dirección y SEO (D-D-1).** `?variante=<slug de la variante>`; el servidor la compara con los slugs del modelo y abre esa variante ya en el primer HTML (lo demás se ignora). Al elegir, `window.history.replaceState` (integrado en el router de Next 16): sin entrada nueva, sin desplazamiento y sin pedir la página otra vez, que `router.replace` sí haría en una página dinámica. Si el servidor no pudo leer el modelo, el navegador lee `?variante=` al cargarlo. La canónica sigue siendo `/modelo/<slug>`. JSON-LD: `ProductGroup` con un `Product`/`Offer` por variante nueva, cada uno con su dirección `?variante=` y la imagen de la galería que resolvió el servidor (la de su acabado; la portada sólo en un modelo sin color, D-PRC-8), nunca la foto de otro color. El sitemap no cambia (sólo modelos, sin `?variante=`). |
| D-PRD-8 | **Resumen fijo.** En escritorio el resumen ya no se pega al borde inferior: subía sobre las opciones y tapaba los colores en una pantalla de 900 px (lo detectó la prueba nueva). Queda en su sitio y lo que acompaña la elección es la foto (columna izquierda fija). Cambia también la vista previa `/v4`. |
| D-PRD-9 | **Retirado.** El marcado V3 de la ficha (`VariantPicker`, `UsedUnitCard` y la instantánea «la V3 no cambia ni un nodo») deja de existir: `ModelDetail` es ahora el bloque. Las pruebas que pintaban la ficha V3 pintan el bloque. Volver atrás es revertir los commits de PR D (sin migración). |
| D-PRD-11 | **Revisión independiente de #373 (2026-11-20).** (1) **D-C-1:** la transición entre fotos sólo ocurre dentro de un mismo acabado (otra miniatura). Al cambiar de color (`finishKey` = la opción de color de la variante, D-PRC-8) la foto del color anterior sale **al instante** y la caja muestra una superficie neutra (sin foto y sin «Imagen pendiente») hasta que carga la nueva: ningún fotograma muestra el color anterior con el nuevo elegido, con o sin movimiento reducido. (2) **Atrás:** la variante de partida sale de `useSearchParams` (la de la petición en el servidor, la dirección en el navegador) si es una variante del modelo; si no, la del servidor. Así, volver con «Atrás» tras un `replaceState` abre la que dice la dirección. (3) **JSON-LD:** `Product.image` sólo lleva fotos subidas desde el panel que no son demostrativas; lo que la ficha rotula «Imagen referencial» no se presenta como el producto. (4) **Vista previa al compartir:** con `?variante=` de una variante del modelo, OpenGraph lleva su propia foto (misma regla que el JSON-LD) o ninguna si está pendiente, nunca la portada de otro color; sin el parámetro, la portada como antes; la canónica nunca lleva el parámetro. (5) **Columna fija:** la foto fija de escritorio se detiene bajo la cabecera fija de la V3, cuya altura se mide (`--v4-sticky-offset`) sin tocar la cabecera; en `/v4` sigue en 2 rem. (6) **Preferencia:** el configurador recuerda lo que el comprador eligió en cada atributo (cuenta la primera elección); si vuelve a existir con lo nuevo, regresa y se dice («Capacidad vuelve a 128 GB.»). Recorrer colores ya no arrastra la capacidad. (7) Pruebas: `?variante=` vuelve en el `Product` elegido del JSON-LD y en la canónica, y un slug desconocido no se repite en la página. |
| D-PRD-10 | **Fuera de PR D.** (1) Elegir modelos hermanos de la misma generación: la API pública no expone familia ni generación (`reference_key` es privado), así que la elección queda dentro de la ficha; candidato para PR E/G con un campo público acotado. (2) Promociones en la ficha: el contrato público del modelo no trae ninguna; no se inventa. (3) Carga masiva `modelo__color` y pantallas del panel para fotos de acabado (PR E). |

### 4.4 Decisiones de implementación de PR E (2026-11-20)

| ID | Decisión |
|---|---|
| D-PRE-1 | **Reutilizar antes que construir.** De la lista del propietario ya existían y se enlazan, sin formularios nuevos: modelos activos y visibilidad (`ProductModel.is_published_online`, publicación masiva), capacidades y colores ofrecidos (paleta, `ModelPalettePanel`), precio por variante y condición «bajo pedido» (`Product.price`, `sale_mode` en la ficha de la variante), texto comercial, descripción y características (`ProductModel.description` en Markdown, `DescriptionEditor`), orden de presentación del modelo (`ProductModel.sort_order`), promociones (`/admin/sales/promotions`) y proveedores (ofertas de proveedor). Lo nuevo: pantalla «Catálogo de referencia», gestor de imágenes por acabado, destacado, orden de opciones por modelo y el resumen «Configuración comercial». |
| D-PRE-2 | **Catálogo de referencia** (`/admin/products/models/reference`, pantalla nueva sobre la API de PR B). Lista los modelos con filtros por línea, generación, datos (`completeness`) y búsqueda, y «sólo los no importados»; lo ya importado enlaza a su modelo. Vista previa con los cuatro estados y los avisos del servidor (incluido el de «incompleta», D-PRB-9 (4)). Un conflicto no se importa: se quita de la selección y se vuelve a previsualizar. Un modelo no `complete` sólo se importa con su casilla «Apruebo importarlo así». «Importar» lleva un `Idempotency-Key` por vista previa que un reintento repite. Ver y previsualizar = `products.view`; importar = `products.manage` (como el servidor). Nada se publica. La línea se muestra como texto del dataset (`pro_max` → «Pro max»): la pantalla no tiene vocabulario de fabricante. |
| D-PRE-3 | **Imágenes por acabado en el editor del modelo** (API de PR C). Una tarjeta por color (paleta y colores con fotos; `not_colour` avisa y deja editar y quitar, no subir). Subir pide origen (obligatorio), licencia o autorización (obligatoria salvo foto propia), dirección de origen y atribución (opcionales) y texto alternativo; el panel valida antes del viaje y coloca bajo su campo el rechazo del servidor. Principal, reordenar con botones (teclado; el foco se queda en la imagen movida), editar procedencia (quita la verificación), «Revisé la licencia» (el servidor guarda quién y cuándo; el listado ahora dice quién: `source.license_verified_by`), quitar con confirmación. Estado «Imagen pendiente» por color. Un recurso demostrativo se rotula «Demostrativa» y se recuerda que la tienda lo muestra como «Imagen referencial». |
| D-PRE-4 | **Destacado y orden** (migración aditiva `0183_catalog_presentation`). `ProductModel.is_featured` (`db_default=False`) y `ModelOption.sort_order` (`db_default=0`). `ProductModel.sort_order` ya existía, no se duplica. La lista pública (`/api/catalog/models/`) ordena destacados primero y luego por `sort_order`, nombre e id; la tarjeta lleva `is_featured: true` **sólo** si lo está, así que una empresa que nunca destaca recibe las mismas tarjetas, clave por clave. Se edita en el formulario del modelo (sólo un booleano JSON; otro valor es 400). |
| D-PRE-5 | **Orden de opciones por modelo** (`GET/PUT /api/admin/catalog/models/<id>/option-order/`, `{attribute_id, option_ids}`). Escritor único `model_palette.set_option_order`: nombra cada opción de la paleta de ese atributo una vez (si no, 400), bajo el candado del modelo, auditado con su empresa; sin paleta, 409 `no_palette`; atributo o modelo de otra empresa, 404. Las colocadas van 1, 2, 3…; 0 = sin colocar, que va detrás en el orden de la empresa (una opción añadida después del orden). La ficha pública (`public_model`) lee la posición en la misma consulta de las opciones (sin consultas de más) y, **sólo en un atributo con alguna opción colocada**, ordena así y reescribe `sort_order` como la posición en esa página (0, 1, 2…), que es lo que ordenan V3 y V4. Un modelo sin orden responde byte por byte como antes. El gestor de acabados sigue el mismo orden. Ruta propia (no bajo `palette/`): es otro recurso del modelo. |
| D-PRE-6 | **«Configuración comercial»** (`GET /api/admin/catalog/models/<id>/commercial/`, `products.view`, sólo lectura): visibilidad, destacado y orden; descripción y portada; opciones por rol y exclusiones; variantes (nuevas, seminuevas, con precio, publicadas, borradores, bajo pedido); acabados con «Imagen pendiente»; proveedores con ofertas activas; promociones con alguna variante. El costo acordado más bajo de un proveedor sólo llega con `costs.view` (la misma respuesta que `inventory_views.may_view_costs`) y el panel sólo lo pinta con ese permiso; las promociones sólo con `sales.promotions.view` (sin él, `null`: «no puedes verlas», no «no hay»). Cada fila enlaza a la sección o pantalla que la edita; no hay formularios repetidos. La paleta del panel muestra además las combinaciones excluidas (`excluded_pairs`). |
| D-PRE-7 | **Fuera de PR E.** Activar el catálogo de referencia en producción (comando y GO del propietario); carga masiva de fotos por nombre `modelo__color` (D-PRC-7); un distintivo «Destacado» en las tarjetas de la tienda V3 (el orden ya lo refleja; el diseño V3 es del propietario); filtrar la pantalla de promociones u ofertas por modelo (se enlaza a la pantalla entera). La migración `0183_catalog_presentation` puede coincidir en número con la de PR F: el segundo en fusionarse añade una migración de fusión. |

### 4.5 Decisiones de implementación de PR F: venta rápida de equipos en caja (2026-11-20)

| ID | Decisión |
|---|---|
| D-F-1 | **La variante creada en caja.** Si la combinación elegida todavía no es una variante, «Llegó el equipo» la crea con el mismo servicio que «Registrar artículo» (`registration_services.register`). Queda **habilitada para la tienda física** (`draft_origin=''`, activa, serializada, con el precio de venta indicado, que es obligatorio y mayor que cero) y **nunca publicada en la web** (`is_published_online=False`). DEC-CATALOG-VARIANT-DRAFT-01 sigue gobernando la web: publicarla es una decisión aparte en el panel. Nunca nace sin su equipo: la variante, el equipo, su Kardex (`PURCHASE_ENTRY`, «Caja: llegó el equipo») y su etiqueta se escriben en **una sola transacción**, y si el equipo se rechaza no queda nada. Un borrador pendiente (`variant_pending_draft`) o una variante inactiva (`variant_inactive`) no reciben equipos en caja (409). |
| D-F-2 | **Permisos.** Ver el selector = `sales.pos.use`. Recibir un equipo = `inventory.adjust` (lo que pide `receive_units` en todas sus puertas). Crear la variante = además `products.manage` (lo mismo que «Registrar artículo»). Un vendedor sin esos permisos ve el selector y vende los equipos que ya existen (SERIAL-PICK); el servidor responde 403 `receive_forbidden` / `create_forbidden` con un mensaje que le pide recurrir a un usuario autorizado, y la pantalla no le ofrece el formulario. El costo, sólo con `costs.view` (403 `costs_forbidden`). Cambiar el precio de una variante existente, sólo con `products.manage` (403 `price_forbidden`): se escribe con `admin_views.write_product_fields` y queda auditado (`product_updated`, `via: pos_device_receive`). El mismo precio que ya tiene no es un cambio. Elegir el proveedor al recibir: ver D-F-10. |
| D-F-3 | **El proveedor en el equipo.** `StockUnit.supplier` es una FK nula (`PROTECT`) añadida por la migración aditiva `0183_stock_unit_supplier`, que depende de `0182`. PR E fusionó antes `0183_catalog_presentation`: la migración de fusión vacía `0184_merge_presentation_stock_unit_supplier` las ordena (tablas distintas, sin esquema). La escribe sólo `receive_units(supplier=…)`, con un proveedor de la misma empresa (otro = no encontrado). Se llena al recibir: en caja; en «Recibir mercadería», con el proveedor del ingreso; y al recibir una línea bajo pedido, con el proveedor de su oferta. En «Inventario › Equipos» sólo la ve quien ya ve proveedores o costos (`products.view` o `costs.view`); para los demás la clave no existe. Nunca es pública. |
| D-F-4 | **Resolución estricta sobre ids.** El selector manda ids de opciones, no textos. Se aplica la regla de escritor de `resolve_variant_spec(strict=True)`: una combinación que todavía no es variante debe caber entera en la paleta (`option_not_in_palette`, `variant_incomplete`), y un par excluido se rechaza siempre (`combination_excluded`), aunque una variante antigua ya lo tenga. Sin paleta, en caja sólo se venden las variantes existentes (`no_palette`). No se leen etiquetas porque una misma etiqueta puede estar en dos atributos (D-PRC-8) y sería ambigua. |
| D-F-5 | **Identificadores.** El IMEI 1 y el IMEI 2 se comprueban con el validador de siempre (15 dígitos y dígito de control); la serie también. Sin IMEI basta la serie, y la variante creada no exigirá IMEI. Un IMEI (en cualquiera de las dos columnas) que ya tiene otro equipo vivo de la empresa responde **409 `duplicate_imei`** con `unit`: id, código interno, producto, estado y sucursal del equipo que lo tiene. Lo mismo vale para la serie dentro de la variante (`duplicate_serial`). El IMEI 2 es una segunda identidad del módem, **nunca una segunda SIM física**: se acepta en una configuración sólo eSIM. |
| D-F-6 | **Idempotencia y concurrencia.** Sin `Idempotency-Key` → 400. Misma clave y mismo cuerpo → 200 con la misma respuesta (`replayed: true`), sin otro equipo ni otro movimiento. Misma clave y otro cuerpo → 409 `idempotency_conflict`. Un intento rechazado no deja rastro, así que la clave se puede volver a usar. El rastro es la línea de auditoría `pos_device_received` (con empresa): clave, huella y un registro de ids y banderas, nunca un IMEI, una serie ni un importe. Bloqueos: el candado consultivo (empresa, autor, clave); después, sólo al crear, uno por (empresa, modelo, línea, combinación), para que dos cajas que crean la misma variante a la vez hagan cola y la segunda encuentre la de la primera; después, producto (cambio de precio) → equipos → modelo (`set_variant`), y los candados de identificador de `receive_units`. Si dos recepciones del mismo IMEI llegan a la vez, una entra y la otra recibe el 409 que nombra el equipo. |
| D-F-7 | **Venta y bajo pedido.** El equipo recibido entra a la venta como cualquier otro: la caja lo agrega a su línea con el método con que se leyó su IMEI (`manual` salvo lector, D-F-11), y la venta escribe `OrderUnit` y la salida del Kardex (SERIAL-PICK). El comprobante es de la tienda: el proveedor sólo queda en el equipo. Una línea bajo pedido (`order_item`, cantidad 1) se recibe con `supply_services.receive_line`: entrada y salida a su pedido, `OrderUnit`, y requiere `inventory.adjust` + `sales.orders.manage`. Una línea de varios equipos se recibe desde el pedido. |
| D-F-8 | **Lo que lee la caja.** `GET …/pos/models/<id>/configurations/` devuelve los roles en orden de lectura, cada uno con sus opciones en el orden de la empresa y `varies` (con una sola opción no se pregunta). Devuelve también las combinaciones de la paleta menos las exclusiones (con el mismo tope que el panel, `truncated`), cada una con su variante o `null`, el stock **propio** en la sucursal de la caja (`branch_quantity`) y `on_order` (plazo y precio de la mejor oferta vigente, nunca la cantidad del proveedor). Incluye además `can` (qué ofrecer, con `open_suppliers` y `receive_on_order`), `pending_order_lines` por combinación (D-F-11), `excluded_pairs` sólo si hay alguno que afecte la paleta, `suppliers` (los activos, aunque la lista esté vacía) para quien puede recibir y `reference_cost` sólo con `costs.view`. Sin paleta, un atributo `varies` salvo que **todas** las variantes lleven su única opción, y la combinación elegida es la que tiene exactamente las opciones elegidas: una variante que no lleva un atributo se alcanza sin elegirlo (revisión de #375). Ese paso ofrece además «Sin <atributo>» y no se elige solo mientras alguna combinación posible no lo lleve (re-revisión de #376). Las superficies web (`/api/admin/pos/…`) y v1 (`/api/v1/internal/<slug>/sales/pos/…`) llaman a las mismas funciones y responden igual (prueba de paridad). |
| D-F-10 | **El proveedor lo elige quien recibe (decisión del líder tras la revisión de #375, según la orden del propietario).** Indicar el proveedor al recibir en caja requiere sólo `inventory.adjust`, el permiso de quien recibe. La configuración le manda los proveedores activos, aunque la lista esté vacía, y el campo se muestra siempre. Sin proveedores activos dice «No hay proveedores activos: créalo en Proveedores» y enlaza a esa pantalla sólo si quien recibe puede abrirla (`can.open_suppliers` = `products.view`). Ver el proveedor de un equipo (respuesta de la caja, lista, detalle, recepción y corrección de variante en «Inventario › Equipos») sigue la regla D-F-3: `products.view` o `costs.view`. Además: al cambiar la sucursal de la caja se descarta lo elegido y se vuelve a leer el modelo para esa sucursal; un 409 `idempotency_conflict` cambia la clave y avisa que el equipo pudo quedar registrado (escanearlo antes de repetir); una recepción que responde después de cambiar la sucursal queda en la sucursal anterior y no entra a la venta de la nueva (re-revisión de #376). |
| D-F-9 | **Fuera de PR F:** recepción de seminuevos en caja (batería, grado y precio por equipo: siguen en «Registrar artículo»); crear un proveedor nuevo desde la caja; el proveedor en las exportaciones. La recepción de líneas bajo pedido **dentro de la caja** quedó fuera de PR F y la incorpora POS-ORDER-ARRIVAL-01 (D-F-11): dejarla sólo en la pantalla del pedido permitía que el equipo de un pedido pagado entrara como stock libre y se vendiera otra vez. El flujo completo lo fija `frontend/e2e/pos-quick-device.spec.ts` (backend local sin mocks: par imposible, «Llegó el equipo», cobro y `OrderUnit` manual; entrega de un equipo a su pedido; sin desborde a 375). |
| D-F-11 | **POS-ORDER-ARRIVAL-01 (2026-11-23): el equipo que espera un pedido pagado.** Una línea **espera un equipo** si su pedido es de la empresa, quien consulta puede verlo (`visible_orders`), está pagado (`paid`), la línea es bajo pedido (`supply_origin='supplier'`) y está comprometida sin recibir ni fallar (`supply_status='pending'`, lo único que acepta `receive_line`), y el pedido no tiene una devolución en pie. (1) `configurations` añade a cada combinación `pending_order_lines` (línea, pedido, cantidad, cliente enmascarado «Ana Q.», fecha, sucursal que despacha y `here`), sólo para quien puede recibir (`inventory.adjust`); para los demás, lista vacía. Es una consulta, sin importar cuántas líneas haya (tope de 200, las más antiguas primero). `can.receive_on_order` (`inventory.adjust` + `sales.orders.manage`) dice si la caja ofrece entregarlo. (2) En la caja, «Llegó el equipo» con líneas esperando pregunta primero de quién es: «Es del pedido #N (cliente)» manda `order_item` (D-F-7) y el equipo queda vendido a ese pedido, **no entra a la venta de la caja**; «Ingresar como stock» sigue el camino de siempre. Una línea de varios equipos se recibe desde el pedido. (3) Recibir como stock una variante con líneas esperando **en la sucursal de la caja** responde **409 `pending_order_line`** con `lines`, sin escribir nada, salvo que el cuerpo traiga `confirm_stock: true` y un `reason` de 5 a 500 caracteres. Entonces se recibe y se audita `pos_device_received_over_pending_order` (con empresa): motivo, producto, sucursal e ids de líneas y pedidos, nunca el cliente ni el IMEI. Una línea que espera en **otra** sucursal no bloquea este estante. La idempotencia no cambia (D-F-6): un 409 no deja rastro y la clave se puede volver a usar. Carreras (revisión de #400): la guarda lee esas líneas `FOR UPDATE` (sólo las filas de línea) dentro de la transacción de la recepción. Una entrega de la misma línea a medio camino la hace esperar, y después la línea se relee; una entrega que empieza después espera a la recepción. Queda una ventana mínima: un pedido que se paga en el mismo instante todavía no tiene la línea pendiente y no se ve. Si el servidor responde que la línea elegida ya no espera (`already_received`, `wrong_state`, `not_paid`, `return_open`), la caja la quita de la elección; si no queda ninguna, recibe como stock sin pedir motivo. Al entregar a un pedido no se valida el precio, que no se usa. (4) La respuesta nombra la sucursal donde el equipo **entró** (`branch`; la de despacho del pedido, si fue para un pedido) y lee su disponibilidad allí. `method` (`scanner` o `manual`, por el ritmo de las teclas del IMEI, la regla de SERIAL-PICK) viaja en el cuerpo. Se guarda en el `OrderUnit` de la línea bajo pedido y la caja lo usa al agregar el equipo a su venta. Sin indicarlo, es `manual`. |

### 4.6 Cierre: PR G (2026-11-20)

| ID | Decisión |
|---|---|
| D-PRG-1 | **Matriz de pruebas.** `docs/catalog-reference-test-matrix.md` asigna a cada punto de la lista obligatoria del propietario sus pruebas (backend, jest y e2e) con su nombre exacto. Los huecos se cerraron con pruebas nuevas: compra web, precio por variante, modelo sin stock propio, dos cajas que crean la misma variante, tipo de entrada en el Kardex, SEO y métricas móviles. La revisión visual de G sí encontró errores de producto, arreglados con pruebas (D-PRG-4…8):
- foto del carrito y del checkout;
- «Batería» en equipos nuevos;
- orden de capacidades;
- chips de color;
- desborde a 375 px;
- foco del gestor de acabados. |
| D-PRG-2 | **Compra web en e2e** (`catalog-web-purchase.spec.ts`). Todo es real: ficha, carrito, vista `create-checkout-session` y notificación firmada. Lo único sustituido es la pasarela. El navegador entrega su petición de checkout a la vista del backend (cliente de Django) con `FakeIzipay` en el lugar del socket y claves de prueba inventadas. `PAYMENTS_PUBLIC_TEST` sólo se activa para esa petición, nunca en el servidor. El formulario de la pasarela es un sustituto que se cierra solo; lo que diga no confirma nada. Nunca hay claves reales ni red. |
| D-PRG-3 | **Rendimiento móvil sin dependencias nuevas.** No se añade Lighthouse CI. Playwright, a 375 px, comprueba: CLS al cargar < 0,1 y al cambiar de color < 0,01; que el elemento LCP sea la foto principal del acabado elegido; que sólo se pidan las fotos de ese acabado; un tope de bytes de imagen; y que no haya desborde. Los tiempos reales (LCP en ms, INP) se medirán en producción. |
| D-PRG-5 | **Foto del carrito y del checkout** (camino del propietario «foto por color → carrito»). Una línea de una variante NUEVA de un modelo lleva la foto con la que abre la ficha: la suya; si no tiene, la primera de su acabado; la portada sólo en un modelo sin color; si no, `image_pending` y el marcador «Imagen pendiente». Nunca la foto de otro color. Escritor único: `device_catalog.variant_pictures` (por lotes: un número acotado de consultas para todo el carrito, que el serializador lee una vez y guarda en su contexto; revisión de #377). Una prueba la mantiene igual a la primera foto de `gallery` de la ficha. Un recurso demostrativo se muestra como en la ficha y se rotula «Imagen referencial» (`image_is_demo`). El resumen del checkout muestra la misma miniatura en pequeño (`CartThumb`). Un equipo NUEVO no muestra «Batería»: sólo sus opciones y el final de su IMEI; un seminuevo sigue diciendo su batería. Hallazgo sin cambiar: la ficha abre en la primera foto por orden, no en la marcada «principal»; si «principal» debe mandar es una decisión aparte. |
| D-PRG-6 | **Muestra configurada o no, sin migración.** Una opción de color necesita una muestra (`_clean_swatch`), así que la importación y las listas de proveedor siguen escribiendo la neutra (`device_catalog.NEUTRAL_SWATCH`, la misma `PLACEHOLDER_SWATCH` de `catalog_proposal`). Regla derivada (`swatch_is_set`, decisión del líder en la revisión de #377): el gris neutro es «Muestra sin configurar» en TODO color, lo haya creado la importación, una lista de proveedor o una persona. Cualquier otra muestra cuenta como configurada. Límite documentado: una empresa que elija a propósito exactamente ese gris lo verá como sin configurar. No se añadió `0185`. |
| D-PRG-7 | **Chips de color** (ficha V4, caja y paleta del panel), en este orden: (a) miniatura de la foto principal de su acabado (si no, la primera), servida por el optimizador a tamaño de chip (`ProductImage`, `sizes` de 16–24 px; nunca el archivo original), nunca de un recurso demostrativo (`finish_media.chip_pictures` en la caja y el panel; `chipPicture` sobre `finish_images` en la ficha); (b) la muestra de la empresa; (c) ningún punto: sólo el nombre, que siempre se escribe. La API pública y la caja mandan `swatch_hex: ''` para una muestra sin configurar. El panel dice «Muestra sin configurar» en la paleta y en «Imágenes por acabado», donde la empresa elige y guarda su muestra (`PATCH /admin/catalog/options/<id>/`, `products.manage`). No se proponen códigos oficiales ni se recolorea ninguna foto. La elección se marca con `aria-checked`, borde y peso, y el nombre del color elegido se escribe junto al título: nunca sólo con color. Rendimiento: la foto de otro color sólo se pide como miniatura de su chip (`sizes="24px"`, diferida). La prueba móvil exige que ninguna foto de otro color se pida a más de 96 px. |
| D-PRG-8 | **Orden de capacidades** (revisión visual). Una capacidad NUEVA creada por la importación toma como orden de la empresa su tamaño en GB, y se lee «256 GB, 512 GB, 1 TB» en la ficha, la caja y la paleta. Una opción que ya existe nunca se reordena: una base con capacidades importadas antes de este arreglo conserva su orden hasta que la empresa lo cambie («Orden en la tienda»). |
| D-PRG-4 | **Foco del gestor de acabados** (seguimientos de la revisión de #374). Si al quitar la última foto de un color que salió de la paleta el color desaparece de la lista, el foco va al título del panel (`Panel` con `titleFocusable`). Los títulos que reciben el foco por programa muestran un anillo con `focus:`, porque tras un clic el navegador no marcaría `:focus-visible`. Después de «Revisé la licencia», el foco vuelve a su casilla o, si la casilla desaparece (foto propia que deja de estar verificada), a la tarjeta de la imagen. |

## 5. Formato del dataset (PR A)

Hay un archivo por fabricante y familia: `backend/catalog_reference/<fabricante>-<familia>.json`, en JSON UTF-8. El esquema es el validador puro `store/catalog_reference.py`, que no usa la base de datos y cuyas pruebas (`store/test_catalog_reference.py`) corren en CI con cada cambio de los datos.

**Cabecera:** `schema_version` (1), `manufacturer`, `family`, `dataset_version`, `official_source_hosts` y `notes`.

**Cada modelo incluye:**
- `key`, `name`, `line` (lista cerrada: standard, plus, pro, pro_max, mini, se, air, e, original, other), `generation` y `announced`;
- `capacities_gb`;
- `colors`, con `key`, `label_en`, `label_es` y `official`, que guarda las cadenas exactas en/es-419/es-ES;
- `sim`: `key`, `regions` y `config`, con el texto de Apple, y (opcionales, PR B) `label_es` y `region_label_es`, cómo se leen en español la SIM y el grupo de regiones;
- `model_numbers`;
- `sources`, `verified_at`, `completeness`, `missing` y `notes`.

**El validador rechaza:**
- campos desconocidos: un archivo de referencia nunca lleva precio, stock ni imágenes;
- claves, nombres o números de modelo repetidos;
- colores sin `label_en` o sin `label_es`;
- capacidades no positivas, repetidas o desordenadas;
- fuentes que no sean páginas https de los hosts oficiales declarados;
- fechas que no sean ISO;
- un modelo `complete` con algo en `missing` o sin capacidades, colores, SIM o números de modelo;
- un modelo `partial` o `pending_review` que no diga qué falta.

**Datos v1 (2026-11-20):** 55 modelos, desde el iPhone original de 2007 hasta los anunciados el 2026-09-09: iPhone 18 Pro, 18 Pro Max y Duo. Hay 49 `complete` y 6 `partial`: el original, 3G, 3GS, 4, 4s y 5c, cuyas especificaciones Apple publica incompletas. Una revisión independiente los contrastó con las páginas de Apple antes de fusionar; el resultado está en la descripción del PR.

**Reglas de los datos:**
- La SIM de Perú corresponde al grupo «otros países» de Apple (nano-SIM + eSIM), salvo en Air y Duo, que son sólo eSIM.
- Un segundo IMEI nunca se interpreta como una segunda ranura física.

## 6. Invariantes

- Aislamiento por empresa: otra empresa responde 404.
- Nada existente se reescribe, fusiona ni borra al importar.
- El catálogo nunca crea `Product`, `BranchStock`, `StockUnit` ni movimientos.
- `company_storefront_products` y `pending_draft_q()` siguen siendo la única definición de lo vendible.
- El resolutor resuelve exactamente lo mismo que antes.
- `check_model_names` sigue devolviendo 0.
- No se importa ni despliega en producción sin un GO del propietario con SHA y alcance.

## 7. Release (BORRADOR: requiere GO del propietario con SHA y alcance)

Esto es un borrador de lista de comprobación. No autoriza nada. Los pasos de servidor siguen `docs/despliegue-produccion.md` y los runbooks de los releases anteriores (R4.5, R10).

**Antes de pedir el GO**
1. Fijar el SHA candidato en master y confirmar que su CI está verde: frontend y backend PostgreSQL.
2. **Orden** (confirmado por el propietario el 2026-11-20):
   - **R12b** (`4a3ce34`, comprobantes, `0177`–`0180`) va primero, en prod-02, con su GO y el predeploy vigente. Ya está dentro de master: no hay release de la Fase 1 sin R12b.
   - Después, este release, sobre la base de producción ya confirmada, con su propio ensayo y su GO.
   - La importación del catálogo va la última, con autorización aparte (puntos 12–13).
   - **Alcance añadido sin querer:** master ya contiene **#366 `feat/crm-ingress-route`**, fusionado el 2026-11-20 a las 14:27 UTC desde la cuenta del propietario, no por esta fase. Cambia `deploy/Caddyfile` (rutas del CRM, IP del cliente desde Cloudflare y `X-Forwarded-Host`), `deploy/backup.sh`, `deploy/restore.sh` y añade `deploy/compose.crm-ingress.yml` y `deploy/sites.d/crm.caddy`. Cualquier SHA candidato posterior a `5f0a4a8` lo incluye. Antes de pedir el GO de la Fase 1, el propietario decide si la release lo lleva o si #366 se revierte o se aísla. La reconciliación de Caddy del punto 7 debe cubrir también esas líneas, no sólo `@limit_image`.
3. Ensayo en seco sobre una copia restaurada de producción:
   - `migrate` de ida hasta `0184`, con huellas y tiempos;
   - vuelta atrás del esquema hasta el de producción, con la imagen nueva;
   - `makemigrations --check` en la imagen;
   - `check_model_names` = 0 antes y después.
4. Pruebas E2E a mano contra el backend local: las de `docs/catalog-reference-test-matrix.md`, incluida `catalog-web-purchase.spec.ts`. Playwright no corre en CI.

**Ventana**
5. Respaldo externo y restauración aislada verificada, como siempre.
6. Migraciones **antes** del código: `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s' python manage.py migrate`.
   - `0181`–`0184` son aditivas: tablas nuevas y columnas con valor por defecto en la base o nulas.
   - `0181_catalog_reference`:
     - tablas de plataforma `ReferenceModel`, `ReferenceOption` y `ReferenceModelNumber`;
     - `ProductModel.reference_key` y `VariantOption.reference_key` (`db_default=''`, únicos parciales);
     - tabla `ModelOptionExclusion`.
   - `0182_catalog_finish_images`:
     - tabla `ModelFinishImage`;
     - en `StorefrontImage`: `source_kind` (`db_default='unknown'`), `source_url`, `license`, `attribution` y `license_verified_by/at` (nulos).
   - `0183_catalog_presentation`: `ProductModel.is_featured` (`db_default=False`) y `ModelOption.sort_order` (`db_default=0`).
   - `0183_stock_unit_supplier`: `StockUnit.supplier`, FK nula con `PROTECT`.
   - `0184_merge_presentation_stock_unit_supplier`: fusión vacía, sin esquema.
   - Con R12b se suman `0177`–`0180`.
7. **Reconciliar Caddy.** Producción tiene una edición local de `deploy/Caddyfile`: el archivo del repositorio **no** se copia encima.
   1. Ejecutar `diff` entre el archivo vivo y el del SHA del GO.
   2. Llevar a mano los cambios del alcance que el propietario apruebe, conservando todas las modificaciones locales:
      - siempre, la línea `@limit_image` nueva (PR C añade `catalog/models/[0-9]+/finish-images`);
      - si el GO incluye #366, también sus líneas de CRM-INGRESS: rutas del CRM, IP del cliente desde Cloudflare, `X-Forwarded-Host` e `import` de `sites.d/`;
      - si el GO no incluye #366, ninguna de esas líneas, y #366 se revierte o se aísla antes.
   3. Ejecutar `caddy validate` y después `caddy reload`.
   4. Trampa del bind mount: comprobar dentro del contenedor que Caddy lee la línea nueva.
   5. Una subida de foto de acabado de más de 9 MB debe responder 413 desde Caddy.
8. Cambiar el código: imágenes de backend y frontend del SHA del GO.

**Humo (sin datos ficticios en producción)**
9. Sin importar nada:
   - la tienda y `/modelo/<slug>` de un modelo existente se ven como antes;
   - la caja vende un equipo existente;
   - el informe de imágenes responde;
   - «Catálogo de referencia» lista vacío o sólo lo cargado.
10. Tras el despliegue, el catálogo **no** está cargado: `load_reference_catalog` es un paso aparte (punto 12).

**Vuelta atrás**
11. Del código: volver a las imágenes anteriores. El esquema aditivo convive con el código anterior. Revertir `0181`–`0184` sólo con la imagen nueva, y sólo si no hay datos que perder:
    - modelos importados;
    - fotos de acabado;
    - proveedores en equipos.

**Después, con un GO aparte**
12. **Simulación antes de autorizar la importación:**
    - `python manage.py load_reference_catalog --file backend/catalog_reference/apple-iphone.json --dry-run`;
    - para la empresa, la vista previa del panel (sin aplicar), revisando los modelos nuevos, los que se reutilizan (posibles duplicados con nombres ya existentes), los conflictos y los pendientes de revisión.

    Con la autorización, el mismo comando sin `--dry-run`. Es un comando de plataforma, auditado sin empresa, y ninguna empresa ve nada todavía.
13. La empresa importa sus modelos desde el panel, en «Productos › Modelos › Catálogo de referencia», con `products.manage`. Quedan ocultos, sin variantes ni stock. Después pone las muestras de color, sube las fotos de acabado con su licencia y publica.

No van en este documento ni secretos, ni direcciones de servidor, ni credenciales.

## 9. Fase 1.1 — preparación comercial (CATALOG-F11, 2026-11-22)

Orden del propietario: dejar el catálogo iPhone usable en caja y tienda sin que el vendedor cree variantes a mano, sin
inventar datos comerciales y sin cambios masivos en producción sin GO. Auditoría hecha en producción **sólo lectura**
(empresa 1, tras la importación); simulación sobre una copia aislada del backup `db-20261122-120236`.

### 9.1 Hallazgos
- «Capacidad» (#1) y «Color» (#2) tienen el rol «Otro»; la importación los reutilizó sin tocarlos (D-PRG-8). Efectos:
  la caja pregunta SIM → Región → Capacidad → Color (`model_palette.attribute_sort_key` ordena por rol); las variantes
  nuevas se nombran en ese orden (`device_catalog.variant_name`); la ficha V4 ordena igual (`roleOrderedAttributes`); el
  resumen comercial cuenta capacidad y color como «otro»; las fotos de cuenta ya funcionan por el respaldo «tipo color».
- Capacidades: «128Gb», «256Gb», «512Gb», «1TB» con orden 0–3; «16 GB», «32 GB», «64 GB», «2 TB» con orden = GB. Toda
  lista se ordena por `sort_order` (ninguna lee el tamaño): «16 GB» sale después de «1TB».
- Variantes existentes de iPhone:
  - #23 «iPhone 17 Pro JPN 256Gb Plata» (modelo 29) sin opciones; su nombre dice 256 GB, Plata y modelo de Japón, que en
    el catálogo es «Solo eSIM» / «EE. UU., Canadá, Japón, México y otros». Sin stock ni unidades;
  - #22 «iPhone 15 128Gb Negro» (modelo 22) con capacidad y color, sin SIM ni región, sin stock: nada dice cuál es;
  - #19 «iPhone 13 Pro Max» (modelo 7) sin opciones; su única unidad en stock es **usada** (con batería): Fase 2.
- 45 colores, todos con la muestra provisional `#9CA3AF`; la tienda y la caja muestran entonces el nombre, sin punto gris.
  El catálogo de referencia no trae colores hexadecimales (Apple no los publica).
- Fotos por acabado: 0 de 205 pares modelo × color (49 modelos). Ninguna con licencia demostrada.
- Combinaciones válidas (paleta menos exclusiones): 1472 en 49 modelos; 27 en iPhone 17 Pro.

### 9.2 Decisiones
- **D-F11-1 · Roles.** Se asigna el rol de capacidad y de color sólo al atributo que `Vocabulary.roles_of` ya lee así
  (único candidato) y sólo si nadie tiene el rol. Nunca se mueve un rol asignado; dos candidatos = ambiguo, no se toca.
- **D-F11-2 · Capacidades.** Una etiqueta que se lee como tamaño se escribe como el catálogo («128 GB», «1 TB»,
  `catalog_reference.capacity_label`) y se ordena por tamaño (`sort_order` = GB). No se toca: una etiqueta que no es un
  tamaño, una cuyo nombre nuevo ya tiene otra opción o un alias, ni dos que acabarían iguales («1TB» y «1024 GB»: hay que
  unirlas a mano). `reference_key` no cambia.
- **D-F11-3 · Nombres congelados.** Ningún `Product` se renombra (su nombre se fijó al crearse) y las ventas pasadas
  conservan su foto del momento. La variante #23 seguirá llamándose «… 256Gb …» salvo que el propietario la renombre.
- **D-F11-4 · Variantes existentes.** #23 se completa con lo que dice su propio nombre (GO). #22 queda incompleta hasta que
  el propietario diga su SIM y región o quite SIM/región de la paleta del iPhone 15: `BLOCKED: decisión del propietario`.
  #19 es un equipo usado: se resuelve con la Fase 2, no aquí.
- **D-F11-5 · Muestras de color.** No se inventan: `BLOCKED: decisión del propietario` (valores hex aprobados por él).
  Mientras tanto se ve el nombre del color, que es correcto.
- **D-F11-6 · Fotos.** `BLOCKED: LICENSING`: las sube la empresa con origen y licencia (`finish_media`); sin ellas,
  «Imagen pendiente», nunca la foto de otro color.
- **D-F11-7 · Combinaciones comerciales.** No se crean variantes ni stock por adelantado (sería inventario ficticio): la
  paleta y sus exclusiones ya definen las 1472 combinaciones válidas y la caja crea la variante exacta al recibir el
  equipo («Llegó el equipo», D-F-1: activa, serializada, nunca publicada sola). El propietario puede quitar de la paleta
  de cada modelo las regiones que no compra.
- **D-F11-8 · Cómo se aplica.** `catalog_normalize` + `manage.py normalize_device_catalog` (#383): simulación por defecto;
  `--apply --actor <id> --expect <huella>`; pasa por `device_catalog` (auditoría con empresa y actor y, desde #383, con el
  valor anterior); un bloqueo por empresa; plan obsoleto o paso rechazado = no se aplica nada; segunda vez = 0 cambios.
  En producción, mientras #383 no esté desplegado, los mismos 6 cambios se pueden hacer por las vistas del panel que ya
  existen (`PATCH /api/admin/catalog/attributes/<pk>/` y `/options/<pk>/`), como la importación.

### 9.3 Ensayo aislado (copia de `db-20261122-120236`, salida bloqueada)
- Plan: 2 roles + 4 capacidades (128Gb→128 GB, 256Gb→256 GB, 512Gb→512 GB, 1TB→1 TB, cada una con orden = GB); 0 sin
  tocar; huella `e4fb4c2b7a2fefff`. Aplicado: 6; segunda aplicación: 0. Orden final: 16, 32, 64, 128, 256, 512 GB, 1, 2 TB.
- #23 completada por `PUT /api/admin/products/23/variant/` con motivo: estado `variante_existente`; #22 y #19 siguen
  `incompleta`.
- Caja, iPhone 17 Pro: pasos Capacidad → Color → SIM → Región; 27 combinaciones.
- Venta rápida con datos sintéticos: proveedor nuevo; «Llegó el equipo» con IMEI sintético de dígito válido y serie
  sintética crea la variante «iPhone 17 Pro 512 GB Azul profundo nano-SIM y eSIM Internacional (otros países)» (no
  publicada, serializada), la unidad con su proveedor, la etiqueta y el Kardex `purchase_entry` 1 → 1; repetir con la
  misma clave devuelve lo mismo; el mismo IMEI con otra clave, 409. Venta en efectivo con nota de venta: unidad vendida,
  Kardex `sale_exit` 1 → 0, stock 0 = último `stock_after`; repetir la venta no crea otro pedido; la nota sale en A4,
  80 mm y ESC/POS (el IMEI completo aparece en el documento a propósito: DOC-DESIGN-03, la garantía depende de él).
- Diferencias contra la instantánea: sólo roles (2), etiquetas/orden (4), `variant_key` de #23 y las filas nuevas de la
  venta sintética. Reimpresión de los documentos históricos: 8/8/8 notas, 10 constancias.
- Ficha pública del iPhone 17 Pro: muestra los chips de #23 (256 GB, Plata, Solo eSIM, región).

### 9.4 Simulación final con el código de producción (2026-11-22, copia de `db-20261122-142233`)
- **Vistas de producción comprobadas** en `ed9f5e0`: `update_attribute` acepta el rol (un solo atributo por rol), `update_option`
  acepta etiqueta y orden con sus comprobaciones de duplicado y de alias, `set_variant` exige la paleta del modelo y no
  toca nombre, precio ni publicación. Todas piden `products.manage` y auditan con empresa y actor. Lo que les falta frente
  a #383: el valor anterior en la auditoría y una aplicación de todo o nada. El kit lo cubre sin código nuevo: una
  transacción que llama a las vistas, comprobaciones antes y después, y una auditoría `catalog_normalized` con los valores
  anteriores. Por eso no hace falta una release.
- **#23 verificada:** su historial dice que el 2026-11-10 se creó con «256Gb» y «Plata» y luego se movió al modelo 29 sin
  opciones; su nombre dice JPN; el dataset de referencia (Apple, support.apple.com/108044) da Japón = A3522 = Solo eSIM.
  El iPhone 17 Pro existe en 256 GB y en Plata. Sin equipos, stock, ventas ni pedidos.
- **Ensayo:** paso final rechazado por la vista y fallo provocado después de todos los pasos = 0 diferencias; huella
  equivocada = no escribe. Aplicado: 7 escrituras + 1 resumen; diferencias sólo en `VariantAttribute.role` (2),
  `VariantOption.label/sort_order` (4), `Product.variant_key` (#23), 4 `ProductVariantOption` y 8 auditorías. Repetir = no
  escribe. Caja: Capacidad → Color → SIM → Región, 27 combinaciones. #23 `variante_existente`; #22 y #19 siguen
  `incompleta`. Ficha pública del iPhone 17 Pro con sus cuatro chips; los 11 productos públicos conservan nombre y precio.
- **Vuelta atrás ensayada:** roles y capacidades vuelven a sus valores. Devolver #23 a «sin opciones» lo rechaza la vista
  (`variant_incomplete`) y la transacción lo deshace todo, así que la vuelta atrás deja #23 con sus opciones.

### 9.5 Qué significa «Región» y alcance definitivo (2026-11-22, orden «Normalización Fase 1.1»)
- **Semántica: procedencia, no compatibilidad.** Cada opción de rol `region` es un grupo de **países donde Apple vende**
  el equipo con esa configuración SIM (D-PRB-1: texto `regions` de cada entrada `sim`; números de modelo en
  `ReferenceModelNumber`). En el iPhone 17 Pro: «EE. UU., Canadá, Japón, México y otros» = A3256 (EE. UU., Puerto Rico)
  + A3522 (Japón, Canadá, México, Golfo…); «Internacional (otros países)» = A3523; «China continental» = A3524. No dice
  dónde funciona el equipo: dice de qué versión de mercado es. Se comprueba en el equipo (número de modelo en la caja o
  en Ajustes › General › Información) o en la factura de compra.
- **En el 17 Pro, SIM y región van juntas:** 6 exclusiones dejan 3 pares (Solo eSIM ↔ ese grupo, nano-SIM y eSIM ↔
  Internacional, Dual nano-SIM ↔ China). La región no añade un dato nuevo, pero sigue siendo una declaración de
  procedencia.
- **#23 no se toca.** No tiene ni tuvo equipos (0 unidades, 0 stock, 0 ventas): no hay equipo que comprobar. Lo único que
  la sitúa en Japón es la palabra JPN que se escribió en su nombre, y de eso depende también «Solo eSIM». La vista no acepta
  tres opciones sin región: en el ensayo, 256 GB + Plata + Solo eSIM da 400 `variant_incomplete`. #23 sigue igual que
  hoy, `incompleta`, publicada y sin stock.
- **Cuándo completarla:** cuando llegue un equipo, se lee su número de modelo y se completan las cuatro opciones de #23
  **antes** de recibirlo, por `PUT /api/admin/products/23/variant/`. Así el equipo entra en #23. Si se recibe sin
  completarla, «Llegó el equipo» crea otra variante sin publicar y #23 sigue publicada sin stock. La decisión es del
  propietario.
- **Texto en caja y tienda (propuesta, sin cambios):** el chip dice «Región». Si se fija desde el equipo es exacto, pero
  un cliente podría leerlo como «dónde funciona». Un nombre como «Versión (país de venta)» sería más claro. Renombrar el
  atributo es una decisión del propietario y no entra en este GO.
- **Ensayo v2** (copia de `db-20261122-153017`, imagen de producción sin #383): 6 escrituras más 1 resumen en una
  transacción. Un paso rechazado (etiqueta duplicada), un fallo provocado o una huella equivocada no dejan ninguna
  diferencia. Al aplicar, las diferencias son sólo `VariantAttribute.role` (2), `VariantOption.label/sort_order` (4) y 7
  auditorías; repetir no escribe. Caja: Capacidad → Color → SIM → Región, con 27 combinaciones. #19, #22 y #23 siguen
  `incompleta`. Los 11 productos públicos conservan nombre y precio. La vuelta atrás devuelve exactamente el estado
  anterior (sólo quedan las auditorías).

## 10. Fase 1.2 · Z — fotos por acabado desde un manifiesto (`import_finish_images`)

Para cargar más adelante, de una vez, fotos cuya licencia la empresa ya tiene. No trae ni versiona ninguna foto
(AGENTS §9): lee una carpeta local que prepara una persona.

```
python manage.py import_finish_images --company <slug> --manifest <archivo.json|archivo.csv> \
    --dir <carpeta> --actor <id o correo> [--dry-run]
```

**Formato.** CSV con cabecera (UTF-8) o JSON (lista de objetos). Ejemplo ficticio:
`docs/finish-images-manifest.example.csv`. Un campo que no esté en esta lista es un error.

| Campo | Qué es |
|---|---|
| `model` | Dirección (`slug`) del modelo en la empresa **o** su clave de referencia (`ProductModel.reference_key` = `ReferenceModel.key`, p. ej. `iphone-17-pro`): un manifiesto se prepara por modelo de referencia. Un modelo de otra empresa no existe. |
| `color` | Clave de referencia del color (`negro-medianoche` o `color:negro-medianoche`) o la etiqueta del color en la empresa. Se busca **sólo entre los colores de ese modelo** (su paleta; sin paleta, los de sus variantes) con la regla de color de D-PRC-8. |
| `file` | Ruta relativa dentro de `--dir`. Se rechazan las rutas absolutas, `..` y **cualquier** enlace simbólico: cada tramo se abre desde la carpeta sin seguir enlaces (`O_NOFOLLOW`), así que no hay hueco entre comprobar y abrir. Al guardarlo se comprueba que sigue siendo el mismo archivo (dispositivo e inodo) con el mismo SHA-256. |
| `view` | `main` · `front` · `back` · `side` · `other` · `blank` (o vacío) = sin decir. |
| `alt_text` | Texto alternativo (hasta 160). |
| `is_primary` | `true`/`false`. Como mucho una principal por acabado en el manifiesto. Se fija con el servicio del panel (la anterior deja de serlo). |
| `sort` | Opcional: ordena entre sí las fotos nuevas de un acabado. Se añaden **detrás** de las que ya tiene. |
| `source_kind`, `source_url`, `license`, `attribution` | Procedencia, validada como en el panel (`finish_media.clean_provenance`): origen obligatorio (nunca `unknown`); licencia o autorización obligatoria salvo `own_photo`; `source_url` opcional, http/https. |

**Reglas.**
- Se valida **todo** el manifiesto antes de escribir y se informa fila por fila: `ok`, `skip-duplicate` o `error` con
  el motivo. Con un error no se escribe nada y el comando termina con error (también con `--dry-run`).
  `--dry-run` no escribe ni guarda ningún archivo.
- Mismos límites y la misma tubería que el panel: tope de tamaño antes de leer, tipo decidido por el decodificador,
  recodificación (`storefront_media.store`), `FINISH_IMAGE_MAX_PER_COLOUR` (contando las fotos que ya hay) y
  `finish_media.place`, que bloquea el modelo y comprueba otra vez el color.
- **Nunca sobrescribe**: añade. Una fila cuyo contenido ya está en ese acabado se omite, así que repetir el manifiesto
  no crea nada. Sin columna nueva: se compara el SHA-256 del archivo de origen y el de su recodificación con el de los
  archivos que ya muestra el acabado (leídos del almacenamiento) y con el SHA-256 de origen que guardó el resumen de
  una importación anterior. La misma foto para dos colores de un modelo es un error. Si una foto que ya tiene el
  modelo no se puede leer y ninguna importación anterior registró su SHA-256, las filas de ese modelo dan error (no
  se puede descartar un duplicado ni la foto de otro color).
- La comprobación de duplicados **se repite con el modelo bloqueado**, dentro de la transacción: si entretanto otra
  ejecución o el panel colocó esa misma foto, la fila se omite (y su archivo se libera); si la colocó en otro color,
  la ejecución entera se deshace.
- Todo o nada: los archivos se guardan primero y se colocan en **una** transacción; si algo falla, cada archivo
  guardado por la ejecución se libera con `storefront_media.release`, también si se interrumpe (Ctrl+C).
- Auditoría con empresa y actor: la de siempre por archivo (`storefront_image_uploaded`), por foto
  (`finish_image_added`, `finish_image_primary_changed`) y un resumen `finish_images_imported` con los recuentos, el
  SHA-256 del manifiesto y, por foto, su dirección y el SHA-256 de origen.
- `--actor`: usuario activo con `products.manage` en esa empresa. La empresa sale del comando, nunca del manifiesto.

**La licencia la verifica una persona en el panel, después.** El comando nunca marca una licencia como verificada:
cada foto importada queda «sin verificar» y, salvo una foto propia, aparece en el informe F4 (`unverified_license`) hasta que alguien revisa
el documento de la licencia y la marca en la galería del acabado (D-PRC-2). Las fotos de prensa de fabricantes siguen
`BLOCKED: LICENSING` mientras no haya una licencia demostrada.

## 11. Fase 1.2 — catálogo visual de equipos nuevos (2026-11-22/23)

Orden del propietario «FASE 1.2 — catálogo visual premium de iPhone». Primero se auditó qué había: casi todo lo que pide
la orden ya estaba en la Fase 1 (PR A–G). La Fase 1.2 completa lo que faltaba sin rehacer nada.

**Clasificación (código de master `79058ac`):**

| Pedido | Estado | Dónde |
|---|---|---|
| Colores, capacidades, SIM y versiones por modelo (sin compartir entre generaciones) | IMPLEMENTADO | dataset §5; 49 completos, 6 parciales |
| Matriz verificable modelo × capacidad × color × SIM/versión | IMPLEMENTADO (#387) | `reference_matrix`; `docs/catalog-reference-matrix.csv` (1520 filas, una prueba exige que coincida con el dataset) |
| Números de modelo visibles | IMPLEMENTADO (#387) | vista previa de importación del panel; columnas `model_numbers` (enlazados por región) y `model_numbers_unlinked` |
| Galería por acabado con procedencia, licencia, alt y orden | IMPLEMENTADO (Fase 1) | §4, PR C/E |
| Vista de cada foto (principal, frontal, posterior, lateral) | IMPLEMENTADO (#388, `0185`) | `ModelFinishImage.view` |
| Reemplazar una foto sin perder su lugar | IMPLEMENTADO (#388) | POST `…/finish-images/` con `replace=<id>`; la licencia vuelve a «sin verificar» |
| Cobertura de fotos y colores sin fotos | IMPLEMENTADO (#387) | `report_finish_coverage`; «Imágenes» del panel lista los acabados sin foto |
| Importar fotos de forma segura e idempotente | IMPLEMENTADO (#389) | `import_finish_images`, §10 |
| Muestras de color configurables, aproximaciones marcadas | IMPLEMENTADO (#388, `0185`) | `swatch_is_approximate` (empresa y modelo); muestra propia por modelo (`ModelOption.swatch_hex`) |
| Configurador: color cambia foto y miniaturas, enlace navegable, sin parpadeo | IMPLEMENTADO (Fase 1, PR D) | `?variante=`; E2E `catalog-f12` |
| Carrito, checkout y caja conservan foto y configuración | IMPLEMENTADO (Fase 1, PR F/G) | E2E `catalog-f12`, `pos-quick-device` |
| Fotos autorizadas por color | **BLOCKED: LICENSING** | 0 de 205 acabados con foto |
| Códigos de color aprobados | **BLOCKED: propietario** | propuesta de 205 aproximaciones fuera del repositorio |

**Decisiones:**
- **D-F12-1.** Una muestra por modelo tiene prioridad sobre la de la empresa: «Azul» del iPhone 13 y del iPhone 15 comparten la opción de la empresa, pero no el tono. El orden en todas partes es foto real, luego muestra del modelo, luego muestra de la empresa, luego sólo el nombre.
- **D-F12-2.** «Aproximada» se ve sólo en el panel. La tienda muestra el color; la API pública no dice si es aproximado ni de dónde viene la foto.
- **D-F12-3.** La marca «aproximada» cambia sólo cuando se envía. Guardar un código nuevo sin la marca conserva la anterior, y quitar la muestra del modelo la borra también. Quitar un color de la paleta guarda la muestra del modelo en la auditoría (`removed_swatches`).
- **D-F12-4.** Reemplazar una foto es otra foto: hay que dar su procedencia y su licencia queda sin verificar. El archivo anterior se borra sólo si nada lo usa.
- **D-F12-5.** Ninguna aproximación de color entra al repositorio: no es un dato verificado del fabricante. Se aplica a una empresa sólo con su GO, siempre marcada «aproximada».

**Licencias en producción (lectura del 2026-11-22):**
- Los 14 productos tienen la foto enlazada a sitios ajenos: 5 al CDN de Apple, 3 a la propia API, y el resto a Mercado Libre, Coolbox, Ripley, Falabella y una tienda local.
- Las 16 imágenes subidas desde el panel tienen el origen «desconocido» y ninguna licencia verificada.
- Nada de eso se cambió. El propietario decide si las reemplaza, y queda como `BLOCKED: LICENSING`.

**Ensayo de la release** (`79058ac` sobre una copia aislada del backup del día, imagen de producción construida en prod-02, salida a internet bloqueada):
- `0185` tarda unos 6 s y los datos no cambian.
- El código de `ed9f5e0` funciona sobre el esquema nuevo: humo 32/32 e inserciones con el ORM anterior.
- La importación sintética entra a la primera y repetirla escribe 0.
- Ninguna licencia queda verificada sola.
- Pruebas de la fase dentro de la imagen OK.
- Volver a `0184` y avanzar de nuevo funciona.
- Kit en `backups/release-f12/` de prod-02.

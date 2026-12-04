# Auditoría de seminuevos — 2026-12 (USED-DEVICES-FLOW)

El código citado como «corregido» es el del PR #486 (`feat/used-devices-flow`), **fusionado en `master` con el merge
`a91951cf` y SIN DESPLEGAR**: necesita su propio release y su GO. Fuera de R18 (congelada en `c1f76641`). Verificado en
código, migraciones y pruebas; las líneas citadas son las de master `a91951cf`.

Clasificación: **IMPLEMENTADO** · **PARCIAL** · **PENDIENTE** · **PROPUESTA** · **BLOCKED**.

## 1. Resumen

- La ficha por equipo, la inspección, la publicación individual y las fotos propias **ya estaban implementadas y
  aplicadas por el servidor** (USED-READY-01, UNIT-PHOTO-02, USED-UNIT-OWN-GATE-01). Ninguna regla de publicación
  depende sólo de la interfaz.
- Hueco de servidor encontrado y **corregido** en #486: los textos que lee el comprador (texto alternativo y
  nota de defecto de una foto, «Detalles para el comprador», «Defectos», «Accesorios») aceptaban el IMEI completo o
  la serie del equipo, que la tienda publicaba tal cual. Ahora se rechazan con `private_identifier` (§3): números de
  14–16 dígitos con forma de IMEI (también con separadores, espacios invisibles o dígitos de ancho completo) y partes
  del IMEI (7+ dígitos seguidos) o de la serie (6+ caracteres seguidos con al menos un dígito) del propio equipo. Los textos anteriores a la regla se listan
  con `check_unit_public_texts` (sólo lectura, sólo ids).
- Flujo del personal en el teléfono **mejorado** (§5): cámara (`capture`), varias fotos a la vez, reducción en el
  teléfono de fotos grandes, «Cambiar lado» de una foto equivocada y una guía opcional de fotos recomendadas.
- E2E nueva en Chromium y WebKit con su propio flujo de CI (§6).
- Plantillas: cubren lo que el personal llena; huecos documentados, **sin cambios de formato** (§7).

## 2. Ficha por equipo (`StockUnit`, `backend/store/models.py:12315`)

| Dato | Estado | Dónde |
|---|---|---|
| IMEI / IMEI 2 | IMPLEMENTADO — únicos por empresa salvo anulados | `models.py:12377-12378`, restricciones en `Meta` |
| Número de serie | IMPLEMENTADO — opcional si la variante lleva IMEI y trae uno válido (SERIAL-OPTIONAL-01) | `models.py:12376`; `stock_unit_services.py` (`clean_unit`) |
| Modelo / variante | IMPLEMENTADO — `product` es la variante (modelo + opciones), línea `used` | `models.py` `StockUnit.product`; `device_catalog.set_variant` |
| Capacidad, color, región | IMPLEMENTADO — opciones de la variante por rol (región = procedencia) | `VariantAttribute.ROLE_*` (`models.py:13297`); `device_catalog.resolve_variant_spec` |
| Salud de batería | IMPLEMENTADO — 0–100 o vacío («no informado») | `models.py:12416`, restricción `battery_health <= 100` |
| Grado estético | IMPLEMENTADO — escala propia de cada empresa | `models.py:12419`, `CosmeticGrade` `models.py:13746` |
| Estado funcional | IMPLEMENTADO — `full` / `with_faults`; «con fallas» exige «Defectos» | `models.py:12469`; `stock_unit_services.refuse_undescribed_faults` |
| Defectos | IMPLEMENTADO — texto público (500) | `models.py:12473` |
| Reparaciones / piezas reemplazadas | **PENDIENTE** — no hay campo; hoy sólo cabe en «Defectos» o en notas internas | — |
| Accesorios | IMPLEMENTADO — texto público (300) | `models.py:12475` |
| Precio individual | IMPLEMENTADO — `sale_price` propio, sin precio de respaldo; sólo `products.manage` | `models.py:12426`; `stock_unit_views.py:577` |
| Garantía | IMPLEMENTADO — días propios, si no la de la empresa, si no su política; `products.manage` | `models.py:12467`; `stock_unit_views.py:585`; `device_catalog.public_unit` |
| Inspección | IMPLEMENTADO — `pending/approved/rejected`, nota, quién y cuándo; `inventory.units.inspect` | `models.py:12451`; `used_unit_services.py:231`; `stock_unit_views.py:647` |
| Evaluación técnica detallada (checklist de pruebas) | **PARCIAL** — sólo estado funcional + defectos + batería + grado; no hay lista de pruebas (Face ID, cámaras, altavoces…) | — |
| Evidencia privada de la inspección | **PENDIENTE** — el almacén privado de evidencias es de órdenes de reparación (`RepairEvidence`), no de equipos | `evidence_services.py` |
| Fotos propias | IMPLEMENTADO — `UnitPhoto`, máx. 12, lado, principal, orden, atestación | `models.py:13771`; `unit_media.py` |
| Publicación | IMPLEMENTADO — por equipo, `inventory.adjust` + `products.manage`; restricción de BD «publicado ⇒ inspección aprobada» | `used_unit_services.py:276`; `models.py:12541-12542` |
| Disponibilidad en caja | IMPLEMENTADO — exige inspección aprobada y precio propio > 0; la publicación no se pide | `used_unit_services.py:127` (`sale_refusal`), `:199` (`till_refusal`) |
| Disponibilidad en la tienda | IMPLEMENTADO — `web_ready_q`: precio > 0, aprobada, publicada, ≥ 1 foto pública; se lee al consultar | `used_unit_services.py:103`; `device_catalog.py:1344` |
| Reinspección tras devolución | IMPLEMENTADO — vuelve a pendiente y despublicado | `used_unit_services.py:306` |

## 3. Fotos: separación, privacidad y archivos

| Regla | Estado | Dónde / prueba |
|---|---|---|
| Las fotos de referencia del modelo nunca se mezclan con las del equipo en la página pública | IMPLEMENTADO — la línea seminueva sólo pasa `chosen.photos` a la galería (`source="device"`); la API pública sólo da `unit_media.public_photos` | `frontend/app/components/v4/ModelConfiguratorV4.tsx:523-537`; `device_catalog.py:1425`; `test_unit_photos` («a used variant never shows its catalogue picture») |
| Sólo fotos confirmadas («Confirmo que esta foto es de este equipo exacto») y verificadas son públicas | IMPLEMENTADO | `unit_media.py:93` (`public_photos_q`), `:503` (`attest`) |
| El público nunca ve el IMEI completo ni la serie | IMPLEMENTADO — `imei_hint` = últimos 4; la serie no sale | `device_catalog.py:1314`, `:1444`; E2E paso 4 |
| Textos públicos sin IMEI/serie | **CORREGIDO en #486** (era hueco) — número largo de cualquier equipo (14–16 dígitos seguidos, o en 2–4 grupos sólo si un grupo tiene 6+ dígitos o son exactamente 15 y pasan Luhn; así las listas de precios, capacidades, fechas y teléfonos pasan) o parte del propio equipo (7 dígitos seguidos del IMEI / 6 caracteres seguidos de la serie con al menos un dígito: umbrales por omisión, D-USED-6); al editar sólo se comprueba lo que cambia; `check_unit_public_texts` lista por id los textos ya guardados | `backend/store/unit_privacy.py`; `stock_unit_services.refuse_private_identifiers`; `unit_media._refuse_private`; `management/commands/check_unit_public_texts.py` |
| EXIF (GPS, cámara, serie de la cámara) eliminado al subir | IMPLEMENTADO — se vuelve a codificar desde los píxeles; se aplica antes la orientación EXIF | `storefront_media.py:128-155`; `test_used_devices_flow.HostileFileTest`; E2E paso 2 |
| Tipo decidido por el decodificador: sólo PNG/JPEG/WebP de un fotograma (MPO, el JPEG de varias imágenes de algunas cámaras, se acepta y se reduce a JPEG); SVG, GIF, HTML rechazados | IMPLEMENTADO | `storefront_media.py:96` |
| Políglota (JPEG + HTML/ZIP detrás) | IMPLEMENTADO — la carga no llega al archivo guardado | `test_used_devices_flow`; E2E paso 2 |
| Tope de tamaño antes de leer (8 MB) y de píxeles (40 MP) | IMPLEMENTADO | `storefront_media.py:75`, `:112` |
| Servido con su tipo y `nosniff` | IMPLEMENTADO | `storefront_media_views.py:88` |
| El nombre original no llega a la dirección | IMPLEMENTADO | `test_used_devices_flow` |
| Lo que la foto MUESTRA (pantalla «Información», bandeja SIM, etiqueta de la caja) | **PARCIAL** — no se puede comprobar por servidor; ahora el inspector ve el aviso antes de confirmar y la guía lo recuerda | `UnitPhotoManager.tsx` |
| HEIC | Fuera de alcance — iOS Safari convierte a JPEG con el `accept` actual; un `.heic` de otra fuente se rechaza con mensaje claro | `storefront_media.py:104` |

## 4. Reglas de publicación (servidor)

Todas en `used_unit_services.used_unit_publish_blockers` (`used_unit_services.py:186`) y aplicadas en
`set_publication` (`:276`), la única ruta que pone `published_online` en verdadero (búsqueda en todo `backend/store`).
Lo ponen en falso: `set_publication(published=False)`, el rechazo de la inspección (`set_inspection`, `:254-255`) y la
reinspección tras una devolución (`require_reinspection`, `:318-319`).

| Regla | Estado | Prueba |
|---|---|---|
| Sin inspección aprobada no se publica (409 `not_inspected` / `inspection_rejected`) + restricción de BD | IMPLEMENTADO | `test_used_ready.PublicationApiTest`; E2E paso 1 |
| Sin precio propio > 0 no se publica (409 `no_price`) | IMPLEMENTADO | ídem |
| Sin al menos una foto pública no se publica (409 `no_photo` / `photo_not_attested`) | IMPLEMENTADO — mínimo `MIN_REAL_PHOTOS = 1` (`:47`) | `test_unit_photos`; E2E paso 1 |
| Quitar la última foto pública o el precio lo saca de la tienda SIN despublicarlo | IMPLEMENTADO — `web_ready_q` se evalúa al consultar | `test_used_ready.WebRuleTest.test_deleting_the_last_photo_takes_it_off_the_web_without_unpublishing`, `…test_each_condition_alone_hides_it` |
| Rechazar la inspección o la reinspección tras una devolución lo DESPUBLICAN | IMPLEMENTADO | `test_used_ready.InspectionApiTest.test_a_rejection_needs_its_reason_and_takes_the_device_off_the_web`, `TillTest.test_a_returned_device_is_inspected_again` |
| Publicar pide `inventory.adjust` + `products.manage`; inspeccionar y confirmar una foto, `inventory.units.inspect`; subir fotos, `inventory.adjust` | IMPLEMENTADO | `stock_unit_views.py:647`, `:673`, `:760`, `:841` |

Ninguna regla era sólo de cliente: `publicationBlockers` (`UsedUnitsPanel.tsx`) repite la del servidor para no ofrecer
un botón que el servidor negaría.

**PROPUESTA (decisión del propietario):** exigir más de una foto (p. ej. frente y reverso) o batería, grado y estado
funcional antes de aprobar la inspección. Hoy el servidor no lo pide; la interfaz sólo lo recomienda.

## 5. Flujo del personal en el teléfono

Recorrido real en navegador a 390 px táctil, instancia aislada, datos e imágenes sintéticos
(`frontend/e2e/used-devices-flow.spec.ts`, paso 4): registrar → evaluar → fotos con la cámara y varias a la vez →
quitar la equivocada → reemplazar → corregir el lado → defecto → reordenar → precio con confirmación → aprobar →
confirmar fotos → publicar → verlo como cliente.

Hallazgos y lo hecho:

| Hallazgo | Estado |
|---|---|
| Sólo un archivo por vez y sin cámara directa | CORREGIDO — «Tomar foto» (`capture="environment"`) y «Nueva foto» (`multiple`); cada archivo se sube en orden y uno rechazado se nombra sin detener a los demás |
| Una foto de 48–50 MP de un teléfono choca con el tope de 40 MP / 8 MB y tarda en subir por datos | CORREGIDO — el teléfono la reduce a 2400 px (lo que el servidor guarda) antes de enviarla (`frontend/app/lib/unit-photo-prepare.ts`); ante cualquier fallo envía el original y responde el servidor |
| No había forma de corregir el lado de una foto mal etiquetada (el servidor sí lo permitía) | CORREGIDO — «Cambiar lado» en cada foto (`PATCH`); si estaba confirmada, la confirmación se retira (regla del servidor) |
| Sin guía de qué fotos tomar | CORREGIDO (ligero y opcional) — «Fotos recomendadas», ver abajo |
| El inspector no tenía recordatorio de privacidad al confirmar | CORREGIDO — aviso visible sólo para quien confirma |
| Tras «Guardar», pulsar «Editar» antes de que la lista recargue abría la ficha VIEJA (sin las fotos recién subidas ni los datos guardados) — lo encontró la E2E | CORREGIDO — la fila toma al instante la respuesta del servidor (`UsedUnitsPanel.tsx`, `keep`); prueba de regresión en `used-devices-flow.test.tsx` |
| La casilla de confirmación es controlada: marca al responder el servidor | Comportamiento correcto; sin cambio |
| Cabecera pública a 390 px: una tienda SIN logo y con nombre largo desborda 87 px (la marca es `shrink-0`) | **PENDIENTE** — fuera de las pantallas de seminuevos (`frontend/app/components/Header.tsx`, que además tiene cambios locales del propietario); la E2E usa un nombre corto y lo documenta |
| Registrar el equipo desde el teléfono | Cubierto por la recepción existente (`inventory-receive*.spec.ts`); aquí se registra por la misma API |

### Juego de fotos recomendado (guía opcional, nunca obligatoria)

En orden de lectura del comprador; cada paso prepara el lado y el texto:

1. Frente con la pantalla encendida (`main`) — pantalla neutra, nunca «Información» ni datos de una persona.
2. Frente con la pantalla apagada (`front`) — luz de lado para ver rayones.
3. Reverso (`back`).
4. Lateral izquierdo (`left`) · 5. Lateral derecho (`right`).
6. Borde superior (`top`) · 7. Borde inferior, puerto de carga (`bottom`).
8. Cámaras traseras de cerca (`other`, texto «Cámaras traseras de cerca»).
9. Cada defecto visible (`defect`, con qué muestra).
10. Accesorios incluidos (`other`) — tapando la etiqueta de la caja (lleva IMEI y serie).

La evidencia de la inspección (diagnóstico, capturas de Ajustes) **no** va aquí: estas fotos son públicas. Para ella
falta un almacén privado por equipo (PENDIENTE, §2). Con el máximo de 12 fotos caben las 9 tomas fijas y hasta 3
defectos; PROPUESTA: subir el máximo a 15 (`UNIT_PHOTO_MAX_PER_UNIT`) si el propietario quiere más defectos.

## 6. Pruebas

- Backend `store.test_used_devices_flow` (18): archivos hostiles en la ruta de fotos del equipo, EXIF/GPS,
  políglota, tamaño, permisos, aislamiento entre empresas, textos con IMEI/serie (separadores, Unicode, partes del
  propio equipo, listas que no disparan), textos anteriores a la regla, `check_unit_public_texts` y el recorrido
  completo por API.
- Frontend `__tests__/used-devices-flow.test.tsx` (13): cámara/varias, rechazo parcial y reintento sólo de las
  rechazadas, guía, cambiar lado, aviso de privacidad, reducción de tamaño y formato de salida, ficha que no se reabre
  vieja.
- E2E `frontend/e2e/used-devices-flow.spec.ts` (4) en Chromium y WebKit: no publicable sin foto/precio/inspección;
  archivos inválidos y maliciosos; permisos y empresas; recorrido en el teléfono y vista del cliente (sólo sus
  fotos confirmadas, sin IMEI ni serie, galería con texto alternativo, sin desborde; la foto de 3200 px sale del
  teléfono a 2400 px). Flujo de CI
  `.github/workflows/e2e-used-devices.yml` (base desechable `blackdog_e2e`).

## 7. Plantillas de carga (fase 6)

Oficiales: `GET /api/admin/inventory/units/import/template/?line=new|used` (`import_views.py:662`), definidas en
`unit_import_services.py:268-288` («Stock de equipos nuevos» / «Stock de seminuevos»).

| Columna que el personal llena | Nuevos | Seminuevos |
|---|---|---|
| Sucursal, Modelo, Capacidad, Color, SIM, Versión (región / país de venta) | sí | sí |
| IMEI 1, IMEI 2, Serie | sí | sí |
| Proveedor, Costo | sí | sí |
| Precio de venta | sí (propuesta para la variante, NEW-TEMPLATE-PRICE) | sí (precio propio) |
| Estado estético, Salud de batería (%), Estado funcional, Defectos, Accesorios, Garantía (días), Detalles para el comprador | — (se rechazan en la de nuevos) | sí |
| Fecha de ingreso, Observaciones (notas internas) | sí | sí |

Tipos de ingreso: `purchase` (compra a proveedor), `opening` (inventario inicial) y `existing` (inventario existente)
se eligen **al subir el archivo**, no en una columna (`unit_import_services.py:600`; `stock_unit_views.py:162`). Es
correcto: el mismo archivo sirve a los tres.

Huecos (sin cambiar formatos; el kit `stockreal-preview-r17` depende de ellos):

- **Reparaciones / piezas reemplazadas**: no hay columna (ni campo). Hoy van en «Defectos» (público) u
  «Observaciones» (interno). PROPUESTA con decisión del propietario: campo propio + columna al final.
- **Inspección y fotos**: no se cargan por archivo, a propósito: todo equipo entra pendiente y sin publicar
  (`test_used_ready.UnitImportTest`).
- Los textos para el comprador de un archivo ahora también rechazan un número con forma de IMEI o parte del IMEI/serie
  del propio equipo (error de fila). **Aviso para el kit `stockreal-preview-r17`**: el formato no cambia, pero una
  fila así deja de cargarse.

**No se cambió ninguna plantilla.**

## 8. Dependencias del propietario

- D-USED-1: ¿mínimo de fotos mayor que 1 o tomas obligatorias? (hoy 1 confirmada).
- D-USED-2: ¿exigir batería, grado y estado funcional para aprobar la inspección?
- D-USED-3: ¿añadir un campo «Reparaciones / piezas reemplazadas» (público o interno) y su columna en la plantilla?
- D-USED-4: ¿crear un almacén PRIVADO de evidencia de inspección por equipo?
- D-USED-5: ¿subir el máximo de fotos por equipo de 12 a 15?
- D-USED-6: umbrales de «parte del propio equipo» (por omisión 7 dígitos del IMEI y 6 caracteres de la serie) y si
  «S/ 12345678901234» (14 dígitos seguidos) debe seguir rechazándose.
- `python manage.py check_unit_public_texts --json`: sólo DESPUÉS de desplegar #486 (su propio release y su GO), y en
  producción sólo en modo lectura con el GO de esa operación (sesión principal).
- Quitar fondos de fotos: sigue esperando la herramienta aprobada (UNIT-PHOTO-02).

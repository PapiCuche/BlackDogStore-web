# ADR — TRADE-IN V2 · Cotizador de equipos usados (PR A: auditoría y contrato)

Estado: **PROPUESTA** (diseño). Este PR sólo añade este documento: no cambia código, migraciones ni pantallas.

Encargo: rediseño del cotizador de parte de pago según los requisitos del propietario (selector visual, catálogo de
precios base, motor de factores, cálculo con instantánea, asistente de inspección, cotización, negociación, relación con
la compra del equipo nuevo, recepción definitiva, pantallas, seguridad y pruebas). **Casi todo el valorizador ya existe**
(TRADE-IN VALUATION PRO, fases 1–8, en `master` y en producción desde R17). Este documento:

1. mide cada requisito contra el código con `archivo:línea`;
2. dice qué se reutiliza tal cual;
3. diseña **sólo el delta**;
4. hace explícito el paso de la parte de pago **referencial** a la **comercial**, que hoy está bloqueado por D1–D12.

Este documento no es asesoría tributaria ni legal: lo fiscal se plantea como preguntas para el contador.

Orden de autoridad: código > migraciones > tests > docs. Las referencias son de `master` `b56dc952` (2026-12-05). Las
rutas sin prefijo son de `backend/store/` y las de `frontend/` llevan su prefijo.

Documentos relacionados (siguen vigentes y este no los reemplaza):

- [adr-trade-in-valuation.md](adr-trade-in-valuation.md): valorizador. Contrato vigente de las fases 1–8.
- [adr-trade-in.md](adr-trade-in.md): recepción y crédito en caja (TRADE-IN-01B/01C). Sigue en PROPUESTA y bloqueado.
- [decisiones-propietario-trade-in.md](decisiones-propietario-trade-in.md): decisiones D1–D12.
- [adr-device-selector.md](adr-device-selector.md): selector compartido.
- [auditoria-seminuevos-2026-12.md](auditoria-seminuevos-2026-12.md): ficha, fotos y publicación de seminuevos.

---

## 0. Resumen

- **Lo que ya existe** (IMPLEMENTADO, en producción con 0 capacidades concedidas y sin el cron de vencimiento):
  - un tarifario por empresa con versiones que sólo se añaden, aprobación y vigencias;
  - Excel de entrada y salida;
  - un motor de reglas versionado y puro, con Decimal, orden determinista, topes, «sin doble penalización» y bloqueos
    que nunca son descuentos;
  - la comprobación de identidad asistida, con IMEI guardado sólo como resumen con clave y sus últimos 4 dígitos;
  - la evaluación con instantánea congelada;
  - la cotización de recepción con revisiones, aprobación, vigencia exacta, A4 / 80 mm / ESC-POS, QR y página pública;
  - el asistente de 5 pasos;
  - el bloque referencial dentro de la cotización de venta.
- **Lo que falta**:
  - **selector**: marca/familia, color con su foto y tarjeta del equipo;
  - **tarifario**: categoría, precio por sucursal, cambio masivo por % y duplicar;
  - **motor**: respuesta numérica (ciclos), tope por regla, bloqueo de operador, factores comerciales y redondeo V5;
  - **asistente de 10 pasos**: guardado por paso, impacto inmediato y fotos de estado privadas;
  - **negociación**: precio pedido por el cliente y límites de ajuste por rol/sucursal;
  - **estados del propietario**, derivados y no nuevos;
  - **flujo comercial explícito** (recepción, crédito, cobro, comprobante y compra): sigue **BLOCKED** por D1–D12 y
    el contador.
- **No se cambia en silencio**: la parte de pago sigue siendo **referencial**. Ninguna slice B–F crea crédito, stock,
  compra, pago ni comprobante. La G es la única que lo haría, y sólo con las decisiones cerradas.

---

## 1. Estado por requisito

Clasificación: `IMPLEMENTADO` · `PARCIAL` · `PENDIENTE` · `PROPUESTA` · `BLOCKED`.

### 1.1 Selector visual

| Requisito | Estado | Evidencia |
|---|---|---|
| Reutilizar «Vender equipo por modelo» | **IMPLEMENTADO** (lógica y chips) | `TariffDevicePicker.tsx:144` usa `spaceFromPalette(palette,"used")` y `:229` usa `ConfiguratorStep`. Ambos son los mismos de la caja: `frontend/app/admin/lib/device-configurator.ts:74-165` y `frontend/app/admin/components/DeviceConfigurator.tsx:32`. No usa `PosDevicePicker` (`frontend/app/admin/sales/pos/PosDevicePicker.tsx:100`): su API `pos_device_services.configurations` sólo sirve la línea nueva (`pos_device_services.py:75`, `:250`). |
| Marca | **PENDIENTE** | `ProductModel` no tiene marca (`models.py:13206`). La marca sólo existe como texto del tarifario (`models.py:6098`). |
| Familia | **PARCIAL** | `ProductModel.category` (`models.py:13210`) existe, pero el selector sólo busca el modelo por texto (`TariffDevicePicker.tsx:121-130`). |
| Modelo, capacidad, SIM, región, sólo combinaciones válidas | **IMPLEMENTADO** | Las combinaciones válidas las da el servidor (paleta menos exclusiones): `device-configurator-palette.ts:27-47`. Un paso no cierra opciones de los anteriores (`device-configurator.ts:101`) y se autocompleta cuando hay una sola opción (`:140`). El paso con la tarifa es `tariff/match/` (`trade_in_assessment.py:99-140`), con 409 `tariff_ambiguous` y `tariff_missing`. |
| Color | **PARCIAL** (a propósito) | El paso de color se filtra (`TariffDevicePicker.tsx:146`) porque el color no cambia el precio (`adr-trade-in-valuation.md` §8.1). |
| Variante exacta | **PARCIAL** | `chosenCombination` exige una combinación exacta (`device-configurator.ts:165`). La evaluación guarda la entrada del tarifario y las palabras copiadas (`models.py:6814-6820`), no las opciones elegidas: la recepción (G) no podría resolver la variante usada. |
| Foto autorizada por modelo y color, si no un marcador neutro | **PARCIAL** | La paleta trae la foto de cada color (`model_palette.py:810`, de `finish_media.chip_pictures` `finish_media.py:217`; las de demostración no salen). El chip dibuja la foto, si no la muestra de color, si no el nombre; nunca la foto de otro color (`DeviceConfigurator.tsx:84-94`). El marcador `ImagePending` existe (`frontend/app/components/ImagePending.tsx:14`), pero el selector de parte de pago no tiene tarjeta con foto. |
| Chips o tarjetas, responsive | **IMPLEMENTADO** (chips) | Chips de 44 px con `flex-wrap` (`DeviceConfigurator.tsx:61`, `:70`). E2E a 320 px (`frontend/e2e/trade-in.spec.ts:467`). No hay tarjeta de equipo. |

### 1.2 Catálogo de precios base por empresa

| Requisito | Estado | Evidencia |
|---|---|---|
| Por empresa, sin precios en código | **IMPLEMENTADO** | `TradeInTariffEntry` (`models.py:6087`) y `TradeInTariffVersion` (`:6138`), siempre con `company` y `PROTECT`. |
| Marca, modelo, capacidad, SIM, región | **IMPLEMENTADO** | `models.py:6098-6102`. La identidad es `device_key`, única por empresa (`:6104`). Hay enlace opcional al modelo del catálogo (`:6096`). |
| Variante | **PARCIAL** | No distingue color, a propósito. La SIM y la región vacías valen como comodín (`trade_in_assessment.py:117-124`). |
| Categoría | **PENDIENTE** | No hay campo. |
| Moneda | **IMPLEMENTADO** | `currency` va por versión y se copia de la empresa (`models.py:6183`). |
| Vigencia | **IMPLEMENTADO** | `valid_from` / `valid_until` (`models.py:6193-6194`). La versión en vigor sale de `trade_in_tariff.effective_version` (`trade_in_tariff.py:368`): una versión vencida no devuelve la anterior. |
| Precio por sucursal | **PENDIENTE** | El tarifario es de la empresa. |
| Alta, edición y desactivación | **IMPLEMENTADO** | `trade_in_tariff.py:453` (`create_entry`), `:490` (`propose_version`), `:616`/`:645` (desactivar y reactivar; nunca se borra). Pantalla: `TariffWorkspace.tsx:98` y `TariffEntryPanel.tsx:137`. |
| Importar y exportar | **IMPLEMENTADO** | `trade_in_tariff_io.py:255` (`preview`) y `:310` (`apply`): todo o nada, con `preview_stale`. Exportación en `:102`. La pantalla es `TariffImportPanel.tsx:48`, con tope de 960 KB. |
| Duplicar listas | **PENDIENTE** | No hay acción de duplicar en la pantalla ni en la API. |
| Cambio masivo por % | **PENDIENTE** | Sólo por Excel. El único porcentaje es la tolerancia de la política (`models.py:6016`). |
| Versiones e historial de quién cambió | **IMPLEMENTADO** | `proposed_by`, `decided_by`, `approval_kind`, `approval_reasons` y `previous` (`models.py:6202-6212`). Una versión decidida es inmutable (`TERMS_FIELDS`, `save()`/`delete()`). Cada escritura se audita (`trade_in_tariff.py:398`). |
| Sin precio base: no hay cálculo automático | **IMPLEMENTADO** | `tariff_missing` en `trade_in_assessment.py:434-435` y en `match_tariff` (`:136`). |
| Sin precio base: valoración manual autorizada | **PENDIENTE** | Hoy, sin tarifa, no hay valoración posible (§3.6). |

### 1.3 Motor de factores

| Requisito | Estado | Evidencia |
|---|---|---|
| Grupos: estética, pantalla, batería, funcional, historial y reparaciones, accesorios | **IMPLEMENTADO** | `TradeInFactorGroup.kind` (`models.py:6302`): battery, cosmetic, functional, repairs, accessories, custom. Las preguntas son datos de la empresa (`TradeInFactor`, `:6326`). |
| Batería en % | **IMPLEMENTADO** | `input=percent` con rangos `[gte, lt)` (`models.py:6514-6516`, `trade_in_valuation.py:161`). |
| Ciclos de batería | **PENDIENTE** | Las respuestas numéricas sólo admiten 0–100 (`trade_in_valuation.py:136-146`) y los rangos son `Decimal(5,2)`. |
| Pieza reemplazada o desconocida | **IMPLEMENTADO** | Resultado `replaced` (`models.py` `CHECK_OUTCOMES`) o `choice` de la empresa. |
| Pruebas funcionales | **IMPLEMENTADO** | `input=check` con seis resultados cerrados (`trade_in_valuation.py:133`). |
| Efecto fijo o en % | **IMPLEMENTADO** | `fixed`, `percent` y `repair_cost` (`models.py:6517-6519`). El % se calcula **sobre el valor base**, nunca compuesto (`trade_in_valuation.py:175-180`). |
| Condiciones | **IMPLEMENTADO** | `when_outcome` / `when_percent_*`, con al menos una condición por CHECK (`models.py:6514-6516`). Se aplican filtros por marca, modelo o `product_model` (`:6350-6353`). |
| Prioridad | **IMPLEMENTADO** | `priority` (`models.py:6520`). Una regla de importe por factor (`trade_in_valuation.py:183`). |
| Combinabilidad | **IMPLEMENTADO** | `combine=max\|sum` por grupo (`models.py:6304`). |
| Evitar doble penalización | **IMPLEMENTADO** | `component` (`models.py:6348`) y la selección voraz determinista (`trade_in_valuation.py:245-266`). |
| Tope por grupo | **IMPLEMENTADO** | `group_cap_percent` (`models.py:6306`). |
| Tope por regla | **PENDIENTE** | No existe. |
| Evidencia requerida | **PARCIAL** | Existe la marca `requires_photo` (`models.py:6355`), pero no hay dónde guardar la foto: `ChecklistStep.tsx:135-137` dice «por ahora no se sube». |
| Bandera de bloqueo | **IMPLEMENTADO** | Efecto `not_eligible` (`models.py:6501-6506`) y bloqueos de seguridad (`trade_in_eligibility.py:63-81`). |
| Versión de reglas | **IMPLEMENTADO** | `TradeInRuleSetVersion` (`models.py:6386`) con `snapshot` congelado (`:6423`). Quien contribuye no aprueba (`contributor_ids`, `:6426`). |
| iCloud / Buscar, bloqueo de activación | **IMPLEMENTADO** (bloqueante) | `activation_lock` y `previous_account` (`trade_in_eligibility.py:69-70`). `activation_lock` está en el mínimo obligatorio (`:78`). |
| MDM | **IMPLEMENTADO** | `mdm_enrolled` (`trade_in_eligibility.py:71`). Es obligatorio por omisión y la empresa puede apagarlo. |
| IMEI en lista negra | **IMPLEMENTADO** | `theft_or_loss_report` (mínimo) y el registro `reported` de la consulta manual (`trade_in_eligibility.py:629-634`). |
| Propiedad | **IMPLEMENTADO** | `ownership_unproven` (mínimo). |
| Bloqueo de operador | **PENDIENTE** | No está en `BLOCKERS`. Hoy sólo se cubre como bloqueo propio de la empresa (`extra_blockers`, `models.py:6024`). |
| Accesorios | **IMPLEMENTADO** | Grupo `accessories`. |
| Factores comerciales (bono, campaña) | **PENDIENTE** | Las reglas sólo restan: el valor calculado nunca supera la base (`trade_in_valuation.py:278-279`). |

### 1.4 Cálculo e instantánea

| Requisito | Estado | Evidencia |
|---|---|---|
| Cálculo en el servidor con Decimal | **IMPLEMENTADO** | `trade_in_valuation.calculate` es puro, `ROUND_HALF_UP` a 0,01 por línea (`trade_in_valuation.py:34`, `:118`, `:190`). |
| Orden determinista y base explícita para los % | **IMPLEMENTADO** | Ver §4. Los empates se resuelven por prioridad y luego por id. |
| Nunca por debajo de 0 | **IMPLEMENTADO** | `max(0, base − deducciones)` (`trade_in_valuation.py:279`). |
| Bloqueado = NO APTA, no cero | **IMPLEMENTADO** | `NOT_ELIGIBLE` da un valor nulo (`trade_in_valuation.py:291`, `trade_in_assessment.py:467-468`) y el CHECK no exige valor. La etiqueta dice «NO ELEGIBLE», no «NO APTA» (`trade_in_valuation.py:42-48`). |
| Instantánea con versión, factores, importes, orden, calculado contra aprobado, aprobador y fecha | **IMPLEMENTADO** | `TradeInAssessment.calculation`, `tariff_version`, `rule_set_version` y `approved_by/at` (`models.py:6826-6847`). En la cotización, `SNAPSHOT_FIELDS` es inmutable (`models.py:6952`) y su `save()` rechaza reescribirlo. Contenido de la instantánea: `trade_in_assessment.py:474-488`. |
| Historial nunca recalculado | **IMPLEMENTADO** | Una revisión recalcula en una fila **nueva** y la anterior queda `superseded` (`trade_in_quote.py:317`). La reimpresión es idéntica byte a byte (`trade_in_quote_documents.py:94`). |
| Redondeo del valor ofrecido (V5) | **PENDIENTE** | No existe `value_rounding_step`. |

### 1.5 Inspección guiada

| Requisito | Estado | Evidencia |
|---|---|---|
| Asistente por pasos | **PARCIAL** | Tiene 5 pasos, no 10: `STEPS` en `frontend/app/admin/lib/trade-in-assessment-flow.ts:18-24`. El indicador es una fila de pasos (`AssessmentWizard.tsx:37-58`). |
| Borradores | **PARCIAL** | Identificación y seguridad se guardan en el servidor paso a paso, y la sesión se retoma con `?assessment=<id>` (`AssessmentWizard.tsx:155-193`). **Las respuestas del checklist sólo viven en memoria** hasta «Guardar y calcular» (`ChecklistStep.tsx:80`, `:108-112`), aunque el servidor ya acepta respuestas parciales (`trade_in_assessment.py:358-392`). |
| Progreso | **PARCIAL** | Hay pasos, pero no porcentaje ni conteo de preguntas. |
| Impacto inmediato | **PENDIENTE** | El checklist no muestra importes (`ChecklistStep.tsx:125-146`). El cálculo se ve sólo después, en `SummaryStep.tsx:26`. Sólo «Probar un caso» de las reglas lo previsualiza (`RulesWorkspace.tsx:730`, `trade_in_rules.py:719`). |
| Fotos (cámara, compresión, sin EXIF/GPS) | **PENDIENTE** en la parte de pago | Las piezas existen para la ficha pública del seminuevo: `capture="environment"` (`UnitPhotoManager.tsx:406-409`), reducción a 2400 px (`frontend/app/lib/unit-photo-prepare.ts:75`), re-codificación sin metadatos (`storefront_media.py:128-156`). El almacén privado sólo existe para reparaciones (`evidence_storage.py:52`, `evidence_images.py:223`). No hay modelo de fotos de evaluación. |
| Sin IMEI completo | **IMPLEMENTADO** | Se guarda un resumen HMAC y los últimos 4 (`models.py:6623-6632`, `trade_in_eligibility.py:102-111`). El campo se enmascara al salir (`frontend/app/admin/components/trade-in/assessment/assessment-ui.tsx:20-65`). Los textos con identificadores se rechazan (`trade_in_eligibility.py:174`). |

### 1.6 Cotización y estados

| Requisito | Estado | Evidencia |
|---|---|---|
| Documento de cotización | **IMPLEMENTADO** | `TradeInQuote` (`models.py:6922`), con número `CRE-` y revisiones. Documentos en `trade_in_quote_documents.py:94` (contexto), `:211` (A4), `:299` (80 mm) y `:360` (ESC/POS). QR y página pública en `trade_in_quote_public.py:63-102`. |
| Versión para el cliente sin notas internas | **IMPLEMENTADO** | El papel no lleva base, deducciones, motivo del ajuste, notas, costos ni IMEI completo (`adr-trade-in-valuation.md` §9, fase 5b). |
| Estados del propietario | **PARCIAL** | Los estados reales están repartidos entre la evaluación (`models.py:6789`: draft, calculated, approved, quoted, cancelled) y la cotización (`:6922`: pending_approval, approved, issued, accepted, declined, expired, rejected, cancelled, superseded). No hay un estado único visible. Se propone **derivarlo**, sin estados nuevos (§3.8). |
| Vigencia | **IMPLEMENTADO** | Instante absoluto `issued_at + quote_validity_hours` (`models.py:6030`, `:7017`). El cron es `expire_trade_in_quotes` (no instalado en producción). |

### 1.7 Negociación

| Requisito | Estado | Evidencia |
|---|---|---|
| Valor calculado, máximo permitido y final | **IMPLEMENTADO** | `computed_value`, `max_reception_value` y `offered_value` (`models.py:6992-6995`). El CHECK `offered ≤ max` es `trade_in_quote_offer_within_maximum` (`:7036-7039`). |
| Lo que pide el cliente | **PARCIAL** | Sólo existe en el bloque referencial de la cotización de venta (`SalesQuoteTradeIn.customer_asking_price`, `models.py:5889+`), no en la evaluación ni en la cotización de recepción. |
| Ajuste manual con permiso y auditoría | **IMPLEMENTADO** | `_offer` (`trade_in_assessment.py:535-556`). Bajar pide un motivo. Subir pide un motivo, no pasa del máximo y deja `needs_approval`. La aprobación es de otra persona (`own_change`) o se hace con `approve_own` y motivo (`:559`). |
| Umbrales por rol o sucursal | **PENDIENTE** | Cualquier subida pide aprobación y ninguna bajada la pide. |

### 1.8 Relación con la compra del equipo nuevo

| Requisito | Estado | Evidencia |
|---|---|---|
| Mostrar precio nuevo, valor usado aprobado y saldo | **IMPLEMENTADO** (informativo) | `purpose=trade_towards`. El precio sale de la caja de hoy o de la cotización de venta (`trade_in_assessment.py:401-421`). La diferencia es `max(0, precio − ofrecido)` (`:470`) y se dice que «no es un descuento». En la cotización de venta, el bloque referencial muestra el saldo sin guardarlo (`models.py:5889`, `frontend/app/admin/components/sales-quotes/QuoteTradeIn.tsx:27`). |
| Regla vigente: referencial, sin descuento, sin IGV y sin stock | **IMPLEMENTADO** y protegido | `TradeInGuardTest` (`test_sales_quote_trade_in.py:383-405`: `Order` sin campo de parte de pago, `PaymentMethod` sin valor nuevo, ningún tipo de movimiento nuevo, la caja no lee el bloque). Más guardas «no compra, no paga, no stock» por fase (`test_trade_in_tariff.py:831`, `test_trade_in_rules.py:498`, `test_trade_in_eligibility.py:377`, `test_trade_in_assessment.py:355` y `:515`, `test_trade_in_quote.py:258`). La caja muestra el aviso deshabilitado (`frontend/app/admin/sales/pos/page.tsx:1565-1569`) y la conversión avisa que se cobra completo (`QuoteConvertDialog.tsx:180-188`). |
| Flujo comercial (crédito, cobro, comprobante y compra) | **BLOCKED** | D1–D12 y el contador (`decisiones-propietario-trade-in.md`). Diseño explícito en §7. |

### 1.9 Recepción definitiva

| Requisito | Estado | Evidencia |
|---|---|---|
| Identidad y procedencia, aceptación, documento, unidad física, IMEI seguro, sucursal, técnico, evidencia, movimiento | **BLOCKED** (TRADE-IN-01B) | No hay modelo ni ruta de recepción (`urls.py:721-827`). |
| Nunca stock vendible sólo desde una cotización | **IMPLEMENTADO** | Nada escribe stock (guardas de §1.8). Una unidad usada recibida entra pendiente de inspección y sin publicar (`used_unit_services.py:103`, `:108`, `:127`, `:199`; restricción `stock_unit_published_is_inspected`, `models.py:12540`). |
| Sin IMEI, unidad ni Kardex duplicados | **PARCIAL** | La unicidad por empresa excluye `VOIDED` (`models.py:12507-12515`) y hay candados consultivos por identificador (`stock_unit_services.py:788`). Pero `receive_units` no tiene clave de idempotencia (`:821`) y `StockMovement` no tiene restricción única (`models.py:1899-1911`). Un IMEI que la tienda vendió y vuelve choca con su fila `SOLD` (D9). |
| Usado distinto de nuevo | **IMPLEMENTADO** | Línea de la variante `Product.condition_line` (`models.py:255`) y `condition_line_problem` (`stock_unit_services.py:184`). |
| No se publica solo | **IMPLEMENTADO** | `set_publication` es la única ruta (`used_unit_services.py:276`). |

### 1.10 Pantallas, seguridad y pruebas

| Requisito | Estado | Evidencia |
|---|---|---|
| Menú único | **IMPLEMENTADO** | Destino «Parte de pago» bajo Ventas (`frontend/app/admin/lib/internal-modules.ts:1100-1110`) con 5 módulos (`:266-314`). Paridad H412b en `tests.py:56100-56107` y `test_trade_in_admin_ui.py:24-28`. |
| Aislamiento por empresa y sucursal | **IMPLEMENTADO** | Cada modelo valida la empresa de sus padres en `save()`. La sucursal sale de `visible_branches` (`trade_in_eligibility.py:328`). Lo ajeno responde 404. E2E E (`frontend/e2e/trade-in.spec.ts:428`). |
| Autoridad por capacidades | **IMPLEMENTADO** | Ocho capacidades `sales.tradein.*` de concesión explícita (`capabilities.py:276-303`, `:515-545`). |
| Idempotencia | **PARCIAL** | La impresión la tiene (`trade_in_quote_views.py:306`). **`POST checks/` no**: un doble envío abre una segunda comprobación que el servidor marca `duplicate_of='open_check'` (`trade_in_eligibility.py:403-409`), es decir NO ELEGIBLE. La evaluación está cubierta por el UNIQUE de una viva por comprobación (`models.py` `trade_in_assessment_one_live_per_check`). |
| Concurrencia | **IMPLEMENTADO** | `select_for_update` en orden comprobación → evaluación → cotización (`trade_in_quote.py:85`). Candado consultivo por identificador (`trade_in_eligibility.py:356`) y por numeración (`trade_in_assessment.py:143`, `trade_in_quote.py:75`). |
| Auditoría sin datos personales | **IMPLEMENTADO** | `AdminAuditLog` con empresa, sin IMEI ni resumen (`trade_in_eligibility.py:319`, `trade_in_assessment.py:73`, `trade_in_quote.py:55`). |
| Validación de archivos | **PENDIENTE** para la parte de pago | Se reutiliza `evidence_images` (§2). |
| Precio no manipulable desde el frontend | **IMPLEMENTADO** | El frontend sólo envía respuestas y, si acaso, `offered_value` con motivo. El servidor calcula, valida contra el máximo y congela. |
| Pruebas | **IMPLEMENTADO** para las fases 1–8 | Backend: `test_trade_in_{tariff,rules,eligibility,assessment,assessment_ui,admin_ui,quote,quote_documents,quote_public}.py` y `test_sales_quote_trade_in.py`. Frontend: `__tests__/trade-in-*.test.ts(x)` y `sales-quote-trade-in.test.tsx`. E2E: `frontend/e2e/trade-in.spec.ts` (7 escenarios, A–G). |

---

## 2. Qué se reutiliza tal cual

| Pieza | Para qué |
|---|---|
| `device-configurator.ts`, `device-configurator-palette.ts`, `ConfiguratorStep` | Pasos del selector y combinaciones válidas. **No** `pos_device_services.configurations`, que es sólo de la línea nueva. |
| `model_palette` (`thumbnail` por color) y `finish_media.chip_pictures` | Foto autorizada de cada color. Sin foto: `ImagePending`. |
| `trade_in_tariff` (versiones, aprobación, vigencia), `trade_in_tariff_io` (vista previa y aplicar) | El tarifario v2 añade operaciones encima de las mismas versiones. |
| `trade_in_valuation.calculate` | Se **extiende**, no se reescribe (§4). |
| `trade_in_eligibility` (bloqueos, resúmenes, registros) | Seguridad y procedencia. Sólo se añade un código de bloqueo. |
| `trade_in_assessment.compute` (no escribe) | Base de la vista previa de impacto. |
| `trade_in_quote` y sus documentos, QR y página pública | Cotización y versión para el cliente. Sin cambios de contrato. |
| `evidence_images` (aplanar, orientar, quitar metadatos; topes antes de leer) y `evidence_storage` (privado, URL firmada corta) | Fotos de estado privadas. Hay que generalizar `build_key`, hoy atado a reparaciones (`evidence_storage.py:52`). |
| `unit-photo-prepare.ts` y el patrón de `UnitPhotoManager` (cámara, varias fotos, reintento por archivo) | Fotos en el teléfono. |
| `stock_unit_services.receive_units`, `used_unit_services`, `label_batches` | Recepción definitiva (G1), sin tipo de movimiento nuevo. |
| `pos_services.create_pos_sale` (huella de intención, `expected_total`, 409 `price_changed`) | Crédito en caja (G2), con el patrón de INV-COM-01C. |
| `AdminAuditLog`, `has_capability`, `visible_branches`, guardas H412b | Seguridad. Sin cambios. |

---

## 3. Delta del modelo de datos

Todo es aditivo, con `db_default` para que la versión anterior siga insertando filas. Cada migración termina con las dos
guardas `refuse_reverse_with_trade_in_tickets` y `refuse_reverse_with_quote_tickets` (`adr-trade-in-valuation.md`
§10) y se añade a `test_migration_reverse_guards`. Después de cada migración se corre
`makemigrations --check --dry-run`. En producción, con `lock_timeout`. La numeración es sobre la hoja de `master` del
momento (hoy `0202_fiscal_administrative_review`). La línea SUNAT también migra `store`: hay que coordinar.

### 3.1 Tarifario (slices D1 y D2)

**`TradeInTariffEntry`** (D2):

- `category` `CharField(80)`, `blank`, `db_default=''`. Es la familia en palabras de la empresa (p. ej. «Teléfonos»).
  **No entra** en `device_key`: no cambia la identidad. Se filtra y se exporta, y la columna del Excel es opcional al
  final.

**`TradeInTariffVersion`** (D2): `branch` FK nulo a `Branch` con `PROTECT`, `db_default=NULL`. Nulo significa «toda la
empresa»; con valor, es un precio de esa sucursal.

- Restricciones:
  - `trade_in_tariff_version_one_pending` pasa a dos UNIQUE parciales: (`entry`) con `status='pending' AND branch IS
    NULL`, y (`entry`, `branch`) con `status='pending' AND branch IS NOT NULL`;
  - la sucursal es de la misma empresa (`save()`).
- `effective_version(entry, on, branch=None)`: primero la versión de esa sucursal en vigor (con la misma regla de
  «la nueva reemplaza para siempre», aplicada dentro de su ámbito); si no hay, la de la empresa.
- `approval_reasons` y `rise_reference` se miden **dentro del mismo ámbito**. Además, toda primera versión de una
  sucursal es `new_entry`: siempre pide aprobación.
- La instantánea guarda `tariff.branch` (null o id).

**Operaciones nuevas, sin tabla nueva** (D1). Reutilizan `TradeInTariffImport` como lote auditable: filas normalizadas,
vista previa, aplicar todo o nada y `preview_stale`.

- **Cambio por %**: con los filtros del listado, `percent` entre −90 y +200 y `fields` ⊂ {base, máximo}. Redondeo a
  0,01 `ROUND_HALF_UP`. Propone **versiones pendientes** por la máquina de siempre: una subida por encima de la
  tolerancia pide aprobación y una entrada con un pendiente se reporta como error de fila, nunca se pisa.
- **Duplicar**:
  - una entrada hacia otra identidad (p. ej. la misma generación con otra capacidad); copia los importes como
    primera versión pendiente;
  - o el tarifario de la empresa hacia una sucursal (versiones de sucursal pendientes).
- `TradeInTariffVersion.SOURCE_CHOICES` gana `bulk` y `copy`. Son sólo opciones, sin cambio de esquema más allá de la
  migración de estado.
- `TradeInTariffImport` gana `kind` (`excel` | `bulk` | `copy`, `db_default='excel'`) y `params` (JSON).

**Política** (D1): `TradeInPolicy.value_rounding_step` `Decimal(8,2)` nulo (V5). El valor ofrecido por omisión se
redondea **hacia abajo** a ese paso.

### 3.2 Motor (slice E1)

- **`TradeInFactor.input`** gana `number`: un entero o decimal ≥ 0, p. ej. ciclos de batería. También gana `unit`
  (`CharField(20)`, texto de la empresa, «ciclos») y `number_max` (`Decimal(9,2)`, nulo; por omisión 999 999).
- `when_percent_gte` / `when_percent_lt` se **ensanchan** a `Decimal(9,2)`. Es un ALTER de ampliación, seguro y sin
  reescritura de datos. Siguen siendo los límites del rango, ahora para `percent` o `number`.
- **`TradeInRule.max_amount`** `Decimal(12,2)` nulo: el tope de **una** regla `percent`. Su deducción es
  `min(base×p/100, max_amount)`. El CHECK `trade_in_rule_effect_fields` se reescribe (`_v2`) para admitir
  `max_amount` sólo con `percent`.
- **Bloqueo `carrier_lock`** («Bloqueo de operador») en `trade_in_eligibility.BLOCKERS`:
  - es obligatorio por omisión, pero no forma parte del mínimo: la empresa puede marcarlo como no aplicable;
  - una comprobación ya abierta no lo pide, porque `required_blockers` se congela al abrirla (`models.py:6639`);
  - no lleva migración.
- **Factores comerciales** (E3, **PROPUESTA**, decisión O-3):
  - grupo `kind='commercial'` y efecto `bonus` (`amount` o `percent` de la base);
  - se aplica **después** de las deducciones y nunca si la elegibilidad es NO APTA o PENDIENTE;
  - el valor queda `min(base − deducciones + bonos, max_reception_value)`;
  - un bono deja siempre `needs_approval` salvo que la regla diga `auto_approved` (decisión del propietario);
  - las líneas con signo `+` van en la instantánea.
  - **Riesgo fiscal**: un bono condicionado a comprar el equipo nuevo es, económicamente, un descuento sobre la venta.
    Si se registra como mayor valor de compra del usado, infla el costo. Es la pregunta C-6 (§7.4).
- **`TradeInAssessment`** gana:
  - `customer_asking_price` `Decimal(12,2)`, nulo, ≥ 0, **interno**: nunca se imprime ni sale en la página pública;
  - `device_options` (JSON corto): ids de las opciones elegidas en el selector, **color incluido**, y `product_model`.
    No cambia la tarifa; sirve para mostrar la foto y para que la recepción (G1) resuelva la variante usada sin volver
    a preguntar. Se valida contra la paleta del modelo al guardar.
- **`TradeInQuote`** gana `customer_asking_price`, que se añade a `SNAPSHOT_FIELDS` y es interno.

### 3.3 Límites de ajuste (slice E2, PROPUESTA, decisión O-4)

**`TradeInAdjustmentLimit`**: `company`; `role` (FK nulo a `CompanyRole`, nulo = cualquiera); `branch` (FK nulo,
nulo = todas); `max_raise_percent` y `max_raise_amount` (Decimal ≥ 0, nulos); `max_lower_percent` (nulo = sin tope);
`is_active`; `updated_by/at`. UNIQUE(company, role, branch) con NULLs tratados como valores, mediante
`nulls_distinct=False` en PostgreSQL 15+ o dos índices parciales.

- **Resolución**: entre las filas activas que aplican a las membresías del actor en esa sucursal, la más permisiva.
- **Efecto**:
  - una subida dentro del límite **no** necesita aprobador, pero conserva el motivo, se audita con el id de la fila y
    nunca pasa de `max_reception_value`;
  - fuera del límite, `needs_approval` como hoy;
  - sin filas, el comportamiento es el actual: toda subida se aprueba.
- **Autoridad**: el poder de ajustar sigue siendo la capacidad `sales.tradein.value`. El límite **reduce** la
  necesidad de aprobación y no concede nada. Usar `CompanyRole` como llave es una excepción a «autoridad = capacidades»
  (AGENTS §3) que el propietario debe aceptar. La alternativa es fijar los límites por capacidad
  (`value` / `approve`), sin roles.

### 3.4 Fotos de estado privadas (slice F)

**`TradeInAssessmentPhoto`**:

- `company`, `assessment` (PROTECT), `factor` (FK nulo: la pregunta que documenta);
- `view`, cerrado: `front`, `back`, `screen_on`, `frame`, `cameras`, `ports`, `defect`, `accessories`, `other`;
- `note` (≤ 200; se rechazan los identificadores);
- `storage_key` (único), `content_type`, `bytes`, `sha256`, `width`, `height`;
- `may_show_identifier` (bool);
- `uploaded_by/at`, `deleted_at/by` y `delete_reason`.

Restricciones y reglas:

- **CHECK `may_show_identifier = false`** mientras D6 no se decida. La base de datos rechaza guardar una foto
  marcada; se quita con su propia migración cuando D6 lo permita.
- Máximo de fotos por evaluación con un ajuste (por omisión 12), comprobado bajo candado.
- Se escriben sólo mientras la evaluación es editable. Se borran de forma lógica.
- Una evaluación cotizada conserva sus fotos.
- `evidence_storage.build_key` gana un constructor propio: `companies/<id>/trade-in/<assessment_id>/<uuid>.<ext>`.
- La descarga es una URL firmada de 300 s con `sales.tradein.view` en la sucursal de la evaluación, y se audita.
- **Nunca** es pública, ni sale en el papel o en la página del QR.

### 3.5 Recepción y crédito (slices G1 y G2, BLOCKED)

**`TradeInReception`** (G1, BLOCKED por D2, D3, D6, D7, D9, D10 y el contador):

- `company`, `branch` (de las visibles), `quote` (PROTECT), `assessment`, `customer` (obligatorio, D3);
- `status`: `draft` → `received` | `cancelled`, y `received` → `reversed`;
- `received_value`, copiado de `quote.offered_value` (nunca recalculado);
- `identifiers_match` (el IMEI o la serie se vuelven a escribir en el mostrador y deben coincidir con los resúmenes de
  la comprobación);
- `fresh_identity_records` (ids de registros vigentes al recibir);
- `ownership_declaration_at`;
- `purchase_document_kind`, cerrado según D2: `internal_declaration`, `form_820`, `invoice`, `receipt`;
- `purchase_document_number`;
- `receiving_technician` (usuario), `stock_unit` (OneToOne, único), `stock_movement` (FK);
- `idempotency_key` y `request_fingerprint`, con UNIQUE(company, idempotency_key);
- `received_by/at`, `reversed_by/at/reason`.

Más dos UNIQUE parciales: una recepción viva (`draft`/`received`) por cotización y por comprobación.

**`Order.trade_in_credit`** (G2, BLOCKED por D1, D4, D5, D8, D11): `Decimal ≥ 0`, `db_default=0`, más
`TradeInReception.order` (FK nulo, **no único**: una venta puede llevar varios equipos). Es el contrato de
`adr-trade-in.md` §3.3, sin cambios.

### 3.6 Valoración manual sin tarifa (PROPUESTA, decisión O-5)

Sin precio base no hay cálculo automático: eso ya se cumple. Para la valoración manual autorizada:

- se propone **no** crear un camino paralelo, sino un **alta exprés** de la entrada del tarifario desde el asistente;
- la versión queda `pending` con motivo `new_entry`, que siempre pide aprobación;
- la evaluación espera (`tariff_missing`) hasta que alguien con `sales.tradein.tariff.approve` la apruebe.

Así no existe una valoración sin versión auditada y el siguiente cliente con ese equipo ya tiene precio. La alternativa
es una valoración manual de una sola vez, sin tarifa (`manual_base` en la evaluación más aprobación obligatoria). Rompe
la regla «la instantánea apunta a una versión» y no se recomienda.

### 3.7 Lo que **no** cambia

`SalesQuoteTradeIn` (referencial), `PaymentMethod`, `StockMovement.MOVEMENT_TYPE_CHOICES`, `StockUnit.Status`, los
estados de `TradeInQuote` y `TradeInAssessment`, y la fiscalidad.

### 3.8 Estados del propietario, derivados

Ninguno se guarda: `trade_in_stage.stage_of(assessment, quote)` los calcula y se devuelven como `stage` y
`stage_label`. La elegibilidad va **aparte** como insignia: APTA, APTA CON DESCUENTOS, PENDIENTE DE VERIFICACIÓN o NO
APTA. Cambiar la etiqueta «NO ELEGIBLE» por «NO APTA» es la decisión O-2: sólo cambia texto, y el código
`not_eligible` no cambia.

| Estado visible | Cuándo (gana el primero que se cumpla) |
|---|---|
| CANCELADO | La evaluación está `cancelled`, o la última revisión de la cotización está `cancelled`. |
| VENCIDO | La última revisión está `expired`, o `issued` pasada su vigencia (`effective_status`). |
| RECHAZADO | La última revisión está `rejected` (no aprobada por la tienda; sublínea «por la tienda») o `declined` (sublínea «por el cliente»). |
| APROBADO | Última revisión `approved`, `issued` o `accepted` (sublínea «emitida» o «aceptada»), o evaluación `approved` sin cotizar. |
| PENDIENTE DE APROBACIÓN | Última revisión `pending_approval`, o evaluación `calculated` con `needs_approval`. |
| VALORADO | Evaluación `calculated` sin aprobación pendiente (también NO APTA: tiene veredicto, no valor). |
| PENDIENTE DE INSPECCIÓN | Evaluación `draft` con alguna respuesta, o con la seguridad pendiente. |
| BORRADOR | Comprobación abierta sin evaluación, o evaluación `draft` sin respuestas. |

`superseded` nunca se muestra: se lee la última revisión.

**Implementado en PR B (#503), dos diferencias con esta tabla:**
- Una evaluación `calculated` cuya elegibilidad sigue en `pending_verification` es **PENDIENTE DE INSPECCIÓN**, aunque tenga `needs_approval`: no puede aprobarse mientras falte verificar la seguridad.
- Una evaluación `draft` es BORRADOR o PENDIENTE DE INSPECCIÓN **sólo por sus respuestas**. Mirar también la seguridad costaría una evaluación por fila en los listados.

El docstring de `trade_in_stage` documenta lo mismo.

---

## 4. Contrato de cálculo v2

### 4.1 Entradas

- La evaluación (empresa, sucursal, entrada del tarifario, respuestas, propósito, objetivo).
- La comprobación (veredicto de seguridad).
- El instante `t` y `today = company_today(company, t)`.
- `data`: `offered_value?`, `adjustment_reason?`.
- El actor, para el límite de E2 y para ver el precio del objetivo.

### 4.2 Pasos, en este orden

Los pasos con † son nuevos.

1. **Cliente**: si `require_identified_customer` y no hay cliente, `customer_required`.
2. **Seguridad primero**: `eligibility.evaluate(check)`. Un bloqueo nunca se convierte en deducción.
3. **Tarifa**: `effective_version(entry, on=today, branch=assessment.branch)` †. Primero la de la sucursal, si no la de
   la empresa. Si no hay, `tariff_missing` y no hay cálculo.
4. **Reglas**: `effective_rule_set(company, on=today)`. Si no hay, `rules_missing`.
5. **Respuestas**: todas las preguntas activas que aplican al equipo. Si falta alguna, `unanswered` (la vista previa
   de §5.2 sí admite respuestas parciales y lo dice). Respuestas `number` † en `[0, number_max]`.
6. **Reglas de estado**: todas las que coinciden se aplican como banderas.
7. **Una regla de importe por factor**: mayor prioridad; si empatan, mayor deducción; luego el id menor.
8. **Deducción por línea** sobre el **valor base** de la versión, nunca compuesto:
   - `fixed` y `repair_cost` = `amount`;
   - `percent` = `base × p / 100`, con `min(…, max_amount)` † si la regla lo tiene;
   - se redondea a 0,01 `ROUND_HALF_UP`.
9. **Sin doble penalización**: la selección voraz vigente (`trade_in_valuation.py:245-266`). Un componente cuenta una
   vez; un grupo `max`, una línea; el tope del grupo es `group_cap_percent × base`.
10. **Tope total**: la suma de deducciones nunca supera la base. `computed = max(0, base − deducciones)`.
11. **Bonos comerciales** † (E3, sólo si O-3 lo aprueba y el equipo no es NO APTA ni PENDIENTE):
    `computed = min(computed + Σ bonos, max_reception_value)`.
12. **Redondeo V5** †: `offered_default = floor(computed / step) × step` si hay `value_rounding_step`; si no,
    `computed`.
13. **Ajuste manual**:
    - `offered = data.offered_value`, con motivo obligatorio si difiere;
    - nunca por encima de `max_reception_value` (`above_maximum`);
    - una subida dentro del límite E2 † no pide aprobación; fuera de él, o sin E2, deja `needs_approval`;
    - una bajada por debajo de `max_lower_percent` † es `below_limit` (400).
14. **Elegibilidad final**, gana la primera: NO APTA (seguridad o regla `not_eligible`) → PENDIENTE DE VERIFICACIÓN →
    REQUIERE APROBACIÓN → APTA CON DESCUENTOS → APTA. Con NO APTA, `computed = offered = null`.
15. **Parte de pago, informativa**: `target_price` (la caja de hoy o la cotización de venta) y
    `difference = max(0, target_price − offered)`. **No es descuento ni crédito.**

### 4.3 Instantánea v2 (JSON)

Se guarda en `TradeInAssessment.calculation` y se copia a `TradeInQuote.calculation`. Una instantánea sin
`schema_version` es la v1: se lee tal cual y nunca se migra ni se recalcula.

```json
{
  "schema_version": 2,
  "computed_on": "2026-12-05",
  "tariff": {"version": 812, "number": 3, "branch": null, "base": "1500.00", "maximum": "1650.00", "currency": "PEN"},
  "rules": {"version": 41, "number": 7},
  "security": {"eligibility": "eligible", "blocked": [], "unverified": [], "unchecked_identifiers": []},
  "lines": [
    {"order": 1, "factor": "pantalla", "group": "12", "component": "pantalla", "outcome": "detail",
     "rule_id": 9001, "effect": "percent", "sign": "-", "raw_amount": "150.00", "cap_applied": null,
     "amount": "150.00", "suppressed_by": null},
    {"order": null, "factor": "pantalla_reemplazada", "group": "14", "component": "pantalla", "outcome": "replaced",
     "rule_id": 9010, "effect": "fixed", "sign": "-", "raw_amount": "120.00", "cap_applied": null,
     "amount": "120.00", "suppressed_by": "pantalla"}
  ],
  "status_rules": [{"factor": "bateria_ciclos", "rule_id": 9020, "effect": "requires_approval", "outcome": "1100"}],
  "groups": {"12": "150.00"},
  "bonuses": [],
  "totals": {"base": "1500.00", "maximum": "1650.00", "deductions": "150.00", "bonuses": "0.00",
             "computed_value": "1350.00", "rounding_step": "10.00", "offered_default": "1350.00",
             "offered_value": "1300.00"},
  "negotiation": {"customer_asking": "1400.00", "computed": "1350.00", "maximum": "1650.00", "offered": "1300.00",
                  "adjustment": {"direction": "down", "amount": "50.00", "reason": "…", "limit": null,
                                 "within_limit": null}},
  "flags": ["requires_approval"],
  "rules_eligibility": "requires_approval",
  "eligibility": "requires_approval",
  "eligibility_label": "REQUIERE APROBACIÓN",
  "needs_approval": true,
  "ignored_answers": []
}
```

Reglas de la instantánea:

- La aprobación (`approved_by`, `approved_at`, `approval_kind` y la nota) y la emisión viven en **columnas** con
  escritura única (`TradeInQuote.APPROVAL_FIELDS` / `ISSUE_FIELDS`), no en el JSON.
- Nunca lleva resúmenes, IMEI, nombre ni documento del cliente.
- Los estimados internos (reacondicionamiento, reventa y margen) van en columnas internas, nunca en el JSON.
- `customer_asking` es interno: la vista lo quita para quien no tiene `sales.tradein.value` y el papel nunca lo lee.

---

## 5. Contratos de API

Todas las rutas están bajo `/api/admin/trade-in/`. La empresa sale de la sesión y `?company=` sólo selecciona. Lo
ajeno o inexistente responde 404. Los errores son `{detail, code, field?, …}`. Las rutas vigentes
(`urls.py:721-827`) no cambian de contrato.

### 5.1 Nuevas

| Slice | Ruta | Método | Capacidad | Cuerpo y respuesta |
|---|---|---|---|---|
| B | `assessments/<id>/preview/` | POST | `sales.tradein.value` | Ver abajo. |
| B | `checks/` | POST (acepta `Idempotency-Key`) | `sales.tradein.value` | Ver abajo. |
| B | Todas las respuestas de evaluación y cotización | GET | las actuales | Ganan `stage`, `stage_label` (§3.8) y `progress: {answered, total}`. |
| C | `assessments/<id>/` | PATCH | `value` | Admite `device_options` (E1): ids de opción validados contra la paleta del modelo de la entrada. |
| D1 | `tariff/bulk/preview/` | POST | `tariff.manage` | `{filters, percent, fields: ["base","max"], valid_from?, reason}` → lote `TradeInTariffImport(kind=bulk)` con filas. |
| D1 | `tariff/import/<id>/apply/` | POST | `tariff.manage` | La ruta existente aplica también los lotes `bulk` y `copy`. |
| D1 | `tariff/<id>/copy/` | POST | `tariff.manage` | `{target: {brand, model_name, capacity, sim, region} \| {branch}, reason}` → entrada y versión pendientes. |
| D2 | `tariff/` y `tariff/export/` | GET | `tariff.view` | Filtros `category` y `branch`. La versión gana `branch`. |
| D2 | `tariff/facets/` | GET | `tradein.value` o `tariff.view` | `{brands: [...], categories: [...]}`: marcas y familias de las entradas activas, para el primer paso del selector. |
| E2 | `adjustment-limits/` y `adjustment-limits/<id>/` | GET · POST · PATCH | `tariff.view` · `tariff.approve` | Límites de §3.3. |
| F | `assessments/<id>/photos/` | GET · POST (multipart `file`, `view`, `factor?`, `note?`) | `view` · `value` | Ver abajo. |
| F | `assessments/<id>/photos/<pid>/` | GET (302 firmada) · DELETE (`{reason}`) | `view` · `value` | Ver abajo. |
| G1 | `receptions/` · `receptions/<id>/` · `…/receive/` · `…/cancel/` · `…/reverse/` | GET · POST | capacidades nuevas `sales.tradein.receive` y `sales.tradein.reverse` (D7) | **BLOCKED.** |
| G2 | `create_pos_sale(…, trade_in_receptions=[ids])` | POST de la caja | `sales.pos.use` + recepciones `draft` verificadas | **BLOCKED.** |

Detalle de `assessments/<id>/preview/` (B):

- Cuerpo: `{answers?: {code: value}, offered_value?, adjustment_reason?}`.
- Responde la instantánea v2 **provisional**: `{provisional: true, unanswered: [...], …}`.
- **No escribe nada**: ni fila ni auditoría. Lleva límite de peticiones propio.
- Una respuesta inválida da 400 `invalid_answer` con su `field`.
- Mismo `compute` que «calcular», pero las preguntas sin responder se **omiten** y se listan.

Detalle de `POST checks/` con `Idempotency-Key` (B):

- La misma clave y la misma huella devuelven la **misma** comprobación (200).
- La misma clave con otra huella da 409 `idempotency_conflict`.
- Sin migración: la clave y la huella se guardan en la metadata de la auditoría `trade_in_device_check_created`, el
  patrón de `receipt_services.py:1037-1060`. La huella es un HMAC de los identificadores, nunca el IMEI en claro.

Detalle de las fotos (F):

- Tope en la vista **antes de leer** el archivo, dentro del tramo general: sin cambio de `deploy/` ni de Caddy.
- El tipo lo decide el decodificador; se aplanan y se quitan los metadatos (`evidence_images`).
- `may_show_identifier=true` responde 409 `identifier_photo_blocked` (D6).
- La respuesta da ids, vista y dimensiones; nunca la clave de almacenamiento.

### 5.2 Permisos y precios

- La vista previa y el cálculo los hace el servidor. El cliente nunca envía la base, las deducciones ni el máximo.
  `offered_value` siempre se valida (§4.2 paso 13).
- `customer_asking_price` es visible con `sales.tradein.value`. Los estimados internos, con `tariff.view` o
  `costs.view`, como hoy.

---

## 6. Asistente de 10 pasos

El asistente sigue siendo uno solo (`AssessmentWizard`). Los pasos 5 a 9 son **una vista por grupo de factores**: los
grupos y sus preguntas son datos de la empresa, no listas en el código.

| # | Paso | Componente | Guarda en el servidor | Nuevo en la slice |
|---|---|---|---|---|
| 1 | Cliente y propósito | `SecurityStep.CustomerPicker` (`SecurityStep.tsx:67`) y el radio de propósito (`IdentifyStep.tsx:206-246`) | `PATCH assessments/<id>/` | C: se mueve al principio. |
| 2 | Equipo | `TariffDevicePicker`: marca y familia (`tariff/facets/`), modelo, capacidad, SIM, región y **color con foto** (`ConfiguratorStep` con `thumbnail`), más una tarjeta con la foto principal del color o `ImagePending` | `device_options` | C (y D2 para las facetas). El color no cambia el precio y lo dice. |
| 3 | Identificación | `IdentifierField` (máscara al salir) e `IdentifyStep` (IMEI 1 y 2, serie, «no tiene IMEI») | `POST checks/` con `Idempotency-Key` | B (clave). |
| 4 | Procedencia y seguridad | `BlockerWalker` (`SecurityStep.tsx:149`) e `IdentityVerification` (`:246`). Un bloqueo termina en NO APTA sin importes (`NotEligiblePanel`, `:391`) | por acción, como hoy | E1: `carrier_lock`. |
| 5 | Estado físico (estética) | `ChecklistStep` filtrado por grupo, con fotos de estado | `PUT answers/` al cambiar (con espera), más `photos/` | C y F |
| 6 | Pantalla | igual | igual | C y F |
| 7 | Batería (% y ciclos) | igual, con entrada `number` | igual | C y E1 |
| 8 | Pruebas funcionales | igual (seis resultados) | igual | C |
| 9 | Historial, reparaciones y accesorios | igual | igual | C |
| 10 | Resumen, negociación y cotización | `SummaryStep` (líneas aplicadas y suprimidas) más el bloque de negociación (pide, calculado, máximo, final), y luego `ReviewStep` y `QuoteActions` | `calculate/`, y después `quotes/…` | C y E1 |

Comportamiento común:

- **Progreso**: «Paso N de 10» y `respondidas/total` del servidor (`progress`). El paso abierto lleva
  `aria-current="step"`.
- **Impacto inmediato**:
  - cada respuesta guardada llama a `preview/` (con espera de 300 ms, y una respuesta tardía no pisa a una nueva);
  - una barra fija muestra «Base S/ x · Descuentos −S/ y · Valor provisional S/ z» y la línea que esa respuesta
    añadió o suprimió;
  - en NO APTA, la barra dice «NO APTA» sin importes.
- **Borradores**: el servidor guarda cada respuesta. Recargar retoma el paso con `?assessment=<id>`, como hoy.
- **Fotos**:
  - «Tomar foto» con `capture="environment"`, «Agregar fotos» con `multiple` y `prepareUnitPhoto` (2400 px);
  - el servidor vuelve a quitar los metadatos;
  - la guía dice qué fotos **no** tomar: bandeja SIM, caja o «Información» de Ajustes, porque muestran el IMEI (D6).
- **Responsive** a 320–414 px, con tablas en su propio contenedor, teclado y foco visible.

---

## 7. De referencial a comercial: flujo explícito

### 7.1 Regla vigente (no se cambia en silencio)

Hoy la parte de pago es **referencial**:

- no baja el precio, no toca IGV ni el XML y no crea crédito, pago, compra ni stock;
- la caja muestra el aviso deshabilitado y la conversión de la cotización cobra completo;
- lo protegen las pruebas guardianas de §1.8.

Cualquier slice que lo cambie (G2) debe **retirar esas guardas en el mismo PR**, con la decisión del propietario y del
contador citada en la descripción del PR. Una guarda que falla no se «arregla» en otro PR.

### 7.2 Flujo propuesto (G1 y G2), por pasos

Es la recomendación técnica, a aprobar o corregir.

1. **Oferta aprobada**: una `TradeInQuote` **viva**: `accepted`, no `superseded` ni vencida (se rechaza con 409
   `expired`). Ya existe.
2. **Recepción física** (G1, `TradeInReception` en `draft`):
   - cliente identificado (D3);
   - el IMEI o la serie se **vuelven a escribir** y deben coincidir con los resúmenes; si no, `identifiers_mismatch`
     y NO APTA;
   - registros de identidad **vigentes**: si vencieron, se consulta otra vez;
   - declaración de propiedad (D6), técnico receptor y fotos de estado (F);
   - sigue sin stock.
3. **Crédito comercial y cobro** (G2), en **una transacción** de `create_pos_sale`:
   - vuelve a validar la recepción bajo candado;
   - crea la orden por el **total íntegro**;
   - `Order.trade_in_credit = Σ received_value`, siempre ≤ total (D4);
   - dinero a cobrar = total − crédito (D5 si es 0);
   - crea la unidad con `receive_units(PURCHASE_ENTRY, reference_type='trade_in_reception', reference_id=<id>)`, que
     genera el lote de etiquetas, y marca la recepción `received`;
   - cualquier fallo revierte todo: ni unidad fantasma ni crédito aplicado;
   - la huella de idempotencia incluye los ids de las recepciones, nunca importes (INV-COM-01C). Un cambio entre la
     vista previa y el cobro responde 409 con el saldo nuevo.
4. **Comprobante de la venta nueva**:
   - por el **valor total**, con base e IGV **sin reducir** y forma de pago «Contado»;
   - la nota de venta interna lleva el bloque «Parte de pago»: equipo enmascarado, valor, crédito, dinero y saldo;
   - con SUNAT apagado o sin D1, ningún cambio de boleta, factura ni XML.
5. **Registro de la compra del usado**:
   - documento según D2 (`purchase_document_kind`) y costo de la unidad = `received_value`;
   - la línea es la usada (`condition_line=used`): pendiente de inspección, sin precio y sin publicar, así que **no**
     se vende hasta pasar la revisión y tener precio propio (D12-b, `used_unit_services`).

Variantes que **no** cubre este flujo:

- **Sólo compra** (`valuation_only`, la tienda paga en dinero sin vender nada): salida de caja, bancarización y otro
  control. Es un proceso aparte (O-6).
- **Recepción antes de la venta con saldo a favor** (crédito de tienda): crea un pasivo con el cliente; es una pregunta
  para el contador (C-7). No se recomienda para empezar.

### 7.3 Análisis de inventario

- Sin tipo de movimiento nuevo: `PURCHASE_ENTRY` con referencia y `metadata.entry_kind='trade_in'`. La guarda
  `test_stock_movements_have_no_trade_in_kind` sigue valiendo.
- **Doble ingreso**:
  - `TradeInReception.stock_unit` es OneToOne;
  - UNIQUE(company, idempotency_key) en la recepción;
  - `receive_units` corre dentro de la misma transacción y con el candado consultivo por identificador
    (`stock_unit_services.py:788`);
  - una recepción `received` no se vuelve a recibir.
- **Equipo vendido antes por la tienda** (D9): su fila `SOLD` bloquea el IMEI (`models.py:12511`). Opciones a decidir:
  - (a) bloquear;
  - (b) reingresar **la misma fila** con un movimiento de entrada enlazado a la venta original;
  - (c) anular la fila vieja (`VOIDED`) y crear otra, lo que pierde trazabilidad.
  
  Recomendación técnica: (b), con su propia prueba de Kardex.
- La invariante `BranchStock.quantity == count(AVAILABLE)` se cumple: la unidad cuenta como disponible, pero
  `till_refusal` y `web_ready_q` impiden venderla o publicarla sin inspección y precio.
- **Reversión** (D8): si la unidad sigue `AVAILABLE` en la sucursal, se da de baja con un movimiento compensatorio
  (`void_unit` o `write_off` según el contador) y la recepción pasa a `reversed`. Si ya se movió o se vendió, se
  bloquea y se resuelve a mano con rastro.
- **Comisión y contabilidad de lectura**: el ingreso sigue siendo `Order.total` (`accounting/operations.py`) y se añade
  la columna «parte de pago». La comisión, según D11.

### 7.4 Análisis fiscal (evidencia, no asesoría; consultado el 2026-12-05)

Marcas: [P] texto primario leído; [I] inferencia.

1. **La base del IGV de la venta nueva no se reduce.** [P]
   - Reglamento IGV art. 5 num. 4 a): «En el caso de permuta […] se considerará que cada parte tiene carácter de
     vendedor».
   - Ley IGV art. 14: el valor de venta es «la suma total que queda obligado a pagar el adquirente».
   - RCP art. 6 num. 1.1 a) incluye la permuta entre las operaciones que exigen comprobante.
   - Fuentes: sunat.gob.pe/legislacion/igv/regla/cap4.htm y sunat.gob.pe/legislacion/igv/ley/capitul5.htm.
   - [I] El usado es un medio de pago, no un descuento.
2. **La liquidación de compra no sirve para un celular.** [P]
   - RCP art. 6 num. 1 inc. 1.3, según R.S. 244-2019/SUNAT, vigente desde el 1.1.2020: lista cerrada (agropecuario,
     pesca artesanal, madera, silvestres, minería aurífera artesanal, artesanía, desechos), vendedor sin RUC y hasta
     75 UIT.
   - La modificación quitó la habilitación para «otros casos».
   - Fuente: sunat.gob.pe/legislacion/comprob/regla/capituloII.pdf.
3. **Formulario N° 820** (Comprobante por Operaciones No Habituales). [P]
   - RCP art. 6 num. 2: lo **solicita el vendedor** (persona natural no habitual) y es optativo («podrán»).
   - Lleva identificación de las partes, descripción con número de serie y valor.
   - El trámite figura como presencial: no está comprobado que sea practicable en un mostrador.
   - Fuentes: sunat.gob.pe/orientacion/formularios/cp/i-820.pdf y gob.pe/1127.
4. **Sustento del costo para el Impuesto a la Renta.** [P]
   - LIR art. 20: el costo requiere comprobante, salvo «cuando de acuerdo con el Reglamento de Comprobantes de Pago no
     sea obligatoria su emisión».
   - RCP art. 6: una persona natural sólo está obligada a emitir si es **habitual**.
   - La regla del 6 % del art. 37 (boletas del Nuevo RUS) **no** aplica.
   - Fuentes: sunat.gob.pe/legislacion/renta/ley/capv.pdf y capvi.pdf.
   - [I] Para un vendedor no habitual sin RUC podría bastar un documento interno (contrato o declaración con DNI e
     IMEI), pero lo decide el contador.
5. **Reventa del usado**: es una operación gravada por el total, con boleta o factura. [P] Ley IGV art. 2 b): sólo
   está fuera del IGV la venta de bienes usados por quien **no** realiza actividad empresarial (Informe 133-2006).
   [I] En Perú no hay régimen de margen para usados, y la compra a un particular no da crédito fiscal.
6. **Forma de pago UBL**: sólo «Contado» o «Crédito», definida para la factura (R.S. 193-2020/SUNAT, Anexo). [P] No
   hay valor para el pago en especie: la mezcla dinero + usado es información interna.
7. **Bancarización**: Ley 28194 art. 3, según el D.Leg. 1529, habla de «obligaciones que se cumplan mediante el pago
   de sumas de dinero», con umbral de S/ 2 000 o US$ 500. [P] El Informe 000038-2026-SUNAT/340000 (aduanas, por
   analogía) la ata a la entrega de dinero. [I] La parte en especie probablemente no cuenta. El saldo en dinero sí:
   sobre el umbral, por medio de pago.
8. No se halló ningún Informe SUNAT sobre la retoma o permuta de celulares usados.

### 7.5 Preguntas para el contador (decisión suya, BLOCKED hasta responder)

| # | Pregunta |
|---|---|
| C-1 | ¿Qué comprobante sale de una venta con parte de pago, y cómo se anota la retoma en la boleta o factura (¿leyenda?), mientras SUNAT siga en BETA y después? (D1) |
| C-2 | ¿Con qué documento se sustenta la compra del usado a una persona sin RUC: declaración jurada o contrato interno con DNI, IMEI y firma, o pedir el Formulario 820 por encima de algún importe? ¿Y si el cliente tiene RUC? (D2) |
| C-3 | ¿Cuándo un cliente que entrega equipos con frecuencia pasa a ser «habitual», y qué hace la tienda entonces? |
| C-4 | ¿Cómo se contabiliza: una venta por el total y una compra aparte compensada, o de otra forma? ¿Hace falta un asiento o libro que hoy no existe (el Centro Contable es de lectura)? |
| C-5 | ¿Qué valor tiene el usado (valor pactado o de mercado, Ley IGV art. 42 / LIR) si el pactado parece bajo o alto? ¿Cuál es su costo en el Kardex? |
| C-6 | Un «bono de recompra» condicionado a comprar el equipo nuevo, ¿es mayor valor de compra del usado o descuento sobre la venta nueva (con efecto en base e IGV)? (Factor comercial E3.) |
| C-7 | Un saldo a favor del cliente (crédito de tienda o vuelto en especie), ¿se admite? ¿Qué pasivo crea? (D4) |
| C-8 | ¿Cómo se trata la bancarización de la parte en especie y del pago mixto? |
| C-9 | Si se cancela o devuelve una venta con parte de pago, ¿qué documento revierte la compra del usado? (D8) |
| C-10 | ¿Se vende después el usado con boleta o factura por el total, sin margen y sin crédito fiscal de la compra? Confirmar. |

---

## 8. PR B–G en slices pequeñas

Para cada PR: rama propia, código separado de docs, entradas arriba de `02_` y `07_`, CI verde y sin desplegar. Las
pruebas van primero en RED. Ninguna slice de B a F toca `Order`, `StockMovement`, `StockUnit`, pagos ni fiscal: las
guardas de §1.8 siguen verdes.

### PR B — Motor v2 sin esquema (sólo backend, **primera slice**)

- **Alcance**:
  - (1) `POST assessments/<id>/preview/`: vista previa provisional, de sólo lectura y con respuestas parciales;
  - (2) `stage`, `stage_label` y `progress` derivados en las respuestas de evaluación y cotización
    (`trade_in_stage.py`, puro);
  - (3) `Idempotency-Key` opcional en `POST checks/`, guardada en la auditoría.
  - Sin migración, sin frontend y sin cambios de contrato en las rutas existentes.
- **Criterios de aceptación**:
  - `makemigrations --check` limpio;
  - con todas las respuestas, la vista previa es **idéntica** a «calcular» (mismas líneas, totales y elegibilidad);
  - la vista previa no escribe nada, ni filas ni auditoría;
  - NO APTA da `null` sin importes;
  - el doble envío de `checks/` con la misma clave devuelve la misma comprobación y no deja ninguna `open_check`
    duplicada;
  - el `stage` de cada combinación de §3.8 está cubierto;
  - lo ajeno da 404 y sin capacidad, 403.
- **Pruebas** (`test_trade_in_preview.py`, `test_trade_in_stage.py`):
  - igualdad vista previa = cálculo en una tabla de casos (sin deducciones, % sobre la base, `max` y `sum`, topes,
    componente compartido, suma > base → 0);
  - respuestas parciales listan `unanswered`;
  - respuesta inválida → 400 con su `field`;
  - bloqueo de seguridad → NO APTA sin importes en la vista previa;
  - tarifa o reglas ausentes → 409;
  - la vista previa no cambia `updated_at` ni la cuenta de `AdminAuditLog`;
  - aislamiento entre empresas y sucursal no visible;
  - límite de peticiones;
  - idempotencia: misma clave y huella → 200 con el mismo id; otra huella → 409;
  - sin clave, el comportamiento actual;
  - la clave y la huella no llevan el IMEI en claro (búsqueda en la auditoría);
  - `stage` para los 8 estados, `superseded` oculto, vencida antes del cron;
  - guardas «no compra, no paga, no stock».

### PR C — Asistente de 10 pasos (sólo frontend)

- **Alcance**:
  - pasos de §6;
  - guardado por respuesta;
  - barra de impacto con `preview/`;
  - progreso;
  - paso de color con foto (`thumbnail`) y tarjeta con `ImagePending`;
  - `device_options` en el PATCH (necesita la parte backend de E1; si E1 aún no está, el color sólo se muestra y no
    se guarda);
  - bloque de negociación en sólo lectura.
- **Criterios de aceptación**:
  - recargar en el paso 7 conserva las respuestas;
  - nunca se muestra la foto de otro color;
  - sin foto, «Imagen pendiente»;
  - NO APTA sin importes;
  - sin desborde de 320 a escritorio;
  - teclado y foco;
  - una respuesta tardía no pisa a la nueva.
- **Pruebas**:
  - Jest de cada paso;
  - espera de 300 ms y orden de respuestas;
  - color sin foto → marcador;
  - progreso;
  - `tsc`, lint y build;
  - E2E `trade-in.spec.ts` ampliada en Chromium y WebKit a 390 px: flujo completo, recarga a mitad y NO APTA.

### PR D1 — Operaciones del tarifario (backend y frontend, migración de opciones)

- **Alcance**:
  - cambio por % y duplicar como lotes con vista previa y aplicación;
  - `value_rounding_step` (V5) en la política y el paso 12 de §4.2.
- **Criterios de aceptación**:
  - un % que supera la tolerancia deja versiones **pendientes**, nunca aprobadas por política;
  - una entrada con un pendiente es un error de fila;
  - vista previa desfasada → `preview_stale`;
  - el redondeo baja, nunca sube;
  - todo se audita.
- **Pruebas**:
  - +10 % con tolerancia del 5 % → pendientes;
  - −10 % → aprobada por política (no relevante);
  - −95 % rechazado;
  - duplicar hacia una identidad ya existente → 409;
  - aplicar dos veces el mismo lote → no hace nada;
  - redondeo con paso 10: 1 349,99 → 1 340,00;
  - permisos (`manage` contra `approve`);
  - aislamiento.

### PR D2 — Categoría y precio por sucursal (migración)

- **Alcance**: `category` en la entrada; `branch` en la versión con sus dos UNIQUE parciales;
  `effective_version(..., branch)`; facetas del selector.
- **Criterios de aceptación**:
  - sin precios de sucursal, el resultado es idéntico al actual (regresión de toda la suite de la tarifa);
  - el precio de la sucursal gana sólo en su sucursal;
  - la subida se mide dentro de su ámbito;
  - la instantánea dice el ámbito.
- **Pruebas**:
  - una sucursal con precio propio y otra sin él;
  - una versión de sucursal vencida no devuelve la de la empresa (misma regla, por ámbito);
  - un pendiente por (entrada, sucursal);
  - sucursal de otra empresa → 400;
  - guardas de vuelta atrás de la migración.

### PR E1 — Motor: números, tope por regla, operador, negociación (migración)

- **Alcance**:
  - `input=number` con `unit` y `number_max`;
  - ensanchar `when_percent_*`;
  - `TradeInRule.max_amount`;
  - `carrier_lock`;
  - `customer_asking_price` en la evaluación y la cotización;
  - `device_options`.
- **Criterios de aceptación**:
  - las instantáneas v1 siguen leyéndose;
  - `carrier_lock` no aparece en una comprobación abierta antes;
  - el precio que pide el cliente nunca sale en el papel, la página pública ni la auditoría con el importe (sólo
    «se registró»).
- **Pruebas**:
  - rangos de ciclos `[0, 500)`, `[500, 1000)` y `≥ 1000`;
  - percent con tope;
  - CHECK de la regla `_v2`;
  - un bloqueo `carrier_lock` da NO APTA y nunca una deducción;
  - reimpresión byte a byte con `customer_asking_price` presente;
  - `device_options` con una opción ajena a la paleta → 400.

### PR E2 — Límites de ajuste (migración; necesita O-4)

- **Alcance**: `TradeInAdjustmentLimit`, su resolución y la pantalla dentro de Configuración (sin menú nuevo).
- **Criterios de aceptación**:
  - sin filas, el comportamiento es idéntico al actual;
  - dentro del límite no se pide aprobación y se audita con la fila;
  - nunca se pasa del máximo del tarifario.
- **Pruebas**:
  - un rol con +5 % en la sucursal A y sin límite en la B;
  - dos membresías → gana la más permisiva;
  - una fila desactivada no cuenta;
  - límite y máximo: gana el menor;
  - bajada bajo `max_lower_percent` → 400.

### PR E3 — Factores comerciales (necesita O-3 y C-6)

- **Alcance**: grupo `commercial`, efecto `bonus` y paso 11 de §4.2.
- **Pruebas**:
  - un bono no aplica con NO APTA ni PENDIENTE;
  - nunca pasa del máximo;
  - `needs_approval`;
  - la línea con signo `+` en la instantánea.

### PR F — Fotos de estado privadas (migración)

- **Alcance**:
  - `TradeInAssessmentPhoto` con el CHECK de identificador;
  - `build_key` de parte de pago;
  - subida, lista, URL firmada y borrado lógico;
  - exigir la foto cuando `requires_photo` y la respuesta deduce;
  - frontend con cámara, varias fotos y reducción.
- **Criterios de aceptación**:
  - EXIF/GPS eliminado;
  - un políglota no llega al almacén;
  - tope antes de leer;
  - sin `sales.tradein.view` → 403 y otra empresa → 404;
  - nunca se sirve como estático ni en el papel;
  - `may_show_identifier=true` rechazado por la API y por la base de datos.
- **Pruebas**: archivos hostiles (SVG, GIF animado, HTML, JPEG + ZIP), 40 MP, GPS, máximo por evaluación con
  concurrencia (`TransactionTestCase` → `flushing`), auditoría de cada descarga, foto exigida sin subir →
  `photo_required`, y E2E de cámara en WebKit móvil.

### PR G — Recepción y crédito (BLOCKED)

- **G0** (sólo docs, se puede hacer ya): llevar D1–D12, O-1…O-6 y C-1…C-10 al propietario y al contador.
- **G1** (TRADE-IN-01B): `TradeInReception`, capacidades `receive` y `reverse`, unidad usada pendiente de inspección,
  documento de compra según D2 y D9 resuelta. Depende de D2, D3, D6, D7, D9, D10, C-2 y C-3.
- **G2** (TRADE-IN-01C): `Order.trade_in_credit`, la caja (huella con las recepciones), reembolsos y cancelación con
  crédito, nota de venta con el bloque, y **retirar las guardas** de §1.8 en el mismo PR. Depende de D1, D4, D5, D8,
  D11, C-1, C-4 y C-9.
- **Pruebas** (de `adr-trade-in.md` §7):
  - una y dos unidades;
  - rechazo;
  - IMEI repetido (entre recepciones, contra unidades y contra una unidad `SOLD` propia);
  - venta fallida sin unidad ni crédito;
  - pago complementario fallido;
  - doble clic y respuesta perdida;
  - cancelación con la unidad disponible y con la unidad ya movida;
  - devolución;
  - crédito > total;
  - dos empresas y dos sucursales;
  - permisos revocados a mitad;
  - API v1 sin los campos nuevos;
  - E2E en Chromium, móvil y WebKit.

**Orden**: B → C (puede empezar con B) → D1 → E1 → D2 → F → E2/E3 (con su decisión) → G (con sus decisiones). B y C
no llevan migración. D1, D2, E1 y F llevan cada una la suya: agruparlas en una release con su GO.

---

## 9. Riesgos

| Riesgo | Mitigación |
|---|---|
| Convertir lo referencial en comercial sin decisión (descuento falso, base e IGV mal declarados, compra sin sustento) | G está BLOCKED. Las guardas de §1.8 sólo se retiran en G2 con las decisiones citadas. `manual_discount` y un valor nuevo de `PaymentMethod` siguen prohibidos. |
| La vista previa vista como precio vinculante | Lleva `provisional: true`, no se guarda ni se imprime. La cotización sólo nace de «calcular». |
| El precio por sucursal duplica la lógica de vigencia y abre huecos en la aprobación | La misma función con ámbito. Toda primera versión de sucursal pide aprobación. Hay regresión completa de la tarifa. |
| Un cambio masivo por % aprueba subidas sin persona | Pasa por `approval_reasons`. La subida se mide contra la última aprobada por una persona, dentro de su ámbito. |
| Límites por rol: «autoridad = capacidades» se diluye | El límite sólo quita la aprobación dentro de un margen y nunca concede. Se audita la fila. Es una decisión explícita (O-4). |
| Fotos con IMEI completo (bandeja, caja, Ajustes) | CHECK en la base de datos, guía en pantalla, almacén privado y URL corta. Las fotos con identificador sólo llegan con D6. |
| Doble envío de la comprobación deja una NO APTA falsa | `Idempotency-Key` en B. |
| `receive_units` sin idempotencia y `StockMovement` sin UNIQUE | En G1, la recepción tiene su clave única y la unidad es OneToOne. Una sola transacción con candados por identificador. |
| IMEI de un equipo que la tienda vendió | D9 antes de G1. Nunca se duplica la identidad. |
| Bono comercial que infla el costo o esconde un descuento | E3 bloqueado por O-3 y C-6. |
| Migraciones de `store` en paralelo con la línea SUNAT | Coordinar la numeración. Una migración por slice, con sus guardas de vuelta atrás. |
| Instantáneas v1 contra v2 | `schema_version`, lectores tolerantes y ninguna migración de datos del JSON. |
| El selector de la caja sólo sirve la línea nueva | Se reutiliza la paleta (`/admin/catalog/models/<id>/palette/`), no `pos/models/…/configurations/`. Quien no tiene `products.view` usa la búsqueda en el tarifario (`use_catalog`, `trade_in_assessment_views.py:141`). |
| Operación real en producción | Nada de esto se despliega sin release y GO propios. Las capacidades siguen sin conceder y el cron `expire_trade_in_quotes` sin instalar (`docs/NEXT_ACTION.md`). |

---

## 10. Decisiones abiertas del propietario (nuevas)

Se suman a D1–D12 y V1–V7, que siguen abiertas.

| # | Decisión | Recomendación técnica |
|---|---|---|
| O-1 | ¿Hace falta el precio por sucursal (D2) o basta el de la empresa? | Sólo si hay una diferencia real entre sedes. Si no, se omite D2-branch y queda la categoría. |
| O-2 | Etiqueta del bloqueo: «NO APTA» en lugar de «NO ELEGIBLE». | Sí (es sólo texto). |
| O-3 | ¿Factores comerciales (bono o campaña) que suben el valor? ¿Siempre con aprobación? | Esperar a C-6. Si se aprueban, siempre con aprobación y tope en el máximo. |
| O-4 | Límites de ajuste: ¿por rol de la empresa, por capacidad o sin límites (toda subida aprobada)? ¿Topes para bajar? | Empezar sin límites (hoy). Si se piden, por rol y sucursal, con la excepción a AGENTS §3 aceptada por escrito. |
| O-5 | Equipo sin precio: ¿alta exprés al tarifario con aprobación, o valoración manual de una sola vez? | Alta exprés (§3.6). |
| O-6 | ¿La tienda compra equipos sin venta (pago en dinero)? | Fuera de este flujo. Si se quiere, es un proceso propio con caja, bancarización y contador. |
| O-7 | ¿10 pasos fijos, o un paso por grupo de factores de la empresa? | Un paso por grupo, dentro del marco de 10: los grupos son datos de la empresa. |

# ADR · Anulaciones y ajustes SUNAT (FISCAL-ANNUL-01)

**Estado:** PROPUESTA (sólo diseño, sin código). 2026-12-05.
**Rama:** `feat/fiscal-annulments`, desde `origin/master` `e354629f`.
**Contexto:** producción emite desde el 2026-12-05 (factura F001-60 aceptada).

El propietario quiere una sección «Facturación → Anulaciones y ajustes SUNAT». En ella se pide anular o ajustar un comprobante electrónico ya emitido, y **el servidor decide** el mecanismo válido ante SUNAT y lo ejecuta:

- **(A)** Comunicación de Baja (RA).
- **(B)** Resumen Diario con estado «anulado» (`ConditionCode` 3) para la boleta.
- **(C)** Nota de Crédito electrónica con su motivo del Catálogo 09.
- **(D)** Bloqueo con revisión administrativa, cuando no hay ninguna ruta automática válida.

Reglas fijas del propietario:

- Nunca se borra nada.
- Nunca se dice «ANULADO» sin evidencia de SUNAT.
- Nunca se usa una nota de débito como anulación.
- Nunca se reenvía a ciegas.
- Cada solicitud lleva una clave de idempotencia.
- Los estados de la solicitud van separados de los del comprobante.
- Las consecuencias comerciales (reembolso, stock, Kardex, IMEI, comisión, reportes) son flujos aparte y explícitos.

Autoridad: el código de `master` está por encima de los documentos (AGENTS.md §1). Cada hecho del código se cita como `archivo:línea`, con rutas relativas a `backend/store/` salvo que se indique otra cosa.

---

## 1. Fuentes oficiales

Fuentes consultadas el 2026-12-05. Las páginas HTML de `cpe.sunat.gob.pe` responden 403 a lecturas automatizadas, así que se leyeron los PDF y el XLSX descargados. Esos archivos no se versionan.

| ID | Fuente | Qué fija |
|---|---|---|
| **O1** | RS 097-2012/SUNAT, art. 14, en el texto de la **RS 114-2019**, párr. 2.5, vigente desde el 01-07-2019. https://www.sunat.gob.pe/legislacion/superin/2019/114-2019.pdf | Sólo se da de baja la numeración de documentos **no otorgados**, «aun cuando se hubiera generado la CDR». Ver el detalle debajo de la tabla. |
| **O2** | **RS 000048-2026**, art. 9. https://www.sunat.gob.pe/legislacion/superin/2026/000048-2026.pdf. Su vigencia la aplazó la **RS 000143-2026** al **01-01-2027**: https://www.sunat.gob.pe/legislacion/superin/2026/000143-2026.pdf | Los 7 días se cuentan «a partir del día calendario siguiente al de la **generación del documento** que se da de baja». |
| **O3** | RS 097-2012, art. 14.2, en el texto de la RS 114-2019 | La baja de una boleta o de su nota se hace «mediante la inclusión … en un resumen diario correspondiente al día de emisión», con estado «anulado». Ver el detalle debajo de la tabla. |
| **O4** | RS 097-2012, art. 21.1 b), en el texto de la RS 114-2019, párr. 2.7. También el art. 12 | El RC se envía el día de emisión o, como mucho, hasta el **7.º día calendario siguiente**. El envío individual de una boleta se admite hasta 5 días; después sólo por resumen. |
| **O5** | Guía del Resumen Diario. https://cpe.sunat.gob.pe/sites/default/files/inline-files/GUIA_Resumen_de_Boletas_11-01-2018%20%282%29_2_0%20%281%29_0.pdf | Catálogo 19: 1 Adicionar, 2 Modificar, 3 Anulado. «Anulado: aplicable a documentos informados que no ha sido otorgado …, **de lo contrario la anulación de la operación deberá sustentarse mediante Nota de Crédito**». |
| **O6** | Libro de validaciones `AjustesValidacionesCPEv20250421.xlsx`. https://cpe.sunat.gob.pe/sites/default/files/inline-files/AjustesValidacionesCPEv20250421.xlsx | Hoja «Comunicación de Baja1_0» y hoja «Resumen Diario1_1». Los códigos se listan debajo de la tabla. |
| **O7** | Mismo libro, hoja «NotaCredito2_0» | Reglas de la nota de crédito; se listan debajo de la tabla. |
| **O8** | Mismo libro, hoja «Catálogos», Catálogo 09 | 01 Anulación de la operación · 02 Anulación por error en el RUC · 03 Corrección por error en la descripción · 04 Descuento global · 05 Descuento por ítem · 06 Devolución total · 07 Devolución por ítem · 08 Bonificación · 09 Disminución en el valor · 10 Otros conceptos · 11 Ajustes de exportación · 12 Ajustes afectos al IVAP · 13 Corrección del monto neto pendiente de pago y/o de las fechas o montos de las cuotas |
| **O9** | Catálogo 10 (nota de débito) | 01 Intereses por mora · 02 Aumento en el valor · 03 Penalidades u otros conceptos · 11 · 12. **No tiene ningún código de anulación.** |
| **O10** | Reglamento de Comprobantes de Pago, art. 10, num. 1.1 y 1.3. https://www.sunat.gob.pe/legislacion/comprob/regla/capituloIII.pdf | La nota de crédito se emite «por concepto de anulaciones, descuentos, bonificaciones, devoluciones y otros», sólo al mismo adquirente y sobre comprobantes otorgados con anterioridad. |
| **O11** | RS 097-2012, art. 22.3, en el texto de la RS 193-2020. https://www.sunat.gob.pe/legislacion/superin/2020/193-2020.pdf | La NC se emite sobre una factura «que cuente con la CDR respectiva» o sobre una boleta «otorgada con anterioridad». |
| **O12** | RS 000003-2023, art. 12.1 c). https://www.sunat.gob.pe/legislacion/superin/2023/000003-2023.pdf | La factura y su nota se envían a SUNAT en un máximo de **3 días calendario**. |
| **O13** | Manual del programador, mayo 2021. https://cpe.sunat.gob.pe/sites/default/files/inline-files/manual_programador%20%281%29.pdf | Ver el detalle debajo de la tabla. |
| **O14** | Manual de Consulta Integrada. https://cpe.sunat.gob.pe/sites/default/files/inline-files/Manual-de-Consulta-Integrada-de-Comprobante-de-Pago-por-ServicioWEB_v2_0.pdf | `estadoCp`: 0 NO EXISTE, 1 ACEPTADO, **2 ANULADO (comunicado en una baja)**, 3 AUTORIZADO, 4 NO AUTORIZADO. |

**O1, detalle:**
- 14.1 cubre la factura y las notas vinculadas a ella.
- 14.1 b), plazo: «a más tardar hasta el **sétimo día calendario contado a partir del día calendario siguiente de haber recibido la respectiva CDR con estado de aceptada**».
- 14.1 b), agrupación: una RA puede llevar varios documentos «siempre que todos hayan sido generados o emitidos en un mismo día».
- 14.1, último párrafo: no se envía la baja de lo que no se envió a SUNAT.

**O3, detalle.** El plazo es de 7 días calendario y se cuenta así:
- si la boleta ya se informó, desde el día siguiente a su CDR o a la del RC aceptado;
- si no se informó, desde su generación.

**O6, códigos de la hoja «Comunicación de Baja1_0»:**

| Código | Regla |
|---|---|
| **2957** | Error si entre la recepción de la RA y la **fecha de emisión** del documento pasan **más de 7 días**. |
| 2308 | Sólo se admiten los tipos 01, 07, 08, 30, 34 y 42. |
| 2310 | Las notas deben ser de serie `F`. Una boleta o una nota de serie `B` nunca va en una RA. |
| 2398 | El documento está rechazado. |
| 2323 | El documento ya está en otra baja. |
| 2324 | El archivo ya se presentó. |
| 2375 | `ReferenceDate` no coincide con la fecha de emisión. |
| 2346 | `IssueDate` no coincide con la fecha del nombre del archivo. |
| 4203 | Observación: el motivo tiene menos de 3 caracteres. |

**O6, códigos de la hoja «Resumen Diario1_1»:**

| Código | Regla |
|---|---|
| **2957** | Se anula (estado 3) más de 7 días después de la emisión. |
| 2663 | Se modifica o anula algo que no existe en SUNAT. |
| 2282 | Se adiciona algo que ya está informado. |
| 2987 | El documento ya está anulado o rechazado. |
| 3095 | Adicionar y modificar en el mismo envío. |
| 3096 | Modificar y anular en el mismo envío. |
| 4443 | Observación: informado fuera de plazo. |

**O7, reglas de la hoja «NotaCredito2_0»:**

| Código | Regla |
|---|---|
| 2116 | Una serie F sólo modifica una factura. |
| 2399 | Una serie B sólo modifica una boleta. |
| 2119 | El documento modificado debe existir. |
| 2120 | El documento modificado no puede estar de baja. |
| 2121 | El documento modificado no puede estar rechazado. |
| 2885 | La nota no puede tener fecha anterior al documento. |
| 3286 | El total de la nota no puede superar el de la factura. |
| 3209 | La moneda debe ser la misma. |
| 3259/3260/3261, 3315, 3257 | Motivo **13**: sólo sobre una factura **al crédito**, con **total 0** y con `PaymentTerms`. |

**O13, detalle:**
- La RA y el RC se envían con `sendSummary`, que devuelve un ticket.
- `getStatus(ticket)` responde 0 (procesado), 98 (en proceso) o 99 (con errores).
- `getStatusCdr` responde 0001 aceptado, 0002 rechazado o **0003 «existe pero está de baja»**. Sólo admite series F.
- La RA se identifica como `RA-<fecha de generación>-#####`.

**Pendiente de verificar (lo confirma el contador; no se adivina):**

- **V1. Desde cuándo se cuentan los 7 días de la RA hasta el 31-12-2026.** La norma (O1) cuenta desde la CDR aceptada; el validador (O6, 2957) cuenta desde la emisión. **Este diseño toma el más estricto: la fecha de emisión.** A partir del 01-01-2027 la norma (O2) coincide con el validador.
- **V2.** Que la RS 000048-2026 no tenga otro aplazamiento después de la RS 000143-2026. El índice consultado llega a la RS 000163-2026.
- **V3. Si una factura con una NC o ND vinculada puede darse de baja.** Ninguna norma ni regla del validador lo prohíbe, y el código lo niega (ver §2). Se mantiene la negativa.
- **V4.** El máximo de líneas por RA. El de 500 líneas es sólo del RC.
- **V5.** Que una ND no anule. Se deduce de O9 y de O10, pero ninguna norma lo dice literalmente. El sistema lo trata como prohibición.
- **V6. Si un RC puede adicionar (1) y anular (3) la misma boleta en un mismo envío.** 3095 y 3096 no lo prohíben literalmente. El diseño lo evita: primero se informa y después se anula.
- **V7.** El plazo para emitir una NC. No se encontró ninguno para el SEE-Del contribuyente. Sólo rige el plazo de envío de 3 días (O12).
- **V8. Qué libro de validaciones está vigente.** `docs/sunat-estado-2026-11.md:97` dice que el vigente es el del 26.08.2026 (F7), pero la descarga sólo encontró la versión 2025-04-21. Hay que releer las hojas RA, RC y NC del vigente **antes de programar**.
- El repositorio no versiona ningún libro de reglas; la memoria del proyecto lo prohíbe. La copia que había en `scratchpad/sunat-xlsx/` está vacía, y el libro 2025 se volvió a descargar a `scratchpad/dl/`.

---

## 2. Auditoría fase 0: qué existe

Leído en: `fiscal_void_services.py`, `fiscal_note_services.py`, `fiscal_summary_services.py`, `fiscal_services.py`, `fiscal_views.py`, `fiscal_void_views.py`, `models.py`, `accounting/fiscal_states.py`, `accounting/pending.py`, `receipt_coverage.py`, `order_cancellation.py`, `order_returns.py`, `order_refunds.py`, `order_document_copy.py`, `urls.py`, `frontend/app/admin/components/FiscalDocumentPanel.tsx` y `frontend/app/admin/lib/internal-modules.ts`. También `docs/entrega-fiscal-5a-notas.md`, `docs/entrega-fiscal-5b-baja.md` y `docs/sunat-estado-2026-11.md`.

### 2.1 Tabla

| Capacidad | Estado | Evidencia |
|---|---|---|
| RA de factura (01) | **IMPLEMENTADO** | `fiscal_void_services.py:340` crea; `:472` firma con el XSD `VoidedDocuments`; `:513` envía con `sendSummary`; `:590` consulta el ticket; `:623` aplica el CDR-Baja con vinculación. API: `POST admin/fiscal-documents/<pk>/void/` y `admin/fiscal-void-communications/<pk>/{,submit/,status/}` (`urls.py:513-516`). Evidencia BETA: `RA-20260928-1` aceptada (`docs/entrega-fiscal-5b-baja.md:523`). |
| RA de una nota de factura (07/08 serie F) | **IMPLEMENTADO** | `VOIDABLE_DOCUMENT_TYPES` (`fiscal_void_services.py:64`). La nota de una boleta se niega en `:239-245`. |
| RA: plazo | **PARCIAL**, ver **H1** | `void_deadline` (`:177-185`) cuenta 7 días desde `cdr_accepted_at`. Se comprueba al crear (`:265`) y otra vez al enviar (`void_send_blocked_reason`, `:188-217`). |
| RA: «no otorgado» | **PARCIAL**, ver **H3** | Ver el detalle debajo de la tabla. |
| RA: «ya está en otra baja» | **IMPLEMENTADO** | `:306-309`, y en la base `fiscal_void_one_active_per_document` (`models.py:11830`). |
| RA: «tiene una nota aceptada» | **IMPLEMENTADO** | Se niega (`:294-303`). La norma calla (V3). |
| RA: idempotencia | **IMPLEMENTADO** | `request_key` y `_live_request`, que compara además el conjunto de documentos (`:314-337`). En la base: `fiscal_void_idempotent_request` (`models.py:11761`). |
| RA: envío incierto | **IMPLEMENTADO** | `SUBMISSION_UNKNOWN` no se reenvía (`:543-547`). Un envío de más de 30 minutos se da por abandonado (`:536`). |
| RA: recuperar un envío incierto | **PENDIENTE** | H-09 en `docs/sunat-estado-2026-11.md:155`. |
| Baja de boleta por RC con estado 3 | **PENDIENTE** | Ver el detalle debajo de la tabla. |
| NC de factura | **PARCIAL**, ver **H2** | Ver el detalle debajo de la tabla. |
| NC de factura, motivos 01 / 02 / 06 | **IMPLEMENTADO** | Importes y líneas del original, con la evidencia BETA aceptada que cita `docs/sunat-estado-2026-11.md`. |
| NC de factura, motivos 03 / 04 / 05 / 07 / 08 / 09 / 10 | **PENDIENTE**, y hoy el sistema **no los niega**: ver **H2** | No hay NC parcial ni `AllowanceCharge` en la nota (`docs/entrega-fiscal-5a-notas.md:310-313`). |
| NC de factura, motivo 13 | **No aplica hoy** | Todas las facturas salen al contado. Además, con importe total, el validador la rechazaría (O7, 3315). Ver H2. |
| NC sobre una factura con descuento global (cupón, `02`) | **PENDIENTE**; falla cerrado sin gastar número | `docs/entrega-fiscal-5a-notas.md:63-67`; `test_fiscal_credit_note_promo.py:245-271`. |
| ND de factura | **IMPLEMENTADO** | Catálogo 10 `{01,02,03}` (`fiscal/rules.py:37`); el importe viene del cuerpo (`fiscal_views.py:602-615`). **Fuera de este flujo**: una ND nunca anula. |
| NC/ND de boleta (por RC) | **PENDIENTE**; falla cerrado | `fiscal_note_services.py:81-92`. El RC sólo selecciona tipo 03 (`fiscal_summary_services.py:101`). |
| Estado derivado del comprobante | **IMPLEMENTADO** | `accounting/fiscal_states.py:104-128`: una RA viva dice «en curso»; una aceptada, «Dado de baja». **Una línea 3 de RC no está contemplada.** |
| «¿Está dado de baja?» | **IMPLEMENTADO**, sólo RA | `is_voided` (`fiscal_void_services.py:665`) y `receipt_coverage.py:86-106`. |
| Consulta `getStatusCdr` con 0003 «de baja» | **PENDIENTE**, ver **H5** | El conciliador resuelve por el contenido del CDR (`fiscal/provider.py:895-909`); 0003 no se traduce a «dado de baja». |
| Otorgamiento automático (POS, correo, portal) | **PENDIENTE** (GRANT-EVIDENCE-01 PARCIAL) | `record_grant` sólo lo llama `fiscal_void_views.py:155`. |
| Cancelación que deja el comprobante señalado | **IMPLEMENTADO** | Ver el detalle debajo de la tabla. |
| Devolución post-entrega | **IMPLEMENTADO**, fase 1 (pedido completo) | Ver el detalle debajo de la tabla. |
| Reembolso con evidencia | **IMPLEMENTADO** | `order_refunds.py:202` (pendiente) y `:254` (confirmado; pide `company.manage`). Nunca llama a una pasarela. |
| Centro contable: diferencias entre nota y reembolso | **IMPLEMENTADO** | `accounting/pending.py:120-127`: `CANCELLED_WITH_LIVE_DOC`, `REFUND_WITHOUT_NOTE`, `NOTE_WITHOUT_REFUND`. Suma sólo las NC firmes; una NC dada de baja no cuenta. |
| UI de NC, ND y RA | **PENDIENTE** | `FiscalDocumentPanel.tsx:405-445` sólo envía y consulta. Ninguna llamada del frontend usa `credit-notes`, `void`, `grant` ni `fiscal-summaries`. |
| UI de listado y búsqueda de anulaciones | **PENDIENTE** | `internal-modules.ts:339-348`: «El Resumen Diario y las comunicaciones de baja todavía no tienen pantalla». |
| Permisos | **IMPLEMENTADO**, genéricos | `sales.fiscal.view` y `sales.fiscal.issue` (`fiscal_views.py:50-52`); tenant y sucursal vía `_fiscal_document` (`:166-189`) y `_void` (`fiscal_void_views.py:103-127`). Ninguna capacidad específica para anular. |
| Copia por correo (#499, abierto) | **PROPUESTA** en un PR | Copia a la dirección de la empresa de 01/07/08 aceptados y de boletas con RC aceptado. **No incluye la RA ni el estado 3 del RC.** Esa copia no es otorgamiento: no va al adquirente. |

**RA, «no otorgado», detalle.** La puerta falla cerrado (`fiscal_void_services.py:275-291`): pide `granted_at` nulo y además una atestación de no otorgamiento (`attest_not_granted`, `:138-168`). En la base, otorgado y atestiguado son excluyentes (`fiscal_document_grant_is_exclusive`, `models.py:11198`).

**Baja de boleta por RC con estado 3, detalle:**
- El RC sólo escribe `condition_code='1'` (`fiscal_summary_services.py:192`).
- La restricción `fiscal_summary_one_active_per_document` (`models.py:11618-11622`) **impide una segunda línea viva** para la misma boleta, que es lo que exige el estado 3.
- No se vigila el plazo del RC (`docs/sunat-estado-2026-11.md:101`).
- Pendientes declarados: VOID-BOL, VOID-NC-BOL y VOID-ND-BOL (`docs/entrega-fiscal-5b-baja.md:687-689`).

**NC de factura, detalle:**
- `create_fiscal_note` (`fiscal_note_services.py:95`) siempre es una **anulación total**: toma los importes del original (`:142-145`) y las líneas de su XML firmado (`_note_lines`, `:262`).
- Exige la factura aceptada (`:73-79`) y la excluye si tiene una RA viva o aceptada (`:64-72`).
- Idempotente por `(original, note_request_key)` (`models.py:11184-11188`).
- Valida reglas locales antes de gastar el número (`:222`).
- Se envía por el `submit/` de siempre (`fiscal_services.py:1098`).

**Cancelación, detalle.** `order_cancellation.py:424` (`live_fiscal_document`) y `:566-577` (`fiscal_pending=True`, `models.py:2155`): el comprobante no se anula ahí, queda marcado «nota de crédito pendiente».

**Devolución post-entrega, detalle:**
- Recepción (`order_returns.py:538`): devuelve el stock con una línea de Kardex `customer_return` por línea, al costo de su salida. El equipo vuelve identificado por IMEI o serie (`:493`).
- Cierre (`:633`): pasa por `cancel_for_return` (`order_cancellation.py:511`), que hace cuatro cosas:
  - cancela el pedido;
  - mantiene el comprobante y lo marca;
  - compensa la comisión (`:634`);
  - deja **un** reembolso pendiente.

### 2.2 Hallazgos

- **H1 (P1, plazo de la RA).**
  - **Qué pasa.** `void_deadline` cuenta desde `cdr_accepted_at`, que se escribe como `timezone.now()` **en el momento en que el sistema registra la aceptación** (`fiscal_services.py:1251-1253` al enviar, `:1523-1524` al conciliar). Si una factura se envía tarde (hasta 3 días, O12) o se concilia días después de un envío incierto, el sistema da por válida una RA que SUNAT rechaza con **2957** (O6), porque SUNAT cuenta desde la emisión.
  - **Corrección.** Límite = `min(fecha de emisión + 7, fecha de la CDR + 7)`. En la práctica es la fecha de emisión del XML firmado (`issued_at` congelado), en hora de Lima. Desde el 01-01-2027 la norma (O2) da el mismo resultado.
- **H2 (P1, motivo de la NC).**
  - **Qué pasa.** `create_fiscal_note` acepta **cualquier** motivo del 01 al 13 (`fiscal/rules.py:34`), pero siempre emite la anulación total. Una NC con 03, 04, 05, 07, 08, 09 o 10 por el 100 % declara un motivo que no corresponde al importe. Con 13 y un total distinto de 0, SUNAT la rechaza (3315, O7) **después** de gastar el número. `FULL_REVERSAL_CREDIT_REASONS = ('01', '06')` (`fiscal_note_services.py:46`) existe, pero nada lo usa para negar.
  - **Corrección.** Mientras no exista la NC parcial, sólo se admiten **01, 02 y 06**.
- **H3 (P1, otorgamiento).** Nada registra la entrega:
  - la venta en mostrador imprime el ticket;
  - el PDF se descarga;
  - la copia por correo de `order_document_copy.py` se envía;
  - y nada de eso llama a `record_grant`.

  La puerta de la RA descansa sólo en la atestación de una persona. Un comprobante entregado podría atestiguarse como «no otorgado» por error. El diseño (§6) cruza la atestación con las señales de entrega que ya existen y niega si hay alguna.
- **H4 (P2, tope de la NC).** No se comprueba si ya hay otras NC. Dos solicitudes con claves distintas emiten **dos NC totales** sobre la misma factura. SUNAT valida el tope (3286) nota por nota, no la suma. Corrección: la suma de las NC no rechazadas sobre el original, más la nueva, no puede superar el total del original.
- **H5 (P2, baja hecha fuera del sistema).** Una baja hecha desde SUNAT SOL no se detecta: `getStatusCdr` 0003 y `estadoCp` 2 (O13, O14) no se traducen. Esto es el caso «local ≠ SUNAT».
- **H6 (P2, plazo de la RA firmada).** La RA firmada que no se envía antes del plazo queda bloqueada para siempre (`:188-217`); es correcto. Pero ninguna alerta avisa de que el plazo se acerca, y el RC tampoco tiene alerta (G7 en `docs/sunat-estado-2026-11.md:241`).

---

## 3. Matriz de decisión

### 3.1 Entradas

Las calcula el servidor; ninguna sale del cuerpo de la petición.

| Entrada | Origen |
|---|---|
| `T`, tipo | `FiscalDocument.document_type` y el prefijo de la serie (01, 03, 07F, 08F, 07B, 08B) |
| `E`, ambiente | `FiscalDocument.environment`. La solicitud hereda el ambiente; nunca se mezclan (`fiscal_void_services.py:379-385`). |
| `S`, estado SUNAT | `accounting/fiscal_states.state(document)['code']`. Es la **única** traducción; no se crea otra. |
| `F`, fecha de emisión y edad | Fecha local (Lima) de `issued_at` y días hasta hoy |
| `P`, plazo | `fecha de emisión + 7` (H1). Para la boleta, la misma regla (O3, y O2 desde 2027). |
| `G`, otorgamiento | `granted_at`, `not_granted_at` y las **señales de entrega** (§6.3) |
| `CDR` | `cdr_accepted_at` y el hash del CDR. Sin CDR no hay «aceptado». |
| `R`, resumen | La inclusión viva en un RC y su estado |
| `N`, notas | NC/ND con `original_document` = el documento, y su estado |
| `V`, bajas previas | Inclusión viva en una RA, o línea 3 viva en un RC |
| `I`, intención | Ver la lista debajo de esta tabla. **Es lo único que elige la persona**, además del texto del motivo. |

Valores de la intención `I`:
- `anular_operacion`
- `error_ruc`
- `devolucion_total`
- `devolucion_parcial`
- `descuento_posterior`
- `error_descripcion`
- `corregir_credito`
- `otro`

### 3.2 Reglas

Se evalúan en orden y **gana la primera que aplica**. «→ D» lleva siempre un código de bloqueo y un texto que explica qué hacer.

| # | Condición | Resultado |
|---|---|---|
| M0 | El documento no es de la empresa o de una sucursal visible | **404** (no llega a la matriz) |
| M1 | `T` es una ND, o `I` pide anular por ND | **D** `debit_note_never_cancels`: una ND no anula (O9, V5) |
| M2 | `S` es `void_in_progress`, o hay una solicitud abierta sobre el documento | **Devuelve la solicitud existente** (idempotencia). No crea otra. |
| M3 | `S` es `voided`, o tiene línea 3 aceptada | **D** `already_voided`, informativo. Muestra la evidencia (RA o RC y su CDR). |
| M4 | `S` está en {`submission_uncertain`, `sent_no_cdr`, `summary_sent`, `summary_uncertain`} | **D** `state_uncertain`: primero se concilia (`reconcile/`, o se consulta el ticket). Nunca se decide sobre un estado incierto. |
| M5 | `S` = `rejected` | **D** `rejected_needs_nothing`: SUNAT no tiene un documento válido (2398, 2121). No hay nada que anular ante SUNAT; sólo quedan los flujos comerciales (§7). |
| M6 | `S` está en {`generated_unsigned`, `signed_not_sent`, `submission_error`} y `T` es 01, 07F u 08F | **D** `not_sent_yet`: primero se envía **el mismo** documento (reintento seguro); después se vuelve a decidir. No se da de baja lo no enviado (O1, último párrafo). |
| M7 | `T` = 01, `S` está en {`accepted`, `accepted_observed`}, `I` está en {`anular_operacion`, `error_ruc`, `devolucion_total`}, hoy ≤ `P`, `G` es «no otorgado» atestiguado y sin señales de entrega, `N` sin notas vivas ni aceptadas, `V` vacío | **A: RA** |
| M8 | `T` = 01, aceptada, la misma `I` que en M7, **y alguna de M7 falla** (pasó el plazo, otorgada, otorgamiento desconocido o señales de entrega) | **C: NC**. La intención decide el motivo: `anular_operacion`→**01**, `error_ruc`→**02**, `devolucion_total`→**06**. Antes se comprueban tres cosas: el tope (H4); que la factura no tenga descuento global, porque si lo tiene es **D** `nc_global_discount_pending`; y que no tenga una NC total aceptada, porque si la tiene es **D** `already_credited`. |
| M9 | `T` = 01, aceptada, y `N` tiene una NC aceptada **parcial** cuando se pide una anulación total | **D** `partial_note_exists`: una NC total excedería el tope. El remanente es una NC parcial (PENDIENTE). |
| M10 | `T` = 01, `I` está en {`devolucion_parcial`, `descuento_posterior`, `error_descripcion`, `otro`} | **D** `partial_credit_note_pending`. Corresponde a la NC 07, 04, 05, 09, 03 o 10, pero la NC parcial no está implementada. |
| M11 | `T` = 01, `I` = `corregir_credito` | **D** `credit_terms_not_applicable`: el sistema emite sólo al contado. La NC 13 exige una factura al crédito (3260). |
| M12 | `T` = 07F, aceptada, `I` = `anular_operacion`, hoy ≤ `P`, no otorgada atestiguada, `V` vacío | **A: RA** de la nota |
| M13 | `T` = 07F o 08F, en cualquier otro caso | **D** `note_reversal_needs_accountant`: revertir una NC aceptada y otorgada no tiene ruta automática (pregunta Q5) |
| M14 | `T` = 03, `S` está en {`pending_summary`, `pending_summary_after_rejection`, `in_summary_not_sent`} | **D** `inform_first`: primero se informa con estado 1 (RC del día) y después se vuelve a decidir (V6). Desde la UI se puede generar ese RC si la persona tiene `sales.fiscal.issue`. |
| M15 | `T` = 03, `S` = `reported_by_summary`, `I` está en {`anular_operacion`, `error_ruc`, `devolucion_total`}, hoy ≤ `P`, no otorgada atestiguada, sin notas, `V` vacío | **B: RC con estado 3**. **PENDIENTE (PR-5)**; mientras no exista, **D** `boleta_void_pending`. |
| M16 | `T` = 03, informada, la `I` de M15 y M15 falla (otorgada, sin atestación, plazo vencido o con una nota viva) | **C: NC-BOL** 01, 02 o 06, serie B, informada por RC. **IMPLEMENTADO (PR-6)**. Es el caso **más frecuente** en tienda: la boleta de mostrador se entrega al nacer. Se bloquea con `already_credited` / `credit_note_pending_signature`, `nc_global_discount_pending` o `boleta_note_series_missing`. |
| M17 | `T` = 07B u 08B | **B** (estado 3 de la nota en un RC) si no se otorgó y está en plazo; si no, **D**. **Sigue en D** `boleta_note_pending`: PR-6 emite e informa la nota, pero no revierte una nota de boleta. |
| M18 | Cualquier otra combinación | **D** `no_valid_route`, con el resumen de las entradas |

**Notas de la matriz:**

- **Ambiente.** BETA y producción siguen la **misma** matriz. Un documento BETA se anula en BETA y la UI lo rotula «PRUEBA». Nunca cuenta como evidencia (`receipt_coverage.py:16-18`).
- **Pausa o interruptor apagado.** Si `fiscal_config.new_documents_paused()` o `issuing_credentials` lo niegan, A y C quedan en `validacion_pendiente` con el bloqueo `issuing_paused`. Se reintentan cuando se reanuda la emisión, nunca solas.
- **Preferencia de A sobre C.** Cuando las dos son válidas, gana A: la baja hace desaparecer la numeración y no deja una NC que otorgar. La persona **no elige**: el servidor decide. La vista previa explica por qué.
- **El plazo se vuelve a evaluar al ejecutar.** Si una solicitud A o B pierde el plazo antes del envío, pasa a `requiere_intervencion` (`deadline_passed`) y la UI propone una solicitud nueva, que la matriz resolverá como C. **Nunca se cambia el mecanismo en silencio** dentro de la misma solicitud.

---

## 4. Modelo propuesto: `FiscalAnnulmentRequest`

Antes de crearlo se buscó un modelo existente. No hay ninguno que represente la **petición**: `FiscalVoidCommunication`, la NC (`FiscalDocument`) y `FiscalDailySummaryDocument` son los **artefactos**. La solicitud los enlaza; no los duplica.

```
FiscalAnnulmentRequest
  company            FK Company PROTECT                  # se resuelve en el servidor
  branch             FK Branch PROTECT null              # order.fulfillment_branch, copiado para filtrar
  document           FK FiscalDocument PROTECT           # el comprobante objetivo
  environment        char(16)                            # copiado de document; inmutable
  intent             char(24) choices §3.1
  reason_text        char(100)                           # 3..100 (RA: 4203; NC: descripción del motivo)
  request_key        char(64)                            # la envía el cliente (UUID)
  decision           char(16)  {ra, rc_void, credit_note, blocked}
  decision_rule      char(8)   p. ej. 'M8'
  decision_inputs    JSON      # T, E, S, F, P, G, N, V tal como se evaluaron, con la versión de la matriz
  note_reason_code   char(2)   blank                     # 01/02/06 si decision=credit_note
  blocker_code       char(40)  blank
  blocker_detail     char(500) blank
  status             char(24)  ver §5
  void_communication FK FiscalVoidCommunication null PROTECT
  summary_line       FK FiscalDailySummaryDocument null PROTECT   # PR-5
  credit_note        FK FiscalDocument null PROTECT related_name='+'
  sunat_code         char(10) blank ; sunat_message char(500) blank
  requested_by       FK user SET_NULL ; requested_by_name char(150)
  attested_by        FK user SET_NULL null               # quien atestiguó «no otorgado», si aplica
  executed_by        FK user SET_NULL null ; executed_at
  closed_at          datetime null
  created_at / updated_at
```

**Restricciones:**

- `UniqueConstraint(company, environment, request_key)`, con la condición `request_key != ''`. Es la idempotencia: la misma clave **y el mismo documento e intención** devuelven la misma solicitud; la misma clave con otro documento da 409, como `_live_request` (`fiscal_void_services.py:314-337`).
- `UniqueConstraint(document)` con la condición `status ∈ ABIERTOS` (`fiscal_annulment_one_open_per_document`): una sola solicitud abierta por comprobante.
- `CheckConstraint`: si la decisión es `ra`, la solicitud no tiene `credit_note`; si es `credit_note`, no tiene `void_communication`. La que no corresponde queda nula.
- `CheckConstraint`: `decision='blocked'` ⇔ `blocker_code != ''`.

**Eventos.** `FiscalAnnulmentEvent` lleva `request`, `sequence`, `from_status`, `to_status`, `actor`, `actor_name`, `at`, `detail` (JSON, sin datos personales) y `UniqueConstraint(request, sequence)`. Es de sólo agregar, como `FiscalAdministrativeReview` (`models.py:11322`): su `save` y su `delete` se niegan a modificar, y su manager se niega a las escrituras masivas.

**Auditoría.** Cada transición también deja un `AdminAuditLog` **con `company`** (AGENTS.md §3). Las acciones son `fiscal_annulment_{requested,attested,executed,accepted,rejected,uncertain,blocked,withdrawn}`, con ids e identificadores y nunca datos del cliente.

**Alcance y otros detalles:**
- La lectura filtra por `company`, y además por `document__order__in=visible_orders(...)`, como `_void` (`fiscal_void_views.py:103-127`).
- Una solicitud ajena responde 404.
- La migración va después de `0203` (#499). Si #499 se fusiona antes, se coordina el número.

---

## 5. Máquina de estados

```
          ┌────────────── retirar (sólo antes de enviar) ──────────────► descartada
          │
solicitada ──► validacion_pendiente ──► lista_para_envio ──► enviada ──► pendiente_respuesta ──► aceptada
   │               │  (falta atestación,     (RA/NC firmada,     (claim      (ticket guardado,       │
   │               │   pausa, aprobación)     línea RC reservada)  tomado)    98, NC sin CDR)         │
   │               ▼                                     │            │             │               ▼
   └──(matriz=D)─► requiere_intervencion ◄──(plazo vencido, rechazo que exige criterio, incierta > 24 h)
                                              ▲                        │             │
                                              │                        ▼             ▼
                                              └──────────────────── incierta     rechazada
```

| Estado | Significado | Abierto |
|---|---|---|
| `solicitada` | Creada; la decisión ya está calculada y congelada en `decision_inputs` | sí |
| `validacion_pendiente` | Falta una condición: la atestación de no otorgamiento (A/B), la aprobación (§8) o el fin de una pausa | sí |
| `lista_para_envio` | Artefacto creado y firmado (RA o NC), o línea 3 reservada en un RC. El número ya se gastó y **no se recicla**. | sí |
| `enviada` | Hay un envío en curso (`submitting_since`). Lo cubre el reclamo de 30 minutos que ya existe. | sí |
| `pendiente_respuesta` | Hay ticket (RA/RC) y `getStatus` responde 98, o la NC se envió sin CDR concluyente | sí |
| `aceptada` | CDR aceptada **vinculada** al artefacto (`cdr_matches_document`). Es **el único** estado que permite decir «Dado de baja» o «Anulada por NC». | no |
| `rechazada` | CDR de rechazo. Las líneas de la RA o del RC quedan `superseded` (`fiscal_void_services.py:653-657`) y una solicitud **nueva** vuelve a pasar por la matriz. | no |
| `incierta` | `SUBMISSION_UNKNOWN`, `cdr_mismatch` o `cdr_unreadable`. **No se reenvía**: se concilia. | sí |
| `requiere_intervencion` | La matriz dio D, venció el plazo, hay un rechazo con un código que pide criterio o lleva más de 24 h incierta | sí, hasta que se resuelve o se descarta |
| `descartada` | La persona la retiró **antes** de `enviada`. Con una RA o NC ya firmada, el número queda gastado y se documenta. | no |

### 5.1 Una sola fuente de verdad

El estado de la solicitud **se deriva** del estado de su artefacto con una tabla exhaustiva, como en `accounting/fiscal_states.py:51-89`:

- `FiscalVoidStatus.SUBMITTED` → `pendiente_respuesta`
- `SUBMISSION_UNKNOWN` → `incierta`
- `ACCEPTED`, `ACCEPTED_WITH_OBSERVATION` → `aceptada`
- y así con cada valor de cada enum.

`sync(request)` recalcula bajo `select_for_update`. Un test falla si se añade un valor a `FiscalVoidStatus`, `FiscalDocumentStatus` o `FiscalSummaryStatus` sin mapearlo. La solicitud **nunca** contradice a su artefacto.

### 5.2 Fallos y reintentos

- **Error de transporte demostrable** (`SUBMISSION_ERROR`): el **mismo** artefacto se reintenta, con el mismo número.
- **Envío incierto**: se concilia y nada más. Para una NC es `getStatusCdr`; para una RA o un RC se consulta el ticket. Si no hay ticket, es H-09: revisión manual.
- **Caída del proceso** a mitad de envío: `submitting_since` caduca a los 30 minutos (`fiscal_summary_services.py:48`) y el reclamo se puede volver a tomar. No hay doble ticket: el ticket se guarda bajo bloqueo (`fiscal_void_services.py:565-588`).
- **Plazo**: se vuelve a evaluar en `execute` y en cada envío (`void_send_blocked_reason`).

---

## 6. Cómo cada mecanismo reutiliza lo que existe

**No se reconstruye nada.** El motor (`fiscal_annulment_services.py`) orquesta:

1. `decide(facts) -> Decision` es una función **pura**, sin ORM ni red, sobre una estructura de hechos. Así se prueba la matriz tabla por tabla.
2. `collect_facts(document)` lee el ORM, con prefetch como `fiscal_states`.
3. `execute(request)` llama a los servicios de abajo.

### 6.1 A · RA (factura, o nota de serie F)

1. Corregir antes `void_deadline` (H1). Esto va en PR-1 y lo heredan también los endpoints actuales.
2. `check_void_eligible(document)` (`fiscal_void_services.py:220`).
3. `create_void_communication(company, targets=[(document, reason_text)], request_key=f'annul-{request.pk}')` (`:340`). La clave deriva de la solicitud, así que un doble clic o dos procesos devuelven la misma RA.
4. `sign_void_communication(...)` (`:472`), con `issuing_credentials` (`fiscal_views.py`) antes de numerar, como hace hoy `fiscal_void_views.py:237-242`.
5. `submit_void_communication(void, provider)` (`:513`). Después, `poll_void_communication` (`:590`) desde el comando periódico o desde el botón «Consultar».
6. Agrupar varios documentos del mismo día en una RA (O1) queda **fuera** de la v1. Una solicitud es un documento; agrupar lo decide después el comando, si el propietario lo pide.

### 6.2 C · NC (factura en la v1; boleta en PR-6)

1. Antes de llamar al servicio se comprueban tres cosas:
   - motivo ∈ {01, 02, 06} (H2);
   - tope: suma de las NC no rechazadas + total del original ≤ total del original (H4);
   - sin descuento global en el original. Hoy el servicio ya lo niega solo, sin gastar número (`test_fiscal_credit_note_promo.py:245-271`).
2. `create_fiscal_note(original, note_type='07', reason_code=..., reason_description=reason_text, request_key=f'annul-{request.pk}')` (`fiscal_note_services.py:95`).
3. `sign_fiscal_note` (`fiscal_note_services.py:343`) y luego el envío normal `submit_fiscal_document` (`fiscal_services.py:1098`), con su historial `FiscalSubmissionAttempt`. Si el resultado es incierto, se concilia con `reconcile_fiscal_document` (`:1351`).
4. La NC se envía en un máximo de 3 días (O12). El comando periódico avisa a los 2 días.
5. **La NC también se otorga al cliente** (O10): queda como paso comercial explícito (§7), no automático.

### 6.3 Entrega al cliente (H3, decidido por el propietario el 2026-12-05; PR-4)

**ENTREGADO** es evidencia fiable de que el papel fiscal se puso a disposición del cliente o se le entregó. Los eventos van separados, como acciones de `AdminAuditLog` con la empresa (`fiscal_delivery.py`), sin migración:

| Evento | Cuándo | ¿Otorga? |
|---|---|---|
| `fiscal_document_downloaded_internal` | Descarga del PDF A4 u 80 mm, del XML o del CDR por el personal o el contador. Una petición HEAD no registra nada. | No |
| `fiscal_document_printed` | El agente confirma que el ticket ESC/POS salió de la impresora. | No |
| `fiscal_document_delivered_to_customer` | La caja confirma «Entregado al cliente» (`POST admin/orders/{id}/fiscal-document/delivery/`, permiso `sales.pos.use`). Sólo ventas de caja y dentro de las 24 horas de la venta; ningún botón toma el foco. | Sí (`pos_print`) |
| `fiscal_document_sent_to_customer` | El PDF enviado al correo del cliente que figura en el pedido y aceptado por el servicio de correo. La evidencia dice `smtp_accepted: true`, `effective_delivery: false`. | Sí (`email`) |
| `fiscal_document_sent_to_other_address` | El PDF enviado a cualquier otra dirección que no sea de la empresa (una factura de mostrador no trae el correo del cliente). | Sí (`email`, `order_address: false`) |
| `fiscal_document_accessed_by_customer` | El cliente lo descarga desde su cuenta. Hoy no existe esa descarga: el evento queda listo. | Sí (`ecommerce_portal`) |

No son entrega: la copia interna de #499, un correo a un buzón de la empresa o de su personal (`fiscal_document_sent_to_company_address`), ni lo que la caja marca como «No entregado» (`fiscal_document_not_delivered_reported`, que tampoco es la atestación firmada).

**Atestación «no otorgado».** Sigue auditada y nunca tapa una evidencia: con cualquier evento de entrega, envío o acceso registrado se niega. Un evento posterior no la borra: queda registrado, la contradicción se marca para revisión (`fiscal_document_delivery_contradiction`) y la puerta de la baja se niega. La ausencia de eventos no prueba nada: la baja exige la atestación Y ninguna evidencia. La puerta se revisa al crear, antes de firmar y, bajo el bloqueo del comprobante, justo antes de transmitir.

### 6.4 B · RC con estado 3 (PR-5, implementado)

1. **Migración `0209_fiscal_summary_void_lines`** (depende de 0205; 0206, 0207 y 0208 son de la rama de parte de pago, sin fusionar). `fiscal_summary_one_active_per_document` se sustituye por:
   - una línea viva que **informa** la boleta (estado 1 o 2) como mucho;
   - una línea viva que la **anula** (estado 3) como mucho;
   - un `CheckConstraint` con el estado en 1, 2 o 3.

   Que la línea 3 sólo exista cuando la línea 1 está en un resumen **aceptado** lo exige el servicio, bajo el bloqueo de la boleta: una restricción no puede leer el estado de otra tabla. La reversa se niega mientras exista una línea 3 viva.
2. **`fiscal_summary_services.create_void_summary`** arma un resumen propio con una sola línea 3, con `ReferenceDate` igual al día de emisión de la boleta (O3), y lo firma en el mismo acto. Reutiliza `_create_summary` (con `condition_code`), `sign_daily_summary`, `submit_daily_summary` y `poll_daily_summary`. Nunca se mezcla con las líneas 1 del día: el rechazo de uno no libera al otro.
3. **Lecturas.** Una boleta cuenta como dada de baja sólo cuando ese resumen fue **aceptado**:
   - `fiscal_states.state` la lee como `voided`, y mientras viaja como «baja en curso»;
   - `is_voided` y `receipt_coverage.settled_system_receipts` la excluyen;
   - el centro contable la lee por esos estados.

   Un resumen de baja rechazado marca su línea como superada y la boleta vuelve a «informada».
4. **Motor.**
   - `decide()` elige `rc_void` (M15) para una boleta informada por un resumen aceptado, sin evidencia de entrega, con la atestación, dentro del plazo y sin notas.
   - El plazo es la fecha de emisión en Lima + 7. Es el reloj más estricto: la norma cuenta desde la CDR del resumen, que nunca es anterior a la emisión.
   - En los demás casos elige la NC de boleta (M16, PR-6, §6.6), o bloquea con `inform_first` si la boleta no está informada todavía.
5. **Decisión de ejecución.** El motor arma su propio resumen de baja en el momento, sin dejar una línea en cola para la pasada de las 23:30:
   - lo hace dentro del candado del resumen de la empresa (`summary_run_lock`, el mismo que usan la pasada programada y el comando manual);
   - vuelve a comprobar las condiciones de la baja bajo el bloqueo de la boleta antes de firmar y antes de enviar;
   - si el candado está ocupado, la solicitud queda como estaba y «Consultar» lo reintenta;
   - la pasada programada nunca envía ni bloquea por un resumen de baja (`fiscal_daily_summary.is_resumable`);
   - la solicitud llega a «aceptada» sólo cuando ese resumen es aceptado.
6. **Correcciones de la revisión de #514.**
   - **El envío de un resumen de baja tiene un solo control.** `submit_daily_summary` lo aplica a cualquier resumen con líneas en estado 3, también si llega por el endpoint genérico «Enviar resumen».
     - Bloquea las boletas en orden de pk y después el resumen, en el mismo orden que la comunicación de baja.
     - Exige que la solicitud dueña siga abierta y fuera de intervención.
     - Repite los controles de la baja: evidencia de entrega, atestación, estado incierto, plazo y notas vivas.
     - Si algo falla, no envía nada y explica el motivo (`FiscalVoidSummaryBlocked`, con su código). El motor pasa la solicitud a intervención con ese código.
   - **Permiso en producción.** En producción, el endpoint genérico exige además `sales.fiscal.annul` para un resumen de baja (403 `annul_capability_required`, auditado).
   - **Datos para el panel.** `summary_payload` informa `is_void_summary`, y `can_submit` es falso para esos resúmenes: se envían desde «Anulaciones y ajustes».
   - **Retiro contra preparación.** `_prepare_summary_void` bloquea la solicitud dentro del bloqueo de la boleta y no hace nada si ya no está abierta.
   - **Línea de baja viva.** `create_void_summary` niega cualquier línea de baja viva. El motor sólo lo llama para una solicitud que aún no tiene línea; la re-revisión de #514 quitó la rama que devolvía la línea propia, porque nunca se usaba.
   - **Re-revisión de #514.** La lista de resúmenes lee en la misma consulta cuántas líneas tiene cada resumen y si es de baja. Antes hacía dos consultas por fila. El plazo de la baja de una boleta usa `VOID_PLAZO_DAYS`.
   - **Número del RC.** El «Generar» manual del panel toma `summary_run_lock`; si está ocupado responde 409 `summary_run_busy`. Si el número del RC choca de todos modos, `create_void_summary` reintenta una vez y después pide «reintente en un momento», sin error 500.
   - **Comando manual.** `fiscal_daily_summary` tampoco cuenta los resúmenes de baja como inciertos, interrumpidos o en curso, igual que la pasada programada.
   - **Pantalla.** El mecanismo `rc_void` se llama «Baja por resumen diario»:
     - el detalle muestra «Resumen diario (baja)» con su número, su estado (los nombres de `FiscalSummaryStatus`) y su ticket;
     - la vista previa muestra el plazo y el botón «Emitir baja por resumen diario».

### 6.5 D · Bloqueo

- No envía nada y no gasta ningún número.
- Persiste la solicitud en `requiere_intervencion` con `blocker_code` y `blocker_detail`, para que aparezca en la lista y la revise el contador.
- La resolución es una de dos:
  - una solicitud **nueva**, cuando el bloqueo desaparece (por ejemplo, después de conciliar);
  - `descartada`, con un motivo.
- Si el propietario lo pide, la constancia de revisión puede reutilizar el patrón de `FiscalAdministrativeReview`: sólo agregar, con el nombre del contador y lo que se vio en el portal.

---

### 6.6 C · NC de boleta por RC (PR-6, implementado)

Sin migración: el modelo ya tenía lo necesario (`credit_note` en la solicitud, líneas de resumen para cualquier documento).

1. **Emisión** (`fiscal_note_services`). Se quita el cierre de las notas de boleta. Una NC o ND de boleta:
   - lleva serie B (`resolve_note_series` filtra por el prefijo del original; validación 2399);
   - sólo nace sobre una boleta **informada por un resumen aceptado** (si no, SUNAT rechaza el resumen entero: 2989);
   - no nace si la boleta tiene una baja por resumen (estado 3) viva o aceptada (2990). Se comprueba bajo el bloqueo de la boleta, el mismo que toma su baja: una nota y una baja nunca pasan las dos;
   - conserva las guardas de PR-1: motivos 01, 02 y 06 para la NC total, una sola NC total viva, `request_key` obligatoria y la comprobación de conflictos;
   - nunca se envía por `sendBill` (la negativa de `submit_fiscal_document` sigue).
2. **Serie.** Si falta la serie B, `resolve_note_series` lanza `FiscalNoteSeriesMissing` con el código `boleta_note_series_missing` y el texto «Serie de nota de crédito de boleta no configurada». El código nunca crea una serie: la crea el MASTER en Facturación › Series. El preflight lista las series B de nota y avisa si faltan.
3. **Resumen** (`fiscal_summary_services`, `fiscal/summary.py`).
   - `select_eligible_notes` toma las notas de boleta firmadas del día, sólo si su boleta sigue informada por un resumen aceptado y sin baja viva. Si no, la nota espera. `select_eligible_boletas` vuelve a tomar sólo boletas.
   - **Las notas van en su propio resumen del día, aparte del de las boletas** (decisión del coordinador, 2026-12-06). SUNAT acepta o rechaza un resumen entero (§52). Así, un rechazo o un envío incierto causado por una nota nunca rechaza ni deja varadas las boletas del día, y al revés.
   - `generate_daily_summaries` arma primero el resumen de las boletas y después, aparte, el de las notas (`kinds`). Los dos se arman bajo el mismo candado y con la misma reserva de correlativo, así que cada uno tiene su propio número RC. `summary_kind` y `of_kind` distinguen los dos tipos; la lista de resúmenes del panel informa `kind`.
   - Cada nota va con estado 1, en su propia línea con `cac:BillingReference/cac:InvoiceDocumentReference` (serie-número de la boleta y tipo `03`). Va entre el adquirente y el estado, como en la estructura de la Guía (campos 15–17).
   - La validación local exige la referencia en una nota informada (2524/2583) y la niega en una boleta (2582).
   - **Nunca se mezcla con un estado 3.** Las bajas viajan en su propio resumen (`create_void_summary`). 3095 y 3096 hablan de un mismo comprobante adicionado y modificado, o modificado y anulado, en un envío. Una nota y su boleta nunca van en el mismo resumen, porque la nota exige la boleta ya aceptada.
4. **Pasada programada** (`fiscal_daily_summary_auto`). Por cada fecha trata primero las boletas y después las notas, cada tipo por su cuenta y bajo el mismo candado (`summary_run_lock`):
   - retoma, arma, envía y consulta;
   - **el bloqueo es por fecha y por tipo.** Un resumen incierto, interrumpido o en curso bloquea sólo su tipo de esa fecha. Lo mismo un rechazo anterior: los documentos de un resumen rechazado no se reenvían solos;
   - avisa de las notas de boleta fuera de plazo (7 días), como de las boletas.
5. **Comando manual** (`fiscal_daily_summary`).
   - El plan lista aparte «Notas de boleta firmadas sin resumen», con la boleta que modifica cada una, y dice que `--apply` armaría «un resumen aparte».
   - `--apply` trata los dos tipos: retoma, arma, envía y consulta cada uno. Un resumen incierto, interrumpido o en curso de un tipo detiene sólo ese tipo. Al final sale el peor código.
   - La línea final añade `notas=N` cuando hubo notas. Cuando se trataron los dos tipos, `summary=` y `status=` los listan separados por comas.
6. **Motor.**
   - M16 elige `credit_note` para una boleta informada cuando la baja no procede.
   - `prepare` emite y firma la nota. `send` no transmite nada: la nota espera el resumen y la pantalla no pide proveedor.
   - El estado de la solicitud sigue al resumen que lleva la nota, nunca al estado propio de la nota, que queda «firmada»:
     - firmada y sin resumen: «lista para envío»;
     - en un resumen: el estado de ese resumen;
     - en un resumen aceptado: «aceptada»;
     - en un resumen rechazado: «rechazada», con el código de SUNAT. Si una persona la vuelve a informar, la solicitud sigue al resumen nuevo.
   - Tras el veredicto de un resumen, `_apply_summary_cdr` actualiza las solicitudes cuya nota o línea de baja llevaba (`sync_for_summary`). Un fallo ahí se registra y no deshace el veredicto.
   - «Consultar» pregunta por el ticket de ese resumen.
   - `void_if_attested` también ofrece la atestación cuando abriría la baja de una boleta (`rc_void`). Antes sólo la ofrecía para una RA.
7. **Correo.** La copia interna sale cuando el resumen que lleva la nota es aceptado, con el CDR del resumen (`fiscal_mail_copy.settlement`, sin cambios).
8. **Pantalla.**
   - La vista previa trae `mechanism_label` («Nota de crédito de boleta (resumen diario)») y `via_summary`.
   - El diálogo dice que la nota se informa en el resumen diario, y el botón dice «Emitir nota de crédito de boleta».
   - El detalle muestra el resumen que lleva la nota (número, estado y ticket), o que la nota lo espera.
9. **Decisiones aceptadas por el coordinador (2026-12-06).**
   - **«Rechazada» no es final para una nota de boleta.** Si SUNAT rechaza el resumen que la lleva, la nota sigue viva (queda «firmada») y la pasada programada no la reenvía. Si una persona la informa de nuevo con `fiscal_daily_summary --apply` y SUNAT acepta, la solicitud pasa de «rechazada» a «aceptada».
   - **La atestación «no otorgado» se ofrece también para la baja de una boleta** (`void_if_attested` con `rc_void`). Sin eso, una boleta sin atestación iría siempre a la nota de crédito.
   - **Límites de esta versión:**
     - la nota de débito de boleta existe por el endpoint genérico; el motor sólo emite notas de crédito;
     - no hay una prueba positiva de la NC de una boleta con descuento por línea (promoción);
     - falta el ensayo en BETA contra SUNAT real;
     - M17 (revertir una nota de boleta) sigue bloqueada.

## 7. Consecuencias comerciales: siempre aparte

Una solicitud aceptada **no** reembolsa, no repone stock, no mueve el Kardex, no toca IMEI ni serie, no cambia la comisión ni cancela el pedido. Es la misma regla que ya declaran `fiscal_void_services.py:18-22` y `fiscal_note_services.py:18-22`.

La pantalla de la solicitud aceptada muestra una **lista de comprobación** con enlaces a los flujos que ya existen, cada uno con su autoridad:

| Consecuencia | Flujo existente | Autoridad |
|---|---|---|
| Cancelar el pedido (mercadería que no salió) | `cancel_order` (`order_cancellation.py:441`): repone stock (`:788`), anula la nota de venta (`:860`) y cierra la comisión (`:634`) | `sales.orders.manage`, o un superior |
| Devolución de mercadería entregada | `request_return`, luego `receive_return` (Kardex `customer_return` e IMEI o serie identificado, `order_returns.py:493-538`), luego `close_return` | `sales.orders.manage` + `inventory.adjust` + un superior |
| Reembolso | `record_pending`, luego `confirm` con evidencia (`order_refunds.py:202,254`) | `sales.orders.manage` + `company.manage` para confirmar |
| Otorgar la NC al cliente | Correo al cliente o impresión. PR-4 lo registra como otorgamiento. | `sales.fiscal.issue` |
| Reportes | Automático **por lectura**: `accounting/pending.py` ya cruza las NC firmes con los reembolsos confirmados (`:120-127`) | — |

**Banderas nuevas (PROPUESTA, PR-2):**
- `VOIDED_SALE_ACTIVE`: comprobante dado de baja o anulado por NC total, con el pedido **no** cancelado. Avisa sin actuar.
- En sentido inverso, `CANCELLED_WITH_LIVE_DOC` ya existe y sirve de bandeja de entrada para sugerir una solicitud. La lista de la sección muestra «Ventas canceladas con comprobante vigente» como sugerencias, **sin** crear solicitudes solas.

---

## 8. Permisos

| Acción | Requisito |
|---|---|
| Ver la lista y el detalle | `sales.fiscal.view`. Tenant y sucursal vía `visible_orders`. Si es ajena, 404. |
| Vista previa y crear la solicitud | `sales.fiscal.issue` sobre el documento (`_fiscal_document`, `fiscal_views.py:166`) |
| Atestiguar «no otorgado» | `sales.fiscal.issue`. Queda el autor; la reutiliza `attest_not_granted` (`fiscal_void_services.py:138`). |
| **Ejecutar en BETA** | `sales.fiscal.issue` |
| **Ejecutar en PRODUCCIÓN** | Capacidad **nueva y explícita** `sales.fiscal.annul`, que ningún rol trae por defecto (como `sales.fiscal.credentials.*` de G6, `internal-modules.ts:929-931`), más `issuing_credentials` en verde. Propuesta: el MASTER de la plataforma la tiene siempre; la empresa la concede a quien decida (Q7). |
| Cuatro ojos en producción (opcional) | Si la empresa lo activa, quien ejecuta ≠ quien solicita (Q7) |
| Retirar | Quien solicitó, o quien tiene `sales.fiscal.annul`, sólo antes de `enviada` |

**Endpoints existentes (Q8, DECIDIDO en PR-2).** `credit-notes/`, `void/` y `not-granted/` siguen existiendo y heredan los arreglos de PR-1 (H1, H2, H4). Cuando el comprobante es de **producción**, además de `sales.fiscal.issue` exigen `sales.fiscal.annul`, para que nadie se salte la autoridad del motor (`fiscal_views.production_annul_refusal`; la negativa es un 403 auditado). En BETA no cambian. `debit-notes/` no anula nada y no cambia. Se eligió este cambio, el más pequeño y seguro, en lugar de redirigirlos al motor.

---

## 9. Interfaz

**Ruta.** `/admin/sales/fiscal-adjustments`, bajo Ventas → «Facturación electrónica» (`internal-modules.ts:339-348` pasa de `partial` a tener `href`). Título: **«Anulaciones y ajustes SUNAT»**.

### 9.1 Lista

- **Columnas:** documento, cliente (enmascarado), sucursal, intención, mecanismo, estado, plazo restante, fecha y quién.
- **Filtros:** estado, mecanismo, tipo, ambiente, sucursal y fechas.
- **Búsqueda:** serie-número, número de pedido y nombre del cliente.
- **Bloque «Sugerencias»:** las ventas con `CANCELLED_WITH_LIVE_DOC` o `REFUND_WITHOUT_NOTE`.
- La tabla ancha va en su propio contenedor (AGENTS.md §7).

### 9.2 Botón «Solicitar anulación o ajuste»

También aparece en `FiscalDocumentPanel.tsx`, junto a «Consultar constancia». Pasos:

1. **Comprobante:** búsqueda por serie-número, o viene ya fijado desde el pedido.
2. **Qué pasó:** la intención en lenguaje llano, por ejemplo «Se emitió por error y no se entregó» o «El cliente devolvió todo», más el motivo (3–100 caracteres).
3. **Vista previa** (`POST …/preview/`, no guarda nada). Muestra:
   - el mecanismo decidido y **por qué**, con la regla Mx en texto;
   - el plazo restante;
   - el documento que se emitirá (por ejemplo «Nota de crédito F001-… · motivo 01 · S/ 1 180,00»);
   - qué **no** va a pasar («no devuelve dinero, no repone stock»);
   - si es D, el bloqueo y qué hacer.
4. **Atestación** (sólo A/B): casilla y texto, «Declaro que este comprobante no fue entregado ni puesto a disposición del cliente».
5. **Confirmación:**
   - banda de ambiente («PRODUCCIÓN — tiene efecto tributario» o «PRUEBA»);
   - se escribe el identificador del comprobante para habilitar el botón;
   - el botón dice el verbo exacto: «Emitir comunicación de baja» o «Emitir nota de crédito».

### 9.3 Detalle de la solicitud

- Línea de tiempo con `FiscalAnnulmentEvent`.
- Enlaces a XML y CDR.
- Botones «Enviar», «Consultar» y «Retirar», según las banderas `can_*` que calcula el servidor (una sola función, como `void_send_blocked_reason`).
- La lista de comprobación comercial (§7).

### 9.4 Textos

- Nunca dicen «ANULADO» antes de `aceptada`.
- En curso se dice «Baja solicitada — esperando a SUNAT».
- Incierto se dice «Resultado incierto: se consulta, no se reenvía».

### 9.5 API

- `GET/POST admin/fiscal-annulments/`
- `POST admin/fiscal-annulments/preview/`
- `GET admin/fiscal-annulments/<pk>/`
- `POST …/<pk>/{attest,execute,check,withdraw}/`

Comando: `fiscal_annulments_tick --company <slug> [--dry-run]`. Consulta tickets, concilia los inciertos, avisa de plazos a 2 y 5 días y pasa a `requiere_intervencion` lo que venció. **No se instala en el cron sin el GO del propietario** (AGENTS.md §4 y §10).

---

## 10. Correo (#499)

- **NC aceptada:** #499 ya la copia (tipo 07 aceptado, al enviar o al conciliar). No hace falta nada nuevo.
- **RA aceptada (PR-8):** se amplía la bandeja `FiscalDocumentMailDelivery` con el tipo `void`, en una copia por documento dado de baja.
  - Asunto: «[Empresa] Factura F001-60 dada de baja por RA-AAAAMMDD-n aceptada por SUNAT».
  - Adjuntos: el XML de la RA y el CDR-Baja.
  - Igual que en #499: sólo producción, después de confirmar (`on_commit`), con un fallo del correo que no toca el estado fiscal y sin la dirección guardada en claro.
- **Estado 3 del RC aceptado:** lo mismo con el CDR del RC (PR-5 + PR-8).
- **La copia interna no es otorgamiento.** El envío al cliente (de la NC, o el aviso de la baja) es otro acto: una acción aparte de §7 que registra `record_grant(method=EMAIL)` en PR-4.

---

## 11. Pruebas

Las pruebas de backend corren sobre PostgreSQL con `FakeProvider`. **Ninguna llama a SUNAT.** Cada caso indica el resultado esperado.

| # | Caso del propietario | Expectativa |
|---|---|---|
| 1 | Factura aceptada, no otorgada atestiguada, día 3 | M7 → RA. Ejecutar → `lista_para_envio` → ticket → `pendiente_respuesta` → CDR aceptada → `aceptada`. `fiscal_states` dice `voided`. **Sin** movimientos de stock, reembolsos ni cambios en `Order.status`. |
| 1b | La misma factura, otorgada (POS) | M8 → NC 01. Aceptada, la factura sigue `accepted` y la NC cuenta en `settled_credit_notes`. |
| 1c | Factura con descuento global | M8 → D `nc_global_discount_pending`, sin gastar número |
| 2 | Boleta informada (RC aceptado) | Antes de PR-5/6: D `boleta_void_pending` o `boleta_note_pending`. Con PR-5: RC solo con línea 3, `ReferenceDate` = emisión; aceptado → `voided`. |
| 3 | Boleta pendiente de resumen | M14 → D `inform_first` |
| 4 | Factura pendiente (firmada, no enviada; o error de envío) | M6 → D `not_sent_yet`. Nunca una RA. |
| 5 | Documento rechazado | M5 → D `rejected_needs_nothing`, sin RA ni NC |
| 6 | Envío incierto | M4 → D `state_uncertain`. Ejecutar está prohibido. |
| 7 | Con una NC total aceptada | M8 → D `already_credited`. Con una NC parcial → M9. La RA se niega (`:294-303`). |
| 8 | Con una RA ya enviada (viva) | M2 devuelve la solicitud existente; una segunda clave → 409 o la misma. Una RA aceptada → M3. |
| 9 | Plazo vencido | Día 8 desde la emisión → M8 (NC). **H1:** CDR registrada el día 3 y emisión el día 0, consultado el día 8 → **no** RA, aunque `cdr_accepted_at + 7` lo permitiera. RA firmada el día 7 y enviada el día 8 → `requiere_intervencion` (`deadline_passed`). |
| 10 | Motivo incompatible | Intención `corregir_credito` → M11; `error_descripcion` → M10; ND como anulación → M1. **H2:** `POST credit-notes/` con `reason_code=03` → 400, **sin** gastar número. |
| 11 | Reintento duplicado | Misma `request_key`, dos peticiones a la vez (hilos) → una sola solicitud, una sola RA o NC y un solo número. Misma clave con otro documento → 409. Doble clic en «Ejecutar» → un solo ticket. |
| 12 | Error de SUNAT | Transporte (`SUBMISSION_ERROR`) → reintento del mismo artefacto. Rechazo 2957 o 2323 → `rechazada`, líneas `superseded`, y la solicitud nueva vuelve a decidir. |
| 13 | El proceso muere | `submitting_since` a medias: antes de 30 minutos, `FiscalVoidInProgress`; después, se retoma. Sin doble ticket. Ticket guardado y proceso muerto antes de consultar → el comando lo consulta. |
| 14 | SMTP caído | Solicitud `aceptada` igual; la fila de #499 queda con su error y el reintento no cambia el estado fiscal |
| 15 | Local ≠ SUNAT | Ver el detalle debajo de la tabla. |
| 16 | Multiempresa | Solicitud o documento de la empresa B pedido desde A → 404, igual que uno inexistente. Una RA nunca mezcla empresas (`fiscal_void_services.py:373-377`). La misma `request_key` en dos empresas son dos solicitudes. |
| 17 | Permisos insuficientes | Sin `sales.fiscal.issue` → 403 al crear. Ejecutar en producción sin `sales.fiscal.annul` → 403. Sucursal no visible → 404. Cuatro ojos activo y el mismo usuario → 403. |
| 18 | Ambiente | Documento BETA con consola en producción → negado (C3), y al revés. Pausa → `validacion_pendiente` `issuing_paused`. |
| 19 | Exhaustividad | Cada valor de `FiscalVoidStatus`, `FiscalDocumentStatus` y `FiscalSummaryStatus` tiene su estado de solicitud. Ninguna etiqueta dice «anulado» fuera de `aceptada`. |
| 20 | Auditoría | Cada transición deja `FiscalAnnulmentEvent` y `AdminAuditLog` con `company`. Los eventos no se pueden editar ni borrar. |
| 21 | Matriz pura | `decide()` con una tabla de unos 40 casos, uno o más por regla M0–M18 |
| 22 | Frontend | Jest: diálogo, vista previa, confirmación tecleada, sin botón cuando `can_*` es falso, 320 px sin desborde. Playwright: la solicitud en BETA con proveedor simulado. Nunca contra SUNAT (`pos-receipt-options` sigue sin usarse). |

**Caso 15, local ≠ SUNAT, detalle:**
- `getStatusCdr` devuelve 0003 sobre una factura «aceptada» local → la solicitud no se crea: D `sunat_says_voided`, con aviso «dado de baja fuera del sistema».
- Una CDR que no corresponde → `incierta` (`cdr_mismatch`), y nunca se aplica.

---

## 12. División en PR

Cada PR es una sola responsabilidad (AGENTS.md §5). Los de `backend/**` van agrupados para no multiplicar los 70 minutos de CI.

| PR | Contenido | Migración | Riesgo |
|---|---|---|---|
| **PR-0** | Este ADR (docs) | — | — |
| **PR-1** `fix/fiscal-annul-guards` | Ver el detalle debajo de la tabla. | No | Bajo, y cierra errores reales en producción |
| **PR-2** `feat/fiscal-annul-engine` | Ver el detalle debajo de la tabla. | Sí (≥ 0204) | Medio |
| **PR-3** `feat/fiscal-annul-ui` | Sección, lista, diálogo con vista previa y confirmación, detalle y enlace desde `FiscalDocumentPanel` | No | Bajo; sólo frontend, CI de 1 minuto |
| **PR-4** `feat/fiscal-grant-evidence` | `record_grant` automático en la impresión del POS, el correo al cliente y el portal (GRANT-EVIDENCE-01). Refuerza la puerta de A/B. | No (los campos existen) | Medio; toca POS y correo |
| **PR-5** `feat/fiscal-boleta-void-rc` | Ver el detalle debajo de la tabla. | Sí | Medio-alto. Ensayo BETA obligatorio antes de fusionar. |
| **PR-6** `feat/fiscal-boleta-notes` | NC-BOL y ND-BOL por RC: líneas de nota en el resumen (`BillingReference`), quitar el cierre de `fiscal_note_services.py`, M16 (§6.6). M17 queda bloqueada | No | Alto; ensayo BETA |
| **PR-7** `feat/fiscal-partial-credit-note` | NC parcial (07, 05, 04, 09) y NC sobre una factura con descuento global; 03 y 10 si el contador lo confirma; M9, M10 y M11 | No | Alto |
| **PR-8** `feat/fiscal-annul-mail` | Copia de la RA y del estado 3 aceptados por la bandeja de #499 | Sí (tipo) | Bajo; después de #499 |
| **PR-9** | Alertas de plazo y comando en el cron | — | **Necesita el GO del propietario** |

**PR-1, detalle:**
- H1: `void_deadline` = mín(emisión + 7, CDR + 7).
- H2: la NC sólo con 01, 02 y 06, negada antes de reservar.
- H4: el tope de suma de las NC.
- Sus pruebas.

**PR-2, detalle:**
- `FiscalAnnulmentRequest` y `FiscalAnnulmentEvent`.
- `decide()` puro y `collect_facts`.
- Las vistas `preview`, `create`, `attest`, `execute`, `check` y `withdraw`.
- La capacidad `sales.fiscal.annul`.
- El comando `fiscal_annulments_tick`.
- Las banderas `VOIDED_SALE_ACTIVE` y `sunat_says_voided` (lectura de 0003).
- **Sólo** A y C de factura. Las boletas devuelven D.

**PR-5, detalle:**
- Las restricciones de `condition_code`.
- `generate_void_summary`.
- Las extensiones de `fiscal_states`, `is_voided`, `receipt_coverage` y `pending`.
- Activar M15.

**Orden:** PR-1 → PR-2 → PR-3 → PR-4. PR-5 y PR-6 son independientes entre sí; PR-7 y PR-8 van después.

**Despliegue.** Cada uno necesita su propio GO por operación y SHA (AGENTS.md §10). Fusionar un PR no autoriza a desplegarlo.

---

## 13. Preguntas abiertas para el propietario y el contador

- **Q1. Plazo de la RA hasta el 31-12-2026 (V1).** ¿Se confirma contar desde la **emisión**, que es lo más estricto y lo que aplica el validador 2957, en lugar de desde la CDR?
- **Q2.** ¿Se confirma que la RS 000048-2026 rige el 01-01-2027 y que no hay otro aplazamiento (V2)?
- **Q3. Otorgamiento.** DECIDIDO (propietario, 2026-12-05): ver §6.3. Entregado es evidencia de que el papel llegó al cliente; descargar o imprimir en la tienda no lo es.
- **Q4.** Factura con una NC aceptada: ¿se mantiene la prohibición de darla de baja (V3)?
- **Q5.** ¿Cómo se revierte una **NC aceptada** y ya otorgada? Por ejemplo, si se emitió por error. ¿Con una ND motivo 02, con una factura nueva o con una revisión contable? Hoy la respuesta es D.
- **Q6. Boleta no informada.** ¿Se informa primero con estado 1 y se anula después con estado 3 en otro RC, o se acepta 1 + 3 en el mismo envío (V6)?
- **Q7. Producción.** DECIDIDO (propietario, 2026-12-05): capacidad explícita `sales.fiscal.annul`, configurable por empresa. Ningún rol la recibe automáticamente, tampoco Ventas. El MASTER la tiene, como toda capacidad.
- **Q8.** DECIDIDO en PR-2: en producción, `credit-notes/`, `void/` y `not-granted/` exigen también `sales.fiscal.annul`. En BETA no cambian (ver §8).
- **Q9. Error de RUC (motivo 02).** ¿La emisión de la factura corregida forma parte del flujo, o es un acto manual aparte?
- **Q10. NC parcial y descuento global.** ¿Qué criterio se usa para repartir el descuento entre las líneas de la nota? Desbloquea PR-7.
- **Q11.** Cuando una anulación se acepta y el pedido sigue vigente: ¿basta con la bandera `VOIDED_SALE_ACTIVE`, o se quiere un aviso a una persona concreta?
- **Q12.** Plazo para **emitir** una NC (V7): ¿hay alguno que el contador aplique además del envío en 3 días?
- **Q13.** ¿La NC debe enviarse al cliente por correo en automático (otorgamiento), o sólo a pedido?
- **Q14.** Libro de validaciones vigente (V8): ¿alguien puede bajar a mano la versión del 26.08.2026 para releer las hojas RA, RC y NC antes de PR-1?
- **Q15.** ¿Se agrupan en una sola RA las bajas del mismo día, o se mantiene una RA por solicitud (v1)?

# ADR — Revisión administrativa de un comprobante con código 1033 de SUNAT

Estado: **ACEPTADA con las decisiones del propietario P1–P4 (2026-12-03, §5). Implementada en rama**
(`feat/sunat-1033-review`, PR #483), sin fusionar ni desplegar, fuera de R18. Necesita su propio release: trae la
migración `0202_fiscal_administrative_review` y un cambio de `deploy/Caddyfile`.
Fecha: 2026-12-03. Parte de G5 (#467, `docs/despliegue-produccion.md` §6.1.3h, «Un 1033 genuino no tiene salida
todavía»).

## 1. Contexto

SUNAT responde 1033 («El comprobante fue registrado previamente con otros datos») cuando ya guarda **ese número
con otro contenido**: por ejemplo, un correlativo reusado tras una restauración o una migración. Desde G5:

- el comprobante queda en `submission_unknown` y nunca se vuelve a transmitir (`FiscalSubmissionUncertain`);
- la consulta del CDR devuelve `content_unverified` salvo que su `DocumentHash` sea el `DigestValue` de nuestra
  firma: no se aplica ningún veredicto sin esa prueba;
- la venta queda bloqueada («Emitir» reutiliza ese comprobante);
- el preflight de producción dice NO-GO («cola»).

Lo que faltaba es **dejar constancia** de que una persona lo revisó con el contador: qué miró en el portal de
SUNAT, qué concluyó y con qué evidencia. Hoy eso vive en conversaciones.

## 2. Reglas del propietario (no negociables)

1. Un 1033 **nunca** autoriza reenviar el documento, reutilizar el número ni marcarlo automáticamente como
   rechazado.
2. Es un procedimiento administrativo aparte, de revisión humana, con la evidencia del contador.
3. La revisión administrativa **no es** aceptación ni rechazo fiscal.
4. El preflight de producción sigue en NO-GO mientras quede la incertidumbre.
5. Una respuesta incierta nunca se trata como rechazo confirmado. Sin secretos en logs. Aislamiento entre empresas.
   Todo auditado.

## 3. Decisión

### 3.1 Qué se guarda

Una tabla nueva, `FiscalAdministrativeReview`, **una fila por revisión** de un comprobante. Varias por comprobante:

| Campo | Qué es |
|---|---|
| `company`, `document` | La empresa (explícita, comprobada contra el comprobante) y el comprobante. `PROTECT`. |
| `sequence` | 1, 2, 3… por comprobante, asignado bajo el bloqueo del comprobante. Único con `document`. |
| `outcome` | `other_document` «SUNAT tiene otro comprobante con este número» · `same_document` «SUNAT tiene este mismo comprobante» · `inconclusive` «No concluyente». |
| `accountant_name`, `accountant_registration` | El contador que lo verificó (texto libre; la matrícula es opcional). |
| `portal_result` | Qué se vio en el portal de SUNAT (consulta de validez), como texto. Obligatorio. |
| `notes` | Observaciones. Opcional. |
| `corrects` | La revisión anterior **del mismo comprobante** que esta corrige, si corrige una. |
| `document_status` | El estado del comprobante en ese momento, copiado: prueba que la revisión no lo movió. |
| `reviewed_by`, `reviewed_by_name`, `created_at` | Quién y cuándo. El nombre se copia: borrar el usuario no borra la autoría. |

Y `FiscalAdministrativeReviewEvidence`: los archivos adjuntos (opcionales, hasta 3 por revisión, 5 MB cada uno;
PDF, PNG, JPEG o WebP decididos por los **bytes**, no por el nombre ni por el tipo que manda el navegador). Viven en
el almacenamiento privado de las evidencias (`evidence_storage`: disco sin URL pública o bucket privado), con una
clave generada en el servidor (`companies/<empresa>/fiscal/<comprobante>/review/<uuid>.<ext>`). La fila guarda la
clave, el tipo, el tamaño y el SHA-256. No se guarda el nombre original del archivo (lo controla quien sube y puede
llevar datos personales). Se descargan sólo por la API, como adjunto, sin caché.

**Append-only, en dos capas.** En el ORM: `save` se niega a modificar, `delete` se niega a borrar, y el `QuerySet`
por defecto se niega a `update()`, `delete()` y `bulk_create()` (también con `update_conflicts` o
`ignore_conflicts`). En PostgreSQL: un trigger de 0202 (`store_fiscal_review_append_only`) rechaza todo UPDATE y
DELETE de las dos tablas, aunque llegue por `_base_manager`, `_raw_delete` o SQL crudo, con una sola excepción: el
`SET_NULL` de Django cuando se borra el usuario revisor (sólo `reviewed_by_id` pasa a NULL; `reviewed_by_name`
conserva la autoría). Corregir es registrar otra revisión con `corrects`.

### 3.2 Quién

Sólo el **MASTER** de la plataforma (`tenancy.is_platform_admin`). No se crea una capacidad: no hay nada que
conceder a un rol, ni siquiera por error. Además, confirmación escrita: el cuerpo trae `confirm` igual al
identificador del comprobante (p. ej. `F001-123`).

Ver (decisión P3): el **historial completo** (contador y matrícula, notas, lo verificado en el portal, evidencias,
referencias, correcciones y quién registró cada revisión) es **sólo del MASTER**. Quien tiene `sales.fiscal.view`
en la sucursal recibe **sólo un resumen** del incidente: «1033 — revisión administrativa registrada el
dd/mm/aaaa: <resultado>» o «1033 — sin revisión administrativa», sin datos del contador ni adjuntos. Lo decide el
**endpoint** (`GET …/administrative-reviews/` sólo añade `reviews` y `outcomes` para el MASTER), no la pantalla.
Descargar una evidencia: sólo el MASTER (cualquier otro, 403 auditado).

Futuro (no implementado): una capacidad de **concesión explícita**, por empresa, para que el MASTER designe a quien
pueda ver el historial completo (p. ej. el contador interno), con el patrón de `MASTER_GRANT_ONLY_CODES`.

Un comprobante de otra empresa (o de una sucursal que quien llama no ve) responde 404, como si no existiera.

### 3.3 Cuándo se admite

Sólo si algún envío del comprobante recibió 1033 (`registered_with_other_data`) **y** el comprobante no tiene
veredicto (`accepted`, `accepted_observed`, `rejected`). Con veredicto ya no hay incertidumbre que revisar: 409.

### 3.4 Qué NO hace (el efecto)

- No cambia `FiscalDocument.status` ni ningún otro campo del comprobante.
- No envía, no reenvía, no consulta a SUNAT.
- No libera el número: el correlativo de la serie no se toca y «Emitir» sigue devolviendo el mismo comprobante.
- No cambia lo que hace la consulta del CDR: sigue respondiendo `content_unverified` sin la prueba del hash.
- No es leída por ninguna regla de emisión, envío, nota, baja ni preflight para **decidir** nada. Sólo se muestra.

### 3.5 Preflight

`fiscal_preflight._queue` añade una línea por los comprobantes con 1033 sin veredicto: NO-GO en producción (AVISO en
BETA), cada uno con «revisado administrativamente el dd/mm/aaaa: <resultado>» o «sin revisión administrativa». La
revisión es **informativa**: con o sin ella la línea sigue en NO-GO.

### 3.6 Auditoría

`AdminAuditLog`, **sin empresa en la fila** y con `company_id` en los metadatos (revisión independiente I1, por
P3). Las filas con empresa las lee cualquier miembro con `memberships.view` en `/api/admin/audit-logs/`, y éstas
nombran al revisor, el número de revisión y las huellas de las evidencias; sin empresa, esa vista sólo las muestra a
los administradores de la plataforma. Es una excepción deliberada a «auditar con empresa» (AGENTS.md §3): la empresa
no se pierde, va en los metadatos.

- `fiscal_1033_review_recorded`: identificador, número de revisión, resultado, `corrects`, cantidad y SHA-256 de
  las evidencias. Sin el texto libre (puede llevar datos personales; vive en la fila).
- `fiscal_1033_review_refused`: el motivo (`not_master`, `confirmation_mismatch`, `not_registered_elsewhere`,
  `has_verdict`, `invalid`, `evidence_not_master`, `storage_unavailable`) y los campos con error. Nunca los valores
  enviados.
- `fiscal_1033_review_evidence_downloaded`: qué evidencia y de qué revisión.
- `fiscal_1033_review_evidence_integrity_failed`: el archivo guardado ya no tiene el SHA-256 registrado, o ya no está
  en el almacenamiento (`missing: true`, `found_sha256: null`) (§3.8); no se entrega (409).
- `fiscal_1033_review_evidence_storage_unavailable`: el almacenamiento no respondió y el archivo sigue ahí (503).

### 3.7 Interfaz

En el panel del comprobante, cuando hay un 1033: para el MASTER, el historial y «Registrar revisión administrativa
(1033)»; para los demás, sólo la línea de resumen. Siempre con el texto «La revisión administrativa no es una aceptación ni un rechazo ante
SUNAT. No cambia el estado del comprobante, no lo reenvía y no libera su número.» El botón de guardar queda
deshabilitado hasta escribir el identificador exacto.

### 3.8 Conservación e integridad de las evidencias (decisión P4)

- **Sin borrado.** No hay ruta, comando ni tarea que borre una revisión o una evidencia; el modelo y su `QuerySet` se
  niegan, y la reversa de 0202 se niega mientras exista una revisión. Este PR no trae ninguna operación destructiva.
- **Integridad.** El SHA-256 de cada archivo se guarda al subirlo y se **vuelve a calcular en cada descarga**: si no
  coincide, o el archivo ya no está, no se entrega (409) y queda `fiscal_1033_review_evidence_integrity_failed`. Toda
  descarga se audita.
- **Copias protegidas.** El almacenamiento privado de evidencias entra en los respaldos del servidor como el resto
  de las evidencias; el SHA-256 de la fila permite comprobar una restauración.
- **Plazo (política futura, a validar por el contador y por el responsable de protección de datos).** Se conserva
  **al menos 5 años o el plazo de prescripción tributaria aplicable, el que sea mayor**, y nunca mientras: el
  incidente siga sin resolver, haya un procedimiento administrativo o tributario pendiente, exista un requerimiento
  de SUNAT, o haya una controversia o retención legal. Cálculo de referencia, **NO VERIFICADO** contra el texto
  vigente (redactado sin conexión, de memoria del TUO del Código Tributario, D.S. 133-2013-EF):
  - art. 43: la acción de la Administración para determinar la obligación prescribe a los **4 años**; a los **6**
    para quien no presentó la declaración; a los **10** cuando el agente de retención o percepción no pagó lo
    retenido o percibido;
  - art. 44: el plazo se cuenta desde el **1 de enero del año siguiente** al vencimiento de la declaración anual
    (tributos de liquidación anual, como la renta) o al de la obligación (los demás, como el IGV mensual);
  - art. 87, num. 7: los libros, registros y documentos que sustentan las operaciones se conservan mientras el
    tributo no esté prescrito; las interrupciones y suspensiones (arts. 45 y 46) lo alargan.
  Para un comprobante de venta (factura o boleta, IGV y renta) eso supone, como mínimo, unos 5–6 años desde su
  emisión y hasta 10 o más en los casos extremos. Hasta que el contador lo valide, **no se borra nada**. Una política
  de eliminación segura (quién la aprueba, cómo se comprueba que no hay bloqueo, cómo se destruye la copia del
  respaldo y qué queda registrado) es un trabajo aparte, con su ADR.

## 4. Alternativas descartadas

- **Un estado nuevo del comprobante** («revisado: no corresponde»): mezclaría una decisión humana con el estado
  fiscal, y cualquier regla que lea el estado (emisión, preflight, contabilidad) pasaría a tratarlo como resuelto.
- **Una bandera en `FiscalDocument`**: no guarda quién, cuándo ni con qué evidencia, y se sobrescribe.
- **Sustituir el comprobante** (anular la venta fiscal y emitir otro con número nuevo): descartado por P1 (§5).

## 5. Decisiones del propietario (2026-12-03)

**P1 — Ningún comprobante nuevo automático para una venta con 1033.** No se implementa la emisión de un sustituto.
Queda descrito, para el futuro, un **procedimiento excepcional de regularización** que sólo podrá existir si:
- el contador documenta **qué comprobante tiene registrado SUNAT** con ese número y si corresponde a la venta
  original o a otra operación;
- hay evidencia **suficiente y verificable**;
- el contador aprueba el **procedimiento tributario** a seguir;
- el MASTER lo **autoriza expresamente**;
- nunca se reutiliza el número afectado;
- nunca se modifica ni se borra el XML histórico;
- un 1033 nunca se lee como rechazo automático;
- nunca hay dos comprobantes para la misma operación sin resolver antes su tratamiento tributario.
Si el contador concluye que corresponde emitir otro comprobante: **ADR aparte, implementación aparte y pruebas** que
demuestren que no hay doble contabilización, doble cobro, doble movimiento de stock ni doble comprobante.

**P2 — Ninguna revisión administrativa quita el NO-GO por sí sola.** El estado fiscal y el administrativo están
separados. Si más adelante aparece una constancia válida, sólo el mecanismo de **reconciliación** que verifica sin
ambigüedad la correspondencia (el `DocumentHash` del CDR igual al `DigestValue` de nuestra firma) resuelve el
comprobante; una consulta no concluyente mantiene la incertidumbre. No existe ni existirá un botón del MASTER que
fuerce un GO. Lo fijan las pruebas `NoReviewLiftsTheNoGoTest` (todos los resultados y correcciones siguen en NO-GO;
el nivel no lee las revisiones; ningún módulo fuera de los permitidos lee una revisión).

**P3 — Visibilidad.** Ver §3.2: historial completo sólo del MASTER; resumen para `sales.fiscal.view`; sin acceso
entre empresas; aplicado en el backend. Capacidad futura de concesión explícita por empresa.

**P4 — Conservación.** Ver §3.8.

## 6. Despliegue y vuelta atrás

- Migración `0202_fiscal_administrative_review` (depende de `0201_fiscal_credential`; una sola hoja). Aditiva: dos
  tablas nuevas, su trigger append-only (sólo PostgreSQL) y ningún dato. La reversa borra los triggers y su función.
- **Sólo código**: la versión anterior ignora las tablas. Las revisiones quedan guardadas.
- **También el esquema** (`migrate store 0201_fiscal_credential`): se niega mientras exista alguna revisión (se
  perderían). Antes, como todo nodo de la cadena, pasa las guardas de tickets de cotización (última), de tickets de
  recepción (penúltima), de credenciales SUNAT de 0201 y de CDR descartados de 0200, para que una reversa más
  profunda nunca se quede a medias.
- En producción, `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
- Necesita el almacenamiento de evidencias configurado (el mismo de las fotos de servicio). Sin adjuntos no lo usa.
- **Toca `deploy/Caddyfile`**: la ruta de registro tiene su propio tope de 16 MiB (`request_limits`, tier
  `fiscal_review`: 3 × 5 MB + 1 MiB de multipart). Sin él, Caddy y Django cortarían en 1 MiB cualquier revisión con
  una evidencia. El release **recrea** el contenedor de Caddy y comprueba que el archivo en uso tiene
  `@limit_fiscal_review` (`docs/despliegue-produccion.md`, «Release con cambio de `deploy/Caddyfile`»): un simple
  `reload` lee el inodo viejo del bind mount de un solo archivo (trampa de R4.5).

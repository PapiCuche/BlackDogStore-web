# ADR — Revisión administrativa de un comprobante con código 1033 de SUNAT

Estado: **PROPUESTA IMPLEMENTADA EN RAMA** (`feat/sunat-1033-review`), fuera de R18. Necesita su propio release:
trae la migración `0202_fiscal_administrative_review`.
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

**Append-only.** `save` se niega a modificar, `delete` se niega a borrar, y el `QuerySet` por defecto se niega a
`update()` y `delete()` en bloque. Corregir es registrar otra revisión con `corrects`.

### 3.2 Quién

Sólo el **MASTER** de la plataforma (`tenancy.is_platform_admin`). No se crea una capacidad: no hay nada que
conceder a un rol, ni siquiera por error. Además, confirmación escrita: el cuerpo trae `confirm` igual al
identificador del comprobante (p. ej. `F001-123`).

Ver el historial: quien puede ver el comprobante (`sales.fiscal.view` en su sucursal), porque explica por qué la
venta sigue bloqueada. Descargar una evidencia: sólo el MASTER.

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

`AdminAuditLog` con la empresa del comprobante:

- `fiscal_1033_review_recorded`: identificador, número de revisión, resultado, `corrects`, cantidad y SHA-256 de
  las evidencias. Sin el texto libre (puede llevar datos personales; vive en la fila).
- `fiscal_1033_review_refused`: el motivo (`not_master`, `confirmation_mismatch`, `not_registered_elsewhere`,
  `has_verdict`, `invalid`) y los campos con error. Nunca los valores enviados.
- `fiscal_1033_review_evidence_downloaded`: qué evidencia y de qué revisión.

### 3.7 Interfaz

En el panel del comprobante, cuando hay un 1033: el historial de revisiones y, sólo para el MASTER, «Registrar
revisión administrativa (1033)», con el texto «La revisión administrativa no es una aceptación ni un rechazo ante
SUNAT. No cambia el estado del comprobante, no lo reenvía y no libera su número.» El botón de guardar queda
deshabilitado hasta escribir el identificador exacto.

## 4. Alternativas descartadas

- **Un estado nuevo del comprobante** («revisado: no corresponde»): mezclaría una decisión humana con el estado
  fiscal, y cualquier regla que lea el estado (emisión, preflight, contabilidad) pasaría a tratarlo como resuelto.
- **Una bandera en `FiscalDocument`**: no guarda quién, cuándo ni con qué evidencia, y se sobrescribe.
- **Sustituir el comprobante** (anular la venta fiscal y emitir otro con número nuevo): ver §5.

## 5. Preguntas abiertas para el propietario (BLOCKED)

1. **Comprobante sustituto.** ¿Una revisión con resultado «SUNAT tiene otro comprobante con este número» permite
   emitir para la misma venta un comprobante **nuevo con número nuevo**? Hoy no: no se implementa. Si se decide que
   sí, hace falta saber qué pasa con el número viejo ante SUNAT (lo tiene otro contenido; ¿lo declara el contador?),
   cómo se enlaza el sustituto con el original, qué dice el papel del cliente y quién lo autoriza (¿el MASTER con
   otra confirmación?). Es otro ADR y otro PR.
2. **Salir del NO-GO.** Hoy el preflight de producción sigue en NO-GO con el comprobante revisado. ¿Debe existir
   alguna salida (p. ej. una revisión «SUNAT tiene este mismo comprobante» con su CDR descargado del portal y
   cargado como evidencia)? Implicaría leer y validar ese CDR, no sólo guardarlo.
3. **Quién puede ver el historial.** Hoy cualquiera con `sales.fiscal.view` en la sucursal ve el nombre y la
   matrícula del contador y el texto. ¿Debe ser sólo el MASTER?
4. **Retención de las evidencias.** No se borran nunca desde la API. ¿Plazo de conservación?

## 6. Despliegue y vuelta atrás

- Migración `0202_fiscal_administrative_review` (depende de `0201_fiscal_credential`; una sola hoja). Aditiva: dos
  tablas nuevas, ningún dato.
- **Sólo código**: la versión anterior ignora las tablas. Las revisiones quedan guardadas.
- **También el esquema** (`migrate store 0201_fiscal_credential`): se niega mientras exista alguna revisión (se
  perderían). Antes, como todo nodo de la cadena, pasa las guardas de tickets de cotización (última), de tickets de
  recepción (penúltima), de credenciales SUNAT de 0201 y de CDR descartados de 0200, para que una reversa más
  profunda nunca se quede a medias.
- En producción, `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.
- Necesita el almacenamiento de evidencias configurado (el mismo de las fotos de servicio). Sin adjuntos no lo usa.
- **Toca `deploy/Caddyfile`**: la ruta de registro tiene su propio tope de 16 MiB (`request_limits`, tier
  `fiscal_review`: 3 × 5 MB + 1 MiB de multipart). Sin él, Caddy y Django cortarían en 1 MiB cualquier revisión con
  una evidencia. El release tiene que recargar Caddy con el archivo nuevo (ojo con el bind mount, como en R4.5).

# Política de conservación de las fotos de parte de pago

Estado: **IMPLEMENTADO en la rama `feat/trade-in-photo-retention` (PR #524), SIN FUSIONAR NI DESPLEGAR.** Decisiones
del propietario del 2026-12-07 incorporadas (§6). La purga automática (cron) **no se instala ni se propone aquí**: su
release, su ensayo y su propio GO vienen después.

> **Aviso.** Este texto es una **propuesta operativa** que aplica las reglas decididas por el propietario. **No tiene
> revisión legal.** Antes de presentarlo como política al cliente, o de fijar plazos frente a terceros, debe revisarlo
> un abogado. En particular, la ley peruana de protección de datos personales (Ley 29733 y su reglamento) y cualquier
> obligación contable, tributaria o contractual pueden exigir plazos distintos. Un plazo legal o contractual más largo
> siempre prevalece sobre el interno (regla 4).

## 1. Qué se conserva

Las **fotos de estado** que el personal toma de un equipo usado durante una evaluación de parte de pago (frente,
posterior, bordes, pantalla encendida y evidencia de daño). Son **privadas**: el servidor las vuelve a codificar sin
EXIF ni GPS, las guarda en el almacén privado de evidencias y sólo las sirve al personal que puede ver la evaluación.
Nunca salen en el papel del cliente ni en la página pública. Las fotos que pueden mostrar el IMEI o la serie siguen
bloqueadas hasta la decisión D6.

## 2. Las reglas (decididas por el propietario)

1. **Evaluación anulada SIN cotización aprobada:** sus fotos se conservan **90 días** desde la anulación
   (`cancelled_at`). Después pueden purgarse.
2. **Evaluación CON aprobación:** queda **excluida de la purga automática, para siempre**. El criterio es
   conservador: basta un solo rastro de aprobación.
   - la propia evaluación fue aprobada alguna vez (`approved_at`, `approved_by` o `approval_kind` con valor), o
   - cualquiera de sus cotizaciones fue aprobada alguna vez: tiene un campo de aprobación con valor (`approved_at`,
     `approved_by` o `approval_kind`, incluido «No necesitaba aprobación»), o está en un estado que sólo existe
     después de una aprobación (aprobada, emitida, aceptada, rechazada por el cliente o vencida). Una cotización
     reemplazada o anulada después de aprobarse conserva sus campos de aprobación y también cuenta.

   Así, la foto congelada en una cotización aprobada nunca apunta a un archivo purgado.
3. **Equipo recibido, disputa, obligación legal o retención administrativa:** se conserva la evidencia mediante una
   **retención de evidencia** sobre la evaluación (§4), de uno de cuatro tipos: *Equipo recibido*, *Caso en disputa*,
   *Obligación legal o contractual* o *Retención administrativa*. Mientras está puesta, **ninguna** foto de esa
   evaluación se purga —sea cual sea el plazo: una retención por disputa u obligación legal prevalece sobre cualquier
   plazo de purga—, tampoco las fotos ya retiradas cuyo borrado falló, y el personal **no puede retirar** fotos de ella
   (el retiro borraría el archivo en el acto: responde 409 `evidence_held`). Al liberarla, las fotos vuelven a seguir
   las reglas 1 y 2.
4. **Equipo recibido por una venta concluida:** una evaluación de parte de pago (`trade_towards`) cuya cotización de
   venta se **convirtió en venta** (estado «Convertida en venta» o con su pedido) queda excluida de la purga sin
   necesidad de retención. Es el único vínculo real que existe hoy entre una evaluación y una venta (ver §4,
   «Recepción física»).
5. **Un plazo legal o contractual más largo prevalece** sobre el interno. La purga usa 90 días por omisión y **rechaza
   cualquier valor menor** (`--days 30` termina con error y no hace nada). Un valor mayor se admite
   (`--days 365`).

Una cotización que sólo estuvo pendiente de aprobación y fue rechazada internamente, reemplazada o anulada sin haberse
aprobado **no** cuenta como aprobación: si la evaluación se anula, sus fotos se purgan a los 90 días.

## 3. Qué hace la purga y qué no hace nunca

`python manage.py purge_trade_in_photos [--days N] [--apply]`

**Hace:**
- Por omisión es una **simulación**: dice cuántas fotos purgaría y no toca nada. Sólo con `--apply` purga.
- Borra del almacén privado el **archivo** de cada foto que cumple la regla 1, y vuelve a intentar el borrado de las
  fotos ya retiradas por el personal cuyo archivo quedó porque el borrado falló.
- Deja la **fila** de cada foto con su **hash** (lo que se valorizó) y anota cuándo se purgó (`purged_at`).
- Registra una línea de auditoría por foto (`trade_in_photo_purged`, con la empresa, sin la clave de almacenamiento).
- Es idempotente: una segunda pasada no purga nada nuevo. Si un borrado falla, la fila no se marca y la pasada
  siguiente lo reintenta.
- **Una sola pasada a la vez**: toma un candado de PostgreSQL. Una segunda pasada simultánea no hace nada, escribe
  «ocupado» y sale con el **código 75**.
- Antes de borrar cada foto vuelve a comprobarla con la fila de su evaluación bloqueada: si se puso una retención
  mientras corría la pasada, la retención gana.

**Nunca:**
- purga con menos de 90 días desde la anulación;
- toca una evaluación que tuvo cualquier aprobación (regla 2), aunque se anulara después;
- toca una evaluación con retención de evidencia, de cualquier tipo (regla 3);
- toca una evaluación cuya cotización de venta se convirtió en venta (regla 4);
- toca una evaluación viva (borrador, calculada, aprobada o cotizada) salvo para reintentar el borrado de una foto ya
  retirada, y nunca si la evaluación tuvo aprobación o está retenida;
- borra filas, hashes, evaluaciones, cotizaciones ni auditoría;
- compra, recibe, paga ni mueve stock.

### Simulación antes de aplicar

```bash
python manage.py purge_trade_in_photos                 # simulación con 90 días
python manage.py purge_trade_in_photos --days 365      # simulación con un plazo mayor
python manage.py purge_trade_in_photos --days 90 --apply
```

La salida es una línea `TRADE_IN_PHOTOS_PURGE <n> foto(s) …`. Códigos de salida: 0 bien, 1 rechazado (por ejemplo,
`--days` menor que 90), 75 ocupado.

## 4. Retención de evidencia

Campos nuevos en la evaluación (migración `0213_trade_in_evidence_hold`): `evidence_hold`, `evidence_hold_kind`,
`evidence_hold_reason`, `evidence_hold_by`, `evidence_hold_at` y, para la liberación, `evidence_hold_release_reason`,
`evidence_hold_released_by` y `evidence_hold_released_at`. La base de datos exige que una retención tenga tipo, motivo y
fecha. Es lo único que se puede escribir en una evaluación cotizada o anulada: no cambia la valorización.

### Quién puede (decisión del propietario, 2026-12-07)

Sólo el **MASTER** de la plataforma o una persona a la que se le concedió **expresamente** el permiso
**«Retener evidencia de parte de pago»** (`sales.tradein.evidence_hold`). Ventas y técnicos, nunca.

- Es una **concesión explícita**, como «Anular o ajustar comprobantes electrónicos» (`sales.fiscal.annul`): no está en
  ningún rol predeterminado —ni Administrador, ni Ventas, ni Servicio Técnico, ni Supervisor Técnico— ni en los roles
  antiguos. El MASTER lo tiene siempre.
- **Cómo concederlo:** el MASTER (o quien ya lo tenga) crea o edita un rol en **Roles** con ese permiso y se lo asigna
  a la persona por su nombre en **Personal**. Nadie concede lo que no tiene, así que al principio sólo el MASTER puede.
- Quien lo tenga puede poner y liberar cualquier retención de su empresa en las sucursales que alcanza, en la pantalla
  y en el comando por igual; lo de otra empresa o de otra sucursal responde como si no existiera. El MASTER alcanza
  todas las sucursales de la empresa, también las desactivadas, para que una retención puesta allí siga pudiendo
  liberarse.

### Pantalla «Retención de evidencia»

Panel › Ventas › Parte de pago › **Retención de evidencia** (`/admin/trade-in/evidence`). Sólo la abre quien tiene el
permiso: no hay vista de sólo lectura, porque los motivos son el registro de un caso. Los tres pasos piden el mismo
permiso en el servidor (`/api/admin/trade-in/evidence-holds/`):

- **Lista** de retenciones vigentes, liberadas o todas: evaluación, equipo, sucursal, tipo, motivo, quién y cuándo la
  puso, y quién, cuándo y por qué la liberó; también cuántas fotos siguen guardadas.
- **Retener:** número de evaluación (`EVA-000123` o `123`: siempre el número que muestra el panel, nunca un id
  interno), tipo y motivo.
- **Liberar:** pide un motivo y lo confirma.

El motivo es obligatorio (hasta 300 caracteres) y describe el caso, no a la persona: **no puede llevar un IMEI, una
serie, un correo ni un teléfono**. Primero se rechazan los identificadores (con la misma regla que las demás notas de
parte de pago) y después lo que tiene forma de teléfono: un celular peruano (9 y ocho dígitos más, con o sin 51 o
+51), cualquier número escrito con «+», o un fijo tras un código de área entre paréntesis («(01) 234-5678»). Fechas,
horas, números de evaluación y referencias de una carta notarial o una hoja de reclamación («2026-001234») sí se
admiten. El rechazo del servidor se muestra junto al campo.

Cada cambio queda en la auditoría con la empresa de la evaluación (`trade_in_evidence_hold_set` y
`trade_in_evidence_hold_released`): quién, cuándo, el estado, el tipo, que hubo motivo y su largo, **nunca el
texto**, que vive sólo en la evaluación. Al liberar, la última retención sigue legible junto a su liberación; una
retención nueva reemplaza la anterior y vacía la liberación; el historial completo está en la auditoría.

### Comando del operador

Hace lo mismo que la pantalla, con el mismo permiso (el usuario que firma debe tenerlo, o ser el MASTER). Simulación por
omisión:

```bash
python manage.py hold_trade_in_evidence --assessment <id> --actor <id> --kind dispute --reason "Reclamo del cliente"
python manage.py hold_trade_in_evidence --assessment <id> --actor <id> --kind dispute --reason "Reclamo del cliente" --apply
python manage.py hold_trade_in_evidence --assessment <id> --actor <id> --release --reason "Reclamo cerrado" --apply
```

Tipos: `reception`, `dispute`, `legal`, `administrative`.

### Recepción física del equipo

Verificado en el código (2026-12-07): **no existe** un modelo de recepción de equipos de parte de pago
(TRADE-IN-01B sigue bloqueado) y ninguna unidad de stock, pedido ni venta apunta a una evaluación. Los únicos vínculos
reales son la cotización de venta a la que se aplica la evaluación (`target_sales_quote`) y su conversión en venta
(`status = converted`, `converted_order`). Por eso:

- una evaluación cuya cotización de venta se convirtió en venta queda **excluida de la purga** (regla 4);
- un equipo recibido por cualquier otro camino se protege con una retención de tipo **«Equipo recibido»**;
- cuando exista la recepción, ese corte **debe poner la retención** al recibir el equipo, o la purga debe leer su
  vínculo, con su prueba: una evaluación con equipo recibido nunca se purga.

## 5. Purga programada

No se instala ni se propone en este cambio (decisión del propietario, 2026-12-07). Su línea de cron, su ensayo y su
GO van con una release posterior. Hasta entonces la purga sólo corre a mano, en simulación por omisión.

**Vuelta atrás.** Si se vuelve sólo el código a la versión anterior (R20), su purga **no respeta** ni el mínimo de 90
días ni las aprobaciones ni la retención: con esa versión no debe programarse la purga. Las columnas nuevas de 0213
tienen valor por omisión en la base de datos (o admiten nulo), así que R20 sigue creando evaluaciones sobre el esquema
nuevo. La migración 0213 se niega a deshacerse mientras haya una retención activa.

## 6. Decisiones

Cerradas por el propietario (2026-12-07):

- **Quién retiene y libera:** sólo el MASTER o quien reciba expresamente `sales.tradein.evidence_hold`; ventas y
  técnicos nunca (§4).
- **Prevalencia:** una retención por disputa u obligación legal prevalece sobre cualquier plazo de purga.
- **Pantalla:** existe, para listar, retener y liberar (§4).
- **Bloqueos de la purga:** cotización aprobada alguna vez, recepción física del equipo, disputa, obligación legal y
  retención administrativa.
- **Plazo:** 90 días mínimo para las anuladas sin cotización aprobada; un plazo legal mayor prevalece.
- **Cron:** fuera de este cambio.

Siguen abiertas:

- **Fotos retiradas de una evaluación aprobada.** Por la regla 2, si el borrado de una foto retirada falló y la
  evaluación se aprobó después, su archivo se conserva para siempre. Es el criterio conservador; puede revisarse.
- **Revisión legal** del texto y de los plazos (§ aviso inicial).

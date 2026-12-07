# Política de conservación de las fotos de parte de pago

Estado: **IMPLEMENTADO en la rama `feat/trade-in-photo-retention`, SIN DESPLEGAR.** La línea del programador
(cron) **no está instalada** y necesita su propio GO.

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

## 2. Las cuatro reglas (decididas por el propietario)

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
3. **Equipo recibido o caso en disputa:** se conserva la evidencia mediante una **retención de evidencia** sobre la
   evaluación (§4). Mientras está puesta, **ninguna** foto de esa evaluación se purga, tampoco las fotos ya retiradas
   cuyo borrado falló, y el personal **no puede retirar** fotos de ella (el retiro borraría el archivo en el acto:
   responde 409 `evidence_held`). Al liberarla, las fotos vuelven a seguir las reglas 1 y 2.
4. **Un plazo legal o contractual más largo prevalece** sobre el interno. La purga usa 90 días por omisión y **rechaza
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
- toca una evaluación con retención de evidencia (regla 3);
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

## 4. Retención de evidencia (equipo recibido o disputa)

Campos nuevos en la evaluación (migración `0213_trade_in_evidence_hold`): `evidence_hold`, `evidence_hold_reason`,
`evidence_hold_by`, `evidence_hold_at` y, para la liberación, `evidence_hold_release_reason`,
`evidence_hold_released_by` y `evidence_hold_released_at`. La base de datos exige que una retención tenga motivo y
fecha. Es lo único que se puede escribir en una evaluación cotizada o anulada: no cambia la valorización.

Hasta que exista una pantalla, la pone o la libera un **MASTER activo de la plataforma** con un comando:

```bash
# Simulación (por omisión): comprueba el usuario, el motivo y el estado; no escribe nada.
python manage.py hold_trade_in_evidence --assessment <id> --actor <id del MASTER> --reason "Reclamo del cliente"

# Poner la retención
python manage.py hold_trade_in_evidence --assessment <id> --actor <id del MASTER> --reason "Reclamo del cliente" --apply

# Liberarla
python manage.py hold_trade_in_evidence --assessment <id> --actor <id del MASTER> --reason "Reclamo cerrado" --release --apply
```

- El motivo es obligatorio (hasta 300 caracteres) y describe el caso, no a la persona: **no puede llevar un IMEI,
  una serie, un correo ni un teléfono** (nueve o más dígitos seguidos o separados por espacios, puntos o guiones). Una
  fecha (2026-12-07) o un número de evaluación (EVA-000123) sí se admiten.
- Una evaluación que no existe, un usuario que no es MASTER activo, una retención ya puesta o una liberación sin
  retención se rechazan sin escribir nada.
- Cada cambio queda en la auditoría con la empresa de la evaluación: `trade_in_evidence_hold_set` y
  `trade_in_evidence_hold_released`, con quién, cuándo, el estado y que hubo motivo (y su largo), **nunca el texto**:
  el texto vive sólo en la evaluación, como en las demás auditorías de parte de pago.
- Al liberar, la última retención sigue legible (quién, cuándo y por qué) junto a quién la liberó, cuándo y por qué.
  Una retención nueva reemplaza la anterior y vacía la liberación; el historial completo de quién y cuándo está en la
  auditoría.

**Recepción del equipo (pendiente).** Hoy no existe la recepción de equipos de parte de pago (su diseño está
bloqueado). Cuando se implemente, **la recepción debe poner la retención** al recibir un equipo, o la purga debe
excluir de forma explícita las evaluaciones con equipo recibido. Ese corte debe traer su prueba: una evaluación con
equipo recibido nunca se purga.

## 5. Línea del programador propuesta (NO instalada)

Necesita el GO exacto del propietario: **«GO alta programador purga fotos prod-02»**. Sin ese GO no se instala.

Propuesta: una pasada cada noche a las **02:15 hora de Lima**, fuera de las franjas 03:10–03:59 y 23:25–23:45, con
`flock` además del candado propio y con `--days 90 --apply`:

```cron
15 2 * * * cd $REPO && mkdir -p backups && [ ! -f backups/PURGE_TRADE_IN_PHOTOS_OFF ] && { flock -n -E 75 /tmp/bds-purge-trade-in-photos.lock $C exec -T backend timeout -k 15 900 python manage.py purge_trade_in_photos --days 90 --apply; echo "== purge_trade_in_photos $(date -Iseconds) rc=$?"; } >> backups/purge_trade_in_photos.log 2>&1
```

`$REPO` y `$C` son las variables de `deploy/crontab.example`. Crear `backups/PURGE_TRADE_IN_PHOTOS_OFF` detiene la
línea sin tocar el crontab. Un `rc=75` es otra pasada en curso, no un fallo. Antes del alta: una simulación en
producción y anotar su número.

**Vuelta atrás.** Si se vuelve a una versión anterior a esta (sólo código), su purga **no respeta** ni el mínimo de 90
días ni las aprobaciones ni la retención: con esa versión la línea del programador no debe estar instalada. La
migración 0213 se niega a deshacerse mientras haya una retención activa.

## 6. Decisiones abiertas del propietario

- **Quién puede poner o liberar una retención.** Hoy sólo un MASTER de la plataforma, por comando. ¿Debe poder
  hacerlo también una persona de la empresa (por ejemplo, con un permiso nuevo) y quién libera una retención puesta
  por otra persona?
- **Pantalla.** ¿La retención necesita una pantalla en el panel (ver, poner y liberar, con su motivo), o basta el
  comando mientras haya pocos casos?
- **Fotos retiradas de una evaluación aprobada.** Por la regla 2, si el borrado de una foto retirada falló y la
  evaluación se aprobó después, su archivo se conserva para siempre. Es el criterio conservador; puede revisarse.
- **Revisión legal** del texto y de los plazos (§ aviso inicial).

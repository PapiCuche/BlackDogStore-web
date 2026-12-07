# Runbook — Resumen Diario de Boletas (`fiscal_daily_summary`)

Las boletas (03, serie B…) se firman al vender y **sólo llegan a SUNAT dentro de un Resumen Diario (RC)**.
Plazo: hasta el 7.º día calendario siguiente a la emisión (RS 097-2012, art. 21.1). Lo normal es la **pasada
programada** de cada noche (§7); este comando es el camino manual del operador; usa las mismas funciones y deja las mismas entradas de bitácora que la API
(`/api/admin/fiscal-summaries/`), a nombre de `--actor`.

Escribir en producción sigue las reglas de `AGENTS.md` §10: GO del propietario para esa operación, candado
`prod_lock.sh` y constancia en `02_ESTADO_ACTUAL.md`/`docs/NEXT_ACTION.md`. El plan es lectura y no las necesita.

## 1. Plan (sólo lectura)

```sh
python manage.py fiscal_daily_summary --company <slug> --date AAAA-MM-DD
```

Sin `--date`, toma **ayer en Lima**. No escribe nada ni habla con SUNAT. Muestra:

- el ambiente que se usaría (`beta` o `production`) y el plazo (fecha límite y días que quedan, o `VENCIDO`);
- las boletas **firmadas** de esa fecha que aún no están en un resumen vivo (documento del cliente enmascarado);
- **¡ATENCIÓN!** las boletas **sin firmar** de esa fecha: quedarían FUERA. Este comando no las firma; firmarlas
  es otra operación. Se pueden informar después en otro resumen de la misma fecha, dentro del plazo;
- los resúmenes ya existentes de esa fecha, con su estado;
- cualquier resumen con **envío incierto** de la empresa, y cualquier **envío interrumpido** (firmado con una marca de
  envío que nunca se cerró), marcado «envío interrumpido: incierto, conciliar». Ambos bloquean `--apply`;
- qué haría `--apply`, y en producción el valor exacto de `FISCAL_SUMMARY_ACK`.

## 2. GO

Con el plan delante, el propietario da el GO por escrito para **esa empresa y esa fecha**.

## 3. Aplicar

```sh
FISCAL_SUMMARY_ACK=resumen-diario-<slug>-<AAAA-MM-DD> \
python manage.py fiscal_daily_summary --company <slug> --date AAAA-MM-DD --apply --actor <usuario> \
  --poll 6 --interval 10
```

- `--actor`: usuario **activo** con `sales.fiscal.issue` en la empresa, o administrador de plataforma.
- En **producción** sin `FISCAL_SUMMARY_ACK` exacto (empresa y fecha) se niega con código 1 y **no escribe nada**.
  En BETA no se exige.
- Genera y firma **un** resumen, lo envía, guarda el ticket y consulta `getStatus` hasta `--poll` veces cada
  `--interval` segundos. Sólo retoma un resumen de esa fecha **firmado que nunca se empezó a enviar** o uno con
  **error de envío demostrado (no transmitido)**. Uno con el envío interrumpido no se retoma nunca, por viejo que
  sea. Con más de 500 boletas se niega: usar el panel o la API.
- Si no hay nada nuevo que enviar pero un resumen de esa fecha sigue `Enviado` esperando su CDR, sale con 3 e
  indica el `--status <id>` que hay que usar.

## 4. Consultar un resumen ya enviado

```sh
python manage.py fiscal_daily_summary --company <slug> --status <id> --actor <usuario>
```

Para un resumen con ticket (`Enviado`). El id sale en el plan y en la salida de `--apply`.

## 5. Códigos de salida

| Código | Significa | Qué hacer |
|---|---|---|
| 0 | Aceptado (o con observaciones), plan correcto o nada que enviar | Nada. Revisar observaciones si las hay. |
| 2 | Rechazado por SUNAT | Sus boletas quedan libres. Leer el código, corregir la causa y generar otro resumen con nuevo GO. |
| 3 | Sigue en proceso (98), aún sin CDR, o un RC de esa fecha sigue esperando su CDR | Repetir más tarde con `--status <id>`. |
| 4 | **Incierto** (envío incierto o interrumpido, en esta corrida o pendiente de una anterior), o SUNAT respondió algo que no es un veredicto | Parar. Ver §6. |
| 1 | Negado o uso incorrecto (sin GO/ack, actor sin permiso, envío en curso desde el panel, no transmitido) | Leer el mensaje. «No se transmitió» es seguro repetir. |
| 75 | Ocupado: otra pasada del resumen de esa empresa (la programada o otra manual) tiene el candado | No se hizo nada. Repetir cuando termine. |

La última línea es siempre, para `grep`:
`SUMMARY_DONE rc=N company=… date=… summary=RC-… status=… boletas=N`.
También tras un error inesperado (base de datos caída, Ctrl-C…): `status=error`, con código 4 si en esa corrida
ya se había intentado el envío (pudo salir: tratarlo como incierto, §6) y 1 si falló antes de enviar nada.
La salida nunca lleva XML, credenciales ni números de documento de clientes.

## 6. Código 4: qué es incierto y qué no

**Respuesta que no es veredicto al consultar** (`--status` o la consulta de `--apply`): p. ej. un fault 0127
«El ticket no existe», o un CDR ilegible o de otro resumen. El código y el mensaje quedan guardados en el resumen
(panel y bitácora). El resumen **sigue `Enviado`, con su ticket y sus boletas**; no se marca rechazado por
deducción. Qué hacer: repetir `--status <id>` más tarde. Si persiste, verificar el ticket en SUNAT y decidir con
el propietario. No hay nada que reenviar: el envío sí llegó y tiene ticket.

**Verdaderamente inciertos** (pudo existir en SUNAT algo que no conocemos):

- **Envío incierto** (`Envío con resultado incierto`): se transmitió y no llegó ticket. Mientras exista uno,
  `--apply` se niega con código 4 para toda la empresa.
- **Envío interrumpido**: el resumen sigue `Firmado` o `Error de envío` con una marca de envío de **más de 30
  minutos** que nunca se cerró: el proceso murió a mitad del envío y pudo salir hacia SUNAT. `--apply` y
  `--status` responden 4; reenviarlo podría duplicar el RC, y el rechazo por duplicado liberaría las boletas para
  un segundo resumen (doble informe). El panel lo muestra como incierto (`submission_interrupted` y `can_recover`
  verdaderos, `can_submit` falso), y el siguiente envío o consulta por la API lo convierte en `Envío con resultado
  incierto` (bitácora `fiscal_summary_submission_interrupted`) y responde 409 sin transmitir. Las comunicaciones de
  baja (RA) siguen la misma regla (`fiscal_void_submission_interrupted`).

  Con una marca de **menos de 30 minutos** no hay incertidumbre: es un envío en curso desde el panel
  (`submission_in_progress`). `--apply` y `--status` responden 1 («envío en curso desde el panel, espere y vuelva a
  consultar») sin escribir nada; se repite más tarde.
- **Error inesperado tras intentar el envío** (`status=error` con código 4): lo mismo que el interrumpido.

En estos tres casos:

1. No repetir `--apply` ni reenviar el resumen.
2. Verificar en SUNAT (SOL / consulta de ticket) si el RC existe y con qué resultado.
3. Decidir con el propietario la acción explícita y dejar constancia. Nunca un reenvío automático. Hoy no hay un
   comando que cierre un resumen incierto o interrumpido: queda como decisión pendiente.

## 7. Pasada programada (23:30 de Lima)

`fiscal_daily_summary_auto` hace cada noche lo que el operador haría a mano, para todas las empresas que operan
SUNAT PRODUCCIÓN (BETA sólo con `--include-beta`, para ensayos):

1. Consulta los resúmenes que esperan en SUNAT (`Enviado`).
2. Informa cada fecha **dentro del plazo de 7 días**, la más antigua primero: un resumen por fecha (en bloques de
   500). Retoma el ya firmado que nunca se empezó a enviar, o el de error de envío demostrado.
3. Con `--sign-generated` (la línea programada lo lleva), firma antes las boletas **pagadas** que quedaron
   generadas sin firmar (alguien olvidó «Firmar comprobante»), con el mismo servicio que el panel, en la bitácora
   como `fiscal_document_signed`. A diferencia del panel, **no encola el ticket automático**: nada sale por la
   impresora de la tienda a la mañana siguiente (se reimprime a mano si hace falta). Decide bajo el mismo bloqueo
   del pedido y del comprobante que usa el panel: una venta **anulada o reembolsada** («anulada antes de firmar:
   requiere revisión») o **sin fecha de pago** (la fecha del comprobante sería la de la firma) no se firma ni se
   informa; sólo se avisa. Si el panel la firmó mientras tanto, vale la firma del panel. Las demás sin firmar sólo
   se avisan.
4. **No envía**: lo vencido (más de 7 días: «ATENCIÓN … FUERA DE PLAZO», código 5), un resumen incierto o
   interrumpido (bloquea **sólo su fecha**, código 4), una fecha con un envío en curso desde el panel (código 3), ni
   boletas que estuvieron en un resumen **rechazado**: esa **fecha entera** queda bloqueada para la pasada
   programada (código 2, cada noche) hasta que una persona la revise.
5. Consulta lo que envió hasta 6 veces, cada 10 segundos.

Las boletas sólo cuentan como informadas con un CDR aceptado. La bitácora lleva `via: fiscal_daily_summary_auto` y
ningún usuario (como las demás tareas programadas). Una pasada manual y la programada nunca se pisan: comparten un
candado de PostgreSQL por empresa (código 75, «ocupado») y la línea del crontab usa además `flock`.

**Confirmación.** En producción exige `FISCAL_SUMMARY_AUTO_ACK=resumen-diario-automatico-<slug>` (una por
empresa). Va en la línea del crontab; sin ella esa empresa se niega (código 1) y no se escribe nada.

**Fecha con un resumen rechazado.** Revisarla así: leer el código de rechazo (`fiscal_daily_summary --company
<slug> --date <fecha>` lo muestra en «Resúmenes de esa fecha», y la bitácora `fiscal_summary_polled`), corregir la
causa con el contador (dato de la boleta, serie, importes) y, con GO, enviar esa fecha a mano con `--apply` (§3), que
sí genera un resumen nuevo con las boletas liberadas. Mientras tanto el plazo de 7 días sigue corriendo: pasado, la
fecha pasa a «FUERA DE PLAZO».

**Incierto: manual y programada bloquean distinto, y las dos son seguras.** Un resumen incierto o interrumpido
bloquea en la pasada **manual** (`--apply`) a **toda la empresa**: el operador está mirando y concilia antes de
seguir. En la pasada **programada** bloquea **sólo su fecha**: nadie mira a las 23:30 y las demás fechas no pueden
quedarse sin informar por él. Ninguna de las dos reenvía nunca el resumen incierto, y sus boletas siguen dentro de
él (no se informan dos veces).

**Códigos** (el peor de la pasada, en este orden): 4 incierto, 1 negado o requiere revisión (sin confirmación,
configuración, no transmitido, o una boleta que `--sign-generated` no firmó: venta anulada, reembolsada o sin fecha
de pago; cuentan en `skipped=`), 5 boletas vencidas, 2 rechazado, 75 ocupado, 3 pendiente en SUNAT, 0 todo aceptado o nada que
hacer. El incierto manda: si algo pudo llegar a SUNAT sin que lo sepamos, eso es lo que dice el código aunque
también hubiera una negativa. Última línea:
`SUMMARY_AUTO_DONE rc=N companies=… summaries=… accepted=… pending=… uncertain=… rejected=… overdue=… signed=…
skipped=…`. El aviso horario del crontab sólo da por buena una pasada con 0 o 3: un 1 (también por boletas
omitidas) avisa.

**Bitácora de la firma.** Si el panel y la pasada programada firman la misma boleta a la vez, vale la primera firma
guardada y sólo quien la guardó escribe `fiscal_document_signed` (con usuario si fue el panel, con
`via: fiscal_daily_summary_auto` si fue la pasada). El otro recibe el comprobante ya firmado sin anotar nada.

**Alta.** Sólo con el GO escrito del propietario **«GO alta programador resumen diario prod-02»**, bajo el candado
del servidor (`AGENTS.md` §10):

1. Hora del servidor: el crontab usa la del servidor. **Verificado el 2026-12-05: producción (prod-02) imprime
   `-05` (America/Lima)**, así que la línea va a las `30 23`. Volver a mirarlo (`date +%z`) antes de instalar; si
   algún día estuviera en UTC, la línea iría a las `30 4`.
2. Antes, en seco: `fiscal_daily_summary --company <slug>` para cada fecha pendiente (plan, sin escribir).
3. Instalar las dos líneas comentadas de `deploy/crontab.example` (la pasada y su aviso) con `crontab -e`,
   cambiando `SLUG_DE_LA_EMPRESA`.
4. La primera noche, revisar `backups/fiscal_daily_summary.log`: el latido `== fiscal_daily_summary_auto … rc=0`
   (o `rc=3`) y la línea `SUMMARY_AUTO_DONE`.

**Vigilancia.** El aviso horario escribe en `backups/healthcheck.log` «ATENCIÓN resumen diario» si no hubo pasada en
25 horas o si la última no terminó en 0/3. `ops_status` avisa «ATENCIÓN resumen diario» si hay boletas de producción
con más de un día sin resumen aceptado, boletas vencidas, resúmenes inciertos o interrumpidos, resúmenes
**rechazados** cuyas boletas o notas aún no están en un resumen aceptado (qué hacer: «Fecha con un resumen
rechazado», arriba), o resúmenes `Enviado` con ticket que siguen sin veredicto 25 horas después de enviarse
(consultarlos con `--status <id> --actor <usuario>`, §4; no se reenvían: ya tienen ticket). Una **baja** (estado 3)
rechazada sólo es una `NOTA`, no una alarma: la boleta sigue informada y válida, y se decide en «Facturación ›
Anulaciones y ajustes SUNAT» (otra baja o una nota de crédito); la nota desaparece con una baja aceptada o una
solicitud nueva para esa boleta. Lo lee de la base de datos: avisa aunque la pasada programada no se haya instalado
o no haya corrido. Sólo cuenta; nunca dice qué resumen, qué boleta, qué ticket ni qué respondió SUNAT.

**Apagar.** `touch backups/FISCAL_SUMMARY_OFF` (la pasada y su aviso dejan de correr; borrar el archivo para
volver). Para retirarla del todo, quitar las dos líneas del crontab.

**Respaldo manual.** Si la pasada está apagada o falla: plan con `fiscal_daily_summary --company <slug> --date
<fecha>`, GO, y `--apply` fecha por fecha, la más antigua primero (§1–§4). Ante un código 4, §6: parar y conciliar.

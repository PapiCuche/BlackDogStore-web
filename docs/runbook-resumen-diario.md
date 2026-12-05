# Runbook — Resumen Diario de Boletas (`fiscal_daily_summary`)

Las boletas (03, serie B…) se firman al vender y **sólo llegan a SUNAT dentro de un Resumen Diario (RC)**.
Plazo: hasta el 7.º día calendario siguiente a la emisión (RS 097-2012, art. 21.1). Este comando es el camino
del operador; usa las mismas funciones y deja las mismas entradas de bitácora que la API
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

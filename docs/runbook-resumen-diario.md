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
- cualquier resumen con **envío incierto** de la empresa (bloquea `--apply`);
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
- Genera y firma **un** resumen (o retoma el ya firmado / no transmitido de esa fecha), lo envía, guarda el ticket
  y consulta `getStatus` hasta `--poll` veces cada `--interval` segundos. Con más de 500 boletas se niega: usar
  el panel o la API.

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
| 3 | Sigue en proceso (98) o aún sin CDR | Repetir más tarde con `--status <id>`. |
| 4 | **Incierto** | Parar. Ver §6. |
| 1 | Negado o uso incorrecto (sin GO/ack, actor sin permiso, incierto pendiente, no transmitido) | Leer el mensaje. «No se transmitió» es seguro repetir. |

La última línea siempre es, para `grep`:
`SUMMARY_DONE rc=N company=… date=… summary=RC-… status=… boletas=N`.
La salida nunca lleva XML, credenciales ni números de documento de clientes.

## 6. Resumen incierto: parar, conciliar, nunca reenviar a ciegas

Dos casos dan código 4:

- **Envío incierto** (`Envío con resultado incierto`): se transmitió y no llegó ticket. Puede existir en SUNAT un
  ticket que no recibimos. Mientras exista uno, `--apply` se niega para toda la empresa.
- **Respuesta que no es veredicto** al consultar (p. ej. fault 0127 «El ticket no existe», CDR ilegible o de otro
  resumen). El código y el mensaje quedan guardados en el resumen (panel y bitácora); el resumen sigue `Enviado`,
  con su ticket y sus boletas. **No se marca rechazado por deducción.**

En ambos casos:

1. No repetir `--apply` ni reenviar el resumen.
2. Verificar en SUNAT (SOL / consulta de ticket) si el RC existe y con qué resultado.
3. Decidir con el propietario la acción explícita y dejar constancia. Nunca un reenvío automático.

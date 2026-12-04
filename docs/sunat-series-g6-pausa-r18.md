# SUNAT R18: series fiscales, orden de G6, pausa y primera emisión legítima

Fecha: 2026-12-04. Base: R18 `c1f76641` en prod-02 (esquema `0201_fiscal_credential`). Decisiones del propietario del
2026-12-04 («GO BETA R18 Y DECISIONES DE ACTIVACIÓN SUNAT»). Este documento **no autoriza nada**: cada paso con
efecto en producción tiene su propio GO, escrito por el propietario.

Contenido:

1. Series: reglas oficiales, lo que hace el sistema y el inventario para Black Dog Store.
2. Guía paso a paso para que el MASTER cree las series de PRODUCCIÓN.
3. Requisitos externos sin confirmar.
4. Orden de G6 y plan de migración de credenciales.
5. Pausa, desactivación y apagado del interruptor: qué hace cada uno y cómo se vuelve.
6. Procedimiento de la primera emisión legítima.
7. Deuda técnica: el filtro de red y el falso «envío incierto».
8. GO pendientes, con su texto exacto.

## 1. Series fiscales

### 1.1 Reglas oficiales (fuentes de SUNAT)

| Regla | Texto oficial | Fuente |
|---|---|---|
| Serie de factura | «alfanumérica de cuatro (4) caracteres, siendo el primer caracter de la izquierda la letra F (ejemplo: F001)» | Anexo 1 de la RS 097-2012, texto de la [RS 123-2022](https://www.sunat.gob.pe/legislacion/superin/2022/anexo-123-2022.pdf) |
| Serie de boleta | cuatro caracteres, con la «letra B, como por ejemplo: B001» | Anexo 2, [RS 318-2017](https://www.sunat.gob.pe/legislacion/superin/2017/anexosI-II-III-IV-318-2017.pdf) |
| Serie de nota de crédito o débito | empieza con F si modifica una factura; con B si modifica una boleta | Anexos 3 y 4, [RS 318-2017](https://www.sunat.gob.pe/legislacion/superin/2017/anexosI-II-III-IV-318-2017.pdf) |
| La nota no tiene que repetir la serie de la factura | «salvo el primer carácter, no necesariamente debe coincidir con la serie del comprobante de pago que es materia de ajuste» (ejemplo oficial: la nota FC01 modifica la factura F001) | [Guía XML de nota de crédito UBL 2.1](https://cpe.sunat.gob.pe/sites/default/files/inline-files/guia+xml+nota%20de%20cr%C3%A9dito+version%202-1+1+0_0_0%20(2).pdf) |
| Correlativo | «podrá tener hasta ocho (8) caracteres y se iniciará en uno (1)» | Anexo 1, [RS 123-2022](https://www.sunat.gob.pe/legislacion/superin/2022/anexo-123-2022.pdf) |
| No hay alta de series | la serie «no necesariamente debe estar asociado a un establecimiento o debe declararse su ALTA ante SUNAT. El emisor es libre de decidir la cantidad de series…, debiendo… mantener la correlatividad» | [Guía XML de factura UBL 2.1](https://cpe.sunat.gob.pe/sites/default/files/inline-files/guia+xml+factura+version%202-1+1+0%20(2)_0%20(2).pdf) |
| Código de establecimiento | «Código asignado por la SUNAT para el establecimiento anexo declarado en el RUC»; «En los demás casos, consignar el código 0000» | Anexo 1, ítem 50, [RS 123-2022](https://www.sunat.gob.pe/legislacion/superin/2022/anexo-123-2022.pdf); reglas de la [RS 340-2017](https://www.sunat.gob.pe/legislacion/superin/2017/340-2017.pdf) |
| BETA | sólo prueba la estructura de los XML; usuario `[RUC]MODDATOS`, clave `MODDATOS`; «no es necesario contar con un certificado digital registrado en SUNAT» | [12. Pautas servicio BETA](https://orientacion.sunat.gob.pe/12-pautas-servicio-beta) |

Sin confirmación oficial: qué pasa al llegar a 99999999 (lo previsible es abrir una serie nueva) y si el código de
establecimiento es obligatorio en la **boleta** (en la factura sí figura como condición de emisión).

### 1.2 Lo que hace el sistema (R18)

- Panel: Configuración › Integraciones › **Series fiscales** (`/admin/settings/fiscal-series`). Sólo para MASTER de
  plataforma (`IsPlatformAdmin`).
- BETA y PRODUCCIÓN son **filas distintas**, aunque la serie se llame igual. La fila de producción se crea como tal.
- La factura (01) exige serie con F y la boleta (03) con B (`FiscalSeries.clean`).
- Las notas (07, 08) heredan la letra del comprobante que corrigen (`resolve_note_series`). Por cada tipo de nota y
  letra tiene que haber **una sola** serie activa; con dos, el sistema se niega en vez de elegir.
- Notas de **boleta**: en R18 la emisión de nota de crédito o débito de boleta está **pendiente** (se niega). Por eso
  hoy no hace falta serie `B…` para notas.
- El correlativo lo lleva el sistema: un número entregado nunca se recicla, aunque el documento termine rechazado. El
  «primer número» se puede corregir mientras no se haya emitido con la serie.
- Desactivar una serie de PRODUCCIÓN pide escribir su código.
- **Código de establecimiento**: el XML lleva siempre `0000` (domicilio fiscal) en `cbc:AddressTypeCode`
  (`backend/store/fiscal/builder.py`). Si la tienda vende desde un **establecimiento anexo** registrado en el RUC, ese
  valor no corresponde y hay que corregirlo en el código antes de emitir en producción. Lo confirma el propietario con
  su contador (ver §3).

### 1.3 Inventario de series para Black Dog Store

**BETA (sólo pruebas).** En la base de producción **no se crean** series BETA: el propietario prohibió comprobantes de
prueba allí. El ensayo BETA usa una copia aislada y desechable, donde el kit crea `FB01` (factura), `BB01` (boleta),
`FC01` (nota de crédito de factura) y `FD01` (nota de débito de factura), con un primer número distinto en cada
ejecución. Esas series mueren con la copia.

**PRODUCCIÓN.** Las crea y confirma el MASTER. **Dato del propietario (2026-12-04):** `F001` y `B001` ya se usaron con
un sistema anterior que **ya no emite**; el siguiente número a usar es **F001-60** y **B001-193**. No se usaron notas
de crédito ni de débito electrónicas: sus series empiezan en 1. Ninguna serie está creada todavía en producción.

| Prioridad | Documento | Tipo | Serie | Primer número | Necesaria para la primera venta |
|---|---|---|---|---|---|
| 1 | Factura | 01 | `F001` | **60** | Sí, si se venderá con factura (el preflight de producción da NO-GO sin ella) |
| 2 | Boleta | 03 | `B001` | **193** | Sí, si se venderá con boleta (lo habitual con consumidor final) |
| 3 | Nota de crédito de factura | 07 | `FC01` | 1 | No para vender; sí para corregir o anular una factura aceptada |
| 4 | Nota de débito de factura | 08 | `FD01` | 1 | No para vender; sólo si se cobrarán ajustes sobre una factura |
| — | Nota de crédito o débito de boleta | 07/08 | (`BC01`/`BD01`) | — | No en R18: la función está pendiente |

Una serie por tipo para toda la empresa («Dónde: empresa») basta mientras haya un solo local que emite. Series por
sucursal sólo si el contador lo pide.

**Continuar una serie de otro sistema.** SUNAT exige mantener la correlatividad de cada serie. Antes de crear F001 y
B001 en producción:

- Confirmar en SUNAT (consulta de validez del comprobante) que **F001-59** y **B001-192** son los últimos emitidos y
  que **F001-60** y **B001-193** no existen.
- Confirmar que el sistema anterior **no vuelve a emitir** con esas series (dos sistemas con la misma serie
  numerarían dos comprobantes distintos con el mismo número).
- Confirmar que las boletas hasta B001-192 ya se informaron en su Resumen Diario y que no quedan pendientes del
  sistema anterior.
- Límite de R18: una nota de crédito o débito sólo se emite sobre un comprobante que está en este sistema. Las facturas
  y boletas del sistema anterior (F001-1 a 59, B001-1 a 192) **no** se pueden corregir desde aquí: se corrigen con el
  sistema o el procedimiento anterior.

**Notas de venta internas (no son comprobantes SUNAT).** El propietario pidió continuar en **NV-000300** (hoy la
siguiente es NV-000014). El panel (Configuración › Numeración interna) sólo deja cambiar el contador antes de la
primera emisión, y ya hay 13. Subirlo de 14 a 300 sólo avanza (no repite números), pero es un cambio de datos en
producción: necesita su GO, por ejemplo «GO correlativo notas de venta NV-300 prod-02».

## 2. Guía paso a paso: crear las series de PRODUCCIÓN (MASTER)

Requisito: haber terminado la evidencia BETA (§6, paso 1) y tener por escrito los requisitos externos (§3). Crear la
serie no emite nada: con SUNAT en BETA, una serie de producción no se usa.

1. Entrar al panel con la cuenta MASTER de plataforma. Ir a **Configuración › Integraciones › Series fiscales**.
2. En **Empresa**, elegir **Black Dog Store**.
3. En el formulario **Nueva serie**:
   - **Ambiente**: `PRODUCCIÓN`. El panel avisa: «Serie de PRODUCCIÓN: no emite nada mientras SUNAT siga en BETA».
   - **Tipo**: Factura electrónica.
   - **Dónde**: empresa (sin sucursal).
   - **Serie**: `F001`.
   - **Primer número**: `60` (dato del propietario: el sistema anterior llegó a F001-59).
   - **Activa**: marcada.
4. Guardar. Repetir con la boleta (`B001`, primer número **193**) y, si se usarán, con las notas de factura (`FC01`,
   `FD01`, primer número 1).
5. Comprobar en la tabla: ambiente PRODUCCIÓN, siguiente número 60 (F001), 193 (B001) y 1 (notas), activa. Las filas BETA (si las hubiera) no se tocan.
6. Avisar al operador. Él corre el diagnóstico de sólo lectura; debe decir, por cada serie,
   `DIAG series production: … next_number=<60, 193 o 1> highest_used=0 collision=no`, además de `single_issuer=yes` y
   `console_ruc_is_company_ruc=yes`.

Errores típicos: una serie de factura que no empieza con F, o de boleta sin B, se rechaza al guardar. Una segunda
serie activa del mismo tipo y ámbito también se rechaza al guardar («Desactívala primero»): para cambiar de serie,
desactivar antes la anterior.

## 3. Requisitos externos sin confirmar

Los confirma el propietario, por escrito, antes del GO de activación. Nada de esto se comprueba desde el servidor.

| Requisito | Por qué | Fuente |
|---|---|---|
| Alta como emisor electrónico del SEE – Del Contribuyente en SOL | Lo exige el art. 6 de la RS 097-2012 (texto de la RS 287-2017); la homologación ya no existe | [RS 287-2017](https://www.sunat.gob.pe/legislacion/superin/2017/287-2017.pdf) |
| Certificado digital vigente **registrado en SOL** para el RUC | Art. 6; el diagnóstico ve el certificado (vigente hasta 26/10/2029, con el RUC, no autofirmado) pero no su registro | RS 287-2017 |
| Usuario SOL **secundario** con perfil de envío | El envío por servicio web lo exige | [Manual del programador de SUNAT](https://cpe.sunat.gob.pe/sites/default/files/inline-files/manual_programador%20(1).pdf) |
| Correo registrado en SOL; RUC activo y habido; renta de tercera categoría | Art. 6 | RS 287-2017 |
| ¿La tienda vende desde el **domicilio fiscal** o desde un **establecimiento anexo**? | El XML lleva `0000`; con anexo hay que cambiar el código (§1.2) | Anexo 1, ítem 50 |
| Aprobación del **contador**: series, tipos, IGV, redondeo, notas, fecha de inicio | Decisión contable | — |
| **Contingencia** escrita y una persona con hora fija para el Resumen Diario (7 días) y las facturas sin enviar (3 días) | No hay envío programado todavía | [RS 003-2023](https://busquedas.elperuano.pe/dispositivo/NL/2140551-1), [Resumen diario](https://orientacion.sunat.gob.pe/04-resumen-diario-boleta-de-venta-electronica) |
| Cambio de plazos desde el **1/1/2027** (RS 000048-2026, postergada por la RS 000143-2026): la baja cuenta desde la generación del documento | Revisar el preflight antes de esa fecha | [RS 000048-2026](https://www.sunat.gob.pe/legislacion/superin/2026/000048-2026.pdf), [RS 000143-2026](https://www.sunat.gob.pe/legislacion/superin/2026/000143-2026.pdf) |
| Plazos de prescripción para conservar evidencias | Lo confirma el contador (P4: el mayor entre 5 años y la prescripción) | — |

## 4. Orden de G6 y plan de migración de credenciales

Orden aprobado por el propietario el 2026-12-04:

1. Completar la evidencia BETA de R18 (copia aislada).
2. Confirmar requisitos externos (§3) y series de producción (§2).
3. Preparar el **borrador** de credenciales propias de Black Dog Store con el procedimiento autorizado.
4. Validar que corresponden al RUC y al certificado vigentes.
5. Preparar y ensayar el encendido de los interruptores necesarios, sobre una copia.
6. Obtener sus GO separados.
7. Encender los interruptores según el runbook.
8. Activar la versión propia de credenciales en una ventana controlada.
9. Verificar en el acto que funciona.
10. Activar la consola fiscal cuando se cumplan todas las condiciones.
11. Emitir el primer comprobante legítimo, después de su autorización.

**Regla:** la versión propia de PRODUCCIÓN queda activa y validada **antes** de la primera venta con emisión real.
Nunca se activa otra empresa ni se cambia su configuración fiscal como efecto secundario.

### 4.1 La restricción técnica de R18 y cómo se cumple el orden sin ventana insegura

R18 sólo deja **activar** una versión de credenciales de PRODUCCIÓN con `FISCAL_PRODUCTION_ENABLED` encendido
(`fiscal_credentials._activate`), y la migración (`fiscal_credentials_from_installation --apply`) copia al ambiente de
la consola, hoy **BETA**. Por eso el interruptor de la instalación se enciende antes de activar la versión propia.

Ese intervalo no es inseguro porque la consola SUNAT sigue **desactivada** y en BETA: con la consola desactivada no
nace ningún comprobante (es más fuerte que la pausa). Hay que saber dos cosas de R18, comprobadas en el código y en el ensayo Docker local (el del servidor, pendiente):

- La **pausa** sólo existe para una consola activa: no se puede pausar una consola desactivada.
- **Activar** la consola en PRODUCCIÓN desde desactivada la deja **abierta** en el acto (activa y sin pausa). Por eso
  es el último paso, en una ventana controlada, y con todo lo anterior verificado.

| Paso | Qué | GO | Estado de la emisión |
|---|---|---|---|
| a | Borrador BETA de la empresa desde las credenciales de la consola (`--apply`, tras backup); «Comprobar» en el panel. Con G6 apagado nadie lo lee | «GO migración credenciales SUNAT black-dog-store» | Cerrada (consola BETA desactivada) |
| b | El MASTER carga la versión de PRODUCCIÓN propia (borrador) en Configuración › Credenciales SUNAT y la comprueba (local, sin SUNAT) | Acto del MASTER | Cerrada |
| c | `sunat_switch_on.sh`: producción y consulta de CDR | «GO interruptor SUNAT producción prod-02» | Cerrada (consola desactivada) |
| d | Activar la versión PRODUCCIÓN propia y encender G6 (`FISCAL_COMPANY_CREDENTIALS_ENABLED`) | «GO activación credenciales SUNAT producción black-dog-store» y «GO interruptor G6 credenciales» | Cerrada |
| e | Verificación: diagnóstico de sólo lectura y `fiscal_preflight --target production` | — | Cerrada |
| f | Consola → PRODUCCIÓN, «Probar» y «Activar» con `PRODUCCION <RUC>`, fuera de horas de venta | «GO activación SUNAT producción black-dog-store» | **Abierta** desde este momento |
| g | Verificación inmediata; ante cualquier duda, **Pausa** (ya es posible: la consola está activa) | — | Abierta o en pausa |

Si algo falla entre c y e, se vuelve atrás con `sunat_switch_off.sh` y se descarta o revoca la versión propia; la
consola nunca se abrió. Después de f, la detención normal es la pausa (§5).

**Ensayo sobre copia** (`backups/sunat-activation-rehearsal-r18/`, sin red): en una copia de la base de producción se
crean las series de producción, se migra el borrador BETA, se verifica un borrador de PRODUCCIÓN con las credenciales
de la consola, se comprueba que su activación se niega con el interruptor apagado y funciona encendido, se pasa la
consola a PRODUCCIÓN con G6 encendido (las credenciales de emisión salen entonces de la versión propia), se pausa (un
comprobante nuevo se niega; reanudar sin la palabra se niega) y se apaga el interruptor (todo falla cerrado, sin
volver a BETA). En ningún paso se crea un comprobante, resumen, baja ni intento.

## 5. Pausa, desactivación y apagado del interruptor

Definición del propietario (2026-12-04) y comportamiento real de R18:

| Acción | Para qué | Comprobantes nuevos | Envío, consulta y conciliación de lo existente | Correlativos |
|---|---|---|---|---|
| **Pausa** (consola › Pausar) | Suspensión **normal** | No nacen (`refuse_new_document_while_paused`) | Siguen: firmar lo creado, enviar, consultar, conciliar, Resumen Diario y bajas | Se conservan |
| **Desactivar** (consola › Desactivar) | **Emergencia** | No nacen | **Se detienen**: un pendiente tiene plazo legal | Se conservan |
| **Apagar `FISCAL_PRODUCTION_ENABLED`** (`sunat_switch_off.sh`) | Emergencia de la instalación | Con la consola en PRODUCCIÓN, todo falla cerrado (`PRODUCTION_SWITCH_OFF`) | Se detienen; **nunca** se reenvía a BETA (`resolve_environment` no vuelve a BETA en silencio y `resolve_provider` se niega a enviar un documento de otro ambiente) | Se conservan; ningún documento se borra |

Reglas:

- Para detener la emisión, **pausar**. Desactivar o apagar el interruptor sólo en emergencia, con registro del
  incidente.
- Durante la pausa: vigilar los plazos (3 días para facturas y notas; 7 para el Resumen Diario), mantener la
  auditoría y conciliar.
- No hay reenvío automático de documentos inciertos (`submission_unknown`): se resuelven con la consulta de CDR o el
  procedimiento de revisión, nunca reenviando.

### 5.1 Recuperación tras una desactivación o un apagado

1. Registrar el incidente: hora, motivo, quién decidió, documentos pendientes y su plazo más cercano (el diagnóstico
   los cuenta).
2. Corregir la causa.
3. Reactivar con su GO: `sunat_switch_on.sh` (rama de reactivación, GO «GO reactivar interruptor SUNAT producción
   prod-02») o «Activar» en la consola.
4. Dejar la consola en **pausa** hasta revisar la cola: enviar lo firmado sin enviar, consultar lo incierto, cerrar el
   Resumen Diario.
5. Quitar la pausa y anotar el cierre del incidente.

## 6. Procedimiento de la primera emisión legítima

1. Evidencia BETA de R18 completa en una copia aislada («GO evidencia BETA R18 copia aislada», 2026-12-04).
2. Requisitos externos confirmados por escrito (§3) y series de PRODUCCIÓN creadas por el MASTER (§2).
3. Diagnóstico de sólo lectura limpio: series de producción con F001 en 60, B001 en 193 y las notas en 1, una sola
   empresa emisora, 0 inciertos, 0 envíos en vuelo.
4. Credenciales propias: borrador, validación y su ensayo de encendido sobre una copia (§4).
5. GO del propietario, cada uno por separado: migración de credenciales, activación SUNAT producción, interruptor
   SUNAT producción, activación de la versión propia e interruptor G6.
6. Ventana controlada, fuera de horas de venta: interruptores → versión propia y G6 → verificación → consola
   PRODUCCIÓN (§4.1). Hasta el último paso la consola sigue desactivada y no nace ningún comprobante.
7. **Primera venta real**, legítima, a un cliente real, después de la autorización de emisión real. Nunca una venta de
   prueba ni un comprobante ficticio.
8. Verificar en el acto: estado aceptado, CDR guardado, hash, y que la numeración sigue la del sistema anterior
   (F001-60 o B001-193).
9. Si la respuesta es incierta, no reenviar: consultar el CDR y seguir el procedimiento de documentos inciertos.

## 7. Deuda técnica: el filtro de red y el falso «envío incierto»

En palabras simples: si el filtro de red bloquea la salida antes de que salga nada, el sistema debe saber que el
comprobante no se envió (y puede reintentarse), en vez de dejarlo como «incierto».

Hallazgo de la evidencia BETA de R16: cuando el proxy de salida niega la conexión (`CONNECT` → 403) **antes** de
transmitir datos, R18 clasifica el envío como `submission_unknown`. No es cierto: el documento no salió. Decisión del
propietario (2026-12-04):

- **No cambiar R18 ahora.**
- Diseñar una corrección con pruebas que marque un envío como **demostrablemente no transmitido** sólo con evidencia
  técnica inequívoca: por ejemplo, un error del proxy en la respuesta al `CONNECT`, antes de abrir el túnel TLS, con
  estado y origen comprobables.
- Ante cualquier duda, se conserva `SUBMISSION_UNKNOWN`.

Hecho en #491 (fusionado `b7991a49`, **sin desplegar**, para una release futura): sólo cuenta como no enviado un
`ProxyError` de requests cuya causa es exactamente el `OSError('Tunnel connection failed: NNN …')` que lanza la
biblioteca estándar al recibir un estado distinto de 2xx al CONNECT (antes del TLS y de la petición). Todo lo demás
(tiempo agotado, corte con el túnel ya abierto, `ProxyError` genérico, 2xx) sigue incierto. Una prueba vigila que cada
envío sea un solo intento (sin adaptador de reintentos), condición de la regla.

## 8. GO pendientes (texto exacto)

| GO | Qué autoriza | Estado |
|---|---|---|
| «GO evidencia BETA R18 copia aislada» | El ensayo BETA en la copia aislada | Dado el 2026-12-04 (resultado pendiente) |
| «GO migración credenciales SUNAT black-dog-store» | Borrador de credenciales propias (`--apply`, tras backup) | Pendiente (nombre propuesto) |
| «GO activación SUNAT producción black-dog-store» | GO fiscal: consola a PRODUCCIÓN y primera venta real | Pendiente |
| «GO interruptor SUNAT producción prod-02» | `FISCAL_PRODUCTION_ENABLED=1` y `FISCAL_CONSULT_ENABLED=1` | Pendiente (nombre propuesto) |
| «GO activación credenciales SUNAT producción black-dog-store» | Activar la versión PRODUCCIÓN propia | Pendiente (nombre del ADR G6-2) |
| «GO interruptor G6 credenciales» | `FISCAL_COMPANY_CREDENTIALS_ENABLED=1` | Pendiente (nombre del ADR G6-2) |
| «GO reactivar interruptor SUNAT producción prod-02» | Reactivar tras un apagado | Pendiente (nombre propuesto) |

Ninguna autorización sustituye a otra.

# NEXT ACTION — 2026-12-11

## R25 — LISTA PARA PRODUCCIÓN, ESPERA GO (2026-12-24)
- SHA `2de04cb14c1b5f8e43da790337e2430c552b6e4b`: R24 + #551 (formatos de imagen), #552 (imagen del frontend sin
  devDependencies) y #553 (créditos CC BY/BY-SA). Sin migraciones (sigue 0217).
- Kit `~/Library/Caches/blackdog-preflight/release-r25/` = prod-02 `backups/release-r25` (MANIFEST `e1c566d66a71`);
  arnés 253/0; imágenes `rc-2de04cb` (be `65cf66ac79da`, fe `3d2ab4f7a0fc`); ensayo `fails=0` 466 s; preflights OK.
- Despliegue con «GO despliegue R25 prod-02»: `RUNBOOK-r25-prod02.md` (lanzador desacoplado, ventanas :54–:58 /
  :09–:13), después R25POST. Vuelta atrás: «GO vuelta atrás R25 a de2de49 prod-02».
- Imágenes de acabado: 0 licencias verificadas; los créditos sólo aparecen cuando una persona verifica una licencia.

## R24 — EN PRODUCCIÓN desde el 2026-12-17 08:10 (esquema 0217)
- GO del propietario «GO despliegue R24 prod-02». SHA `de2de49d6cb1e5c860c081a116bd4ffe33612fff` (R23 + #536–#547).
- Lanzador 08:04, intento 1 a las 08:09, cambio 08:10:45, sano 08:11:03, `D_DONE fails=0` 08:13:31;
  `R24POST_DONE fails=0` 08:15:25. Imágenes be `34ae4bc347d0` / fe `74d8c9d81394`. Copia previa
  `db-20261217-081021.sql.gz` (+ `evidence-20261217-081021.tar.gz`).
- Invariantes: esquema 0217 sin plan; F001 62 / B001 194 sin comprobantes nuevos; SUNAT producción sin cambios;
  crontab `b054928e7ea7`; Caddy conservado; política de fotos de seminuevos apagada; Kardex sin diferencias; 37 rutas con
  el código esperado; 0 trazas de error.
- Vuelta atrás de código a R23 `release-4deacd4`: «GO vuelta atrás R24 a 4deacd4 prod-02» (RUNBOOK-r24-prod02.md).
- Pendiente del propietario: verificar en el panel las licencias de las imágenes publicables (CC0 ids 60, 113, 183;
  Unsplash ids 5, 44, 47, 161, 185); créditos en la tienda para las 43 CC BY/BY-SA; decisiones D-MED-9, permiso
  `inventory.units.evidence_hold`, `expire_trade_in_quotes` y purga de fotos (cada una con su GO).
- Deuda: imagen de ejecución del frontend con `node_modules` completo (paquetes de desarrollo con avisos); lista de
  formatos permitidos en `Image.open`.

## R23 — EN PRODUCCIÓN desde el 2026-12-17 00:56 (esquema 0217)
- GO del propietario «GO despliegue 4deacd4 prod-02». Lanzador 00:31, intento 1 a las 00:54, cambio 00:55:46,
  `D_DONE fails=0` 00:58; migración 0214–0217 en 34,6 s; copia `db-20261217-005453.sql.gz`; crontab `b054928e7ea7` sin
  cambios; numeración F001 62 y B001 194 intacta; política de fotos APAGADA; `R23POST_DONE fails=0` a las 01:03.
- Vuelta atrás de código: «GO vuelta atrás R23 a 28921a7 prod-02». La de esquema nunca es automática.
- Después del despliegue, cada uno con su GO: simulación y alta de la limpieza de fotos, alta de la purga de parte de
  pago, permisos de parte de pago e `inventory.units.evidence_hold`, programar `expire_trade_in_quotes`.
- Siguiente release (R24, kit y GO propios): #536–#541, #543 Next 16.4.6 (cierra avisos críticos de Next 16.3.8) y
  #544 MEDIA-P2-01.

## R23 — candidata (histórico)
- **R23 `4deacd48`** (#528–#535, 0214–0217): kit `release-r23` fijado, compilado y ensayado en copia aislada
  (`R23_REHEARSAL_DONE fails=0`), preflights de despliegue, vuelta atrás y esquema `OK`. Espera «GO despliegue 4deacd4
  prod-02». Excluye R22: si se despliega R22 primero, el kit de R23 se vuelve a fijar.
- **Fusionado después de R23 (sin desplegar, sin migración):** #536 UNIT-HOLD-01 (`b88f719e`): API y pantallas para
  retener y liberar las fotos de un seminuevo (`inventory.units.evidence_hold`, permiso explícito que ningún perfil
  tiene) y `GET /api/admin/inventory/units/<id>/`. Va en la release siguiente (R24) o en una R23 re-fijada con su
  propio ensayo y GO; nunca bajo el GO de `4deacd4`.
- **También fuera de R23 (sin migración):** #538 USED-INSPECTION-BULK-01 (`499ae792`): los cinco campos de inspección
  en la carga masiva de equipos, sus plantillas y las exportaciones; #539 PERF-RECV-200 (`2ec40821`): la inspección de
  un equipo se dibuja sólo al abrirla (una lista de 200 seminuevos dejaba unos 5000 controles en la página); #541
  (`9e328069`): con la sección cerrada, el resumen dice qué revisar, un campo con problema nuevo la reabre y el detalle
  de reparaciones aparece cuando tiene un problema.
- **R22 `0526f041`** (MEDIA-OPT-01, #528–#531, 0214–0215): kit ensayado en copias aisladas (`fails=0`) y preflights
  `OK`. Espera «GO despliegue 0526f04 prod-02». La limpieza de fotos de seminuevos vendidos no está activada.
- **Fusionados después de R22 (sin desplegar):**
  - #532 TRADE-IN-TICKET-01 (`14cf9d29`, 0216);
  - #533 INV-TEXT-REVIEW-01 (`d26f724c`, sin migración);
  - #534 USED-INTAKE-01 (`fe86c642`, 0217, inspección por partes de cada seminuevo al recibir).
- **R23 candidata** = `master` con #534 y STAB-DOCS-R23. Necesita su propio kit, ensayo y GO. Si R22 no se despliega
  antes, R23 lleva 0214–0217.
- **Pendiente del propietario:** O-3, O-4 y C-6 (oferta por encima del máximo, bono comercial, límites por rol); D1–D12
  y C-1 a C-10 siguen bloqueando la recepción y el crédito de parte de pago.
- **Deuda:**
  - Marca en el catálogo (sin chip de marca).
  - ESC/POS en una impresora real.
  - Estado «en camino» de la orden de compra al proveedor.
  - Respuestas de parte de pago hacia la inspección del equipo.
  - D-MED-9 (la pantalla `UnitEvidenceHold` quedó hecha en #536).

## MEDIA-OPT-01 — imágenes y fotos de seminuevos vendidos (fusionado en `master`, sin desplegar)
- Fusionados el 2026-12-08: #528 (A, 0214, `1246ca04`), #529 (C+D, 0215, `33cb70ef`), #530 (E, `e91cda9b`). CI verde
  en los tres; revisión independiente con sus hallazgos corregidos (ADR §9).
- Después, una release con su ensayo, su GO de despliegue y, ya en producción, la simulación
  (`retain_used_unit_photos`, sin `--apply`).
- Del propietario, en el panel, antes de activar:
  - los días de garantía de seminuevos (hoy vacíos: bloquean la eliminación);
  - «Compactar las fotos de seminuevos vendidos»;
  - el plazo de 6 meses.
- Programar el comando requiere «GO alta limpieza fotos seminuevos vendidos prod-02».
- Pendiente de implementar: la pantalla (y su API) para poner y liberar la retención de fotos de un equipo.
- Pendiente del propietario: D-MED-9 (¿compactación reversible?), ADR §9.
- Producción sigue en R21 `28921a70` (esquema 0213) hasta otra release con su GO.


## PRODUCCIÓN (prod-02) — R21 `28921a70` desde 2026-12-07 19:55 (Lima); esquema `0213_trade_in_evidence_hold`; sana
- Despliegue y R21POST `fails=0`. Vuelta atrás de código: `backups/release-r21/rollback_r21_driver.sh` hacia
  `release-8d57a5a`, con «GO vuelta atrás R21 a 8d57a5a prod-02» (se niega con retenciones activas salvo su GO propio).

## (hecho) Desplegar R21 `28921a70` con «GO despliegue 28921a7 prod-02»
- Kit listo en `backups/release-r21` (prod-02): fijado, imágenes `rc-28921a7` compiladas, ensayo en copias aisladas
  `fails=0`, preflights de despliegue y de vuelta atrás. Procedimiento: `backups/release-r21/RUNBOOK-r21-prod02.md`
  §6 (lanzador desacoplado, ventana :54–:58 o :09–:13 Lima; nunca 23:20–23:50). Después, `r21post_driver.sh`.
- Ninguna autorización anterior vale para R21. Si el SHA o el kit cambian, se vuelve a ensayar y se pide un GO nuevo.
- **Alertas por correo INSTALADAS** (2026-12-07 20:24, con su GO); prueba enviada, recepción sin confirmar.
- **Pendiente con su GO:** «GO alta purga fotos parte de pago prod-02» (antes, simulación en producción).
- **Pendientes sin GO de producción:** confirmar en el buzón la copia de F001-60 (XML, PDF, CDR; sin duplicados) y
  F001-61 en la consulta de validez de SUNAT, ambos con acceso autorizado al navegador; el propietario decide por
  nombre a quién conceder `sales.fiscal.annul` (candidatos entregados por canal privado).
- **Primera pasada automática del resumen diario:** 2026-12-07 23:30 Lima, comprobada en su registro: rc=0, sin boletas
  ese día, el aviso de «25 horas» desapareció y las alertas no repitieron nada.

## PRODUCCIÓN (prod-02) — R20 `8d57a5a0` desde 2026-12-06 13:55 (Lima); esquema `0212_trade_in_photos`; sana
- El despliegue dejó `VERDICT_FAIL caddy`: falso positivo (307 transitorio del dominio público tras el recreado;
  después todo 200 y R20POST `fails=0`). Detalle en `02_ESTADO_ACTUAL.md`.
- **Vuelta atrás:** sólo de código, `backups/release-r20/rollback_r20_driver.sh`, hacia `release-6cc8080`. Necesita
  «GO vuelta atrás R20 a 6cc8080 prod-02». Pone Caddy con el bloqueo de anulaciones y se niega (código 6) si hay bajas
  o notas de boleta pendientes; ver el RUNBOOK del kit.
- **Programadores fiscales INSTALADOS desde 2026-12-07 (con sus GO del propietario; entrega de copias sin comprobar):**
  - Correo de copia configurado en Configuración (por el mismo PATCH auditado de la pantalla; sigue editable).
  - Programador del resumen diario instalado: `30 23 * * *` Lima, con su aviso horario (minuto 50). La primera pasada
    automática es la de esta noche: hasta comprobarla, el MASTER de guardia sigue revisando el resumen a mano cada día.
    Hasta esa primera pasada, el aviso horario escribe «ATENCIÓN resumen diario: ninguna pasada… en 25 horas» en
    `backups/healthcheck.log`: es esperado.
  - Programador de copias fiscales instalado: cada 5 minutos, con su aviso cada 15. No se envía el historial: sólo
    lo que SUNAT acepte después de configurar el correo.
  - Baja de cada uno, con su GO: `CRON_FISCAL_ACK=go-baja-programador-… sh backups/cron-fiscal/cron_fiscal.sh remove
    summary|copies`. Interruptores sin GO: `backups/FISCAL_SUMMARY_OFF`, `backups/SEND_FISCAL_COPIES_OFF`.
- **Acciones del propietario, en el panel (no consumen correlativos):**
  1. Conceder `sales.fiscal.annul` sólo a los administradores y vendedores autorizados, por nombre.
  2. ~~Crear `BC01` y `BD01`~~: creadas el 2026-12-07 con su GO.
  3. Nombrar titular y suplente del resumen diario (provisional: el MASTER de guardia).
- **GO pendientes, cada uno por separado:**
  1. (HECHO 2026-12-07: SMTP PASS, recepción sin confirmar) «GO reenvío copia F001-60 al correo de empresa prod-02»: la prueba real de entrega
     (`backups/cron-fiscal/resend_copy.py`, el mismo POST de la pantalla; en seco OK con XML, PDF y CDR). Hasta esa
     evidencia, la entrega de copias no se declara operativa.
  2. «GO alta alertas por correo prod-02»: `backups/cron-fiscal/alert_mail.sh` envía las líneas ATENCIÓN del
     healthcheck al correo de avisos de la empresa por el SMTP de la aplicación (el servidor no tiene MTA: `MAILTO`
     no serviría). En seco OK; sin repetir la misma línea antes de 6 horas; una falla del aviso no toca nada más.
  3. Purga de fotos de parte de pago: política del propietario (90 días para una evaluación anulada sin cotización
     aprobada; las que tuvieron cotización aprobada quedan excluidas; equipo recibido o caso en controversia,
     retenido; un plazo legal mayor prevalece) en preparación como PR; después, su GO de alta.
- **Próximo kit:** sustituir el sondeo público de Caddy tras el recreado por `kit-lessons/caddy_up_probe.sh` (local
  con `--resolve`, luego público; el 307 del borde ya no es «CADDY_DOWN», un Caddy que no sirve sigue siéndolo).

## (histórico) PRODUCCIÓN (prod-02) — R19 `6cc8080f` desde 2026-12-06 01:55 (Lima); esquema `0203_fiscal_mail_copy`; sana
- **Vuelta atrás:** sólo de código, `backups/release-r19/rollback_r19_driver.sh`, hacia `release-6df349d`. Necesita «GO vuelta atrás R19 a 6df349d prod-02».
- **Siguientes GO, cada uno por separado:**
  1. «GO recreado Caddy R19 prod-02»: `backups/release-r19/caddy_recreate_r19.sh`, con preflight OK.
  2. «GO alta programador resumen diario prod-02»: la línea de `deploy/crontab.example`, `30 23 * * *` en hora de Lima, con `FISCAL_SUMMARY_AUTO_ACK=resumen-diario-automatico-black-dog-store`.
  3. «GO alta programador copias fiscales prod-02».
- **Configuración:** escribir el correo de copia en Configuración › Copias fiscales por correo. Sin el programador de copias, las copias de boletas quedan pendientes y el monitoreo avisa.
- **Hasta que exista el programador:** el resumen diario se envía a mano, con `fiscal_daily_summary --apply` o desde la API.


## SUNAT PRODUCCIÓN ACTIVA (2026-12-05) — qué sigue
- **Estado:**
  - Consola en PRODUCCIÓN; interruptores de producción, consulta y G6 encendidos.
  - Credencial propia de la empresa en su versión 4 (usuario SOL secundario dedicado).
  - F001-60 aceptada. Siguientes números: F001-61 y B001-193.
- **Primera boleta real:** necesita una venta legítima y un GO ligado a ella.
  - Después, el resumen diario, también con su GO.
  - Mientras no se despliegue #497, se envía por la API (`admin/fiscal-summaries/`); desplegado, con `fiscal_daily_summary`. Runbook: `docs/runbook-resumen-diario.md`.
- **Release candidata con #496–#502** (incluye la migración `0203`):
  - Pasos: ensayo, kit con su MANIFEST y respaldo.
  - Necesita «GO despliegue <sha> prod-02».
- **Copia fiscal por correo:** después del despliegue, el propietario escribe el correo de copia en Configuración.
  - La tarea programada `send_fiscal_copies` necesita su propio GO.
  - Hasta entonces, las copias de boletas quedan pendientes y el monitoreo avisa.
- **Pendiente del propietario y del contador:** las preguntas del ADR de anulaciones (§13), sobre todo:
  - si el ticket entregado cuenta como «otorgado»;
  - quién ejecuta las anulaciones en producción.
  
  También las preguntas O-1 a O-7 y C-1 a C-10 del ADR de Trade-In v2.
- **Opcionales, cada uno con su GO:**
  - descartar el borrador BETA, que tiene el usuario principal;
  - quitar el usuario principal de la consola;
  - registrar el correo SEE en SOL.


## PRODUCCIÓN (prod-02) — R18.1 `6df349dc` desde 2026-12-04 21:57 (Lima); esquema `0201_fiscal_credential`; sana
R18.1 = R18 `c1f76641` + #493 (tasa del IGV en cada línea del Resumen Diario). Backend `sha256:a5c24316…`, frontend sin
cambios (`34e0810d…`). Vuelta atrás sólo de código a R18 (`release-c1f7664`) con
`backups/release-r181/rollback_r181_driver.sh` (GO propio fuera de un fallo del despliegue). Kit `backups/release-r181/`.

## SUNAT — 2026-12-05: una sola integración; credenciales existentes listas para copiar
| Punto | Estado |
|---|---|
| Credenciales de la consola (Integraciones › SUNAT) | Comprobadas en sólo lectura (06:45): certificado vigente hasta el 26/10/2029, no autofirmado, con el RUC de la empresa; empresa dueña del RUC. **No se vuelven a pedir.** |
| Migración a G6 (kit `backups/sunat-g6-import-r181/`) | Ensayo sobre copia aislada PASS (08:03, evidencia `backups/sunat-g6-import-rehearsal-r181-20261205-080409/`): borradores BETA y PRODUCCIÓN creados y comprobados; reintento sin escrituras; en la copia la versión de PRODUCCIÓN se activa y la emisión usa exactamente ese certificado; preflight de producción GO. **Espera GO.** |
| #495 SUNAT-UNIFY-01 | Fusionado `e354629f`; sin desplegar; no hace falta para activar |
| Evidencia BETA R18.1 | PASS (2026-12-04 23:03) |
| Ensayo de activación R18.1 | PASS (2026-12-05 00:03) |
| Series de PRODUCCIÓN | F001=60, B001=193, FC01=1, FD01=1, activas, sin usar |
| Preflight PRODUCCIÓN | NO-GO sólo por interruptor de producción y consulta de CDR apagados |

**GO siguientes, en orden (cada uno separado):**
1. «GO migración credenciales SUNAT black-dog-store incluye borrador de producción» → `G6_IMPORT_ACK=go-migracion-credenciales-sunat-black-dog-store-incluye-produccion sh backups/sunat-g6-import-r181/g6_import_r181.sh apply` (minuto :03; sólo borradores).
2. «GO interruptor SUNAT producción prod-02» → `sunat_switch_on.sh` (kit r181).
3. «GO activación credenciales SUNAT producción black-dog-store» → el MASTER activa el borrador de PRODUCCIÓN en el panel (`PRODUCCION <RUC>`).
4. «GO interruptor G6 credenciales» → `g6_switch_on.sh`.
5. «GO activación SUNAT producción black-dog-store» → consola a PRODUCCIÓN (fuera de horario de ventas).
6. «GO primera emisión real black-dog-store» (propuesto) → una factura y una boleta de ventas legítimas.

**Pendiente del propietario:** confirmar en SOL que el sistema anterior no usaba un OSE (si lo usaba, darlo de baja),
afiliación SEE – Del contribuyente, usuario SOL secundario con perfil de envío, certificado registrado en SOL;
confirmaciones del contador (IGV, redondeo, contingencia, responsable del Resumen Diario).

## (histórico) SUNAT — estado al 2026-12-04 23:05
| Punto | Estado |
|---|---|
| Evidencia BETA R18 (18:03) | Facturas, NC, ND y Comunicación de Baja aceptadas por SUNAT BETA; **Resumen Diario rechazado 2992** (faltaba `cbc:Percent`). Causa de R18.1 |
| Evidencia BETA R18.1 (23:03), «GO evidencia BETA R18.1 copia aislada» | **PASS**: 4 facturas, NC, ND, Resumen Diario (código 0, CDR) y Baja (código 0, CDR) aceptados; numeración sin huecos; idempotencia; C3b. Credenciales de prueba de SUNAT y certificado desechable; XML/CDR cifrados (32 archivos). `backups/sunat-beta-evidence-r18-20261204-230436/` |
| Ensayo de activación (copia sin red) | PASS sobre R18 (19:04); repetición sobre R18.1 con las series reales programada a las 00:03 |
| Series de PRODUCCIÓN | **Creadas** el 2026-12-04 ~22:50 por pedido del propietario («toma el control y cámbialo»), desde su sesión MASTER: F001=60, B001=193, FC01=1, FD01=1, empresa, activas. Verificadas en la base; 4 `fiscal_series_created` en auditoría; 0 comprobantes |
| NV-300 | **Aplicado** 2026-12-04 20:03 (backup `db-20261204-200319`): la próxima nota de venta es NV-000300 |
| G6 | Apagado; 0 credenciales por empresa. Scripts del interruptor G6 en preparación |
| Preflight PRODUCCIÓN | NO-GO sólo por: interruptor apagado y consulta de CDR apagada (las series ya existen) |

Kit SUNAT vigente: `backups/sunat-activation-r181/` (fijado a R18.1). Hallazgo del kit corregido: la regla de «minuto
tranquilo» no encontraba ninguno con la crontab real; ahora sólo el :03 de cada hora.

**Pendiente del propietario:** confirmar en SOL que el sistema anterior no usaba un OSE (si lo usaba, darlo de baja),
afiliación SEE – Del contribuyente, usuario SOL secundario con perfil de envío, certificado registrado en SOL;
confirmaciones del contador.
**GO siguientes, en orden:** «GO migración credenciales SUNAT black-dog-store» → (versión PRODUCCIÓN propia) → «GO
interruptor SUNAT producción prod-02» → «GO activación credenciales SUNAT producción black-dog-store» + «GO interruptor G6
credenciales» → «GO activación SUNAT producción black-dog-store» → «GO primera emisión real black-dog-store» (propuesto).

## (histórico, antes de R18.1 y de las series) SUNAT tras R18 (2026-12-04) — evidencia BETA autorizada, ensayo de activación, series, NV-300
Decisiones del propietario del 2026-12-04 («GO BETA R18 Y DECISIONES DE ACTIVACIÓN SUNAT»), resumidas en
[docs/sunat-series-g6-pausa-r18.md](sunat-series-g6-pausa-r18.md): series, orden de G6, pausa y primera emisión.

- **GO dado: «GO evidencia BETA R18 copia aislada».** El diagnóstico mostró que la consola guarda el usuario SOL real y
  el certificado real; el kit `backups/sunat-activation-r18/` se cambió para que la copia use las credenciales de prueba
  de SUNAT (`RUC+MODDATOS` / `MODDATOS`) y un certificado autofirmado desechable, comprobados antes de que exista la
  salida de red. XML firmados, CDR e intentos se guardan cifrados (CMS AES-256) para una clave que no está en el
  servidor; en claro sólo en RAM. Revisión independiente sin bloqueos; pruebas 142/142; ensayo Docker 26/26. MANIFEST
  `abef455c…`. Ejecución programada por `backups/sunat-beta-waiter.sh` en la franja sin ventas (01:00–07:59, nunca
  03:xx); log `backups/sunat-beta-evidence.log`. **Resultado: pendiente** (se registra aquí cuando termine).
- **Ensayo de activación sobre copia sin red** (`backups/sunat-activation-rehearsal-r18/`, MANIFEST `78a0c8e8…`):
  series de producción F001=60, B001=193, FC01/FD01=1; borrador BETA desde la instalación; versión PRODUCCIÓN propia
  verificada; su activación se niega con el interruptor apagado y funciona encendido; con G6 las credenciales salen de
  la versión propia; consola a PRODUCCIÓN; pausa; apagado falla cerrado. Ningún comprobante creado. Docker en el Mac
  rc=0; revisión sin bloqueos. Programado tras la evidencia BETA (`backups/sunat-activation-rehearsal-waiter.sh`).
  **Resultado: pendiente.**
- **Series (dato del propietario):** F001 sigue en **60**, B001 en **193** (el sistema anterior ya no emite); notas de
  crédito y débito desde 1. El propietario confirmó las comprobaciones en SUNAT (F001-59 y B001-192 últimos emitidos;
  el sistema anterior no vuelve a usarlas; boletas hasta B001-192 informadas). Las crea el MASTER en el panel. Guía
  visual (PDF privado, fuera de git).
- **Notas de venta internas:** el propietario quiere continuar en **NV-000300** (hoy NV-000014). El panel lo bloquea
  tras la primera emisión. Script `backups/nv300/nv300_set.py` (sólo avanza, bajo el candado de fila, con auditoría)
  probado en local; **espera «GO correlativo notas de venta NV-300 prod-02»** y el acceso SSH.
- **#491 FUSIONADO (`b7991a49`), sin desplegar:** un CONNECT rechazado por el proxy de salida (403/407…) es «no
  enviado»; cualquier otra forma sigue `submission_unknown`. Para una release futura.
- **Acceso:** desde el 2026-12-04 ~11:00 el acceso SSH (puerto 22) a prod-02 no responde: cambió la IP pública del Mac y el firewall de
  Lightsail sólo admite la IP del propietario. Los esperadores corren en el servidor igual.
- **Producción sin cambios:** interruptores apagados, G6 apagado, 0 credenciales por empresa, 0 series.

## (histórico) PRODUCCIÓN (prod-02) — R18 `c1f76641` desde 2026-12-04 04:10:34 (Lima, cambio de imágenes; despliegue terminado 04:12:40), esquema `0201_fiscal_credential`; sana
Imágenes `rc-c1f7664` (backend `sha256:91dfe84e…`, frontend `sha256:34e0810d…`). Vuelta atrás sólo de código preparada
hacia R17 `d9500293` (`release-d950029`) con `backups/release-r18/rollback_r18_driver.sh` (reintenta si el candado está
ocupado; detiene el backend de R18, desmarca con `fiscal_submission_unknown --unmark --apply` y arranca R17; el esquema
queda en 0201, que R17 lee sin problema — ensayado). Fuera de un fallo del despliegue, esa vuelta atrás de código
necesita su propio GO («GO vuelta atrás R18 a d950029 prod-02», nombre del RUNBOOK). La vuelta atrás de esquema
0201→0199 (`rollback_r18_schema.sh`) sólo corre con R17 ya en marcha (después de la de código), necesita su propio GO
(«GO vuelta atrás esquema 0201 prod-02») y se niega mientras haya credenciales con secretos, CDR descartados, tickets
impresos de cotizaciones o de parte de pago (incluidos los cancelados: casi seguro en producción) o filas de historial
de credenciales sin `R18_SCHEMA_DROP_ACK=drop-fiscal-g5-g6`. Kit `backups/release-r18/`, `RUNBOOK-r18-prod02.md`.

## R18 DESPLEGADA (2026-12-04) — «GO despliegue c1f7664 prod-02»
Candidata `c1f7664140115b6b2bc975939fa366e1098165cf`: SUNAT C3b (#476, ambiente explícito y guardas BETA↔PRODUCCIÓN),
G5 (#467, migración `0200_fiscal_submission_unknown`, envíos inciertos y código 1033) y G6-1 (#478, migración
`0201_fiscal_credential`, credenciales por empresa con el interruptor `FISCAL_COMPANY_CREDENTIALS_ENABLED` apagado), más
#482 (prueba). Ejecutor: Claude (sesión principal), bajo `backups/ops/prod_lock.sh`. GO escrito por el propietario el
2026-12-04 03:12; lanzado en la primera ventana válida (03:10–03:59 está prohibido).

| Paso | Fecha y hora (Lima) | Resultado |
|---|---|---|
| Compilación `rc-c1f7664` | 2026-12-04 00:02–00:04 | Bajo el candado; ids fijados con `pin_r18.sh --from-docker`; kit revisado por un revisor independiente (5 hallazgos importantes corregidos) |
| Ensayo 1 | 00:04–00:43 | `fails=3`, todos del kit (aviso W001 de migraciones pendientes antes de migrar; la sonda R14 SCAN-REAL registra una venta en la empresa propia de la copia; la vuelta atrás borra la tabla de credenciales a propósito). Guardado en `release-r18-try1/` |
| Ensayo 2 | 00:48–01:26 | `R18_REHEARSAL_DONE fails=0`: migración 0199→0201 en 9,7 s; chequeo limpio después; R17 lee 0200 y 0201; vuelta atrás de esquema 7,1 s con sus negativas; 47 sondas R18 y R14–R17 OK; ninguna empresa real tocada |
| Preflights (sólo lectura) | 01:27–01:29 | `PREFLIGHT OK` (plan exactamente 0200, 0201; sin RUC duplicados), `ROLLBACK PREFLIGHT OK`, esquema «nada que hacer» |
| Despliegue | lanzado 04:09:13; migración 15 s al primer intento; cambio 04:10:34; fin 04:12:40 | `D_DONE fails=0`, `D_END rc=0`. Backup previo `backups/db-20261204-040958.sql.gz`. `fiscal_submission_unknown --mark`: 0. Postura fiscal igual (interruptores apagados, consola BETA desactivada); 0 credenciales y 0 permisos de credenciales concedidos; Kardex, IMEI #22/#23 y notas sin cambios; `VERDICT edges unchanged (routing, caddy, crm, crontab)`; 0 errores. Log `backups/d-r18-go.log` |
| R18POST | 04:13–04:20 y 04:28–04:34 | Primer intento `fails=1`: la sonda G5 dejaba stock sintético sin Kardex en la tienda de prueba (sólo en la copia; el Kardex real salió limpio). Sonda corregida (MANIFEST `11b204a1…`); segundo intento `R18POST_DONE fails=0`, «PRODUCTION UNCHANGED: yes». Logs en `backups/release-r18/` (`r18post-try1/` el primero) |
| Diagnóstico SUNAT (sólo lectura) | 04:21 (entre los dos intentos de R18POST) | `backups/sunat-activation/diag-20261204-r18.log`: una empresa emisora con su RUC; certificado válido hasta 26/10/2029; 0 documentos; producción NO-GO sólo por el interruptor apagado y la falta de series de producción (tampoco hay series BETA). El kit de activación sigue fijado a R16: hay que readaptarlo a R18 antes de usarlo |

## R17 (2026-12-03 → 2026-12-04) — «GO despliegue d950029 prod-02»; ahora destino de la vuelta atrás de R18
Candidata `d9500293b051f07ff84b5a478de9903b01ab07bf` (parte de pago fases 5c, 6, 7 y 8; #469, #471–#474). Sin
migraciones (esquema sigue en 0199), sin cambios en `deploy/`, compose ni archivos de compilación; 69 archivos.
Autorización del propietario del 2026-11-30 para compilar y ensayar; GO de despliegue escrito por el propietario el
2026-12-03. Ejecutor: Claude (sesión principal), bajo `backups/ops/prod_lock.sh` (`LOCK_TAKEN` y `LOCK_RELEASED rc=0` en el log). Kit `backups/release-r17/`,
`RUNBOOK-r17-prod02.md`.

| Paso | Fecha y hora (Lima) | Resultado |
|---|---|---|
| Compilación `rc-d950029` | 2026-11-30 13:08–13:10 | Bajo el candado; backend `sha256:8093e588…`, frontend `sha256:4f8b0c13…`; etiquetas de producción sin tocar. Ids fijados con `pin_r17.sh --from-docker` (69 archivos, diff de `deploy/` vacío) |
| Ensayo | 2026-11-30 13:11–13:42 | `R17_REHEARSAL_DONE fails=0`: plan de migración vacío con los dos códigos; 568 pruebas focales en la imagen OK; sondas R14–R17; simulación de stock 19/19; vuelta atrás de código a R16 en la misma copia; copia de identidad igual antes y después |
| Preflights (sólo lectura) | 2026-11-30 13:44–13:45 | `PREFLIGHT OK` y `ROLLBACK PREFLIGHT OK` (destino `release-fc8a938`) |
| Preflights repetidos (sólo lectura) | 2026-12-03 16:01:55–16:03:44 | Antes de lanzar: kit igual a su MANIFEST, candado libre, `PREFLIGHT OK` (`migrate --plan` vacío, `makemigrations --check` sin cambios, `ROUTES_UNEXPECTED 0`, despliegue permitido por la ventana) y `ROLLBACK PREFLIGHT OK` (0/0 cotizaciones emitidas). Logs `r17-preflight-20261203.log`, `r17-rollback-preflight-20261203.log` |
| Despliegue | 2026-12-03, lanzado 16:09:00; cambio de imágenes 16:09:49; fin 16:11:41 | `D_DONE fails=0`, `D_END rc=0`. Backup previo `backups/db-20261203-160939.sql.gz`. Plan de migración vacío; sólo backend y frontend recreados, sanos ~12 s después del cambio; huella de datos igual antes y después; postura fiscal igual (BETA=GO, producción=NO-GO como antes, con el interruptor apagado entre las causas); `deploy/preflight.py` idéntico; 0 errores desde el cambio. 0 capacidades de parte de pago concedidas; cron `expire_trade_in_quotes` NO instalado (0 líneas antes y después); `VERDICT edges unchanged (routing, caddy, crm, crontab)`. Log `backups/d-r17-go.log` |
| R17POST | 2026-12-03 16:12–16:19 | `R17POST_DONE fails=0`. Escrituras sólo en copias desechables: sondas R14, R15, R16 y R17 OK, simulación de stock 19/19, humo profundo, escaneo, listas de proveedor y comprobación cruzada OK; copia de identidad sin cambios. `PRODUCTION UNCHANGED (… routing, Caddy, CRM, crontab, tags): yes`. Después: HEAD `d9500293`, imágenes `rc-d950029`, esquema 0199, candado libre. Log `backups/release-r17/r17post-run.log` |

Cómo se lanzó: la sesión principal con `/tmp/d_deploy_r17.sh` desacoplado, en las ventanas :54–:58 o :09–:13
(nunca :30–:50 ni 03:10–03:59). Vuelta atrás: sólo de código, `rollback_r17_code.sh` hacia R16 (los QR impresos de
parte de pago responderían 404 con R16; `rollback_r17_code.sh --preflight` contó 0/0 emitidas el 2026-12-03 16:03 y GUARDS `issued_quotes=0/0` a las 16:09:32). Después, R17POST (`r17post_driver.sh`). El despliegue no
concede capacidades de parte de pago ni instala el cron `expire_trade_in_quotes`: cada cosa con su propio GO.

## R16 DESPLEGADA (2026-11-29) — «GO despliegue fc8a938 prod-02»
Ejecutor: Claude (sesión principal), bajo `backups/ops/prod_lock.sh`. El GO, con ese texto y ese SHA, llegó por escrito antes del ensayo, condicionado
a un ensayo sin fallos, migraciones exactas, preflight, backup, candado, vuelta atrás ensayada, ventana y SUNAT apagado; se
usó sólo después de comprobar todas esas condiciones.

| Paso | Hora (Lima) | Resultado |
|---|---|---|
| Compilación `rc-fc8a938` | 07:54–07:56 | Bajo el candado; sólo etiqueta `rc-fc8a938`; R15 sin tocar. Ids fijados con `pin_r16.sh --from-docker`; kit de 32 archivos con MANIFEST verificado en el servidor y en local |
| Ensayo 1 | 07:57–08:31 | `fails=1`: una prueba de `store.test_preflight` arranca Django en un subproceso desde `ROOT/backend`, carpeta que no existe dentro de la imagen; ese error tumbó el ejecutor paralelo de pruebas y la tanda terminó sin resumen. Fallo del montaje del ensayo, no de la release. Logs `r16-rehearsal-try1.log`, `r16-tests-full-try1.log` |
| Corrección del kit | 08:31 | `r16_rehearse.sh` monta `backend/` del mismo SHA (de sólo lectura) en `/backend`. El SHA, las imágenes y `d_deploy_r16.sh` no cambian |
| Ensayo 2 | 08:32–09:06 | `R16_REHEARSAL_DONE fails=0`: 639 pruebas en la imagen OK; candado retenido aborta sin aplicar; migración 0194–0199 en 45 s; intento cortado a medias deja 0198 y R15 sigue sano en esa hoja; vuelta atrás y vuelta adelante; datos idénticos con los dos códigos; SUNAT nunca en producción |
| Preflights (sólo lectura) | 09:06–09:08 | `PREFLIGHT OK` (plan = exactamente 0194…0199; `fiscal_preflight` beta=GO, production=NO-GO por el interruptor) y `ROLLBACK PREFLIGHT OK` (`plain_rollback=yes`) |
| Despliegue | lanzado 09:08:12; sanos 09:09:59; fin 09:11:24 | Backup previo `db-20261129-090851` (+ evidencias, 17 archivos); migrado al primer intento (39 s); imágenes ensayadas en marcha; entorno fiscal sin tocar; 0 capacidades de parte de pago concedidas; cron `expire_trade_in_quotes` NO instalado; Caddy, CRM, crontab y enrutamiento sin cambios. Log `backups/d-r16-go.log` |
| R16POST | 09:11–09:19 | `R16POST_DONE fails=0`. Escrituras sólo en copias desechables: sondas R14 75 OK, R15 71 OK, sondas R16 (puerta SUNAT, caja BETA), simulación 19/19, humo 32/32, escaneo y listas de proveedor sin romper Kardex. Producción después: HEAD, imágenes, esquema, IMEI #22/#23, notas `c2be046bf7bce2d8`, Caddy, CRM y crontab sin cambios. Log `backups/release-r16/r16post-run.log` |

## SUNAT REAL — preparado, NO activado
> **Estado al 2026-12-04:** R18 está desplegada (ver arriba, diagnóstico del 2026-12-04). Siguen: series de producción
> (las crea el propietario), evidencia BETA con la imagen de R18 en copia aislada (GO propuesto «GO evidencia BETA R18
> copia aislada»), borrador de las credenciales propias (P4 pasos 6–9; GO propuesto «GO migración credenciales SUNAT
> black-dog-store», como en el ADR de G6-2), readaptar y revisar el kit de activación a R18, y después los GO de
> activación e interruptor. El diagnóstico y el «Orden de activación» que siguen son de R16: el orden queda sustituido
> por esta nota (el paso 3 se hace con la imagen de R18 y antes de la activación va el borrador de credenciales). Lista completa de GO separados en «DECISIONES
> DEFINITIVAS DEL PROPIETARIO».

Diagnóstico de sólo lectura tras R16 (`backups/sunat-activation/fiscal_diag_ro.sh`, log `diag-20261129.log`):
- Empresa activa con RUC, única emisora de ese RUC; la consola usa el mismo RUC.
- Usuario y clave SOL presentes; certificado válido del 27/10/2026 al 26/10/2029, RUC en el sujeto, no autofirmado.
- Consola en BETA, desactivada; `FISCAL_PRODUCTION_ENABLED` y `FISCAL_CONSULT_ENABLED` ausentes (apagados); 0 series;
  0 comprobantes; cola BETA vacía.
- `fiscal_preflight --target production`: **NO-GO** por (1) interruptor apagado, (2) consulta de CDR apagada y
  (3) **ninguna serie de factura de producción**.

Lo que el sistema no puede comprobar y atestigua el propietario: alta como emisor electrónico (SEE-Del contribuyente),
usuario SOL secundario con perfil de envío, certificado registrado en SOL, acta del contador, procedimiento de
contingencia y persona y hora para el Resumen Diario manual (hasta el envío programado, «SUNAT C3b, siguientes»).

Orden de activación (`docs/sunat-estado-2026-11.md` §6.1; kit `backups/sunat-activation/`, preparado y revisado por un
agente revisor distinto del autor; sin uso todavía):
1. **Propietario:** confirmar por escrito los puntos de arriba.
2. **Propietario (MASTER):** crear en Configuración › Integraciones › Series fiscales, ambiente PRODUCCIÓN, la serie de
   factura (`F…`) y la de boleta (`B…`), y las de notas que vaya a usar, con los nombres que él decida y primer número 1
   (§6 fila 8).
3. **Evidencia BETA sobre R16** (§6 fila 9 y §6.1 paso 3): factura, NC, ND, RC y RA aceptados en BETA con sus CDR,
   con `fiscal_beta_smoke`. Necesita series BETA (hoy no hay ninguna) y su **propio GO para tocar BETA**. Propuesta:
   hacerla sobre una **copia aislada** de producción con la imagen de R16, para no dejar pedidos ni comprobantes de
   prueba en la base de producción (el comando persiste lo que crea); nombre de GO propuesto, por aceptar:
   «GO evidencia BETA R16 copia aislada».
4. **GO del propietario:** «GO activación SUNAT producción black-dog-store».
5. **GO del operador para el interruptor** (§6.1 paso 5 sólo dice «su propio GO posterior»; nombre propuesto, por
   aceptar: «GO interruptor SUNAT producción prod-02»). Antes, revisar la cola BETA pendiente (§6.1 paso 5.2; hoy
   vacía). `sunat_switch_on.sh`: backup verificado, edición atómica de las dos líneas, recrea sólo el backend con la
   misma imagen, exige `fiscal_preflight --target production` = GO y, si algo falla, deja el entorno como estaba.
6. **Propietario (MASTER):** consola → PRODUCCIÓN, «Probar», «Activar» escribiendo `PRODUCCION <RUC>`.
7. Primera factura de una **venta real**: CDR 0, verificación en la consulta de validez de SUNAT, XML, CDR y hash
   guardados; nunca reemitir ante una respuesta incierta.

Nada de esto se hace sin su GO. No se crean ventas ficticias ni comprobantes de prueba en producción.

## STOCK REAL — kit R17 OBSOLETO (producción ya es R18): readaptar a R18 y reensayar · después archivos, aprobación y «GO carga stock real prod-02»
Kit `backups/stockreal-preview-r17/` (acepta sólo R17 `d9500293`), ensayado el 2026-12-03 16:27–16:30 con archivos
sintéticos: `VALIDATE_DONE mismatches=0`, producción sin cambios. **R18 ya está desplegada (2026-12-04):** el kit R17
hay que readaptarlo a R18 y reensayarlo antes de cualquier carga. Desde #486 (fusionado, sin desplegar), una fila cuyo
«Defectos», «Accesorios» o «Detalles» lleve un número con forma de IMEI es un error de fila. Carpetas privadas
`backups/stock-real-inbox/` e `backups/stock-real-inbox-existente/`, vacías. Manual visual oficial de inventario V1
entregado al propietario el 2026-12-04 (fuera del repositorio).

## EN DESARROLLO
- **Parte de pago fases 5c–8** (desplegadas con R17 el 2026-12-03; la fase 8 son pruebas y CI; sin capacidades
  concedidas ni cron; V1–V7 y D1–D12 abiertas):
  - Fase 6 (#469 `2766bb2b`): pantallas de tarifario, reglas y configuración.
  - Fase 5c (#471): página pública del QR (`/cotizacion-equipo/[token]`), sin importes, equipo, IMEI ni cliente.
  - Fase 7 (#472 `7c86a5db`): evaluación guiada en 5 pasos (`/admin/trade-in/assessments/new`) y cotizaciones de
    recepción (`/admin/trade-in/quotes`). Nada recibe, paga, abona ni mueve stock.
  - Fase 8 (#473 `a69b0436`): pruebas Playwright de extremo a extremo (Chromium y WebKit, 7 escenarios) y un trabajo
    de CI nuevo `e2e-trade-in.yml` (6 min en la ejecución de #473; corre en PR y en push a `master`
    que tocan `backend/**` o `frontend/app/**`).
  - Decisiones V1–V7 (ADR §13) y D1–D12 abiertas; sin ellas no hay liquidación real.
- **Fusionado en `master`, SIN DESPLEGAR (cada uno con su release y su GO):**
  - **#483 SUNAT 1033 revisión administrativa** (`0e0821dc`, migración `0202_fiscal_administrative_review`,
    recrear Caddy en su release): registro sólo-añadir del MASTER con evidencia del contador; nunca cambia el estado
    fiscal ni quita el NO-GO; historial completo sólo MASTER, resumen para `sales.fiscal.view` (decisiones P1–P4 del
    2026-12-03).
  - **#486 seminuevos** (`a91951cf`, sin migraciones) y su auditoría #487: textos públicos sin IMEI/serie, fotos desde
    el móvil; decisiones D-USED-1..6 abiertas.
  - **#484 inventario de fotos** (`2b5f7fff`) y **#485 catálogo por color** (`49edb43a`): comando/SQL de sólo lectura; chips con la
    regla del servidor; deslizar la foto.
  - **#479 ADR G6-2** (sólo diseño; Q1–Q16 abiertas).
- **En revisión:** #489 (bloqueo de portadas sin licencia en todas las superficies; cierra también el truco de una
  dirección externa con la ruta de una foto propia) y #488 (documentación de la auditoría del catálogo). Al desplegar
  #489 dejan de verse las 127 portadas externas actuales (cdn de Apple, images.openai.com, otros) hasta sustituirlas por
  fotos autorizadas.
- **SUNAT C3b, siguientes:** envío programado de facturas y Resumen Diario con alertas; `AddressTypeCode`
  (migración); releer las reglas de validación de SUNAT (xlsx); contrato de integración de la app móvil (backend ya fusionado y desplegado con R18; pendiente).
- **Cron horario `expire_trade_in_quotes`:** necesita su propio GO (`docs/despliegue-produccion.md` §6.1.3f).

## DECISIONES FISCALES DEL PROPIETARIO (2026-11-30) — C3b y plan R18
- **D1:** «Emitir» sobre un pedido pagado muestra empresa, RUC, ambiente, tipo de documento, serie y estado de
  habilitación, y exige confirmar el ambiente; en PRODUCCIÓN, confirmación expresa de emisión real; en BETA, aviso de
  que no tiene validez tributaria. El servidor vuelve a verificar dentro de la operación (409 de C3b); nunca un cambio
  silencioso de ambiente. Implementado en #476 (desplegado con R18, 2026-12-04).
- **D2:** G6 (identidad y credenciales fiscales por empresa) es prioridad de R18: SOL, certificado, proveedor y series
  por empresa, secretos cifrados, permisos, auditoría, rotación, errores sin datos sensibles. Sin migrar credenciales
  reales automáticamente; el mecanismo actual se conserva hasta verificar la migración. Si necesita migraciones, van en
  una release propia con su kit. Mientras tanto, ninguna otra empresa emite con la identidad de Black Dog Store. G6-1
  en #478 (ADR `docs/adr-g6-fiscal-credentials-per-company.md`); G6-2 en #479.
- **D3:** antes de fusionar C3b, pruebas de navegador (Chromium y WebKit): caja, conversión de cotización y «Emitir»
  con cambio de ambiente en los dos sentidos, 409 comprensible, reversión de la venta nueva, venta pagada intacta, sin
  correlativos duplicados, reintentos con la misma identidad fiscal, aislamiento entre empresas.
- **D4:** R17 congelada en `d9500293`; #476 no se fusiona mientras R17 esté pendiente. Cumplida: R17 desplegada el
  2026-12-03.
- **D5:** después de R17: C3b y G6 en la candidata R18 con revisión, CI, ensayo, preflight y vuelta atrás; SUNAT
  producción sigue sin activar.

## DECISIONES DEFINITIVAS DEL PROPIETARIO (2026-11-30) — G6, C3b y continuidad R17/R18
- **P1 Gestión:** el MASTER gestiona las credenciales fiscales de las empresas y puede conceder una a una
  `sales.fiscal.credentials.view` y `.manage` al responsable fiscal designado. Nunca automáticamente a roles, presets
  ni administradores existentes. Aislamiento por empresa y capacidad explícita.
- **P2 Producción:** en G6-1 sólo el MASTER activa, revoca o descarta credenciales de PRODUCCIÓN. La delegación con
  aprobación reforzada y auditoría se diseña en G6-2. #478 no amplía permisos productivos sin una revisión específica.
- **P3 Rotación:** al rotar se destruyen los secretos anteriores; se conservan historial, metadatos, huella y
  responsables; el historial nunca guarda valores secretos recuperables. Validar exhaustivamente la versión nueva
  antes de rotar. Recuperación sólo por backup cifrado de acceso restringido,
  sin restauración automática ni secretos en la aplicación.
- **P4 Migración de Black Dog Store:** no ahora. Cumplidos (1)–(3) el 2026-12-04; el diagnóstico de sólo lectura de las 04:21
  cubre parte de (5). Orden: (1) desplegar R17; (2) integrar y ensayar R18 con G6-1;
  (3) desplegar R18 con el interruptor nuevo apagado; (4) comprobar el flujo fiscal anterior; (5) diagnóstico de
  credenciales y entorno; (6) preparar la migración de las credenciales actuales a un borrador de Black Dog Store (con su GO de migración de
  secretos); (7) validar ese
  borrador; (8) GO específico para activar sus credenciales propias; (9) verificar que no cambian el RUC, el
  certificado autorizado, las series ni la identidad fiscal de los documentos. Sin autorización propia no se activa G6
  ni se migran secretos; ningún comprobante real hasta cumplir los requisitos de producción.
- **P5 G6-2:** aprobada como fase aparte (interruptor, ambiente y pausa por empresa; estado y diagnóstico; series y
  credenciales propias; concurrencia; auditoría; permisos; idempotencia), con interruptor global como defensa
  adicional, ADR propio (#479) y pruebas multiempresa. No entra en la candidata R18 sin revisión, estimación y
  ensayo nuevos.
- **P6 RUC único:** dos empresas emisoras activas no pueden usar el mismo RUC en una instalación. Auditoría previa de
  sólo lectura en prod-02 (2026-11-30): una empresa con RUC, ningún duplicado. Nunca modificar, fusionar ni
  desactivar registros históricos automáticamente; validación transaccional y restricción de base de datos; errores
  sin datos de la otra empresa.
- **P7 Proveedor:** emisión directa SUNAT primero; PSE y OSE a futuro; se conserva la abstracción de proveedor; sin
  adaptadores ficticios.
- **C3b ambiente explícito:** toda emisión nueva fija BETA o PRODUCCIÓN; en BETA tampoco se asume; en PRODUCCIÓN,
  confirmación expresa del ambiente y los datos fiscales; 409 si el ambiente cambia entre confirmación y emisión;
  una venta nueva no confirmada se revierte entera cuando corresponda; una venta ya pagada se conserva y sólo se
  rechaza la emisión; sin documentos, pagos ni movimientos duplicados.
- **Caja móvil:** hasta adaptarla, notas internas según sus permisos; ningún comprobante sin ambiente confirmado; la
  ausencia de ambiente nunca autoriza BETA; flujos no fiscales compatibles; errores claros y documentados. Contrato de
  integración (con capacidades y pruebas de regresión) después de fusionar el backend, sin anticipar rutas ni campos no fusionados.
- **Pruebas obligatorias** (E2E): caja con ambiente fijado; cambio concurrente en los dos sentidos; conversión de
  cotización; emisión de pedido pagado; 409; reintentos idempotentes; falta de ambiente; notas internas móviles;
  permisos fiscales; rotación y revocación; aislamiento por empresa; RUC duplicado; recuperación ante errores; panel
  G6 en navegador de escritorio y móvil. Nunca con credenciales reales fuera de un procedimiento autorizado.
- **Orden:** R17 congelada en `d9500293` → volver a verificar ensayo y producción → GO de despliegue (sin GO no se
  despliega) → R17POST → #476, #467 y #478 → migraciones 0200/0201 sin ramas divergentes → pruebas, revisión y CI → candidata R18 con SHA, imágenes, backup, ensayo y vuelta atrás → GO de
  despliegue R18 → después, activación controlada de credenciales propias y SUNAT real. Cumplido hasta el despliegue de
  R18 (2026-12-04).
- **GO separados**, ninguno sustituye a otro: despliegue; migración de secretos; interruptor G6; activación SUNAT
  producción; interruptor productivo SUNAT; emisión de comprobantes reales.

## PREGUNTAS ABIERTAS PARA EL PROPIETARIO (ninguna bloqueó R18)
- C3b (#476): la confirmación expresa en PRODUCCIÓN (decidida para toda emisión nueva) se aplica en caja y
  conversión de cotización con una casilla que deja «Cobrar» desactivado hasta marcarla, igual que en «Emitir».
  ¿Basta esa forma (casilla), o se prefiere escribir un texto como en la consola?
- G5 (#467): un documento con resultado incierto que SUNAT dice no tener (`not_available`) queda incierto; no hay
  acción manual «confirmar que no llegó y permitir reenviar» (sería tratar lo incierto como rechazo). ¿Se diseña un
  procedimiento con aprobación, o se resuelve fuera del sistema? En BETA no hay servicio de consulta.
- G6-2 (#479): preguntas Q1–Q16 del ADR §19.
- Escaneo: D-SCAN-2 (si el escaneo registra como entrada de compra) y la prueba en iPad o Android de que el teclado no
  aparece al escanear. D-SCAN-1, D-SCAN-3 y D-SCAN-4 están decididos (2026-11-27, `docs/adr-scan-to-stock.md` §5).
- Selector: valores fijados por el texto de la lista, colores marcados a mano, piezas que nombran otro modelo, límite
  de 40 palabras.
- Cargas (#434): si `public_notes` y `cosmetic_grade` cuentan como términos comerciales; si un almacenero ve el precio
  actual de la variante en su vista previa.
- Parte de pago: V1–V7 (ADR §13), D1–D12; si «Configuración» debe verse también con sólo `tariff.manage` o aprobar
  (hoy se ve con cualquier `sales.tradein.*` y explica que no puede leer nada).
- Parte de pago, fase 5c: si la página pública muestra número y revisión (hoy sí), sin importes; «Reemplazada» al
  revisar; «Anulada» nunca se muestra.
- Parte de pago, fase 7: (1) el selector de equipo del catálogo pide `products.view`; sin él, sólo búsqueda en el
  tarifario (darlo con `sales.tradein.value` exige un acceso nuevo); (2) un bloqueo marcado no se puede deshacer en la
  pantalla, pero el servidor aún lo permite mientras la comprobación del equipo esté abierta (queda auditado): ¿hacerlo
  definitivo en el servidor?; (3) el campo «procedencia» del ADR §3.4 no existe (necesita migración); (4) notas y fotos
  por respuesta sin endpoint (fotos con identificadores esperan D6); (5) parte de pago contra una cotización de venta:
  el servidor la acepta, la pantalla sólo ofrece elegir un producto.
- Parte de pago, fase 8: mantener o quitar el trabajo de CI `e2e-trade-in.yml`; una ejecución manual deja en esa base
  dos empresas de prueba desactivadas con sus cotizaciones (la base protege las emitidas). Sin verificar: el flujo de
  evaluación y cotizaciones entre 360 y 768 px (la página pública se revisó a 320, 390, 768 y 1280 px en #471) e
  impresión real.

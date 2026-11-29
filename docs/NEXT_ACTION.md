# NEXT ACTION — 2026-11-29 (tarde)

## PRODUCCIÓN (prod-02) — R16 `fc8a9384` desde 2026-11-29 09:11 (Lima), esquema `0199_trade_in_quote_print`; sana
Imágenes `release-fc8a938` (backend `4f43cc6d…`, frontend `fa156dfe…`). Vuelta atrás de código preparada hacia R15
`af23e3b1` (`release-af23e3b`, backend `9bbaf0cf…`, frontend `b68fd744…`) con `backups/release-r16/rollback_r16_code.sh`,
lanzado desacoplado como dice `RUNBOOK-r16-prod02.md`. R15 funciona sobre el esquema 0199 (ensayado). La vuelta atrás
de esquema (`rollback_r16_schema.sh`) borra los datos de parte de pago y necesita su propio GO
(«GO vuelta atrás esquema 0199 prod-02»).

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
Diagnóstico de sólo lectura tras R16 (`backups/sunat-activation/fiscal_diag_ro.sh`, log `diag-20261129.log`):
- Empresa activa con RUC, única emisora de ese RUC; la consola usa el mismo RUC.
- Usuario y clave SOL presentes; certificado válido del 27/10/2026 al 26/10/2029, RUC en el sujeto, no autofirmado.
- Consola en BETA, desactivada; `FISCAL_PRODUCTION_ENABLED` y `FISCAL_CONSULT_ENABLED` ausentes (apagados); 0 series;
  0 comprobantes; cola BETA vacía.
- `fiscal_preflight --target production`: **NO-GO** por (1) interruptor apagado, (2) consulta de CDR apagada y
  (3) **ninguna serie de factura de producción**.

Lo que el sistema no puede comprobar y atestigua el propietario: alta como emisor electrónico (SEE-Del contribuyente),
usuario SOL secundario con perfil de envío, certificado registrado en SOL, acta del contador, procedimiento de
contingencia y persona y hora para el Resumen Diario manual (hasta C3b).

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

## STOCK REAL — BLOQUEADO hasta adaptar y reensayar el kit con R16 · luego archivos, aprobación y «GO carga stock real prod-02»
Kit `backups/stockreal-preview-r15/` (acepta sólo R15: hay que adaptarlo a R16 antes de usarlo). Carpetas privadas
`backups/stock-real-inbox/` e `backups/stock-real-inbox-existente/`, vacías. Guía `docs/carga-stock-real.md` §0.

## EN DESARROLLO (nada desplegado)
- **Parte de pago fases 5c–8** (todo en `master` `a69b0436`, sin migraciones nuevas sobre 0199; irá en la próxima
  release R17 con su propio kit, ensayo y GO para su SHA exacto):
  - Fase 6 (#469 `2766bb2b`): pantallas de tarifario, reglas y configuración.
  - Fase 5c (#471): página pública del QR (`/cotizacion-equipo/[token]`), sin importes, equipo, IMEI ni cliente.
  - Fase 7 (#472 `7c86a5db`): evaluación guiada en 5 pasos (`/admin/trade-in/assessments/new`) y cotizaciones de
    recepción (`/admin/trade-in/quotes`). Nada recibe, paga, abona ni mueve stock.
  - Fase 8 (#473 `a69b0436`): pruebas Playwright de extremo a extremo (Chromium y WebKit, 7 escenarios) y un trabajo
    de CI nuevo `e2e-trade-in.yml` (6 min en la ejecución de #473; corre en PR y en push a `master`
    que tocan `backend/**` o `frontend/app/**`).
  - Decisiones V1–V7 (ADR §13) y D1–D12 abiertas; sin ellas no hay liquidación real.
- **SUNAT C3b:** envío programado de facturas y Resumen Diario con alertas; conversión de cotizaciones con
  `expected_environment`; guarda de `resolve_environment` en la caja; #467 (G5, renumerar a 0200); G6 (credenciales
  por empresa); `AddressTypeCode` (migración); releer las reglas de validación de SUNAT (xlsx del 26.08.2026, descargado a mano).
- **Cron horario `expire_trade_in_quotes`:** necesita su propio GO (`docs/despliegue-produccion.md` §6.1.3f).

## PREGUNTAS ABIERTAS PARA EL PROPIETARIO (ninguna bloquea R16)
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

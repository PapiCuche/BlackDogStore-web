# Changelog

Este archivo no existía en el baseline. La fuente histórica sigue siendo
[CHANGELOG.md](CHANGELOG.md).

## 2026-12-29 — FISCAL-BOLETA-STATE: estado de la boleta ante SUNAT en el panel

- El comprobante de una boleta (o nota de boleta) trae su Resumen Diario (`daily_summary`) y una frase con su estado
  ante SUNAT (`sunat_state`, `sunat_state_label`, `sunat_state_tone`), derivada de `accounting.fiscal_states` y de las
  reglas de la pasada de las 23:30 (plazo de 7 días, BETA, fechas detenidas, ventas no pagadas). El panel la muestra
  destacada y ya no dice que la gestión del resumen no está en la web. Sólo lectura; facturas sin cambios.

## 2026-12-29 — SEC-RBAC-01: alcance al retirar accesos (#565)

- Retirar, desactivar o reactivar un acceso exige cubrir el alcance de sucursal de la persona y poder conceder lo que
  se retira. Diseño de documentos, etiquetas y cupones: sólo con alcance de toda la empresa. Comisiones: la propia
  sólo con alcance de empresa. `is_active` de cupones leído como booleano.

## 2026-12-29 — SEC-MONEY-01: integridad de precios y comprobantes (#563)

- Checkout web y app: sin líneas de precio cero. Texto del comprador sin caracteres de control; las reglas fiscales
  revisan todo texto del XML antes de reservar el número. Notas de débito con montos finitos, positivos, de dos
  decimales y con IGV coherente. Caja: descuento NaN/infinito y cupón en minúsculas resueltos.

## 2026-12-29 — SEC-AUTH-01: autenticación endurecida (#562)

- Límites por dirección también con sesión (registro, cupón, verificación, restablecimiento, Google) y por cuenta en
  reseñas. Enlaces de restablecimiento de un solo uso y anulados al cambiar la contraseña. Correo obligatorio en el
  registro. Login y registro rechazan orígenes ajenos. `REQUIRE_EMAIL_VERIFICATION` activo por defecto sin `DEBUG`.

## 2026-12-29 — SEC-INFRA-01: higiene de infraestructura y dependencias (#564)

- Registro de logins fallidos sin texto que no parezca un usuario, etiquetas del correo de confirmación escapadas,
  URLs de la tienda sin barra invertida ni caracteres de control, optimizador de imágenes sin bucle local en
  producción, copias de seguridad privadas y sin temporales huérfanos, ejemplos de crontab y logrotate, `*.pem`/`*.crt`
  ignorados, `sqlparse 0.6.1` y lockfile de desarrollo del frontend al día.

## 2026-12-28 — R26 en producción

- R26 `4ffeab5a` (R25 + #556 + #557) desplegada en prod-02 sobre R24 con «GO despliegue R26 prod-02»: migración 0218
  en ~15 s, cambio 15:57, numeración SUNAT, Caddy y crontab sin cambios. Caja: venta personalizada y artículo rápido,
  disponibles para quien reciba el permiso `sales.pos.custom_lines`.

## 2026-12-28 — R26 preparada (#556, #557; sin desplegar)

- R26 `4ffeab5a` (R25 + #556 POS-CUSTOM-01 + #557 POS-QUICK-ITEM-01). Migración `0218_pos_custom_lines`.
- Kit `release-r26`, imágenes `rc-4ffeab5`, ensayo aislado `fails=0` (migración ~13 s con arranque) y preflights
  `OK`. Espera «GO despliegue R26 prod-02».

## 2026-12-25 — POS-QUICK-ITEM-01: artículo rápido (#557, fusionado)

- Caja: «+ Agregar artículo rápido» para accesorios, equipos, repuestos, servicios u otros artículos no registrados,
  con atajo desde la búsqueda vacía, motivo obligatorio para equipos y «Guardar para futuras ventas» hacia
  «Registrar artículo» sin publicar. Sin migraciones.

## 2026-12-24 — POS-CUSTOM-01: venta personalizada en caja (#556, fusionado)

- Caja: «Agregar producto o servicio personalizado», con boleta, factura o nota de venta y mezclado con el
  catálogo. Sin stock, con entrega pendiente para productos, permiso explícito `sales.pos.custom_lines` y auditoría
  `pos_custom_lines_sold` sin el texto escrito. Migración 0218.
- La app móvil v1 rechaza `custom_lines` en lugar de ignorarlas; la devolución de esas ventas queda bloqueada con
  su motivo hasta que el propietario decida (D-CUS-7).

## 2026-12-24 — R25 preparada (#551–#553; sin desplegar)

- #551 IMG-FORMAT-STRICT-01: lectura de imágenes sólo con decodificadores de Pillow permitidos por sitio.
- #552 FE-RUNTIME-PRUNE-01: imagen de ejecución del frontend sin dependencias de desarrollo (458 → 18 en
  `node_modules`; `npm audit --omit=dev` 0).
- #553 IMAGE-CREDITS-01: créditos de autor y licencia para fotos CC BY / BY-SA verificadas; no se puede verificar una
  sin autor y origen; página «Créditos de imágenes».
- R25 `2de04cb1` (R24 + #551–#553, sin migraciones): kit, imágenes `rc-2de04cb`, ensayo `fails=0` y preflights `OK`.
  Espera «GO despliegue R25 prod-02».

## 2026-12-17 — R24 en producción

- R24 `de2de49d` (R23 + #536–#547, sin migraciones) desplegada en prod-02 con el GO del propietario «GO despliegue R24
  prod-02»: intento 1 a las 08:09, cambio 08:10:45, `D_DONE fails=0` 08:13, `R24POST_DONE fails=0` 08:15. Copia previa
  `db-20261217-081021.sql.gz`. Esquema 0217, numeración SUNAT (F001 62, B001 194), crontab `b054928e7ea7` y Caddy sin
  cambios; 37 rutas con el código esperado; sin trazas de error desde el cambio.

## 2026-12-17 — R24 preparada (#546, #547; sin desplegar)

- #546 SEC-BACKEND-01: Django 5.2.20, djangorestframework 3.18.3, PyJWT 2.15.1 y Pillow 13.0.0. `pip-audit` sin
  vulnerabilidades conocidas. Suite completa del servidor 14373 OK.
- #547: auditoría de las 205 imágenes de acabado importadas (154 renders, 43 con atribución obligatoria que la tienda
  aún no muestra, 3 CC0 y 5 de Unsplash publicables tras verificación humana).
- R24 `de2de49d` (R23 + #536–#547, sin migraciones): kit, imágenes `rc-de2de49`, ensayo `fails=0` y preflights `OK`.
  Espera «GO despliegue R24 prod-02».

## 2026-12-17 — R23 en producción; Next 16.4.6 y MEDIA-P2-01 fusionados (#543, #544; sin desplegar)

- R23 `4deacd48` (#528–#535, 0214–0217) desplegada en prod-02 con el GO del propietario: `D_DONE fails=0`,
  `R23POST_DONE fails=0`, sin cambios en crontab, Caddy ni numeración fiscal.
- #543 SEC-NEXT-01: Next 16.3.8 → 16.4.6 (nueve avisos, dos críticos de ejecución remota). Los route handlers ya no
  reenvían `Content-Length`; dos pruebas E2E locales miden el cuerpo del PDF.
- #544 MEDIA-P2-01: la búsqueda de archivo compartido sólo corre cuando la política actuaría; un cambio de la política
  de fotos queda registrado con su valor anterior y el nuevo, en la misma transacción que el guardado.
- Imágenes de acabado: 205 importadas en producción con `import_finish_images` (orden del propietario), con licencia
  sin verificar: no se muestran en la tienda hasta que una persona verifica cada licencia en el panel.

## 2026-12-11 — Inspección en la carga masiva y recepción más liviana (#538, #539; sin desplegar)

- #538 USED-INSPECTION-BULK-01 (sin migración): «Estado de la pantalla», «Estado de Face ID / Touch ID», «Estado de
  las cámaras», «Historial de reparaciones» y «Detalle de reparaciones (interno)» en la plantilla de equipos, la de
  stock de seminuevos, la carga masiva y las exportaciones (también el informe de equipos y el integral). Sólo
  seminuevos; un valor desconocido es error de fila; celdas vacías no cambian nada; la carga sigue siendo todo o nada.
  El detalle de reparaciones queda vacío cuando se ocultan IMEI y serie.
- #539 PERF-RECV-200: la sección de inspección de cada equipo se dibuja sólo al abrirla. La prueba de 205 equipos
  pegados bajó de unos 30 s a 3,7 s y deja de fallar por tiempo en CI.
- #541: la sección de inspección cerrada dice «Revisar: …»; sólo un campo que antes no tenía problema la reabre; el
  detalle de reparaciones aparece cuando tiene un problema.
- CI verde y revisión independiente sin P0/P1 en los tres. Producción sigue en R21 `28921a70`.

## 2026-12-10 — Retención de fotos de un seminuevo (#536; sin desplegar)

- #536 UNIT-HOLD-01 (sin migración): panel «Retención de fotos» en la ficha del seminuevo y pantalla «Retenciones de
  fotos de equipos». Retener y liberar piden motivo y el permiso explícito `inventory.units.evidence_hold`; auditado;
  aislado por empresa; sólo seminuevos; liberación desde la lista también para equipos de una sucursal desactivada.
- Nuevo `GET /api/admin/inventory/units/<id>/` (mismo alcance y contenido que la fila de la lista) para abrir la ficha
  desde un enlace.
- CI verde; dos revisiones independientes sin P0/P1, con sus P2 corregidos. Producción sigue en R21 `28921a70`.

## 2026-12-08 — Ticket de parte de pago, revisión de la lista pegada e inspección de seminuevos fusionados (#532, #533, #534; sin desplegar)

- #532 TRADE-IN-TICKET-01 (0216): leyenda literal del propietario, color y «VIGENTE hasta» en el ticket, color y
  leyenda congelados al emitir, impresión automática al emitir sin duplicados, estado de la impresión y canal de
  aceptación obligatorio.
- #533 INV-TEXT-REVIEW-01 (sin migración): estados de revisión por fila, filtro de pendientes, costo del texto por
  confirmar, equipo vendido hacia la devolución, datos comunes del grupo y vista previa del Kardex.
- #534 USED-INTAKE-01 (0217): inspección por partes de cada seminuevo al recibir; el escaneo empieza en «Por
  inspeccionar».
- E2E: filtro compartido de los `fetch` que una navegación cancela en WebKit, ahora también para el GET al API del
  mismo origen (STAB-DOCS-R23; sólo pruebas).
- R22 `0526f041` ensayada (`fails=0`), esperando su GO. Producción sigue en R21 `28921a70`.

## 2026-12-08 — MEDIA-OPT-01 fusionado (#528, #529, #530; sin desplegar)

- HEIC en imágenes públicas, PNG→WebP sin pérdida en galerías y huecos web, calidad y lado mayor por empresa (0214).
- Fotos comerciales de seminuevos vendidos: compactar tras la venta y eliminar a N meses con la garantía vencida;
  retención por equipo; registro; comando con simulación (0215).
- Panel Administración › Almacenamiento con simulación.

## 2026-12-07 — Primera pasada automática del resumen diario correcta (23:30, rc=0)

## 2026-12-07 — Alertas por correo instaladas en prod-02

- Programador `alert-mail` cada 15 minutos con su GO: las líneas ATENCIÓN del healthcheck al correo de avisos de la
  empresa por el SMTP de la aplicación; sin historial, sin repetir antes de 6 h. Prueba real enviada (recepción sin confirmar).

## 2026-12-07 — Release R21 `28921a70` desplegada en prod-02 (19:55 Lima, migración 0213)

- Fusionados #525 (`ops_status`: resúmenes diarios de producción rechazados con comprobantes sin resumen aceptado y
  enviados con ticket sin veredicto tras 25 h) y #524 (retención de evidencia y conservación de fotos de parte de pago).
- Kit R21 ensayado en copias aisladas; desplegada con «GO despliegue 28921a7 prod-02»: despliegue y R21POST `fails=0`.
- Operaciones con GO en producción: copia de F001-60 enviada por SMTP (recepción sin confirmar); series BC01 y BD01.

## 2026-12-07 — Conservación de fotos de parte de pago (fusionado en R21, sin desplegar)

- Política del propietario: 90 días tras la anulación sin aprobación, exclusión permanente con aprobación, retención
  de evidencia y plazo mínimo de 90 días en `purge_trade_in_photos` (un plazo legal o contractual mayor prevalece).
- Migración `0213_trade_in_evidence_hold`; comando `hold_trade_in_evidence`; una sola purga a la vez (código 75).
- Permiso explícito `sales.tradein.evidence_hold` y pantalla «Retención de evidencia»; la venta concluida y las
  retenciones (recepción, disputa, obligación legal, administrativa) bloquean la purga.
- Documento: `docs/politica-conservacion-fotos-parte-de-pago.md`. La purga programada va en una release posterior.

## 2026-12-07 — Programadores fiscales instalados en prod-02 (sin cambiar R20; entrega de copias sin comprobar)

- Correo de copia fiscal configurado por el PATCH auditado de Configuración; sigue editable por empresa.
- Programadores instalados con sus GO: resumen diario (`30 23 * * *` Lima, aviso horario) y copias fiscales (cada
  5 minutos, aviso cada 15). Primera pasada de copias `rc=0`; la del resumen, esta noche.
- Preparados, sin instalar: alertas por correo (`alert_mail.sh`) y reenvío de prueba de F001-60, cada uno con su GO.

## 2026-12-06 — Release R20 `8d57a5a0` desplegada en prod-02

- Anulaciones y ajustes SUNAT completos (#506, #507, #512, #514, #517), Trade-In v2 (#503, #509, #511, #516, #518),
  galería (#513) e imágenes de evidencia (#515). Migraciones 0205, 0209, 0210, 0211 y 0212.
- Caddy recreado con el Caddyfile de R19+ (límite propio para la evidencia de revisión 1033).
- Kit de despliegue: la vuelta atrás a R19 bloquea las anulaciones en Caddy y se niega con bajas o notas de boleta
  pendientes.

## 2026-12-06 — Anulaciones completas y Trade-In v2 (sin desplegar)

- **Fiscal:** #506, #507, #512, #514, #515 y #517. Detalle en `02_ESTADO_ACTUAL.md`.
- **Trade-In:** #503, #509, #511, #516 y #518.
- **Tienda:** #513.
- **Docs:** decisiones del propietario en `05_DECISIONES_TECNICAS.md` (DEC-FISCAL-2026-12).

## 2026-12-06 — Parte de pago v2 · F: fotos privadas del estado del equipo

**Backend** (migración `0212_trade_in_photos`, aditiva, tras la 0211 de E1)
- `TradeInAssessmentPhoto`: cada foto se decodifica en el servidor (el decodificador decide el tipo), se vuelve a
  codificar desde los píxeles sin EXIF ni GPS, se reduce y comprime (`evidence_images`) y se guarda en el almacén
  PRIVADO de evidencias (`evidence_storage`) con una clave que hace el servidor. Tope 960 KB por foto (bajo el límite
  general de 1 MiB del proxy: subirlo es un cambio de `deploy/` con su GO) y 12 por evaluación.
- `GET/POST assessments/<id>/photos/`, `GET/DELETE assessments/<id>/photos/<id>/`: sólo para quien puede ver (o
  valorizar) la evaluación, en su empresa y en una sucursal que alcanza (lo ajeno, 404); URL firmada corta del bucket
  o bytes por aquí, `no-store`, `nosniff`; cada vista y cada cambio se auditan sin la clave de almacenamiento.
- Tomas requeridas: frente, posterior, bordes, pantalla encendida y evidencia de daño cuando una prueba reporta daño.
  `require_condition_photos` (política, apagado por omisión) hace que el cálculo las exija (`photos_missing`).
- Una foto que puede mostrar un identificador (pantalla del IMEI) se rechaza en la API y en la base de datos
  (`trade_in_photo_no_identifier_until_d6`) hasta D6.
- El cálculo congela las fotos por id y hash; el papel del cliente y la página pública nunca las muestran. Retirar una
  foto deja su fila y su hash y borra el objeto; `purge_trade_in_photos` (simulación por omisión) purga las de
  evaluaciones anuladas hace más de N días.
- Pruebas: `test_trade_in_photos` (16).

**Frontend**
- «Fotografías» real: cada toma con cámara del teléfono (`capture="environment"`) o archivo, reducida en el teléfono
  (`prepareTradeInPhoto`), miniaturas servidas por la API, retirar con motivo, toma de identificación bloqueada (D6).
  Política: «Exigir las fotos del estado del equipo para calcular».
- Pruebas: `__tests__/trade-in-photos.test.tsx` (6).

## 2026-12-06 — Parte de pago v2 · E1: preguntas numéricas, tope por regla, bloqueo de operador, negociación y opciones del equipo

**Backend** (migración `0211_trade_in_engine_e1`, aditiva, tras la 0210 del tarifario)
- Preguntas `number` (p. ej. ciclos de batería) con unidad y máximo propio; las reglas se condicionan por rangos de
  cualquier tamaño (los límites se ensanchan a Decimal(9,2)); una respuesta fuera de rango es un 400 con su campo.
- Tope por regla de porcentaje (`max_amount`): la deducción es min(base × %, tope); la instantánea dice el tope
  (`cap`) y la parte real del valor base. Restricción `trade_in_rule_effect_fields_v2`: sólo una regla de porcentaje
  lleva tope.
- Bloqueo de plataforma «Bloqueo de operador» (`carrier_lock`) con su acción; obligatorio por omisión, fuera del mínimo
  (la empresa puede marcarlo no aplicable); una comprobación abierta antes conserva su conjunto congelado.
- Lo que pide el cliente (`customer_asking_price`, interno) en la evaluación y la cotización; la instantánea guarda
  `negotiation` (pide / calculado / máximo / final). Sólo lo ve quien valoriza; nunca se imprime ni va a la auditoría;
  el máximo de la configuración sigue siendo tope duro (sin excepciones: decisión pendiente del propietario).
- Opciones del equipo (`device_options`) validadas contra la paleta del modelo, sus exclusiones y las palabras del
  tarifario; no cambian el valor. `GET assessments/<id>/configuration/`: la paleta con fotos de licencia verificada.
- Pruebas: `test_trade_in_engine_e1` (19).

**Frontend**
- «Configuración» editable con los chips de la caja: lo que fija el tarifario bloqueado, sólo combinaciones que
  existen, el color se guarda; foto verificada de ese modelo y color o «Imagen pendiente» (nunca la de otro color).
- Preguntas numéricas con unidad y máximo; reglas numéricas y tope en el panel de reglas; el tope en el desglose.
- Panel de negociación interna en «Valorización» y en el detalle de la cotización.
- Pruebas: `__tests__/trade-in-e1.test.tsx` (9).

## 2026-12-06 — Ops: R19 `6cc8080f` desplegada en prod-02

**Ops**
- «GO despliegue 6cc8080 prod-02»: cambio de contenedores a las 01:55; migraciones 0202 y 0203; comprobaciones posteriores en verde salvo Caddy.
  - Caddy no se recreó: el kit validó con una ruta relativa.
  - Script de corrección listo, espera su GO.
- R19 incluye:
  - #496, #497, #498, #499, #502, #505 y #508;
  - #483 (revisión 1033);
  - #484, #485 y #489 (catálogo: 29 portadas sin licencia ocultas);
  - #486, #491 y #495.
- Primera boleta real B001-193, informada en RC-20261205-1 (aceptado).

## 2026-12-05 — FISCAL-SUMMARY-AUTO: resumen diario programado (rama, sin fusionar)

**Fiscal**
- Nuevo comando `fiscal_daily_summary_auto`, pensado para las 23:30 de Lima.
  - Consulta lo que espera en SUNAT e informa cada fecha dentro del plazo, la más antigua primero.
  - Opción `--sign-generated`.
  - Avisa de lo vencido, lo incierto y lo rechazado; no lo envía.
  - Confirmación por empresa con `FISCAL_SUMMARY_AUTO_ACK`.
  - Línea final `SUMMARY_AUTO_DONE`.
- `fiscal_daily_summary` y la pasada programada comparten un candado de PostgreSQL por empresa: si está ocupado, código 75.
- `sign_fiscal_document(queue_print=False)`: firma sin encolar el ticket automático. El panel sigue igual.
- `ops_status`: nueva línea «resumen diario».

**Ops**
- `deploy/crontab.example`: la línea de la pasada y su aviso, comentadas. Requieren «GO alta programador resumen diario prod-02».
- Runbook §7.
## 2026-12-05 — Parte de pago v2 · «NO APTO PARA RECEPCIÓN», D1 del tarifario y desglose completo

**Decisiones del propietario (2026-12-05):** los precios base son por EMPRESA (todas las sucursales usan el mismo
tarifario; el precio por sucursal de D2 queda fuera de esta fase). «NO ELEGIBLE» se muestra como «NO APTO PARA
RECEPCIÓN», siempre con la causa concreta y lo que se puede hacer.

**Backend** (migración `0210_trade_in_tariff_ops` tras la `0209` de bajas de boletas, aditiva, con las guardas
de vuelta atrás de toda la cadena fiscal)
- Etiqueta «NO APTO PARA RECEPCIÓN» en el cálculo, la comprobación, la evaluación y la vista previa; el código
  `not_eligible` no cambia. Mapa causa → acción en `trade_in_eligibility.BLOCKER_ACTIONS` (genérico: sin fabricante ni
  tienda); un bloqueo propio de la empresa lleva la acción que la empresa escriba (o una genérica); una regla de la
  empresa que deja fuera el equipo lo dice. `blocking` con `action` en comprobaciones, evaluaciones y vista previa. Ni
  el papel ni la página pública muestran nunca el veredicto (un equipo no apto no se cotiza).
- D1: cambio masivo por % sobre una base explícita (vigente hoy o último aprobado), campos elegidos y redondeo (paso y
  modo); duplicar el tarifario con nueva vigencia; ambos son lotes con vista previa y aplicación todo o nada que sólo
  PROPONEN versiones por la aprobación de siempre (`tariff/bulk/preview/`, `tariff/duplicate/preview/`,
  `tariff/import/<id>/apply/`). Duplicar un equipo en otra configuración (`tariff/<id>/copy/`, pendiente de
  aprobación). Desactivar en bloque los que ya no se compran (`tariff/bulk-deactivate/`) y filtro
  `unassessed_days`. Redondeo del valor ofrecido de la empresa (`value_rounding_step`, siempre hacia abajo, nunca un
  ajuste manual). El máximo por configuración (`max_reception_value`) sigue siendo tope duro.
- Desglose: cada línea del cálculo dice su % del valor base; los totales, el redondeo.
- Revisión de #511: un valor ofrecido se mide contra el valor por omisión YA redondeado (escribir el valor sin
  redondear pide motivo y, si queda por encima, aprobación); un redondeo que dejaría 0 conserva el calculado. En el
  cambio masivo, el paso de redondeo es en céntimos (0,01 a 10 000, dos decimales) y un resultado ≤ 0 es error de fila.
- Pruebas: `test_trade_in_no_apto` (9), `test_trade_in_tariff_ops` (18), `test_trade_in_breakdown` (2); suites de
  parte de pago adaptadas a la etiqueta nueva.

**Frontend**
- Paneles con «NO APTO PARA RECEPCIÓN» y cada causa con su acción (seguridad, valor en vivo, valorización).
- Tarifario: casillas, «Operaciones en bloque» (cambio por %, duplicar, desactivar), filtro «Sin evaluaciones en» y
  «Duplicar en otra configuración» en la ficha. Política: redondeo y acción de cada bloqueo propio.
- El desglose completo (base, cada descuento con importe y %, no contados dos veces, topes, redondeo y versiones de
  tarifa y reglas) en el valor en vivo, la valorización, la confirmación y el detalle de la cotización.
- Pruebas: `__tests__/trade-in-d1.test.tsx` (10) y las de parte de pago adaptadas.

## 2026-12-05 — SUNAT producción: primera factura aceptada; estabilización fiscal (#494, #496–#502)

**Ops**
- SUNAT PRODUCCIÓN activa en prod-02, con cada paso bajo su GO: migración G6, interruptores, versión propia y consola.
- F001-60 aceptada por SUNAT (código 0) y válida en el portal oficial.
- Trampa: el campo de la Clave SOL web corta en 12 caracteres.

**Fiscal (fusionado, sin desplegar)**
- #496: textos de producción en Caja y pedido; HTTP 401 en `getStatusCdr` se trata como `auth_failed`.
- #497: comando `fiscal_daily_summary` (plan, `--apply` con ACK, `--status`).
  - Un fault en `getStatus` ya no se consulta sin fin.
  - Un envío interrumpido pasa a incierto y no se reenvía (resumen y baja).
- #498: los impresos muestran «Valor sin dsctos.», «Dsctos. ítems s/IGV» y «Dscto. global s/IGV», tomados del XML.
- #499: copia por correo de los comprobantes aceptados (XML, PDF, CDR).
  - Bandeja con destinatario cifrado; comunicaciones de baja incluidas.
  - Panel, comando `send_fiscal_copies` y migración `0203`.
- #502: relojes de la baja (emisión y CDR + 7, en hora de Lima); motivos de nota de crédito 01, 02 y 06.
  - Una sola nota total viva.
  - `request_key` obligatoria; conflictos 409; nota sin firmar recuperable.

**Docs**
- #500: ADR de anulaciones y ajustes.
- #501: ADR del cotizador Trade-In v2.
- #494: R18.1 y SUNAT-UNIFY.

## 2026-12-05 — SUNAT-UNIFY-01: una sola integración SUNAT · #495 fusionado (`e354629f`) · sin desplegar

**Fiscal / panel**
- #495: Configuración › Integraciones › SUNAT es la única entrada (estado, identidad, credenciales y certificado,
  series, ambiente, pruebas, activación y pausa, diagnóstico). Las credenciales que el propietario ya escribió en la
  consola se copian a borradores propios de la empresa (G6) sin volver a escribirlas: `import_from_installation`
  (MASTER, `MIGRAR <RUC>` / `MIGRAR PRODUCCION <RUC>`, idempotente, nunca activa), `GET /api/admin/fiscal-overview/`,
  comando `fiscal_credentials_from_installation --environment`. Sin migraciones. ADR G6 §14.

**Ops (sin GO de escritura)**
- Kit `backups/sunat-g6-import-r181/` (la misma migración con el código de R18.1). Comprobación de sólo lectura en
  producción: credenciales de la consola vigentes hasta el 26/10/2029, no autofirmadas, con el RUC de la empresa; BETA y
  PRODUCCIÓN `pending`. Ensayo sobre copia aislada sin red (08:03) PASS: borradores BETA y PRODUCCIÓN creados y
  comprobados, reintento sin escrituras, versión de PRODUCCIÓN activada en la copia con preflight GO. Producción sin
  cambios (sólo el backup `db-20261205-080304`).

## 2026-12-04 — Ops: R18.1 `6df349dc` en prod-02; SUNAT BETA completa; series y NV-300

**Fiscal**
- #493 (`6df349dc`, fusionado `d568e91a`): cada línea del Resumen Diario lleva `cbc:Percent` (tasa del IGV de la boleta);
  la comprobación estructural la exige.

**Ops**
- «GO despliegue 6df349d prod-02»: R18.1 desplegada 21:54–21:57, `D_DONE fails=0`; R181POST `fails=0`.
- «GO evidencia BETA R18.1 copia aislada»: los cinco tipos de documento aceptados por SUNAT BETA.
- «GO correlativo notas de venta NV-300 prod-02»: contador NV 14 → 300.
- Series de PRODUCCIÓN F001=60, B001=193, FC01=1, FD01=1 creadas desde la sesión MASTER del propietario.
- Kit SUNAT: regla de minuto tranquilo corregida; prueba de aislamiento acepta el `sshd` sólo con claves.
## 2026-12-05 — Parte de pago v2 · PR C: asistente de inspección en 10 pasos (sólo frontend)

**Frontend**
- La evaluación guiada pasa de 5 a 10 pasos: Equipo, Configuración, Estado exterior, Pantalla y batería, Pruebas
  funcionales, Seguridad y procedencia, Accesorios, Fotografías (aviso: las fotos llegan con PR F, sin subir nada),
  Valorización y Confirmación. Barra de avance (paso N de 10 y preguntas respondidas) y la etapa del propietario.
- Cada pregunta va al paso del **tipo** de su grupo (`group_kind`, de PR B), nunca por el nombre que le dio la empresa;
  sus resultados son los chips de «Vender equipo por modelo» (`ConfiguratorStep`).
- Borradores: las respuestas se guardan con el `PUT answers/` de siempre al cambiar de paso y antes de calcular;
  volver atrás no pierde nada. Valor en vivo con la vista previa del servidor (espera de 400 ms, respuestas sin guardar
  en el cuerpo): «Provisional», «Sin guardar», lo pendiente de verificar y NO APTA con sus motivos y sin importes.
  Ningún precio se calcula en el navegador.
- Sin `edit` del servidor todo es de sólo lectura y no se pide vista previa. Sin efecto fiscal ni de inventario.
- Pruebas: `__tests__/trade-in-wizard-v2.test.tsx` (15); `trade-in-assessment-flow` y `trade-in-assessment-ui`
  adaptadas a los 10 pasos. E2E `trade-in.spec.ts` adaptada al nuevo orden (no se corrió en local).

## 2026-12-05 — Parte de pago v2 · PR B: vista previa, etapa y clave de idempotencia (backend, sin migración)

**Backend**
- `POST /api/admin/trade-in/assessments/<id>/preview/` (`trade_in_assessment.preview`): lo que «calcular» congelaría
  ahora, sin escribir nada (ni filas, ni auditoría, ni candados). Admite respuestas parciales y tentativas, dice las
  preguntas que faltan, el cliente que falta, los bloqueos (`blocking`) y lo pendiente de verificar (`pending`). Con
  todo respondido su `calculation` es exactamente la del cálculo. NO APTA sin valor (nulo). Misma capacidad
  (`sales.tradein.value`), alcance y estados que calcular; límite propio `admin_trade_in_preview` (120/min).
- `stage`, `stage_label`, `stage_detail` (las ocho etapas del propietario, derivadas en `trade_in_stage.py`) en las
  respuestas de evaluaciones y cotizaciones de recepción; `progress` (`answered`/`total`) en las de detalle.
- `Idempotency-Key` opcional en `POST /api/admin/trade-in/checks/`: la misma petición con la misma clave (misma
  persona, 24 h) responde la comprobación original (200, `replayed`); otra petición con esa clave, 409
  `idempotency_conflict`. Sólo el resumen con clave de la llave queda en la auditoría. Sin clave, igual que antes.
- Respuestas distintas de las guardadas: `unsaved_changes: true` y `provisional: true` aunque estén completas
  («calcular» sólo lee lo guardado). La lista de cotizaciones da la etapa de las revisiones reemplazadas sin una
  consulta por fila (anotaciones de la revisión vigente).
- Etapas: una evaluación calculada con el equipo **pendiente de verificación** es «PENDIENTE DE INSPECCIÓN», no
  «VALORADO» (se aparta de la primera tabla del ADR §3.8; decidido en la revisión de #503: no se cotiza hasta
  verificarlo).
- Las preguntas de una evaluación dicen el tipo cerrado de su grupo (`group_kind`): el asistente de 10 pasos las
  coloca por tipo, nunca por el nombre que la empresa dio al grupo.
- Pruebas: `test_trade_in_preview` (30), `test_trade_in_check_idempotency` (13). Sin migraciones, sin frontend.

## 2026-12-04 — SUNAT: series, orden de G6, pausa y primera emisión (docs) · #491

**Docs**
- `docs/sunat-series-g6-pausa-r18.md`: reglas oficiales de series con fuentes SUNAT, inventario (F001=60, B001=193,
  FC01/FD01=1), guía paso a paso del MASTER, requisitos externos, orden de G6 ajustado a R18, pausa/desactivación/
  apagado y recuperación, procedimiento de la primera emisión legítima, deuda del filtro de red y GO pendientes.

**Fiscal**
- #491 (`b7991a49`): un CONNECT rechazado por el proxy de salida se clasifica «no enviado» (error de envío
  reintentable) sólo con evidencia inequívoca; lo demás sigue `submission_unknown`. Sin desplegar.

## 2026-12-04 — Docs: auditoría del catálogo visual (CATALOG-VISUAL)

**Docs**
- `docs/auditoria-catalogo-visual-2026-12.md`: capacidades con evidencia archivo:línea, requisitos de la elección de color
  verificados en navegador, revisión de experiencia, pruebas, inventario de fotos de sólo lectura y dependencias del
  propietario. Código en #484 (inventario), #485 (chips, deslizar, E2E) y #489 (portada con licencia verificada).
  Corregido tras la revisión independiente: citas de líneas, todas las salidas públicas de la portada, forma del comando
  de producción y resultado del inventario en producción.
## 2026-12-04 — Ops: R18 `c1f76641` desplegada en prod-02

**Ops**
- «GO despliegue c1f7664 prod-02»: despliegue 04:09–04:12 (Lima) `D_DONE fails=0`; migraciones 0200 y 0201; R18POST
  `fails=0`. SUNAT C3b (#476), G5 (#467) y G6-1 (#478), más #482 (prueba), en producción con SUNAT producción y G6
  apagados.

## 2026-12-04 — Docs: auditoría de seminuevos (USED-DEVICES-FLOW)

**Docs**
- `docs/auditoria-seminuevos-2026-12.md`: estado por dato de la ficha de un seminuevo (IMPLEMENTADO/PARCIAL/PENDIENTE),
  privacidad de fotos y textos, reglas de publicación del servidor, flujo del personal en el teléfono y juego de fotos
  recomendado, pruebas, plantillas de carga y decisiones pendientes del propietario (D-USED-1..6). Registra #486
  como fusionado (`a91951cf`) y sin desplegar.

## 2026-12-03 — SUNAT 1033: revisión administrativa (#483 fusionado `0e0821dc`, fuera de R18, sin desplegar)

**Backend**
- `FiscalAdministrativeReview` y `FiscalAdministrativeReviewEvidence` (migración `0202_fiscal_administrative_review`),
  append-only. `GET/POST /api/admin/fiscal-documents/<id>/administrative-reviews/` y la descarga de evidencias, sólo
  el MASTER registra y descarga; auditoría `fiscal_1033_review_recorded` / `_refused` / `_evidence_downloaded`.
- `fiscal_preflight`: línea de comprobantes con 1033 sin veredicto, NO-GO en producción con o sin revisión.
- Decisiones P1–P4: el historial completo sólo para el MASTER (`sales.fiscal.view` recibe un resumen), SHA-256
  comprobado en cada descarga (`fiscal_1033_review_evidence_integrity_failed`), tope de cuerpo `fiscal_review`
  (16 MiB) en `request_limits` y `deploy/Caddyfile`.
- Revisión independiente: las filas de auditoría de la revisión son sólo de plataforma (`company` nulo,
  `company_id` en metadatos); archivo de evidencia ausente → 409 `…_integrity_failed` (`missing`), almacenamiento sin
  respuesta → 503 `…_storage_unavailable`; trigger PostgreSQL append-only en 0202 y `bulk_create` rechazado.

**Frontend**
- Panel del comprobante: historial de revisiones y «Registrar revisión administrativa (1033)» para el MASTER; los
  demás ven sólo el resumen.
- `e2e/fiscal-1033-review.spec.ts` (Chromium y WebKit), en el trabajo «Playwright · ambiente fiscal».

**Docs**
- `docs/adr-fiscal-1033-review.md`; `docs/despliegue-produccion.md` §6.1.3h.

## 2026-12-03 — Ops: R17 `d9500293` desplegada en prod-02

**Ops**
- «GO despliegue d950029 prod-02»: despliegue 16:09–16:11 (Lima) `D_DONE fails=0`, R17POST `fails=0`. Sin migraciones.
  Parte de pago fases 5c, 6 y 7 en producción (la fase 8 son pruebas y CI), sin capacidades concedidas ni cron de
  vencimiento.

## 2026-12-03 — Docs: decisiones definitivas G6 + C3b

**Docs**
- `docs/NEXT_ACTION.md`: decisiones P1–P7 de G6, ambiente explícito de C3b, caja móvil, pruebas obligatorias, orden
  R17 → R18 y GO separados; estado de #467, #476, #478 y #479; preguntas abiertas nuevas.

## 2026-11-30 — SUNAT G6-1: credenciales SUNAT por empresa (PR abierto, sin fusionar ni desplegar)

**Added**
- `FiscalCredential` y migración `0201_fiscal_credential` (aditiva, con guarda de reversa).
- `store/fiscal_credentials.py`, `store/fiscal_credential_views.py` y las rutas `admin/fiscal-credentials/…`.
- Capacidades `sales.fiscal.credentials.view` y `sales.fiscal.credentials.manage` (concesión explícita).
- Interruptor `FISCAL_COMPANY_CREDENTIALS_ENABLED` (apagado), en `settings.py`, `deploy/.env.production.example` y
  `deploy/preflight.py`.
- Comando `fiscal_credentials_from_installation` (ensayo por defecto; sólo crea un borrador).
- Pantalla «Credenciales SUNAT» y su entrada de menú.
- `docs/adr-g6-fiscal-credentials-per-company.md`.

**Changed**
- `fiscal_config.resolve_credentials` admite `environment=` y, con el interruptor encendido, resuelve por empresa;
  apagado, sin cambios. `fiscal_preflight` sigue la misma resolución (`console_only` para la consola).
- `tax_id_change_problem`: con el interruptor encendido, el RUC de la instalación no se asigna ni se quita.
- `reseal_integration_secrets` vuelve a sellar también las credenciales por empresa.

## 2026-11-30 — SUNAT C3b, primera parte: guardas de ambiente en caja y cotizaciones (sin fusionar ni desplegar)

**Changed**
- Caja: el ambiente de SUNAT se fija al empezar el cobro y el comprobante sólo sale en ése. Un cambio de la consola en
  cualquier sentido antes del documento responde 409 `environment_changed` sin escribir nada.
- Caja: un ambiente que no se puede decidir es un 400 con el motivo, no un 500; un cambio mientras se revisan las
  credenciales es 409.
- «Emitir» sobre un pedido pagado: fija el ambiente tras revisar las credenciales; un cambio antes de la serie es 409.
- «Emitir» (D1): la pantalla muestra empresa, RUC, ambiente, tipo y serie antes de «Preparar»; en PRODUCCIÓN pide
  confirmar la emisión real y el servidor lo exige (`confirm_real_emission`); en BETA avisa que no tiene validez tributaria.
- Conversión de cotizaciones: manda `expected_environment`, con las reglas de la caja.
- Decisiones definitivas del propietario (2026-11-30): sin ambiente no se emite ningún comprobante nuevo, tampoco en
  BETA (409 `environment_missing`); en PRODUCCIÓN la caja y la conversión también exigen confirmar la emisión real
  (409 `production_confirmation_required`), con empresa, RUC, tipo y serie a la vista; la nota interna de la app móvil
  sigue igual. Códigos y cuerpos en `docs/sunat-estado-2026-11.md` §6.3.
- Revisión 2: un cambio de consola y una emisión no se cruzan (candado del ambiente); un documento de otro ambiente
  nunca se entrega ni se firma bajo un clic que confirmó otro.
- Caja y diálogo de conversión: ante el 409 muestran el ambiente nuevo, también en el texto de cada opción, y cobran
  sólo si se vuelve a pulsar.

**Added**
- Bitácora `fiscal_issue_refused` (motivo `environment_changed`) en cada negativa por ambiente, con la empresa.
- `store/test_sunat_c3b_env_guard.py`, con una carrera real de dos conexiones en ambos sentidos.
- `GET admin/orders/<id>/fiscal-document/context/`: lo que se emitiría, sin secretos.
- Playwright `e2e/fiscal-env.spec.ts` (Chromium y WebKit) y el trabajo de CI `e2e-fiscal-env.yml` (D3), sin SUNAT.

## 2026-11-30 — Ops: R17 candidata `d9500293` ensayada (sin desplegar)

**Ops**
- Kit `backups/release-r17/`: imágenes `rc-d950029` compiladas y fijadas; ensayo `R17_REHEARSAL_DONE fails=0`;
  `PREFLIGHT OK` y `ROLLBACK PREFLIGHT OK`. Sin migraciones. Espera «GO despliegue d950029 prod-02».

## 2026-11-30 — Ops: vista previa de stock real para R16

**Ops**
- Kit `backups/stockreal-preview-r16/` ensayado con archivos sintéticos: `VALIDATE_DONE mismatches=0`, producción sin
  cambios. No registra stock.

## 2026-11-30 — SUNAT C3b · guarda del ambiente fiscal (#476, abierto)

**Changed**
- Caja, conversión de cotizaciones y «Emitir» fijan el ambiente SUNAT al empezar y responden 409
  `environment_changed` ante un cambio BETA↔PRODUCCIÓN a mitad de la operación, sin escribir nada; rechazo auditado.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 8: pruebas de punta a punta (#473, en `master`, sin desplegar)

**Added**
- `frontend/e2e/trade-in.spec.ts` y `trade-in-support.ts`, con siete escenarios: recorrido completo con impresión
  idempotente y página pública sin importes, NO ELEGIBLE, VENCIDA derivada, capacidades (403), aislamiento entre
  empresas (404), 320 px y las pantallas de la fase 6. Datos sintéticos.
- `.github/workflows/e2e-trade-in.yml`: el primer trabajo de CI que corre Playwright, en Chromium y WebKit, sobre
  PostgreSQL desechable y Next en modo producción.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 7: evaluación guiada y cotizaciones de recepción (#472, en `master`, sin desplegar)

**Added**
- `/admin/trade-in/assessments/new`: evaluación guiada en cinco pasos (identificación, procedencia y seguridad, checklist
  técnico, resumen del cálculo, revisión); retoma con `?assessment=`; lista lo que está en curso y las comprobaciones
  abiertas sin evaluación para retomarlas o cerrarlas.
- `/admin/trade-in/quotes` y `/admin/trade-in/quotes/<id>`: lista por estado («Vencida» derivada), detalle de la
  revisión exacta, acciones según `actions`, ticket por la cola con `Idempotency-Key`, PDF A4 y 80 mm, enlace público.
- Menú «Parte de pago»: «Cotizaciones de recepción» y «Evaluar un equipo».
- API: `GET admin/trade-in/assessments/context/`, `GET admin/trade-in/tariff/choices/` (sin precios), `actions.quote` y
  `quote` en la evaluación, `public_url` y estado efectivo de las revisiones en la cotización.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 5c: enlace público por QR (#471, en `master`, sin desplegar)

**Added**
- `GET /api/trade-in/status/<token>/`: estado y vigencia de una revisión emitida por el token de su QR (clave derivada
  `trade-in-quote-status|`), sin sesión; lista cerrada sin importes ni identificadores; 404 idéntico para todo lo que no
  abre; límite `trade_in_quote_status` 30/min por dirección; `no-store`, `no-referrer`, `noindex` en toda respuesta.
- Página `/cotizacion-equipo/[token]` (noindex, no-referrer, sin medición), responsive desde 320 px.
- QR de la propia revisión en A4, ticket de 80 mm y ESC/POS; `render_a4` acepta un bloque `qr` opcional.

## 2026-11-29 — R16 desplegada (`fc8a9384`, migraciones 0194–0199)

**Ops**
- prod-02 pasa de R15 `af23e3b1` a R16 `fc8a9384` con «GO despliegue fc8a938 prod-02» (09:08–09:11 Lima). Backup
  previo `db-20261129-090851`; `R16_REHEARSAL_DONE fails=0` (segundo intento: el primero falló sólo porque el ensayo no
  montaba `backend/` para `store.test_preflight`; corregido en el kit, sin cambiar la release); preflights de
  despliegue y de vuelta atrás OK; `R16POST_DONE fails=0`.
- Incluye #457, #462–#466 (parte de pago fases 1–5b) y #468 (SUNAT C3a, apagado). No incluye #469.
- Sin cambios en `deploy/.env.production`, Caddy, CRM ni crontab. Vuelta atrás de código hacia R15 preparada
  (`backups/release-r16/rollback_r16_code.sh`); la de esquema necesita su propio GO.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 6: pantallas de tarifario, reglas y configuración (#469, en `master` `2766bb2b`, sin desplegar)

**Added**
- Panel › Ventas › «Parte de pago» (Tarifario, Reglas, Configuración), visible con cualquier capacidad
  `sales.tradein.*`; cada pantalla pide sólo lo que su endpoint contesta a quien mira.
- Tarifario: tabla con búsqueda, marca, estado y «sólo pendientes» (filtrados en el servidor), insignias «Pendiente de
  aprobación», «Desactivado» y «Sin precio en vigor», ficha con historial de versiones y acciones según `actions`;
  exportar .xlsx e importar con vista previa por filas. `file_too_large` (también el 413 del proxy), `preview_stale` y
  `preview_expired` se explican y ofrecen subir el archivo otra vez.
- Reglas: grupos y preguntas, versiones con sus reglas, borrador con condición según el tipo de respuesta, proponer,
  aprobar, rechazar y retirar según `actions`, y «Probar un caso» que explica lo que no se cuenta dos veces.
- Configuración: política (de sólo lectura sin `can.edit`; los bloqueos obligatorios no se apagan; bloqueos propios) y
  fuentes de verificación (crear, editar, desactivar; se abren en pestaña nueva sin referer).
- `AccessGuard` acepta `anyCapabilities` (sólo con empresa resuelta; ningún rol legacy las sustituye).

**Changed**
- `GET/PUT policy/`, `GET verification-sources/`, `GET rules/groups/` y `GET rules/factors/` devuelven `can`.
  `H412bFrontendLegacyRoleParityTest.EXPECTED` gana las tres pantallas (`sales.tradein.tariff.view`, sin puente).

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 5b: papeles de la cotización de recepción (#466) — en producción con R16 `fc8a9384`, 2026-11-29

**Added**
- A4, ticket de 80 mm y ESC-POS con QR para la cotización de recepción; cola de impresión (`Idempotency-Key`) con
  reimpresión de la revisión exacta; sin datos del cliente en los papeles.
- `manage.py cancel_trade_in_quote_print_jobs` (simulación por omisión, `--apply` para cancelar).
- Migración `0199_trade_in_quote_print` con guarda de vuelta atrás.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 5a: cotización de recepción (#465) — en producción con R16 `fc8a9384`, 2026-11-29

**Added**
- Cotización de recepción (`CRE-000001`, revisiones `-R2`…) generada desde una evaluación calculada o aprobada y
  elegible, que congela la evaluación y copia su instantánea.
- Estados: pendiente de aprobación, aprobada, emitida, aceptada, rechazada por el cliente, vencida, no aprobada,
  anulada, reemplazada. Aprobar y emitir rechazan una instantánea desfasada (`calculation_stale`).
- Vigencia exacta: emitida + horas de la empresa (96 por omisión), un instante absoluto. La zona horaria sólo cambia
  cómo se muestra. Aceptar rechaza una vencida aunque el cron no haya pasado.
- `manage.py expire_trade_in_quotes`: estampa las vencidas, idempotente.
- Revisión que recalcula con lo vigente sin tocar la anterior; revisar una aceptada exige motivo.
- `sales.tradein.approve_own` (concesión explícita) también para la aprobación de evaluaciones.
- Migración `0198_trade_in_quote` (una tabla, dos columnas con `db_default`, reparación de instalación nueva, guarda
  al final).

**Ops**
- R16 se desplegó sin la línea de crontab de `expire_trade_in_quotes`; instalarla necesita su propio GO. Sin ella, la
  lectura ya muestra «Vencida» y bloquea responder; sólo el estado guardado espera.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 4: evaluación y cálculo (#464) — en producción con R16 `fc8a9384`, 2026-11-29

**Added**
- Evaluación de un equipo (`EVA-000001`) sobre su comprobación de identidad, una entrada del tarifario (por id o desde
  el selector: exacta, comodín SIM/región, por nombre; `tariff_ambiguous` / `tariff_missing`), el cliente (obligatorio
  por omisión, D3) y las respuestas a las preguntas de las reglas en vigor.
- Cálculo congelado: veredicto de seguridad primero (NO ELEGIBLE = sin valor), todas las preguntas aplicables
  respondidas, versión de tarifa y de reglas en vigor, valor ofrecido ajustable con motivo (al alza sólo hasta el
  máximo y con aprobación), diferencia frente al equipo que se compra (nunca descuento).
- Aprobación por otra persona (`sales.tradein.approve`, concesión explícita) que rechaza un cálculo desfasado
  (`calculation_stale`) o un equipo que dejó de estar limpio.
- Migración `0197_trade_in_assessment` (dos tablas, una columna con `db_default`, reparación de instalación nueva,
  guarda al final).

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 3: elegibilidad y verificación asistida de identidad (#463) — en producción con R16 `fc8a9384`, 2026-11-29

**Added**
- Comprobación de cada equipo ofrecido: identificadores sólo como resumen con clave propia y últimos 4 (nunca enteros en
  base, respuestas ni auditoría); IMEI con dígito de control inválido = NO ELEGIBLE; duplicado contra el stock vivo y
  las comprobaciones abiertas de la misma empresa (un equipo vendido por la empresa sólo se informa: D9).
- Bloqueos con un mínimo obligatorio que ninguna empresa apaga, opcionales y propios por empresa; los calculados
  (IMEI inválido, duplicado) los decide el servidor.
- Registro asistido de la consulta manual en una fuente oficial de la empresa (IMEI 1, IMEI 2 y serie; sin API ni
  scraping; declaración para equipos sin fuente), con vigencia configurable; sin fotos de evidencia hasta D6.
- Capacidades de concesión explícita `sales.tradein.view` y `sales.tradein.value`; migración `0196_trade_in_eligibility`
  (cuatro tablas, tres columnas con `db_default` en la política, reparación de instalación nueva, guarda al final).

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 2: reglas de valorización (#462) — en producción con R16 `fc8a9384`, 2026-11-29

**Added**
- Grupos y preguntas de valorización de cada empresa (batería, estética, funcionamiento, reparaciones, accesorios u
  otro; combinar por la mayor o por suma; tope por grupo; componente; filtros por marca o modelo).
- Reglas por versión del conjunto completo: borrador, propuesta con instantánea congelada de grupos y preguntas,
  aprobación por otra persona (o propia con `approve_own` y motivo), rechazo, retiro; en vigor la más nueva que ya
  empezó, si no terminó.
- Cálculo puro (`trade_in_valuation.calculate`) según el ADR §6 y «Probar un caso» (`/api/admin/trade-in/rules/preview/`).
- Migración `0195_trade_in_rules` (cuatro tablas nuevas, aditiva, guarda de vuelta atrás al final). Sin capacidades
  nuevas: usa las del tarifario.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 1: tarifario de recepción por empresa (#457) — en producción con R16 `fc8a9384`, 2026-11-29

**Added**
- Tarifario de recepción de equipos usados por empresa: entradas con la identidad que usa la empresa (marca, modelo,
  capacidad, SIM, región, enlace opcional al modelo del catálogo) y versiones de sólo añadir con cinco importes
  Decimal separados (valor base, costo de reacondicionamiento, reventa estimada, margen, valor máximo), vigencia en el
  calendario de la empresa, historial con quién y cuándo, búsqueda, filtros, desactivación y reactivación.
- Aprobación de cambios relevantes (primer precio, subidas por encima de la tolerancia de la empresa, vigencia más
  larga, o todo cambio si la empresa lo pide), por otra persona o por quien lo propuso con `approve_own` y motivo.
- Exportación e importación de Excel (la exportación es la plantilla; vista previa y aplicación, todo o nada).
- Capacidades de concesión explícita `sales.tradein.tariff.{view,manage,approve,approve_own}`; API `/api/admin/trade-in/…`.
- Migración `0194_trade_in_tariff` (cuatro tablas nuevas, aditiva, con la guarda de vuelta atrás de las cotizaciones).

**Ops**
- Sin cambios en `deploy/` ni en Caddy: el Excel del tarifario usa el tramo general de 1 MiB y la vista lo limita a
  960 KB (413 `file_too_large`).

## 2026-11-27 (madrugada) — R15 desplegada

**Deployed**
- R15 `af23e3b1` en prod-02 (#443, #444, #445, #447), sin migraciones.

**Ops** (prod-02 `backups/`)
- `release-r15/`: despliegue, vuelta atrás y verificación posterior (`R15POST_DONE fails=0`).
- `stockreal-preview-r15/`: vista previa del stock real para R15 (en revalidación).

## 2026-11-27 — (Histórico) Release candidata R15 `af23e3b1` (desplegada después, ver arriba)

**Added**
- «Ingreso de inventario existente» como tipo de ingreso, aparte de las compras en Kardex, informes, vista previa y API v1 (#443).

**Fixed**
- «Lleva IMEI» sólo lo cambia quien tiene `products.manage`, también al quitar la serialización; no se enciende con equipos sin IMEI (#444).
- El enlace de una carga de equipos ya no desborda en teléfonos (#445).
- Textos de ayuda, accesibilidad y tamaño táctil de los tipos de ingreso (#447).

**Ops** (prod-02 `backups/release-r15/`; nada desplegado)
- Kit R15 fijado a `af23e3b1`, imágenes `rc-af23e3b`, ensayo `fails=0`, comprobaciones previas OK.

## 2026-11-26 (tarde) — R14 desplegada

**Deployed**
- R14 `c176bfea` en prod-02 (#432, #434 con `0193`, #435, #437, #438–#440).

**Data** (prod-02, con GO)
- «lleva IMEI» en las variantes #22 y #23.
- Sellos de generación (`pdf_generated_at`) de las 7 notas de venta restaurados desde `db-20261121-222417`.

**Tests** (en `master`)
- Pruebas de navegador de los flujos de R14 en escritorio y teléfono (#442).

**Ops** (prod-02 `backups/`)
- `release-r14-post/`: verificación posterior al despliegue sobre copias aisladas.
- `stockreal-preview/` adaptado a R14, con el informe de estantes cerrados para inventario inicial.

## 2026-11-26 — Release candidata R14 `c176bfea` (en `master`, sin desplegar)

**Added**
- Pantalla «Registrar equipo por escaneo» (`/admin/inventory/scan`): clasifica cada código leído y registra el equipo sólo al confirmar; un seminuevo entra pendiente de inspección (#437).
- Selector visual de equipos compartido por caja, listas de proveedor, «Registrar artículo» y escaneo; la lista de WhatsApp sólo propone las variantes que faltan (#438–#440).
- Aprobación explícita de precios y garantías en las cargas de equipos, con la migración `0193_unit_import_terms_approval` (#434).

**Fixed**
- Fijar una garantía de seminuevo exige `products.manage` en todas las puertas (#432).
- Una serie ya no puede ser el IMEI de otro equipo vivo, ni al revés, en ninguna puerta de entrada (escaneo, carga Excel, «Registrar equipos», recepción del proveedor); esas filas se rechazan (#437).

**Ops** (prod-02 `backups/release-r14/`; nada desplegado)
- Kit R14 fijado a `c176bfea`, imágenes `rc-c176bfe`, ensayo `fails=0`, preflights OK.

## 2026-11-25 (tarde) — R13.2 desplegada

**Deployed**
- R13.2 `c8a43215` en prod-02 (#426–#430: «Precio de venta» opcional en equipos nuevos, cada seminuevo sin precio se bloquea sólo a sí mismo, exportaciones con formato de plantilla e IMEI protegidos, simulación de 19 escenarios).
- Tarea horaria de cotizaciones vencidas (`expire_sales_quotes`, minuto :41).

**Data** (prod-02, con GO)
- Catálogo normalizado (roles y etiquetas de capacidad), 167 muestras de color aproximadas, enlace roto del producto 12 quitado.

**Fixed** (en `master`, sin desplegar)
- La auditoría de la propuesta de catálogo registra qué variantes se crearon «sin IMEI» (#435).

## 2026-11-25 — R13.2 preparada; siete notas y stock real listos para GO

**Fixed** (en `master`, sin desplegar)
- La garantía de un seminuevo sólo la fija quien tiene `products.manage`, también al cargar por Excel (se ignora con aviso; al aplicar una carga ajena con garantía o precio, se rechaza indicando las filas), al registrar equipos y al recibir de un proveedor (#432, `94b0fb39`). El precio de venta en la recepción del proveedor no cambia (ver `docs/NEXT_ACTION.md`).

**Ops** (fuera del repositorio, en prod-02 `backups/`; nada ejecutado en producción)
- Kit `release-notes7b`: restaurar el sello de generación de las 7 notas desde `db-20261121-222417`, ensayado 72/72.
- Kit `stockreal-preview`: vista previa de los archivos reales del stock en una copia aislada, validado.

## 2026-11-24 — R13.1 desplegada (`bf6a3307`) y nuevas funciones en `master` (`b8610b07`)

**Deployed**
- R13.1 `bf6a3307` en prod-02 (sólo código; #419–#423).

**Added** (en `master`, sin desplegar)
- «Precio de venta» opcional en la plantilla de equipos nuevos, con propuesta y confirmación (#426).
- Exportaciones con formato de plantilla, IMEI ocultos o completos según permiso (#428).

**Fixed** (en `master`, sin desplegar)
- Un seminuevo sin precio ya no bloquea a sus hermanos; caja, pago y entrega aplican la misma regla (#427).

**Changed** (en `master`, sin desplegar)
- Las exportaciones de equipos ocultan IMEI y serie a quien no tiene `inventory.adjust` (#428).

## 2026-11-24 — Post-R13 en `master` (`bf6a3307`, sin desplegar)

**Fixed**
- La caja rechaza al escanear un equipo de una variante en borrador (#422).
- Tabla de seminuevos con «Editar» visible y tarjetas en móvil; aviso de variante en borrador al recibir (#423).
- Textos de recepción, foco al registrar equipo y cortes de línea en 390 px (#422).

**Added**
- `expire_sales_quotes --dry-run`, estado anterior en la auditoría y vigilancia del log en `healthcheck.sh` (#420).

## 2026-11-24 — STOCK-REAL-READY (#421)

**Added**
- `store.test_stock_real_simulation`: simulación de la carga del stock real en 13 escenarios, sobre las vistas reales,
  con el stock y el Kardex comprobados antes y después de cada uno.

**Changed**
- La fila de ejemplo de las plantillas de stock lleva un IMEI sintético evidente.

**Docs**
- `docs/carga-stock-real.md`: cómo exportar lo ya cargado antes de llenar, qué pasa con el IMEI de un equipo dado de
  baja y cómo correr la simulación y su ejecutor portátil.

## 2026-11-24 — Release R13 desplegada en prod-02 (`f47bd477`)

**Deployed**
- Olas 1 a 3 del plan comercial y guardas de reversión, con las migraciones `0187`–`0192`. Backup previo `db-20261124-140538`.

## 2026-11-25 — Release R13 preparada (`f47bd477`)

**Fixed**
- Las migraciones `0189`–`0192` se niegan a revertirse mientras exista un ticket de cotización, en lugar de quedarse a medias (#417).

**Docs**
- `docs/NEXT_ACTION.md`: release candidata, ensayo, vuelta atrás y GO solicitado.
- `docs/despliegue-produccion.md` §7: redacción del paso 5.

## 2026-11-25 — Plan maestro comercial: olas 2 y 3 en `master`

**Added**
- Menú por tareas, panel semanal de proveedores y precio sugerido.
- Archivo y eliminación segura de variantes, y editor de catálogo con búsqueda.
- Plantillas de carga de stock real, conciliación y anulación por lote.
- Regla de licencia de fotos e informe de salud de imágenes.
- Cotizaciones comerciales con parte de pago referencial.
- Fotos reales confirmadas por seminuevo.

**Docs**
- `AGENTS.md` §6: variables y limitaciones del entorno E2E.

## 2026-11-24 — UNIT-PHOTO-02: fotos reales de cada seminuevo (rama, sin PR ni despliegue)

**Added**
- Cada foto de un seminuevo dice qué lado muestra (principal, frontal, posterior, laterales, bordes, defecto con su descripción, otra); una es la principal.
- Confirmación «Confirmo que esta foto es de este equipo exacto» (permiso «Inspeccionar seminuevos»): marca el archivo como foto propia verificada; auditada.
- Ordenar, elegir la principal, reemplazar en el mismo lugar y eliminar fotos desde Inventario › Seminuevos, con teclado o arrastrando.
- `manage.py unit_photo_report` (sólo lectura) para el ensayo de la release.
- Migración `0192_unit_photo_provenance`.

**Changed**
- Sólo cuentan las fotos confirmadas: sin ellas un seminuevo no se publica (`photo_not_attested`) ni se ofrece en la web.
- La tarjeta, la galería, el carrito y la línea del pedido de un seminuevo muestran sólo fotos de ESE equipo, o «Sin fotos de este equipo»; nunca la foto del catálogo ni la del acabado.

## 2026-11-24 — TRADE-IN-QUOTE-00: equipo ofrecido en parte de pago, referencial, en la cotización (rama, sin fusionar ni desplegar)

**Added**
- Bloque opcional «Equipo ofrecido en parte de pago (referencial)» en las cotizaciones: equipo, capacidad, color, estado y batería declarados, accesorios, últimos 4 dígitos del IMEI, precio que pide el cliente (interno), valorización estimada y notas (internas).
- Saldo estimado a pagar (total cotizado − valorización), sólo mostrado: no cambia el total, el IGV ni la venta.
- El bloque se imprime en A4, 80 mm y ESC/POS con la leyenda «Valorización referencial sujeta a inspección; no es crédito, pago ni compra. No es comprobante de pago.»
- Migración `0191_trade_in_quote` (una tabla nueva, aditiva).

**Changed**
- Convertir en venta una cotización con parte de pago avisa que la parte de pago aún no se aplica; la venta se cobra completa.

## 2026-11-24 — SUPPLY-MARGIN-01: precio sugerido de las ofertas de proveedor (rama, sin fusionar ni desplegar)

**Added**
- Margen sobre el costo (0–500 %) y paso de redondeo por empresa (Configuración › Precio sugerido de ofertas de proveedor), sólo para quien ve costos; cambiarlos exige además `settings.manage`. Migración `0190_supplier_margin`.
- «Precio sugerido» junto al precio actual en el panel «Semana», en la lista de ofertas y en la vista previa del Excel (y en el ensayo del asistente de texto), sólo con `costs.view`.
- «Usar sugerido» en el formulario de la oferta: sólo llena el precio; nada se guarda hasta guardar.

**Unchanged**
- Ningún precio cambia solo: ni el de la oferta, ni el publicado de la variante. La importación aplica los precios del archivo con las mismas decisiones y confirmaciones.

## 2026-11-24 — CATALOG-ADMIN-UX-B: el editor de modelos a escala (rama, sin desplegar)

**Added**
- Búsqueda (nombre, dirección, alias) y filtros (categoría, activo, variantes incompletas, combinaciones sin variante, sin paleta) de la lista de modelos en el servidor, con paginación opcional y el estado de la paleta en cada fila; el panel los guarda en la dirección.
- `POST/DELETE /api/admin/catalog/models/<pk>/exclusions/` y el panel «Combinaciones que no existen».
- «Crear variante» por línea (nuevo / seminuevo) y `valid_without_variant_by_line` en el resumen de la paleta.
- Precio y publicación en la fila de cada variante; resumen de equipos y estado de imágenes.

**Changed**
- El detalle del modelo lee el historial de todas sus variantes de una vez: el número de consultas ya no crece con las variantes.
- Un modelo sin paleta no crea variantes desde la paleta (409 `no_palette`); el editor lo avisa y pide confirmación para clasificar un producto.
- Los colores de un modelo van primero en su paleta; los demás de la empresa, aparte.
- `PUT /api/admin/products/<pk>/variant/` acepta `expected_model_id`, `expected_condition_line` y `expected_option_ids`: si la variante cambió, 409 `stale` y nada se escribe.

## 2026-11-24 — SALES-QUOTE-01: cotizaciones comerciales (rama, sin fusionar ni desplegar)

**Added**
- Cotizaciones comerciales (`/admin/sales/quotes`): crear, editar un borrador, revisar lo ya ofrecido (la revisión anterior queda «Reemplazada»), duplicar, aprobar, marcar como enviada y registrar si el cliente aceptó o rechazó.
- Numeración `COT-` por empresa, vigencia, condiciones comerciales impresas y notas internas que no se imprimen.
- Convertir en venta desde la cotización, con las reglas de la caja y sin cobrar dos veces; si el precio cambió, se ven los dos totales y alguien decide.
- PDF A4, PDF de 80 mm y ticket en la impresora térmica por la cola de impresión.
- Capacidades `sales.quotes.view`, `sales.quotes.manage` y `sales.quotes.approve`; migración `0189_sales_quote`.
- Comandos `expire_sales_quotes` (cron) y `cancel_sales_quote_print_jobs` (antes de volver atrás).

**Changed**
- La cola de impresión cancela un ticket sin pedido de un tipo que no conoce, en vez de detenerse.

## 2026-11-24 — IMG-GATE-01: la foto propia de una variante necesita licencia verificada (PR abierto, sin fusionar)

**Changed**
- Una variante de equipo muestra en la tienda su foto propia sólo si es un archivo de la empresa con la licencia verificada; si no, la foto verificada del acabado de su color, o «Imagen pendiente». Una URL externa nunca se muestra en una variante. Vale para la página del modelo, el catálogo, `/product/<variante>`, JSON-LD, Open Graph, carrito, checkout, pedidos y la API v1.
- `/product/<variante>` declara como canónica `/modelo/<modelo>?variante=<variante>` y su enlace «Ver todas las opciones» abre esa variante.
- Los productos sin modelo no cambian (decisión del propietario pendiente; IMG-HEALTH los lista).
- Revisión del #408:
  - la portada de un modelo sin colores pasa por la misma licencia;
  - JSON-LD y Open Graph sólo publican fotos propias no demostrativas;
  - el sitemap no lista variantes en `/product/`;
  - «exigir imagen para publicar» usa la regla de fotos públicas;
  - pedidos y carrito leen las fotos en una sola consulta.

**Added**
- Galería de producto en el panel: origen, licencia verificada, «Registrar procedencia», «Verificar licencia» y el aviso «No visible en la tienda hasta verificar la licencia» en variantes.
- `manage.py report_image_health --company <slug>` y «Salud de las imágenes» (`GET /api/admin/catalog/image-health/`): informe de sólo lectura, nunca borra.

**Deploy**
- Sin migraciones. Las variantes con sólo fotos propias sin verificar o externas pasan a «Imagen pendiente»: contarlas en el ensayo con `report_image_health`.

## 2026-11-24 — INV-LOAD-02: cargar el stock real con dos plantillas, comprobarlo y anular una carga (rama, sin desplegar)

**Added**
- Plantillas «Stock de equipos nuevos» y «Stock de seminuevos», generadas desde el registro de columnas del importador; la hoja fija la línea y la fila de ejemplo no se carga.
- «Anular esta carga»: anula todos los equipos de una carga aplicada con líneas de corrección del Kardex, todo o nada, con motivo, auditada e idempotente.
- Informe «Antes y después» de una carga, en CSV y Excel.
- `manage.py check_unit_stock` y «Conciliación de equipos» en el panel (sólo lectura).
- Procedimiento `docs/carga-stock-real.md` (Fase K).

**Changed**
- La plantilla de nuevos rechaza columnas de seminuevos; una fila de la otra línea es error de la fila.
- «Inventario-adjust» y la carga de stock por cantidad responden 409 `busy` ante un bloqueo mutuo.
- El asistente de importación reconoce las dos plantillas.
- Anular un ingreso de inventario inicial ya no cierra el inventario inicial de ese estante.

## 2026-11-24 — VARIANT-SAFE-01: eliminar o archivar variantes sin perder datos (rama, sin desplegar)

**Added**
- Archivar y desarchivar variantes, con motivo y auditoría; una archivada sale de la tienda, la caja, las cargas, los resolutores y del conjunto «existente» de la paleta. Migración `0188_variant_safe` (aditiva).
- Eliminar definitivamente una variante sin historial, con motivo y su nombre escrito; capacidad `products.delete`, otorgada a los roles con `company.manage`.
- `GET /api/admin/products/<pk>/deletion-check/`: qué impide eliminar o archivar, en castellano.
- Acciones Desactivar / Archivar / Eliminar en el editor del modelo; «Archivada» en la matriz de la paleta.
- `ProductModel.is_active`: un modelo inactivo sale de la tienda pública.

**Changed**
- Imágenes, carritos, reseñas, códigos, compatibilidades de accesorio y códigos de proveedor ya no se borran en cascada con un producto; un modelo con variantes no se puede borrar.
- El admin de Django ya no borra productos.
- Una variante archivada nunca recibe stock: ni por traslado pendiente, ni moviendo un equipo, ni por la carga de stock, la recepción o la caja.

## 2026-11-24 — SUPPLY-WEEKLY-01: la semana de las listas de proveedor

**Added**
- `GET /api/admin/supplier-offers/weekly/`: una fila por proveedor × variante con opciones por rol, oferta, stock propio aparte y el cambio contra la lista anterior (nuevo, precio cambió, cantidad cambió, retirado, no mencionado, sin cambio).
- Pestaña «Semana» en Ofertas de proveedores.
- La vista previa de una lista parcial nombra las ofertas vigentes que no menciona, sólo como información.
- Una fila del Excel que es una combinación válida sin variante lo dice (`combinacion_valida_sin_variante`) y ofrece «Crear variante».

## 2026-11-24 — USED-READY-01: un seminuevo se vende como ESE equipo (rama, sin desplegar)

**Added**
- Por equipo seminuevo: inspección (pendiente, aprobada o rechazada, con nota, quién y cuándo), publicación propia, garantía en días, estado funcional, defectos y accesorios. Migración `0187_used_unit_readiness` (aditiva).
- Garantía por defecto de seminuevos configurable por empresa (`used_warranty_days`); vacía = sólo el texto de la política.
- Capacidad `inventory.units.inspect`, otorgada a los roles con `company.manage`.
- Rutas `POST …/units/<id>/inspection/` y `…/publication/`, auditadas; columnas opcionales en la plantilla de equipos.

**Changed**
- La web ofrece un seminuevo sólo disponible, con precio, inspección aprobada, publicado y con al menos una foto real.
- Caja, búsqueda del cajero, entrega de pedidos y el escritor único de stock rechazan un seminuevo sin inspección aprobada (409 `unit_not_inspected`).
- Ningún seminuevo existente se publica ni se aprueba solo: tras el despliegue todos salen de la web y de la caja hasta inspeccionarlos.
- Un equipo devuelto vuelve a inspección.

## 2026-11-23 — INV-LOAD-01: cargar el stock real sin compras ficticias (PR abierto, sin fusionar)

**Changed**
- Inventario inicial por tandas: un producto en una sucursal admite otra carga de inventario inicial mientras su Kardex allí sólo tenga líneas de inventario inicial. Una venta, compra, traslado, corrección, baja o apartado lo cierra. Misma regla en «Recibir mercadería», la carga de equipos y «Registrar equipo».
- Unas notas internas de equipo de más de 300 caracteres son un error claro (antes se recortaban en silencio).
- **Para quien llama a la API:** `notes` de más de 300 caracteres ahora responde 400 con `field` en las notas: en el registro (`POST /api/admin/inventory/units/`), la edición (`PATCH /api/admin/inventory/units/<id>/`) y la recepción (`lines[i].units[n].notes`, antes admitía 2000). Antes se guardaban recortadas.
- El inventario inicial se decide con el estante bloqueado, igual en la recepción, la carga de equipos y «Registrar equipo»: una venta, un apartado o una baja no puede colarse entre la comprobación y el ingreso. `receive_units` bloquea el estante antes que los identificadores, como dice el orden de bloqueo del módulo. Una recepción de inventario inicial que pasa un artículo a control por equipo bloquea antes el producto (orden producto → estante). Un bloqueo mutuo responde 409 `busy`, sin escribir nada, en «Registrar equipo», la carga de equipos, el alta de artículos, la recepción rápida de la caja y la recepción de una línea de proveedor (`store/db_busy.py`).
- Indicar un proveedor exige poder verlos (`products.view` o `costs.view`). Sin ese permiso, la columna «Proveedor» es un error de la fila y el registro responde 403 `suppliers_forbidden` antes de buscar el proveedor.

**Added**
- Plantilla de equipos: «Proveedor» (nombre o RUC, sólo de la empresa), «Fecha de ingreso» (no futura, no antes de 2000; vacía = hoy), «Notas internas» y «Detalles para el comprador». Una «Fecha», «Notas» u «Observaciones» genérica de un archivo anterior sigue sin leerse.
- Previsualización de la carga de equipos: aviso de número de serie ya registrado en otro producto y simulación por sucursal × producto (antes → después) con movimientos por tipo.
- «Registrar equipo»: tipo de ingreso (inventario inicial / compra), proveedor y fecha de ingreso opcionales.
- Sin migraciones.

## 2026-11-23 — POS-ORDER-ARRIVAL-01: el equipo de un pedido pagado, en caja

**Fixed**
- «Llegó el equipo» ya no deja entrar como stock libre el equipo que espera un pedido pagado de esa sucursal: 409 `pending_order_line`, salvo confirmación con motivo, que queda auditada.
- La respuesta de una línea bajo pedido recibida en caja nombra la sucursal donde entró el equipo, no la de la caja.
- El equipo registrado en caja guarda si su IMEI se leyó con el lector o a mano.

**Added**
- `pending_order_lines` por combinación y `can.receive_on_order` en las configuraciones de la caja.
- En la caja, «Es del pedido #N (cliente)» entrega el equipo a su pedido.

## 2026-11-23 — Coordinación de producción: un solo ejecutor

**Added**
- Regla «Un solo ejecutor en producción» en `AGENTS.md` §10: GO exacto por operación y SHA, comprobar el estado real del servidor, trabajar bajo el candado de producción y no empezar mientras otra sesión despliegue o migre.

**Changed**
- El despliegue de LABEL-04 (`16189e4`) queda documentado como cambio productivo con autorización no acreditada.
- La release del #396 (`edbeeb0`) y la retirada del enlace roto del producto 12 quedan ensayadas y pendientes de su GO. Producción sin cambios.

## 2026-11-23 — Fases 1.1 y 1.2: base de producción `16189e4`

El despliegue de LABEL-04 (`16189e4`) llevó a producción el código de la Fase 1.2 (`0185`). La normalización y las muestras están ensayadas de nuevo sobre esa base y siguen pendientes de su GO; de las muestras sólo se aplicarían las 167 aplicables. La caja sólo mostrará fotos con licencia verificada (#396).

## 2026-11-23 — Fases 1.1 y 1.2: preparación del GO (sin cambios en el código)

Las precondiciones de la normalización están revalidadas, igual que los colores y capacidades oficiales (0 fuera de la matriz).

El informe clasificado de imágenes queda fuera del repositorio:
- 0 propias verificadas;
- 36 de terceros sin autorización;
- 22 de origen desconocido.

Las muestras aproximadas se aplican en dos lotes: 167 con el GO y 38 dudosas sólo si se aprueban. Producción sin cambios.

## 2026-11-23 — Fase 1.2: foto principal en el carrito y fotos públicas sólo con licencia verificada (#393)

**Changed**
- El carrito y el checkout muestran la foto principal del color elegido. Nunca muestran la de otro acabado.
- Una foto de acabado sale en la tienda sólo cuando su licencia está verificada en el panel. Hasta entonces el color sigue con «Imagen pendiente».

**Added**
- Aviso en el panel «No visible en la tienda hasta verificar la licencia».
- Las fotos propias se verifican con «Confirmé que es una foto propia de la tienda».

**Fixed**
- Los resúmenes del panel (presentación, licencias y cobertura) cuentan como pendientes las fotos que esperan la verificación.

Sin migración nueva. La release es `d32f43b` (incluye `0185`) y está sin desplegar.

## 2026-11-19 — LABEL-04 · Las etiquetas salen solas en su impresora

**Added**

- Cada impresora tiene un tipo (tickets o etiquetas) y la de etiquetas el rollo cargado.
- Al ingresar mercadería, las etiquetas del rollo cargado salen solas en la impresora de etiquetas automática; el ticket sigue saliendo en la de tickets.
- Botón para mandar un lote de etiquetas a la impresora desde el panel.

## 2026-11-23 — Fase 1.2: catálogo visual de equipos nuevos (#387–#390)

**Added**
- `manage.py reference_matrix` y `docs/catalog-reference-matrix.csv`: modelo × capacidad × color × SIM/versión, con los números de modelo.
- `manage.py report_finish_coverage`: qué colores de cada modelo tienen foto. El panel («Imágenes») lista los que no tienen.
- `manage.py import_finish_images`: fotos por acabado desde un manifiesto con procedencia y licencia. Todo o nada e idempotente.
- Vista de cada foto (principal, frontal, posterior, lateral) y «Reemplazar foto» sin perder su lugar.
- Muestras de color «aproximadas (pendiente de validación comercial)» y muestra propia por modelo.

**Fixed**
- «Llegó el equipo» en la base de desarrollo SQLite.
- Textos cortados en móvil en la galería por acabado y en «Imágenes».

Migración `0185` (aditiva). Sin desplegar. Detalle en `docs/adr-catalog-reference.md` §10–§11.

## 2026-11-22 — Fase 1.1: «Región» es procedencia; #23 fuera de la normalización

«Región» indica el mercado donde Apple vendió el equipo, no dónde funciona. La variante #23 no tiene equipo que lo compruebe, así que queda como está; la normalización se limita a los roles y las capacidades. Simulación v2 verde; producción sin cambios. Detalle en `docs/adr-catalog-reference.md` §9.5.

## 2026-11-22 — Fase 1.1: simulación final de la normalización en producción

Simulación final con el código de producción (`ed9f5e0`) sobre una copia aislada del backup `db-20261122-142233`: los cambios aprobados se aplican por las vistas del panel ya desplegadas, en una sola transacción, sin código nuevo. Producción sin cambios; GO pedido en `docs/NEXT_ACTION.md`. Detalle en `docs/adr-catalog-reference.md` §9.4.

## 2026-11-22 — Fase 1.1: normalización del catálogo de equipos (#383)

**Added**
- `manage.py normalize_device_catalog`: asigna los roles de capacidad y color y escribe las capacidades como el catálogo, ordenadas por tamaño, para una empresa; simulación por defecto, idempotente y auditado.

**Changed**
- La auditoría de opciones y atributos del catálogo guarda el valor anterior; el orden de una opción debe ser un entero desde 0.

Sin desplegar; producción sin cambios. Detalle en `docs/adr-catalog-reference.md` §9.

## 2026-11-22 — Catálogo de iPhone importado en Black Dog Store

Catálogo de referencia cargado en prod-02 (55 modelos, 618 opciones, 208 números de modelo) e importados los 49 modelos completos: 21 nuevos ocultos y 28 enlazados a los existentes. No se publicó nada ni se crearon variantes, equipos o stock. Los 6 modelos incompletos quedan pendientes de revisión. Detalle en la entrada del 2026-11-22 de `02_ESTADO_ACTUAL.md`.

## 2026-11-22 — Fase 1 del catálogo de iPhone en producción

`ed9f5e0` desplegada en prod-02 con `0181`–`0184`. El catálogo de referencia todavía no se ha cargado ni importado. Detalle en la entrada del 2026-11-22 de `02_ESTADO_ACTUAL.md`.

**Fixed**
- Pruebas: los workers paralelos ya no borran la carpeta de archivos de los demás (#379).

## 2026-11-21 — R12b en producción (comprobantes)

`4a3ce34` desplegada en prod-02 con `0177`–`0180`. Detalle en la entrada del 2026-11-21 de `02_ESTADO_ACTUAL.md`.

**Changed**
- Notas de venta y tickets con el diseño nuevo: ESC/POS, ancho por impresora y logotipo opcional.
- Cada línea de pedido guarda el nombre con que se vendió, para que una reimpresión salga igual aunque el producto cambie de nombre.
- Registro de comprobantes emitidos fuera del sistema.

## 2026-11-20 — Catálogo maestro de iPhone · Fase 1 completa (PR A–G, en master, sin desplegar)

Migraciones aditivas `0181`–`0184`. Nada desplegado ni importado en producción. Desplegar requiere un GO del propietario con SHA y alcance; importar el catálogo en producción requiere otro GO.

**Added**

- **Catálogo de referencia (PR A):** iPhone con datos oficiales de Apple. Son 55 modelos, desde el original hasta iPhone 18 Pro, 18 Pro Max y Duo. Cada modelo trae capacidades, colores en inglés y español, SIM por región y números de modelo, y dice su fuente y cuán completo está. Un validador revisa el archivo en cada cambio y rechaza precios, stock, imágenes y fuentes que no sean oficiales.
- **Carga e importación (PR B):**
  - El catálogo se carga a la plataforma con `load_reference_catalog`, que tiene simulación.
  - Cada empresa importa los modelos que elige. Quedan ocultos, con sus capacidades, colores, SIM y regiones, sin variantes ni stock.
  - Un color renombrado por la tienda sigue renombrado al reimportar.
  - Las combinaciones imposibles (una SIM que no existe en una región) no se pueden crear.
- **Galería por color (PR C):** cada color tiene su galería; se sube una vez y la usan todas sus variantes. Cada imagen guarda su origen, su licencia y quién la verificó, y sin origen no se sube. El informe de imágenes cuenta los colores sin foto y las licencias sin verificar.
- **Configurador en la ficha pública (PR D):**
  - El bloque del Manual V4, en claro y en oscuro.
  - `?variante=` abre esa opción, y la dirección cambia al elegir sin recargar la página.
- **Panel (PR E):**
  - Pantalla «Catálogo de referencia»: elegir, previsualizar e importar ocultos.
  - «Imágenes por acabado».
  - Modelo destacado y orden de sus opciones.
  - «Configuración comercial», con un enlace a cada sección.
- **Caja (PR F):**
  - «Vender equipo por modelo», con el mismo catálogo de la tienda.
  - «Llegó el equipo» registra el equipo sin salir de la caja y crea la variante para la tienda física, sin publicarla en la web.
  - Cada equipo recibido guarda su proveedor.
- **Pruebas (PR G):**
  - Matriz de pruebas de la lista del propietario (`docs/catalog-reference-test-matrix.md`).
  - Compra web completa desde la ficha del modelo hasta el pedido pagado con ese equipo, con la pasarela falsa de las pruebas.
  - Métricas a 375 px: sin saltos y la foto principal como elemento LCP.
  - Precio por variante, modelo sin stock propio y dos cajas que crean la misma variante a la vez.
  - «Bajo pedido» nunca muestra el stock, el costo ni el nombre del proveedor.
  - Con el archivo real, iPhone 17 Pro e iPhone 16 ofrecen exactamente sus capacidades y colores.
  - Importar dos veces un modelo que ya se vende no toca precios, fotos ni stock.
  - La caja cuenta en la base lo que escribe una venta rápida.

**Changed**

- Sin foto propia ni de su color, una opción muestra «Imagen pendiente», nunca la foto de otro color. Un recurso demostrativo se rotula «Imagen referencial».
- Se puede elegir un color que no existe en la capacidad elegida: la capacidad cambia a la más cercana y la ficha lo avisa. Recorrer los colores devuelve la capacidad elegida.
- «Bajo pedido» sólo aparece con una oferta que se puede comprar, y el plazo sólo si se conoce.
- Un IMEI que ya está en otro equipo de la empresa se rechaza diciendo qué equipo lo tiene.

**Fixed**

- (PR D) Al cambiar de color nunca se ve la foto anterior.
- (PR D) En escritorio, el resumen ya no tapa los colores y la foto fija ya no queda bajo la cabecera.
- (PR D) «Atrás» abre la opción que dice la dirección.
- (PR G) En «Imágenes por acabado» el foco ya no se pierde en tres casos:
  - al quitar la última foto de un color que salió de la paleta, va al título del panel;
  - el título de un color muestra un anillo de foco visible;
  - desmarcar la licencia de una foto propia ya no tira el foco.
- (PR G) La prueba de navegador de la descripción con formato vuelve a pasar (había dos botones «Cancelar» en el editor del modelo; el fallo era anterior a la Fase 1).
- (PR G) Las capacidades que crea la importación se ordenan por tamaño (256 GB, 512 GB, 1 TB) y no por su texto.
- (PR G) El carrito y el resumen del checkout muestran la foto del color elegido, o «Imagen pendiente», y ya no la inicial del nombre.
- (PR G) Un equipo nuevo en el carrito ya no dice «Batería: no informado».
- (PR G) En el teléfono, el carrito y el checkout ya no se salen de la pantalla con un nombre de variante largo.
- (PR G, revisión de #377) Una foto demostrativa en el carrito se rotula «Imagen referencial», como en la ficha.
- (PR G, revisión de #377) El gris neutro ya no se muestra como color en ningún chip, tampoco en los colores creados desde listas de proveedor.
- (PR G, revisión de #377) Tras «Guardar muestra», el foco queda en el color, y el negro también se puede elegir.
- (PR G) Los colores importados ya no se ven todos con el mismo punto gris. Cada chip muestra la foto de su color, si no la muestra que puso la tienda, y si no sólo su nombre. El panel avisa «Muestra sin configurar» y permite elegirla.

## 2026-11-19 — Borde de la tienda listo para el CRM (en PR)

**Fixed**

- Las subidas de imágenes, evidencias y libros, y la importación de productos, ven la IP real del cliente detrás de Cloudflare.

**Added**

- Ruta opcional para publicar el CRM en el mismo servidor, sin tocar las rutas, cabeceras ni límites de la tienda.

## 2026-11-18 — WIN-003D-1 · El agente de impresión no se queda colgado con Windows

**Fixed**

- Si Windows deja de responder a la impresora, el agente retiene ese ticket (pudo salir), termina y la tarea programada lo vuelve a arrancar; no pide más trabajo hasta que la cola responde.

## 2026-11-19 — Comprobantes profesionales y personalizables (en master)

**Added**

- Diseño de la nota de venta por empresa: título, logo (tamaño y alineación), datos de contacto, mensajes de agradecimiento, posventa y comercial, garantía, pie, orden de bloques, desglose de impuestos y densidad, con vista previa antes de guardar.
- La nota muestra descuentos por línea y globales, desglose referencial de base e IGV, efectivo recibido y vuelto.
- Logo en el ticket térmico y vista previa térmica en el panel.

**Changed**

- La nota de venta ya no lleva leyendas («No es una serie fiscal», «control interno», «sin validez»). Su cabecera es «NOTA DE VENTA», con un diseño premium en A4 y 80 mm.
- Boleta y factura (A4, 80 mm y térmica) tienen un diseño más claro y el mensaje de agradecimiento después del bloque fiscal. Sus datos fiscales no cambian.
- Una reimpresión conserva la descripción, la variante y el diseño con que se emitió la nota.

**Fixed**

- La etiqueta «Delivery Arequipa» ya no llega a otras empresas.

## 2026-11-18 — R9 y R10 en producción

**Added**

- En los artículos que piden IMEI, la serie es opcional si el equipo trae un IMEI válido (#335).
- «Anular ingreso» y «Cambiar variante» para equipos mal registrados, sin editar el historial (#336).
- Traslado de equipos entre sucursales leyendo cada equipo al salir y al llegar (#337).

**Fixed**

- Una transferencia llega con el mismo valor con el que salió: equipos con y sin costo, y accesorios con unidades sin costo y con costo (#338).

**Changed**

- El costo de un equipo en tránsito no se corrige hasta que llega.

## 2026-11-17 — WIN-003C · Impresoras USB del equipo del agente (PR #333, borrador)

**Added**

- Una impresora puede estar «en el equipo del agente (USB)», sin dirección de red. El agente la reconoce por su id del panel y declara qué impresoras atiende, así que puede haber varias PC con agente en una sucursal.
- El panel dice qué agente está en línea y si alguna impresora no tiene agente compatible conectado.

**Changed**

- La cola y la caja dicen «Entregado a la impresora» en lugar de «Impreso»: el papel sólo lo confirma quien está en el mostrador.
- Un ticket que no se sabe si salió ya no se reintenta solo. Reenviarlo pide confirmar que no salió y queda auditado.

## 2026-11-17 — INV-OPENING-01 (Excel) · Inventario inicial en la carga de equipos

**Added**

- La carga Excel de equipos también distingue una compra del inventario inicial.

## 2026-11-17 — FONTS-LOCAL-01 · Fuentes servidas desde el proyecto

**Changed**

- Las fuentes se sirven desde el propio proyecto (licencia OFL 1.1) y ya no se descargan de Google al construir, lo que eliminaba los fallos intermitentes de build.

## 2026-11-17 — INV-OPENING-01 · Compra o inventario inicial

**Added**

- «Recibir mercadería» distingue una compra a proveedor del inventario inicial, que queda como «Stock inicial» en el Kardex. Sólo se acepta en artículos sin movimientos en esa sucursal.

## 2026-11-17 — INV-INTAKE-GUARD-01 · Guardas de ingreso de equipos

**Changed**

- «Recibir mercadería»: una variante de un modelo empieza «Contar por equipo». Pasar una variante nueva a por cantidad pide confirmar un aviso; una seminueva no se puede pasar. El estado del equipo se ofrece según la línea, también en «Registrar equipo».
- Un equipo sin estado en una variante seminueva se guarda «Usado», por cualquier puerta.
- «Recibir mercadería» desde un producto lleva al asistente cuando el producto es una variante de un modelo.

**Fixed**

- Todo ingreso de equipos (`receive_units`) rechaza un equipo cuyo estado contradice la línea de su variante (`condition_line_mismatch`).
- Toda compra o stock inicial por cantidad de una variante seminueva se rechaza (`used_requires_units`). Siguen funcionando las salidas, las correcciones, las devoluciones y las transferencias.
- La carga Excel de equipos lo rechaza por fila y vuelve a comprobarlo al aplicar, con un mensaje propio para los trabajos previsualizados antes de esta regla. La carga de stock en modo inicial lo rechaza por fila.
- Revisión independiente: la lista pegada trata igual las líneas por equipo al revisar y al agregar, y lleva el modelo de cada variante. Un estado estético en una variante nueva ya no se envía sin que se vea.

## 2026-11-17 — INV-INTAKE-BULK-01 · Ingreso rápido en «Recibir mercadería»

**Added**

- «Pegar varios» en una línea por equipo: IMEI por Luhn, «serie IMEI» como un equipo, vista previa enmascarada con repetidos, ya presentes y no reconocidos; confirmación antes de agregar; hasta 500 códigos.
- «Aplicar a todos» para costo, estado estético, batería y precio propio, con los permisos de cada fila; sólo completa lo vacío salvo que se pida reemplazar.
- Volver a escanear el código de un accesorio suma +1 a su línea.
- Ctrl/⌘+Enter pasa de «Artículos» a «Revisar» con las mismas comprobaciones.
- Sugerencia «¿Quitar la S inicial?» para una serie de 13 caracteres leída de la caja de Apple (no se quita sola). Sin migración, sin cambios en el servidor.

## 2026-11-17 — RESOLVER-CAPACITY-FALLBACK · Capacidad por nombre también en el asistente de proveedores

**Changed**

- El asistente de proveedores reconoce la capacidad por rol o, si la empresa no asignó ese rol, por el ÚNICO atributo llamado como una capacidad. Es la misma regla A1b de la lista pegada. Si hay dos atributos con ese nombre, ninguno cuenta.
- «Preparación del catálogo»: la capacidad reconocida sólo por su nombre es un aviso (`warning`), no una falta.

**Fixed**

- «Guardar paleta» en la página del modelo envía `expected_option_ids`. Si otra persona guardó antes, no pisa su paleta: conserva lo marcado en memoria, compara las dos versiones y deja elegir entre «Usar la versión del servidor» y «Aplicar mis cambios sobre la versión actual» (después hay que guardar). Sin migración.
- Un alias con separador ya no se acepta en un atributo de tipo color, tenga el rol que tenga.

## 2026-11-17 — PALETTE-SUGGEST-01 · Paleta propuesta desde las variantes

**Added**

- `suggested_option_ids` en la paleta de un modelo: las opciones que ya usan sus variantes (sólo de la empresa, todos los roles). Sólo lectura.
- «Proponer desde las variantes (N opciones)» en «Opciones de este modelo»: marca lo sugerido; se guarda con «Guardar paleta», como siempre.
- «Paletas por armar» en Productos › Modelos (`GET /api/admin/catalog/palette-suggestions/`, `products.view`): modelos sin paleta con su propuesta por atributo, confirmación modelo por modelo con `products.manage`. Sin migración.

**Fixed**

- La paleta de un modelo ya no hace una consulta por variante (`product_model` diferido).
- Revisión independiente: «Paletas por armar» ya no puede reemplazar una paleta guardada entretanto. El PUT admite `expected_option_ids` y responde 409 si la paleta cambió; si cambió la propuesta, no guarda. El foco se conserva al cancelar y al guardar.

## 2026-11-17 — V4-VARIANT-URL · Dirección por variante en la ficha V4

**Added**

- `/v4/modelo/<slug>?variante=<slug>` abre la ficha V4 con esa variante nueva elegida desde el primer HTML. Un valor que no es una variante nueva del modelo se ignora.
- Al cambiar la elección, la dirección se actualiza con `window.history.replaceState` (sin historial, sin salto y sin pedir la página al servidor), conservando las UTM.
- JSON-LD: el `Product` y la `Offer` de cada variante apuntan a su propia dirección `?variante=`. La canónica sigue sin el parámetro. La V3 no cambia. Sin migración.

## 2026-11-17 — P2 · F5c · Control de afirmaciones

**Added**

- `claims_check.find(text)`: frases vetadas o condicionadas por el Manual V4 §21, sin distinguir mayúsculas ni tildes y con límites de palabra. Sólo aconseja.
- `POST /api/admin/claims/check/` (`products.manage`, `company.manage` o `inventory.adjust`; hasta 20 000 caracteres; 120/min). Sin migración.
- `ClaimsHint` bajo los textos que publica la tienda: descripciones, escala de estado, detalles de usados, portada, servicios, preguntas y campañas. Nunca impide guardar.

## 2026-11-17 — V4-SEO · Datos estructurados de la V4

**Added**

- Con la V4 elegida: JSON-LD `ProductGroup` (variantes nuevas con su `Offer` en soles y su disponibilidad real; seminuevos sin Offer) y `BreadcrumbList` en `/v4/modelo/<slug>`, e `ItemList` de modelos en `/v4`. Con V3 no se emite nada.
- OpenGraph de la ficha V4 con imagen absoluta y dirección canónica. Sin migración.

## 2026-11-17 — P2 · F5a · Interruptor de diseño de la tienda

**Added**

- `StorefrontPageSettings.storefront_design` (`v3`/`v4`, por defecto `v3`), migración aditiva 0172 con `db_default`. Necesita su propia ventana de despliegue.
- Control «Diseño de la tienda: V3 (actual) / V4 (vista previa)» en Configuración › Escaparate, con enlace a `/v4` y confirmación antes de guardar V4. El cambio queda auditado.
- Con `v4`: `/` y `/modelo/<slug>` redirigen (307) a la V4, que se indexa con canónica absoluta y entra en el sitemap. Con `v3` nada cambia. Volver a V3 tarda como mucho 15 s.
- Pasar a V4 en producción es decisión del propietario, después de adoptar formalmente el Manual V4.

**Fixed (revisión independiente)**

- `deploy/healthcheck.sh` acepta el 307 de `/` hacia `/v4` (y exige 200 en `/v4`) en lugar de avisar cada 15 minutos.
- Cambiar la portada o el diseño exige alcance de toda la empresa (WRITE-SCOPE-01).

## 2026-11-17 — CATALOG-READINESS-01 · Preparación del catálogo

**Added**

- «Preparación del catálogo» al inicio de Productos › Modelos: qué le falta a la empresa (roles de capacidad y color, paletas, escala de estado, sucursal, categorías; SIM, región, accesorios y alias como avisos) antes de registrar su inventario con el asistente de proveedores y «Recibir mercadería», con el enlace a la pantalla que lo corrige.
- `GET /api/admin/catalog/readiness/` (`products.view`, sólo lectura, la empresa del contexto). Sin migración.

## 2026-11-17 — WIN-003B · Agente de impresión con térmica USB en Windows (PR #313)

**Added**

- El agente de impresión puede entregar los tickets a una térmica USB de una PC con Windows, por su cola de impresión y en RAW. La cola se elige en el propio equipo, nunca desde el servidor.
- `--check`, `--list-held` y `--release-held`, y un instalador de tarea programada para Windows.

**Fixed**

- El agente se presenta con su propio nombre: el cortafuegos web de producción bloqueaba el de Python.
- El diario del agente vive junto a su configuración. Tiene que poder escribirse antes de imprimir, y un ticket que no se sabe si salió no se vuelve a imprimir solo.
- Un fallo de Windows a medio escribir un ticket ya no se reintenta solo cuando la cola pudo empezar a imprimirlo.
- El instalador sólo cambia permisos dentro de su propia carpeta.

## 2026-11-17 — P2 · F3 · Accesorios V4: tres huecos

**Fixed**

- Un accesorio en stock que la empresa deja pedir al proveedor ofrece «Pedir al proveedor», como la ficha de producto.
- Con varias ofertas a la vez, cada botón dice en su nombre accesible de qué accesorio es.
- Tras una negativa `unit_taken`, la ficha V4 vuelve a leer el modelo y la tarjeta deja de decir «En stock».

## 2026-11-16 — P2 · F4 · Imágenes propias

**Added**

- Informe «Imágenes por reemplazar» en el panel (Productos y variantes): qué modelos, variantes y productos muestran imágenes que la tienda no subió, agrupados por dominio, con el enlace para editar cada ficha y para subir imágenes en lote.
- `GET /api/admin/catalog/image-sources/` (`products.view`, sólo lectura, la empresa del contexto). Sin migración.

## 2026-11-16 — P2 · F3 · Accesorios en la ficha V4

**Added**

- La vista previa `/v4/modelo/<slug>` muestra «Compatible con {modelo}» con los accesorios que cargó la tienda: foto, nombre, precio, disponibilidad y «Agregar al carrito». Los agotados se ven como «Agotado». Sin accesorios no aparece nada.

**Changed**

- En la V4, los selectores siguen el orden capacidad, color, SIM y región, y SIM y región sólo se muestran cuando de verdad cambian entre variantes (cuando la API mande el rol de cada atributo). La V3 no cambia.

## 2026-11-16 — D1 · Rol de los atributos en la API pública

**Changed**

- La API pública de modelos incluye el rol de cada atributo (capacidad, color, SIM, región u otro), para que el configurador ordene y muestre sólo los selectores que varían.

## 2026-11-16 — P2 · F3 · Accesorios compatibles

**Added**

- Cada modelo tiene su lista ordenada de accesorios compatibles, de la misma empresa y auditada. Se edita en el panel, en la página del modelo.
- La ficha pública del modelo (`/api/catalog/models/<slug>/`) trae `accessories`: sólo los activos y publicados, con precio y disponibilidad. La V4 los mostrará más adelante.
- Migración `0171_accessory_compatibility` (sólo una tabla nueva, sin datos). Necesita su propia ventana de despliegue.

## 2026-11-16 — CATALOG-FROM-PRICE · «Desde S/» con lo que se puede comprar

**Fixed**

- El precio «Desde» de un modelo ya no muestra el de una variante agotada cuando hay otra a la venta; una variante bajo pedido cuenta con el precio de la oferta.

## 2026-11-16 — P2 · F2 · LCP de la ficha V4, portada y cabecera V4

**Added**

- Portada de la vista previa `/v4`, hecha sólo con datos de la tienda: hero sólo si la tienda escribió sus textos, modelos con su precio real o «Agotado» y campañas vigentes. No se indexa.
- Cabecera V4 con el logotipo horizontal en escritorio, el isotipo en el móvil y los enlaces Catálogo, Servicio (sólo si hay servicios) y Carrito.

**Changed**

- La ficha `/v4/modelo/<slug>` llega pintada desde el servidor, con nombre, precio y foto principal prioritaria, y lee el modelo una sola vez por petición. La V3 no cambia.

## 2026-11-16 — A11Y-WARN-01 · Contraste del texto de aviso

**Fixed**

- El texto de aviso se lee con contraste AA también sobre el blanco cálido de la marca.

## 2026-11-16 — P1-02 · Listas de proveedor: «sellado», importes ambiguos, cabeceras y alias de modelo

**Changed**

- «sellado» propone «nuevo», con su motivo, y una persona lo confirma. Junto a una palabra de «no nuevo» sigue siendo una duda.
- Un importe ambiguo como «3,999» se marca como costo eligiendo su lectura (miles o decimales). Sin permiso de costos sigue oculto.

**Added**

- Una línea con sólo un modelo conocido es una cabecera: las líneas siguientes sin modelo lo heredan, a la vista y confirmándolo en cada una.
- «Guardar «15PM» como alias de un modelo…», donde se espera el modelo. La persona elige el modelo y lo confirma.

## 2026-11-16 — STOREFRONT-CTA-CLEAN · Botones del héroe por pares

**Fixed**

- La portada ya no guarda un botón con texto y sin destino, ni al revés. La validación estaba en el modelo equivocado y nunca se ejecutaba.

## 2026-11-16 — P2 · F1 · Vista previa del configurador V4

**Added**

- Vista previa `/v4/modelo/<slug>` con el diseño del Manual V4: galería grande, selectores accesibles con teclado, resumen fijo con la opción, el precio y la disponibilidad, la garantía sólo si está configurada y una franja de soporte. No se indexa y no cambia la V3.

**Changed**

- La lógica de la ficha de modelo pasa a hooks compartidos (`lib/model-configurator.ts`), sin cambiar el marcado de la V3.

## 2026-11-16 — SEO-03 · Canónicas de las páginas públicas

**Added**

- La portada, el catálogo, contacto, nosotros, servicio técnico y las políticas declaran su URL canónica. El catálogo filtrado ya no compite con el catálogo, y el catálogo tiene título propio.

## 2026-11-16 — INV-RECV-SIMREG · SIM y región al proponer el catálogo desde una lista pegada

**Added**

- «Proponer lo que falta» reconoce la SIM y la región con las opciones y los alias de la empresa, reutiliza la variante que ya existe y sólo crea una opción nueva si la persona la marca.

## 2026-11-16 — INV-DRAFT-01 · Borradores de recepción recuperables

**Added**

- «Recibir mercadería» guarda el borrador en el servidor mientras se trabaja. Al volver se puede recuperar o descartar. Caduca a las 24 horas y se borra al confirmar. Nunca crea stock.

## 2026-11-16 — SEO-02 · Datos estructurados

**Added**

- La tienda publica para los buscadores sus datos (Store), los de cada producto con su precio y su disponibilidad real (Product/Offer) y las migas de pan, sin inventar nada.

## 2026-11-16 — INV-GRADES-01 · Escala de estado editable

**Added**

- Catálogo › Modelos › Escala de estado: «Editar» cambia la descripción, el orden y si está activo. El nombre sólo cambia mientras ningún equipo tenga ese grado.

## 2026-11-16 — B1-SIMREG · SIM y región desde el asistente de proveedores

**Added**

- El asistente de listas de proveedor permite, con «Gestionar productos» y confirmación, crear una opción de SIM o de región que la empresa no tenía y añadir una opción existente a la paleta del modelo, sin salir de la pantalla.
- `PUT /api/admin/catalog/models/<id>/palette/` admite `add_option_ids`: añade sin quitar nada.

## 2026-11-15 — SEO-01 · Indexación de la tienda

**Added**

- `robots.txt` y `sitemap.xml` generados para el dominio de cada tienda.

**Fixed**

- Las imágenes para compartir usan el dominio real, no `localhost`.
- La descripción del sitio ya no es el texto de garantía.
- Producto y modelo llevan URL canónica.
- Las rutas privadas no se indexan.
- Un producto o modelo inexistente no se indexa.

## 2026-11-15 — P1-01 · Listas de proveedor: palabras de estado y disponibilidad

**Changed**

- El asistente de listas de proveedor detiene, con su motivo, las líneas que dicen «agotado», «sin stock», «caja abierta», «CPO», «reacondicionado», un porcentaje o un importe con «k». Ya no se guardan como oferta nueva y disponible ni se leen como importe.

## 2026-11-15 — INV-S5-01 · La primera recepción puede contar un producto por equipo

**Added**

- «Recibir mercadería»: casilla «Contar por equipo (serie o IMEI)» para un producto que aún no se controla por serie y no tiene stock. Al confirmar, el producto pasa a control por equipo y se reciben sus equipos.

**Changed**

- Una línea por cantidad de una variante de modelo que todavía podría ir por equipo muestra un aviso.

## 2026-11-15 — B1-0b-2 · Importes en las cargas de productos y de stock (#292 fusionado en `237ed15`, sin desplegar)

**Fixed**

- «S/.1500» ya no se lee como 0,15; «$1500», «1800 2000», «1800,2000», «１５００», «15S/00» y «1 5 0 0» ya no se aceptan como otro importe.
- Un texto con más de 2 decimales o una celda numérica con más decimales que su columna ya no se redondean en silencio; el costo de stock conserva hasta 4 decimales de una celda numérica.
- Una celda numérica (13.125) ya no se rechaza como «ambigua».
- «S/» sólo se acepta cuando la moneda guardada de la empresa es PEN.
- Los importes por encima del tope de su columna se rechazan en la vista previa; aplicar ya no da un error 500.

**Changed**

- Una vista previa preparada antes de este cambio se rechaza al aplicar («Subir el archivo otra vez»).

## 2026-11-15 — B1-0b-2 · Decisiones de decimal explícito, precisión y texto con 2 decimales (documentación)

**Changed**

- Se registran las decisiones D-B1-0b-2f (decimal explícito, sólo cifras 0–9, sin símbolos incrustados ni espacios entre cifras) D-B1-0b-2g (precisión por columna, también para la celda numérica de Excel) y D-B1-0b-2h (todo texto con 2 decimales como máximo; 3 o 4 decimales del costo de stock sólo por celda numérica). Sin cambios de código.

## 2026-11-15 — LEGAL-POLICIES-01 · Políticas legales editables (URGENTE)

**Added**

- Políticas de privacidad, de cookies y de WhatsApp/CRM por empresa, editables en Administración › Configuración › Políticas legales, con borrador, vista previa y publicación separada.
- Páginas públicas `/cookies` y `/privacy/whatsapp`; `/privacy` muestra la política publicada.
- El pie de la tienda enlaza los tres documentos y las preferencias de cookies.

## 2026-11-15 — Prueba aleatoria de la IA de inventario (#287 fusionado en `630d49c`)

**Fixed**

- Las comprobaciones de fugas de `test_inventory_ai_structured` ya no fallan por azar cuando el `ref` aleatorio contiene las cifras buscadas (#287, sólo pruebas).

## 2026-11-15 — B1-0b-1 · Costos de inventario (#285 fusionado en `9ab8430`, sin desplegar)

**Fixed**

- Un costo de equipo, de línea bajo pedido, de stock inicial del registro guiado o de referencia escrito «5.500» ya no se guarda como 5,50: se rechaza explicando las dos lecturas. Dos importes en una entrada, más de 2 decimales y monedas escritas también se rechazan (#285).
- Los costos internos de 4 decimales ya no se convierten en texto al recibir una línea bajo pedido (#285).
- En la carga de equipos, una celda numérica se lee como número, y un error de costo no muestra el importe a quien no tiene `costs.view` (#285).
- El costo de referencia con un número enorme o con exponente devuelve un mensaje, no un error 500 (#285).

**Proposed**

- B1-0b-2: cargas de productos y de stock con la política de moneda aprobada el 2026-11-15 («S/» sólo con PEN; «$» y USD rechazados). Auditoría registrada; sin implementar hasta revisar archivos representativos.

## 2026-11-14 — B1-1 · Asistente de listas de proveedor (#283 fusionado en `f35bd6f`, sin desplegar)

**Added**

- Pantalla «Actualizar lista de proveedor»: pegar una lista de WhatsApp, leerla con el vocabulario y el resolutor del servidor, clasificar los importes a mano, escribir el precio y guardar sólo las configuraciones limpias por el importador de B0 (#283).

**Fixed**

- En la vista previa de texto, un importe suelto ya no se pone solo como costo (#283).
- Un color compuesto («glaciar blanco») nunca se recorta: se retiró la elección de palabras, y una corrección del texto que quita palabras de un color recibido deja la línea bloqueada; la pantalla muestra lo recibido y lo corregido (#283, D-B1-5).

**Proposed**

- B1-0b: corregir los otros analizadores que leen «5.500» como 5,50 (auditoría registrada; B1-0b-1 hecho en #285).

## 2026-11-14 — B1-0 · Importes ambiguos (#281 fusionado en `9f5410a`, sin desplegar)

**Fixed**

- Un precio o un costo escrito «5,500» (o «1800,2000») ya no se guarda como 5,50 (o 1800,20): se rechaza explicando por qué. Afecta a ofertas, registro guiado, carga de ofertas y recepción bajo pedido (#281).

**Decided**

- D-B1-1 a D-B1-4 aprobadas (DEC-SUPPLIER-LIST-01).

## 2026-11-13 — A2-2 · Vocabulario de proveedores en el panel (#279 fusionado en `f0b2c87`, sin desplegar)

**Added**

- Pantalla «Vocabulario de proveedores» con alias por ámbito y «Probar una descripción» sobre el resolutor; alias en las opciones de la paleta del modelo; sólo frontend (#279).

**Fixed**

- Deuda de A1b-2b: casilla «Publicado» bloqueada mientras no se sepa si es un borrador; aviso de datos desactualizados tras una relectura fallida; «Crear variante» ya no reaparece durante la relectura (#279).

## 2026-11-13 — A2-1 · Alias de catálogo y resolución comercial (#277 fusionado en `9841966`, sin desplegar)

**Added**

- Vocabulario de proveedores por empresa (`CatalogAlias`, migración `0168`): palabras de modelo, nombres de modelo y textos de opción, con colisiones, auditoría y endpoints `…/catalog/aliases/`, `…/catalog/vocabulary/` y `…/catalog/resolve/` (#277).
- Resolución de sólo lectura de una descripción de proveedor en configuraciones con estado y regla R-COL para colores compuestos (#277).

**Changed**

- Las cargas de productos, ofertas y equipos, y el emparejador de texto, leen por alias, sin tildes y con la capacidad sin espacio, y lo dicen en la fila. Lo que antes se resolvía se resuelve igual (#277).
- El emparejador de texto admite SIM y región. Una oferta que coincide en parte nombra lo que falta y nunca la elige (#277).

**Pending**

- R-4: P1 y P2 (P4 aprobada: línea sin color = `incompleta`); A2-2 frontend; B1.

## 2026-11-13 — A1b-2b · «Cockpit» del modelo (#275 fusionado en `fc0a513`, sin desplegar)

**Added**

- Página del modelo: resumen, «Crear variante» desde la paleta con nombre propuesto editable, estados Borrador / Habilitada / Publicada, «Habilitar para la venta» con «publicar» opcional y filtro «Por revisar»; sólo frontend (#275). Requiere `0165`–`0167` en producción.

**Pending**

- Deuda de frontend: casilla «Publicado» en borradores durante la carga de la paleta, estado desactualizado tras una relectura fallida, «Crear variante» momentáneo durante la relectura (PR pequeño antes de la auditoría comercial).

## 2026-11-12 — A1b-2a · Borradores de variante y habilitación comercial (#274 fusionado en `e796795`, sin desplegar)

**Added**

- Variantes creadas desde la paleta como borradores con procedencia inmutable (`draft_origin`) y habilitación comercial explícita y auditada (`sale_enabled_at/by`); endpoints `…/models/<pk>/variants/` y `…/products/<pk>/enable-sale/`; migración `0167` (#274).

**Changed**

- El panel ya no publica ni pone «bajo pedido» un borrador pendiente (`draft_pending`); tienda, API v1 y caja lo excluyen. Productos históricos sin cambios.

**Pending**

- `0165`–`0167` sin desplegar. A1b-2b (frontend) en curso; columna «Origen» en la reimportación.

## 2026-11-12 — A1b-1 · Columnas por rol y nombre de modelo normalizado (#271 fusionado en `402ce17`, sin desplegar)

**Pending**

- `ProductModel.normalized_name` único por empresa (migración `0166`, se detiene ante colisiones; compuerta `check_model_names` con código de salida 0/2 y `--fill`; claves vacías o desfasadas de la ventana del código anterior detectadas y reparadas, nunca fusionadas), «SIM» y «Región» en las plantillas de productos, equipos y ofertas, exportación por rol, capacidad por rol en el reconocedor, `resolve_variant_spec` con históricos y caché por pasada, `update_attribute` con el campo correcto; contrato público sin cambios (#271). Endpoint de crear variante desde la paleta fuera hasta D-A1b-2/3.

## 2026-11-12 — A1 · Paleta por modelo (#269 fusionado en `27e3503`, sin desplegar)

**Added**

- Roles semánticos de atributos, paleta por modelo (`ModelOption`, migración `0165`), validación de variantes contra la paleta, panel «Opciones de este modelo»; contrato público sin cambios (#269).

**Pending**

- Columnas por rol en importar/exportar y nombre de modelo normalizado (A1b); A2 y B1 por decidir.
## 2026-11-12 — `reconcile_payments` en el cron de producción (PAY-RECONCILE)

**Changed — OPERACIÓN**

- Cron de producción: 2 líneas nuevas (conciliación cada 5 min con `flock` y `timeout`; aviso cada 15 min). Sin cambios de código ni de credenciales (pasarela en TEST). Interruptor `backups/RECONCILE_PAYMENTS_OFF`.

## 2026-11-12 — Despliegue R4.5 (`e0290c1`)

**Released — DESPLEGADO**

- Producción pasa de `fc72201` a `e0290c1`: #264, #254, #255, #256, #257, #261 (F1), #262 (B0) y #265. Migración `0164` aplicada antes del cambio de código (6,3 s). Caddy: 2 líneas (#257), aplicadas sin reiniciar el contenedor.
- Quedan fuera #162, #249 y #266; #267 (esta documentación) se fusiona después sin volver a desplegar.

## 2026-11-11 — R4.5 integrado en master (sin desplegar)

**Changed**

- Fusionados en orden: #264, #254, #255, #256, #257, #261, #262, y la documentación #258, #259 y #263. Producción sigue en R4.4 `fc72201`.
- Migración nueva en master: `0164_supplier_offer_reimport_controls` (aditiva).
- 2026-11-12: fusionado #265 (`e0290c1`).

**Fixed**

- Una acción de abastecimiento («No se pudo abastecer», confirmar o recibir una línea) y un pago web sobre la misma oferta ya no se bloquean mutuamente; los bloqueos de fila con join sólo toman su propia fila (#265).
- Terminar una regla de pago fijo ya no vuelve a anular un vencimiento que alguien anuló a mano en ese instante (#265).

**Pending**

- PR #266: prueba E2E `catalog-editor` al día con el editor de descripciones (sólo pruebas).
- `reconcile_payments` en el cron y el cambio de Caddy de #257: preparados y no aplicados.

## 2026-11-11 — ADR comercial aprobado, F1 y B0 (PR #261 y #262, fusionados en R4.5, sin desplegar)

**Added**

- ADR CATALOG-COMMERCIAL-01 aprobado y fusionado (#260).
- Aviso interno y auditoría cuando un pago deja un pedido con faltante de stock (#261).
- Fecha del mensaje y revisión de repeticiones en las cargas de ofertas de proveedor (#262).

**Fixed**

- Un pedido con faltante de stock o sin pagar ya no se puede marcar como listo, enviado ni entregado (#261).
- Volver a cargar la misma lista de proveedor ya no repone unidades vendidas, no renueva la vigencia y no revive ofertas vencidas sin revisión (#262).
- La vista previa de ofertas ya no envía el costo del proveedor a quien no tiene `costs.view` (#262).
- Repetir una cantidad declarada antes, con otra fecha, ya no repone unidades vendidas sin confirmación, aunque el proveedor haya enviado otra cantidad entremedio (#262).
- Pruebas intermitentes: `H412bRefreshRevocationTest` y suites de Jest sensibles al tiempo (#264, sólo pruebas).

## 2026-11-10 — Imágenes por variante, cargas masivas, pagos fijos y tramos de subida (PR #254–#257, fusionados en R4.5, sin desplegar)

**Added**

- Galería por variante en «Modelos y variantes», con vista previa antes de subir, principal y portada del modelo.
- «Nuevo pago fijo» en Finanzas.
- Plantilla de relación para imágenes en lote.

**Fixed**

- La portada de un modelo ya no acepta imágenes de otra empresa y libera la que reemplaza.
- La carga normal de productos ya no añade códigos a un producto reconocido sólo por su nombre.
- Las vistas previas desfasadas de imágenes y productos responden 409 `preview_stale`.
- Las fotos de unidad y las listas de precios de proveedor de más de 1 MB ya no responden 413.
- La ficha del modelo abre en la imagen principal.

## 2026-11-09 — Despliegue R4.4 (`fc72201`)

**Released — DESPLEGADO**

- Producción pasa de `ac6cb6e` a `fc72201`. Incluye #250 (descripciones con formato) y la documentación #248 y #253; queda fuera #249.
- Sin migraciones. Respaldo `20261109-185030`, restauración aislada PASS, humo R4.4 PASS en producción.
- La ficha del iPhone 13 Pro Max ya no muestra marcas literales, a 1280 y 390 px; «Leer más» funciona.
- Vigilancia a los 30 minutos: 0 respuestas 5xx y 0 errores en los logs.

**Pending**

- Revisión visual del panel «Modelos y variantes» por el propietario, sin guardar cambios.
- Decisión sobre la presentación de la descripción en la aplicación móvil (API v1).

## 2026-11-09 — CATALOG-RICH-DESC-01 fusionado en master `f3cf39c` (#250; desplegado en R4.4)

**Verified**

- Árbol idéntico al commit revisado `ea9127d`. CI de master verde al primer intento (backend y frontend).
- Sobre el master nuevo: Jest enfocado 143/143, backend enfocado 115 OK, E2E del editor y de la tienda.
- SEO sin marcas, descripciones antiguas iguales que antes y contratos de API (`description` como cadena) sin cambios.

**Known risk**

- La app móvil (API v1) recibe Markdown: debe renderizarlo o usar un texto derivado antes de publicarse (decisión pendiente).

## 2026-11-07 — Descripciones con formato en modelos y productos (CATALOG-RICH-DESC-01, fusionado el 2026-11-09 en `f3cf39c`; no desplegado)

**Added**

- Editor de descripciones con barra de formato:
    - negrita, cursiva, títulos H2 y H3, listas y enlace;
    - separador, deshacer/rehacer y atajos Ctrl+B/I;
    - vista previa y contador de caracteres;
    - pegado de ChatGPT que conserva la estructura.
- Ficha pública y detalle de «Modelos y variantes» con la descripción formateada. En la ficha, una descripción larga se pliega con «Leer más».
- Detalle del modelo con miniatura de la imagen y la dirección plegada.

**Fixed**

- Las marcas de Markdown ya no aparecen en la ficha, en los metadatos ni en las tarjetas.
- La descripción de un modelo ya no se corta en silencio a 5000 caracteres. El máximo es ahora 20000 y, si se supera, se rechaza con un aviso.

## 2026-11-06 — Despliegue R4.3 (`ac6cb6e`)

**Released — DESPLEGADO**

- Producción pasa de `1894551` a `ac6cb6e`. Incluye #245, #246 y #247; quedan fuera #248 y #249.
- Respaldo `20261106T202559Z`, restauración aislada PASS, humo R4.3 PASS en producción.
- Migración de datos `0163` sin cambios en los datos. Sólo se recrearon backend y frontend.
- Vuelta atrás sólo de código, a `release-1894551`.

## 2026-11-06 — #245 + #246 + #247 en master `ac6cb6e` (R4.3; desplegado el mismo día)

**Changed**

- #245 `2e866f3`: aserciones por resultado en la carrera entre la carga de ofertas y el pago (sólo prueba, DEC-INV-07).
- #246 `16279aa`: 403 para permisos insuficientes de costo y precio en 12 puertas de administración (DEC-INV-05).
- #247 `ac6cb6e`: quien cuenta no aprueba (403 `count_self_approval`), con el permiso explícito «Aprobar recuentos propios». Incluye la migración de datos `0163`, que no lo concede a nadie (DEC-INV-06).

**Verified**

- CI de master verde. Backend 9.839, Jest 3.328, E2E 109/109 y recorrido de usuario 11/11 sobre `ac6cb6e`.
- `0163` ensayada sobre la copia del respaldo de producción: roles sin cambio y 0 con el permiso. La vuelta atrás a R4.2 es sólo de código.

## 2026-11-06 — Despliegue R4.2 (`1894551`)

**Released — DESPLEGADO**

- Producción pasa de `75a8f2d` a `1894551`. Incluye #232–#244; quedan fuera #245–#248.
- Respaldo `20261106-094920`, restauración aislada PASS y humo R4.2 PASS, en la copia y en producción.
- Sin migraciones. Sólo se recrearon backend y frontend (16 s hasta quedar sanos).
- Vuelta atrás sólo de código, con las imágenes `rollback-75a8f2d`.

## 2026-11-06 — QA del master final y decisiones DEC-INV-05/06/07 (desplegado en R4.2; DEC-INV-05/06/07 en R4.3)

**Verified**

- Master `1894551`: backend 9.791, Jest 3.315, E2E 104/104 y recorrido de usuario 11/11, sobre el SHA final.

**Proposed (fusionados después en `ac6cb6e`; ver arriba)**

- #245: aserciones por resultado en la carrera entre la carga de ofertas y el pago (sólo prueba).
- #246: 403 para permisos insuficientes de costo y precio.
- #247: separar quién cuenta de quién aprueba, con permiso explícito para equipos pequeños (migración de datos 0163).

## 2026-11-06 — Inventory hardening: #243 + #239 + #240 + #241 + #242 (en master `cbd8293`, desplegado en R4.2)

**Security**

- Una vista previa de importación vencida o desfasada ya no se aplica (#241).
- Un recuento en revisión ya no se puede cambiar, y la aprobación aplica sólo lo revisado (#240).
- El servidor rechaza los costos enviados por quien no puede registrarlos, en todos los caminos (#242).

**Added**

- Búsqueda y «Sólo con cantidad» en el borrador de transferencias (#239).
- «Volver a edición» con motivo en los recuentos (#240).

**Fixed**

- La lista de productos de una transferencia se cortaba en 100 y no mostraba los nombres (#239).
- La prueba de 205 filas del asistente de recepción pasaba de su límite en CI (#243).

## 2026-11-05 — Inventory operations revamp: #232 + #233 + #234 + #235 (en master `98d820d`, desplegado en R4.2)

**Changed**

- Recibir mercadería: una lista de WhatsApp de origen propio pasa de «Carga masiva» al asistente de recepción, que la analiza solo.
  - Cada seminuevo muestra su campo de precio y su estado («Pendiente de precio») sin abrir la fila.
  - «Mismo precio a los elegidos» cambia sólo los equipos elegidos. Un importe con coma se rechaza con un mensaje.
- Recuentos: «Abrir recuento» lleva a la pantalla de conteo con la sucursal nombrada y los productos con stock listados.
  - Un pendiente no se ajusta al aprobar.
  - El historial tiene «Continuar» o «Ver», y un filtro «Borrador».
  - Un borrador se puede anular.
- Importaciones: el estado dice si se importó algo («Vista previa · aún no se ha importado nada»), con conteos exactos y la acción siguiente («Descargar los N errores», «Subir el archivo corregido»).
- Centro de operaciones: ocho tareas en orden de trabajo; cada tarjeta bloqueada dice qué permiso falta.

**Removed**

- Registro de equipos desde el lector de «Carga masiva» (`text-preview/units/preview`), que no llevaba precio de venta. El camino único es «Recibir mercadería».

**Security**

- Auditoría del 2026-11-05: un hallazgo ALTO, costos visibles en las importaciones, que existía desde antes. Lo corrige el PR #236 (SEC-IMPORT-01, fusionado en `bbeeff6`).
  - Sin `costs.view`, el detalle, la vista previa y `errors.csv` de una importación ya no muestran costos.
  - Los trabajos de stock de otra sucursal ya no se leen ni se aplican.

## 2026-11-04 — Despliegue R4.1: DOC-PREVIEW-03 + SALES-EMAIL-03 + INV-RECEIVE-PRICE-03 + INV-TEXT-03 + DOC-DESIGN-03

**Released — DESPLEGADO**

- Producción pasa de `17ed87f` a `75a8f2df65a75526769ebd7832ffb92f18cb6e08` (2026-11-04, ~12:40 Lima), con GO explícito del propietario. PR #226, #227, #228, #229 y #230. CI 8/8 en el SHA exacto y workflows de master en verde.
- Imágenes `blackdog-backend:release-75a8f2d` (`502ca1d5ed36`) y `blackdog-frontend:release-75a8f2d` (`f0541f198ff8`); archivos clave del backend en la imagen idénticos al commit. Imágenes R4 conservadas como `rollback-17ed87f`.
- Respaldo nuevo `20261104-122806` de base y archivos en su propia carpeta de release, copia externa con SHA-256 coincidentes y restauración aislada PostgreSQL 16.15 PASS: 134 tablas, 2.088 filas con hash, 133 secuencias, 0 restricciones o índices inválidos. Sobre esa copia: migraciones, código R4 con el esquema nuevo (`check` limpio, plan vacío, humo R4 PASS) y humo posdespliegue PASS.
- Migraciones `0161_document_copy_capability` (sólo datos: `sales.documents.send_copy` a 1 rol, «Administrador») y `0162_company_document_design` (tabla nueva vacía), con `lock_timeout`; después, sin migraciones pendientes. Aplicadas con la caja en pausa y sin pedidos en curso.
- Sólo se recrearon backend y frontend (sanos en 17 s); PostgreSQL, Caddy, `Caddyfile` local (md5 sin cambios), variables, volúmenes, certificados y cron intactos.
- Humo de sólo lectura PASS: `healthcheck` sin ATENCIÓN, 11 páginas 200, cabeceras CSP/`X-Frame-Options`/HSTS sin cambio, API nuevas 401 sin sesión, humo posdespliegue en transacción READ ONLY con correo bloqueado; 0 errores en logs.
- SUNAT: `FISCAL_ENABLED=0`; ningún comprobante, correo de prueba ni pago real.
- Vuelta atrás preparada (no ejecutada): imágenes `rollback-17ed87f`; `0161`/`0162` se conservan.
- Aceptación funcional del propietario: PENDIENTE. ESC/POS físico e iOS reales sin verificar.

## 2026-11-02 — INV-TEXT-03: lista de WhatsApp en la recepción (desplegado en R4.1, 2026-11-04)

**Fixed**

- Un «Precio» sin calificar ya no se toma como costo; precio de venta y costo se reconocen por su etiqueta y lo dudoso espera a una persona.
- «Cable x5» sobre una línea de 1 ya no da 6: se pregunta «Sumar» o «Reemplazar».
- Un IMEI con espacios ya no se trocea en importes ni aparece completo en pantalla.

**Added**

- Reconocimiento de formatos de WhatsApp (prefijos de exportación de iOS y Android, varios equipos por línea, capacidad, color, RAM, estado, batería, grado estético, IMEI 1/2, cantidades, notas) con dudas visibles, «Siguiente error», «Deshacer» y texto enmascarado tras analizar.
## 2026-11-02 — DOC-DESIGN-03: diseño de los documentos internos por empresa (desplegado en R4.1, 2026-11-04)

**Added**

- `/admin/settings/documents`: tamaño del logo, datos de contacto que se imprimen, pie, mensaje final (vacío por defecto) y ocultar columnas de descuento en cero, con vista previa del borrador y confirmación de cambios. `GET/PATCH /api/admin/document-design/`; `POST /api/admin/document-preview/` acepta `design` (borrador, nunca se guarda). Migración `0162_company_document_design`.

**Changed**

- Nota de venta, ticket de 80 mm y constancia con tipografía más clara; la marca «MUESTRA · NO FISCAL» de las muestras es más sobria y sigue inequívoca. Boletas y facturas reales sin cambios.
- Impresión térmica: los caracteres que la página de códigos no tiene (•, ‰, Œ…) se sustituyen en vez de salir como «?».

## 2026-10-31 — INV-RECEIVE-PRICE-03: precio de venta de seminuevos (desplegado en R4.1, 2026-11-04)

**Fixed**

- Un seminuevo con precio 0,00 ya no se ofrece ni se vende en línea; toda escritura del precio exige un importe mayor que cero con hasta 2 decimales.
- `/admin/inventory/used`: quien ajusta inventario sin gestionar productos puede guardar los datos del equipo; el precio queda de sólo lectura con su motivo. Se quitan los textos que hablaban del «precio del producto».
- `POST /api/admin/inventory/units/` con precio y sin `products.manage`: 403, nada escrito.
- Importación de equipos: una celda numérica de Excel con ruido binario (1179.9999999999998) se lee como 1180.00.

**Added**

- Recepción: grupos «Datos del equipo» / «Información comercial», aviso «Pendiente de precio de venta…» y seguimiento por artículo al confirmar. Filtro «Precio de venta» en seminuevos.

## 2026-10-31 — SALES-EMAIL-03: copia de un documento de venta a otro correo (desplegado en R4.1, 2026-11-04)

**Added**

- Ficha del pedido: «Enviar copia a otro correo» con paso de revisión. Constancia de pedido, nota de venta interna o comprobante electrónico (sólo de producción, aceptado y sin baja ni nota de crédito total). El correo del cliente y las marcas de envío del pedido no cambian; el botón existente pasa a llamarse «Reenviar al correo del cliente».
- Capacidad `sales.documents.send_copy` (migración de datos `0161`, a los roles con `company.manage`), cupo 5/min y 30/h por usuario, auditoría `order_document_copy_sent` / `order_document_copy_failed` con la dirección enmascarada.

**Changed**

- `generate_sales_note_pdf` dibuja con `render_sales_note_pdf` (sin cambio de salida); la copia usa la misma función sin marcar `pdf_generated_at`.

## 2026-10-31 — DOC-PREVIEW-03: vista previa de documentos visible en Safari (desplegado en R4.1, 2026-11-04)

**Fixed**

- `/admin/settings/documents`: Safari mostraba un recuadro vacío con «Vista previa lista». El PDF de muestra se muestra ahora en un `<object>` (el `<iframe>` con `blob:` era rechazado por WebKit al heredar `frame-ancestors 'none'`); sin visor de PDF en el navegador (iPhone, iPad, Android, navegadores antiguos) aparece una tarjeta con «Abrir PDF» y «Descargar PDF» y la pantalla ya no dice «lista». La CSP no cambia.
- El PDF anterior se revoca 10 s después de sustituirlo o de salir de la página (revocarlo al instante producía `WebKitBlobResource error 3`).

## 2026-10-31 — Despliegue R4: INV-COM-01A/B/C + FIN-REMIND-01 + SALES-UX-02 + DOC-UX-02 (parte 1)

**Released — DESPLEGADO**

- Producción pasa de `d52e9b8` a `17ed87f049d33855b5fba29275cc2536e3ebcf8b` (2026-10-31, ~10:40 Lima). Imágenes `blackdog-backend:release-17ed87f` (`f7c4751ccef1`) y `blackdog-frontend:release-17ed87f` (`084b9538deae`), ambas healthy; archivos del backend en la imagen idénticos al commit. CI 8/8 en el SHA exacto.
- Respaldo nuevo `20261031-103206` de base y archivos, copia externa con SHA-256 coincidentes y restauración aislada PostgreSQL 16.15 PASS: 132 tablas, 2.100 filas con hash, 131 secuencias, 0 restricciones o índices inválidos.
- Migración `0160_finance_reminders` (aditiva, dos tablas) con `lock_timeout`; después, sin migraciones pendientes. Sólo se recrearon backend y frontend; PostgreSQL, Caddy, el `Caddyfile` local (md5 sin cambios), variables y Compose intactos.
- Cron: se añadió UNA línea, `run_finance_schedule` cada 15 min con `flock` (no se instaló `generate_finance_obligations`). Candado comprobado, dos pasadas manuales sin errores ni avisos duplicados, primera pasada del cron 10:45 sin errores; `ops_status` «OK finanzas». Correo de recordatorios apagado (opt-in).
- Humo HTTP y de API de sólo lectura PASS (caja, inventario, recepción, finanzas, vista previa de documentos); 13 conteos de negocio idénticos antes y después; 0 errores y 0 HTTP 5xx desde el despliegue; `healthcheck` sin ATENCIÓN.
- SUNAT: `FISCAL_ENABLED=0`, integración desactivada, núcleo fiscal sin cambios; ningún comprobante real.
- Vuelta atrás preparada (no ejecutada): quitar primero la línea del cron, luego `blackdog-*:rollback-d52e9b8`; la `0160` se conserva (comprobado que `d52e9b8` funciona con ese esquema).

## 2026-10-31 — DOC-UX-02: impresión robusta y vista previa marcada de los documentos (desplegado en R4, 2026-10-31)

**Fixed**
- La representación impresa A4 de boleta y factura ya no falla (500) ni interpreta como estilo un producto o dato con `<`/`&`: todo texto libre se escapa. Los caracteres que Helvetica no dibuja (`₂`, emojis, controles) se degradan a una lectura segura en vez de un cuadro negro; los acentos descompuestos (macOS/iOS) conservan su acento.
- El ticket de 80 mm mide y parte las filas largas (vendedor, medio de pago) en lugar de superponerlas.
- Las cantidades enteras se imprimen `3` y no `3.00`/`1.00 NIU` (A4, ticket y ESC/POS, **solo en lo impreso**: el XML, los snapshots, el QR, el hash, las series y los importes no cambian).

**Added**
- Funciones de dibujo puras (`sales_note_document`, `order_receipt_document`, `ticket_pdf_from_ctx`, `render_fiscal_a4`, `render_fiscal_ticket`, `render_a4(watermark=)`) detrás de pruebas «doradas» (texto por página, páginas y tamaño); las generadoras reales conservan su sello `pdf_generated_at`.
- `POST /api/admin/document-preview/` (`company.manage`, limitado, sólo lectura): PDF de muestra con datos inventados de siete documentos; cada página lleva «MUESTRA · NO FISCAL», número `MUESTRA-000000`, RUC ficticio 20000000000 y un QR que dice «MUESTRA – NO ESCANEAR» (nunca un formato SUNAT); «SUNAT BETA» sólo si el servidor está en BETA.
- Pantalla `Ajustes › Documentos` (`/admin/settings/documents`): selector, visor, insignia permanente, abrir/descargar PDF, qué no es editable.

**No cambia**: XML, firma, certificados, SUNAT, series, correlativos. Sin migraciones. Producción sin cambios.

## 2026-10-31 — TRADE-IN-01 (R4): decisiones clasificadas y propuesta operativa (BLOQUEADO POR DECISIÓN)

**Changed**
- `docs/decisiones-propietario-trade-in.md`: separa lo que ya cerró el equipo técnico (reversible hasta implementar) de lo que decide el propietario, el contador y legal, y añade la propuesta operativa recomendada de punta a punta. **Nada se implementó**: ni intake, ni crédito, ni stock, ni cambios fiscales. La caja sólo anuncia la opción, deshabilitada.
## 2026-10-31 — FISCAL-PROD-01 F1: auditoría de conformidad y contrato productivo (BLOQUEADO POR DECISIÓN)

**Added**
- `docs/fiscal-prod-01-auditoria-f1.md`: auditoría de sólo lectura del código fiscal (35 requisitos con evidencia `archivo:línea`), diferencias BETA vs producción, 14 riesgos, contrato propuesto de soporte productivo, lista de lo que exige GO del propietario, validación del contador y alta en SUNAT, y plan en 12 PR pequeños. Compara con el ADR abierto #173 y marca lo que ya está corregido en master.

**Sin cambios de código, de configuración ni de ambiente.** `FISCAL_ENABLED`, BETA, certificados, credenciales SOL y series intactos; ningún comprobante real. Producción sin cambios.
## 2026-10-31 — SALES-UX-02: recorrido de la caja en cinco pasos (no desplegado)

**Changed** (sólo frontend; sin migraciones; el servidor sigue siendo la única autoridad de precios, descuentos, impuestos y totales)
- Caja: barra de pasos Productos → Cliente → Forma de pago → Comprobante → Revisar, con el motivo visible de lo que falta; secciones en ese orden en una sola pantalla; «Revisar y cobrar» muestra cada equipo (estado, batería, IMEI/serie enmascarado, precio propio), el accesorio, descuentos, subtotal, impuestos del servidor, total, cliente, vendedor, medio de pago (vuelto) y tipo de documento, antes de «Cobrar». En tableta y móvil una barra fija lleva el total y lleva a la revisión.
- Comprobante: la nota de venta interna se rotula «Interno · no fiscal»; boleta y factura se rotulan «Comprobante electrónico · BETA» y, con la emisión apagada, «no operativas» (o «no disponibles para tu cuenta» si el operador no puede emitirlas).
- «Nuevo cliente» se crea sin salir de la caja (diálogo con foco atrapado, Escape bloqueado mientras guarda, duplicados por teléfono o correo avisados); un documento repetido ofrece usar al cliente existente.
- «Equipo como parte de pago» se anuncia **deshabilitado**: no registra crédito, stock ni pago (TRADE-IN-01 sigue en propuesta).

**Sin cambios**: `charge()`, `expected_total`, la clave de idempotencia, la guarda de vista previa vencida, los endpoints web y v1, el inventario y el e-commerce.
## 2026-10-31 — FIN-REMIND-01: pagos fijos, vencimientos y recordatorios internos (no desplegado)

**Added**
- Recordatorios internos de pagos fijos y obligaciones por pagar. Política por empresa (`FinanceReminderPolicy`: avisos 7/3/1/0 días antes por defecto, avisos de vencido espaciados y con tope, correo opcional y apagado por defecto), «Posponer aviso» por persona (`ObligationReminderSnooze`) y el motor `store/finance/reminders.py` sobre `notification_services.emit`. Migración `0160_finance_reminders` (aditiva: dos tablas).
- Comando `run_finance_schedule` (genera los períodos y envía los avisos, por empresa en su fecha local), idempotente, con candado de PostgreSQL y presupuesto de tiempo; sale con error si hubo fallos. Línea nueva en `deploy/crontab.example` (con `flock`). `ops_status` avisa si pasan más de 1 h sin pasada o si la última falló.
- API: `GET/PATCH /api/admin/finance/reminder-policy/` (`finance.automation.manage` + alcance de toda la empresa), `POST/DELETE /api/admin/finance/obligations/<id>/snooze/` (sólo silencia a quien lo pide).
- Pantalla `Finanzas` (`/admin/finance`): resumen por moneda, pestañas (Próximos, Hoy, Vencidos, Parciales, Completados, Reglas), calendario, filtros, detalle con pagos/historial/avisos, registrar y revertir pago, posponer aviso, reglas y política de recordatorios. La campana abre `/admin/finance?obligation=<id>`.

**Changed**
- `notification_services.emit` acepta `email=`; el aviso de correo de un pago lleva botón y un párrafo por línea.

**Reglas que se mantienen**: un aviso nunca registra pagos, cambia saldos ni estados; no hay WhatsApp; sólo ven el aviso quienes tienen `finance.view` con acceso a la sucursal (un pago general: alcance de toda la empresa); el balance viaja en el texto, no en el payload; no se envía nada de obligaciones por cobrar.

**Antes de desplegar**: instalar la línea de `run_finance_schedule` en el crontab del servidor (el crontab de producción hoy NO programa ningún comando de finanzas) y revisar la política de cada empresa. Producción sin cambios.

## 2026-10-30 — INV-COM-01C: la caja vende cada seminuevo a su precio de ficha (no desplegado)

**Changed**
- En la caja web y en POS v1, un equipo serializado de la línea seminueva se cobra a su `StockUnit.sale_price`; nuevos y accesorios siguen a `Product.price`. Un equipo sin precio válido (nulo, 0 o inválido) no se vende hasta que alguien con `products.manage` lo precie. El costo nunca decide el precio y el cliente no puede imponerlo.
- Una sola autoridad (`pos_services.unit_prices`) para la vista previa y la venta; cada equipo es una línea (`OrderItem.stock_unit`) con su precio, su costo y su reparto de descuento. La salida de Kardex sigue siendo una por (venta, producto) y nombra ambos equipos. Las promociones y combos no se aplican a un equipo con precio propio.
- `expected_total` (opcional): un precio cambiado entre la vista previa y el cobro responde 409 `price_changed` con la vista previa nueva, antes de validar el efectivo; los clientes que no lo envían (POS v1, móvil) se cobran con el precio del servidor, como antes. El 409 no reserva la clave de idempotencia.
- Pantalla de caja: ficha del equipo (estado, batería, grado, precio propio), aviso «Este seminuevo todavía no tiene precio de venta. Solicita que un usuario autorizado lo configure», «Cobrar» bloqueado mientras la vista previa no corresponde a la cesta, el subtotal y los precios de los equipos salen de la vista previa del servidor.

**Added**
- Backend 42 casos (`test_pos_unit_price`, `test_pos_unit_price_api`); frontend 25 casos (`pos-unit-price.test.ts`); E2E real `pos-unit-price.spec.ts` (escritorio y 390 px).
- `docs/decisiones-propietario-trade-in.md`: decisiones D1–D12 de TRADE-IN para el propietario, el contador y legal. `docs/adr-trade-in.md` corregido (intake→venta no único, `pending_approval`, la venta de caja nace pagada).

**Sin migraciones. Sin cambios fiscales ni SUNAT. Producción sin cambios.** Antes de desplegar: todo seminuevo disponible con `sale_price` nulo o 0 dejará de poder venderse en caja; hay que preciarlo antes.

## 2026-10-30 — INV-COM-01B: destino comercial de cada línea de la recepción (no desplegado)

**Added**
- El paso 3 de «Recibir mercadería» muestra, por línea, modelo → línea → variante → unidades, dónde se ofrece en la tienda, qué falta para publicarlo y si la sucursal es la de despacho. El paso 4 dice qué queda por completar en cada seminuevo (precio y fotos). `receipts/preview` añade `commercial` por línea (lectura; sin precios ni identificadores). Sin migraciones.

## 2026-10-30 — INV-COM-01A: precio propio y detalles de un seminuevo en la recepción (no desplegado)

**Added**
- `receipts/preview|confirm` aceptan `sale_price` y `public_notes` por equipo de un artículo seminuevo (`sale_price` exige `products.manage`; 400 `prices_forbidden` si se envía sin ella). Campos de precio y detalles para el comprador en la recepción individual y en la lista pegada.

**Changed**
- Un artículo nuevo o una línea por cantidad no aceptan precio propio. Un seminuevo sin precio se recibe y queda pendiente (aviso en la vista previa). La respuesta y la auditoría no llevan importes. Sin migraciones.

## 2026-10-30 — Despliegue controlado: INV-RECEIVE-UX-02 + NAV-UX-01 + NAV-UX-02

**Released — IMPLEMENTADO — DESPLEGADO**

- Producción pasa de `b21c7d7` a `d52e9b8794151c2abca1061ee7b3c483886e8440` (11:58 Lima). Backend `release-d52e9b8` / `37cb59d55205`; frontend `release-d52e9b8` / `6f67fc548f35`, ambos healthy. CI 8/8 PASS; builds, `check`, plan sin migraciones y healthcheck PASS. Esquema `0159`, ninguna migración ejecutada.
- Respaldo nuevo de BD y archivos, copia externa con SHA-256 coincidentes y restauración local aislada PostgreSQL 16.15 PASS: 132 tablas, 2.102 filas, 131 secuencias y 15 archivos; recursos desechables eliminados.
- Humo HTTP y lecturas autenticadas de caja, catálogo e inventario PASS; preview 200/403 según permiso y reconocimiento de lista 200, sin escrituras comerciales. Nueve conteos de negocio sin cambio; 0 errores y 0 HTTP 5xx en los registros examinados desde el despliegue.
- SUNAT BETA permanece desactivado. Sólo se recrearon backend y frontend; PostgreSQL, Caddy, Caddyfile, variables y Compose intactos. Rollback por código `rollback-b21c7d7` conservado y verificado, sin ejecutarlo ni restaurar la BD productiva.
- Humo visual autenticado PASS tras el inicio de sesión del propietario: menú y herramientas, pestañas, enlace Productos a Recibir, lista vacía y regreso al paso 1, caja; sin operaciones ficticias y sin desborde en los tamaños comprobados. **Pendiente:** aceptación funcional expresa del propietario; el humo técnico no la sustituye. Las fases posteriores y decisiones de producto no se despliegan ni implementan en esta operación.

## 2026-10-30 — NAV-UX-02: pestañas por destino, página «Más herramientas» y recibir desde Productos (#214, no desplegado)

**Added**
- Barra de pestañas por destino dentro de la página; página `/admin/inventory/tools` por tarea; enlace «Recibir mercadería» en la cabecera de Productos; enlaces a las cargas oficiales de Excel en el paso 2 del asistente.

**Changed**
- El «Modo avanzado» del Centro de operaciones va agrupado por tarea. «Publicado» avisa cuando el artículo está inactivo. Sin cambios de rutas, permisos ni backend.

## 2026-10-30 — NAV-UX-01: menú lateral por destinos (#213, no desplegado)

**Changed**
- El menú lateral de Productos e Inventario pasa de 25 enlaces planos a nueve destinos (Catálogo: Productos y variantes, Proveedores; Inventario: Centro de operaciones, Recibir mercadería, Stock y equipos, Recuentos, Etiquetas, Movimientos, Más herramientas). Las demás pantallas son opciones del destino. Sin cambios de rutas, permisos ni backend.

**Added**
- `sidebarSections` / `SIDEBAR_DESTINATIONS` sobre el registro de módulos (que no cambia), 61 pruebas y un E2E real en Chromium (1280, 768, 390 con toque) y WebKit.

## 2026-10-30 — INV-RECEIVE-UX-02: puerta de seguridad final (#212)

**Fixed**
- «Descartar lo que falta» ya no borra la lista entera: pregunta con las cuentas y solo descarta lo que no se puede recibir; lo que no cabe en una recepción (200 equipos / 50 artículos) se puede dejar en espera.
- Las filas en espera ya no entran a la recepción actual aunque el catálogo las reconozca (marca «En espera», «Volver a incluir», «Registrar otra recepción» las libera).
- Una fila nueva hereda el artículo ya elegido de su combinación; «Son nuevos» ya no borra batería ni estado.
- El color se limpia de identificadores antes de consultar el catálogo (cliente y servidor); la clave de «crear lo aprobado» sale del generador seguro y cambia con la aprobación.

## 2026-10-30 — INV-RECEIVE-UX-02: asistente inteligente de ingreso de mercadería (#210, en master `b49bcf2`, no desplegado)

**Added**
- Pestaña «Pegar una lista» en el paso 2 de «Recibir mercadería»: reconocimiento local, búsqueda automática del catálogo (una pregunta por combinación), asociación automática de lo exacto, corrección por grupos, propuesta de variantes faltantes (reutiliza `CatalogProposalPanel`), ficha por equipo (serie, IMEI, estado, batería, estado estético, observaciones, costo con permiso), resumen de avance, «Resolver pendientes», flujo de lector con Enter, filas en espera para otra recepción y revisión con identificadores enmascarados.
- API de coincidencias: `is_serialized`, `requires_imei` e `is_active` en cada opción (sólo lectura).
- Pruebas: lógica pura, pantalla con catálogo falso, flujo del backend de 11 equipos de punta a punta y spec E2E en navegador real.

**Changed**
- `receipts/preview|confirm` reciben `battery_health`, `cosmetic_grade` y `notes` por equipo desde la pantalla (el servidor ya los aceptaba); un equipo nuevo no los envía. El panel de propuesta de catálogo tiene objetivos táctiles de 44 px y no deja un botón inútil tras crear.

**Fixed (durante la revisión)**
- Respuestas tardías del catálogo, segunda pegada, ids repetidos tras volver al paso 1, edición de modelo que reconstruía la tarjeta, batería en equipos nuevos, artículo inactivo sin aviso, costos de accesorios fundidos y foco del lector al saltar de fila.

**Documentation**
- Sin migraciones, sin cambios de producción ni despliegue. Propuesta pendiente de decisión: precio de venta por equipo en la recepción.

## 2026-10-29 — INV-OPS-01 desplegado y aceptado por el propietario

**Released — IMPLEMENTADO — DESPLEGADO — ACEPTADO**

- Código de producción `b21c7d7efbe7e26b4678eb478def56419d4ae9d5`; backend `ops-b21c7d7` / `f01b8b68e239`, frontend `ops-b21c7d7` / `2461a31ee95c`.
- Según el informe Codex: builds, `manage.py check`, healthchecks y humo PASS; esquema `0159`, sin migraciones nuevas ni ejecución de migraciones. Sólo se actualizaron backend y frontend; SUNAT BETA permaneció desactivado y el rollback R3 quedó conservado.
- Respaldo íntegro y restauración aislada verificados: PostgreSQL 16.15, 132 tablas, 2.044 filas, 131 secuencias y 14 archivos; contenedor de prueba eliminado. No se restauró sobre producción.
- Aceptación funcional en producción: **8/8 PASS**, confirmada por el propietario. No se presentan como pruebas automáticas nuevas.

**Documentation**

- Estado vigente y runbook actualizados; fases anteriores se conservan como historial. Este PR no cambia código, migraciones ni producción y no vuelve a consultar el servidor.
- Pendientes: LABEL-B, LABEL-C, INV-OPS-02 y LABEL-D (hardware). Deudas P3 vigentes: navegación tras recarga, foco tras «Corregir» + «Atrás», texto de líneas con error y selector de empresa; detalle en `docs/release-inv-ops-01.md` y `docs/AUDIT_MEMORY.md`.

> **Historial:** los estados «no desplegado» y «sin GO» de las entradas siguientes corresponden a fases previas al despliegue y aceptación de arriba.

## 2026-10-30 — Corrección de autorización en la repetición de recepciones (#206)

**Fixed**
- `InventoryReceiptConfirmView`: al repetir una clave de idempotencia se revalida el acceso actual del operador a la sucursal guardada de la recepción (404 sin datos si se revocó, antes de comparar la huella); un registro dañado se niega, nunca da 500 ni cae a la sucursal predeterminada. Estado: listo para desplegar, sin GO todavía.

## 2026-10-29 — INV-OPS-01: repetición idempotente autorizada (rama `fix/receipt-replay-authz`)

**Fixed**
- Repetir una clave de recepción exige el alcance vigente sobre la sucursal guardada de esa recepción (404 si se perdió, antes de comparar la huella); sin cambios de modelo ni migraciones.
- La sucursal guardada se lee de forma defensiva: un rastro dañado (sin registro, sin id, nulo o no entero) niega con 404 en vez de 500 o de usar la sucursal predeterminada.

## 2026-10-30 — INV-OPS-01 en master

**Added**
- API de recepción unificada (`receipts/preview` y `receipts/confirm`) y, sobre ella, el centro de operaciones de inventario y el asistente de recepción de cuatro pasos. Sin migraciones; no desplegado.

**Fixed**
- `receive_units` serializa la recepción del mismo identificador (IMEI en `imei` o `imei2`, serie por producto) con un bloqueo asesor, lo que protege también «Registrar equipos» y la importación masiva.

## 2026-10-29 — INV-OPS-01 (frontend) en rama

- Nuevo: centro de operaciones del inventario (`/admin/inventory/operations`) y asistente «Recibir mercadería» (`/admin/inventory/receive`), con entradas en el menú de Inventario. Reutiliza `ProductPicker`, `NextStepBar`, `last-branch` y los controles de capacidades existentes.
- `ArticleRegistrationWizard` acepta `returnToReceive` (desde `?from=receive`) y ofrece «Volver a recibir mercadería».
- Pendiente: integración con la API real de recibos (otra rama) y E2E completo.

## 2026-10-29 — INV-OPS-01 E2E de recepción: historial, diálogo de salida y confirmación sin respuesta

- `inventory-receive.spec.ts`: escenario 9b (historial y diálogo de salida a 390/1280 px), aviso fuerte en 5b y salidas del flujo terminado. Sólo pruebas.

## 2026-10-29 — INV-OPS-01 E2E de recepción: aserciones de foco, títulos de duplicados y mensajes sin eco

- `inventory-receive.spec.ts` verifica el foco por paso, la ausencia de «Entrarán» con errores, los nuevos títulos de duplicados y que los mensajes no repitan serie ni IMEI. Sólo pruebas.

## 2026-10-29 — INV-OPS-01 E2E de recepción (rama `feat/inv-ops-01-ui`)

- Nuevo: `frontend/e2e/inventory-receive.spec.ts` y `inventory-receive-support.ts` (9 escenarios sin simulacros: centro de operaciones, seminuevo, equipos nuevos, accesorios con y sin costos, reintento idempotente, errores 403/404/`invalid_lines`, aislamiento entre empresas, conciliación y los cuatro pasos a 390/1280 px). Sólo pruebas; sin cambios de producto.

## 2026-10-29 — INV-OPS-01 backend (rama `feat/inv-ops-01-api`)

**Added**
- `POST /api/admin/inventory/receipts/preview/` y `/confirm/`: recepción de mercadería con varias líneas (cantidades y equipos) en una operación idempotente, todo o nada, con lotes de etiquetas (LABEL-A) y rastro de auditoría; sin migraciones.
**Fixed**
- `receive_units`: un identificador físico (IMEI en `imei` o `imei2`, serie por producto) se serializa con un bloqueo asesor por transacción; dos recepciones simultáneas ya no pueden registrar el mismo IMEI en columnas distintas.
- Recepción: parsers por defecto (sin romper la tabla fijada de `test_request_limits`); JSON anidado en exceso atrapado en la vista.
- Recepción: 409 `busy` ante interbloqueo, mensajes sin serie ni IMEI, alias contradictorios → 400, respuesta leída tras el commit.

- `stock_unit_services.find_conflict` (consulta pública de duplicados) y `unit_cost` opcional en `inventory_services.apply_manual_stock_movement`.

## 2026-10-29 — INV-OPS-01 (frontend): revisión independiente (#204)

- Seis P2 (A, B, C, D, H, I) y los P3 E, F, G, J corregidos con pruebas; ver `02_ESTADO_ACTUAL.md`. Nuevos: `useReceivingNavigation.tsx` (historial por paso y aviso al salir) y `__tests__/receive-page-gate.test.tsx`.
- Delta de la revisión: sin trampa de «atrás» tras terminar, historial coherente al registrar otra recepción, aviso de salida también en el selector de empresa, avisos sin efectos dentro de actualizaciones de estado.

## 2026-10-29 — INV-OPS-01 (frontend): hallazgos de UX del E2E

- `ReceivingWizard`: el foco va al encabezado del paso en cada cambio (y se anuncia «Paso N de 4»); los duplicados se titulan «Repetidos en esta recepción» / «Ya registrados en el sistema» / «Duplicados»; con líneas en error se dice «No se puede confirmar todavía: corrige N línea(s)» en vez de totales en cero; 409 `busy` conserva clave y contenido.

## 2026-10-29 — Release R3 desplegado

**Changed**
- Producción pasa de `42eccc8` a `a1a94a7` (inventario primero: buscador de producto, recibir mercadería, lotes de etiquetas, catálogo asistido, registro directo de equipos, completar ficha y publicar listos; base de finanzas y cuentas por cobrar de reparación). Migraciones `0156`–`0159`. Estado: DEPLOYED / PENDING ACCEPTANCE.

## 2026-10-29 — R3 predeploy

**Added**
- `docs/release-r3-rehearsal.md` y scripts de recuperación y preflight; candidato de código `a1a94a7`.

**Fixed**
- #199: precios y ids malformados del catálogo asistido responden 400 (antes 500), el resumen de etiquetas no produce 500 tras el commit y el prefijo de la serie de finanzas no se puede cambiar.

## 2026-10-29 — Revisión R3 (P2 y P3)

**Fixed**
- Precios (`price`, `prices`) e ids (`category_id`, `branch`, `product_id`) mal formados en la propuesta de catálogo y la vista previa de equipos: 400 en vez de 500.
- La lectura del lote de etiquetas tras el commit ya no puede dar 500: responde el marcador de error con `label_error`.
- El prefijo de la serie `finance_obligation` no se puede cambiar.
## 2026-10-28 — INV-QA-E: recorrido E2E de inventario primero

**Added**
- `frontend/e2e/inventory-first.spec.ts`: 8 pruebas Playwright (lista pegada → catálogo → equipos → etiquetas → ficha → «Publicar listos» → tienda, aislamiento, conciliación, 390 px y almacenamiento).

**Fixed**
- Centro de Publicación a 390 px: las tablas ahora desplazan en un contenedor `relative` y ya no ensanchan la página.
- Revisión de #198: guarda de seguridad del ayudante E2E (DEBUG + base local desechable), aislamiento con controles positivos y 403/404 exactos, `signIn` que falla en voz alta, conciliación con el efecto real del movimiento.
- Ensayo R3: localizadores sin `<title>`, guarda por palabra completa, controles que restauran en `finally`, código propio de la empresa auxiliar.

## 2026-10-28 — INV-FAST-B: correcciones de la revisión de #196

**Changed**
- Las variantes creadas desde la lista exigen IMEI salvo «Sin IMEI» explícito; se retira el indicio `hasImei` de las filas.
- La caja (vista previa, venta web y móvil) rechaza productos sin precio: «Este producto no tiene precio: configúralo antes de venderlo».
- Comparación de nombres NFC + casefold; los colores con identificador no se proponen; la propuesta empieza sin nada marcado; filas `skip` = «Necesita revisión»; reintento de sucursales.

## 2026-10-28 — INV-FAST-B: catálogo asistido y registro directo desde la lista pegada

**Added**
- `catalog_proposal.py` y `POST …/text-preview/catalog-proposal/` + `…/apply/`: propuesta de modelos, opciones y variantes que faltan y creación **sólo de lo aprobado**, atómica e idempotente, con auditoría. Lo creado queda oculto, por unidad, con código y precio sugerido o `0.00` (marcado `no_price`).
- `unit_receive_draft.py` y `POST …/text-preview/units/preview/`: las filas del borrador por `preview_units`, el importador oficial; registrar usa el aplicar oficial.
- Interfaz: `CatalogProposalPanel` («Proponer lo que falta») y `UnitReceivePanel` («Revisar y registrar»).

**Changed**
- El texto de la vista previa ya no dice que «no crea nada»: nada se crea ni se registra hasta que se aprueba cada paso.
- Las series e IMEI viajan al servidor sólo con «Revisar y registrar» (ADR INV-TEXT-03).

## 2026-10-28 — ECOM-READY-D1 (rama `feat/ecom-ready-d1`)

**Added**
- Vista previa de la tienda por producto (`/api/admin/products/<id>/storefront-preview/`), panel «Completar ficha» en Publicación e-commerce, filtro «Listos para publicar» (`ready_to_publish`) y «Publicar listos» como elección explícita por producto (nada marcado por defecto, lotes de 50, por ids).

**Fixed**
- Revisión #197: trampa de foco y retorno al botón de origen, bloqueo de scroll, respuestas de vista previa atrasadas, `company` en la dirección de la subida de fotos y del detalle, tabla estable al recargar.

## 2026-10-28 — INV-UX-A1 (rama `feat/inv-ux-a1`)

**Added**
- Selector de producto por nombre, SKU o código escaneado; «Recibir mercadería» en productos; barra «Siguiente paso» tras registrar, mover o ingresar equipos; la lista de productos del panel también busca por código (`primary_code`, `search_exact` en cada fila).

**Changed**
- «Registrar entrada o salida» y «Registrar equipo» dejan de cargar 100 productos en un `<select>`.

## 2026-10-28 — LABEL-A: lotes de etiquetas automáticos

**Added**
- `LabelBatch`, `LabelBatchItem` y `LabelPrintEvent` (migración `0159_label_batches`) y `store/label_batches.py`: cada entrada física confirmada de tipo compra o stock inicial (alta guiada, registrar equipos, carga masiva de equipos, stock inicial al crear un producto, compra manual) deja un lote `ready` e idempotente; un `manual_entry` no etiqueta. Las respuestas de esas APIs incluyen el resumen del lote y `label_error` (un fallo al etiquetar no deshace la recepción, pero se avisa).

**Changed**
- `stock_unit_services.receive_units` devuelve una lista que además expone el movimiento (`.movement`); los llamadores existentes no cambian.

## 2026-10-26 — LABEL-AUTO-01 registrado

**Added**
- Plan y auditoría de etiquetas automáticas al ingresar stock, logotipo propio por empresa y reimpresión personalizada (sin código todavía; ver `02_ESTADO_ACTUAL.md`). La impresión térmica directa queda **BLOCKED: HARDWARE**.

## 2026-10-26 — Release R2 desplegado y aceptado

**Changed**
- Producción pasa de `6834bc2` a `42eccc8` (AUTH-B/C, etiquetas, recuentos de migración, centro contable, fiscal PROD-02, #186, #189). Migraciones `0146`–`0155`. AUTH-B/C dejan de estar en borrador. Las sesiones web se cerraron una vez.

**Accepted**
- El propietario confirmó el 2026-10-26 las seis comprobaciones funcionales de R2 (sesión real, caja sin venta, servicio técnico, inventario/etiquetas, contabilidad y tienda pública). Estado final **R2 DEPLOYED / ACCEPTED**.
- No se despliegan finanzas `0156`–`0158` ni funcionalidades FIN-F/FIN-B2/FIN-D. `assign_unit_codes --apply` sigue sin autorización.

## 2026-10-26 — FIN-E: cuentas por cobrar (rama local, sin fusionar)

**Added**
- Cuenta por cobrar de reparación derivada al leer (identidad y vencimiento guardados; importes de la cotización y de
  `RepairPayment`), con estados «origen cancelado» y «en revisión de cotización» y saldo a favor aparte.
- Cuentas por cobrar manuales con motivo y `finance.receivables.manual`; no se vinculan a reparaciones ni ventas.
- Comando `backfill_repair_receivables` (idempotente, `--dry-run`, por empresa).
- Migración `0158_finance_receivable_origin` (aditiva).

## 2026-10-25 — FIN-B1: pagos fijos y obligaciones (rama local, sin fusionar)

**Added**
- Pagos fijos con calendario calculado, pausas, fin y generación idempotente (`generate_finance_obligations`, cada hora).
- Obligaciones con saldo derivado, pagos parciales, reversión, ajustes, anulación con motivo y disputa.
- Capacidades `finance.*`; sólo `view`, `manage` y `payments.record` llegan por defecto al Administrador.
- API `/api/admin/finance/…`, con totales por moneda.

## 2026-10-25 — FIN-H1: integridad del cobro de reparaciones (rama, sin fusionar)

**Fixed**
- Reversión de un pago de reparación serializada con la entrega (`RepairOrder` → pagos).
- El panel de la orden ya no pierde un segundo pago o consumo idéntico: una clave de idempotencia por intento.
- Una clave de idempotencia reutilizada en otra reparación responde 409 en vez de devolver el pago o la entrega de otra orden.

## 2026-10-25 — AUTH-C: el navegador avisa antes de cerrar la sesión (rama, sin fusionar)

**Added**
- `SessionWatcher` (panel, checkout y «Mi cuenta»): aviso con cuenta atrás, «Continuar sesión», «Cerrar sesión» y
  salida al login con el motivo. Consulta de la caja por clave de idempotencia (`GET /api/admin/pos/sales/by-key/`).

**Changed**
- `fetchWithAuth` sólo marca actividad tras una pulsación real y no renueva una sesión terminada; el checkout se
  detiene y pregunta si la sesión se cerró; `/admin` va `no-store`.

## 2026-10-25 — AUTH-B: la sesión web caduca a los 30 minutos sin actividad (rama, sin fusionar)

**Added**
- `AuthSession` (migración `0154`) y `store/auth_sessions.py`: sesión con `sid` estable, inactividad de 30 min
  decidida por la base, tope de 8 h (personal) y 7 días (clientes), `GET /api/auth/session/` y
  `POST /api/auth/session/keepalive/`, cabecera `X-Session-Idle-Remaining`.

**Changed**
- Login con contraseña y con Google emiten la sesión por un único punto; la renovación no cuenta como actividad,
  bloquea la fila y no renueva una sesión muerta; el logout termina la sesión aunque el access haya caducado o el
  refresh ya se haya rotado.
- Una cookie de sesión muerta deja de romper la tienda: lecturas como invitado, cookies borradas.

**Security**
- Un refresh o un access web (con `sid`) se rechaza en la API móvil V1, y un token V1 en la cookie web.
- Dos renovaciones simultáneas con el mismo refresh ya no ganan las dos (ADR H-6).

## 2026-10-23 — Release R1 en producción (`6834bc2`)

**Deployed**
- Editor de modelos y variantes a la vista, listas completas de proveedor, disponibilidad no confirmada,
  reconocedor y borrador de listas de WhatsApp con paso al importador oficial, base de la IA (apagada),
  y las correcciones de #143–#149. Migraciones `0142`–`0145`.

## 2026-10-23 — Del borrador de WhatsApp al importador oficial (INV-TEXT-04)

**Added**
- «Continuar al importador oficial»: abre la importación de ofertas con el borrador ya cargado; su vista previa,
  sus confirmaciones y «Aplicar» son los de siempre. Corregir el borrador cierra el importador.

## 2026-10-23 — Pruebas de concurrencia que pasan solas (TEST-FIXTURE-SEQ-01)

**Fixed**
- Cinco clases de pruebas de concurrencia ya no dependen del orden de ejecución.

## 2026-10-23 — Borrador de importación desde WhatsApp (INV-TEXT-03)

**Added**
- Tras revisar una lista de WhatsApp: «Generar borrador». Ofertas de proveedor: ensayo de la importación oficial
  (resumen de altas, cambios y posibles desactivaciones) sin escribir nada, y el archivo con la plantilla oficial.
  Stock propio: filas para la «Carga de equipos», copiadas en el navegador.
- Distingue cantidad desconocida, 0 y N; marca duplicados sin sumarlos; parcial por defecto, lista completa
  sólo si se indica.

## 2026-10-23 — Base de la IA del inventario, apagada (INV-AI-01)

**Added**
- Contrato estructurado para una IA futura: sólo vocabularios cerrados y referencias opacas; nunca texto del
  proveedor, IMEI, series, nombres, contactos, costos, precios ni cantidades. Interruptores, cuotas,
  presupuesto y cortacircuitos. Sin proveedor, sin claves y apagada (`INVENTORY_AI_ENABLED=false`).

## 2026-10-22 — Listas de proveedores reales (INV-TEXT-02)

**Changed**
- La vista previa de texto reconoce el costo en cualquier posición, accesorios, colores, regiones y SIM,
  el formato de WhatsApp y la capacidad sin «GB», y lista las líneas que no reconoce con su motivo.
- Cada registro se puede corregir, ver su texto original y buscar su variante real en el catálogo, sin
  guardar nada.

## 2026-10-21 — INV-TEXT-01: vista previa local de listas (EN RAMA, no desplegado)

**Added**
- Reconocedor determinista solo en navegador para pegar texto de WhatsApp y revisar candidatos sin API ni escritura.
- Alertas de IMEI Luhn, duplicados, cantidad desconocida y conflictos de condición.
- Tests focales de parser y documento de seguridad/roadmap (docs/inventory-ai-safe-rollout.md).

**Preserved**
- Importadores, exportaciones, stock real/Kardex, módulos manuales, precios comerciales, fiscal y checkout.

**Pending**
- Ejecución Jest/typecheck/lint/build/E2E, revisión funcional, aceptación y merge. API Claude y secretos quedan para fase posterior de despliegue.

## 2026-10-22 — Editar modelos y variantes, a la vista (CATALOG-EDITOR-FIX-01)

**Fixed**
- Modelos: cada fila tiene «Ver detalles», «Editar modelo» y «Gestionar variantes».
- «Editar modelo» abre el formulario precargado con «Guardar cambios» y «Cancelar»; cambiar la dirección de
  un modelo publicado avisa que la anterior dejará de funcionar y pide confirmarlo.
- Una variante se guarda de una vez: sus opciones, su precio y su publicación juntos, o nada.
- Sin atributos, el editor explica dónde crearlos para elegir capacidad o color.

## 2026-10-22 — Lista completa de proveedor (INV-SNAPSHOT-01)

Integrado en master (#151, `b25ef1d`); no desplegado.

**Added**
- Carga semanal: «Es la lista completa de un proveedor» muestra qué ofertas vigentes ausentes se
  desactivarán y exige confirmarlo; las que tienen ventas siguen su curso.
- «Disponibilidad no confirmada»: una oferta sin cantidad informada no vende más y no se muestra como 0.

## 2026-10-22 — ADR de listas completas y seminuevos externos

**Docs**
- Decisiones D1–D4 del propietario y el estado «disponibilidad no confirmada» (sin implementar).

## 2026-10-22 — Doble envío de un comprobante

**Fixed**
- Un segundo «Enviar» justo después de la respuesta de SUNAT ya no transmite otra vez el mismo comprobante.

## 2026-10-22 — IMEI con el dígito que falta (INV-ID-01)

**Added**
- Al escribir 14 dígitos de un IMEI, se ofrece completar el decimoquinto mostrando el número completo.

## 2026-10-22 — Exportar por línea (INV-EXP-01)

**Added**
- Exportaciones de inventario: elegir solo nuevos, solo seminuevos, nuevos y seminuevos, o solo accesorios.
- «Reporte integral»: stock propio, equipos y disponibilidad de proveedores en un solo Excel, cada uno en su
  hoja y sin sumarse.

## 2026-10-22 — Interruptor de IA y modos del inventario (INV-SWITCH-01)

**Added**
- Configuración › Inventario · Inteligencia artificial: activar o desactivar la IA de la empresa (apagada).
- «Usar IA en esta importación» al previsualizar la lista semanal; sin IA configurada se lee igual y lo dice.
- Inventario: «Modo rápido» con las tareas del día y «Modo avanzado» con el tablero completo.

## 2026-10-22 — Cancelación que cruza un pago

**Fixed**
- Si un pedido se paga mientras alguien lo cancela como impago, la cancelación se rechaza (409) en vez de
  anular un pedido ya pagado sin decidir el reembolso.

## 2026-10-22 — Despliegue de #137, #138, #139 y #140 en producción

**Deployed**
- Producción pasa de `acf20fc` a `6daf9ae` con las migraciones `0140_supplier_product_ref` y
  `0141_orderitem_received_cost`: editor de variantes, proveedores y lista semanal, D1/D2 y D3.

## 2026-10-21 — Falla del proveedor sin aumentar disponibilidad (D3)

**Fixed**
- Marcar una línea al pase como «No se pudo abastecer» por falla del proveedor ya no vuelve a
  ofrecer esa cantidad; cancelar el pedido sí la devuelve, una vez.

## 2026-10-21 — Cantidad neta semanal y margen realizado con costo real

**Changed**
- La cantidad de la lista semanal es lo que queda por vender (no se descuenta otra vez lo
  comprometido).
- El margen realizado de una venta al pase usa el costo real de la recepción; sin él, «costo real
  pendiente».

**Added**
- «Registrar costo real» de una línea recibida (`costs.view`).

## 2026-10-21 — Proveedores, venta al pase y recepción rápida

**Added**
- Códigos de proveedor (`SupplierProductRef`), diferencias y decisión de precio en la lista semanal,
  alertas operativas (`/api/admin/orders/alerts/`), costo real en la recepción, «Agotado» en tienda.

**Changed**
- La lista semanal actualiza sólo sus filas; cantidad 0 = agotada; una oferta por proveedor y
  producto, sin solapes; la recepción exige lo que exige el servidor y se rechaza durante una
  devolución.

## 2026-10-20 — Editar variantes y estado de los módulos

**Added**
- «Editar variante» en la página del modelo; motivo de superior para variantes con historial.

**Changed**
- Quitar una variante del modelo sigue las mismas reglas; el tablero separa lo operativo de lo
  que está en desarrollo; catálogo de módulos sin duplicados y con estados reales.

## 2026-10-20 — Pruebas de importe de devolución

**Added**
- `test_order_return_amounts`: descuento comercial frente a deducción de devolución, tope
  reembolsable, reembolso duplicado, stock una vez al costo de la venta, pago intacto.

## 2026-10-19 — Devolución posterior a la entrega (fase 1) (#134, desplegado `acf20fc`)

**Added**
- Panel «Devolución» y `GET/POST /api/admin/orders/{id}/return/` (+ `receive/`, `close/`,
  `withdraw/`); movimiento de Kardex «Devolución de cliente»; plazo de devolución por empresa.

**Changed**
- Una cancelación cerrada por devolución lo dice («Cancelado por devolución»).
- Con una devolución en curso no se anula la venta, no avanza el despacho (una vez recibida) ni se
  identifica otro equipo; lo descontado al cerrar queda retenido.

## 2026-10-19 — Corrección de salida con equipos identificados (#132, desplegado `055cf0d`)

**Changed**
- Un equipo identificado que el mismo «Enviado» erróneo marcó como salido ya no impide
  corregir ese registro (decisión del propietario). Cada salida nombra los equipos que selló.

**Added**
- Propuesta de devolución posterior a la entrega (`docs/diseno-devolucion-post-entrega.md`).

## 2026-10-17 — ORDER-FULFILLMENT-SAFETY-01 · despacho seguro (#128, desplegado `7903a49`)

**Deployed**
- Producción pasa de `68137e5` a `7903a49` el 2026-10-17; sin migraciones; copia previa
  `20261017-013840`; imágenes `rollback-68137e5`.

**Added**
- Panel «Estado de despacho» con pasos según la modalidad, historial de despacho y
  «Corregir marcado de salida» (superior, motivo, declaración; entrada de auditoría nueva).
- `POST /api/admin/orders/{id}/left-markings/{audit_id}/correct/`; bloque `dispatch` en el detalle.

**Changed**
- El despacho avanza un paso a la vez; recojo sin «Enviado»; envío sin «Listo para retiro»;
  un paso atrás exige motivo (400 `reason_required`) y sólo si nunca salió;
  `available_fulfillment_transitions` trae sólo el paso siguiente y el anterior.

**Removed**
- «Cancelado operativo» del selector manual (sólo lo escribe la cancelación comercial).

**Fixed**
- Borrar la guía, el seguimiento o la fecha de envío ya no permite cancelar ni corregir un
  pedido que salió.

## 2026-10-16 — Despliegue de #125 y #126 en producción (`68137e5`)

**Deployed**
- Producción pasa de `04640cf` a `68137e5`: COMMERCE-ADMIN-UX-01 (#125, con #119 y #121) y su
  cierre financiero (#126). Migraciones `0124`, `0125`, `0136`, `0137` y `0138`, aplicadas con
  `lock_timeout` y `statement_timeout` tras ensayarlas en una copia de la base.
- Copia previa `20261016-225654`; imágenes `rollback-04640cf`; Caddyfile sin cambios.

## 2026-10-16 — COMMERCE-ADMIN-UX-01 · cierre financiero (#126, desplegado)

Rama `fix/financial-closure` desde `master` `315bedf`; migración `0138`.

**Added**
- Plazo de anulación simple de ventas POS por empresa (`pos_cancel_simple_days`, 7 días,
  0–365) y anulación por superior para ventas antiguas o complejas.
- Evidencia e importe exacto al confirmar un reembolso.
- Estado «Liquidada» de comisiones y ajuste por anulación (saldo a recuperar).

**Changed**
- Informe de comisiones por estado; tablero interno y ficha del cliente dicen aparte el dinero
  de los cancelados; filtro «Pagado (vigente)» en Órdenes.

**Fixed**
- (Revisión) Evidencia y referencia de un reembolso: sin caracteres invisibles, con letras o
  números reales; un carácter de control es 400 (antes un NUL daba 500). Anular sin reponer
  stock exige superior. El informe de comisiones separa la venta anulada de una comisión
  liquidada. La nota del tablero sale también con sólo un cobro tardío o un reembolso pendiente.
- La previsión de demanda contaba las salidas de ventas canceladas; el uso de promociones
  contaba ventas anuladas; lo recibido de un proveedor dejaba de figurar como por pagar al
  cancelarse el pedido.

## 2026-10-16 — Base local SQLite: `migrate` vuelve a pasar `0131`

**Fixed**
- En SQLite (la base local de desarrollo y la de las pruebas de navegador), `migrate` se
  detenía en `0131` con «unknown function: GEN_RANDOM_UUID()». La app le da a esa función
  su forma para SQLite (32 dígitos hexadecimales al azar); la migración aplicada no se
  edita y PostgreSQL (producción) no cambia.

## 2026-10-16 — COMMERCE-ADMIN-UX-01 · ronda de correcciones (en rama, NO desplegado)

- **Fixed** — costo de referencia «1e30»/«Infinity» ya no da 500; equipo dado de baja sin cambio de costo; motivo de costo sólo texto; «Costos y precios» envía sólo lo cambiado y avisa no escribir montos en el motivo; aviso por «Bajo pedido» contradictorio en ofertas; modelo nuevo oculto si su primera variante no se publica. Sin migración (DEC-COMMERCE-ADMIN-UX-01 · Registro).

## 2026-10-15 — COMMERCE-ADMIN-UX-01 · cancelaciones (en rama, NO desplegado)

Rama `feat/commerce-admin-ux` (sin push). Integra #121/#119 por merge; migraciones `0124`,
`0125`, `0136` (fusión) y `0137` (reembolsos). Estado: **en rama, sin desplegar**.

**Added**
- Cancelar un pedido web sin pagar, con motivo: queda en el historial como cancelado, sin
  ingreso; los equipos apartados vuelven a la tienda. Un pago que llega después se registra
  como cobro a devolver y el pedido lo dice.
- «Anular venta» POS, con motivo y la casilla «La mercadería volvió al local»: stock de vuelta
  al costo de la venta, nota interna anulada, comprobante fiscal conservado y marcado.
- Reembolsos registrados por pedido cancelado (pendiente / confirmado con referencia), con
  tope en lo cobrado; filtro «Reembolso» y botón «Cancelaciones / historial» en Órdenes.
- Resumen de ventas: sección «Cobros»; margen: «Cobro neto» y «Cancelados (fuera del margen)».

**Changed**
- Las líneas bajo pedido de un pedido cancelado devuelven lo comprometido a su oferta.
- Los más vendidos no cuentan las salidas de pedidos cancelados.
- Al anular/cancelar una venta pagada se anula la comisión devengada del vendedor.

**Fixed (revisión independiente)**
- Una venta POS con una devolución manual posterior del mismo producto ya no repone stock dos
  veces: se rechaza y se ofrece «Anular sin reponer stock».
- Un medio de reembolso que no es texto responde 400; los cobros duplicados con claves TEST no
  cuentan como dinero.

**Not changed**
- Ningún pago confirmado se borra ni se modifica; no se llama a la pasarela; no se emite
  nota de crédito ni baja SUNAT; el Kardex y las instantáneas de costo no se reescriben.

## 2026-10-15 — COMMERCE-ADMIN-UX-01 · Registro único, publicación y navegación (en rama, NO desplegado)

- **Added** — «Productos › Registro / Carga masiva»: asistente de cuatro pasos para equipo nuevo,
  seminuevo, accesorio/repuesto o disponible por proveedor sobre `POST /api/admin/products/register/`
  (servicios existentes en una transacción, `Idempotency-Key`, `dry_run`); «Productos › Publicación
  e-commerce» para todos los tipos y modelos (`POST /api/admin/catalog/models/bulk-visibility/`);
  «Inventario › Stock y disponibilidad»; columna opcional «Bajo pedido (Sí/No)» en la plantilla de
  ofertas; menú según el árbol del propietario. Sin migración (DEC-COMMERCE-ADMIN-UX-01 · Registro).

## 2026-10-15 — COMMERCE-ADMIN-UX-01 · A1 «Costos y precios» — en rama (`wip/costs-ux`)

- Inventario › Costos y precios (`costs.view`): margen, inventario al costo, costo promedio por
  sucursal y costo de cada equipo, con su origen; precio y costo de referencia editables;
  «Corregir costo» de un equipo con motivo auditado; estados de carga, vacío y error. Sin
  migración. Corregir el promedio de una sucursal: PENDIENTE (DEC-DEVICE-COMMERCE-01 · A1).

## 2026-10-15 — COMMERCE-ADMIN-UX-01 · «Consultar disponibilidad» (en rama, NO desplegado)

- **Added** — «Ventas › Consultar disponibilidad» (`GET /api/admin/availability/`, `sales.pos.use`,
  sólo lectura, sin migración): stock propio por sucursal y por estado del equipo, ofertas de
  proveedores aparte («no es stock propio»), equipos con IMEI enmascarado; nunca costos.
  «Inventario › Equipos» filtra por línea, modelo y opciones y muestra el detalle de cada equipo
  (DEC-COMMERCE-ADMIN-UX-01).

## 2026-10-15 — Despliegue de #123 (DEVICE-COMMERCE-01)

**Deployed**
- `master` `04640cf` en producción desde el 2026-10-15, 14:52 (Lima), desde `041d0fd`, con
  copia previa `20261015-144747` y las migraciones `0126`–`0135` (con `lock_timeout`).
- Cron nuevo, con `flock`: `release_expired_unit_holds` y `expire_supplier_offers`.

**Verified**
- Copia restaurada; migraciones ensayadas ida, vuelta e ida sobre ella; datos iguales antes y
  después; chequeo de salud en verde; ningún dato financiero en la tienda pública.

**Not changed**
- #119–#122 sin desplegar; pasarela en TEST; Caddyfile y variables de entorno.

## 2026-10-15 — DEVICE-COMMERCE-01 en `master` (#123) — desplegado el mismo día (ver arriba)

**Changed**
- DEVICE-COMMERCE-01 (costos y margen, nuevos y seminuevos por unidad, proveedores y bajo
  pedido) entra en `master` por el PR #123. Producción no cambia hasta un despliegue
  autorizado.

**Verified**
- CI de `129d82f`: 7417 pruebas en seis fragmentos, en verde. Revisión de integración: GO.
- Migraciones `0126`–`0135` medidas con 200 000 líneas y 50 000 equipos: 4–6 s de ida.

## 2026-10-15 — DEVICE-COMMERCE-01 · revisión de integración del PR #123 (en rama, NO desplegado)

- **Fixed** — los apartados web que retiene un pago pendiente cuentan en los topes por carrito, por origen, reparto del estante y techo de la empresa; una línea bajo pedido tomada con el estante vacío ya no se atribuye al comprador como «elegida sobre stock» si la web no lo permite; la liquidación pendiente al proveedor se limita a las sucursales de quien consulta; el stock que vuelve de la venta de un pedido sin costo declarado vuelve al costo de su salida.
- **Added** — `ops_status` «apartados web»; `uncosted_after_rollback` (informe y, con `--apply`, costo pendiente sin inventar costos) para regresar de una versión anterior a DC1.

## 2026-10-15 — DEVICE-COMMERCE-01 · decisiones del propietario (implementado en rama, NO desplegado)

Migración `0135` (aditiva, `db_default` con el comportamiento anterior, reversible).

**Added**
- Configuración por empresa de los apartados web de equipos: minutos de carrito, de checkout
  y tope (15/45/60 al crear; checkout nunca menos de 30, lo que vive el formulario de pago).
  Cambiarlos exige `settings.manage`.
- «Bajo pedido» aunque haya stock propio, sólo explícito: en caja con `sales.orders.manage` y
  un motivo; en la web sólo si la empresa enciende «Permitir que el comprador web elija
  proveedor aunque haya stock», y la tienda dice que sale del proveedor con su plazo. La
  línea guarda `supply_chosen_over_stock` y `supply_choice_reason`; auditoría
  `pos_on_order_over_stock` / `web_on_order_over_stock`.
- Margen comercial estimado y realizado (costo confirmado: stock propio vendido o bajo
  pedido recibido), «costo desconocido» y reembolsos con y sin IGV, aparte.

**Changed**
- Un apartado web cuyo pedido tiene un pago pendiente que la pasarela aún puede confirmar
  ya no vuelve al estante por vencimiento: decide la conciliación (2 h; sin límite si la
  respuesta fue indecidible). La caja tampoco lo libera dentro de ese plazo.
- La liberación de apartados vencidos se decide bajo el bloqueo del estante y del equipo:
  barridos simultáneos escriben una sola línea de Kardex.
- «Bajo pedido» con stock: el 409 `stock_available` sigue siendo la respuesta por omisión
  (antes «por confirmar»; ahora aprobado por el propietario con las dos excepciones).

## 2026-10-15 — DEVICE-COMMERCE-01 · DC3: correcciones de la revisión independiente

Migración `0134` editada antes de publicar (índice único de ofertas y CHECK más estricto).

**Fixed**
- La carga Excel de ofertas ya no crea dos veces la misma oferta (dos vistas previas del mismo
  archivo, o dos personas a la vez): índice único por proveedor, variante y vigencia, y el
  segundo intento se rechaza con «El archivo cambió: vuelve a previsualizarlo».
- El costo pactado sólo lo escribe quien aplica con `costs.view`; una celda de costo vacía no
  borra el costo; una oferta desactivada a mano no se reactiva (columna opcional «Activa»).
- Un pedido reembolsado o cancelado devuelve a la oferta lo comprometido («No se pudo
  abastecer»); el pago deja «por confirmar» una línea cuyo producto salió de «Bajo pedido»;
  un pedido sin sucursal compromete igual sus líneas bajo pedido.
- «Bajo pedido» se rechaza (409 `stock_available`) en la web y en caja mientras el stock
  propio cubre la línea (por confirmar con el propietario).
- La carga bloquea sus ofertas en orden de id; el CHECK exige cantidad confirmada para
  comprometer; la vuelta atrás también vacía las líneas de carrito bajo pedido.
- «Mis pedidos» (`GET /api/orders/`) vuelve a la forma fijada de la línea; una línea bajo
  pedido añade sólo su plazo y ya no se publica el estado interno del abastecimiento.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC3: proveedores y venta bajo pedido

Migración `0134` (proveedores, ofertas, modo de venta, origen de la línea; aditiva, reversible).

**Added**
- Proveedores y ofertas de proveedor por variante, con historial y desactivación; modo
  «Bajo pedido» por producto; carga Excel «Ofertas de proveedor» (vista previa con errores
  por fila, aplicación idempotente, columna de costo sólo con `costs.view`) y exportación.
- Venta bajo pedido en la tienda («Bajo pedido — entrega en N días», a pedido explícito del
  comprador) y en caja; el pago compromete la oferta sin mover stock; recibir del proveedor
  escribe entrada y salida; «No se pudo abastecer» devuelve lo comprometido y marca el pedido.
- `expire_supplier_offers` y su línea de cron; `ops_status` avisa de pedidos pagados con
  abastecimiento por confirmar o fallido; resumen de solo lectura «Pendiente de liquidar al
  proveedor».

**Changed**
- Un pedido con productos bajo pedido no recibidos no pasa a listo, enviado ni entregado.

**Fixed (segunda revisión de DC2)**
- Compradores de seminuevos distintos de una variante pequeña ya no se bloquean entre sí
  (reparto sólo desde 4 equipos + techo por empresa); el pedido pagado de un carrito gana su
  equipo frente a un checkout posterior sin pagar; un solo orden de bloqueos al apartar;
  equipos sin costo entran al costo con que salieron.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC2: revisión independiente

Migración `0133` (`StockUnit.hold_origin`, `hold_started_at`; aditiva, reversible).

**Security**
- Un mismo origen aparta a lo sumo 3 equipos entre todos sus carritos; los apartados web no
  pasan de la mitad de los equipos de un producto en la sucursal (mínimo uno); throttle
  `device_hold` 10/min por dirección; un apartado no se amplía más allá de 60 minutos desde
  que se tomó.
- El precio de venta de un equipo exige `products.manage`.

**Fixed**
- `bind_to_order` ya no ata el apartado de otro carrito.
- Dos checkouts de un carrito: el pedido anterior no abre pago ni vende el equipo.
- Archivos de productos anteriores a DC2 con «Modelo» o «Color» cargan como antes.
- Quitar un equipo que se está vendiendo ya no da 500; no se aparta un equipo de un modelo
  retirado de la web; la app no lista seminuevos; el recuento de seminuevos del panel es el
  de la sucursal de la tienda; un equipo sin costo sale al costo de referencia.

**Added**
- `release_expired_unit_holds --all-web`, `cancel_pending_unit_orders`, la línea de cron y
  los pasos para volver atrás.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC2: variantes, nuevos y seminuevos

En la rama `feat/device-commerce` (sin push). Migraciones `0130`–`0132` (aditivas, nulas o
con `db_default`, reversibles; `0132` sólo se deshace mientras ningún pedido tenga dos
equipos de un mismo producto). DEC-DEVICE-COMMERCE-01 · DC2.

**Added**
- Modelos (`ProductModel`), atributos y opciones con muestra de color, variantes
  (`Product.product_model`, `condition_line`), escala de estado estético por empresa.
- `GET /api/catalog/models/` y `/api/catalog/models/<slug>/`; página de modelo con
  capacidad, colores y combinaciones no disponibles deshabilitadas; seminuevos uno por uno.
- Apartado web de un equipo concreto en el carrito (`POST /api/cart/add/` con `unit`,
  `POST /api/cart/release-unit/`), con vencimiento y `release_expired_unit_holds`.
- Batería, estado estético, notas públicas, precio de venta y fotos públicas por equipo;
  lista «Seminuevos» en el panel; administración de modelos, opciones y escala.
- Columnas «Modelo», «Capacidad», «Color», «Línea» (productos y equipos) y «Estado
  estético», «Batería %», «Precio de venta» (equipos).

**Changed**
- Lo que se vende por unidad (variante serializada de un modelo): el pago vende el equipo
  apartado, no el más antiguo; cada equipo es su línea de pedido con su precio y su costo.
- La lista pública de productos no lista variantes seminuevas.
- La app nativa rechaza en el checkout los productos que se compran eligiendo el equipo.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC1: revisión independiente

**Security**
- Sin `costs.view`, la columna «Costo de referencia» de la carga de productos se ignora (no
  se compara ni se escribe).

**Fixed**
- El stock que entra sin costo queda «costo pendiente» (`0129`, `uncosted_quantity`) en vez
  de valorarse a un promedio viejo; sale primero.
- La rebaja de una promoción va a sus líneas, como en el comprobante F6.
- Instantáneas y promedios de sólo lectura en el admin de Django; `costs_view_report`.
- Desgloses del margen con el neto estimado de las líneas anteriores a DC1.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC1: costos y margen comercial

En la rama `feat/device-commerce` (sin push). Migraciones `0126` (datos), `0127` y `0128`
(aditivas, `db_default` en las columnas NOT NULL, reversibles). DEC-DEVICE-COMMERCE-01.

**Security**
- `GET /api/admin/inventory/units/` devolvía el costo de cada equipo a quien tenía sólo
  `inventory.view`. Ahora el costo viaja sólo con `costs.view`, en la lista, el detalle, la
  recepción y las descargas.

**Added**
- Capacidad `costs.view` («Ver costos y márgenes») para el preset `Administrador` sin
  modificar (`0126`) y los roles heredados `admin`/`superadmin`.
- Costo promedio ponderado por sucursal, costo específico por equipo y costo de cada línea
  de Kardex; `Product.reference_cost`.
- Costo y base sin IGV congelados en cada línea vendida (web y caja).
- `GET /api/admin/sales/margin/` y la sección «Margen comercial» del resumen de ventas.
- «Valor al costo» junto al valor a precio de venta en el inventario.
- Columnas «Costo de referencia» (productos) y «Costo unitario» (stock, opcional).

**Changed**
- El costo en las descargas es de `costs.view`, no de `inventory.adjust`.
- «Precio costo» de la plantilla POS ya no se ignora: es el costo de referencia.
- El reporte de stock trae «Costo promedio» (vacío sin `costs.view`).
- El costo de un equipo vendido no se puede cambiar.

## 2026-10-14 — SALES-NOTE-CONTROL-01

En la rama `feat/sales-note-control` (sin push), sobre #119. Migración nueva `0125` (aditiva).

**Added**
- Panel › Ventas › Notas de venta: lista con filtros (vigentes, anuladas, prueba, fechas,
  sucursal, emisor), marca ANULADA y detalle con el registro de anulación.
- «Anular nota de venta», sólo para el usuario Master en la empresa de la nota: tipo de
  motivo (prueba, error de emisión, otro) y motivo obligatorios; auditoría `sales_note_voided`.
  `POST /api/admin/sales-notes/<id>/void/`.
- Observaciones internas de una nota, sólo añadir, nunca impresas; auditoría
  `sales_note_remark_added`. `POST /api/admin/sales-notes/<id>/remarks/`.
- `GET /api/admin/sales-notes/` y `GET /api/admin/sales-notes/<id>/` (PUT, PATCH y DELETE
  responden 405).

**Changed**
- La nota de un pedido cancelado guarda el mismo registro de anulación (`pedido_cancelado`).
- La API de la nota del pedido devuelve el registro de anulación y la sucursal; el panel del
  pedido muestra ANULADA y el motivo.
- La térmica no reimprime una nota anulada; un ticket encolado antes sale con ANULADA.
- El admin de Django de las notas de venta es entero de sólo lectura.
- (Revisión) Las columnas nuevas de texto llevan valor por defecto en la base: la versión
  anterior sigue emitiendo notas mientras se migra. Una nota de un pedido cancelado ya se
  trata como anulada (409). Un ticket de una nota anulada encolado antes se cancela al
  entregarlo y no se reenvía. La nota anulada con el filtro «Vigentes» sale de la lista.

**Not changed**
- Número, fecha, líneas, importes, impuestos y pago de una nota emitida; el pedido, los
  pagos, el stock, los comprobantes SUNAT, la serie y su «Próximo número»; tableros e
  ingresos. Ninguna nota existente se marca como prueba automáticamente.

## 2026-10-14 — ORDER-CANCEL-01 y SALES-NOTE-DESIGN-01

En la rama `feat/order-cancel-sales-note` (sin push). Migración nueva `0124` (aditiva).

**Added**
- Panel › Pedido: «Cancelar pedido» para un pedido en línea pagado cuyos productos no han
  salido, con confirmación y motivo obligatorio; después, el bloque «Pedido cancelado» (quién,
  cuándo, por qué, stock, aviso fiscal). `POST /api/admin/orders/<id>/cancel/`.
- Kardex: tipo «Devolución por pedido cancelado» (`order_cancel_return`).
- Registro `OrderCancellation` (uno por pedido) y entrada de auditoría `order_cancelled`.

**Changed**
- La nota de venta se titula «NOTA DE VENTA» y termina con la línea «Documento de control
  interno, sin validez tributaria», sin la franja enmarcada (A4, 80 mm y térmica).
- Un pedido cancelado no cambia de estado de despacho (409 `order_cancelled`).
- Los PDF de un pedido cancelado (nota A4 y 80 mm, constancia) se siguen descargando,
  marcados «ANULADA» / «PEDIDO ANULADO»; su ticket no se imprime en la térmica.
- Un cobro que llega para un pedido cancelado se archiva como cobro duplicado, con el estado
  del pedido en la auditoría; el pedido sigue cancelado y pagado.
- Marcar un fallo de pago sólo afecta a un pedido que todavía espera su pago.
- Un pedido que alguna vez salió (equipo marcado como entregado, paso por enviado o
  entregado, o fecha de envío en su entrega) no se cancela aunque se le devuelva a un estado
  anterior.
- No se emite boleta/factura ni nota de venta interna de un pedido que se canceló mientras
  tanto; ninguno gasta su número.
- Un equipo devuelto antes de cancelar no se repone dos veces, y el que se entregó en su
  lugar vuelve al estante: se repone todo equipo que siga vendido al pedido.
- El resumen de un cliente (pedidos e importe pagados, última compra) ya no cuenta los
  pedidos cancelados.

**Not changed**
- Pagos (no hay reembolso), comprobantes fiscales (ni nota de crédito ni baja automáticas),
  avisos al comprador, tableros e ingresos, y el «Cancelado operativo» del despacho.

## 2026-10-14 — Despliegue de #115, #116 y #117

**Deployed**
- `master` `041d0fd` (merge de #117) en producción desde el 2026-10-14, 01:14 (Lima). El
  servidor pasó de `14e658c` a `041d0fd` con copia previa (`db-20261014-011108.sql.gz`,
  `evidence-20261014-011108.tar.gz`) y las migraciones `0122` y `0123`.
- Entra INVENTORY-UNIFIED-01: visibilidad en bloque, exportaciones, centro de gestión masiva
  e imágenes en lote, con las decisiones del propietario del 13 y 14 de octubre.
- #116 cambia sólo el CI (seis fragmentos); #115, sólo documentación.

**Verified**
- Copia previa restaurada en un PostgreSQL desechable; `0122` y `0123` aplicadas, deshechas y
  aplicadas otra vez sobre esa copia con la imagen nueva, con el esquema de vuelta idéntico.
- Empresas, productos, imágenes, movimientos de stock, pedidos, totales e intentos de pago,
  iguales antes y después. Chequeo de salud en verde; páginas públicas, catálogo, carrito y
  checkout responden; las rutas nuevas del panel piden sesión; la ruta de notificación de pago
  responde 405 a un GET.
- CI de `ce2f8d0` (árbol de `041d0fd`): 7109 pruebas en seis fragmentos, en verde.

**Not changed**
- Pasarela de pago («Mi Cuenta Web» en TEST, sin pausa), variables de entorno (no se definió
  `ADMIN_EXPORT_RATE`: vale 6/min), `deploy/Caddyfile` y cron del servidor.

## 2026-10-13 — INVENTORY-UNIFIED-01: decisiones del propietario

En `master` por #117 y desplegado el 2026-10-14. Migración nueva `0123` (aditiva).

**Added**
- Configuración › «Publicación en e-commerce»: exigir imagen para publicar en bloque
  (apagado por omisión).
- El archivo del catálogo para volver a cargar trae las columnas «Estado» e «Identificador».
- `ADMIN_EXPORT_RATE`: cupo configurable de descargas del inventario (6 por minuto).

**Changed**
- Un producto nuevo cargado sin «Destino» queda como «Solo stock interno».
- Publicar en bloque —la acción de la lista y la carga de productos— pide estar activo,
  con precio y con categoría; la imagen, sólo si la empresa lo configura. En la carga, lo
  que no cumple se carga igual, queda interno y la fila dice por qué.
- El archivo para volver a cargar lleva productos activos e inactivos y respeta el filtro.
- Las celdas que empiezan por `=`, `+`, `-` o `@` se ven tal cual en los Excel descargados,
  sin apóstrofo, y siguen sin ejecutarse.
- Cuando se piden demasiadas descargas, el panel dice en cuántos segundos volver.

**Fixed**
- Un producto sin código renombrado ya no se crea otra vez al recargar su archivo.
- Imágenes en lote (decisión del 2026-10-14): el código se busca sin distinguir mayúsculas, espacios
  ni forma Unicode; si coincide con más de un producto no se asigna y se dice; lo que no tiene
  producto se lista y el resto se aplica.
- Una carga nunca reactiva ni desactiva un producto existente.

**Security**
- La app ya no da la dirección de un producto que dejó de venderse en «Mis pedidos».

**Verified**
- Suite completa del backend sobre `6e556c9`: 7056 pruebas, 0 fallos, 6 omitidas.
- Jest 1341/1341, tipos y lint limpios; Playwright 97/97; `sh deploy/rehearsal.sh` `ENSAYO: OK`
  (149) con `0122` y `0123`.
- Tres revisiones independientes sin P0 ni P1.

## 2026-10-13 — INVENTORY-UNIFIED-01: correcciones tras la revisión independiente

En la rama `feat/inventory-unified`; sin desplegar. Sin migraciones nuevas.

**Security**
- La descarga anterior del inventario y el `errors.csv` de las cargas ya no escriben texto que
  una hoja de cálculo ejecute como fórmula.
- «Mis pedidos» ya no muestra el precio de hoy, la descripción, el stock ni la galería de un
  producto que dejó de venderse en la web.
- La acción en bloque de productos se aplica en la empresa para la que se abrió la pantalla,
  aunque otra pestaña cambie de empresa.

**Fixed**
- «Todo lo que coincide» ya no puede cambiar un producto que no se contó.
- La carga de productos y la acción en bloque, a la vez sobre los mismos productos, ya no se
  bloquean entre sí (error 500).
- El archivo del catálogo para volver a cargar sólo lleva productos activos.
- Una búsqueda con un carácter nulo, o una sucursal con un carácter de control en el nombre, ya
  no dan error 500.
- La carga de imágenes nota si cambió la imagen principal o el orden desde la vista previa, no
  deja copias de lo que ya estaba en la galería, y su resultado enlaza a cada galería.
- Lista de productos: una respuesta lenta no pisa a la nueva; la selección se quita al desactivar
  una fila; no se confirma una selección vacía; tras vaciar la última página se vuelve a la anterior.
- El pago no deja enviar un carrito con una línea que ya no está disponible y dice qué producto
  rechazó el servidor; el contador del carrito no cuenta esas líneas.

**Changed**
- Las descargas del inventario tienen su propio límite: 6 por minuto.
- La vista previa de la carga de productos avisa de cada producto existente que pasa a publicarse
  sin estar listo, y dice cuántos cambian de destino antes de aplicar.
- La tarjeta del ZIP avisa cuando los filtros hacen que no sea el inventario completo.
- Las tarjetas del catálogo y del ZIP avisan cuando se pidió «Inactivos»: un archivo para volver
  a cargar lleva sólo productos activos.

## 2026-10-13 — INVENTORY-UNIFIED-01 (partes 3 y 4)

En la rama `feat/inventory-unified`; sin desplegar. Migración `0122` (sólo opciones de un campo).

**Added**
- Panel › Inventario › **Gestión masiva de inventario**: importar, exportar, imágenes en lote e
  historial en una pantalla. Las tres cargas (productos, stock, equipos) siguen donde estaban.
- «¿Qué archivo tengo?»: se elige un Excel y el sistema dice a qué carga corresponde y por qué, o
  que es un reporte, o que mezcla dos cargas. No carga nada.
- Imágenes en lote para productos que ya existen: muchos archivos o un ZIP, cada uno a su
  producto por el nombre del archivo (`FUNDA.png`, `FUNDA_2.png`…) o con un libro «Imágenes».
  Vista previa antes de aplicar; añadir o, con confirmación escrita, reemplazar la galería.
- El historial de cargas muestra las cargas de imágenes y permite descargar los errores de
  cualquier carga.
- `docs/imagenes-y-evidencias.md`: dónde viven las imágenes, cómo se copian y se sirven, y qué
  haría falta para pasar a un almacenamiento de objetos.

**Changed**
- `POST /api/admin/imports/inspect/` responde además `suggested_import_type` y acepta
  `import_type=auto`.
- `POST /api/admin/products/import/preview/` acepta `kind=images`.

## 2026-10-13 — INVENTORY-UNIFIED-01 (partes 1 y 2)

En la rama `feat/inventory-unified`; sin desplegar. Sin migraciones ni capacidades nuevas.

**Added**
- Publicar u ocultar varios productos a la vez desde Panel › Productos: columna «E-commerce»,
  filtros Todos / Publicados / Internos y por tipo (por serie / por cantidad), selección por fila,
  por página o de todos los resultados con su total exacto, confirmación con la cuenta y resultado
  con lo que cambió, lo que ya estaba y lo que no se publicó y por qué.
- `POST /api/admin/products/bulk-visibility/` (`products.manage`). Sólo cambia «en la web»: ni
  activo, ni precio, ni stock, ni equipos, ni Kardex.
- La lista de productos del panel filtra por `is_serialized` y cada fila dice qué le falta para
  publicarse en bloque (`publication_problems`).
- Descargas del inventario: `GET /api/admin/inventory/exports/{products,stock,units,full}/`, en
  modo «para volver a cargar» o «reporte», con filtros de sucursal, categoría, tipo, existencia,
  condición, visibilidad y estado. El inventario completo es un ZIP con `Productos.xlsx`,
  `Stock.xlsx`, `Equipos.xlsx` y `LEEME.txt`.
- Panel «Exportar» en Inventario › Carga de stock.

**Changed**
- El carrito marca `available: false` la línea de un producto que dejó de venderse en la web, la
  muestra como «Ya no está disponible», no la suma y no ofrece seguir al pago mientras esté.
- Las cargas masivas rechazan los reportes (hojas «Reporte de …») y leen sin el apóstrofo de
  protección el texto que las descargas guardan delante de `=`, `+`, `-` o `@`.
- En la lista de productos, «Solo stock interno» se muestra en la columna «E-commerce».

**Fixed**
- El archivo de stock para volver a cargar ya no incluye productos con número de serie, que la
  carga de stock rechazaba: lo descargado vuelve a entrar sin filas con error.

**Security**
- La lectura del carrito ya no entrega precio, stock ni descripción de un producto oculto o
  desactivado después de añadirse, y no se puede cambiar la cantidad de esa línea.
- Las descargas nuevas protegen las celdas que una hoja de cálculo ejecutaría como fórmula,
  entregan «Costo» sólo a quien puede ajustar inventario y no salen de las sucursales de quien
  descarga.

## 2026-10-13 — CI-OPTIMIZATION-01: la suite del backend, en fragmentos paralelos

En la rama `chore/ci-optimization`; sin push. Sólo CI, scripts de desarrollo y sus pruebas: ningún cambio
de comportamiento, de migraciones ni de settings.

**Changed**
- `Backend PostgreSQL Validation` corre la suite completa en 6 trabajos a la vez (`Django shard N/6`) y
  un trabajo final, `Django tests on PostgreSQL`, que falla si alguno no pasó. Antes: un solo trabajo de
  50–100 min. Esperado: 12–20 min (por medir en GitHub).
- El backend también se dispara cuando cambia un archivo de fuera de `backend/` que leen sus tests:
  `deploy/**`, `docker-compose.prod.yml`, `docs/internal-parity-matrix.md`, `frontend/app/admin/**`,
  `frontend/app/auth/components/DevQuickLogin.tsx`.
- Un push a `master` ya no cancela el run del push anterior (en los PR, sí). `Frontend UX/UI Validation`
  corre también en `master`: valida el merge y deja la caché de npm donde los PR pueden leerla.

**Added**
- `backend/scripts/ci_shards.py` (reparto por clase, sin lista que mantener) y `ci_shard_weights.json`.
  Añadir o borrar un test no mueve a ningún otro de fragmento, y las `TransactionTestCase` van siempre
  juntas: cinco de ellas sólo pasan después de que otra haya vaciado la base (TEST-TTC-RESET-SEQ).
- `backend/scripts/affected_tests.py`: qué tests correr primero según lo que cambió. Ayuda local; el CI
  no la usa.
- `store/test_ci_shards.py`, `test_affected_tests.py`, `test_ci_workflow.py` (44 pruebas).

## 2026-10-13 — Despliegue de #111 (y constancia del de #110)

**Deployed**
- `master` `14e658c` (merge de #111) en producción desde el 2026-10-13, 15:35 (Lima). El
  servidor pasó de `dfc817a` a `14e658c` con copia previa (`db-20261013-152521.sql.gz`,
  `evidence-20261013-152521.tar.gz`) y las migraciones `0118`–`0121`.
- Entran CLIENT-SEC-01 (fase 1) y la base de DELIVERY-01.
- #110 («Mi Cuenta Web», migración `0117`) estaba en producción desde el 2026-10-11,
  22:46 (Lima), de `3057dd2` a `dfc817a`.

**Verified**
- Copia previa restaurada en un PostgreSQL desechable; `0118`–`0121` aplicadas,
  deshechas y aplicadas otra vez sobre esa copia, con el esquema de vuelta idéntico al
  de `0117`.
- Pedidos, totales, pagos e intentos, iguales antes y después. Salud, páginas, rutas
  nuevas y registro, sin sesión y sin crear datos.

**Not changed**
- Pasarela de pago (TEST), variables de entorno, `deploy/Caddyfile` y cron del servidor.

## 2026-10-13 — CLIENT-SEC-01: ajustes tras la revisión previa al despliegue

En la rama `feat/client-sec-delivery`; sin desplegar. Sin migraciones.

**Fixed**
- Un pedido de invitado cuyo documento está en la ficha de una cuenta recibe, al pagarse, una
  ficha propia sin documento: el comprador vuelve a recibir «listo para recoger» y «enviado».
  Antes (en esta rama, nunca publicado) quedaba sin ficha y sin avisos.
- Dos personas archivando el mismo documento a la vez: la segunda recibe «ya existe» (409) en
  vez de un error.
- Un pedido pagado que pierde una carrera al archivarse se reintenta; un fallo al archivarlo
  ya no puede hacer fallar la confirmación del pago.

**Security**
- Para tratar un pedido pagado como «la misma persona reintentando» tienen que coincidir
  nombre, teléfono y correo con la ficha provisional, no sólo el correo.

**Changed**
- `ops_status` no cuenta como «sin evaluación» los pedidos anteriores a la primera evaluación.

## 2026-10-13 — CLIENT-SEC-01 y DELIVERY-01: correcciones tras la tercera revisión

En la rama `feat/client-sec-delivery`; sin desplegar. Sin migraciones nuevas.

**Security**
- Los avisos de un pedido («listo para recoger», «enviado») van al correo escrito en ESE
  pedido, no al de la ficha a la que está enlazado.
- El pedido de un invitado sólo se enlaza por documento con una ficha establecida (creada por
  el personal, o con un pedido pagado o una reparación). Una ficha que sólo dejó un checkout
  sin pagar ya no recibe el pedido de la persona real; ese pedido se archiva al pagarse.
- En el mostrador, una ficha no establecida que tiene el documento de la persona que se está
  atendiendo lo suelta (auditado) en vez de devolver «ya existe»; una establecida conserva
  el 409. Vale también para la ficha que una cuenta declaró para sí en «Mi cuenta».
- Un checkout con sesión nunca escribe el documento en la ficha de la cuenta: se añade en
  «Mi cuenta». Deja de saltarse el cupo diario y de responder si un documento está en uso.
- Al desvincular una cuenta de una ficha, su libreta de direcciones se apaga.
- El checkout de la app exige para el carné de extranjería lo mismo que la web (6 a 12 letras
  o números ASCII).

**Fixed**
- Quien compró con cuenta y tiene la ficha sin documento puede completarlo una vez desde
  «Mi cuenta» aunque ya tenga un pedido pagado.
- Reenviar el enlace de seguimiento derivado junto con otra guía ya no lo deja congelado; la
  respuesta del personal dice si el enlace es escrito (`tracking_url_typed`).
- Un medio carácter en la dirección de seguimiento o en la plantilla del transportista se
  rechaza en vez de dar error.
- Con 200 direcciones quitadas ya no se bloquea la libreta: la nueva ocupa la fila quitada
  más antigua.
- Un teléfono pegado con espacios duros se acepta en «Mi cuenta» igual que en el checkout.
- La explicación de la retención dice los tres estados que retiene: listo para retiro,
  enviado y entregado.

**Changed**
- En la señal de contacto, pedidos con el mismo teléfono, correo y documento son un solo
  comprador (una persona en varios dispositivos).
- `ops_status` añade dos notas, nunca alarmas: pedidos pagados que esperan revisión (con la
  antigüedad del más viejo) y pedidos en línea del último día sin evaluación.

## 2026-10-12 — CLIENT-SEC-01 y DELIVERY-01: correcciones tras la segunda revisión

En la rama `feat/client-sec-delivery`; sin desplegar.

**Security**
- Un checkout con sesión ya no deja en la ficha de la cuenta un documento que el perfil no
  dejaría guardar: la ficha lo toma sólo si la cuenta probó su correo y nadie en la tienda
  lo tiene; si no, la ficha nace sin documento y el pedido conserva lo escrito.
- El código de «Verificar mi correo» tiene un propósito de token propio y su correo no lleva
  enlace: una cuenta apagada después de pedirlo ya no se reactiva por la recuperación, el
  enlace o el reenvío. El código queda ligado a la dirección a la que se envió.
- El cupo de tres cambios de documento al día se cuenta en la auditoría
  (`customer_document_change_attempted`), no en la memoria del proceso: un reinicio no lo
  devuelve. Un doble toque en el primer guardado gasta un intento.
- Los dos checkout (web y v1) sólo admiten los dígitos 0-9 en documento y teléfono.
- Una ficha archivada no se borra al reclamar una reparación ni admite direcciones nuevas.

**Fixed**
- Una fecha de envío fuera de 2000-01-01 … hoy + 1 año se rechaza (antes una fecha del año
  9999 se guardaba y dejaba el pedido ilegible para todos); el flete se acota antes de
  redondearse; un texto con medio carácter se rechaza en vez de dar error.
- El enlace de seguimiento sigue al transportista y a la guía cuando es el derivado, y sólo
  cambia al escribirlo cuando lo escribió una persona (`OrderDelivery.tracking_url_typed`).
- Una entrada de agencia se puede corregir aunque su transportista se haya apagado.
- La tarjeta «Entrega» muestra el nombre de quien la escribió o «Personal de la tienda»,
  nunca el usuario.

**Changed**
- Las señales de velocidad cuentan también pedidos pagados (el sexto en una hora por origen,
  o en un día por teléfono, correo o documento) y se vuelven a mirar cuando el pedido se paga.
- Un comprador tiene como mucho 200 entradas de libreta entre activas y quitadas (desde la
  tercera revisión, al llegar se reutiliza la quitada más antigua).
- Deshacer la migración `0121` ya no borra los registros de entrega.
- `0118` añade la tercera opción de `AccountToken.purpose`; `0119` crea `OrderDelivery` con
  `tracking_url_typed` y sin `source_address` (ninguna de las dos estaba publicada).

**Removed**
- `OrderDelivery.source_address`: ningún código la escribía.

## 2026-10-12 — DELIVERY-01 (base)

En la rama `feat/client-sec-delivery`; sin desplegar. Aditivo: el checkout, los precios, los
documentos y los correos no cambian, y el flete no entra a ningún total.

**Added**
- Configuración › Transportistas: las agencias y couriers de cada empresa, con su dirección de
  seguimiento (`/api/admin/carriers/`). No se crea ninguno por defecto.
- «Mis direcciones» en «Mi cuenta»: varias direcciones y agencias por tienda, con destinatario
  propio y una predeterminada (`/api/account/addresses/…`, `/api/v1/customer/<slug>/addresses/…`).
- Registro de entrega por pedido en línea (`OrderDelivery`): se crea con el pedido y el
  personal completa transportista, agencia, flete (informativo), guía y seguimiento desde la
  tarjeta «Entrega» del pedido (`…/orders/<id>/delivery/`, panel y API interna).
- En «Mis pedidos»: transportista, agencia, número de guía y enlace «Seguir mi envío».
- En el checkout: «Usar una dirección guardada» (sólo rellena el formulario).
- Migraciones `0119_delivery_base` y `0121_delivery_records_backfill`.

**Not started** (decisiones del propietario)
- Recojo en agencia como opción del checkout, cobro del flete, y los datos nuevos en
  documentos y correos.

## 2026-10-12 — CLIENT-SEC-01: correcciones tras la revisión

**Security**
- El pedido de un invitado ya no se enlaza por documento con la ficha de una cuenta: una
  cuenta no puede recibir el pedido ni los avisos de otra persona por tener su documento
  (enmienda a DEC-CUSTOMER-01).
- Guardar un documento en el perfil exige el correo verificado y tiene un cupo de tres cambios
  al día por cuenta.
- El titular no puede cambiar una ficha archivada, ni el documento de una ficha que creó la
  tienda o que ya tiene un pedido pagado, ni dejar un documento en blanco.
- DNI, RUC y teléfono sólo admiten los dígitos 0-9; los nombres no admiten caracteres de control.

**Added**
- «Verificar mi correo» en «Mi cuenta»: código de 6 dígitos al correo de la propia cuenta
  (`/api/account/verify-email/send/` y `/confirm/`, y sus equivalentes en v1).
- Todo enlace de recuperación de contraseña usado deja el correo como verificado.

**Changed**
- Un pedido pasa a «por revisar» —y avisa al personal— cuando se paga, no cuando se crea.
- Las señales de velocidad cuentan compradores distintos, y a los demás sólo si pagaron.
- La retención opcional incluye «listo para retiro».
- Reclamar una reparación funciona aunque antes se haya abierto «Mi cuenta», si esa ficha está vacía.
- Quien revisa un pedido se muestra por su nombre o como «Personal de la tienda».
- Migración `0120_client_sec_verified_backfill`: los datos de `0118` pasan a su propia migración.

## 2026-10-12 — CLIENT-SEC-01 (fase 1)

En la rama `feat/client-sec-delivery`; sin desplegar. Consultivo por defecto: sin tocar la
configuración, comprar, pagar y despachar funcionan como antes.

**Added**
- «Mi cuenta»: el comprador ve y corrige su nombre, teléfono y documento en la tienda
  (`/account`; `GET/PATCH /api/account/profile/` y `/api/v1/customer/<slug>/profile/`). El correo
  se muestra con «Verificado / Sin verificar» y no se edita ahí.
- `UserProfile.email_verified_at`: cuándo se probó el buzón de una cuenta. Campo añadido
  `email_verified_at` en `auth/me/` y `v1/auth/me/`.
- Evaluación de cada pedido en línea al crearse (`OrderRiskAssessment`): nivel bajo, medio o
  alto y los motivos, sin datos personales ni la IP.
- Revisión manual en el panel y en la API interna (`…/orders/<id>/risk-review/`): Aprobar o
  Rechazar con una nota, una vez por pedido. Es una referencia: no cancela, no devuelve ni
  cambia el pago o el despacho.
- En la lista de pedidos: etiqueta de riesgo y filtro «Por revisar» (`?review=pending`).
- Aviso en el panel «Pedido por revisar» para quien gestiona pedidos en esa sucursal.
- Configuración › Revisión de pedidos: «Monto de revisión» y «Retener los pedidos por
  revisar», las dos apagadas al nacer. Con la retención encendida, un pedido con revisión
  pendiente no se puede marcar como enviado o entregado hasta que alguien decida.

**Changed**
- El rechazo de «enviado / entregado» dice su motivo en `code`: `units_pending` (como antes) o
  `review_pending`.
- Migración `0118_client_sec`.

**Known, not fixed** (`docs/AUDIT_MEMORY.md`)
- CLIENT-SEC-VALIDATORS, CLIENT-SEC-IPHASH-RETENTION y las demás CLIENT-SEC-* de la tabla de
  deuda. (CLIENT-SEC-DOC-CLAIM y CLIENT-SEC-VERIFY-ACTIVE se cerraron: ver la entrada de arriba.)

## 2026-10-11 — PAY-GUARD-03

**Fixed**
- El checkout de la web limita también a las cuentas con sesión (10 por minuto, por usuario).
- «SDK web / Checkout»: `IZIPAY_ENV` con mayúsculas o espacios se lee igual que lo lee
  el cobro; antes un cambio de pasarela podía pasar con un formulario de producción abierto.
- Una pausa de pagos ya no vuelve al reactivar una pasarela que se apagó al cambiar de producto.
- `deploy/preflight.py` avisa de `PAYMENTS_PUBLIC_TEST` con cualquier valor que no sea
  vacío, `0`, `false`, `no` u `off`.
- El rechazo de un cambio de pasarela dice qué se puede hacer cuando la pasarela cobra
  con las variables del servidor (ahí no hay pausa).

**Added**
- La comprobación de estado da ATENCIÓN si `PAYMENTS_PUBLIC_TEST` está encendido en un
  servidor que no es de desarrollo.

**Known, not fixed** (`docs/AUDIT_MEMORY.md`)
- PAY-CAP-ATOMIC, PAY-WEB-ORPHAN-ORDER, PAY-FOREIGN-GOLIVE, PAY-RECONCILE-CAPACITY,
  PAY-DEFERRED-WINDOW, PAY-NOGATEWAY-500.

## 2026-10-11 — PAY-GUARD-02

**Added**
- «Pausar pagos nuevos» / «Reanudar pagos» en la consola: la pasarela deja de abrir pagos
  al momento, sin palabra, y sigue confirmando los ya abiertos (`IntegrationConfig.paused`,
  en la migración `0117`). Registros `integration_paused` e `integration_resumed`.
- Ajuste `PAYMENTS_PUBLIC_TEST` (apagado por defecto): el único modo de abrir los pagos
  de TEST a cualquiera. Las pruebas lo encienden en `store.suite_runner` (`TEST_RUNNER`).
- Límite por usuario en el checkout de la app (`checkout_user`, 10 por minuto) y tope de
  tres formularios vivos por pedido.
- Campo `code` en las respuestas de la app que no llevan formulario.
- `deploy/preflight.py`: ATENCIÓN si `PAYMENTS_PUBLIC_TEST` está encendido.

**Changed**
- Las claves de TEST no cobran a compradores vengan de la consola o de las variables del
  servidor. Antes, sólo las de la consola estaban restringidas.
- Revocar la configuración de pagos de la consola se rechaza si con ello pasaran a cobrar
  las claves de las variables del servidor.
- Un cambio de pasarela que no puede consultar los cobros abiertos (pasarela caída, que
  rechaza, que contesta con error, o sin credenciales) pide `INTERRUMPIR` y los deja en la
  auditoría, sean cuantos sean. La consulta previa dura como mucho 20 segundos.
- La conciliación no pregunta por intentos abiertos con otra tienda u otro entorno, cierra
  lo que nadie intentó pagar al final de su ventana, y reserva una cuarta parte de cada
  pasada para quien lleva más sin respuesta.
- Un rechazo con el formulario todavía vivo queda anotado en el intento, que sigue abierto.
- `reconcile_payments --reference` contesta con una frase que dice qué pasó.
- `deploy/preflight.py`: las claves de TEST del archivo ya no son «OK» («no para una
  tienda publicada»), y `MICUENTAWEB_API_URL` tiene que ser la oficial.
- Un checkout que encuentra la pasarela cambiada o en pausa ya no marca el pedido como
  fallido.

**Security**
- Las credenciales de «SDK web / Checkout» ya no muestran sus claves al imprimirse.

## 2026-10-11 — PAY-GUARD-01

**Added**
- Cambios de pasarela con cobros abiertos: el servidor consulta a «Mi Cuenta Web» y
  rechaza (409) activar el otro producto, apagar, revocar, cambiar de tienda o de
  entorno mientras un cobro pueda cobrarse todavía o siga sin resolver. La pantalla dice
  «El cambio no se hizo», cuántos son y cuándo reintentar.
- Registro de auditoría `payments_interrupted`, por empresa, cuando un cambio se hace
  sin poder comprobar los cobros abiertos («SDK web», o pasarela que no responde).
- Con claves de TEST de la consola sólo un MASTER abre un pago; los demás reciben «El
  pago en línea todavía no está disponible en esta tienda» (503, `payment_test_only`).
- `PaymentTransaction`: entorno y tienda con que se abrió el intento, cuándo se
  consultó por última vez, y los estados «Sin intento de pago» y «Cobro duplicado»
  (migración `0117_payment_attempt_origin`).
- Registros de auditoría `payment_confirmed_in_test`, `payment_duplicate`,
  `payment_undecided` y `payment_integrity_failed`, con la empresa del pedido.
- `reconcile_payments --reference <referencia>`: un solo intento, tenga la antigüedad
  que tenga.
- La comprobación de estado da ATENCIÓN por un cobro duplicado y por una respuesta de
  la pasarela que no se pudo decidir.

**Changed**
- Renovar contraseña o claves de «Mi Cuenta Web» en la misma tienda y entorno ya no
  pide `INTERRUMPIR` con cobros abiertos.
- Una notificación de rechazo de «Mi Cuenta Web» deja el intento esperando mientras su
  formulario pueda cobrar (30 minutos); antes lo cerraba y el pago que viniera después
  ya no se consultaba.
- Un pago autorizado sobre un pedido ya pagado queda como «Cobro duplicado»; antes,
  como un pago más.
- La conciliación pregunta primero por quien lleva más sin respuesta (antes, por el más
  reciente), cierra lo que nadie intentó pagar, y termina si la pasarela rechaza a
  quien llama.
- Antes de abrir un segundo formulario para un pedido se pregunta a la pasarela por el
  anterior.
- «Dirección de la API» de «Mi Cuenta Web» sólo admite `https://api.micuentaweb.pe`. No
  se siguen redirecciones.
- `reconcile_payments --hours` exige 1 o más.

**Fixed**
- Un pago repetido ya no vuelve a pagar un pedido que dejó de estar pagado.
- Varias conciliaciones a la vez dejan un solo `payment_reconciled`.
- Una respuesta cortada o ilegible de la pasarela ya no escapa como excepción.

**Security**
- Las credenciales de «Mi Cuenta Web» ya no muestran la contraseña al imprimirse.
- Un intento abierto con una tienda o un entorno no se confirma con otros.
- Un resultado que no declara haber sido firmado no se registra como firmado.

**Not verified**
- Nada contra la pasarela real. Lo que la prueba con claves de TEST tiene que contestar
  está en `docs/pagos-equipos-documentos.md` §1.5.

## 2026-10-11 — IZIPAY-MCW-AUDIT-01

**Added**
- `python manage.py reconcile_payments`: pregunta a «Mi Cuenta Web» (`Order/Get`) por
  los pagos que siguen sin notificación y paga los que estén cobrados, por el mismo
  camino y con las mismas comprobaciones que una notificación. Opciones `--hours` y
  `--limit`. Línea nueva en `deploy/crontab.example`, cada cinco minutos.
- Registro de auditoría `payment_reconciled`, con la empresa del pedido, por cada pago
  confirmado así. El intento queda sin firma verificada.
- La pasarela falsa de las pruebas exige también el contrato publicado de `Order/Get`.
- Segunda prueba contra el entorno real (se omite sin claves de TEST): qué contesta
  `Order/Get` de una referencia que nadie pagó.

**Changed**
- Notificación de «Mi Cuenta Web»: la firma se comprueba sobre la cadena recibida o,
  como el ejemplo oficial, con `\/` vuelto `/`. Antes, una notificación auténtica con las
  barras escapadas se rechazaba.
- La nota «pagos sin respuesta» de la comprobación de estado dice cómo preguntar a la
  pasarela.

**Docs**
- `docs/pagos-equipos-documentos.md` §1: comparación punto por punto con la
  documentación oficial y su página; pasos para escribir las claves de TEST en el
  panel; la consulta de pagos sin notificación.
- DEC-PAY-03. Deuda nueva: PAY-TEST-PUBLIC, KRYPTON-GLUE, PAY-RECONCILE-REHEARSAL.

**Not verified**
- Nada contra la pasarela real: no hay credenciales. No se hizo ningún cargo.

## 2026-10-11 — Despliegue de #102–#108

**Deployed**
- `master` `3057dd2` (merge de #108) en producción desde el 2026-10-11, 16:32 (Lima). El
  servidor pasó de `36c2fa4` a `3057dd2` con copia previa (`db-20261011-162832.sql.gz`,
  `evidence-20261011-162832.tar.gz`) y las migraciones `0113`–`0116` aplicadas.
- Entran MAIL-TEMPLATE-01 (fases 1, 2 y 3A), PRODUCT-DESTINATION-01, REGISTER-RACE-01,
  SERIAL-PICK-01 e IMPORT-SPLIT-01.

**Verified**
- Copia previa restaurada en un PostgreSQL desechable; `0113`–`0116` aplicadas,
  deshechas y aplicadas otra vez sobre esa copia, con el esquema de vuelta idéntico al
  de `0112`.
- Salud, páginas públicas, catálogo, rutas nuevas, esquema y registro, sin crear datos.

**Not changed**
- Pasarela de pago, variables de entorno y `deploy/Caddyfile` del servidor.
- La columna `price_override` sigue en la base (SERIAL-PRICE-DROP).

## 2026-10-11 — IMPORT-SPLIT-01

**Changed**
- Plantilla de productos: una sola hoja, «Productos», con sus cabeceras. Se retiran la
  fila de ayuda, la de ejemplo y las hojas «Categorías», «Instrucciones» y «Ejemplo».
  Se descarga como `carga-masiva-productos.xlsx`.
- Plantilla de equipos: una sola hoja, «Equipos». Se retiran la fila de ejemplo y la
  hoja «Instrucciones». Se descarga como `carga-masiva-equipos.xlsx`.
- La categoría se elige de una lista dentro de la celda, con las categorías activas de
  la empresa. Antes apuntaba a una hoja aparte.
- Menú: «Carga de productos» y «Carga de stock» en lugar de dos «Carga masiva».
- Carga de equipos: se rechazan más cabeceras de cantidad o de stock («Cantidad
  inicial», «Stock inicial», «Nº de unidades», «Inventario»…), no sólo las llamadas
  exactamente «Cantidad» o «Stock». No se rechazan las que cuentan otra cosa («Stock
  mínimo», «Unidades de medida», «Cantidad de SIM»).
- Carga de equipos: la columna de serie se reconoce también como «Nº de serie», «No. de
  serie», «Nro. de serie» y «S/N».
- La lista de «Destino» ya no bloquea lo escrito; un valor que no es ninguno de los dos
  sigue siendo un error de fila al subir.
- En la previsualización de cualquier carga, las filas con aviso van justo después de
  las de error.

**Added**
- Nota en cada cabecera de las dos plantillas con lo que va debajo.
- Plantilla de equipos: lista de condición y lista de las sucursales de quien descarga.
- Entrada de menú «Carga de equipos».
- Cada pantalla de carga dice qué hace y enlaza a las otras dos.
- Carga de productos: una columna de stock, de serie o de IMEI se avisa a la vista en la
  previsualización, con a dónde ir.
- Carga de equipos: aviso en la fila cuando trae IMEI y el producto no está marcado
  «lleva IMEI». El IMEI se guarda, como en «Registrar equipo». La cuenta de esas filas
  queda en el resumen del trabajo y en la auditoría de la carga
  (`imei_on_unmarked_products`).

**Sin cambio**
- Los archivos hechos con las plantillas anteriores se siguen importando.
- Sin migración.

**De la auditoría independiente, antes de publicar el cambio**
- El aviso de IMEI bajo un producto sin marca no se veía en archivos de más de 300
  filas: la fila avisada quedaba fuera de las mostradas y la cuenta no salía en pantalla.
- La cuenta de la auditoría era la de la previsualización, no la de lo guardado.
- El rechazo por columna de cantidad alcanzaba a «Stock mínimo» o «Unidades de medida» y
  dejaba pasar «Nº de unidades» o «Inventario».
- Un carácter de control en el nombre de una sucursal hacía fallar la descarga de la
  plantilla de equipos.
- Un nombre de categoría o de sucursal que empieza como una fórmula se ofrecía en la
  lista, y elegirlo en Excel lo habría escrito como fórmula.
- El enlace «Descargar errores» de la carga de equipos no llevaba la empresa elegida.

Desplegado el 2026-10-11 (`3057dd2`).

## 2026-10-11 — SERIAL-PICK-01

**Changed**
- Caja: un producto con serie no se vende sin identificar el equipo. Se escanea su IMEI
  o su serie, o se escribe a mano cuando el lector no lee. Antes se vendía el más antiguo
  de la sucursal sin dejar elegir.
- A mano: el IMEI se valida (15 dígitos y dígito de control), se muestra qué equipo es y
  se confirma. Queda registrado que se escribió a mano y quién lo hizo.
- Pedido web: el equipo que se entrega se identifica en la ficha del pedido. Sin eso el
  pedido no pasa a «enviado» ni a «entregado» (409). Puede ser otro equipo del mismo
  modelo que el que apartó el pago.
- La nota de venta y el ticket imprimen el equipo identificado, y ninguno antes.

**Added**
- `OrderUnit`: qué equipo, de qué pedido, cómo se identificó, quién y cuándo
  (`0116_serial_pick`). Auditoría `order_unit_identified` y `order_unit_forgotten`.
- `GET /api/admin/pos/units/lookup/` y `GET /api/v1/internal/<empresa>/sales/pos/units/lookup/`.
- `/api/admin/orders/<id>/units/…` y `/api/v1/internal/<empresa>/orders/<id>/units/…` para
  consultar (GET `lookup/`), identificar (POST) y quitar (DELETE) el equipo de un pedido.
  El detalle del pedido dice qué falta y qué se puede quitar todavía.
- La venta de caja acepta `units: [{id, method}]` por línea y la respuesta los devuelve.
- Los componentes de un combo dicen si llevan serie.

**Removed**
- `StockUnit.price_override`, el «precio propio» de un equipo. Se cobra el precio del
  producto. El campo desaparece del formulario de equipos y de la API. La columna sigue
  en la base una versión más (SERIAL-PRICE-DROP).

**Migración**
- Lo ya vendido se copia como «asignado por el sistema (regla anterior)» para que sus
  documentos se reimpriman igual. Un pedido web pagado y aún sin entregar no se copia:
  pedirá identificar su equipo.

**De la revisión independiente, antes de publicar el cambio**
- Un equipo identificado y devuelto antes de entregarse seguía contando como
  identificado: el pedido se podía entregar nombrando un equipo que estaba en el estante.
- Había pedidos que no se podían entregar nunca: si el equipo apartado se devolvía, o si
  el producto pasó a llevar serie después de pagarse el pedido.
- La migración borraba una columna que la versión anterior, aún en línea durante el
  despliegue, seguía leyendo: errores en caja, inventario y confirmación de pagos hasta
  levantar la versión nueva. La columna se conserva una versión más.
- La entrega bloqueaba en orden contrario a una venta: podían interbloquearse.
- Devolver un pedido entregado a «en preparación» permitía cambiarle el equipo.
- La app (API v1) recibía la negativa pero no tenía cómo identificar el equipo.
- Con dos pedidos del mismo modelo en espera, la caja del otro pedido se rechazaba como
  «vendida».
- Una negativa nombraba la sucursal donde estaba el equipo.
- Una serie de 15 dígitos no se encontraba, y una serie numérica no se podía escribir a mano.
- Un código pegado después de una lectura heredaba el ritmo del lector.

Desplegado el 2026-10-11 (`3057dd2`).

## 2026-10-08 — REGISTER-RACE-01

**Fixed**
- Varios registros simultáneos del mismo correo creaban varias cuentas, y ese correo
  quedaba sin poder verificarse ni recuperar su contraseña.

**Added**
- Índice único del correo de las cuentas, sin distinguir mayúsculas
  (`0115_user_email_unique_ci`). La migración se detiene si encuentra duplicados y no
  fusiona nada.
- `python manage.py list_duplicate_emails`: lista, en sólo lectura, las cuentas que
  comparten correo.

**Changed**
- Un registro que pierde la carrera —por el correo o por el nombre de usuario— responde
  como uno que llega tarde, no con un error 500. La entrada con Google, igual.
- El registro sólo acepta correos con caracteres ASCII.

**De la revisión independiente, antes de publicar el cambio**
- El índice comparaba con `LOWER` y el código con `UPPER`: en la base de producción
  seguían cabiendo dos cuentas con direcciones como «ınfo@» e «info@». El índice usa
  ahora la misma expresión que las búsquedas, y los duplicados se cuentan con ella.
- Dos pruebas antiguas creaban cuentas duplicadas y quedaban rotas.
- Un rechazo de la base por otro motivo se respondía como «inténtalo de nuevo» sin
  dejar rastro; ahora sólo las dos reglas de identidad se responden como «ya existe».
- Si un duplicado aparecía mientras se migraba, el error de la base citaba el correo.
- El listado mostraba enteros los nombres de una o dos letras.

Desplegado el 2026-10-11 (`3057dd2`).

## 2026-10-08 — PRODUCT-DESTINATION-01

**Added**
- `Product.is_published_online`: «Publicar en e-commerce» o «Solo stock interno», aparte
  de «activo». Campo «Destino» en la ficha del producto, etiqueta en la lista y filtro
  `?is_published_online=` en la API del panel.
- Carga masiva: columna «Destino» (también «Destino (pendiente web)»), validada y visible
  en la vista previa; categoría para las filas que no traen una.
- Plantilla de productos: hoja «Categorías» con las de la empresa, listas desplegables
  en «Categoría» y «Destino», códigos como texto.

**Changed**
- El catálogo público, su búsqueda, el detalle, el carrito, la cotización, el pago, las
  campañas y las reseñas dejan fuera lo que es sólo stock interno. Una sola definición
  (`tenancy.company_storefront_products` y `Product.is_sold_online`).
- La fila de ayuda de una plantilla se reconoce aunque diga «OBLIGATORIO» en mayúsculas,
  y la hoja «Categorías» nunca se ofrece como hoja de productos.

**De la revisión independiente, antes de publicar el cambio**
- La pantalla recuerda las columnas que usó para cada forma de archivo. Un archivo visto
  antes de existir «Destino» se importaba con ese recuerdo, sin la columna: las filas
  «Solo stock interno» nacían publicadas. La columna se busca ahora por su cabecera
  siempre que la asignación recibida no la traiga, y la vista previa dice de cuál la tomó.
- El checkout de la app respondía «<nombre> ya no está disponible» para un producto
  interno y «Producto no disponible» para uno inexistente: quien adivinara una dirección
  sabía qué hay en la trastienda. Ahora responde igual en los dos casos.
- Una cabecera parecida («Destino web», «Destino del producto») no se leía y la fila se
  publicaba sin aviso.
- Menores: un formulario que no menciona el destino creaba el producto oculto; la
  categoría elegida para filas sin categoría aceptaba una desactivada y un número
  imposible respondía 500; la vista previa anunciaba esa categoría para productos que ya
  tenían una; un nombre de categoría que empieza por `=` se escribía como fórmula; la
  ficha reenviaba el destino con que se abrió; un fallo al leer las categorías se
  mostraba como «no tienes categorías»; crear un producto o moverlo desde una carga no
  dejaba el destino en el registro de auditoría.

**Migración** `0114_product_is_published_online`: una columna con valor por defecto
(también en la base). Los productos existentes quedan publicados. Desplegado el 2026-10-11 (`3057dd2`).
## 2026-10-08 — MAIL-TEMPLATE-01 (fase 3A): código de verificación

**Added**
- El correo de verificación lleva, además del enlace, un código de 6 dígitos. Pantalla
  para escribirlo al terminar el registro y en `/auth/verify-email`: se puede pegar con
  espacios o guiones, se comprueba solo al completarlo y el móvil lo reconoce como código.
- `POST /api/auth/verify-email/code/` (correo y código).

**Changed**
- Tras registrarse, la pantalla pide el código en vez de mostrar sólo «revisa tu correo».
- Reenviar la verificación: una cuenta recibe como mucho un código por minuto y cinco
  en 24 horas. La respuesta es la misma se haya enviado o no.

El enlace sigue siendo el camino principal y no cambia. Reglas del código: 15 minutos,
5 intentos, uno nuevo anula el anterior; sólo se guarda su HMAC.

**De la revisión de seguridad independiente, antes de publicar el cambio**
- Un código correcto que llegaba a la vez que un «enviar otro» se interbloqueaba y uno
  de los dos respondía 500. Las dos operaciones bloquean ahora en el mismo orden.
- Con el servidor de correo fallando, cada reenvío gastaba la espera y el tope del día y
  mataba el código anterior sin entregar nada: 24 horas sin verificación. Un código cuyo
  correo no salió se retira.
- Las columnas nuevas no tenían valor por defecto en la base: durante un despliegue, o
  tras volver atrás, la versión anterior fallaba al crear tokens.
- El código reactivaba cuentas inactivas por otro motivo. Sólo termina las nunca
  verificadas, y reenviar sólo emite para ellas.
- Verificar por código dejaba vivos los enlaces anteriores de esa cuenta.
- Un byte nulo en el correo respondía 500; un número JSON se aceptaba como código.
- La pantalla decía «el anterior ya no sirve» aunque el servidor no hubiera enviado
  nada, y dejaba pedir otro código mientras comprobaba uno.
- El correo no pedía no compartir el código; un código agotado no dejaba rastro.
- Seis pruebas que no podían fallar, rehechas; pruebas de concurrencia nuevas.

**Migración** `0113_account_token_code`: tres columnas nuevas en `AccountToken`, con
valor por defecto también en la base; no toca filas existentes. Desplegado el 2026-10-11 (`3057dd2`).

**Deuda que la revisión dejó a la vista, anterior a este cambio (REGISTER-RACE):** varios
registros simultáneos del mismo correo crean varias cuentas (no hay restricción única en
el correo), y desde ahí ese correo no puede verificar, reenviar ni recuperar. No se
arregla aquí.

## 2026-10-08 — MAIL-TEMPLATE-01 (fase 2)

**Changed**
- Los avisos que van por correo (cotización disponible, equipo listo para recoger,
  pedido listo para recoger, pedido enviado) salen con la plantilla cuando son de la
  empresa a la que pertenece, con un botón a la página donde está el detalle: la del
  cliente o el panel, según a quién vaya. Al cliente le muestran además en qué paso está.
- **El aviso de una reparación lleva al cliente su enlace de seguimiento**
  (MAIL-TRACKING-LINK, decisión del propietario): ahí se lee y se responde la
  cotización, sin necesidad de cuenta. Sólo al cliente de esa reparación; un enlace
  revocado no se vuelve a crear.
- La prueba del servidor de correo de la consola de integraciones sale con la plantilla
  donde la tienda de la instalación la tiene. Sigue sin llevar ningún enlace de acceso.

No cambia qué eventos envían correo, a quién, ni que cada uno salga una vez. Un aviso
sigue sin llevar precios, diagnóstico ni datos del equipo. Sin migraciones. Desplegado el 2026-10-11 (`3057dd2`).

**De la revisión independiente, antes de publicar el cambio**
- El botón del cliente llevaba a `/repairs` o `/orders` aunque esa persona no tuviera
  cuenta, o el pedido no fuera de la suya: una pantalla de acceso y una lista vacía.
  Ahora el botón sólo sale cuando esa página le va a mostrar lo que el aviso anuncia, y
  el de una reparación lleva a su seguimiento.
- El mensaje de prueba del servidor de correo podía fallar al armarse en vez de salir
  sin plantilla.
- Un aviso de algo sin página conocida mostraba el progreso sin etiqueta ni botón.

## 2026-10-08 — MAIL-TEMPLATE-01 (fase 1)

**Added**
- `store/mail/`: una plantilla HTML para todos los correos de la tienda, un constructor
  de datos por tipo de correo y `mail.send(tipo, destinatario, datos)`, que envía HTML y
  texto plano con los mismos datos.
- Vista previa de cada correo sin enviarlo, sólo en desarrollo: `/api/dev/mail-preview/`.
- `docs/correos.md`.
- Dependencia `chevron==0.14.0`.

**Changed**
- Verificar correo, restablecer contraseña, invitación de personal, compra confirmada y
  aviso interno de pedido salen con la plantilla cuando son de la empresa a la que
  pertenece. Montos como `S/ 1,234.00`, fechas `DD/MM/AAAA`.
- El resto de empresas, y la plataforma cuando la tienda de la instalación es otra,
  conservan el correo de texto que tenían.

**De la revisión independiente, antes de publicar el cambio**
- Un correo de cuenta o una invitación que el servidor no aceptaba se intentaba dos
  veces, con y sin plantilla: dos correos con el mismo enlace si el servidor lo había
  tomado, y el doble de espera si estaba caído. Ahora hay un solo intento.
- Una razón social con `{{` dentro se ejecutaba como plantilla. Entra como texto.
- Un correo de cuenta pedido desde la dirección de otra empresa llevaba la plantilla.
- Los enlaces aceptaban `https://tienda@otro-sitio` y hosts ilegibles.
- El pie de texto salía de los ajustes y el HTML de la plantilla: podían firmar distinto.
- Dos pruebas de neutralidad dependían de una variable del entorno.

Sin migraciones ni variables de entorno nuevas. Desplegado el 2026-10-11 (`3057dd2`).

## 2026-10-07 — STAFF-ONBOARDING-01

**Fixed**
- Una persona invitada podía quedar sin salida: «Crear cuenta» la llevaba a un registro
  que, con la verificación de correo activa, dejaba una cuenta inactiva que no podía
  iniciar sesión, registrarse otra vez ni recuperar su contraseña.
- La invitación ofrecía «Crear cuenta» abriendo la pantalla de inicio de sesión, sin el
  correo de la invitación.
- Con el cupo de lecturas agotado, una invitación válida se mostraba como «no válida».
- Pedir la recuperación, o reenviar la verificación, para un correo con dos cuentas
  respondía 500.
- De la revisión de seguridad, antes de publicar el cambio: un token de invitación
  malformado dejaba una cuenta activa sin verificar (el registro decide ahora antes de
  crear la cuenta y falla cerrado); una cuenta terminada por recuperación podía
  reactivarse más tarde; la vuelta a la invitación se comprobaba sólo por su forma.

**Changed**
- Registrarse con una invitación válida para ese correo crea la cuenta activa.
- La recuperación de contraseña sirve también a una cuenta registrada y nunca
  verificada, y la deja activa; su enlace puede volver a una invitación y su respuesta
  dice con qué usuario se entra.
- La invitación dice qué hace falta (`account_state`) y ofrece sólo eso: crear la
  cuenta, iniciar sesión o establecer la contraseña.
- El formulario de Personal explica que la contraseña la elige el trabajador.

- El ensayo de producción fallaba en `master` desde el aviso de privacidad: su
  comprobación «sin Continuar con Google» buscaba la palabra en toda la página de
  acceso, y el aviso de cookies nombra a Google Analytics. Ahora busca el botón.

Sin migraciones. En `master` con #100 (`36c2fa4`) y **desplegado el 2026-10-08**: el
servidor pasó de `9fd9536` a `36c2fa4`, con copia previa y sin migraciones que aplicar.

## 2026-10-07 — Aviso de privacidad y cookies para medición

**PARCIAL · pendiente de publicación y validación del responsable.** Se prepara `/privacy`,
con identidad y contacto del tenant, datos de navegación y compra, envío al confirmar
el pago, proveedores, conservación técnica y cambio de preferencias. Enlaces desde
el banner y pie; consentimiento v2: las respuestas del aviso anterior no habilitan
medición. No se cambian conversiones, credenciales ni ajustes de producción.

El aviso describe medición, no sustituye la política completa de cuentas, pedidos,
comprobantes y servicio técnico. No se declara cumplimiento legal, ni se acepta en
nombre del titular la declaración de Google. Antes de publicar: validar identidad y
contacto configurados, conservación de Analytics y política para las demás finalidades.

## 2026-10-07 — CHECKPOINT 2: preparación del servidor (PARCIAL)

- Con `GO AWS`, creado Lightsail en São Paulo (4 GB / 2 vCPU / 80 GB,
  US$24/mes) y Static IP adjunta. IPv6 apagado, SSH restringido en AWS;
  puertos web cerrados, sin cambios DNS ni publicación.
- Host con Docker/Compose oficiales, deploy, UFW, swap, hora de Lima y copia
  limpia de `c5f8c93`. Secretos generados sólo en el servidor, permisos 600.
- Compose validado sin expandir valores; preflight bloqueado por destinatario
  de pedidos. Despliegue, MASTER, integraciones y backup/restore pendientes.
- Corregida la continuidad documental: #95 ya está mergeado; dominio y servidor
  ya existen. Sin cambios de código, migraciones ni frontend; #80/#85 intactos.

## 2026-10-07 — FRESH-PRODUCTION-DATA-01

**Added**
- `manage.py bootstrap_pilot_store`: en una base de producción nueva retira los tres
  productos de ejemplo que deja la migración `0002` (y su stock), sólo si están intactos,
  sin referencias y la base no se ha usado; si no, se niega y no cambia nada. Deja a la
  tienda piloto con sus cinco categorías aprobadas. Sin `--apply` sólo informa. Se niega
  también si quedan uno o dos de los tres productos, si `DEBUG` está activo y si tendría
  que escribir en una base que ya se usa.
- El ensayo mide una base recién migrada («PRODUCTION FRESH DATABASE CHECK», paso 3b) y
  comprueba el primer administrador: un usuario, MASTER, sin membresía.

**Changed**
- El ensayo crea su propio producto, con su movimiento de stock inicial: la tienda ya no
  empieza con uno de ejemplo.
- `docs/despliegue-produccion.md` §4 y §5: arranque desde una base vacía, primer
  administrador con `createsuperuser` y orden de un primer arranque.

Sin migraciones ni cambios de modelo, API o frontend.

## 2026-10-07 — CHECKPOINT 1B revalidado

- #93 mergeado con CI backend verde en su HEAD exacto; test de error real y ausencia
  de secretos, sin tocar código productivo.
- Revalidado master `a1d2a29`: frontend 933, backend relevante 445 (2 sandbox sin
  credenciales), tipos/lint/build, imágenes, compose y preflight de ensayo correctos.
- Ensayo completo 139 comprobaciones, navegador, backup y dos restores: OK.
- READY FOR CHECKPOINT 2, sólo tras aprobación para Lightsail; ningún recurso AWS.

## 2026-10-07 — FIX-MEAS-LOG-TEST-01

- La prueba de logs de conversiones deja de depender de un INFO incidental de correo.
- Provoca errores inesperados en la frontera HTTP simulada y verifica el logging real
  de `store.measurement`: sin tokens, secretos de API, identificadores ni PII; sin
  traceback, sin deshacer el pago y con reintento pendiente.
- Sólo test backend; sin cambios productivos ni migraciones. RED → GREEN en PostgreSQL.

## 2026-10-07 — Cierre de ANALYTICS-MARKETING-INTEGRATIONS-01

- La fase está en `master`: PR #91, merge `021ad13`. Sin despliegue.
- **Decidido por el propietario** (DEC-MEAS-08): CSP-01 es condición para activar un
  proveedor en producción y no se implanta con una lista especulativa; la IP y el
  navegador se envían a Meta y TikTok sólo bajo consentimiento de marketing (MEAS-IP-UA,
  aprobado); la coincidencia avanzada automática sigue desactivada; los dos ciclos de
  imports de la fase se corrigen en la microfase INT-IMPORT-CYCLE-01.
- Pendiente nuevo: MEAS-PRIVACY-NOTICE, decir en la política de privacidad y cookies lo
  que se envía a Meta y TikTok, antes de producción.
- `docs/CODEBASE_MAP.md` incorpora la consola de integraciones (#90) y la medición (#91).

## 2026-10-06 — ANALYTICS-MARKETING-INTEGRATIONS-01

**Added**
- **Google Analytics 4, Meta y TikTok** en Panel › Configuración › Integraciones ›
  Analítica y marketing, sobre la consola de #90: identificadores públicos, claves
  cifradas, sin direcciones configurables.
- **Aviso de cookies** con tres respuestas (aceptar todas, rechazar opcionales,
  configurar) y «Preferencias de cookies» en el pie.
- Servicio de analítica de la tienda y tres adaptadores; eventos de catálogo, carrito,
  checkout, registro, inicio de sesión y contacto.
- **La compra como conversión única**: una fila por proveedor escrita con el pago, enviada
  desde el servidor (Measurement Protocol, Conversions API, Events API) con reintentos.
  `manage.py send_pending_conversions`; línea nueva en `deploy/crontab.example`.
- `GET /api/measurement/config/`: lo que la tienda puede usar para medir, sin secretos.
- `ops_status` informa de las conversiones.
- [docs/analytics-marketing.md](docs/analytics-marketing.md).

**Changed**
- El icono de la pestaña es el isotipo oficial (antes: el triángulo por defecto del
  framework y un círculo de prototipo).
- La referencia del pago ya no viaja en la dirección de la página de éxito.
- Desde «Mis reparaciones», el enlace de seguimiento abre un documento nuevo.

**Fixed**
- Una ficha de producto podía contarse dos veces si su efecto se ejecutaba dos veces.
- De la revisión de seguridad independiente (1 P1, 6 P2): un script de medición ya cargado
  seguía presente al navegar dentro de la tienda a una dirección privada (ahora esa
  navegación abre un documento nuevo); los píxeles de marketing estaban en las páginas con
  formulario; el primer envío a los proveedores podía retrasar o cancelar el correo de
  confirmación; los identificadores del navegador se guardaban sin que nadie fuera a
  leerlos; la página de estado daba el evento de compra indefinidamente.

## 2026-10-06 — INTEGRATIONS-CONSOLE-01

**Added**
- **Panel › Configuración › Integraciones**, sólo para el MASTER: correo SMTP, Izipay (sus
  dos productos), WhatsApp Business por empresa, ID de cliente de Google y SUNAT se
  configuran, se prueban y se activan sin tocar el servidor ni reiniciar.
- Almacén de secretos (`store.integrations.secret_store`): Fernet con la clave raíz
  `APP_CONFIG_ENCRYPTION_KEY`; `manage.py reseal_integration_secrets` para rotarla.
- Registro de proveedores y adaptadores (`store.integrations`); modelo `IntegrationConfig`
  (migración `0111`); API `/api/admin/integrations/…`.
- `ops_status` y `healthcheck.sh` informan de las integraciones y dan la alarma si la
  tienda no puede enviar correo o cobrar, o si lo guardado no se puede leer.
- El ensayo recorre la consola en la pila de producción con un segundo servidor de correo.
- [docs/integraciones-y-secretos.md](docs/integraciones-y-secretos.md).

**Changed**
- El checkout, el correo, WhatsApp, Google y SUNAT leen su configuración en cada uso:
  la de la consola si hay una activa; si no, las variables de entorno, que quedan como
  respaldo. Una integración apagada en la consola no recurre al entorno.
- El backend arranca en producción sin correo configurado (se configura en la consola).
- `deploy/.env.production.example`: `APP_CONFIG_ENCRYPTION_KEY` es obligatoria; el correo,
  la pasarela y `WHATSAPP_PROVIDER` vienen sin rellenar, para la consola.
- `deploy/preflight.py`: exige la clave raíz; un archivo sin correo ni pasarela es
  «suficiente para arrancar», y los dos siguen figurando como datos que debe el propietario.

**Fixed**
- La prueba de conexión de la pasarela distinguía «no responde» de «rechaza las claves»
  por el texto del error; ahora por su tipo.
- Con `WHATSAPP_PROVIDER=disabled` de serie, WhatsApp no se podía activar desde la consola.
- Una configuración guardada que el servidor no puede leer rompía la petición que quería
  enviar un correo.
- De la revisión independiente (0 P1, 4 P2, 7 P3): una prueba podía dejar marcado como
  probado lo que se guardó mientras corría; un primer borrador con la prueba fallida
  tumbaba `ops_status`; las claves de producción de la pasarela salían como «Correcto»
  sin que nada las comprobara (ahora «Coherente, sin verificar»); apagar o cambiar la
  pasarela con cobros abiertos no avisaba (ahora pide `INTERRUMPIR`); se guardaban en
  claro los cuatro últimos caracteres de cada secreto.

## 2026-10-05 — EXTERNAL-PRODUCTION-CONFIG-01

**Added**
- `deploy/preflight.py`: dice qué falta del propietario (`BLOCKED/OWNER-DATA`), qué es
  opcional y qué se contradice en `deploy/.env.production`, sin imprimir ningún valor.
  Con `--smtp` entra al servidor de correo; con `--smtp-send-to` entrega un mensaje de
  prueba; con `--dns` pregunta a qué dirección apunta el dominio.
- `EMAIL_TIMEOUT` (10 s por omisión) y `EMAIL_USE_SSL` (TLS desde el primer byte, puerto 465).
- El ensayo envía el correo por SMTP de verdad, a un servidor de correo propio
  (`deploy/rehearsal_smtp_sink.py`): registro con verificación, recuperación de
  contraseña, servidor de correo caído y contraseña rechazada.
- El ensayo restaura la copia en un «servidor nuevo»: otro proyecto de Docker, volúmenes
  vacíos, el mismo archivo de variables.

**Changed**
- El ensayo ya no usa el correo de consola: comprueba que la tienda envía por SMTP y que
  ningún enlace de un solo uso queda en el registro.

**Fixed**
- MAIL-TIMEOUT: sin tiempo de espera, un servidor de correo que dejara de responder
  retenía la petición de cada registro o recuperación de contraseña indefinidamente.
- MAIL-SSL: no se podía configurar un proveedor que sólo ofrece el puerto 465.
- De la revisión de la rama: `preflight.py` podía imprimir un valor del archivo y lo leía
  distinto de como lo leen Compose y Django.

## 2026-10-05 — PRODUCTION-READINESS-01

**Added**
- Tope de tamaño para el cuerpo de toda petición, por ruta: `store/request_limits.py`
  (middleware) y los mismos números en `deploy/Caddyfile`.
- Tiempos de espera en Caddy y lectura previa de los cuerpos pequeños.
- Registro de acceso sin lo que una dirección puede llevar (`backend/log_redaction.py`,
  `backend/gunicorn_logging.py`) y el mismo filtro en el registro de la aplicación.
- `python manage.py ops_status` (sólo lectura): migraciones sin aplicar, notificaciones
  de pago rechazadas, pagos esperando y avisos de WhatsApp fallidos o atrasados.
- `deploy/healthcheck.sh` y `deploy/crontab.example`.
- `backups/LAST_OK`: la hora de la última copia completa.
- Rotación de los registros de cada contenedor (5 archivos de 10 MB).
- Ficha de cliente › «Desvincular cuenta».
- `deploy/rehearsal_flows.py`: el ensayo recorre límites, integridad de la notificación
  de pago, un equipo con serie de la recepción a la venta, documentos, seguimiento,
  WhatsApp y Google apagados, y lo que guardan los registros.

**Changed**
- Producción no arranca sin `EMAIL_BACKEND`.
- gunicorn arranca sin socket de control.
- `/seguimiento/<código>` responde `Referrer-Policy: no-referrer` en su cabecera.
- La comprobación CSRF de la API lee el token sólo de la cabecera `X-CSRFToken`; ya no lo
  acepta como campo de formulario (ninguna pantalla lo enviaba así).
- El ensayo comprueba la portada V3 (ya no pide una variante de hero), la tienda a 390 y
  1440 px sin imágenes rotas ni errores de script, y las pantallas nuevas del panel.
- `.gitignore` y los `.dockerignore`: variantes de `.env`, claves, volcados y la
  configuración real del agente de impresión.

**Fixed**
- DOC-TIMEZONE: la nota de venta, su ticket, la salida térmica y el comprobante de pedido
  imprimían la hora en UTC (una venta de las 21:30 salía fechada al día siguiente).
- BACKUP-FILES-PARTIAL: un archivo de imágenes y evidencias cortado quedaba como copia.
- RESTORE-LATE-CHECK: la restauración miraba el archivo de imágenes después de haber
  reemplazado la base de datos.
- GUNICORN-CONTROL-SOCKET: un `[ERROR]` en cada arranque del backend.
- SLOW-BODY: nueve peticiones a medio enviar, sin sesión, dejaban la API sin responder.
- BODY-LIMIT-502: una petición demasiado grande recibía a veces 502 en vez de 413.
- CSRF-BODY-READ: una cuenta sin permiso podía hacer que el servidor recibiera y guardara
  una subida completa antes de negársela.
- REHEARSAL-HERO-V3: el ensayo fallaba en `master` por una comprobación de la portada
  anterior.

## 2026-10-05 — PAYMENTS-EQUIPMENT-DOCUMENTS

**Added**
- Adaptador de pagos «Mi Cuenta Web» (API REST V4 de Izipay): creación del pago,
  formulario Krypton en el checkout y notificación firmada en
  `/api/payments/micuentaweb/notification/`. Variables `MICUENTAWEB_*`.
- `PAYMENT_PROVIDER` elige el único producto de Izipay de la instalación (`izipay` o
  `micuentaweb`).
- Inventario › Equipos › «+ Registrar equipo»: formulario propio con «Guardar y añadir
  otro» y activación del seguimiento por serie.
- Inventario › Equipos › «Cargar desde Excel»: plantilla «Equipos serializados.xlsx»,
  previsualización y registro (migración `0110`).
- Plantilla de productos con hojas «Instrucciones» y «Ejemplo»; ayuda «¿Cómo preparo
  las imágenes?» en la pantalla de importación.
- Trazado común de documentos (`document_style`, `document_layout`): logotipo, caja de
  documento, tabla con código y unidad, serie e IMEI por línea, importe en letras,
  «Página X de Y».
- Guía `docs/pagos-equipos-documentos.md`.

**Changed**
- La nota de venta A4, su ticket de 80 mm, la salida térmica, el comprobante de pedido y
  el ticket de cotización usan el mismo diseño y llevan sucursal y tipo de pago.
- La nota de venta guarda el logotipo con el que se emitió.
- Un error al registrar un equipo nombra el campo que está mal.
- El archivo de stock que trae un producto con serie indica la plantilla de equipos.

**Fixed**
- IZIPAY-SIG-ASCII, DOC-DELIVERY-CITY, DOC-MARKUP, PANEL-OPTION-AMBIGUA (ver
  `02_ESTADO_ACTUAL.md`).
- De la revisión independiente: las notificaciones de pago aceptaban un cuerpo sin tope
  (WEBHOOK-BODY); un juego de caracteres inventado o un sustituto UTF-16 suelto daban
  500; una carga de equipos se leía sin alcanzar todas sus sucursales; un costo «NaN»
  rompía la previsualización; la lista de productos del formulario sumaba el stock de
  toda la empresa.

**Blocked**
- Prueba real de cualquiera de los dos productos de Izipay: faltan las claves de TEST y
  saber cuál tiene contratado el propietario.

## 2026-10-05 — SERVICE-TRACKING

**Added**
- Identificación de equipos: serie e IMEI según el tipo, dígito de control, segundo
  IMEI, motivo cuando no se puede leer, búsqueda «ya estuvo aquí».
- Enlace de seguimiento por orden (`/seguimiento/<código>`) y «Mis reparaciones»
  (`/repairs`); el cliente aprueba o rechaza la cotización desde el enlace.
- Decisión de cotización anotada por el personal (capacidad
  `service.quotes.record_decision`), reapertura de una cotización aprobada y ticket de
  80 mm de la cotización aprobada.
- Avisos por WhatsApp por la API oficial: proveedor intercambiable, configuración por
  empresa, consentimiento, plantillas, bandeja de salida con reintentos
  (`send_pending_notifications`), webhook firmado, estados entregado/leído, pantalla
  Administración › Mensajería, `configure_whatsapp`.
- Inventario › Equipos: productos con número de serie como parte del stock; KPI
  «Equipos disponibles».
- Productos › Categorías: activa, en la portada y orden, por tienda.
- «Continuar con Google», verificado en el servidor.
- Guía `docs/seguimiento-whatsapp-equipos.md`.

**Changed**
- La orden de servicio emite sus avisos desde los pasos reales, y avisa también al
  recibir el equipo y al empezar la reparación.
- La lista pública de categorías sale en el orden de la tienda y sin las retiradas;
  la portada ilustra sólo las marcadas.
- El carrusel de productos se arrastra con ratón, se asienta sin saltos, no trabaja
  fuera de pantalla y no retiene la rueda vertical.
- El stock de un producto con serie no se mueve por cantidad en ningún camino.
- `PyJWT` se declara en `requirements.txt` (ya se instalaba como dependencia).

**Fixed**
- NOTIFY-REAL-PATHS, TRACKING-REVOKE, TRACKING-BORN, TRACKING-SPELLING.
- CAROUSEL-JUMP: «Inicio»/«Fin» tras una flecha dejaban la fila entre tarjetas; el salto
  se reafirma hasta que la fila se queda donde se pidió. CAROUSEL-RESUME: reanudar
  enseguida de pausar ya no la inmoviliza.
- READ-ONLY-GET: el estado del enlace y el ticket son lecturas puras; la migración
  `0109` da su enlace a las órdenes anteriores.
- De la revisión: el enlace se entregaba a quien sólo podía abrir la orden; tener un
  enlace bastaba para quedarse con un cliente entero; un carácter no ASCII en el
  webhook daba 500; el historial de un equipo nombraba órdenes de otra sucursal; un
  movimiento por cantidad podía cruzarse con el cambio a «con serie»; una petición sin
  respuesta a WhatsApp se reenviaba sola.

**Security**
- Aislamiento por empresa y por sucursal probado en equipos, enlaces, cotizaciones,
  avisos, webhook, unidades con serie y categorías.
- El enlace de seguimiento no es enumerable, tiene una sola escritura y se revela al
  personal sólo con capacidad y con registro.
- Ninguna credencial de WhatsApp en la base de datos, en la API ni en los registros.
- Google: sólo RS256, audiencia, emisor, caducidad, correo verificado, intento ligado
  al navegador y de un solo uso; ningún enlace automático por correo.

## 2026-10-04 — MEDIA-EVIDENCE

**Added**
- Galería de producto subida desde el panel: varias imágenes, principal, orden, texto
  alternativo; `images` en el producto público; miniatura en la lista del panel.
- Carga masiva de productos con imágenes: columnas «Imagen principal» e «Imágenes»,
  archivos sueltos o ZIP, resumen de coincidencias en la previsualización.
- Evidencias de servicio: nota por foto, etapas de repuestos, listo para entrega y
  garantía/reingreso, conteo por etapa; varias fotos a la vez, cámara del teléfono, visor
  y antes/después.
- Guía `docs/imagenes-y-evidencias.md`.

**Changed**
- `Product.image_url` pasa a `CharField` validado y es la dirección de la principal.
- La plantilla de productos lleva las dos columnas de imagen y se reconoce al subirla.
- El cliente lee la nota de la evidencia que se le comparte.
- Límites propios para evidencias (lectura 600/min, escritura 120/min) y para cargas
  masivas (30/min).

**Fixed**
- IMPORT-ERRORS-404, AUTH-REGISTER-CSRF, DEV-PROXY-UPLOAD, EVIDENCE-THROTTLE.
- Guardar el texto alternativo se comía el clic siguiente.
- De la revisión: tope de 100 archivos de Django por debajo del nuestro; un flujo
  comprimido dañado daba 500; guardar el producto podía pisar la imagen de la galería; una
  imagen quitada por otra persona daba 500; archivos huérfanos tras descartar una
  previsualización; consultas por línea en carrito y pedidos; etapa de una foto en cola;
  reemplazo de una imagen con el mismo nombre; zona de soltar deshabilitada.

**Security**
- Aislamiento por empresa probado en galería, trabajos de importación, imágenes en
  espera y evidencias; por sucursal en evidencias.
- ZIP sin extraer: rutas que salen, enlaces simbólicos, cifrado, índice desproporcionado,
  tamaño expandido y entradas que mienten sobre su tamaño.
- Una imagen subida no se coloca escribiendo su dirección, ni en el panel ni en el Excel.

**Database**
- `0100_product_images`: `ProductImage`; `Product.image_url` a `CharField(500)`.
- `0101_evidence_caption_and_stages`: `RepairEvidence.caption`; etapas nuevas.

**Tests**
- Backend 4965 (4 omitidas); Jest 659/659; Playwright 179/179.
- Nuevos: `test_product_images.py`, `test_import_media.py`, `test_evidence_context.py`,
  `product-gallery`, `product-import-media`, `evidence-workflow`, `register-csrf`,
  `api-proxy-expect` (Jest), `e2e/media.spec.ts`.

**Decisions** DEC-MEDIA-01, DEC-IMPORT-MEDIA-01, DEC-EVIDENCE-01.

**Pending** IMPORT-BODY-LIMIT, EVIDENCE-CUSTOMER-WEB, TEST-ORDER-C15; repetir el ensayo de
producción.

## 2026-10-04 — Frontend V3 y cierre

- La V3 es el único diseño de la tienda, las páginas de cuenta y el panel (#82). El
  frontend anterior queda en la etiqueta `frontend-anterior-2026-10-04`.
- Un solo hero, que sigue al tema; se retira la opción «Estilo del hero» del panel.
- CART-CSRF-01: el carrito de un cliente con sesión iniciada vuelve a aceptar cambios.
- Integrados #81 (PAYMENT-FISCAL-PRINT-01), #67 (`reportlab` 5, validado a la vista),
  #64 (`actions/setup-python` 7) y #59 (infraestructura de producción).
- Backend 4865 pruebas; Jest 609/609; Playwright 176/176, 0 omitidas.
- Abierta: #80 (TypeScript 6, DEP-TS6).

## 2026-10-04 — PAYMENT-FISCAL-PRINT-01

- Izipay falso para pruebas (token y notificaciones) y corrección de una repetición
  contradictoria que reescribía un pago autorizado. Sandbox real: BLOCKED/CREDENTIALS.
- Comprobante impreso: etiqueta del documento del adquirente por su tipo, leyenda, unidad
  de medida, precio unitario, importe en letras y forma de pago (Anexos I y II, RS 114-2019).
- Logotipo de la tienda en sus comprobantes, congelado con cada uno y sin sombra.
- Impresión en tienda: cola por sucursal, agente local para térmicas de 80 mm en red,
  ticket automático tras la confirmación de la venta e idempotencia de extremo a extremo.
- Panel: Administración › Impresoras y Configuración › Comprobantes.
- Migraciones `0098` y `0099`.

## 2026-10-04 — Infraestructura de producción: ensayo final

- `deploy/rehearsal.sh`: ensayo completo y repetible. Última pasada: `ENSAYO: OK` (83 + 26).
- Imágenes de la tienda públicas y evidencias privadas en el mismo volumen, sin rutas de archivo.
- Persistencia tras reinicio, reconstrucción y restauración de copia.
- PostgreSQL 16 en producción; limpieza diaria de imágenes sin uso; Dependabot para imágenes base.
## 2026-10-04 — Playwright completo y aislamiento de pruebas

- Tres pruebas E2E dejan de depender de otro servidor, de un detalle de Playwright y del orden.
- Playwright 171/171, 0 omitidas.
- Dependabot: #63 y #66 mergeados; #64 pendiente del propietario; #67 (`reportlab` 5) abierta.

## 2026-10-04 — Limpieza de imágenes de la tienda

- Una imagen reemplazada o nunca colocada se borra cuando nadie la usa; nunca una en uso.
- Comando `cleanup_storefront_images` (con `--dry-run`).
- PNG con transparencia por color clave; imágenes de empresas desactivadas dejan de servirse.
- Backend: 4744 pruebas en PostgreSQL, 0 fallos.

## 2026-10-04 — Cierre previo al despliegue

- Menú del panel: una entrada por pantalla, un identificador por módulo.
- `Permissions-Policy` en todas las páginas.
- AUDIT-01…06, CSP-01, LINT-EFFECT-01 e INTERNAL-UI-KIT clasificados como propuesta; la rama
  `uxui/phase-03-internal-ui`, obsoleta.

## 2026-10-04 — Cabecera y pie V4

- Categorías de la cabecera accesibles con teclado y lector de pantalla.
- Carrito móvil con nombre accesible; Escape cierra el menú; objetivos táctiles de 44 px.
- Pie: una sola marca, banda de cierre V4, navegaciones con nombre.
- Lint: de 25 a 23 avisos. Next 16.3.8, React 19.3.0, Playwright 1.63.0.

## 2026-10-04 — Profundidad de los recortes (revisión de #60)

- La sombra de un recorte se ve sobre superficies oscuras (hero oscuro, promoción, tema
  oscuro): dos variables de CSS, una sola regla.
- Sin azulejo detrás de las imágenes de servicio y ubicación.
- `alt` correcto en la imagen de la portada; nombre accesible del campo de subida (WCAG 2.5.3).

## 2026-10-04 — Actualización de dependencias (CI-03)

- Dependabot semanal para `pip`, `npm` y GitHub Actions, sin merge automático.

## 2026-10-04 — Sistema de agentes

- Se incorpora política persistente de agentes y eficiencia de contexto.

## 2026-10-03 — Portada V4 · Imágenes subidas desde el panel

- La tienda sube sus imágenes desde «Escaparate»: hero, campaña, categorías,
  servicio técnico y ubicación. PNG/WebP conservan transparencia y las imágenes
  gestionadas por el panel reciben una sombra suave de profundidad.
- El hero tiene estilo oscuro o claro, elegido por la tienda (`9c39716`).
- Portada V4: tarjetas de categoría con imagen, franja de marca, servicios de la
  tienda y «Cerca de ti» (`9c39716`).
- Migraciones `0096_storefront_images` (tubería/hero/categorías) y
  `0097_storefront_section_images` (servicio/ubicación).
- Corregido: la importación de productos y stock respondía 415 (`b5de287`).
- `backend/private-media/` pasa a `.gitignore` (`3fa9b42`).
- Frontend 563 pruebas, typecheck, lint 0/25; Playwright 170 de 170, sin fallos, omitidas ni reintentos, 10,5 min.

## 2026-10-02 — F-TENANT-01

- Seguridad multiempresa: un administrador de empresa ya no puede vincular una
  cuenta global arbitraria por id mediante `POST /api/admin/memberships/`.
- El alta directa queda reservada a `User.is_superuser` / administrador de
  plataforma para bootstrap y migración.
- El onboarding normal de personal usa el flujo existente de
  `StaffInvitation` + aceptación.
- GET/PATCH de membresías mantienen su alcance tenant/branch actual.
- Sin migraciones.
- Cobertura nueva: `backend/store/test_membership_consent.py`.
## 2026-10-03 — DEPLOY-PREP · Infraestructura de producción

- Imágenes de producción de backend y frontend, `docker-compose.prod.yml`, Caddy
  con HTTPS automático, ejemplo de variables y guiones de copia y restauración.
- Guía completa en `docs/despliegue-produccion.md`, con la cadena de proxy, el
  proceso único de Django, el almacenamiento y la limpieza diaria de sesiones.
- Ensayo de 31 comprobaciones sobre el master actual: todas pasan.
- Sin cambios en el código de la aplicación ni migraciones. Nada desplegado.

## 2026-10-02 — FE-AUTH-06 · Enlace de salto

- El proxy `/api` devuelve al navegador las redirecciones hacia otro origen y sólo
  sigue las del propio backend bajo `/api/` (`085aa2e`).
- «Saltar al contenido» vuelve a ser el primer tabulador en la tienda y en el
  panel (`cf72ee5`).
- Frontend 538 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
  169/169.
- PR #55 (endurecimiento del backend) y PR #56 (AUDIT-07, DEP-05) ya están en
  master; su CI de backend pasó con 4682 y 4686 pruebas.

## 2026-10-02 — AUDIT-07 · DEP-05

- Los cambios de producto y la creación de categorías quedan en la auditoría de su
  empresa (`06cd798`).
- Cinco dependencias del backend al último parche de su línea (`65d34ad`).
- Sin migraciones.

## 2026-10-02 — Endurecimiento del backend

- Límite de 30 por minuto y dirección al renovar la sesión, web y app
  (SEC-SET-04-A, `e066183`).
- Registro de cada intento de inicio de sesión, sin la contraseña
  (AUTH-LOGGING-01, `7d5efc8`).
- Configuración que falla cerrada: `SameSite`, sólo JSON en producción, URL
  públicas obligatorias, registro a stderr (SEC-SET-03/06/09/10, `e2dff73`).
- La importación de Excel aplica su límite antes de leer (SEC-SET-05, `e2dff73`).
- `.env.example` describe las 27 variables que faltaban (ENV-04, `a6beda6`).
- La edición de líneas bloquea la transferencia; `page_size` negativo ya no da 500
  (INV-LEGACY-V1-F2/F3, `1f965f7`).
- El admin de Django no se registra en producción (SEC-SET-02, `79d1077`).
- Sin migraciones.
- PR #49 (CI de backend) y PR #54 (endurecimiento del frontend) ya están en master.

## 2026-10-02 — Backend PostgreSQL CI

- Añadido workflow `.github/workflows/backend-postgres-validation.yml`.
- Ejecuta Django con Python 3.12 y PostgreSQL 16 en pull requests que toquen
  `backend/**` o el propio workflow.
- Gates: `manage.py check`, migraciones sin cambios pendientes y suite backend
  completa en un solo proceso.
- Sin cambios funcionales ni migraciones.
- La primera ejecución completa encontró dos defectos reales: `qrcode` faltaba en
  `requirements.txt` (los PDF fiscales fallaban en una instalación limpia) y una
  prueba de orden por nombre dependía de la colación de la base. Corregidos.

## 2026-10-02 — FE-AUTH-02 · FE-AUTH-04 · FE-AUTH-07 · Endurecimiento del frontend

- La clave del carrito anónimo sale de una fuente segura (`5adcd28`).
- `fetchWithAuth` sólo envía la sesión a la API propia (`40f9769`).
- Cabeceras de seguridad en todas las rutas; `no-referrer` en las páginas con
  token en la URL (`113a8dd`).
- Sin cambios de backend, migraciones ni API.
- Frontend 527 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
  164/164.
- PR #53 (DRIFT-02) ya está integrado en master por merge `3f70ca0`.

## 2026-10-02 — DRIFT-02 · Sucursal en el ajuste de inventario

- Con varias sucursales al alcance, el ajuste de inventario pregunta en cuál se
  aplica y la envía; con una sola no cambia nada (`068bee1`).
- Sin cambios de backend, migraciones ni API: el servidor ya aceptaba `branch`.
- Cobertura nueva: Jest `inventory-adjust-branch.test.tsx`.
- Frontend 511 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
  164/164.
- PR #52 (RBAC-F3, RBAC-F4) ya está integrado en master por merge `a6d725b`.

## 2026-10-02 — RBAC-F3 · RBAC-F4 · El panel no ofrece lo que el servidor niega

- Personal sólo ofrece invitar, desactivar acceso y reenviar o revocar invitaciones
  a quien tiene `memberships.manage` (`58d17de`).
- El menú del panel usa la misma regla que las páginas: con empresa mandan las
  capacidades; Auditoría declara `memberships.view` (`847d3bf`).
- Eliminado `BranchAccessPanel.tsx`, sin uso (`4f5d736`).
- RBAC-F6, RBAC-F7 y RBAC-F11 ya estaban corregidos en `master`; RBAC-F5 era el
  mismo defecto que RBAC-F3.
- Sin cambios de backend, migraciones ni API.
- Frontend 506 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
  164/164.
- PR #51 (botón del menú móvil) ya está integrado en master por merge `64b4d5e`.

## 2026-10-02 — ADMIN-MENU-ARIA · Botón del menú móvil del panel

- El botón que abre la navegación del panel en un teléfono anuncia que abre un
  diálogo y si está abierto (`aria-haspopup`, `aria-expanded`, `aria-controls`)
  (`e2ce0e2`).
- Sin cambios de backend, migraciones, auth, RBAC ni API.
- Cobertura nueva: Jest `admin-menu-trigger-a11y.test.tsx`.
- Frontend 494 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
  164/164.
- PR #50 (FE-AUTH-05) ya está integrado en master por merge `2d9cc97`.

## 2026-10-02 — FE-AUTH-05 · Tope al cuerpo en el proxy `/api`

- El proxy de Next ya no guarda en memoria un cuerpo sin límite: lee a trozos
  hasta 32 MiB (`API_PROXY_MAX_BODY_BYTES`) y responde 413 si se supera, sin llamar
  al backend (`4fad36b`).
- Sin cambios de backend, migraciones, auth, RBAC ni API.
- Cobertura nueva: Jest `api-proxy-body-limit.test.ts`.
- Frontend 491 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
  164/164.
- Barrido móvil del panel sobre `master` `1815ac1`: 37 rutas, sin desbordes.

## 2026-10-02 — ADMIN-INVENTORY-MOBILE-OVERFLOW

- Corregido el desbordamiento móvil de `/admin/inventory`: los paneles y su cuerpo
  ahora pueden encogerse dentro del grid y las tablas de 640 px permanecen dentro
  de su `overflow-x-auto` local.
- Sin cambios de backend, migraciones, auth, RBAC, tenant scope ni API.
- Cobertura nueva: Jest `inventory-mobile-layout.test.tsx` y Playwright
  `admin-inventory-mobile.spec.ts` para 320/360/375/390/414 px.
- PR #47 (HERO-MOBILE-CLIP) ya está integrado en master por merge `03581ea`.

## 2026-10-02 — HERO-MOBILE-CLIP · El texto de la tienda cabe en un teléfono

Rama `fix/hero-mobile-clip`, desde `master` `c47c538`. El titular y el párrafo del
hero ya no se cortan en pantallas de hasta 414 px (`ff564e9`); lo mismo para el
titular del catálogo y «Productos relacionados» de la ficha (`e082b26`). De 640 px
en adelante todo sale idéntico a `master`. Dos pruebas de navegador nuevas miden el
texto contra la pantalla, no sólo el ancho de la página (`ff564e9`, `e082b26`,
`42ef631`). Sin backend, sin migraciones, sin cambios en el panel. Frontend 483
pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright 163/163.

Revisión del diseño V3 pendiente, sin código: el perrito es el isotipo de cada
tienda y ya está; las imágenes del trabajo paralelo siguen fuera por falta de
licencia (STOREFRONT-IMAGES-LICENSE); INTERNAL-UI-V3 sigue pendiente porque sólo
toca piezas compartidas del panel; TENANT-TYPOGRAPHY y STOREFRONT-PILLARS-CMS
siguen como propuesta. Deuda nueva: ADMIN-INVENTORY-MOBILE-OVERFLOW.

## 2026-10-01 — STOREFRONT-V3 · Tienda pública sobre el master auditado

Rama `reconcile/storefront-v3-after-ux`. Cabecera, pie y portada leen las
categorías del catálogo real y el pie filtra con `?category=` (`a57c72e`). Carrusel
de productos, entradas con movimiento reducido respetado y línea del carrito
enlazada a su ficha (`9ba1a70`). Portada sobre el CMS de la tienda, con campaña
`home_hero` opcional y la losa oscura del hero intacta (`11f69f0`). Páginas
`/about` y `/contact` con datos de la tienda (`5380ca6`). Pruebas de navegador de
la experiencia pública (`7f49168`). Sin backend ni migraciones; ningún archivo del
panel interno cambia (su contenido queda envuelto en `internal-surface`).
Frontend 483 pruebas, typecheck, lint 0/25 y build OK (52 páginas); Playwright
143/143.

## 2026-10-01 — UX-RECON-SVC-01 · Interfaz reconciliada con servicio y caja

Rama `reconcile/uxui-after-svc`: la capa UX/UI del PR #43 (`9c1486b`) sobre el
`master` que ya incluye SVC-FUNC-01 (`d98d70c`), en el merge `ee3a8d3`. La raíz del
servicio sigue redirigiendo a Órdenes, las seis colas conservan su ruta y adoptan el
diseño de #43 en `ServiceQueue`, y la caja mantiene «Productos / Servicio técnico».
Asignación y cobro quedan como en `master`. Sin backend ni migraciones. Frontend 437
pruebas, typecheck, lint 0/26 y build OK (50 páginas); Playwright 121/121.

## 2026-10-01 — SVC-FUNC-01 · Servicio técnico e integración con la caja

Rama `feature/service-pos-functional-integration`. Cada módulo del
servicio técnico tiene su ruta y su cola (`937cf82`). Nueva capacidad
`service.orders.assign`: asignar técnico ya no exige `service.orders.manage`, y el
técnico debe poder ver órdenes y alcanzar la sucursal (`1928b05`). Nueva capacidad
`service.payments.collect`: el técnico registra pagos y no puede reversarlos
(`d62fa30`). La caja recibe equipos para servicio y asigna al técnico en la misma
operación, sin crear venta, stock, comprobante ni comisión (`6caa88c`). Prueba de
navegador del flujo caja → técnico → cobro y reparación de prueba sembrada por
`seed_demo_users --e2e-fixtures` (`1d35b7d`). Dejar una orden sin técnico exige
`service.orders.manage`; con `service.orders.assign` sólo se asigna y se reasigna
(`4796db0`). Nombrar a un técnico exige en todos los caminos
`service.orders.manage`, o `service.orders.assign` con `service.orders.view`
(`9b59a31`). Migraciones `0094` y `0095` (sólo roles estándar sin modificar).
Backend 4643 pruebas, 0 fallos, en PostgreSQL; frontend 428 pruebas, typecheck,
lint 0/33 y build OK (50 páginas); Playwright 121 de 121, sin fallos, omitidas ni reintentos, 9,0 min.
## 2026-10-01 — Integración en master y reconciliación UX/UI

ERP + F1/F2 integrados en `master` por el PR #42 (`ef9890f`). Reconciliación de la rama
UX/UI (#39) en `reconcile/uxui-after-f2` (`1fea6b9`): diseño del control interno,
carrito, catálogo y detalle adoptado; portada, cabecera, pie, servicios e inicio de
sesión se quedan como estaban en `master`. Frontend 411 pruebas OK, typecheck, lint
0/26, build OK y Playwright 118/118. Sin backend ni migraciones.

## 2026-09-30 — F2 completada

Cierre de la fase «dónde» de la auditoría (`c191a84`): E2E-02 (`9c3445f`,
trabajador desechable para las pruebas de personal, `seed_demo_users
--e2e-fixtures`) y E2E-01 (`c191a84`, la prueba fiscal afirma «Preparar factura» y
«Enviar a SUNAT» como dos pasos). Backend 4569 pruebas, 0 fallos, en PostgreSQL;
frontend 402 pruebas, typecheck, lint 0/33 y build OK; Playwright 118/118. Sin
migraciones en toda la fase.

## 2026-09-30 — F2 · DRIFT-01 y DRIFT-07

Consola de servicio: el selector de técnicos lee `candidates` (`a4be03b`). Panel de
administración: las acciones se ofrecen sólo si la persona tiene la capacidad y el
alcance por sucursal que el servidor exige (`6958ec0`, `f6dc9ca`). Frontend 400
pruebas OK, typecheck, lint 0/33 y build OK. Backend sin cambios.

## 2026-09-30 — F2 · WRITE-SCOPE-01

Las modificaciones de nivel empresa (crear sucursal, sucursal de despacho, serie de
empresa, alcance de numeración, ajustes de empresa) exigen alcance sobre toda la
empresa además de `company.manage`; quien tiene sucursales seleccionadas sólo edita
las suyas (`fa85d41`, `c076120`). Backend 4563 pruebas, 0 fallos, en PostgreSQL.
Sin migraciones.

## 2026-09-30 — F2 · RBAC-01 y RBAC-02

Empresa y sucursales sólo se leen con capacidad de lectura (`5afdb81`); sin ella,
lista vacía y 404. La sucursal por defecto de una membresía responde un único 404
para ids inexistentes, ajenos o fuera de alcance (`d18e983`). Backend 4545 pruebas,
0 fallos, en PostgreSQL. Sin migraciones.

## 2026-09-30 — F2 · F-CAP-01

Crear un producto con stock inicial exige `inventory.adjust` además de
`products.manage`; sin ella responde 403 sin efectos. Crear sin stock no cambia.
Commit `c042fea`. Backend 4528 pruebas OK en PostgreSQL. Sin migraciones.

## 2026-09-30 — F2 · Delegación por sucursal

Nueva regla `can_delegate_branch_scope`: una persona limitada a sucursales
seleccionadas ya no puede ampliarse su propio acceso, pasar a nadie a «todas»,
conceder o retirar sucursales que no alcanza (membresías e invitaciones), crear o
modificar promociones fuera de su alcance, ni leer o reescribir por id la serie
interna de otra sucursal. La edición de membresías deja de guardar cambios a medias
cuando la lista de sucursales se rechaza. Commits `20d110c`, `cccb4d2`, `70286d1`.
Backend 4520 pruebas OK en PostgreSQL. Sin migraciones.

## 2026-09-30 — Auditoría F1 y memoria central

`4a9dd5c` corrige FE-AUTH-01 (HIGH): el proxy de Next ya no puede salir de `/api/`
con segmentos codificados (`%2f`, `%2e%2e`, `%5c`). Se añade `docs/AUDIT_MEMORY.md`,
índice verificado de la auditoría (baseline, invariantes, hallazgos abiertos y
cerrados, tests y consultas rápidas). Sin cambios de backend ni migraciones.

## 2026-09-29 — Cierre de ERP-FISCAL-6 y apertura de la auditoría integral

Commits de cierre en `erp/sales-fiscal-ui`: `97043d6`, `c9e64b9`, `fabfa38`, `9525b08`
(HEAD empujado). Rama `audit/full-system-2026-09` desde `9525b08` con `origin/master`
`2dca0a3` integrado (`65aa8c1`, merge limpio, sólo documentación). Baseline medido sobre
`65aa8c1`: backend 4489 pruebas OK (3 omitidas) en PostgreSQL; frontend 357 pruebas OK,
typecheck, lint 0/33 y build OK; Playwright 113/118 con un fallo preexistente (E2E-01) y
4 pruebas no ejecutadas por él. Hallazgo CI-01 confirmado: sin integración continua
propia. La remediación de hallazgos no comienza hasta fijar el baseline.

## 2026-09-29 — ERP-FISCAL-6 · Descuentos declarados

Promociones: atribución determinista del descuento a cada componente (proporcional
al valor regular, ROUND_DOWN, mayor residuo, desempate por `product_id`), congelada
en `AppliedPromotion.metadata`; el snapshot congelado es la autoridad y el legacy se
reconstruye en memoria (ADR-42). Fiscal: factura y boleta declaran cupón y manual
como `AllowanceCharge` global `02` y promociones por línea con `00`, con importes
netos derivados del snapshot; `PayableAmount` es lo cobrado y no hay doble descuento
(ADR-43, reglas oficiales de validación 21.04.2025). POS: `receipt_options` explica
por qué una opción no está disponible, el selector no permite elegirla, y la venta
completada muestra el comprobante real; `seed_demo_users --fiscal-beta` prepara las
series DEMO en BETA. Corregido: la venta preparaba el comprobante antes de congelar
la promoción; `resolve_series` decía «factura» cuando faltaba una boleta.

Validación: backend 4489 pruebas, OK (3 omitidas), 1917,4 s; frontend 357 pruebas, OK; typecheck, lint (0
errores, 33 advertencias) y build PASAN; Playwright `pos-ticket` PASA,
`pos-receipt-options` PASA. Migraciones nuevas: 0.

## 2026-09-28 — Estabilización funcional

POS: selección de documento autorizada y transaccional, idempotencia y numeración
existente. Servicio: recepción web, cola por capacidad, entrega limitada para
Ventas y timeline corregido. Avisos/portal: respeto de estados ocultos y estado
real de correo. Fiscal UI: boleta BETA, firma previa al envío y permisos de acción.
El envío de boletas corresponde al Resumen Diario, cuya gestión web sigue
pendiente. Las notas de crédito/débito ya no reemplazan al comprobante original
en la consulta histórica de una venta. Migraciones locales aplicadas con respaldo.

Validación: backend 4412 pruebas, OK (3 omitidas); frontend 350 pruebas, OK.
Typecheck y build de producción PASAN: los dos badges de inventario se extrajeron
al módulo compartido de componentes, que es de donde esas páginas ya importaban
sus primitivas. Playwright: 17 de 17 en POS y acceso interno.

Detalle y validación:
[Informe de entrega](docs/estabilizacion-funcional-2026-09-28.md).

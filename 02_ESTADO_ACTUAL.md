# Estado actual

Este archivo no existía en el baseline. Se incorpora como entrada resumida a la
documentación real, sin reemplazar su historial.

## 2026-12-30 — SEC-OPEN-02: copia externa cifrada preparada (sin instalar)

- `deploy/offsite_backup.sh`: cifra la copia de la noche con `age` (sólo claves públicas post-cuánticas `age1pq1…`),
  la sube con `rclone`, vuelve a descargar y compara sha256, y sólo entonces anota `backups/OFFSITE_LAST_OK`. No borra
  nada en el bucket: retención con candado (35 días) y ciclo de vida (90 días) del propio bucket.
- `deploy/offsite_verify.sh` (equipo del propietario, con la clave privada), `deploy/offsite_install_tools.sh` (age
  v1.4.0 y rclone v1.76.1 con sha256 fijados, sin sudo) y `deploy/offsite_configure.sh` (asistente; la clave del
  bucket no se ve ni pasa por la línea de comandos).
- `deploy/healthcheck.sh` avisa si la copia externa configurada tiene más de 30 horas; sin configurar, sólo una NOTA.
- Línea de `crontab` preparada (04:20 y 09:20), comentada. Guía: [docs/copia-externa.md](docs/copia-externa.md).
- Falta del propietario: crear el bucket (recomendado Cloudflare R2) con candado y ciclo de vida, generar la clave
  `age-keygen -pq`, y el GO de instalación en prod-02.

## 2026-12-29 — R27 EN PRODUCCIÓN (`b74cb81c`, sin migraciones)

- GO del propietario «GO despliegue R27 prod-02». Lanzado 19:54 Lima (intento 1), `D_DONE 2026-12-29T20:02:11-05:00
  fails=0`, imágenes be `27c0137ceebd` / fe `166a2e99d46e`, esquema 0218 sin cambios.
- `R27POST_DONE 2026-12-29T20:08:51-05:00 fails=0`.
- Resumen Diario 23:30 del 2026-12-29: RC-20261229-1 aceptado por SUNAT (1 boleta). Lectura posterior: B001-194 (pedido
  41) figura «Informada a SUNAT» en el panel.
- Vuelta atrás (sólo código) a R26 `4ffeab5`: «GO vuelta atrás R27 a 4ffeab5 prod-02».
- Aviso: al leer el certificado PKCS#12 la librería `cryptography` advierte que lo analiza como BER y que en el futuro
  podría rechazarlo. Hoy firma bien; antes de actualizar `cryptography` hay que comprobarlo o volver a exportar el
  certificado.

## 2026-12-29 — R27 lista y ensayada (`b74cb81c`, sin migraciones), espera GO

- R27 = `master` `b74cb81c`: auditoría de seguridad #562–#565 y estado de la boleta en el Resumen Diario #568. Sin
  migraciones (sigue 0218); único cambio de dependencias de producción `sqlparse 0.6.1`.
- Kit `backups/release-r27/` en prod-02: compilado (`BUILD_DONE rc=0`), ensayo `R27_REHEARSAL_DONE fails=0` partiendo de
  R26 (copia de seguridad con el `backup.sh` nuevo: archivos `600`, sin temporales), preflights de despliegue y de
  vuelta atrás de código a R26 `4ffeab5` OK; vuelta atrás de esquema: nada que hacer.
- GO: «GO despliegue R27 prod-02» (ventanas :54–:58 / :09–:13). Vuelta atrás: «GO vuelta atrás R27 a 4ffeab5 prod-02».

## 2026-12-29 — FISCAL-BOLETA-STATE: la boleta dice si ya se informó en el Resumen Diario (PR abierto, sin fusionar)

- Problema del propietario: una boleta firmada se ve «Firmado» para siempre (por diseño, la informa el CDR aceptado de
  su Resumen Diario) y se leía como «pendiente, ¿la envío a mano?».
- El comprobante que devuelve `/api/admin/orders/{id}/fiscal-document/` (y las demás respuestas del mismo panel) trae
  ahora, para boletas y notas de boleta, `daily_summary` (último resumen que la informa: identificador, estado,
  fecha de referencia) y una frase `sunat_state_label` con su tono (`ok`/`info`/`warn`): informada por el resumen
  RC-… aceptado, en resumen enviado esperando respuesta, resumen rechazado o incierto que necesita revisión, o
  «se informa en el Resumen Diario automático de esta noche (23:30)». La frase sigue las reglas reales de
  `fiscal_daily_summary_auto`: fuera del plazo de 7 días, BETA, fecha detenida por un resumen rechazado o incierto,
  o venta no pagada, no promete el envío y pide revisión. Facturas sin cambios.
- `FiscalDocumentPanel` (ficha del pedido y caja) muestra esa frase destacada y sustituye la frase antigua «la
  gestión del resumen aún no está disponible en la web» por una exacta: las boletas se informan solas cada noche.
- Sólo lectura: sin migraciones, sin escrituras de estado, sin envíos nuevos a SUNAT. `IMPLEMENTADO` sólo en la rama
  `feat/boleta-summary-state` hasta su fusión; sin desplegar.

## 2026-12-29 — Auditoría de seguridad 2026-12: cuatro correcciones fusionadas, sin desplegar

- Revisión completa del código de `master` en cinco áreas (autenticación, aislamiento entre empresas y permisos,
  dinero y fiscal, archivos y entradas, infraestructura) más escáneres (`pip-audit`, `npm audit`, `bandit`, `semgrep`,
  `gitleaks` sobre todo el historial) y revisión en sólo lectura de prod-02. **Sin hallazgos críticos ni altos.** No se
  encontró acceso de una empresa a datos de otra. El historial no tiene secretos reales.
- Fusionado en `master` (`80f991b8`), **sin desplegar** (ninguna migración):
  - #562 SEC-AUTH-01 — límites por dirección también con sesión, enlaces de restablecimiento de un solo uso e
    invalidados al cambiar la contraseña, correo obligatorio al registrarse, origen comprobado en login y registro,
    verificación de correo activa por defecto fuera de desarrollo.
  - #563 SEC-MONEY-01 — la web y la app no venden líneas sin precio, caracteres de control rechazados antes de
    reservar un número SUNAT, montos de notas de débito validados, descuento y cupón de caja robustos.
  - #564 SEC-INFRA-01 — ver la entrada de abajo.
  - #565 SEC-RBAC-01 — quien retira o reactiva accesos tiene que cubrir el alcance de la persona; ajustes y cupones
    de toda la empresa sólo con alcance de empresa; comisiones con el mismo criterio.
- Efecto en producción al desplegar: el rol «Caja · artículo rápido» sólo lo puede retirar el usuario Master (el
  Administrador no tiene ese permiso). Los demás roles actuales los sigue gestionando el Administrador.
- Pendiente de decisión del propietario (detalle en el informe privado de la auditoría): copia de seguridad externa y
  cifrada, reinicio del servidor con actualizaciones, sesiones de la app nativa para el personal, MFA para Master y
  administradores, primer pedido desde la app de una cuenta nueva (choca con DEC-CUSTOMER-01).

## 2026-12-29 — SEC-INFRA-01: higiene de infraestructura y dependencias (#564 fusionado `2b648c7d`, sin desplegar)

- Registro de inicios de sesión fallidos: lo escrito como usuario sólo se guarda si tiene forma de usuario o correo;
  si no, una marca y su longitud. Correo de confirmación simple: todas sus etiquetas escapadas. Destinos de enlaces y
  rutas de imágenes de la tienda: se rechaza la barra invertida y los caracteres de control (servidor y `StoreLink`).
- `next.config.ts`: `http://localhost` y `http://127.0.0.1` sólo fuera de un build de producción.
- `deploy/backup.sh`: `umask 077` antes de crear nada, temporales borrados al salir y barrido de los de más de un día.
- `deploy/crontab.example` (candados en `backups/.locks`) y `deploy/logrotate.blackdogstore` son EJEMPLOS: el
  crontab y la rotación del servidor no cambian hasta que el propietario los aplique. La rotación deja fuera los
  registros que un aviso lee por su última línea.
- `.gitignore` con `*.pem` y `*.crt`; `sqlparse 0.6.1`; dependencias de desarrollo del frontend actualizadas sólo en
  el lockfile (sin cambios mayores: quedan avisos de `jest`/`jsdom` que piden la versión 30).

## 2026-12-29 — Piloto de «Artículo rápido» activado (fase 1)

- Con el GO del propietario «GO permiso venta personalizada piloto» (12:13 Lima, bajo `prod_lock.sh`, R26 `4ffeab5a`):
  rol nuevo «Caja · artículo rápido» (`caja-articulo-rapido`, id 7) con **sólo** `sales.pos.custom_lines`,
  asignado a la membresía 1 (persona de caja; su rol anterior no se tocó). Se creó por las mismas vistas del panel,
  como el usuario Master: pasaron la validación y la regla anti-escalada, y quedaron `company_role_created` y
  `role_assignment_created` en la auditoría.
- Comprobado después: la membresía 1 tiene el permiso, la membresía 2 (Administrador) no; ningún otro permiso cambió.
- **Efecto esperado:** `check_custom_line_rollback` ahora sale 2, así que la vuelta atrás de código a R24 queda negada
  mientras el rol 7 tenga el permiso. Para volver atrás: quitar el permiso del rol 7 (no basta desactivarlo) y firmar
  o anular los comprobantes de ventas personalizadas.
- **Retirar el piloto:** desactivar la asignación 4 (o el rol 7) desde Personal › Roles. Es inmediato y queda
  auditado.
- Seguimiento diario 7 días y criterio para la fase 2: `docs/r26-cierre.md` §4. La fase 2 necesita otro GO.

## 2026-12-28 — Cierre de R26 (verificación en sólo lectura)

- Producción sana con R26 `4ffeab5a` y esquema 0218: SUNAT producción viva, correlativos intactos (siguen F001-64 y
  B001-194), Kardex sin diferencias, 222 imágenes legibles, crontab igual. Los dos `fails=1` venían del kit y de un
  diagnóstico manual; ningún defecto de la aplicación. Informe: `docs/r26-cierre.md`.
- `sales.pos.custom_lines` sin conceder. Plan de activación gradual (piloto con una persona) en el informe; cada fase
  necesita su GO. El gemelo SQL de la puerta de vuelta atrás es equivalente al comando: se mantiene.

## 2026-12-28 — R26 EN PRODUCCIÓN (`4ffeab5a`, esquema 0218)

- **Desplegada en prod-02** con el GO del propietario «GO despliegue R26 prod-02», directamente sobre R24 `de2de49d`
  (R25 `2de04cb1` va incluida y nunca se desplegó sola). Intento 1 a las 15:54; copia previa
  `db-20261228-155535.sql.gz` y 222 imágenes; migración `0218_pos_custom_lines` al primer intento
  (`MIGRATION_TIMING` 14 597 ms con arranque, ~8,8 s neto); cambio de imágenes `rc-4ffeab5` y `D_HEALTHY` 15:57:04.
- **Veredictos:** numeración F001/B001 sin cambios (siguiente F001 64, B001 194; 0 comprobantes nuevos), esquema 0218
  sin plan pendiente, Caddy conservado, crontab `b054928e7ea7` igual, postura fiscal igual (SUNAT producción viva),
  0 líneas personalizadas, 0 productos de sistema, 0 roles con `sales.pos.custom_lines`, `check_custom_line_rollback`
  salida 0 antes y después del cambio, 222 imágenes legibles.
- `D_DONE fails=1` y `R26POST_DONE fails=1`, ambos sin defecto en producción:
  - el despliegue consultó la API de créditos con una variable del kit que no existía (pidió la portada); corregido
    en el kit (`R25_CREDITS_API`) y R26POST la midió `200 application/json`, 0 créditos, página `200`;
  - la única traza desde el cambio es un `DisallowedHost` de una consulta manual de diagnóstico a `127.0.0.1:8000`
    dentro del contenedor, no de un usuario.
- **Vuelta atrás de código** (conservando 0218, tras `check_custom_line_rollback` salida 0): «GO vuelta atrás R26 a
  de2de49 prod-02». La vuelta atrás de esquema queda negada por diseño en producción.
- **Para usar la función:** un administrador concede «Vender productos o servicios personalizados» desde Roles.
  Pendientes del propietario: D-CUS-1 a D-CUS-11 y la regla de la vuelta atrás automática (`R26_GATE_SQL_FALLBACK`).

## 2026-12-28 — R26 lista (fusionada en `master`, sin desplegar)

- **Producción:** sigue R24 `de2de49d` (esquema 0217). R25 `2de04cb1` sigue lista y sin desplegar.
- **R26 = `master` `4ffeab5a679877633d0ab7a7cdbd0306b7b6bac2`**: R25 (#551–#553) + docs #555 + #556 POS-CUSTOM-01
  (merge `739471e5`) + #557 POS-QUICK-ITEM-01 (merge `4ffeab5a`). Fusionadas el 2026-12-25 con autorización del
  propietario, merge normal y HEAD verificado. CI de `master` verde en los 7 flujos.
- **Una migración: `0218_pos_custom_lines`** (sha256 `91994da7…`; 227 migraciones de `store`). Aditiva: 6 columnas con
  `db_default`, índice único parcial de líneas reconstruido con `line_kind='catalog'`, 3 CHECK y un índice único de
  productos de sistema. `strip` no actúa en producción.
- **Kit `release-r26`** (MANIFEST 34 archivos `1561a56ee075…`), imágenes `rc-4ffeab5` be `c379076505ce` / fe
  `62d771897031`, compiladas en prod-02 el 2026-12-28 (`BUILD_DONE rc=0`, requisitos y `next` 16.4.6 iguales,
  frontend podado).
- **Ensayo aislado** sobre copia de producción (backup `db-20261228-144731`): `R26_REHEARSAL_DONE fails=0`
  (769 s, punto de partida R24). Migración `MIGRATION_TIMING` 13 013 ms con arranque del contenedor (neto ~7,6 s);
  intento bloqueado cancelado por `lock_timeout` y reintento correcto; numeración F001/B001 sin cambios en la copia y
  en producción; 0 roles con `sales.pos.custom_lines`; `check_custom_line_rollback` salida 0; R24 sobre 0218 correcto
  (vuelta atrás de código); reversa de esquema negada por las guardas, como se diseñó.
- **Preflights** (sólo lectura): despliegue `PREFLIGHT OK — start R24`, vuelta atrás de código `ROLLBACK PREFLIGHT OK`
  (destino R24 `de2de49`), esquema `NOTHING TO DO`.
- **Espera «GO despliegue R26 prod-02».** Vuelta atrás de código con «GO vuelta atrás R26 a de2de49 prod-02» (o
  «… a 2de04cb prod-02» si antes se despliega R25; entonces el ensayo se repite). Fuera de R26: D-CUS-11 (persistir el
  tipo de artículo) y las decisiones D-CUS-1 a D-CUS-10.

## 2026-12-25 — POS-QUICK-ITEM-01: artículo rápido (#557; fusionado el 2026-12-25, sin desplegar)

- **Producción:** sigue R24 `de2de49d`. #556 sigue abierto (CI verde) y R25 sin desplegar; esta rama no las toca.
- **IMPLEMENTADO en `feat/pos-quick-item`** (contiene #556; fusionar #556 primero):
  - «+ Agregar artículo rápido» con cinco tipos (accesorio, equipo, repuesto, servicio, otro);
  - atajo cuando la búsqueda no encuentra el artículo;
  - motivo obligatorio para un equipo no registrado;
  - «Guardar para futuras ventas», que abre «Registrar artículo» con nombre y precio, oculto en la tienda.
- Sin migraciones nuevas: el tipo viaja en la petición, en la huella y en la auditoría. ADR
  `docs/adr-pos-custom-lines.md` §9; manual del personal actualizado.

## 2026-12-24 — POS-CUSTOM-01: venta personalizada en caja (#556; fusionado el 2026-12-25, sin desplegar)

- **Producción:** sigue R24 `de2de49d` (esquema 0217). R25 `2de04cb1` sigue lista y sin desplegar; esta rama no la
  toca.
- **IMPLEMENTADO en rama `feat/pos-custom-lines`:** en caja se agregan productos físicos o servicios que no están en
  el catálogo (descripción, cantidad entera, precio unitario con IGV, entrega para un producto, observación interna
  y referencia), mezclados con productos del catálogo, y se cobran con nota de venta, boleta o factura. ADR
  `docs/adr-pos-custom-lines.md`; instrucciones al personal `docs/manual-venta-personalizada.md`.
- Línea de pedido (`OrderItem.line_kind`) que apunta a un producto de sistema oculto por empresa
  (`Product.system_role`). Nunca escribe stock; un producto escrito deja la venta con entrega pendiente.
- Mismo generador fiscal: el XML declara la descripción escrita y la unidad (`NIU` producto, `ZZ` servicio); las
  líneas de catálogo no cambian. Numerar no es firmar: la firma al cobrar sigue siendo una decisión aparte (D-CUS-9).
- Permiso nuevo `sales.pos.custom_lines`, de concesión explícita (ningún rol lo recibe solo).
- **Migración 0218** (columnas con `db_default` e índice único parcial de `store_orderitem`). Vuelta atrás sólo de
  código, conservando 0218.
- **Pendientes del propietario:** D-CUS-1 a D-CUS-10 (ADR §4), en especial el preset del permiso, otros
  tratamientos tributarios, devoluciones y adelantos.
- **Incidente F001-62** (24/12): el servidor no falló; la factura quedó numerada, sin firmar ni enviar. Firmarla y
  enviarla le corresponde al propietario desde el pedido #36, dentro del plazo de SUNAT. Sigue `generated` al
  cierre de esta entrada.

## 2026-12-24 — R25: seguridad de imágenes y créditos (fusionado en `master`, sin desplegar)

- **Producción:** sigue R24 `de2de49d` (esquema 0217).
- **R25 `2de04cb1` LISTA, sin desplegar** (#551–#553; sin migraciones). Espera «GO despliegue R25 prod-02». Kit
  `release-r25` (MANIFEST `e1c566d66a71`), imágenes `rc-2de04cb` be `65cf66ac79da` / fe `3d2ab4f7a0fc`, ensayo
  `R25_REHEARSAL_DONE fails=0` (466 s), preflights de despliegue, vuelta atrás y esquema `OK`. Vuelta atrás de código a
  R24 `release-de2de49` con «GO vuelta atrás R25 a de2de49 prod-02»; no hay vuelta atrás de esquema.
- **#551 IMG-FORMAT-STRICT-01** (`aac0ea97`): toda lectura de imagen pasa por `store/image_formats.open_image` con una
  lista explícita de decodificadores de Pillow. Subidas: JPEG, PNG, WebP y HEIF (si `pillow-heif` está registrado);
  logotipo fiscal guardado: PNG, JPEG y WebP; logotipo de etiquetas y ticket: PNG. Ningún otro decodificador llega a
  ejecutarse. Los mensajes al usuario no cambian, salvo los formatos sin firma (TGA, IM…), que reciben «Ese archivo no
  es una imagen que podamos leer.». Los 221 archivos de la tienda y el logotipo fiscal de producción se leen igual con
  R24 y con R25 (comprobado en el ensayo, en sólo lectura).
- **#552 FE-RUNTIME-PRUNE-01** (`f9e2afb4`): la imagen de ejecución del frontend ya no lleva devDependencies
  (`npm prune --omit=dev --no-save`, Playwright quitado a mano, comprobación que detiene la compilación si queda
  alguna). `node_modules` pasa de 458 a 18 entradas; `npm audit --omit=dev` 0. `next.config.ts` lo transpila Next con
  su SWC, sin `typescript`.
- **#553 IMAGE-CREDITS-01** (`2de04cb1`): créditos visibles para fotos CC BY / CC BY-SA 2.0–4.0 ya públicas (licencia
  verificada por una persona): pie bajo la foto en la ficha del modelo y del producto, página `/creditos-imagenes` y
  API `/api/storefront/image-credits/`; campo `credit` en las cargas públicas y en `/api/v1/`. Verificar una licencia de
  la familia CC de atribución exige autor y dirección de origen; NC/ND y formas no reconocidas se rechazan; un archivo
  así verificado antes no se muestra (`hidden_reason` en el panel). Decisión D-PRC-9 en
  `docs/adr-catalog-reference.md`. No verifica ni publica ninguna imagen: en producción hay 0 licencias verificadas.

## 2026-12-11 — Inspección en la carga masiva y recepción más liviana (en producción con R24)

- **Producción:** R24 `de2de49d` desde el 2026-12-17 08:10 (esquema 0217 sin cambios; R23 + #536–#547). GO del
  propietario «GO despliegue R24 prod-02»: `D_DONE fails=0` 08:13 y `R24POST_DONE fails=0` 08:15. Imágenes be
  `34ae4bc347d0` / fe `74d8c9d81394`; copia previa `db-20261217-081021.sql.gz`. Vuelta atrás de código a R23
  `release-4deacd4` con «GO vuelta atrás R24 a 4deacd4 prod-02»; no hay vuelta atrás de esquema.
- **#538 USED-INSPECTION-BULK-01** (merge `499ae792`, sin migración):
  - Cinco columnas nuevas al final de la plantilla de equipos y de la de stock de seminuevos, con nota y lista de
    valores: «Estado de la pantalla», «Estado de Face ID / Touch ID», «Estado de las cámaras», «Historial de
    reparaciones» y «Detalle de reparaciones (interno)». Sólo se leen esos encabezados exactos: una columna propia
    llamada «Pantalla» o «Cámaras» se sigue ignorando.
  - La carga usa los mismos limpiadores que la recepción; sólo seminuevos (en un equipo nuevo es error de fila); las
    celdas vacías y los archivos sin estas columnas cargan como antes.
  - Exportaciones e informes las incluyen; el detalle de reparaciones queda vacío donde se ocultan IMEI y serie.
- **#539 PERF-RECV-200** (merge `2ec40821`): la inspección de cada equipo en la recepción se dibuja sólo al abrir su
  sección; un problema la sigue abriendo.
- **#541** (merge `9e328069`): con la sección cerrada, el resumen dice «· Revisar: …»; sólo un campo que antes no
  tenía problema la reabre (no un mensaje renumerado); el detalle de reparaciones aparece cuando tiene un problema.

## 2026-12-10 — Retención de fotos de un seminuevo (fusionado en `master`, sin desplegar)

- **Producción:** sigue R21 `28921a70` (esquema `0213_trade_in_evidence_hold`), comprobado en lectura el 2026-12-10.
- **R23 candidata `4deacd48`** (0214–0217): kit ensayado (`fails=0`) y preflights `OK`; espera «GO despliegue 4deacd4
  prod-02».
- **#536 UNIT-HOLD-01** (merge `b88f719e`, sin migración), fuera de R23:
  - Ficha del seminuevo: retención activa (tipo, motivo, quién, cuándo) o «Sin retención», historial, retener y liberar
    con motivo y confirmación sólo con `inventory.units.evidence_hold`.
  - Pantalla «Retenciones de fotos de equipos» (Más herramientas), con filtro por estado y liberación desde la lista.
  - Empresa siempre de la sesión; un equipo ajeno o fuera de alcance responde 404; sólo los 4 últimos dígitos del IMEI.
  - `GET /api/admin/inventory/units/<id>/` para abrir la ficha desde un enlace.
  - Nadie tiene el permiso todavía: concederlo es decisión del propietario.

## 2026-12-08 — Fusionado después de R22: ticket de parte de pago, revisión de la lista pegada e inspección de seminuevos (fusionado en `master`, sin desplegar)

- **Producción:** sigue R21 `28921a70` (esquema `0213_trade_in_evidence_hold`). **Nada de lo que sigue está desplegado.**
- **R22 candidata `0526f041`** (MEDIA-OPT-01, #528–#531, migraciones 0214–0215): kit fijado, compilado y ensayado en
  copias aisladas (`R22_REHEARSAL_DONE fails=0`), preflights de despliegue y de vuelta atrás `OK`. Espera «GO despliegue
  0526f04 prod-02». La limpieza de fotos de seminuevos vendidos no está activada ni programada.
- **#532 TRADE-IN-TICKET-01** (merge `14cf9d29`, migración `0216_trade_in_ticket`):
  - Leyenda literal del propietario en A4, 80 mm y ESC/POS; el ticket lleva el color del equipo y «Estado: VIGENTE
    hasta dd/mm/aaaa hh:mm».
  - `decision_channel`, `device_colour` y `legend_text`: color y leyenda congelados al emitir (reimpresión histórica
    idéntica); el canal de aceptación es obligatorio al aceptar.
  - Impresión automática al emitir con clave por revisión (nunca duplica) y estado de la impresión en el panel.
- **#533 INV-TEXT-REVIEW-01** (merge `d26f724c`, sin migración):
  - Estado de revisión por fila (Conflicto, Incompleto, Por confirmar, Reconocido, Listo para registrar) y filtro
    «Sólo pendientes».
  - Un costo leído del texto queda «Por confirmar» hasta que alguien lo confirme.
  - Un IMEI o serie de un equipo vendido dirige a la devolución; datos comunes del grupo; vista previa del Kardex.
- **#534 USED-INTAKE-01** (merge `fe86c642`, migración `0217_used_unit_inspection`), fusionado, sin desplegar:
  - Inspección estructurada por equipo seminuevo al recibir: pantalla, Face ID / Touch ID, cámaras y reparaciones,
    más estado funcional, defectos, accesorios y garantía.
  - La sección de inspección queda abierta mientras se corrige.
  - El escaneo empieza en «Por inspeccionar», no en «Sin fallas declaradas».
- **E2E (STAB-DOCS-R23):** el filtro de errores de página de WebKit deja fuera también el GET al API del mismo origen
  que una navegación cancela («… due to access control checks.»). Hizo fallar dos veces «Playwright · parte de pago»
  (prueba G) en PR ajenos. Es un cambio sólo de pruebas, compartido por `trade-in`, `used-devices-flow` y
  `catalog-visual` (`frontend/e2e/webkit-cancelled-fetch.ts`, con su prueba unitaria).
- **Deuda y pendientes:**
  - La marca no existe en el catálogo (no hay chip de marca).
  - ESC/POS sin comprobar en una impresora real.
  - Oferta por encima del máximo, bono comercial y límites por rol: esperan O-3, O-4 y C-6 del propietario.
  - El estado «en camino» de una orden de compra al proveedor no está modelado.
  - Llevar las respuestas de parte de pago a la inspección del equipo.
  - Carga y exportación masivas de los campos de inspección.
  - D-MED-9. (La pantalla de retención de fotos de un equipo quedó hecha en #536.)
- **Siguiente:** R23 candidata = `master` con #534 y este PR; necesita su propio kit, ensayo y GO. Si R22 no se
  despliega antes, R23 lleva 0214–0217.

## 2026-12-08 — MEDIA-OPT-01: optimización de imágenes y limpieza de fotos de seminuevos vendidos (fusionado en `master`, sin desplegar)

- **Auditoría** (ADR `docs/adr-media-retention.md` §1). Ya existían y siguen siendo la base:
  - **IMPLEMENTADO**: la tubería pública `storefront_media` (recodifica desde los píxeles, corrige la orientación, quita
    EXIF y GPS, limita a 2400 px y protege contra archivos maliciosos); las variantes responsivas (`next/image` con
    `sizes` y carga diferida); la limpieza de imágenes sin referencia; la purga de parte de pago de R21.
  - **PENDIENTE**: HEIC en imágenes públicas, formato moderno al guardar, ajustes por empresa, la política de seminuevos
    vendidos y el panel.
- **#528 (A, migración 0214)**:
  - HEIC/HEIF admitido; se guarda como JPEG.
  - PNG→WebP sin pérdida en las galerías y en los huecos sólo web (`purpose=web`). El logotipo de los comprobantes y la
    carga masiva siguen en PNG.
  - Calidad (70–95) y lado mayor (1200–2400 px) por empresa.
  - Medido en producción, sólo lectura: −37 % en los 11 PNG del piloto, píxeles visibles idénticos.
- **#529 (C+D, migración 0215)**:
  - Tras la venta concluida, las fotos comerciales del equipo se compactan a 1600 px.
  - A los N meses de calendario desde la entrega (y con la garantía vencida) se eliminan; la principal queda como
    miniatura de 480 px.
  - Diez comprobaciones; cualquiera que falle conserva la foto con su motivo. Entre ellas: foto de defecto,
    retención, servicio abierto, devolución, archivo compartido y garantía vigente o sin plazo.
  - Retención por equipo con concesión explícita `inventory.units.evidence_hold`.
  - Registro de cada acción y comando `retain_used_unit_photos` (simulación por omisión; ocupado = 75).
  - Todo apagado o vacío por defecto.
- **#530 (E)**: Administración › Almacenamiento (`company.manage`, sólo lectura, con simulación) y
  los ajustes en Configuración.
- **Estado:** #528, #529 y #530 fusionados el 2026-12-08 (master `e91cda9b`), con CI verde.
- **Producción:** sigue R21 `28921a70` (esquema 0213); nada desplegado ni programado. El piloto tiene `used_warranty_days` vacío: hasta que se escriba, nada
  sería elegible para eliminar (D-MED-7).

## 2026-12-07 23:30 — Primera pasada automática del resumen diario: correcta

- `fiscal_daily_summary_auto` 23:30:14 rc=0 (`SUMMARY_AUTO_DONE` todo en 0: sin boletas ese día). El healthcheck volvió
  a «boletas informadas a tiempo» y el aviso «ninguna pasada en 25 horas» desapareció; las alertas por correo no
  enviaron nada repetido. Copias fiscales 23:58 rc=0. Crontab sin cambios.

## 2026-12-07 20:24 — Alertas por correo INSTALADAS en prod-02 (R21 sin cambios)

- **GO:** «GO alta alertas por correo prod-02». Instalador `backups/cron-fiscal/alerts_cron.sh install` bajo el candado
  de producción: un bloque `# BEGIN alert-mail` con `12-59/15` (después del healthcheck y de los avisos de los
  programadores fiscales), `flock` propio y `timeout`. Copia previa del crontab `backups/crontab-20261207-202458.bak`;
  las demás líneas, idénticas.
- `alert_mail.sh` sólo lee las líneas ATENCIÓN nuevas de `backups/healthcheck.log` y las envía por el SMTP de la
  aplicación al correo de avisos de la empresa (Configuración; hoy el mismo que el de copias fiscales). Empieza desde
  el final del registro (sin historial) y no repite la misma línea antes de 6 h. El destinatario sale enmascarado en
  el registro `backups/alert-mail.log`. Una falla del aviso no toca nada más.
- La línea esperada hasta la primera pasada nocturna del resumen («ninguna pasada… en 25 horas») quedó marcada como
  ya avisada: si sigue después de 6 h, se envía.
- **Prueba real autorizada:** un mensaje de prueba enviado por SMTP a la dirección de la empresa (aceptado por el
  servidor de correo). **Recepción en el buzón sin confirmar.** Evidencia en `backups/cron-fiscal/evidence-alertas-*.txt`.
- Pasadas programadas comprobadas (20:27, 20:42, 20:57). La vuelta atrás de R21 sigue en `ROLLBACK PREFLIGHT OK`.
- Baja con «GO baja alertas por correo prod-02» (`alerts_cron.sh remove`); interruptor sin GO `backups/ALERT_MAIL_OFF`.

## 2026-12-07 — R21 `28921a70` EN PRODUCCIÓN (prod-02) desde 19:55 Lima; esquema `0213_trade_in_evidence_hold`

- **GO:** «GO despliegue 28921a7 prod-02» (2026-12-07). Lanzado en la ventana de las 19:54; migración 0213 en 12,8 s;
  cambio 19:55:25; sana 19:55:41. Respaldo previo `backups/db-20261207-195456.sql.gz`. Caddy sin tocar (plan `keep`).
- **Verificación:** despliegue `fails=0` y R21POST `R21POST_DONE fails=0`. `fiscal_preflight --target production` = GO;
  0 envíos inciertos; resúmenes 0 rechazados / 0 atascados; numeración sin mover (F001→62, B001→194, BC01/BD01/FC01/FD01→1);
  ningún documento nuevo; reimpresión de 3 comprobantes, 15 notas y 20 recibos correcta (transacción deshecha);
  hashes de XML y CDR de los comprobantes de producción íntegros; Kardex sin hallazgos; rutas como se esperaba.
- **Permisos:** `sales.tradein.evidence_hold` y `sales.fiscal.annul` sin ningún rol (sólo el MASTER). No se concedió nada.
- **Programadores:** crontab idéntico (un bloque de resumen diario y uno de copias; sin purga). La pasada de copias de
  19:58 corrió sobre R21 con `rc=0`. No se instaló ningún programador nuevo.
- **Vuelta atrás:** de código a `release-8d57a5a` (`backups/release-r21/rollback_r21_driver.sh`, «GO vuelta atrás R21 a
  8d57a5a prod-02»); el esquema se queda en 0213 (R20 funciona sobre él).

### Preparación de R21 (2026-12-07 tarde)

- **Contenido:** master `28921a70b58209838818467629d884acee098f03` = R20 + documentación + #525 (avisos de resúmenes
  diarios rechazados o sin veredicto en `ops_status`) + #524 (retención de evidencia y conservación de fotos de parte de
  pago, migración `0213_trade_in_evidence_hold`). Sin cambios en `deploy/`, compose, archivos de compilación ni Caddyfile.
- **Pruebas:** CI de #524 y #525 en verde; en el árbol de R21, 166 pruebas de backend focales OK (PostgreSQL).
- **Kit** (`backups/release-r21` en prod-02, copia en el Mac): fijado al SHA; imágenes `rc-28921a7` compiladas en
  prod-02 (backend `sha256:c7d429dca5de…`, frontend `sha256:2b47cfaf84b0…`) sin tocar `latest` ni `release-8d57a5a`;
  arnés local `HARNESS_DONE fails=0`; ensayo en copias aisladas `R21_REHEARSAL_DONE fails=0` (adelante, R20 sobre 0213,
  intento cortado y reintento, retención, reversa, otra vez adelante). Revisión independiente del kit sin bloqueantes;
  sus observaciones (candado del resumen diario en la vuelta atrás, guardas de resúmenes rechazados, patrón de la
  purga, texto del RUNBOOK) quedaron corregidas.
- **Preflights de sólo lectura (2026-12-07 18:19 Lima):** `PREFLIGHT OK` (plan `[store.0213_trade_in_evidence_hold]`,
  `CADDY_PLAN keep`, `fiscal_preflight --target production` = GO, 0 envíos inciertos, resúmenes de producción
  aceptado 1 / inciertos 0 / rechazados sin resolver 0 / atascados 0, crontab con un bloque de cada programador
  fiscal); `ROLLBACK PREFLIGHT OK` (compuerta de retenciones `0-0`); vuelta atrás de esquema: nada que hacer.
- **Integridad de los comprobantes de producción (sólo lectura):** F001-60 y F001-61 aceptadas con XML firmado y CDR
  cuyos hashes coinciden; B001-193 con XML íntegro e informada por el resumen aceptado, también íntegro.
- **CI de master en `28921a70`:** 7/7 en verde.
- **Vuelta atrás:** de código a `release-8d57a5a` (R20 funciona sobre 0213); se niega con retenciones activas salvo su
  GO propio. De esquema, sólo con «GO vuelta atrás esquema 0212 prod-02».
- **Fuera de R21:** la purga programada de fotos (su GO: «GO alta purga fotos parte de pago prod-02») y las alertas por
  correo («GO alta alertas por correo prod-02», sólo después de desplegar y verificar R21).

## 2026-12-07 tarde — Operaciones con GO en prod-02 (R20 sin cambios)

- **Copia de F001-60:** reenviada con «GO reenvío copia F001-60 al correo de empresa prod-02»: SMTP aceptó el envío
  (XML firmado, PDF A4 y CDR adjuntos; una sola entrega registrada). Estado fiscal sin cambios. **Recepción en el buzón
  sin confirmar** (falta acceso autorizado al correo).
- **Series de notas de boleta:** `BC01` (07) y `BD01` (08) de producción creadas con «GO alta series BC01 y BD01
  prod-02», siguiente número 1, auditadas. Ningún comprobante emitido.
- **Permiso de anulación:** `sales.fiscal.annul` sigue sólo en el MASTER. Los candidatos se presentaron al propietario
  por un canal privado; no se concedió nada.

## 2026-12-07 — Conservación de fotos de parte de pago (#524, FUSIONADO en `28921a70`; candidata R21); migración `0213`

- Política del propietario en `docs/politica-conservacion-fotos-parte-de-pago.md` (propuesta operativa, sin revisión
  legal): anulada y nunca aprobada, 90 días; con cualquier aprobación (evaluación o cotización), nunca; equipo recibido
  por una venta concluida, nunca; retención de evidencia (equipo recibido, disputa, obligación legal o
  administrativa), nunca mientras dure; `--days` por omisión 90 y nunca menos.
- `0213_trade_in_evidence_hold`: ocho columnas en la evaluación (retención, tipo y liberación), todas con valor por
  omisión en la base o nulas (R20 sigue insertando), y su comprobación; se niega a deshacerse con una retención activa.
- Permiso nuevo `sales.tradein.evidence_hold`: concesión explícita como `sales.fiscal.annul`; ningún rol predeterminado
  ni antiguo lo tiene. Pantalla «Retención de evidencia» (`/admin/trade-in/evidence`) y API
  `/api/admin/trade-in/evidence-holds/`, ambas sólo con ese permiso; comando `hold_trade_in_evidence`.
- Con la retención puesta no se retiran fotos (409 `evidence_held`); el motivo no admite IMEI, serie, correos ni
  teléfonos y la auditoría no guarda su texto. La purga toma un candado de PostgreSQL (otra pasada: código 75).
- Pendiente: la purga programada (cron) va con una release posterior y su propio GO; la recepción de equipos debe poner
  la retención cuando exista.

## 2026-12-06 — R20 `8d57a5a0` EN PRODUCCIÓN (prod-02) desde 13:55 Lima; esquema `0212_trade_in_photos`

- **GO:** «GO despliegue 8d57a5a prod-02» (2026-12-06). Lanzado en la ventana de las 13:54; cambio 13:55:34; sana 13:55:53.
- **Migraciones aplicadas:** 0205, 0209, 0210, 0211 y 0212, en 34 s. Respaldo previo `backups/db-20261206-135444.sql.gz`.
- **Imágenes:** backend `sha256:ab959f449c83…`, frontend `sha256:37d5a7ee9fac…` (`rc-8d57a5a`).
- **Caddy:** recreado con `deploy/Caddyfile` (ruta absoluta); `@limit_fiscal_review` ×2 en uso; líneas del bloqueo de
  vuelta atrás en uso: 0. El despliegue marcó `VERDICT_FAIL caddy` porque durante los ~30 s siguientes al recreado `/api/categories/`
  respondió 307 por el dominio público; las rutas del propio despliegue (0 inesperadas), el healthcheck y R20POST
  (2026-12-07 01:05) dan 200. Sin errores en el registro de Caddy.
- **R20POST:** `R20POST_DONE fails=0`. `fiscal_preflight --target production` = GO; G5 = 0; series sin mover (F001→62,
  B001→194); `sales.fiscal.annul` sin ningún rol (sólo el MASTER); bandeja de copias vacía; reimpresión de 3
  comprobantes, 13 notas y 18 recibos correcta (transacción deshecha).
- **SUNAT:** F001-60 y F001-61 aceptadas con CDR; B001-193 en RC-20261205-1 aceptado. Ningún documento nuevo.
- **Programadores (tareas programadas del cron) — INSTALADOS 2026-12-07 ~12:17 Lima**, cada uno con su GO del
  propietario y con `backups/cron-fiscal/cron_fiscal.sh` bajo el candado de producción:
  - Antes: `fiscal_preflight --target production` = GO; el comando automático se niega sin su ACK (rc=1); el plan de los
    días 06 y 07 no tenía boletas; ninguna instalación previa.
  - Resumen diario: bloque `fiscal-summary-auto`, `30 23 * * *` (America/Lima, -05) más su aviso horario del minuto
    50. Copia del crontab `backups/crontab-20261207-121705.bak`; las demás líneas, idénticas; una segunda alta se
    rechaza (ya estaba en el crontab). Primera pasada automática: 2026-12-07 23:30. Hasta comprobarla, el MASTER de
    guardia revisa el resumen a mano; hasta entonces el aviso horario anota «ninguna pasada en 25 horas» (esperado).
  - Copias fiscales: bloque `fiscal-mail-copy`, cada 5 minutos más su aviso cada 15. Copia del crontab
    `backups/crontab-20261207-121818.bak`. Primera pasada automática 12:23:08: `rc=0`, 0 copias que hacer,
    0 pendientes, 0 enviadas.
  - Evidencia en `backups/cron-fiscal/evidence-*.txt`. Bajas con «GO baja programador … prod-02»; interruptores
    `backups/FISCAL_SUMMARY_OFF` y `backups/SEND_FISCAL_COPIES_OFF`.
- **Copias fiscales:** correo de copia configurado el 2026-12-07 por el mismo PATCH auditado de Configuración
  (auditoría `fiscal_copy_email_changed` con la dirección enmascarada); sigue editable por empresa. SMTP: el de la
  consola de integraciones, activo. Copian 01, 03 (informada por resumen aceptado), 07 y 08 con XML firmado, PDF A4 y
  CDR (el de su resumen en las boletas); como mucho 5 intentos; una falla de correo nunca toca el estado fiscal ni
  reenvía a SUNAT. No se envía el historial: sólo lo que SUNAT acepte después de configurar el correo. **Entrega sin comprobar:**
  la prueba real es el reenvío de F001-60, con su propio GO (en seco: XML, PDF y CDR, destinatario enmascarado).
- **Alertas:** todas quedan en `backups/healthcheck.log` (`ops_status` y los avisos de cada programador). El servidor no
  tiene MTA, así que `MAILTO` no enviaría nada. Preparado `backups/cron-fiscal/alert_mail.sh` (por el SMTP de la
  aplicación al correo de avisos de la empresa); necesita «GO alta alertas por correo prod-02».
- **Series:** faltan `BC01` (07) y `BD01` (08) de producción; las crea un MASTER en Configuración › Series fiscales.
- **Purga de fotos de parte de pago:** 0 evaluaciones y 0 fotos en producción; la simulación da 0. Política del
  propietario (2026-12-07): 90 días para una evaluación anulada sin cotización aprobada; las que tuvieron cotización
  aprobada quedan excluidas; equipo recibido o caso en controversia, retenido; un plazo legal mayor prevalece. El código de
  R20 todavía usa 30 días: la política va en un PR para una release futura. Programador de purga NO instalado.
- **Vuelta atrás de código:** a R19 `release-6cc8080`, con bloqueo de anulaciones en Caddy y compuerta fiscal
  (RUNBOOK del kit R20). El esquema no vuelve atrás en producción.

## 2026-12-06 — Fusionado después de R19 (SIN DESPLEGAR): anulaciones completas, Trade-In v2 B–F, correcciones

En producción sigue R19 `6cc8080f`. Lo siguiente está en master y espera una release con su GO.

- **Anulaciones y ajustes:**
  - #506: entrega registrada con evidencia fiable.
  - #507: motor de decisión, `FiscalAnnulmentRequest` y migración 0205.
  - #512: pantalla «Anulaciones y ajustes SUNAT».
  - #514: baja de boletas por resumen con condición 3, migración 0209.
  - #517: notas de crédito y débito sobre boletas, en su propio resumen diario.
  
  En producción se necesitará conceder `sales.fiscal.annul` y crear la serie de nota de boleta en el panel.
- **Trade-In v2:**
  - #503: vista previa.
  - #509: asistente de 10 pasos.
  - #511: NO APTO, operaciones del tarifario y desglose; migración 0210.
  - #516: motor E1 (números, tope por regla, bloqueo de operador, negociación y color); migración 0211.
  - #518: fotos de estado privadas; migración 0212.
- **Correcciones:**
  - #513: la galería de la tienda ya no vuelve a la primera foto (causa de la prueba E2E intermitente).
  - #515: la limpieza de imágenes de evidencia ya no descomprime la foto completa. El riesgo de memoria existía en producción.
- **Cadena de migraciones:** 0203 → 0205 → 0209 → 0210 → 0211 → 0212, con un solo nodo final.
- **Pendiente:**
  - M17 (revertir una nota B), nota de débito por el motor y ensayo BETA de anulaciones;
  - excepción sobre el máximo del Trade-In;
  - G1/G2 de Trade-In, bloqueados por el contador;
  - GO de Caddy, del programador del resumen diario y del de copias;
  - el correo de copia en Configuración.

## 2026-12-06 — Parte de pago v2 · F (rama `feat/tradein-photos`, sobre E1 + master; sin fusionar ni desplegar)

- Fotos privadas del estado del equipo en el almacén de evidencias, sin EXIF/GPS, servidas sólo al personal; tomas
  requeridas (exigibles por política, apagada por omisión); fotos con identificador bloqueadas hasta D6. Migración
  `0212` (tras la 0211 de E1). Pendiente con GO: línea de cron de `purge_trade_in_photos`; ampliar el límite del proxy
  para esta ruta si 960 KB no basta.

## 2026-12-06 — Parte de pago v2 · E1 (rama `feat/tradein-engine-e1`, sobre D; sin fusionar ni desplegar)

- Preguntas numéricas, tope por regla, `carrier_lock`, precio que pide el cliente con la negociación congelada y
  opciones del equipo guardadas con foto verificada. Migración `0211` (aditiva, tras la 0210 del tarifario).
  La parte de pago sigue referencial. Sigue pendiente: excepción por encima del máximo (decisión del propietario).

## 2026-12-06 — R19 `6cc8080f` DESPLEGADA en prod-02 · esquema 0203 · primera boleta real B001-193 informada

- **Despliegue:** GO del propietario «GO despliegue 6cc8080 prod-02».
  - Cambio de contenedores a las 01:55 (Lima).
  - Respaldo previo `backups/db-20261206-015453.sql.gz`.
  - Migraciones 0202 y 0203 en 14,6 s.
  - Backend y frontend sanos.
- **Fiscal intacto:**
  - F001 → 62 y B001 → 194, sin comprobantes nuevos.
  - `fiscal_preflight --target production` en GO; `fiscal_submission_unknown` en 0.
  - Plan del resumen diario y simulación de copias: correctos. Bandeja de copias vacía.
- **Hallazgo — Caddy no se recreó.** El kit validó el Caddyfile pasando una ruta relativa a `docker run -v`, y Docker la rechaza.
  - Caddy sigue con el archivo anterior. La tienda funciona; sólo falta la ruta de 16 MiB para la evidencia de la revisión 1033.
  - `backups/release-r19/caddy_recreate_r19.sh` (ruta absoluta, preflight OK) espera «GO recreado Caddy R19 prod-02».
- **Primera boleta real (2026-12-05):** B001-193 (S/ 10).
  - RC-20261205-1, ticket 500000508764559, aceptado con código 0.
  - El portal de SUNAT la da por «informada».
  - F001-61 la emitió el personal y fue aceptada.
- **Pendiente con GO propio:**
  - «GO alta programador resumen diario prod-02» (23:30 Lima);
  - «GO alta programador copias fiscales prod-02»;
  - recreado de Caddy.
  
  Mientras no se instale el programador, el resumen diario se envía a mano.
- **Correo de copia:** `fiscal_copy_email` sin configurar todavía. Se escribe en Configuración; la decisión del propietario es el correo de la tienda.
- **Vuelta atrás:** sólo de código, a `release-6df349d`. La de esquema siempre se rechaza en producción, porque la credencial SUNAT tiene secretos.
- **Fusionado después de R19 (sin desplegar):**
  - #503 Trade-In PR B;
  - #506 registro de entrega.
- **En curso:**
  - #507 motor de anulaciones;
  - #509 Trade-In asistente;
  - pantalla de anulaciones;
  - Trade-In D y E1;
  - corrección de la galería de la tienda.

## 2026-12-05 — FISCAL-SUMMARY-AUTO: resumen diario programado (rama `feat/fiscal-summary-auto`, sin fusionar)

Estado: **PARCIAL**. El código está en la rama y no se ha desplegado. La línea del crontab está preparada y comentada.

- **Comando `fiscal_daily_summary_auto`:**
  - Recorre las empresas en SUNAT PRODUCCIÓN; las de BETA sólo con `--include-beta`.
  - Primero consulta los resúmenes que esperan en SUNAT.
  - Informa cada fecha dentro del plazo de 7 días, la más antigua primero.
  - Con `--sign-generated` firma las boletas pagadas que quedaron generadas, sin encolar el ticket de la impresora.
  - No reenvía lo incierto ni lo interrumpido: bloquea sólo esa fecha.
  - Lo vencido sólo lo avisa (código 5), y no reenvía boletas de un resumen rechazado.
- **Confirmación:** exige `FISCAL_SUMMARY_AUTO_ACK=resumen-diario-automatico-<slug>`, una por empresa.
- **Candado:** un candado de PostgreSQL por empresa, compartido con `fiscal_daily_summary`. Si está ocupado sale con 75.
- **Bitácora:** sin usuario, con `via: fiscal_daily_summary_auto`.
- **Avisos:** `ops_status` dice «ATENCIÓN resumen diario» si una boleta de producción lleva más de 25 h sin resumen aceptado, si hay boletas vencidas o si hay resúmenes inciertos o interrumpidos.
- **Pendiente:**
  - Fusionar.
  - Desplegar, con su GO.
  - **«GO alta programador resumen diario prod-02»** para instalar la línea `30 23 * * *` (prod-02 está en `-05`, verificado el 2026-12-05).
  - Procedimiento: `docs/runbook-resumen-diario.md` §7.
## 2026-12-05 — Parte de pago v2 · etiqueta «NO APTO PARA RECEPCIÓN», D1 del tarifario y desglose (rama `feat/tradein-tariff-ops`, sobre PR C; sin fusionar ni desplegar)

- Decisión del propietario: precios base por empresa (sin precio por sucursal en esta fase). Migración `0210`
  (aditiva). La parte de pago sigue referencial.
- Pendiente de decisión: excepción aprobada por encima del «precio máximo de compra» (hoy tope duro por
  configuración); el desglose en el papel del cliente (V7: hoy sólo el valor).

## 2026-12-05 (noche) — SUNAT PRODUCCIÓN ACTIVA · primera factura real F001-60 aceptada · punto de control fiscal

Esta entrada registra el estado real; no da por terminado nada que siga pendiente.

**Producción (prod-02, R18.1 `6df349dc`, esquema 0201)**
- **Cadena de activación**, cada paso con su GO del propietario:
  - 12:03: migración de las credenciales a G6.
  - 13:03: interruptor de producción encendido.
  - 13:05: versión de PRODUCCIÓN activada por el MASTER.
  - 14:03: interruptor G6 encendido.
  - 15:34: consola en PRODUCCIÓN, con el preflight de producción en GO.
- **Usuario SOL secundario el usuario secundario:** tiene los programas de envío del SEE. Credencial propia de la empresa, versión 4 activa.
- **Primera factura real, F001-60:**
  - Pedido #19, cliente con RUC, S/ 10.00, efectivo, Tienda principal.
  - Primer envío: `0102 / 401 Authentication Failed`. Causa: el campo Clave del ingreso web de SOL tiene `maxlength=12` y corta sin avisar, así que la clave guardada era más larga que la real.
  - La consulta de constancia (`0127`) confirmó que SUNAT no tenía el documento antes de reenviarlo.
  - **Aceptada** a las 17:01: código 0, CDR guardado.
  - El portal oficial de validez dice «comprobante de pago válido».
  - Siguientes números: F001-61 y B001-193.
- **Boletas: ninguna real todavía.** Falta una venta legítima y su GO. No hay ningún resumen diario.

**Fusionado en master (nada desplegado)**
- #496: aviso de producción sin el texto de «pruebas», y Clave SOL rechazada (401) en la consulta de constancia.
- #497: comando `fiscal_daily_summary` para el resumen diario. Un envío interrumpido o incierto nunca se reenvía; también aplica a las comunicaciones de baja.
- #498 (FISCAL-PDF-01): los descuentos se ven en A4, ticket de 80 mm y ESC/POS, tomados del XML firmado.
- #499: copia por correo de cada comprobante aceptado, con XML, PDF y CDR.
  - Destinatario cifrado por fila; panel de copias; migración `0203`.
  - Tarea programada preparada, **sin instalar**.
- #500: ADR de anulaciones y ajustes, con 15 preguntas abiertas para el propietario y el contador.
- #502: plazo de baja con los dos relojes; notas de crédito sólo con los motivos 01, 02 y 06; una sola nota total viva.
- #494: R18.1 y SUNAT-UNIFY.
- #501: ADR Trade-In v2.

**Implementado, parcial y pendiente**
| Tema | Estado |
|---|---|
| Factura real en producción | IMPLEMENTADO (F001-60 aceptada) |
| Boleta real y resumen diario | PENDIENTE: comando en master sin desplegar, falta venta y GO |
| Copia fiscal por correo | IMPLEMENTADO en master; falta desplegar, configurar el correo y dar el GO de la tarea programada |
| Descuentos en XML | IMPLEMENTADO |
| Descuentos en A4 y ticket | IMPLEMENTADO en master |
| Notas sobre boletas y baja de boletas | PENDIENTE (PR-5 y PR-6 del ADR) |
| Motor y pantalla de anulaciones | PENDIENTE (PR-2 y PR-3 del ADR) |
| Registro automático de la entrega (H3) | PENDIENTE (PR-4) |

## 2026-12-05 — SUNAT-UNIFY-01: una sola integración SUNAT (#495 fusionado `e354629f`, sin desplegar) · migración de credenciales ensayada
- Producción sigue en R18.1 `6df349dc`, esquema 0201, sana. Interruptores SUNAT y G6 apagados; 0 credenciales por
  empresa; series de producción F001=60, B001=193, FC01=1, FD01=1 sin usar.
- **Credenciales:** las de Configuración › Integraciones › SUNAT sirven para BETA y PRODUCCIÓN (comprobación de sólo
  lectura, 06:45). No hay que volver a escribirlas: el kit `backups/sunat-g6-import-r181/` las copia a borradores de
  black-dog-store con el código de R18.1 (ensayo sobre copia aislada PASS, 08:03).
- **Fuente definitiva** con G6 encendido: la versión propia y activa de la empresa; la consola queda como origen de la
  migración y respaldo sólo para la dueña de su RUC (ADR G6 §14).
- #495 (página unificada, importación desde el panel, vista de estado) en master; se desplegará en una release propia
  (puede ser R18.2 sin 0202) con su kit y su GO. No hace falta para activar SUNAT.
- **Siguiente GO:** «GO migración credenciales SUNAT black-dog-store incluye borrador de producción».

## 2026-12-04 noche — R18.1 `6df349dc` DESPLEGADA · BETA R18.1 completa (Resumen Diario aceptado) · series de producción creadas · NV-300 aplicado

- R18.1 (#493): el Resumen Diario declara la tasa del IGV; SUNAT BETA lo rechazaba con 2992. Desplegada 21:57 con su GO;
  R181POST sin fallos.
- Evidencia BETA R18.1: factura, NC, ND, Resumen Diario y Comunicación de Baja aceptados por SUNAT BETA real.
- Series de PRODUCCIÓN creadas desde la sesión MASTER del propietario: F001=60, B001=193, FC01=1, FD01=1.
- NV-300 aplicado: próxima nota de venta NV-000300.
- SUNAT producción sigue apagado; G6 apagado. Faltan los GO de credenciales, interruptores y consola.
## 2026-12-05 — Parte de pago v2 · PR C (rama `feat/tradein-wizard`, sobre PR B; sin fusionar ni desplegar)

- Asistente de inspección en 10 pasos con borradores, avance, chips de la caja y valor en vivo de la vista previa del
  servidor (docs/adr-trade-in-v2-cotizador.md §6). Sólo frontend. Pendiente: color con foto en «Configuración» (espera
  `device_options`, PR E1) y fotos de estado (PR F).

## 2026-12-05 — Parte de pago v2 · PR B (rama `feat/tradein-preview`, sin fusionar ni desplegar)

- Vista previa del valor de una evaluación sin escribir nada, etapas del propietario derivadas y clave de idempotencia
  en el alta de comprobaciones (docs/adr-trade-in-v2-cotizador.md §8, PR B). Sin migración. La parte de pago sigue
  siendo referencial: las guardas «no compra, no paga, no stock» siguen verdes.
- Desvío registrado del ADR §3.8: calculada con el equipo pendiente de verificación = «PENDIENTE DE INSPECCIÓN» (no
  «VALORADO»). La vista previa marca `unsaved_changes` cuando sus respuestas difieren de las guardadas.

## 2026-12-04 — SUNAT tras R18: evidencia BETA autorizada y programada · ensayo de activación · series F001=60 / B001=193 · #491 fusionado

- GO «GO evidencia BETA R18 copia aislada»: kit cambiado para no usar nunca el usuario SOL ni el certificado reales
  (credenciales de prueba de SUNAT y certificado desechable); evidencia cifrada; ejecución programada fuera de horas
  de venta. Resultado pendiente.
- Ensayo de activación sobre copia sin red preparado y programado (Docker rc=0). Hallazgo de R18: activar la consola en
  PRODUCCIÓN desde desactivada la deja abierta en el acto; por eso es el último paso (docs/sunat-series-g6-pausa-r18.md §4.1).
- Series: F001 desde 60, B001 desde 193, notas desde 1; NV-000300 espera su GO.
- #491 (proxy que rechaza el CONNECT = no enviado) fusionado `b7991a49`, sin desplegar.

## 2026-12-04 — CATALOG-VISUAL: auditoría del catálogo visual de equipos nuevos · #484 y #485 fusionados (`2b5f7fff`) · #489 abierto · nada desplegado

- Auditoría en `docs/auditoria-catalogo-visual-2026-12.md`: casi todo ya estaba implementado (Fase 1 y 1.2); se cierran
  sólo los huecos reales. Fuera de R18.
- #485 (FUSIONADO en `master` `2b5f7fff`, sin desplegar): los chips de color siguen la dimensión de color del servidor (rol `color` primero, D-PRC-8); deslizar la
  foto en táctil; E2E autocontenida `catalog-visual.spec.ts` (Chromium 5/5 y WebKit 5/5 en local) y workflow
  `E2E catalog visual`.
- #484 (FUSIONADO en `master` `2b5f7fff`, sin desplegar): `catalog_photo_inventory` y `backend/scripts/catalog_photo_inventory.sql`, inventario de fotos por
  modelo y acabado, de sólo lectura; pruebas de archivos maliciosos en la ruta de fotos por acabado.
- #489 (abierto, sobre `master` con #485): la portada del modelo sólo es pública con la licencia verificada (era la única foto
  de un equipo sin esa regla). Producción (lectura 2026-12-04): 52 modelos, 30 publicados, 205 acabados sin foto y 127
  portadas externas (95 del CDN de un fabricante); al desplegar #489 dejan de verse hasta reemplazarlas.
- Sigue `BLOCKED: LICENSING`: fotos autorizadas por color. El pedido de usar fotos de la web de Apple o de internet se
  rechazó (sin licencia); las pruebas usan sólo dibujos sintéticos generados en la corrida.
## 2026-12-04 — R18 `c1f76641` DESPLEGADA en prod-02 · migraciones 0200 y 0201 · R18POST sin fallos

- GO del propietario: «GO despliegue c1f7664 prod-02» (2026-12-04 03:12). Ejecutor: Claude (sesión principal), bajo el candado.
- Ensayo 2 sin fallos (00:48–01:26) y preflights OK (01:27–01:29). Despliegue 04:09:13–04:12:40: `D_DONE fails=0`;
  backup previo `backups/db-20261204-040958.sql.gz`; esquema `0201_fiscal_credential`; `fiscal_submission_unknown --mark`: 0.
- SUNAT sigue apagado: interruptores apagados, consola BETA desactivada, 0 credenciales por empresa, 0 permisos
  de credenciales concedidos. R18POST `fails=0` (segundo intento, tras corregir una sonda que escribía stock sin Kardex en la copia).
- Vuelta atrás sólo de código hacia R17 preparada (`rollback_r18_driver.sh`); fuera de un fallo del despliegue
  necesita su propio GO («GO vuelta atrás R18 a d950029 prod-02»); la de esquema, el suyo.

## 2026-12-04 — USED-DEVICES-FLOW: seminuevos · #486 fusionado en `master` (`a91951cf`) · SIN DESPLEGAR

- Auditoría en `docs/auditoria-seminuevos-2026-12.md`: ficha por equipo, inspección, publicación y fotos propias ya
  aplicadas por el servidor; ninguna regla de publicación era sólo de cliente.
- #486 fusionado (merge `a91951cf`), fuera de R18 (congelada en `c1f76641`). **No desplegado**: necesita su propio
  release y su GO. Sin migraciones.
- Hueco de servidor corregido: los textos que lee el comprador rechazan números con forma de IMEI (14–16 dígitos) y
  partes del IMEI o de la serie del propio equipo (`private_identifier`; umbrales por omisión 7/6, D-USED-6).
  `check_unit_public_texts` (sólo lectura, sólo ids) lista los textos ya guardados que no pasarían.
- Flujo en el teléfono: cámara, varias fotos (reintento sólo de las rechazadas), reducción en el teléfono a 2400 px,
  «Cambiar lado», guía opcional de fotos; la lista ya no reabre una ficha vieja. E2E `used-devices-flow.spec.ts`
  (Chromium y WebKit) y CI `e2e-used-devices.yml`.
- Plantillas de carga sin cambios de formato; aviso al kit `stockreal-preview-r17`: una fila con un IMEI en los
  textos para el comprador ahora es error de fila. Decisiones D-USED-1..6 pendientes.

## 2026-12-03 — SUNAT 1033: revisión administrativa · #483 fusionado en `master` (`0e0821dc`) · fuera de R18 · SIN DESPLEGAR

- Procedimiento aparte para un comprobante con código 1033 («registrado previamente con otros datos»): el MASTER
  registra la revisión hecha con el contador (resultado, contador, lo verificado en el portal de SUNAT, notas y
  evidencias privadas opcionales), con el identificador escrito como confirmación. Append-only; corregir es otra
  revisión. ADR: `docs/adr-fiscal-1033-review.md`.
- **No es veredicto fiscal**: no cambia el estado, no reenvía, no libera el número. El preflight de producción
  sigue en NO-GO y sólo muestra «revisado administrativamente» junto al comprobante.
- Migración `0202_fiscal_administrative_review` (sobre 0201): necesita su propio release, no entra en R18.
- Decisiones del propietario P1–P4 (2026-12-03) aplicadas: sin comprobante sustituto (procedimiento futuro
  descrito), ninguna revisión quita el NO-GO, historial completo sólo del MASTER (los demás, un resumen), evidencias
  sin borrado y con SHA-256 comprobado en cada descarga (plazo de conservación a validar por el contador).
- Toca `deploy/Caddyfile` (tope de 16 MiB para la ruta de registro): el release **recrea** el contenedor de Caddy y
  comprueba `@limit_fiscal_review` en el archivo en uso (trampa del bind mount de R4.5).
- Revisión independiente: auditoría sólo de plataforma (sin empresa en la fila), archivo ausente = fallo de
  integridad (409 auditado), trigger append-only en PostgreSQL y `bulk_create` rechazado.

## 2026-12-03 — R17 `d9500293` DESPLEGADA en prod-02 · sin migraciones · R17POST sin fallos

- GO del propietario: «GO despliegue d950029 prod-02» (2026-12-03). Ejecutor: Claude (sesión principal), bajo el candado (`LOCK_TAKEN`/`LOCK_RELEASED rc=0`).
- Preflights repetidos antes de lanzar (16:01:55–16:03:44): `PREFLIGHT OK` y `ROLLBACK PREFLIGHT OK`.
- Despliegue lanzado 16:09:00, fin 16:11:41: `D_DONE fails=0`. Backup previo `backups/db-20261203-160939.sql.gz`. Plan de migración
  vacío; esquema sigue en `0199_trade_in_quote_print`; postura fiscal igual (SUNAT producción apagado).
- R17POST 16:12–16:19: `R17POST_DONE fails=0` (sondas R14–R17, simulación de stock 19/19, humo, escaneo, proveedores).
- No concede capacidades de parte de pago ni instala el cron `expire_trade_in_quotes` (cada uno con su propio GO).
- Vuelta atrás sólo de código hacia R16 preparada (`rollback_r17_code.sh`). El kit de stock real R16 queda obsoleto.

## 2026-12-03 — Decisiones definitivas G6 + C3b registradas · R18 en preparación · nada fusionado ni desplegado

- Decisiones del propietario (2026-11-30) P1–P7 de G6 y ambiente explícito de C3b, en `docs/NEXT_ACTION.md`.
- Producción comprobada sólo con lecturas (2026-11-30 y 2026-12-03): R16 `fc8a9384` sana, esquema
  `0199_trade_in_quote_print`, candado libre; imágenes `rc-d950029` de R17 presentes; R17 sigue esperando
  «GO despliegue d950029 prod-02».
- Auditoría de RUC (P6), sólo lectura (2026-11-30): una empresa con RUC, ningún duplicado.
- PR abiertos para R18 (ninguno fusionado): #476 C3b, #467 G5 (migración 0200), #478 G6-1 (migración 0201, interruptor
  apagado). Diseño G6-2 en #479 (no entra en R18).

## 2026-11-30 — SUNAT G6-1 · credenciales SUNAT por empresa · PR abierto, sin fusionar ni desplegar · migración 0201

Decisión del propietario D2. ADR: `docs/adr-g6-fiscal-credentials-per-company.md`. **PARCIAL**: la fase G6-1 está en
rama, con el interruptor **apagado por defecto**; nada se activó, no se tocó producción, no se llamó a SUNAT y no se
copió ninguna credencial real.
- Modelo `FiscalCredential` (migración `0201_fiscal_credential`, aditiva; 0200 queda para #467): una fila por versión de
  la identidad SUNAT de una empresa y ambiente, con la Clave SOL y el PKCS#12 sellados con `APP_CONFIG_ENCRYPTION_KEY`
  y atados a su fila. Rotación con historial; una versión reemplazada o revocada pierde sus secretos (restricción de base
  de datos). La reversa se niega mientras quede una credencial con secretos.
- Interruptor de instalación `FISCAL_COMPANY_CREDENTIALS_ENABLED` (0). Apagado: `resolve_credentials` hace lo de
  siempre. Encendido: cada empresa con su versión activa del ambiente (el del documento al enviar o consultar); las de la
  instalación, sólo de respaldo para la única empresa activa con su RUC, y ese RUC no se asigna ni se quita.
- Panel `/admin/settings/fiscal-credentials` y API `admin/fiscal-credentials/`: secretos sólo de escritura, usuario
  enmascarado, comprobación local sin red, activar/revocar con texto, «Probar conexión con SUNAT» deshabilitado.
  Capacidades de concesión explícita `sales.fiscal.credentials.view` y `.manage`; PRODUCCIÓN, sólo el MASTER y sólo para
  la emisora de la consola. Auditoría de cada cambio y negativa.
- `manage.py fiscal_credentials_from_installation`: ensayo por defecto; con `--apply --confirm "MIGRAR <RUC>"` crea sólo
  un BORRADOR para la empresa dueña del RUC. `reseal_integration_secrets` también vuelve a sellar estas credenciales.
- Release propia (no R17), con su SHA, kit y ensayo. Decisiones P1–P7 del propietario (2026-11-30) en el ADR §9.

## 2026-11-30 — SUNAT C3b, primera parte: guardas de ambiente · PR abierto, sin fusionar ni desplegar · sin migraciones

Una venta de caja o una conversión de cotización no emite nunca un comprobante en un ambiente de SUNAT distinto del que
confirmó quien cobra. No activa nada: `FISCAL_PRODUCTION_ENABLED` sigue apagado y la consola sigue en BETA.
- La caja **fija** el ambiente al empezar el cobro y el comprobante sale en ése o no sale. Un cambio de la consola en
  cualquier sentido (BETA→PRODUCCIÓN o PRODUCCIÓN→BETA) entre la confirmación y el documento responde 409
  `environment_changed` y no escribe nada: ni venta, ni número, ni stock. Antes, sin `expected_environment`, el
  documento salía en el ambiente de la serie que tocara.
- Un ambiente que el servidor no puede decidir (producción elegida y no disponible) es una negativa clara (400), no un 500.
  Con G6 (#478) fusionado, la caja, la conversión, «Emitir» y las notas fijan el ambiente de las credenciales
  (`credentials['environment']`, una sola lectura): nunca se gasta un correlativo con credenciales de otro ambiente.
- «Emitir» sobre un pedido ya pagado (`POST admin/orders/<id>/fiscal-document/`) fija el ambiente igual: un cambio antes de
  reservar la serie es 409 auditado.
- Decisión del propietario D1 (2026-11-30): antes de «Preparar» la pantalla muestra el emisor (razón social y nombre
  comercial), RUC, ambiente, tipo, serie y si se puede emitir (`GET admin/orders/<id>/fiscal-document/context/`, sólo lectura, sin secretos, con
  `sales.fiscal.issue` y dentro de la empresa). En BETA dice que no tiene validez tributaria; en PRODUCCIÓN exige marcar
  la confirmación de emisión real. El servidor exige `expected_environment` y, en producción, `confirm_real_emission`
  para un documento nuevo (409 `environment_changed` / `production_confirmation_required`, auditados); firmar o
  reintentar uno existente no pide nada y devuelve el mismo documento, salvo que la pantalla diga otro ambiente que el
  del documento ya creado (409).
- Decisiones definitivas del propietario (2026-11-30): toda emisión NUEVA (caja, conversión, «Emitir») dice el ambiente,
  también en BETA: sin él, 409 `environment_missing` (ya no se fija BETA en silencio). La app móvil v1 sigue con su nota
  interna y no emite boleta ni factura sin ambiente. En PRODUCCIÓN la caja y la conversión también exigen
  `confirm_real_emission` (409 `production_confirmation_required`), con empresa, RUC, tipo y serie a la vista.
- Revisión 2: el ambiente se relee con la serie bloqueada al reservar el correlativo, un cambio de consola espera a las
  emisiones en curso (y ellas a él) con un candado del ambiente, y un documento de otro ambiente nunca se entrega ni se
  firma bajo un clic que confirmó otro. Códigos y cuerpos en `docs/sunat-estado-2026-11.md` §6.3.
- Decisión D3: pruebas de navegador `frontend/e2e/fiscal-env.spec.ts` (Chromium y WebKit, 5 escenarios: caja,
  cotizaciones y «Emitir» en los dos sentidos, otra empresa, correlativos y ningún envío) y trabajo de CI
  `e2e-fiscal-env.yml` con base desechable y Django detrás de un proxy inexistente: nada puede llegar a SUNAT.
- La conversión de cotizaciones manda `expected_environment` y sigue las reglas de la caja: una conversión con
  comprobante que no lo dice se niega, en BETA y en PRODUCCIÓN.
- Cada negativa por ambiente queda en la bitácora de la empresa (`fiscal_issue_refused`, motivo `environment_changed`),
  sin secretos.
- La caja y el diálogo de conversión muestran el ambiente nuevo (también en el texto de cada opción) y cobran sólo si se
  vuelve a pulsar, con la misma clave.
- Se mantiene: un reintento con la misma clave devuelve la venta ya hecha, sin otro documento; numeración propia por
  ambiente; otra empresa no recibe documento ni número de la consola ajena (con una sola Clave SOL, falla cerrado).
- Pruebas: `store/test_sunat_c3b_env_guard.py`, `test_sunat_c3b_order_issue.py`, `test_sunat_c3b_explicit_env.py`,
  `test_sunat_c3b_review2.py` y `test_sunat_c3b_review3.py`, con carreras reales de dos conexiones en PostgreSQL
  (cambio de ambiente, pausa y apagado por la consola real, candado de la consola); frontend
  `pos-environment-changed.test.ts`, `pos-environment-refusal.test.tsx`, `sales-quotes.test.tsx` y
  `fiscal-document-panel.test.tsx`; Playwright arriba.
- Revisión 3: la pausa y el apagado también se releen bajo el candado (`issuing_paused`, `issuing_unavailable`); la
  consola no hace cola tras una venta lenta (409 «reintenta», auditado); tras un 409 de ambiente la confirmación de
  emisión real no se puede marcar hasta tener el emisor y la serie nuevos.
- Queda para la siguiente parte de C3b: envío programado y Resumen Diario con alertas. Las notas de crédito y débito
  entran en esta (candado, pausa, apagado y ambiente). #467 (G5) y #478 (G6-1) están fusionados e integrados; fuera:
  G6-2 y `AddressTypeCode`.

## 2026-11-30 — R17 candidata `d9500293` ENSAYADA en prod-02 · sin migraciones · NO desplegada (espera «GO despliegue d950029 prod-02»)

- Autorización del propietario (2026-11-30): compilar y ensayar R17 sobre copias aisladas; no autoriza desplegar.
- Contenido: parte de pago fases 5c, 6, 7 y 8 (#469, #471–#474). R16..R17 = 69 archivos; ninguna migración, nada en
  `deploy/`, compose ni archivos de compilación. Esquema sigue en `0199_trade_in_quote_print`.
- Imágenes `rc-d950029` (backend `8093e588…`, frontend `4f8b0c13…`), compiladas bajo el candado sin tocar `latest` ni
  `release-fc8a938`; ids fijados con `pin_r17.sh --from-docker`. Kit `backups/release-r17/` con MANIFEST verificado.
- Ensayo 13:11–13:42 (Lima): `R17_REHEARSAL_DONE fails=0`. Plan de migración vacío con los dos códigos; 568 pruebas
  focales en la imagen OK; sondas R14–R17; simulación de stock 19/19; vuelta atrás sólo de código a R16 sobre la misma
  copia; datos escritos por R17 leídos e impresos por R16; copia de identidad igual al principio y al final (154
  tablas, 3745 filas); Kardex sin cadenas rotas.
- Preflights de sólo lectura: `PREFLIGHT OK` (plan vacío, `makemigrations --check` sin cambios) y
  `ROLLBACK PREFLIGHT OK` (destino `release-fc8a938`).
- Producción sin cambios: R16 `fc8a9384`, mismas imágenes, candado libre.

## 2026-11-30 — Vista previa de stock real adaptada a R16 · ensayada con archivos sintéticos · sin registrar stock

- Kit `backups/stockreal-preview-r16/` (acepta sólo R16 `fc8a9384`). Nuevas comprobaciones: EID rechazado como serie,
  coincidencia con comprobaciones de parte de pago abiertas, sucursal de otra empresa, duplicados dentro de un archivo,
  variantes «Sólo stock interno», cadenas de Kardex antes y después, enmascarado de identificadores.
- `validate_r16_synth.sh` en prod-02 (2026-11-30 13:04–13:06): `VALIDATE_DONE mismatches=0` en 9 corridas (6 rechazos
  antes de cualquier backup, inventario inicial limpio, todos los errores sembrados detectados, inventario existente);
  producción sin cambios en cada corrida.
- Para cargar stock real siguen haciendo falta los archivos del propietario, la aprobación del informe y
  «GO carga stock real prod-02». Si se despliega R17, el kit hay que readaptarlo.

## 2026-11-30 — SUNAT C3b (primera parte) · guarda del ambiente fiscal · PR #476 abierto, sin fusionar · fuera de R17

- Caja (web y v1), conversión de cotizaciones y «Emitir» de un pedido pagado fijan el ambiente al empezar; un cambio
  BETA↔PRODUCCIÓN a mitad de la operación responde 409 `environment_changed`, deshace todo (sin pedido, número ni
  stock) y queda auditado (`fiscal_issue_refused`). Probado con dos conexiones reales en PostgreSQL.
- Sin migraciones; interruptores de producción siguen apagados. No se fusiona mientras R17 esté pendiente; irá en R18
  (decisiones D4/D5 del propietario, 2026-11-30), después de las pruebas de navegador (D3) y de la confirmación del
  ambiente en «Emitir» (D1).

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 8 · en `master` (#473), sin desplegar (candidata R17) · sin migraciones

Pruebas de punta a punta de la parte de pago (`frontend/e2e/trade-in.spec.ts`, Playwright, sin simulaciones). La
siembra crea dos empresas nuevas, usuarios con capacidades explícitas e IMEI de prueba (prefijo «00» de la GSMA, Luhn
válido); todo lo de parte de pago pasa por los servicios de la aplicación. Siete escenarios (A–G):
- A: valorizar → cotizar → quien valorizó no aprueba aunque tenga el permiso (`own_change`) → aprueba otra persona →
  emitir → imprimir y reimprimir (la misma clave de idempotencia da un solo trabajo; el PDF sale idéntico byte a byte)
  → página pública y su respuesta de la API sin importes, token alterado y revisión reemplazada;
- B: NO ELEGIBLE por bloqueo; C: VENCIDA derivada antes del cron; D: 403 sin la capacidad; E: 404 entre empresas;
- F: 320 px en los cinco pasos; G: las pantallas de la fase 6.

7/7 en Chromium y en WebKit, en local y con la receta del CI. Primer trabajo de CI que corre Playwright
(`e2e-trade-in.yml`): PostgreSQL desechable migrado desde cero, Next en modo producción, los dos navegadores. Lo demás
de la suite sigue siendo manual (AGENTS.md §6). No se encontró ningún defecto de la aplicación. Observación: con el
build de producción, WebKit informa como error de la página las precargas de Next que cancela una navegación; la
prueba deja fuera sólo ese mensaje exacto.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 7 · en `master` (#472), sin desplegar (candidata R17) · sin migraciones

Evaluación guiada y cotizaciones de recepción en el panel (`docs/adr-trade-in-valuation.md` §8, puntos 4–5).
`/admin/trade-in/assessments/new` (`sales.tradein.value`) en cinco pasos para móvil: identificación (selector de equipos
con `products.view` o búsqueda en el tarifario; `tariff_ambiguous` y `tariff_missing` explicados; IMEI 1/2 y serie
validados y enmascarados al salir del campo; «sin IMEI» pide la serie), procedencia y seguridad (cliente, bloqueos uno por
uno, verificación asistida en la fuente oficial en pestaña nueva; un bloqueo termina en NO ELEGIBLE sin importes),
checklist técnico, resumen del cálculo (aplicadas, suprimidas, topes, ajuste con motivo, diferencia que no es un
descuento) y revisión (aprobar, generar, emitir, imprimir). `/admin/trade-in/quotes` y su detalle (`sales.tradein.view`):
por estado con «Vencida» derivada, revisiones, reimpresión de la revisión exacta con `Idempotency-Key`, revisar y enlace
público de una revisión emitida. Backend sólo de lectura: contexto de la evaluación, elecciones del tarifario sin
precios, `actions.quote`, `quote`, `public_url` y revisiones con estado efectivo; tres pantallas en H412b. PARCIAL frente
al ADR: sin campo de procedencia, notas por respuesta ni fotos (el backend de la fase 4 no los tiene; las fotos con
identificadores esperan D6) y sin enlazar una cotización de venta como destino. No recibe, compra, paga ni acredita.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 5c · en `master` (#471), sin desplegar (candidata R17) · sin migraciones

Enlace público de la cotización de recepción (`docs/adr-trade-in-valuation.md` §9): `GET /api/trade-in/status/<token>/`
sin sesión y página `/cotizacion-equipo/<token>`. El token sale de `public_uid` (5a) con una clave derivada propia y no
se guarda. Sólo una revisión emitida tiene página; dice empresa, número-revisión, estado (vigente, vencida derivada,
reemplazada, aceptada, no aceptada) y vigencia, sin importes, equipo, identificadores ni cliente. Todo lo demás, el
mismo 404. Límite por dirección (30/min), `no-store`, `no-referrer`, `noindex` y sin medición. Los papeles A4, 80 mm y
ESC/POS ganan el QR de su revisión (los de la 5b, en producción con R16, aún no lo llevan). Para el propietario:
mostrar el número-revisión (lo pide el ADR) y no mostrar importes son decisiones reversibles. No recibe, compra, paga
ni acredita.

## 2026-11-29 (mañana) — R16 `fc8a9384` DESPLEGADA en prod-02 · migraciones `0194`–`0199` · SUNAT producción sigue sin activar

Con el GO del propietario «GO despliegue fc8a938 prod-02» para ese SHA (dado por escrito antes del ensayo y condicionado a él; usado sólo tras cumplirse sus condiciones), entre las 09:08 y las 09:11 (Lima). R16 es
`master` tras #468: parte de pago fases 1–5b (#457, #462–#466: tarifario, reglas, elegibilidad, evaluación,
cotización de recepción de 96 h, ticket 80 mm/A4/ESC-POS con QR) y SUNAT C3a (#468: modo producción de la consola
detrás de `FISCAL_PRODUCTION_ENABLED` y `FISCAL_CONSULT_ENABLED`, apagados). Backup previo `db-20261129-090851`;
migraciones aplicadas al primer intento (39 s); imágenes ensayadas; datos, Kardex (52 líneas, 14 cadenas, 0
rupturas), sellos de las 7 notas e IMEI de #22/#23 idénticos; Caddy, CRM, crontab y enrutamiento sin cambios.
Verificación posterior `R16POST_DONE fails=0`. Nadie tiene capacidades de parte de pago y el cron
`expire_trade_in_quotes` no está instalado. SUNAT: consola en BETA, `FISCAL_PRODUCTION_ENABLED` y `FISCAL_CONSULT_ENABLED` ausentes (apagados), 0 series y 0
comprobantes de producción; el diagnóstico de producción da NO-GO por el interruptor, la consulta de CDR y la falta
de serie de factura de producción. Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-29 — TRADE-IN VALUATION PRO · Fase 6 · en `master` (#469, `2766bb2b`), sin desplegar (candidata R17) · sin migraciones

Pantallas del panel «Parte de pago» (`docs/adr-trade-in-valuation.md` §8, puntos 1–3): tarifario
(`/admin/trade-in/tariff`: búsqueda y filtros, insignias, ficha con historial, proponer, aprobar, rechazar, retirar,
desactivar y reactivar según `actions`, exportar e importar Excel con vista previa), reglas (`/admin/trade-in/rules`:
grupos, preguntas, borrador, proponer, aprobar y «Probar un caso») y configuración (`/admin/trade-in/settings`:
política y fuentes de verificación). Entrada de menú con cualquier `sales.tradein.*`; las tres pantallas declaradas en
H412b. El backend sólo gana la bandera `can` en las lecturas de política, fuentes, grupos y preguntas. Fuera de esta
fase: enlazar una entrada con un modelo del catálogo desde el panel, evaluación guiada y cotizaciones (fase 7). No
recibe, compra, paga ni acredita.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 5b · en producción con R16 `fc8a9384`, 2026-11-29 · migración `0199_trade_in_quote_print`

Papeles de la cotización de recepción (#466): A4, ticket de 80 mm y ESC-POS con QR, cola de impresión con
reimpresión de la revisión exacta, guarda de vuelta atrás y comando `cancel_trade_in_quote_print_jobs`. Sin datos del
cliente en los papeles. No recibe, compra, paga ni acredita.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 5a · en producción con R16 `fc8a9384`, 2026-11-29 · migración `0198_trade_in_quote`

Cotización de recepción con estados, revisiones, aprobación (también propia con motivo), emisión con vencimiento
exacto de 96 h por omisión y cron de vencidas (`docs/adr-trade-in-valuation.md` §3.5, §5.3). Sólo backend. Ticket y
PDF llegaron en la fase 5b (#466); el enlace público es la 5c, pendiente. No recibe, compra, paga ni acredita.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 4 · en producción con R16 `fc8a9384`, 2026-11-29 · migración `0197_trade_in_assessment`

Evaluación y cálculo (`docs/adr-trade-in-valuation.md` §5–§6, §8.1): del selector al tarifario, respuestas, cálculo
congelado con el veredicto de seguridad primero, ajuste con motivo y aprobación por otra persona que rechaza un
cálculo desfasado. Sólo backend; sin fotos (D6) y sin cotización (fase 5). No recibe, compra, paga ni acredita.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 3 · en producción con R16 `fc8a9384`, 2026-11-29 · migración `0196_trade_in_eligibility`

Elegibilidad de seguridad y verificación asistida de identidad (`docs/adr-trade-in-valuation.md` §3.3, §5.2): bloqueos
con mínimo obligatorio, registros manuales de consulta en fuentes oficiales de la empresa (sin API ni scraping),
identificadores sólo como resumen con clave y últimos 4, duplicados contra el stock y comprobaciones de la misma
empresa, capacidades `sales.tradein.view` / `value` de concesión explícita. Sólo backend; sin fotos hasta D6. No recibe,
compra, paga ni acredita equipos.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 2 · en producción con R16 `fc8a9384`, 2026-11-29 · migración `0195_trade_in_rules`

Reglas de valorización por empresa sobre el tarifario de la fase 1 (`docs/adr-trade-in-valuation.md` §3.2 y §6):
grupos y preguntas de la empresa, versiones del conjunto con instantánea congelada y aprobación por otra persona, y el
cálculo puro (reglas de estado siempre, una de importe por pregunta, sin doble penalización, topes, nunca negativo,
NO ELEGIBLE sin valor). Sólo backend; las pantallas son la fase 6. No compra, no paga, no acredita ni recibe equipos.

## 2026-11-27 — TRADE-IN VALUATION PRO · Fase 1 · en producción con R16 `fc8a9384`, 2026-11-29 · migración `0194_trade_in_tariff`

Tarifario de recepción de equipos usados por empresa (diseño en `docs/adr-trade-in-valuation.md`, PR propio): entradas
con versiones de sólo añadir, cinco importes Decimal, vigencia en el calendario de la empresa, aprobación de cambios
relevantes con capacidades de concesión explícita (`sales.tradein.tariff.*`, nadie las recibe por defecto: D7),
aislamiento entre empresas, auditoría con empresa y Excel en los dos sentidos. Sólo backend: no hay pantalla todavía
(fase 6). No compra, no paga, no acredita ni recibe equipos: D1–D12 siguen bloqueando la liquidación real.

## 2026-11-27 (madrugada) — R15 `af23e3b1` DESPLEGADA en prod-02

Con el GO exacto del propietario, entre las 02:51 y las 02:52 (Lima): sólo código, sin migraciones, imágenes ensayadas, backup previo `db-20261127-025123`. Datos y Kardex idénticos, #22/#23 siguen exigiendo IMEI, 0 errores, Caddy, CRM, SUNAT y crontab sin cambios. La verificación posterior sobre copias aisladas salió sin fallos (`R15POST_DONE fails=0`). Queda cerrado el hueco de «lleva IMEI» y disponible «Ingreso de inventario existente». Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-27 — (Histórico) R15 `af23e3b1` ensayada; espera «GO despliegue af23e3b prod-02»

`master` `af23e3b1` reúne #443 («Ingreso de inventario existente»), #444 (protección de «lleva IMEI», que cierra el hueco que hoy existe en producción), #445 y #447. Es una release sólo de código, sin migraciones. El ensayo sobre una copia aislada y reciente de producción terminó sin fallos: los datos son idénticos con los dos códigos, 368 pruebas en la imagen, sondas de R14 y R15 OK, simulación 19/19 y vuelta atrás a R14 ensayada. Las comprobaciones previas en producción salieron OK. Producción sigue en R14, sana. Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-26 (tarde) — R14 `c176bfea` DESPLEGADA en prod-02; IMEI de #22/#23 y sellos de las 7 notas aplicados

Los tres GO exactos del propietario, en su orden, entre las 16:48 y las 16:53 (Lima), cada uno bajo el candado con backup previo y diff esperado: «lleva IMEI» en #22 y #23 (0 equipos), sellos de generación de las 7 notas desde `db-20261121-222417` (5 y 7 en NULL) y el despliegue de R14 con la migración 0193 (7,4 s, primer intento). Producción sana: Kardex idéntico, 0 errores, Caddy, CRM y crontab sin cambios. La verificación posterior sobre copias aisladas salió sin fallos: el escaneo escribe una línea de Kardex (`purchase_entry`) por equipo y ningún documento de compra, deuda ni pago, la lista de WhatsApp sólo crea las variantes que faltan y ningún equipo comparte identificador. La vista previa del stock real ya funciona con R14 y lista los estantes cerrados para inventario inicial. Hueco conocido, ya existía antes de R14: con sólo `inventory.adjust` se puede apagar «lleva IMEI» quitando la serialización a un producto sin stock (corregido en `master` por #444; entra con R15 `af23e3b`). Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-26 — (Histórico, superado por la entrada de la tarde) Release comercial unificada R14 `c176bfea` ensayada; esperaba «GO despliegue c176bfe prod-02»

`master` `c176bfea` reúne #432, #434 (migración `0193`), #435, SCAN-TO-STOCK-01 (#437) y SELECTOR-UX-01 (#438–#440). El ensayo sobre una copia aislada y reciente de producción terminó sin fallos: datos históricos, Kardex y notas idénticos; sólo `store_bulkimportjob` gana tres columnas; 646 pruebas en la imagen, humo 32/32, simulación 19/19, 75 sondas R14; vuelta atrás de código y de esquema ensayadas. Preflights en producción OK el 2026-11-26 (sólo lectura). Producción sigue en R13.2, sana. Los kits de las 7 notas (R13.1 o R13.2), de #22/#23 (sólo R13.2) y la vista previa del stock real no aceptan R14: correrlos antes o reapuntarlos y reensayarlos. Desde R14, ninguna puerta de entrada acepta una serie que sea el IMEI de otro equipo vivo. Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-25 — R13.2 `c8a43215` DESPLEGADA en prod-02; cron, normalización, muestras 167 y producto 12 aplicados

Los cinco GO exactos del propietario, en su orden, entre las 10:28 y las 10:52 (Lima), cada uno bajo el candado con backup previo y diff esperado. En las muestras el kit imprimió `EXPECTED_DIFF NO`: además de lo esperado cambió `FinanceReminderPolicy.last_run_at` (1 fila), que el ejecutor revisó y atribuyó a la tarea de finanzas de las 10:30 (el kit no toca finanzas). Producción sana, 0 errores, Caddy y CRM sin cambios. Pendientes con su propio GO: sellos de las 7 notas (kit 72/72), «lleva IMEI» en #22/#23 (kit 119/119) y la carga del stock real. En desarrollo: #435 fusionado (auditoría «sin IMEI» de la propuesta), #434 aprobación de precios y garantías en cargas (0193, en revisión). Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-25 — R13.2 · cierre productivo controlado: todo preparado, producción SIN CAMBIOS (R13.1 `bf6a3307`)

Ninguna escritura sobre datos ni código de producción: el mensaje del propietario no concedió GO. En `backups/` de prod-02 sí se escribieron backups, manifiestos y logs de los ensayos. Preparado y ensayado:
- **R13.2 `c8a43215`** reconfirmada (imágenes del SHA exacto, sin migraciones ni cambios de infraestructura, humo 32/32, simulación 19/19, IMEI protegidos, reimpresión de sólo lectura, vuelta atrás; `backups/release-r132/r132-rehearsal.log`); espera «GO despliegue c8a4321 prod-02», después de los cuatro GO de datos.
- **Siete notas, fuente `db-20261121-222417`** (elegida por el propietario): kit nuevo `backups/release-notes7b/`, encuesta limpia (sólo cambia `pdf_generated_at`; notas 5 y 7 → NULL), ensayo 72/72; espera «GO restaurar sellos 7 notas prod-02 fuente 222417».
- **Stock real:** proceso final documentado (`docs/carga-stock-real.md` §11.0) y kit de vista previa en copia aislada `backups/stockreal-preview/`, revisado y validado en el servidor con archivos sintéticos. Espera los archivos del propietario, su aprobación del informe y «GO carga stock real prod-02».
- #432 (fusionado `94b0fb39`, sin desplegar): la garantía de un seminuevo exige `products.manage` en todas las puertas (carga Excel, registrar, recepción del proveedor).

Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-24 — R13.1 `bf6a3307` DESPLEGADA en prod-02; cron y kits de datos detenidos por sus guardas

R13.1 desplegada a las 18:05 (Lima) con el GO exacto: sólo código, huellas idénticas, todo verde. El cron de cotizaciones y la normalización se detuvieron sin escribir nada (una guarda del `C=` del crontab y un fallo de shell en `backup()` del kit); kits corregidos y a la espera de reconfirmación. Muestras 167 y producto 12 no se ejecutaron. Después se fusionaron #426, #427 y #428 en `master` `b8610b07` (no desplegados). Detalle en `docs/NEXT_ACTION.md`.

## 2026-11-24 — POST-R13: sistema listo para recibir el inventario real (en `master` `bf6a3307`, sin desplegar)

#420–#423 fusionados. Simulación del stock real 13/13 en CI, en local y sobre una copia aislada de producción. Candidata R13.1 `bf6a3307` (sólo código) ensayada; espera «GO despliegue bf6a330 prod-02». Kits de cron, normalización, muestras y producto 12 reensayados sobre R13. Detalle y GO en `docs/NEXT_ACTION.md`.

## 2026-11-24 — STOCK-REAL-READY (#421, fusionado `d0da5591`)

Auditoría de los importadores desplegados en la R13 y simulación completa de la carga del stock real. Sin migraciones.

- **Columnas:** las dos plantillas ya cubren todo lo que pidió el propietario y puede venir de un Excel. Lo que no
  puede venir de un Excel está fuera por regla: inspección, publicación y fotos, que se hacen después en la ficha de
  cada seminuevo. Falta una decisión del propietario: la plantilla de nuevos no lleva «Precio de venta», porque el
  equipo nuevo se vende al precio de su variante.
- **Simulación:** `store.test_stock_real_simulation` recorre 13 escenarios con las vistas y los permisos reales, y
  compara el stock y el Kardex antes y después de cada uno. El motor es portátil: el mismo código corre con
  `manage.py shell` sobre una copia aislada, sin dejar rastro.
- **Plantilla:** la fila de ejemplo lleva ahora un IMEI sintético evidente (`350000000000006`).
- **Hallazgos:** un equipo dado de baja conserva su IMEI (sólo «Anulado» lo libera). La exportación de equipos sale
  en el formato combinado, no en el de las plantillas de stock, y con el IMEI completo.

## 2026-11-24 — RELEASE R13 `f47bd477` DESPLEGADA en prod-02

Desplegada con el GO exacto del propietario entre las 14:05 y las 14:07 (Lima). El esquema pasa a `0192_unit_photo_provenance`, en 31 s de migración y sin esperas.

Los datos históricos quedan idénticos y todas las comprobaciones posteriores salieron en verde. El único seminuevo sigue en stock, pero deja la web hasta que alguien lo inspeccione y lo publique. Caddy, el CRM y el crontab no se tocaron.

Pendiente, cada paso con su GO: el cron `expire_sales_quotes`, la publicación del seminuevo y la carga del stock real. El detalle está en `docs/NEXT_ACTION.md`.

## 2026-11-25 — RELEASE R13 `f47bd477` preparada y ensayada (sin desplegar)

La release incluye las olas 1 a 3 del plan comercial más las guardas de reversión (#417), con las migraciones `0187`–`0192`.

El ensayo sobre una copia aislada de producción salió en verde: datos históricos idénticos, 20/20 pruebas funcionales, 441 pruebas en la imagen y vuelta atrás sólo de código correcta. La reversión del esquema con tickets de cotización se niega sin deshacer nada.

El detalle y el GO están en `docs/NEXT_ACTION.md`. Producción sigue sin cambios.

## 2026-11-25 — PLAN MAESTRO COMERCIAL · Olas 2 y 3 cerradas en `master` (sin desplegar)

Las olas 2 y 3 están fusionadas en `master` y producción sigue sin cambios (`16189e4`, esquema `0186`). La tabla de PR, SHA y migraciones está en `docs/NEXT_ACTION.md`.

- Las migraciones nuevas, en cadena lineal y todas aditivas, van de la `0187_used_unit_readiness` a la `0192_unit_photo_provenance`.
- **Carga del stock real:** lista y probada con datos sintéticos (plantillas, inventario inicial por tandas, conciliación y anulación por lote). Falta recibir los archivos reales y el GO.
- **Experiencia visual tipo Apple Store: no terminada.** Faltan las fotos autorizadas de modelos y acabados y las fotos confirmadas de los seminuevos.
- Pasada de Playwright sobre `master` (2026-11-25): los fallos atribuibles a la ola 1 eran especificaciones o datos de prueba y se corrigieron (#412). La deuda del entorno E2E está documentada en `AGENTS.md` §6.
- El siguiente paso es ensayar la release candidata sobre una copia aislada de producción.

## 2026-11-24 — UNIT-PHOTO-02 · PARCIAL (rama `feat/unit-photo-02`, sin PR, sin fusionar ni desplegar) · migración `0192_unit_photo_provenance` (sobre `0190_supplier_margin`)

Fotos reales de cada seminuevo. Sólo en la rama.

- **Regla del propietario:** la foto de un seminuevo es del equipo EXACTO; nunca una genérica presentada como el equipo. Una foto cuenta (web, publicación, carrito, pedido) sólo si está **confirmada** («Confirmo que esta foto es de este equipo exacto») y su archivo es una **foto propia de la misma empresa con la licencia verificada**. La confirmación ES la verificación: marca el archivo `own_photo` + verificado por la misma persona (`finish_media.apply_provenance`), auditado con la empresa. Retirarla retira las dos cosas. Una sola definición: `unit_media.public_photos_q`, leída por `used_unit_services.real_photos` / `real_photos_q` / `used_unit_publish_blockers`.
- **Publicar sin foto real:** 409 con `no_photo` (ninguna foto) o `photo_not_attested` (fotos sin confirmar). Un equipo publicado cuyas fotos dejan de estar confirmadas sale de la web en el acto, sin despublicarse.
- **Modelo (0192, aditiva):** `UnitPhoto.view` (principal, frontal, posterior, laterales, bordes, defecto, otra), `defect_note` (obligatoria en un defecto), `is_primary` (una por equipo: índice único parcial), `attested_by`/`attested_at`. La migración marca como principal la primera foto de cada equipo y no confirma ninguna.
- **API (`/api/admin/inventory/units/<id>/photos/…`):** subir con su lado (`inventory.adjust`), editar lado/principal (PATCH), `order/`, reemplazar por la misma ruta de subida con `replace=<foto>` (como las imágenes de acabado, #388: una sola ruta que lee archivos, sin tocar el Caddyfile; mismo lugar, orden y principal; la confirmación se borra), borrar (la siguiente pasa a principal) y `<foto>/attestation/` (**`inventory.units.inspect`**: quien inspecciona tiene el equipo en la mano). Todo auditado con la empresa; otra empresa 404; un equipo nuevo 409 `not_used_line`. Tope por equipo: 12 (`UNIT_PHOTO_MAX_PER_UNIT`).
- **Tienda:** la tarjeta y la galería muestran sólo fotos confirmadas, la principal primero, con su lado («Frontal», «Defecto: …»). La línea del carrito y la del pedido (API) de un seminuevo muestran la foto principal de ESE equipo (`image_scope: unit`) o nada: «Sin fotos de este equipo». `/api/products/` ya no da a una variante seminueva la foto del catálogo ni la del acabado. La página de pedidos web no muestra imágenes (sin cambio).
- **Panel (Inventario › Seminuevos):** gestor de fotos por equipo: subir con lado, Subir/Bajar (teclado) o arrastrar, «Hacer principal», «Reemplazar», «Eliminar», casilla de confirmación (sólo con «Inspeccionar seminuevos») y si cada foto se muestra en la tienda. La columna «Fotos» dice confirmadas/todas.
- **Revisión independiente (corregida en la rama):** retirar la confirmación, reemplazar o borrar la última foto real, o cambiar el lado de una foto confirmada devuelven al estante el equipo apartado en un carrito (`release_withdrawn`, con el candado del estante antes que el del equipo; `released_web_hold` en la auditoría). Cambiar el lado o el defecto de una foto confirmada retira la confirmación. No se confirma un archivo que se muestra en otro lugar (409 `shared_file`) ni una dirección que la tienda no publica (409 `not_publishable`). La regla «una variante seminueva no muestra foto propia» es sólo de la tienda: la comprobación de publicación del panel no cambia. Las líneas de pedido de la app (v1) muestran la foto del equipo. El carrito lee las fotos de todos sus equipos en una consulta.
- **Fuera de este PR:** quitar el fondo (el propietario aprueba antes una herramienta). Sin dependencias nuevas.
- **Efecto al desplegar:** todo seminuevo publicado cuyas fotos no estén confirmadas **sale de la web** hasta confirmar una (sigue publicado; no se mueve stock). **El ensayo de la release debe contarlos** con `manage.py unit_photo_report [--company <slug>] [--format json]` (sólo lectura: `published_leaving_the_web`, `photos_waiting_attestation`) antes del GO.
- **Pruebas:** `store.test_unit_photos` (30) y las suites afectadas (ayudantes de prueba con foto real confirmada); Jest `unit-photo-02` (10) y los afectados.
- **Decisiones del propietario por confirmar:** listadas en el informe del PR (permiso de la confirmación, regla estricta al desplegar, tope de 12, `/api/products/` de una variante seminueva sin imagen).

## 2026-11-24 — TRADE-IN-QUOTE-00 · PARCIAL (rama `feat/trade-in-quote-00`, sin PR, sin fusionar ni desplegar) · migración `0191_trade_in_quote`

Valoración **referencial y no vinculante** del equipo que el cliente ofrece en parte de pago, dentro de una cotización comercial. Sólo en la rama. La migración se llama 0191 porque SUPPLY-MARGIN-01 toma la 0190; hoy depende de `0189_sales_quote` y quien fusione la segunda ajusta la dependencia.

- **Modelo:** `SalesQuoteTradeIn` (uno por revisión, `CASCADE` sólo desde la cotización): equipo en texto (sin FK al catálogo: puede ser de otra marca), capacidad, color, estado declarado (5 opciones), batería declarada %, accesorios, **sólo los últimos 4 dígitos del IMEI** (la base rechaza cualquier otra cosa), precio que pide el cliente (interno), valorización estimada ≥ 0, notas (internas), quién y cuándo valorizó. Sin DNI, fotos ni IMEI completo; un texto con 8 dígitos o más se rechaza aunque vayan separados por espacios, puntos, comas, barras, guiones o subrayados (hasta 3 caracteres entre dígitos); las fechas (2024-03-15, 15/03/2024) y los importes (con moneda —S/, PEN, USD, $— o con decimales: «S/ 1,200», «1.200,50», «1,200.00 / 1,500.00») se permiten; un número agrupado sin moneda ni decimales («DNI 12,345,678») se sigue rechazando.
- **Reglas:** el precio de venta y la valorización van **separados**. La valorización nunca es `manual_discount`, no cambia subtotal, IGV ni total, y no puede superar el total cotizado (D4 pendiente → 400 `trade_in_exceeds_total`; también al aprobar). El saldo estimado (total − valorización) se calcula al leer; no se guarda. Ejemplo del propietario: 4 500 − 1 200 = 3 300.
- **Autoridad:** fija el bloque `sales.quotes.manage` (es parte del borrador); lo aprueba `sales.quotes.approve` con la cotización. Sin capacidades nuevas. Cambiar el bloque de una cotización ya ofrecida crea una revisión, que copia el bloque (y conserva quién valorizó si no cambió); duplicar también lo copia y conserva quién y cuándo valorizó (no registra una valorización nueva). Si el total recalculado queda por debajo de la valorización, la revisión o la copia se rechazan pidiendo ajustar la valorización o quitar el bloque.
- **Convertir en venta:** la venta se crea **exactamente igual que sin bloque**, al precio completo: sin crédito, sin compra, sin stock, sin pago ni cambio fiscal. El diálogo avisa «La parte de pago aún no se puede aplicar: la venta se cobra completa». La cotización conserva el bloque; la auditoría de la conversión anota `trade_in_applied: false`.
- **Guardas:** pruebas que fallan si `Order` gana un campo `trade…`, si `PaymentMethod` o `StockMovement` ganan una opción de parte de pago, si la caja (`pos_services`) o la llamada a `create_pos_sale` de la conversión leen el bloque, o si un descuento manual lleva la parte de pago.
- **Papeles:** A4, PDF 80 mm y ESC/POS añaden, bajo los totales y fuera de ellos, «Equipo ofrecido en parte de pago (referencial)», «Valorización estimada», «Saldo estimado a pagar» y la leyenda «Valorización referencial sujeta a inspección; no es crédito, pago ni compra. No es comprobante de pago.». IMEI como `****1234`. El precio pedido y las notas no se imprimen.
- **Panel:** bloque plegable opcional en el editor, resumen en el detalle y aviso en la conversión.
- **Bloqueado (sin cambios):** recibir el equipo, crédito en caja, documentos de compra y todo lo de D1–D12 (`docs/decisiones-propietario-trade-in.md`).

## 2026-11-24 — SUPPLY-MARGIN-01 · PARCIAL (rama apilada sobre SALES-QUOTE-01, sin fusionar ni desplegar) · migración `0190_supplier_margin`

Precio sugerido de las ofertas de proveedor. Sólo en la rama `feat/supply-margin-01`.

- **Regla del propietario:** «Precio sugerido: costo más margen configurable por empresa, presentado sólo como propuesta revisable. No cambiar automáticamente los precios publicados.»
- **Configuración:** `CompanySettings.supplier_margin_percent` (0–500 %, dos decimales) y `supplier_price_round_to` (entero 1–100000), los dos nulos y con un CHECK cada uno. Vacío el margen: no se sugiere nada. Vacío el paso: al céntimo. Sección propia en Configuración.
- **Cálculo (`store/supplier_pricing.py`, sólo en el servidor):** costo pactado × (1 + margen/100), redondeado **hacia arriba** al céntimo o al siguiente múltiplo del paso. Un paso de 9 da múltiplos de 9, no precios terminados en 9. Sin costo (o costo ≤ 0), sin margen o fuera del tope de una oferta: ninguna sugerencia.
- **Quién lo ve:** sólo `costs.view`, como la clave `suggested_price`: lista y detalle de ofertas, panel «Semana», vista previa del Excel y ensayo del asistente de texto (el mismo `job_payload`). Sin `costs.view` la clave no existe, cualquiera que sea la configuración.
- **Quién lo cambia:** leer el margen exige `costs.view`. Cambiarlo exige además `company.manage`, `settings.manage` y acceso a toda la empresa. Sin `costs.view`, enviar un valor responde 403 `costs_forbidden` sea cual sea el valor (no hay oráculo); un valor vacío se ignora. Se audita como `company_settings_updated` (sólo nombres de campo).
- **Nunca escribe un precio:** «Usar sugerido» sólo llena el campo del formulario de la oferta; se guarda cuando la persona guarda, con la decisión de cambio de precio y la confirmación bajo el costo de siempre. Una importación aplica los precios del archivo, nunca la sugerencia. El precio publicado de la variante (`Product.price`) no se toca. El stock propio y el del proveedor siguen separados.
- **Vuelta atrás:** sólo código. La versión anterior ignora las dos columnas. Revertir la migración borra el margen configurado.
- **Pruebas:** `store.test_supplier_suggested_price` (31) y las suites afectadas (1077); Jest `supplier-suggested-price` (16) y la suite completa (4995); `tsc`, lint y build verdes. Ida y vuelta 0190↔0189 comprobada. Playwright no ejecutado.
- **Por decidir (propietario):** ver el PR. En la vista previa del Excel la sugerencia sólo se lee: el precio sale del archivo. «Usar sugerido» está sólo en el formulario de la oferta y se calcula sobre el costo guardado. Los precios terminados en 9 no están cubiertos.

## 2026-11-24 — CATALOG-ADMIN-UX-B · PARCIAL (PR abierto, sin fusionar ni desplegar) · sin migraciones

El editor de modelos y variantes a escala. Rama `feat/catalog-admin-ux-b` sobre `master` con #407.

- **Lista de modelos:** `GET /api/admin/catalog/models/` busca en el servidor (nombre sin mayúsculas ni tildes, dirección y alias de proveedor del modelo) y filtra por categoría (`category=<id>|none`), activo (`active=true|false`), variantes incompletas o fuera de paleta (`incomplete=1`, sólo variantes vivas), combinaciones válidas sin variante (`missing=1`) y sin paleta (`no_palette=1`). Paginación opcional (`page_size` ≤ 100); sin parámetros responde todas las filas como antes (otras pantallas la leen así). Trae `count` y `facets`. Número fijo de consultas (12 con 4 o con 12 modelos, probado).
- **Panel de la lista:** buscador, categoría, estado y chips con su cuenta (teclado, `aria-pressed`), 25 por página, todo en la dirección (`?buscar=&categoria=&estado=&filtro=&pagina=`). Cada fila dice su paleta: «Sin paleta», «N variantes incompletas», «N combinaciones sin variante». El menú «Colores» sólo quita `seccion` y deja la búsqueda.
- **Rendimiento del editor:** `device_catalog.variant_histories` lee el historial de todas las variantes con 5 consultas agregadas; `variant_history` pasa por ella (mismo resultado, probado). El detalle del modelo cuesta 16 consultas con 1 o con 30 variantes (antes 19 y 251).
- **«Crear variante» por línea:** la tabla de configuraciones se lee por «Todas las líneas» (como antes) o por una línea; en una línea, lo que sólo existe en la otra aparece «Sin variante» y se crea ahí (formulario con la línea fija). El resumen trae `valid_without_variant_by_line`. Nace borrador, oculta y a 0,00, como siempre.
- **Sin paleta:** `create_variant_product` responde 409 `no_palette` (decidido bajo el candado del modelo). Clasificar un producto existente («Agregar variante») sigue la regla A1 (un modelo sin paleta admite cualquier opción), pero el panel avisa arriba y pide confirmación explícita.
- **Exclusiones:** `POST/DELETE /api/admin/catalog/models/<pk>/exclusions/` (`products.manage`, auditadas con empresa, por empresa, bajo el candado del modelo). Añadir un par que ya es una variante → 409 `exclusion_held_by_variants` con `variants`; quitar nunca invalida nada. Panel «Combinaciones que no existen» para añadir y quitar pares.
- **Colores por modelo:** la matriz y «Crear variante» sólo usan la paleta del modelo (probado con dos modelos de colores distintos); en el selector, los colores del modelo van primero y los demás de la empresa aparte, con aviso.
- **Fila de variante:** precio y publicación en la fila (por `PUT /api/admin/products/<pk>/variant/` con la identidad intacta y las reglas de publicación del servidor), equipos, apartados y pedidos por entregar bajo el stock, e «Sin imágenes» como estado.
- **Revisión de #411:** el precio y «Publicar» de la fila mandan la identidad que leyeron (`expected_model_id`, `expected_condition_line`, `expected_option_ids`); el servidor la compara bajo el candado del producto y responde 409 `stale` sin escribir nada si otra persona cambió la variante (antes la reponía en silencio). Una página que ya no existe vuelve a la primera. La prueba del historial por lotes compara con el cuerpo anterior congelado (todos los estados de equipo y de pedido).
- **Pruebas:** `store.test_catalog_admin_ux_b` (35) y suites de catálogo relacionadas (1483 en verde); Jest `catalog-admin-ux-b` (19) y suite completa. `e2e/catalog-editor.spec.ts` abre la lista con `?buscar=` (lista paginada); Playwright no se corrió.

## 2026-11-24 — SALES-QUOTE-01 · PARCIAL (PR abierto, sin fusionar ni desplegar) · migración `0189_sales_quote`

Cotizaciones comerciales, independientes de las de reparación. Sólo en la rama.

- **Modelo:** `SalesQuote` y `SalesQuoteItem`; numeración propia `COT-` (`InternalSequence` `sales_quote`, nunca F ni B); revisiones que reemplazan sin reescribir (una sola vigente por número); copias; totales congelados con el desglose de IGV de la caja. `Order.source_quote` enlaza la venta.
- **Precio:** lo calcula `pos_services.build_pos_sale` (mismos totales, promociones y reglas de descuento que la caja). Aprobar vuelve a calcular. Un descuento manual cubre las líneas y precios sobre los que se decidió: cambiarlos pide `sales.discounts.apply`.
- **Nunca** cobra, mueve stock, aparta un equipo ni es un comprobante (pruebas de conteo de Kardex, pagos y pedidos).
- **Convertir en venta:** es una venta de caja (`create_pos_sale`): `sales.pos.use`, `Idempotency-Key`, stock estricto, equipos identificados, regla USED-READY, 409 `price_changed` con los dos totales (cobrar el de hoy, o mantener el cotizado como descuento auditado con permiso).
- **Papeles:** A4, PDF 80 mm y ESC/POS por la cola de impresión; «COTIZACIÓN» y «No es comprobante de pago.»; identidad, logo y diseño de la empresa; equipos enmascarados; vista previa en Ajustes › Documentos.
- **Autoridad:** `sales.quotes.view` / `.manage` (Ventas y el rol legacy de ventas) y `.approve` (roles con `company.manage`).
- **Panel:** Ventas › Cotizaciones (lista, editor, revisiones, conversión).
- **Despliegue y vuelta atrás:** añadir `expire_sales_quotes` al crontab; antes de volver a una versión sin cotizaciones, `cancel_sales_quote_print_jobs --apply` (`docs/despliegue-produccion.md` §7).
- **Pendiente:** TRADE-IN-QUOTE-00 (rama propia, ver arriba); decisiones del propietario listadas en el PR (precio cambiado, aprobación obligatoria, vigencia por defecto de 7 días).

## 2026-11-24 — IMG-GATE-01 · la foto propia de una variante también necesita licencia verificada (PR abierto, sin fusionar ni desplegar)

Rama `fix/img-gate-01`. **Sin migraciones.** Producción sin cambios.

- **Regla (orden del propietario 2026-11-23, ahora también para variantes):** una VARIANTE de equipo (producto con modelo) muestra en la tienda su foto propia (galería o `image_url`) sólo si es un archivo subido por la empresa con la licencia verificada. Una URL externa no tiene licencia verificable: no se muestra. Si no hay, la foto verificada del acabado del MISMO color; si tampoco, «Imagen pendiente». Nunca la de otro color. Una sola regla (`device_catalog.variant_galleries`) para la página del modelo, `/api/products/` (catálogo, ficha `/product/<variante>`, JSON-LD y Open Graph), carrito, checkout, pedidos del comprador, líneas cerradas y la API v1. La caja no cambia: sus chips ya eran sólo de acabado verificado (#396).
- **Productos sin modelo (accesorios, cables): SIN CAMBIOS.** No tienen acabado al que recurrir; ocultarlos al desplegar podría vaciar la tienda. Quedan listados en IMG-HEALTH como `unverified_public`. **Decisión del propietario pendiente.**
- **Panel:** cada imagen de la galería de un producto dice su origen y si su licencia está verificada; «Registrar/Editar procedencia» y «Verificar licencia» usan el flujo de los acabados (`finish_media.apply_provenance`, `products.manage`, auditado con la empresa). En una variante: «No visible en la tienda hasta verificar la licencia».
- **IMG-HEALTH (sólo lectura):** `manage.py report_image_health --company <slug>` (CSV; resumen por stderr) y «Salud de las imágenes» en Productos › Imágenes por reemplazar (`GET /api/admin/catalog/image-health/`, `products.view`, a demanda). Archivos rotos, enlaces externos por dominio, imágenes visibles sin licencia verificada, un archivo en dos colores de un modelo y variantes nuevas en venta con «Imagen pendiente». Nunca borra nada.
- **`/product/<variante>`:** canónica `/modelo/<modelo>?variante=<slug de la variante>` (el parámetro existente lleva el slug, no el id); seminuevo: la página del modelo. «Ver todas las opciones» abre la variante elegida. Sin foto pública: «Imagen pendiente».
- **Revisión del #408:**
  - Los pedidos del comprador (web y v1) y el carrito leen las fotos de todas sus líneas en una sola consulta, sin una por línea.
  - La portada que muestra la variante de un modelo sin colores también exige licencia verificada y lleva su marca de demostrativa real.
  - `/api/products/` dice `is_demo` en cada foto. La ficha y la tarjeta rotulan «Imagen referencial». JSON-LD y Open Graph sólo publican fotos propias no demostrativas.
  - IMG-HEALTH usa un solo cliente de almacenamiento. No consulta el almacenamiento con más de `IMAGE_HEALTH_MAX_STORAGE_CHECKS` archivos (2000). El endpoint tiene límite de peticiones.
  - El sitemap ya no lista variantes en `/product/`. El `url` del JSON-LD de una variante es su canónica.
  - Con «exigir imagen para publicar», una variante cuenta como «con imagen» sólo si la tienda puede mostrarla (`publication_problems` y `ready_to_publish`).
- **Efecto al desplegar:** toda variante cuya única foto sea propia sin verificar o externa pasa a «Imagen pendiente» hasta verificarla. **El ensayo de la release debe contarlas** con `report_image_health` (`variants_hidden_by_gate` y filas `variant_without_photo`) antes del GO.
- **Pruebas:** `test_img_gate` (51) y las suites afectadas; Jest `img-gate` (21), `seo-01` y `seo-02` actualizados. E2E `catalog-variant-images.spec.ts` actualizado (verifica las licencias antes de ir a la tienda), no ejecutado.

## 2026-11-24 — INV-LOAD-02 · plantillas del stock real, comprobación y anulación por lote (rama, sin desplegar)

Rama `feat/inv-load-02`, PR abierto, **sin fusionar ni desplegar**, **sin migraciones**. Procedimiento: `docs/carga-stock-real.md`.

- **Dos plantillas** desde el registro de columnas del importador (`unit_import_services.STOCK_TEMPLATES`): «Stock de equipos nuevos» y «Stock de seminuevos» (`GET …/units/import/template/?line=new|used`; sin `line`, la combinada de siempre). La hoja fija la línea; una fila de la otra línea es error; la de nuevos rechaza el archivo con una columna de seminuevos. Fila de ejemplo omitida (`EJEMPLO…`), notas por encabezado, listas de sucursal (sólo las del usuario), estado funcional y estético, hoja «Instrucciones» protegida que explica inspección, fotos y publicación (no son columnas). Una prueba ata encabezados ↔ registro ↔ campos del importador (`NOT_IN_STOCK_TEMPLATES` dice por qué falta cada uno).
- **Nuevos sin «Precio de venta»:** el importador lo ignora en un equipo nuevo (se vende al precio de la variante); no se ofrece. Decisión a confirmar por el propietario.
- **Registro:** guarda `summary.applied.unit_ids` y el estante justo después (`applied.shelves`).
- **Anulación por lote:** `POST …/units/import/<id>/void/ {reason}` — `void_unit` sobre cada equipo de la carga; todo o nada (409 `batch_not_voidable` con los equipos por código de etiqueta), motivo obligatorio, auditado con empresa, idempotente. Una carga anterior sin `unit_ids` → 409 `batch_unknown_units`.
- **Inventario inicial tras anular:** la anulación de un ingreso de inventario inicial (`CORRECTION_NEGATIVE` de `stock_unit_void` que apunta a un `INITIAL_STOCK` del estante) ya no cierra el inventario inicial (`receipt_services._closes_the_opening`); cualquier otra línea sí. Decisión a confirmar por el propietario.
- **Antes/después:** `GET …/units/import/<id>/report/?as=csv|xlsx`.
- **Comprobación:** `manage.py check_unit_stock [--company]` (sólo lectura; 0 cuadra, 2 diferencias) y `GET /api/admin/inventory/units/reconciliation/` («Conciliación», `inventory.view`, sucursales del usuario).
- **busy:** `inventory-adjust` y la aplicación de la carga de stock por cantidad responden 409 `busy` ante un bloqueo mutuo.
- **Asistente:** reconoce las dos plantillas por su hoja.
- **Revisión de #409:**
  - La pantalla pide siempre la línea del archivo («Nuevos», «Seminuevos» o «Ambos» para la combinada) y la envía.
  - En el servidor, una fila hallada por modelo sin línea dicha (ni plantilla, ni pantalla, ni «Línea») que trae datos de seminuevo es error: nunca entra como nueva por defecto.
  - Un equipo en una transferencia en borrador no se anula (ni por lote ni solo).
  - `GET …/void/` previsualiza la anulación: equipos, bloqueos, inspeccionados, publicados, con fotos y largo máximo del motivo. Con trabajo hecho, el POST exige `confirm_used` (409 `confirm_used_ready`).
  - El historial admite `?status=applied`.
- **Panel:** botones de las dos plantillas, «Antes y después», «Anular esta carga» (también en «Cargas registradas»), «Conciliación de equipos». Las respuestas no llevan `unit_ids`.
- **Pruebas:** `test_stock_load` (54, incluido el ensayo completo con datos sintéticos, una venta de un nuevo y de dos seminuevos); Jest `stock-unit-import`, `unit-stock-reconciliation`, `recent-unit-loads`.

## 2026-11-24 — VARIANT-SAFE-01 · PARCIAL (PR abierto, sin fusionar ni desplegar) · migración `0188`

Eliminar, archivar y desactivar variantes sin perder datos. Rama `feat/variant-safe-01`; `0188` depende de `0187_used_unit_readiness` (#403, ya en master).

- **Eliminar:** `DELETE /api/admin/products/<pk>/` con `{reason, confirm_name}`; exige `products.manage` + `products.delete` (nueva, a quien tiene `company.manage`). Sólo si nada depende de la variante; sus opciones y códigos se borran explícitamente y la auditoría guarda la foto (nombre, clave, opciones, precio, códigos). La auditoría previa queda intacta (no tiene FK).
- **Vista previa:** `GET …/deletion-check/` → `{deletable, archivable, blockers[{code,count,label}], stock, can_delete, can_archive}`; otra empresa = 404.
- **Archivar / desarchivar:** `POST …/archive/` y `…/unarchive/` con motivo, auditados. Archivada = inactiva (CHECK `archived_product_is_inactive`), fuera de tienda, caja, cargas, registro guiado, resolutores y del conjunto «existente» de la paleta («Archivada» en la matriz; estado `variante_archivada` en el resolutor). Con stock → 409 `stock_available` con cifras. Desarchivar la deja inactiva.
- **Sin cascadas:** `ProductImage`, `CartItem`, `Review`, `ProductBarcode`, `AccessoryCompatibility.accessory`, `SupplierProductRef` pasan a PROTECT; `Product.product_model` SET_NULL → PROTECT. `ProductVariantOption` sigue CASCADE a propósito (lo borra el servicio). Sin SQL: Django aplica `on_delete`.
- **Guardia:** `test_variant_safe` falla si aparece una relación hacia `Product` sin clasificar en `variant_lifecycle.RELATIONS`. Admin de Django sin borrar productos.
- **`ProductModel.is_active`** (db_default true): un modelo inactivo sale de la tienda pública.
- **Revisión de #407:** archivar también se niega con stock por cantidad en traslado; un equipo no se mueve a una variante archivada (sí a una sólo desactivada); la carga de stock por Excel la rechaza al previsualizar y al aplicar (bajo el candado del producto); la recepción y «Llegó el equipo» deciden sobre la fila bloqueada; la propuesta de catálogo la muestra «archivada» y la cuenta.
- **Revisión de #407 (2.ª):** «Llegó el equipo» bloquea la variante DESPUÉS de las líneas de pedido que la esperan (línea → producto, como la entrega `receive_line`); el registro guiado bloquea la variante existente antes de recibir y relee si está archivada.
- **Compromiso conocido:** la recepción de mercadería (también la que no es de apertura) ahora bloquea primero sus productos y luego los estantes. Un escritor que toma primero el estante y después el producto (p. ej. una carga de stock o una venta sobre la misma sucursal y el mismo producto en el mismo instante) puede chocar con ella en un bloqueo mutuo: PostgreSQL aborta una de las dos, se deshace entera y responde 409 «busy»; nada queda a medias. Se acepta a cambio de que una variante archivada nunca reciba stock.
- **Panel:** en el editor del modelo, Desactivar/Activar, Archivar/Desarchivar y Eliminar (con `products.delete`), con diálogo que lee `deletion-check`.

## 2026-11-24 — SUPPLY-WEEKLY-01 · semana de listas de proveedor, ofertas no mencionadas y combinación válida sin variante (rama, sin desplegar)

Rama `feat/supply-weekly-01` sobre #402 (ya en `master`), PR abierto, **sin fusionar ni desplegar**, **sin migraciones**.

- **Semana:** `GET /api/admin/supplier-offers/weekly/?supplier=&week=AAAA-Wnn|AAAA-MM-DD` (`products.view`). Una fila por proveedor × variante: modelo y opción de cada rol (capacidad, color, SIM, región), precio de la oferta, precio de la variante, confirmadas y quedan, plazo, vigencia, estado y **stock propio en su columna** (sucursales del usuario; nunca se suma lo del proveedor). Costo pactado sólo con `costs.view`. Cambio contra la lista anterior (hasta 28 días): nuevo, precio cambió, cantidad cambió, retirado, no mencionado, sin cambio; se lee de las listas APLICADAS por fecha del mensaje, no de ediciones a mano. Número fijo de consultas (probado).
- **Panel:** pestaña «Semana» en Productos › Proveedores › Ofertas, con filtros por proveedor, semana, cambio y texto; tarjetas en el teléfono.
- **Lista parcial:** la vista previa trae `unmentioned` (ofertas vigentes de los proveedores del archivo que no menciona). Sólo informativo: no desactiva nada (ADR §8.4).
- **Excel:** una fila cuyo modelo y opciones son una combinación completa de la paleta sin variante ya no da el error genérico: `error_code = combinacion_valida_sin_variante` con `variant_proposal`; la vista previa ofrece «Crear variante» (borrador pendiente, confirmado) y vuelve a previsualizar.
- **BLOCKED (migración):** el precio sugerido (costo + margen configurable por empresa) necesita una columna nueva en la configuración de la empresa: no hay un campo JSON reutilizable. Se dejó fuera hasta tener turno de migración (0187/0188 en curso).
- **Revisión de #405:** «retirado» sólo si el par estaba en la lista anterior o se desactivó/venció desde la semana anterior; lo apagado antes es «inactivo» (estado, no cambio). Los cambios usan los valores APLICADOS (precio o cantidad mantenidos no cuentan). La fila muestra la oferta que escribió la lista de la semana. Semana fuera de 2000–2100 → 400. Una fila con claves en desacuerdo menciona sus variantes; un trabajo aplicado ya no devuelve `unmentioned`. Las dos pestañas quedan montadas (la vista previa no se pierde); Inicio/Fin en las pestañas.
- **Pruebas:** `test_supply_weekly` (22) y suites de ofertas/guardas/catálogo relacionadas; Jest `supply-weekly` (11).

## 2026-11-24 — USED-READY-01 · PARCIAL (PR abierto, sin fusionar ni desplegar) · migración `0187`

Un seminuevo es un equipo con su inspección, su publicación, sus fotos reales y su garantía. Sólo en la rama `feat/used-ready-01`.

- **Web:** sólo disponible, con precio > 0, inspección aprobada, publicado y con ≥ 1 foto real (`used_unit_services.web_ready_q`; la foto se lee al consultar).
- **Caja y rutas internas:** sin inspección aprobada no se vende ni se entrega (409 `unit_not_inspected`). La publicación no se pide en caja.
- **Autoridad:** inspeccionar = `inventory.units.inspect` (nueva, a quien tiene `company.manage`); publicar = `products.manage`; todo auditado.
- **Importación y recepción:** nunca inspeccionan ni publican. Un equipo devuelto vuelve a pendiente.
- **Migración `0187`:** aditiva, sin aprobar ni publicar nada histórico (orden del propietario). Tras desplegar, TODOS los seminuevos existentes salen de la web y de la caja hasta inspeccionarlos; el ensayo de la release debe contarlos. Stock sin cambios.
- **Pendiente:** UNIT-PHOTO-02 (procedencia de las fotos) endurece `real_photos`/`used_unit_publish_blockers`.

## 2026-11-23 — INV-LOAD-01 · cargar el stock real de equipos sin compras ficticias · PR abierto, SIN FUSIONAR ni desplegar

Rama `feat/inv-load-01`. Sin migraciones. Producción sin cambios.

- **Inventario inicial por tandas** (`receipt_services.opening_problem`): se acepta otra carga inicial mientras el Kardex del producto en esa sucursal sólo tenga `initial_stock` y el stock coincida con su última línea. Cualquier otro movimiento lo cierra con el mensaje de siempre. Vale para la recepción, la carga de equipos y «Registrar equipo».
- **Carga de equipos:** columnas «Proveedor», «Fecha de ingreso», «Notas internas» y «Detalles para el comprador». Un proveedor de otra empresa, desconocido o desactivado es error de la fila. El número de serie repetido en otro producto es aviso. La previsualización guarda en `summary.simulation` el antes → después por sucursal × producto y los movimientos por tipo, agrupados igual que el registro (`_reception_key`).
- **«Registrar equipo»:** `entry_kind`, `supplier` y `received_on` en `POST /api/admin/inventory/units/`; la lista de proveedores sólo con `products.view`.
- **Notas:** más de 300 caracteres es un error en `notes`, sin recorte. Cambia la API: registro, edición (PATCH) y recepción (que admitía 2000) responden 400 donde antes recortaban.
- **Revisión del #401:**
  - El inventario inicial se comprueba con todos sus estantes bloqueados (`receipt_services.lock_shelves`, que crea las filas que faltan), en la recepción, la carga y el registro. Lo prueba una carrera real (`OpeningRaceTest`).
  - `receive_units` toma el estante antes que los identificadores.
  - La recepción de inventario inicial bloquea antes el producto que pasa a control por equipo, después el estante (DEC-CATALOG-PALETTE-LOCK-01).
  - Un bloqueo mutuo responde 409 `busy` (`db_busy.answers_busy`) en el registro, la aplicación de la carga de equipos, el alta de artículos, la recepción rápida de la caja y la recepción de una línea de proveedor.
  - Indicar un proveedor exige `products.view` o `costs.view` (D-F-3).
  - Los alias genéricos «Fecha», «Notas» y «Observaciones» no se leen.
  - El máximo del selector de fecha es «hoy» en Lima.
- **Exportación de equipos para recargar:** escribe «Fecha de ingreso», «Notas internas» y «Detalles para el comprador» (seminuevos); «Proveedor» queda vacío a propósito. El reporte no cambia.
- Pruebas: `store.test_inv_load` y `__tests__/inv-load-01.test.tsx`. Playwright no se ejecutó (puertos compartidos).

## 2026-11-23 — POS-ORDER-ARRIVAL-01 · el equipo que espera un pedido pagado no entra como stock libre (rama, sin desplegar)

Hallazgo de la auditoría sobre `e5e1e70`, verificado en el código. Desde la caja, «Llegó el equipo» de una variante con una línea pagada bajo pedido lo registraba como stock libre: se podía vender otra vez, el pedido seguía pendiente y la oferta del proveedor, comprometida. Rama `feat/pos-order-arrival-01`, PR abierto, **sin fusionar ni desplegar**, sin migraciones.

- **Lectura:** `configurations` dice, por combinación, qué líneas esperan un equipo (`pending_order_lines`, cliente enmascarado) y `can.receive_on_order`.
- **Caja:** con líneas esperando pregunta «Es del pedido #N (cliente)» (manda `order_item`; el equipo no entra a la venta) o «Ingresar como stock».
- **Servidor:** stock con líneas esperando en esa sucursal → 409 `pending_order_line`, salvo `confirm_stock` + motivo, auditado. La guarda bloquea esas líneas (`FOR UPDATE`) para serializarse con una entrega simultánea (revisión de #400).
- **Correcciones:** la respuesta nombra la sucursal donde entró el equipo y `method` dice si se leyó con lector o a mano.
- **Decisión:** ADR `docs/adr-catalog-reference.md` D-F-9 (revisada) y D-F-11.
- **Pruebas:** `test_pos_order_arrival` (20, con una carrera en `TransactionTestCase`) y `test_pos_quick_device`; Jest `pos-device-picker` (28). Se añadió un caso a `e2e/pos-quick-device.spec.ts`, **sin ejecutar** (Playwright no se corrió en esta sesión).

## 2026-11-23 — P0 coordinación de producción · LABEL-04 con autorización no acreditada; un solo ejecutor; release del #396 ensayada · producción SIN CAMBIOS por mi parte

Orden del propietario «P0 COORDINACIÓN DE PRODUCCIÓN Y CIERRE FASE 1.2». Mi sesión no cambió la base, los contenedores, el código ni el enrutamiento de producción. En prod-02, bajo el candado, sólo hizo backups, compiló las imágenes candidatas `rc-edbeeb0` y ensayó sobre copias aisladas; además dejó scripts del kit en `backups/` y `/tmp`.

- **LABEL-04 (`16189e4`)** queda registrado como **cambio productivo con autorización no acreditada**. No se revierte: producción está sana.
  - Ejecutor sin identificar; ninguna transcripción local lo registra. El #367 no tiene comentarios ni revisiones.
  - Primer intento a las 16:40:43: migró `0185` y `0186`, falló la espera de salud y volvió el código a `ed9f5e0` sin rebobinar la base. Reintento correcto a las 16:42:24.
  - Backup previo verdadero: `backups/label04-20261123-164057/`; su dump no contiene `0185` ni `0186`.
  - El CRM se desplegó en el mismo servidor entre las 16:40:58 y las 16:41:48, a la vez que el primer intento.
  - Tabla de evidencias en `docs/NEXT_ACTION.md`. El propietario debe confirmar si dio el GO.
- **Un solo ejecutor:** regla nueva en `AGENTS.md` §10 y candado `backups/ops/prod_lock.sh` en el servidor. Se niega si otro lo tiene o si hay un deploy, un migrate, un build o un backup en marcha. Probado. Los scripts de GO se relanzan solos bajo el candado.
- **Producto 12:** operación mínima que sólo vacía su `image_url` rota, ensayada (fallos sin cambios, aplicar, repetir rechazado, vuelta atrás exacta).
- **Release `edbeeb0` (master con el #396 y los PR de documentación #394, #395 y #397):** código auditado (tres archivos del backend), sin migraciones. Ensayo aislado en verde:
  - plan sin migraciones; humo profundo 32/32 con la imagen vieja y con la nueva; reimpresión histórica correcta;
  - la caja no muestra una foto sin licencia verificada y sí la muestra tras verificarla;
  - 368 pruebas de los módulos afectados, en verde.
- **Estado de producción** (22:38, sólo lectura): `16189e4`, `0186_label_printing`, `release-16189e4`, sana; Caddy y CRM sin cambios; candado libre.
- GO pedidos en `docs/NEXT_ACTION.md`: normalización, muestras (167), producto 12, despliegue `edbeeb0` y, después, fotos.

## 2026-11-23 — FASES 1.1 Y 1.2 · producción pasó a `16189e4` (LABEL-04, con la Fase 1.2 dentro); kits ajustados y ensayados de nuevo

Orden del propietario «CIERRE OPERATIVO FASES 1.1 Y 1.2». Mi sesión no escribió nada en producción.

- **Despliegue de otra sesión:** LABEL-04 `16189e4`, entre las 16:39 y las 16:42. Incluye `d32f43b`, así que el código de la Fase 1.2 y la migración `0185` ya están en producción, con `0186`.
  - «GO despliegue d32f43b» queda obsoleto.
  - Caddy y el CRM no cambiaron.
  - Humo en sólo lectura: rutas en 200; 0 fotos de acabado, 0 muestras y 0 licencias verificadas.
- **Kits** ajustados a `16189e4`/`0186`/`release-16189e4`; las copias anteriores se conservan. Ensayos en verde sobre la copia `db-20261123-164855`:
  - normalización 1.1: huella `1689fd2825cc5724`, fallos sin diferencias, se aplica, repetirla no escribe nada y la vuelta atrás es exacta;
  - muestras por lotes: 167, después 38, y vueltas atrás en orden.
- **Muestras:** las 38 dudosas quedan fuera de la carga automática. `f12s_go.sh` rechaza una propuesta con dudosas o sin la marca «aproximada».
- **Caja visible por clientes:** el #396 (fusionado `8899bf9`, sin desplegar) hace que la caja sólo muestre fotos de acabado con licencia verificada.
  - Pruebas: la caja no muestra una foto sin verificar, una demo verificada ni el archivo de otra empresa.
  - Una mutación que quitaba la regla de demos fue detectada.
  - Antes de importar fotos hace falta una release con el #396.
- **Sustitución de fotos:** plan con prioridades y manifiesto de 58 filas, en el kit.
  - Producto 12: la tienda real muestra la imagen rota. Hay captura.
  - Producto 7: está inactivo (404), así que hoy no lo ve ningún cliente.
  - #19, #22 y #23 no se tocan.

## 2026-11-23 — FASES 1.1 Y 1.2 · biblioteca visual, muestras por lotes y comprobaciones previas al GO · producción SIN CAMBIOS

Orden del propietario «CIERRE FASE 1.1 Y DESPLIEGUE FASE 1.2». No hubo escrituras productivas: producción sigue en `ed9f5e0`, esquema `0184`.

- **Precondiciones de la normalización** (sólo lectura): exactas, con la huella `1689fd2825cc5724` sin cambios.
- **Colores y capacidades oficiales:**
  - 49 modelos revisados contra la matriz, con 158 capacidades y 205 colores de paleta;
  - ninguno fuera de la matriz, ni en las paletas ni en las variantes.
- **Acabado correcto en caja, carrito y tienda** (revisión del código de `d32f43b`):
  - la miniatura de cada color en la caja sale sólo de las fotos de ese acabado;
  - el carrito nunca usa la foto de otro color.
  - Fuera del código: la foto propia del producto 7 «iPhone 17 Pro Azul» muestra cuatro acabados.
- **Biblioteca visual** (sólo lectura; nada borrado, cambiado ni despublicado):
  - 58 referencias revisadas una por una con una hoja de capturas.
  - Clasificación: 0 propias verificadas, 0 de proveedor con licencia, 36 de terceros sin autorización demostrada y 22 de origen desconocido.
  - Marcas de la revisión visual: 4 de origen no trazable (caché de `images.openai.com`), 4 posiblemente generadas, 3 inexactas, 1 rota y 2 con el acabado sin comprobar.
  - El informe y el plan de sustituciones están en el kit `release-f12/biblioteca-visual/`, fuera del repositorio.
- **Muestras aproximadas:**
  - 167 aplicables, de 40 modelos;
  - 38 dudosas, de 9 modelos, que no se aplican sin aprobación expresa: colores casi iguales, titanio metálico y modelos recientes sin equipo de referencia;
  - la hoja de revisión marca las dudosas;
  - `f12s_go.sh` recibe el archivo de propuesta.
- **Muestras: corrección del kit y ensayo:**
  - `f12s_ops.py` revertía siempre el último lote, aunque ya estuviera revertido; ahora salta los lotes revertidos.
  - Ensayo por lotes en una copia aislada: A con 167, después B con 38; la vuelta atrás deshace B y después A; una tercera vuelta atrás no escribe nada.
- **Pendientes comerciales:**
  - #19 queda para la Fase 2;
  - no se deducen la SIM ni el país de venta de #22;
  - #23 no se completa ni se renombra sin datos;
  - se propone «Versión (país de venta)» como etiqueta de «Región» en una fase posterior;
  - no se crean stock ni variantes ficticias.
- **GO pedidos:** «GO normalización catálogo prod-02» y, después de verificarla, «GO despliegue d32f43b prod-02».

## 2026-11-23 — CIERRE FASES 1.1 Y 1.2 · release `d32f43b` preparada y ensayada · SIN DESPLEGAR

Orden del propietario «CIERRE PRODUCTIVO FASES 1.1 Y 1.2». Producción no cambió: sigue en `ed9f5e0`, esquema `0184`. No se tocaron Caddy, el CRM, SUNAT, Good Doggy ni datos.

- **#393** (`d32f43b`, sin migración) aplica dos decisiones del propietario:
  - el carrito y el checkout abren en la foto **principal** del color elegido y nunca usan la de otro acabado;
  - una foto de acabado sólo es pública cuando su licencia está verificada en el panel (`finish_media.shop_states` / `is_public`).
- **#393 en el panel:**
  - las fotos sin verificar llevan el aviso «No visible en la tienda hasta verificar la licencia»;
  - una foto propia se verifica con «Confirmé que es una foto propia de la tienda»;
  - los resúmenes cuentan los acabados sin foto pública y las fotos pendientes de licencia.
  - Revisión independiente: los resúmenes contradecían la puerta; se corrigió con pruebas.
  - CI verde.
- **Release:** `d32f43b` sustituye a `79058ac`. No cambian `deploy/`, el compose ni las migraciones (sólo `0185`). Imágenes `rc-d32f43b` construidas en prod-02. Runbook en `backups/release-f12/RUNBOOK-d32f43b-prod02.md`.
- **Baseline revalidado** (sólo lectura):
  - `ed9f5e0` y `0184`; md5 de Caddy y del CRM iguales;
  - 52 modelos (30 publicados), 0 fotos de acabado, 16 imágenes subidas sin verificar;
  - 0 colores fuera de la matriz en paletas y variantes.
- **Fase 1.1:**
  - Se ensayó otra vez el 2026-11-23 sobre `db-20261123-103646`, con la misma huella `1689fd2825cc5724`.
  - Un fallo o una huella equivocada dejan 0 diferencias; repetirla no escribe nada; la vuelta atrás es exacta.
  - No toca #19, #22 ni #23. Va antes del despliegue porque `f11p_go.sh` exige `ed9f5e0`.
- **Ensayo encadenado** sobre la copia de `db-20261123-130907`, sin salida a internet:
  - normalización 1.1 con la imagen de producción;
  - `0185` en 6 s con datos idénticos;
  - el código anterior funciona sobre `0185` (humo 32/32);
  - la imagen nueva: humo 32/32, reimpresión histórica e importación sintética idempotente;
  - 621 pruebas OK, frontend y rutas OK;
  - 205/205 muestras aproximadas con vuelta atrás exacta;
  - `0185` → `0184` → `0185` funciona.
- **Puerta de licencias en el ensayo:**
  - La primera sonda midió en el iPhone 17 Pro, cuya única variante publicada (#23) no tiene color. Daba 0 por diseño.
  - Repetida sobre el iPhone 15 Negro (#22): 0 fotos públicas antes de verificar y 1 después.
- **Auditoría de procedencia de imágenes** (sólo lectura; nada borrado ni despublicado):
  - 29 portadas de modelo y 11 productos enlazan imágenes de otros sitios; 40 de esas referencias están en filas publicadas.
  - Las portadas: 22 del CDN de la tienda de Apple, 4 de `images.openai.com` (posibles imágenes generadas), 2 de otros dominios de Apple y 1 de un distribuidor.
  - Los productos: 5 del CDN de Apple y 6 de tiendas minoristas.
  - 16 imágenes subidas tienen origen «desconocido»; 2 no se usan.
  - El CSV queda fuera del repositorio.
- **Preparado fuera del repositorio**, en el kit `release-f12/` de prod-02 y local:
  - hoja de revisión de las 205 muestras aproximadas, con capturas de escritorio y móvil por modelo;
  - plantilla del manifiesto de fotos (205 filas, 49 modelos) con instrucciones.
- **GO pedidos, por orden:** normalización 1.1, despliegue `d32f43b`, muestras aproximadas, fotos. Detalle en `docs/NEXT_ACTION.md`.
- **BLOCKED (propietario):**
  - fotos con licencia (0 de 205);
  - qué hacer con las imágenes enlazadas y las subidas sin procedencia;
  - aprobar las muestras;
  - si la caja puede mostrar miniaturas sin verificar;
  - #19, #22 y #23.

## 2026-11-19 — LABEL-04 · Impresora de etiquetas automática junto a la de tickets — en PR (migración `0186`)

- **Pedido del propietario:** tener siempre conectadas las dos impresoras; el ticket sale solo en la de tickets y las etiquetas solas en la de etiquetas.
- **Qué cambia:**
  - `Printer.role` (`ticket`/`label`, `db_default` ticket) y `label_roll` (rollo cargado); una automática por (sucursal, tipo);
  - `PrintJob` admite `label_batch` (con `label_size`), con restricción de que un trabajo es de pedido o de lote, nunca de los dos;
  - al crear un lote de etiquetas por un ingreso, se encola en la automática de etiquetas de la sucursal: un trabajo por tamaño, sólo el del rollo cargado, tope 100; si falla, el ingreso sigue (punto de guardado propio);
  - renderizado TSPL (`store/labels/tspl.py`): el mismo diseño del PDF como bitmap a 203 ppp, fuentes Vera de reportlab (acentos y Ñ), logo recortado a la derecha;
  - `POST /api/admin/printing/label-batches/<id>/print/` con `labels.print`, sucursal visible (si no, 404), Idempotency-Key y `AdminAuditLog` con `company`;
  - agente 1.4: tipo de trabajo frente a tipo de impresora; el servidor cancela los cruzados;
  - panel: tipo y rollo de cada impresora; línea de impresión en el resumen del lote.
- **Revisión adversaria (corregida):** copias en un solo bitmap (`PRINT 1,n`) y lotes grandes partidos en tramos de menos de 600 KB (`label_part`, límite del agente 1 MiB); se cuenta antes de dibujar (tope 100 automático, 1000 manual); el agente declara `kinds` y sólo recibe etiquetas con su rollo cargado (si no, esperan sin gastar intentos); una unidad que cambió de sucursal se omite (antes 500); lote sin nada imprimible se cancela; repetición con la misma clave da 200 sin segunda auditoría; reintentar etiquetas exige `inventory.labels.print`; el resumen dice el estado real y si hay impresora de etiquetas.
- **Migración `0186`:** las impresoras existentes quedan como tickets. Ensayo en base desechable: ida, coexistencia de una automática de cada tipo en el mismo local, vuelta atrás **negada** con impresoras o trabajos de etiquetas y correcta sin ellos (la de tickets se conserva), ida otra vez; `makemigrations --check` sin cambios.
- **Verificado en papel (HL80, 30×20):** orientación, acentos, logo, nada cortado, EAN-13 escaneado, tres seguidas como un ingreso real.
- **Pruebas:** `test_label_printing` y regresión de impresión y etiquetas en verde; frontend tsc, eslint y jest en verde.
- **Pendiente:** CI del PR; rollo 50×25 en papel (opcional); instalador con dos colas; despliegue con GO del propietario.

## 2026-11-23 — FASE 1.2 · catálogo visual de equipos nuevos · en master `79058ac`, SIN DESPLEGAR

Orden del propietario «FASE 1.2 — catálogo visual premium de iPhone». La auditoría previa mostró que la Fase 1 ya cubría la mayor parte. La Fase 1.2 completa lo que faltaba. Clasificación y decisiones D-F12-1…5 en `docs/adr-catalog-reference.md` §10–§11.

- **#387** (`e7f7c70`, sin migración):
  - `reference_matrix`: matriz modelo × capacidad × color × SIM/versión con los números de modelo, en `docs/catalog-reference-matrix.csv` (1520 filas, comprobada contra el dataset).
  - Números de modelo en la vista previa de importación.
  - `report_finish_coverage` y la lista de acabados sin foto en «Imágenes» del panel.
- **#388** (`e57e640`, migración aditiva `0185_finish_view_model_swatch`):
  - vista de cada foto;
  - reemplazar una foto sin perder su lugar;
  - muestras «aproximadas» y muestra propia por modelo, editables en el panel.
- **#389** (`1fa8f4c`): `import_finish_images`, que importa fotos desde un manifiesto con licencia. Todo o nada, idempotente, sin enlaces simbólicos, y nunca verifica una licencia.
- **#390** (`79058ac`):
  - E2E `catalog-f12` (8 pruebas) más los 10 recorridos del catálogo: 48/48;
  - capturas a 360, 390, 768 y 1440 px;
  - corrige «Llegó el equipo» en la base SQLite de desarrollo y dos cortes de texto en móvil.
- **Producción (sólo lectura):** Fase 1.1 sin aplicar (roles «Otro», «128Gb» en orden 0). 0 de 205 acabados con foto. Los 14 productos enlazan fotos de sitios ajenos (5 del CDN de Apple) y las 16 imágenes subidas tienen origen desconocido: `BLOCKED: LICENSING`.
- **Ensayo de la release `79058ac`** sobre una copia aislada: verde (detalle en el ADR §11). Kit y runbook en `backups/release-f12/` de prod-02.
- **BLOCKED (propietario):** fotos con licencia; códigos de color (hay una propuesta de 205 aproximaciones fuera del repositorio, para aplicar sólo con GO); el resto de la lista de la Fase 1.1.

## 2026-11-22 — FASE 1.1 (CATALOG-F11) · catálogo de equipos nuevos listo para normalizar · producción SIN CAMBIOS

Orden del propietario «Fase 1.1 — preparación comercial y validación de equipos nuevos». Auditoría en producción sólo lectura; código fusionado; ensayo sobre una copia aislada. Detalle, decisiones D-F11-1…8 y ensayo en `docs/adr-catalog-reference.md` §9.

- **Código (#383, fusionado `ffc1315`, sin desplegar):** `store/catalog_normalize.py` y `manage.py normalize_device_catalog`: roles de capacidad y color para el atributo que el sistema ya lee así, capacidades escritas como el catálogo y ordenadas por tamaño, conflictos informados y sin tocar; simulación por defecto, `--apply --actor --expect`, bloqueo por empresa, segunda aplicación = 0. La auditoría de opciones y atributos guarda ahora el valor anterior; el orden de una opción debe ser un entero desde 0. Revisión independiente: 1 hallazgo (dos opciones que acabarían con la misma etiqueta) corregido con pruebas. CI verde.
- **Auditoría (producción, sólo lectura):** «Capacidad» y «Color» con rol «Otro» (la caja pregunta SIM y región primero); «128Gb», «256Gb», «512Gb», «1TB» ordenadas antes de «16 GB»; variante #23 del iPhone 17 Pro sin opciones (su nombre las dice), #22 del iPhone 15 sin SIM ni región, #19 del iPhone 13 Pro Max con un equipo **usado** (Fase 2); 45 colores con la muestra provisional; 0 de 205 pares modelo × color con foto; 1472 combinaciones válidas.
- **Ensayo** (copia de `db-20261122-120236`, salida bloqueada): 6 cambios (2 roles, 4 capacidades), segunda vez 0; #23 completada; caja en orden Capacidad → Color → SIM → Región; venta rápida sintética completa (proveedor, IMEI y serie sintéticos, variante creada al recibir, Kardex entrada y salida coherentes, nota de venta en A4/80 mm/ESC/POS, repeticiones idempotentes, IMEI repetido 409); documentos históricos reimpresos sin errores.
- **BLOCKED (propietario):** SIM y región de #22; colores hexadecimales; fotos con licencia; qué regiones compra por modelo; nombre de #23.
- **Simulación final** (orden «Fase 1.1: normalización productiva», 14:22–14:30 Lima): backup `db-20261122-142233` (íntegro, con `0184`); producción leída sin escribir (precondiciones exactas, huella `1689fd2825cc5724`); copia aislada con la imagen de producción **sin #383**. Las vistas ya desplegadas bastan: los 7 cambios en una transacción, rechazo o fallo a mitad = 0 diferencias, repetir = no escribe. #23 confirmada por su historial (256Gb y Plata el 2026-11-10) y por su nombre (JPN = Solo eSIM según Apple). No hace falta release. Detalle en `docs/adr-catalog-reference.md` §9.4; kit `backups/release-p1/f11p_ops.py` y `f11p_go.sh`.
- **Región (orden «Normalización Fase 1.1»):** es procedencia (el mercado de venta según el número de modelo de Apple), no compatibilidad. #23 no tiene equipo que comprobar, así que queda fuera. Las vistas no aceptan tres opciones sin región (`variant_incomplete`). Simulación v2 sobre `db-20261122-153017`: 6 cambios en una transacción, sin diferencias ante un fallo, vuelta atrás exacta. Detalle en `docs/adr-catalog-reference.md` §9.5.
- **Producción:** nada cambió. La normalización (roles y capacidades) espera el GO de `docs/NEXT_ACTION.md`.

## 2026-11-22 — CATÁLOGO iPHONE IMPORTADO en prod-02 · Black Dog Store · 49 modelos, nada publicado

GO del propietario «GO importación catálogo iPhone prod-02» y, para el paso 5, «importa por servidor». Producción sigue en `ed9f5e0`, esquema `0184`; no se tocó código, Caddy, el CRM ni SUNAT. Scripts y registros en `/srv/blackdogstore/backups/release-p1/` (`imp_pre.sh`, `imp_state.py`, `imp_apply.py`, `imp_verify.py`) y `backups/imp-*.log`.

**Antes de escribir:**
- SHA, esquema y plan de migraciones comprobados (sin operaciones pendientes); catálogo de referencia vacío y 0 modelos enlazados;
- backup `db-20261122-112508`: gzip válido, volcado completo, contiene `0184`, 17/17 archivos de evidencias;
- instantánea de las 136 tablas de `store` y de los usuarios (hash por fila y campo, sin valores), para comparar después;
- `load_reference_catalog --dry-run`: 55 / 618 / 208, sin escribir;
- simulación sobre una copia aislada de ese backup (`backups/import-sim-pre-import.log`): 21 nuevos, 28 reutilizados, 6 pendientes, 0 conflictos; 2 atributos, 59 opciones, 573 entradas de paleta, 148 exclusiones; segunda aplicación sin cambios; stock, Kardex, pedidos, precios, publicación y fotos iguales. Idéntica a la simulación del despliegue.

**Carga del catálogo de referencia** (11:42, comando de plataforma): 55 modelos, 618 opciones y 208 números de modelo; una segunda carga simulada no cambia nada. Auditoría `reference_catalog_loaded` sin empresa ni actor (comando). Diferencias contra la instantánea: sólo las tres tablas de referencia y esa entrada de auditoría.

**Importación** (11:45:55–11:46:00, por servidor): a través de las vistas reales del panel (`/api/admin/catalog/reference/preview/` y `/apply/`, con `APIRequestFactory` y `force_authenticate`), así que pasan la empresa por contexto (`?company=1`), la comprobación de `products.manage`, el bloqueo por empresa, la idempotencia y la auditoría del panel. Actor: usuario #1 (MASTER). `Idempotency-Key` `go-import-iphone-prod02-20261122`; user agent `server-import GO-importacion-catalogo-iPhone-prod02`. Sólo las 49 claves completas, sin aprobaciones: los 6 parciales quedan fuera.
- vista previa justo antes: 21 nuevos, 28 reutilizados, 0 conflictos, 0 pendientes;
- resultado: 21 modelos creados ocultos (#34–#54), 28 enlazados (#4, #6–#32), atributos nuevos «Región» (#3) y «SIM» (#4), 59 opciones nuevas y 6 enlazadas, 573 entradas de paleta, 148 exclusiones SIM × región;
- repetir la misma petición devuelve la respuesta guardada (`replayed: true`) sin escribir.

**Modelos creados (ocultos):** iPhone Duo, iPhone 16e, iPhone SE (3rd generation), iPhone 13 mini, iPhone 12 mini, iPhone SE (2nd generation), iPhone XS Max, iPhone XS, iPhone XR, iPhone X, iPhone 8 Plus, iPhone 8, iPhone 7 Plus, iPhone 7, iPhone SE (1st generation), iPhone 6s Plus, iPhone 6s, iPhone 6 Plus, iPhone 6, iPhone 5s, iPhone 5.

**Modelos enlazados (sin cambiar nombre, slug, categoría, portada, publicación ni variantes):** iPhone 11, 11 Pro, 11 Pro Max, 12, 12 Pro, 12 Pro Max, 13, 13 Pro, 13 Pro Max, 14, 14 Plus, 14 Pro, 14 Pro Max, 15, 15 Plus, 15 Pro, 15 Pro Max, 16, 16 Plus, 16 Pro, 16 Pro Max, 17, 17 Pro, 17 Pro Max, 17e, Air, 18 Pro, 18 Pro Max.

**Pendientes de revisión (no importados):** iPhone 5c, iPhone 4s, iPhone 4, iPhone 3GS, iPhone 3G e iPhone (original). Motivos en el catálogo: capacidades que sólo lista la página de identificación de Apple, colores sin fuente o regiones sin asignar. Se importan sólo si alguien los aprueba uno por uno en el panel.

**Comparación contra la instantánea tomada justo antes de importar:** sólo cambió lo esperado: `ProductModel` 21 nuevas y 28 con sólo `reference_key`; `VariantOption` 59 nuevas y 6 con sólo `reference_key`; `VariantAttribute` 2 nuevas; `ModelOption` 573; `ModelOptionExclusion` 148; `AdminAuditLog` 201 (todas del actor #1, empresa 1: 1 `catalog_reference_applied`, 34 `catalog_reference_linked`, 21 `product_model_created`, 2 `variant_attribute_created`, 59 `variant_option_created`, 49 `product_model_palette_set`, 35 `product_model_exclusions_added`). Ninguna otra tabla cambió; el único cambio concurrente en toda la ventana fue `FinanceReminderPolicy.last_run_at` (el cron de finanzas).

**Después:**
- huella igual a la de antes en productos (14, precios y publicación), stock (11 filas, 202 unidades), Kardex (46 movimientos), equipos (2), pedidos (12), notas (7), fiscales (0) y políticas legales; Kardex coherente 11/11; 0 variantes, equipos o movimientos nuevos;
- los 21 modelos nuevos ocultos y sin variantes (`/modelo/iphone-x` y similares, 404); 30 modelos publicados, como antes, con páginas 200, 0 fotos de otro color y 0 fotos de demostración; carrito y checkout 200;
- vista previa repetida: 0 nuevos, 49 reutilizados, 0 enlaces pendientes, todas las opciones reutilizadas: una nueva importación no cambiaría nada;
- 0 duplicados en la paleta; healthcheck OK; 0 errores en el backend; Caddy sin reiniciar desde el 2026-11-20, los 9 contenedores del CRM en marcha y los tres archivos de enrutamiento con las mismas sumas.

**Vuelta atrás:** no hace falta. Si se quisiera deshacer, no se restaura el backup encima de producción: se ocultan o borran desde el panel los 21 modelos nuevos (no tienen variantes) y se dejan los enlaces, que no cambian nada visible.

## 2026-11-22 — FASE 1 DESPLEGADA en prod-02 · producción `ed9f5e0`, esquema `0184` · catálogo sin importar

GO del propietario «GO despliegue ed9f5e0 prod-02». Desplegada el 2026-11-22 a las 08:11 (Lima) desde R12b `4a3ce34`. Runbook y scripts en `/srv/blackdogstore/backups/release-p1/` (`RUNBOOK-ed9f5e0-prod02.md`).

**Ensayo final** (2026-11-21, backup `db-20261121-222640`, tomado con R12b): migraciones en 10 s con huellas idénticas; código R12b sobre el esquema nuevo y Fase 1 con humo profundo 32/32; reimpresión; segunda carga del catálogo de referencia sin cambios; simulación de importación idempotente; frontend; vuelta atrás del esquema. La tanda de pruebas en la imagen encontró un fallo de aislamiento de las propias pruebas (carpeta temporal compartida entre workers paralelos), corregido en #379 (`fde1465`, fuera de la release); con las pruebas corregidas, 842 OK en la misma imagen.

**Despliegue:**
- backup previo `db-20261122-081143`;
- copia de los tres archivos de enrutamiento del CRM en `backups/p1-routing-20261122-081143/`; tras el checkout siguen idénticos (`deploy/Caddyfile`, `deploy/compose.crm-ingress.yml`, `deploy/sites.d/crm.caddy`, también dentro de Caddy);
- `0181`–`0184` aplicadas con la imagen nueva antes de cambiar el código;
- cambio de backend y frontend a las 08:11:58; sanos a las 08:12:14;
- huella antes = después: productos, stock, Kardex, unidades, pedidos, notas, fiscales, modelos, opciones y políticas legales;
- catálogo de referencia vacío (0 modelos): no se cargó ni se importó nada;
- 20 rutas comprobadas, healthcheck OK, `sharp` 0.35.5, reimpresión histórica 7/7/7/9, 0 errores.

**Verificación en producción, sólo lectura:**
- tienda: 30 modelos publicados responden en la API y en `/modelo/<slug>`; las 2 variantes publicadas abren con `?variante=`; capacidades en orden; ninguna variante muestra la foto de otro color; sin fotos de demostración; carrito, checkout y catálogo 200. La palabra «Batería» sólo aparece en el enlace de servicios del pie, no en la ficha;
- caja: búsqueda de modelos y configuraciones de venta rápida 200 con sucursal (sin sucursal responde «Selecciona una sucursal para vender», como se diseñó); APIs del panel sin sesión, 401;
- stock y Kardex: `stock_after` del último movimiento = stock en 11/11 filas; 2 equipos, 202 unidades;
- documentos: notas de venta, movimientos, stock y equipos del panel 200;
- a los 13 minutos: 369 peticiones, 0 errores, 0 respuestas 5xx; Caddy sin reiniciar y los 9 contenedores del CRM en marcha.

**Backup posterior:** `db-20261122-082424` (comprobado, con `0184`, 24/24 archivos).

**Simulación de importación sobre una copia de ese backup:** 21 modelos nuevos (ocultos), 28 existentes reutilizados y enlazados, 6 pendientes de revisión (parciales, no se importan), 0 conflictos; 10 capacidades, 45 colores, 8 tipos de SIM, 9 regiones; 1472 configuraciones válidas y 148 pares SIM × región excluidos. La segunda aplicación no cambia nada. Stock, Kardex, pedidos, precios, publicación y las fotos de las 58 filas existentes quedan iguales; 0 duplicados. Avisos: «iPhone 17 Pro», «iPhone 15» y «iPhone 13 Pro Max» tienen una variante cada uno y aún no tienen paleta. Las etiquetas de capacidad que ya existían tienen formatos mezclados («128Gb», «1TB», «2 TB») y se reutilizan tal cual.

**Vuelta atrás:** `sh /tmp/rollback_p1.sh` (sólo código, a `release-4a3ce34`; repone y prepara los tres archivos de enrutamiento). La del esquema exporta antes el proveedor de cada equipo y no se recomienda.

**Siguiente:** la importación del catálogo, con autorización aparte.

## 2026-11-21 — R12b DESPLEGADA en prod-02 · producción `4a3ce34`, esquema `0180`

GO del propietario «GO despliegue 4a3ce34 prod-02». Desplegada el 2026-11-21 a las 22:24 (Lima) en `blackdogstore-prod-02` (`56.127.0.236`), desde R10 `21aae0f`. Runbook y scripts en `/srv/blackdogstore/backups/release-r12b-prod02/` (`RUNBOOK-4a3ce34-prod02.md`).

**Antes del GO** (2026-11-20):
- backup fresco `db-20261120-123939`, verificado y restaurado en una base aislada;
- ensayo aislado: `0177`–`0180` en 10 s con huellas idénticas, R10 sobre el esquema nuevo con humo profundo 32/32, R12b con humo profundo 32/32, reimpresión histórica, frontend, vuelta atrás del esquema;
- pruebas en la imagen con el entorno de CI: 393/393 de comprobantes y 5223 de las suites ampliadas.

**Despliegue:**
- backup previo `db-20261121-222417`;
- `0177`–`0180` aplicadas con la imagen nueva antes de cambiar el código;
- cambio de backend y frontend a las 22:24:31; sanos a las 22:24:47;
- huella antes = después: productos, stock, Kardex, unidades, pedidos y políticas legales;
- 19 rutas públicas y del panel 200, healthcheck OK, `sharp` 0.35.5, reimpresión histórica 7/7/7/9, 0 errores.

**Verificación en producción, sólo lectura:**
- stock y Kardex: el `stock_after` del último movimiento coincide con el stock en 11/11 filas;
- impresora activa con ancho «según rollo» (`print_width_dots = 0`), 2 agentes;
- registro de comprobantes externos creado y vacío;
- caja, notas de venta, impresión, documentos, movimientos, stock y unidades del panel responden 200; las API del panel sin sesión, 401;
- a los 31 minutos: 284 peticiones, 0 errores, 0 respuestas 5xx, healthcheck OK.

**Caddy y CRM:** el despliegue sólo recreó backend y frontend con `docker-compose.prod.yml`. Caddy sigue con el arranque del 2026-11-20 14:27 UTC (CRM-INGRESS #366), su Caddyfile coincide con el del disco y los 9 contenedores del CRM siguen en marcha. Los tres archivos de enrutamiento preparados en el árbol vivo no cambiaron.

**Vuelta atrás:** `sh /tmp/rollback_r12.sh` (sólo código, a `release-21aae0f`). La del esquema exporta antes el registro de comprobantes externos y no se recomienda.

**Sin probar todavía:** impresión en la térmica real, con el propietario presente. SUNAT sigue desactivada.

## 2026-11-20 — FASE 1 AMPLIADA · CATALOG-REFERENCE-01 · Catálogo maestro de iPhone — COMPLETA EN MASTER (PR A–F fusionados; PR G en rama), SIN DESPLEGAR

Orden del propietario (2026-11-20). El diseño y las decisiones están en `docs/adr-catalog-reference.md`.

El catálogo maestro de iPhone queda separado del catálogo comercial de cada empresa. La fase incluye:
- un importador idempotente;
- una galería por color;
- un configurador web;
- personalización en el panel;
- venta rápida en caja.

**AGENTS §2:** el propietario aprobó una segunda excepción, el catálogo de referencia de fabricantes. Son datos factuales en `backend/catalog_reference/` y el motor no los nombra (lo vigilan los tests guardianes de vocabulario).

| PR | Qué | Migración |
|---|---|---|
| A · #370 | Datos y validador. `backend/catalog_reference/apple-iphone.json` tiene 55 modelos (49 `complete`, 6 `partial`), cada uno con sus fuentes oficiales y verificado el 2026-11-20. El validador puro es `store/catalog_reference.py`. | — |
| B · #371 | Importador y paletas (ADR §4.1). Tablas de plataforma `ReferenceModel`, `ReferenceOption`, `ReferenceModelNumber`; `reference_key` por empresa; `ModelOptionExclusion` (pares SIM × región imposibles). El comando `load_reference_catalog` se puede repetir y nunca borra. La importación por empresa (`/api/admin/catalog/reference/…`) tiene vista previa con 4 estados, `Idempotency-Key` y candado de empresa. Crea el modelo oculto, sus opciones, su paleta y sus exclusiones; **nunca** variantes, stock ni equipos. | `0181_catalog_reference` |
| C · #372 | Galería por acabado y procedencia (ADR §4.2). `ModelFinishImage`; origen, licencia y verificación en `StorefrontImage`. Regla pública: las fotos de la variante; si no tiene, las de su color; si tampoco, «Imagen pendiente». Nunca la foto de otro color. El informe F4 cuenta lo que falta y lo que no tiene licencia verificada. | `0182_catalog_finish_images` |
| D · #373 | Configurador público (ADR §4.3). El Manual V4 sólo se aplica dentro del bloque de `/modelo/<slug>`, en claro y en oscuro. Si el color elegido no existe en la capacidad, la capacidad pasa a la más cercana y la página lo dice. `?variante=` abre esa variante desde el primer HTML; la canónica es la del modelo y el JSON-LD lleva una entrada por variante. «Bajo pedido» sólo aparece con una oferta comprable. | — |
| E · #374 | Personalización en el panel (ADR §4.4): pantalla «Catálogo de referencia», «Imágenes por acabado», «Orden en la tienda», «Destacado», «Configuración comercial» y exclusiones en la paleta. | `0183_catalog_presentation` |
| F · #376 | Venta rápida en caja (ADR §4.5). «Vender equipo por modelo» elige capacidad, color, SIM y región. «Llegó el equipo» crea la variante si hace falta: queda habilitada para la tienda física y nunca publicada en la web, en la misma transacción que el equipo y su Kardex. Un IMEI duplicado responde 409 nombrando el equipo; la operación es idempotente. El proveedor queda en cada equipo. | `0183_stock_unit_supplier` + fusión vacía `0184_merge_presentation_stock_unit_supplier` |
| G · rama `feat/catalog-phase1-closeout` | Cierre (ADR §4.6 y §7). Matriz de pruebas de la lista del propietario (`docs/catalog-reference-test-matrix.md`). Pruebas nuevas: compra web completa desde `/modelo/<slug>` con pasarela falsa (configuración → foto por color → precio por variante → carrito → checkout → pago firmado → pedido con ese equipo); «Agotado» y «Bajo pedido» sin mostrar nunca el stock del proveedor como propio; métricas móviles a 375 px; iPhone 17 Pro e iPhone 16 del archivo real ofrecen exactamente sus opciones en caja y en la ficha; importar dos veces un modelo con precios, fotos y stock no toca nada; dos cajas crean la misma variante; la caja cuenta en la base antes y después. Arreglos: el orden de las capacidades importadas (por tamaño, no por etiqueta), el foco del gestor de acabados (seguimientos de #374) y el localizador de `rich-description.spec.ts` (fallo anterior a la Fase 1). Lista de comprobación del release y orden de despliegue. | — |

**Decisiones del propietario y del coordinador que rigen:**
- D-REF-1…3, D-B-1, D-C-1, D-D-1/2 y D-F-1…10 (ADR §3–§4).
- El maestro nunca es stock.
- Una empresa no ve nada hasta que importa, y lo importado queda oculto.
- Sin licencia demostrada no entra ninguna foto al repositorio. Las fotos de prensa de fabricantes siguen `BLOCKED: LICENSING`; el sistema funciona entero con «Imagen pendiente».

**Migraciones `0181`–`0184`:** todas aditivas (tablas nuevas o columnas con valor por defecto en la base). Una empresa que no usa nada de esto ve exactamente lo de antes.

**Pruebas de PR G:**
- **Backend completo:** 11650 pruebas OK, 10 omitidas (`--parallel 6`, PostgreSQL), tras la revisión de #377.
- **Frontend:** jest 294 suites y 4747 pruebas OK; `tsc` OK; lint con 0 errores (29 avisos anteriores); build OK.
- **E2E de catálogo, configurador, caja y compra web:** 42/42 en 11 specs, contra un backend local con base desechable recién migrada y con el catálogo cargado. La compra web se repitió (2/2) tras el arreglo del desborde. Tras la revisión de #377: compra web, caja, chips importados, presentación, paleta y configurador, 20/20.

**Orden de despliegue** (confirmado por el propietario el 2026-11-20), cada paso con su GO:
1. R12b (`4a3ce34`, `0177`–`0180`) en prod-02, con el predeploy vigente.
2. El release de la Fase 1 sobre la base confirmada, con su propio ensayo. Incluye `0181`–`0184` y la reconciliación a mano del `deploy/Caddyfile` vivo, que tiene una edición local: `diff`, fusión a mano, `caddy validate`, `caddy reload`. Siempre la línea `@limit_image`; las de #366 CRM-INGRESS sólo si el GO las incluye.
3. La importación del catálogo, al final, tras simular qué modelos serían nuevos, reutilizados, conflictos o duplicados.

Las fases 2 (seminuevos) y 3 (inventario general) no se han empezado.

**Fallos anteriores y regresiones:**
- `rich-description.spec.ts:113` es **anterior** a la Fase 1: el «Cancelar» siempre presente de la paleta viene de A1 (#269, 2026-11-12) y ya estaba en `d34df6b`. Se arregló sólo la prueba.
- El foco del gestor de acabados era **nuevo** de PR E. Se arregló con pruebas.
- No se encontró ninguna otra regresión.

**Defecto arreglado en G:** las capacidades nuevas que crea la importación tomaban el orden 0 y se leían por etiqueta («1 TB, 256 GB, 512 GB»). Ahora se ordenan por tamaño. Las opciones que ya existían no se reordenan.

**Revisión visual final (órdenes del propietario, ADR D-PRG-5…8), arreglada con pruebas:**
- El carrito y el resumen del checkout muestran la foto del acabado de la variante con la misma regla que la ficha, o «Imagen pendiente». Antes salía la inicial del nombre.
- Un equipo nuevo ya no dice «Batería: no informado».
- A 375 px, el carrito y el checkout ya no se desbordan con un nombre de variante largo, como «iPhone 17 Pro 256 GB Azul profundo Dual nano-SIM…». Su rejilla de una columna no limitaba el ancho. Era un fallo anterior que los nombres del catálogo de referencia hacían visible.
- Las capacidades importadas se ordenan por tamaño.
- Los chips de color muestran la foto de su acabado, si no la muestra de la empresa, y si no sólo el nombre, nunca el gris neutro del importador. El panel dice «Muestra sin configurar» y deja guardar la muestra. Sin migración: la regla es derivada (D-PRG-6).

**Revisión independiente de #377, arreglada con pruebas:**
- el carrito rotula «Imagen referencial» una foto demostrativa, como la ficha;
- las fotos del carrito se leen una vez para todas las líneas, con consultas acotadas;
- el gris neutro es «sin configurar» en todo color (también los de listas de proveedor);
- las miniaturas de los chips de la caja y de la paleta pasan por el optimizador;
- «Guardar muestra» deja el foco en el color y el campo empieza vacío, así que también se puede elegir el negro;
- la prueba de compra web restaura la configuración de la pasarela que encontró.

**Hallazgo sin cambiar:** la ficha abre en la primera foto por orden y no en la marcada «principal». Si debe mandar la principal, lo decide el propietario.

**Estado: IMPLEMENTADO EN MASTER (A–F) · PR G en rama · NO DESPLEGADO · NADA IMPORTADO EN PRODUCCIÓN.**
- Desplegar necesita un GO del propietario con SHA y alcance.
- Cargar el catálogo de referencia en producción e importarlo para una empresa necesita otro GO, aparte.
- Trampas del release: `docs/NEXT_ACTION.md` y ADR §7.

## 2026-11-19 — CRM-INGRESS · Borde de la tienda para el CRM en el mismo servidor; IP real del cliente en todas las rutas — en PR (sin desplegar)

- **Por qué:** el CRM (otro repositorio) se publicará en el mismo servidor, y 80/443 son del Caddy de la tienda. Además, el `Caddyfile` en producción tenía sin confirmar la confianza en Cloudflare (desde el 2026-10-08); un despliegue desde git la habría perdido.
- **Qué cambia:**
  - `deploy/Caddyfile` recoge en git esa confianza en Cloudflare, que ya está en producción;
  - las rutas de imágenes, evidencias, libros y la importación de productos envían también `X-Forwarded-For {client_ip}`: con Cloudflare, Django veía ahí una IP de Cloudflare y esos límites se compartían por ubicación de Cloudflare;
  - `import /etc/caddy/sites.d/*.caddy` al final: sin la carpeta montada no importa nada.
- **Opt-in:** `deploy/compose.crm-ingress.yml` (sólo `caddy`: red `shared-ingress` con IP fija, `sites.d`, `CRM_SITE_HOST`) y `deploy/sites.d/crm.caddy` (TLS, topes de cuerpo del CRM con 413, como mucho 1 MiB en memoria por cuerpo, `X-Forwarded-For`/`-Host` sustituidos). Backend, frontend y PostgreSQL no cambian. Procedimiento y vuelta atrás: `docs/crm-mismo-servidor.md`.
- **Pruebas:**
  - `caddy validate` con y sin `sites.d`;
  - `docker compose config` con el override;
  - laboratorio con los dos Caddy reales, 29/29: IP real, sin falseo, tasa por cliente, WebSocket, `/health` 404, 413 con y sin `Content-Length`, sin query en los logs;
  - revisión adversarial independiente.
- **Revisión independiente previa al merge:** `X-Forwarded-Host` = el Host en todas las rutas (el de un cliente llegaba a través de Cloudflare); `backup.sh`, `restore.sh` y `C` añaden el override del CRM solos cuando `CRM_SITE_HOST` tiene valor; la red lleva `--ip-range` para que nadie ocupe las IP fijas; indentación con tabuladores.
- **Sin migración.** Aplicar cuando el CRM se despliegue: requiere GO del propietario.

## 2026-11-18 — WIN-003D-1 · Plazo para las llamadas a la cola de Windows del agente — en PR (sólo el agente de la PC, sin servidor ni migración)

- **Por qué:** era el riesgo que bloqueaba el despliegue de WIN-003C. Una llamada a `winspool` colgada (controlador o spooler) dejaba al agente parado para siempre; el propietario eligió corregirlo antes de instalarlo.
- **Qué cambia (agente 1.3):**
  - cada llamada a la cola tiene un plazo (`printer_timeout + spool_wait_seconds + 20 s`, 50 s por defecto, por debajo del préstamo de 90 s);
  - si no vuelve: el ticket queda **retenido** (INCIERTO: pudo salir o salir tarde, nunca se reintenta solo), se avisa al servidor y el agente **termina**;
  - al arrancar, antes de pedir trabajo, comprueba que la cola responde; si sigue colgada, no pide nada (los tickets esperan sin gastar intentos y el panel lo ve «Desconectado»);
  - `--check` tampoco se cuelga;
  - tras un cuelgue deja un aviso junto al diario y no pide trabajo hasta que una persona ejecute `--check` con la cola lista (revisión de #352: un controlador colgado con el spooler respondiendo habría dejado un ticket incierto por reinicio); en Windows termina con `TerminateProcess`; el plazo nunca llega a 80 s;
  - `install-task.ps1`: además del arranque con el equipo, la tarea se arranca cada 5 min si no está en marcha (con `IgnoreNew` y el candado del diario nunca hay dos).
- **Sin cambios** en el servidor, el contrato ni la base: no hace falta desplegar nada; el agente se copia a la PC.
- **Pruebas:** agente Windows y TCP 100/100 (13 nuevas: llamada colgada → retenido y aviso; termina sin pedir más; tras reiniciar, el retenido no se reimprime aunque la llamada colgada lo imprimiera tarde; cola colgada al arrancar; `--check`; entrega normal; plazo por debajo del préstamo).

## 2026-11-19 — P0 COMPROBANTES: notas de venta, tickets, boletas y facturas (en master, sin desplegar)

Programa pedido por el propietario: notas de venta profesionales y personalizables, tickets legibles y un diseño mejorado de boleta y factura, **sin alterar la naturaleza fiscal** de ningún documento.

| PR | Qué | Migración |
|---|---|---|
| #345 | Diseño por empresa v2: título comercial validado, logo (mm, alineación, tope de alto), interruptores, mensajes posventa, comercial y de agradecimiento, garantía, orden de bloques, modo de desglose, densidad, vista previa real antes de guardar | 0177 |
| #346 | «Delivery Arequipa» deja de filtrarse a otras empresas (ciudad antes de la coma) | — |
| #347 | Reparto del descuento de promoción por línea como función pura, con el XML idéntico | — |
| #348 | Nota sin leyendas (decisión definitiva del propietario), goldens ESC/POS y paridad entre formatos, prefijos F/B rechazados | — |
| #349 | Descripción, variante y precio de lista congelados por línea; diseño congelado al emitir la nota | 0178 |
| #350 | Descuentos por línea y globales, «Desglose referencial» de base e IGV, efectivo recibido y vuelto | — |
| #351 | Boleta y factura en A4 y 80 mm: jerarquía, logo, mensajes después del bloque obligatorio y diagonal BETA visible | — |
| #353 | Logo en la nota térmica, tope de alto de 24 mm y vista previa ESC/POS en el panel | — |
| #354 | Composición premium de la nota en A4 y 80 mm, con acento de la empresa con contraste ≥ 3:1 | — |
| #355 | Boleta y factura térmicas: logo, distribución y mensajes | — |
| #356 | Paginación de la nota A4: sin totales huérfanos ni hojas casi vacías | — |

**Garantías fiscales (probadas):**
- El SHA-256 del XML firmado es idéntico.
- Los textos fiscales tienen las mismas palabras, el mismo número de veces, y en la térmica las mismas líneas.
- El QR se lee de vuelta desde los bytes.
- Series, importes, leyenda de representación impresa, estado, BETA y rechazada no cambian.
- Los mensajes del diseño sólo aparecen después del bloque obligatorio. Se filtran nombres y ecos fiscales (SUNAT, estados, validez, IGV, números con forma de RUC), y un texto guardado que no pase el filtro se descarta al imprimir.

**Identificación de la nota:**
- Ninguna leyenda: decisión del propietario, con la base legal en `docs/nota-de-venta-identificacion.md`, pendiente de confirmación por el contador.
- La separación respecto de boleta y factura es estructural: título que no puede ser una denominación fiscal, numeración NV- nunca F/B, sin QR ni hash, y ninguna palabra fiscal en la nota.

**Paquete de muestras sintéticas** (18 documentos, 7 escenarios, A4, 80 mm y ESC/POS):
- Los importes coinciden con la venta en los tres formatos, sin discrepancias.
- Ninguna nota contiene palabras fiscales.
- Se hallaron defectos de paginación y se corrigieron en #356.

**Pendiente con el asesor tributario:**
- Datos no tributarios en boleta y factura (vendedor, IMEI, garantía).
- Fila «Descuentos globales».
- IGV + IPM.
- Operaciones exoneradas e inafectas.
- Congelar el diseño de boleta y factura.
- Columna V. unitario de lista con promoción por línea en boleta y factura A4: es correcta según el XML, pero en el papel no cuadra.

**Pendiente de prueba:** impresora térmica real. Algunas de 80 mm sólo imprimen 512 puntos.

## 2026-11-18 — R9 y R10 DESPLEGADAS · producción `21aae0f`, esquema `0176`

Despliegue secuencial con GO del propietario para cada SHA exacto («GO despliegue 395728c» y «GO despliegue 21aae0f»).

| Release | SHA | Hora (Lima) | Migraciones | Copia previa |
|---|---|---|---|---|
| R9 | `395728cd976bbfebcb57a7226b6d17254f40e467` | 09:32 | `0171`, `0172` | `db-20261118-093158` |
| R10 | `21aae0f00817809f70b1bf3db0471cdc920c8f49` | 09:34 | `0173`–`0176`, aplicadas en el primer intento de los tres previstos, `lock_timeout` 3 s | `db-20261118-093405` |

- **Imágenes:** R9 backend `90178a51eb03` / frontend `2ce4aeb36df3`; R10 backend `5b6f7e9edabd` / frontend `791390125376`.
- **R10 contiene:** #330, #331, #332, #333 (impresoras, `0173`, fusionado como `b17bcdc7`; las entradas anteriores que lo dan por borrador quedaron desactualizadas), #335 serie opcional con IMEI (`0174`), #336 anular ingreso y cambiar variante (`0175`), #337 traslado de equipos por lectura (`0176`), #338 valorización de traslados.
- **Healthcheck:** todos los puntos OK tras cada despliegue (base, migraciones, pagos, WhatsApp, finanzas, pedidos, abastecimiento, apartados, integraciones, copia, disco 49 %).
- **Humo HTTP sin sesión:** 18 rutas con 200. Las del panel (`/admin/...`) devuelven 200 porque sirven la página; sus datos piden sesión, y la API del panel sin sesión responde 401; 0 errores en los registros al cambiar y un minuto después.
- **Verificación posterior (sólo lectura), 8 de 8:**
  - inventario igual que antes del despliegue (14 productos, 11 filas de stock, 205 unidades, 43 movimientos, 2 equipos);
  - diseño público V3; `/v4` con noindex y fuera del sitemap;
  - preparación del catálogo: 11 comprobaciones;
  - panel sin sesión: 401;
  - canónica y datos estructurados;
  - las 3 políticas legales con 200.
- **Integridad de inventario:** huellas de productos, stock, Kardex, equipos, pedidos y políticas idénticas antes y después de ambos despliegues. Invariante I1 (estante de equipos = equipos disponibles): 0 descuadres. 0 índices inválidos. 0 transferencias.
- **Kardex:** sin filas nuevas por el despliegue; el humo funcional del Kardex (recepción con costo, traslado con salida y llegada al mismo valor) se ejecutó sobre la copia aislada, no en producción.
- **Ensayos previos (copias aisladas de la copia del 2026-11-18):**
  - rutas R7→R9→R10 y R7→R10;
  - imágenes R9 y R7 sobre el esquema R10;
  - humo funcional profundo R10: 32 de 32 (R9 sobre el esquema R10: 22 de 22);
  - `0175` con 200 002 equipos: unos 3 s.
- **Vuelta atrás disponible:** `sh backups/release-r10/rollback_r10.sh` en `/srv/blackdogstore` (copia durable; SHA-256 empieza por `cde0024008bb`; también en `/tmp`) vuelve el código a R9 (`release-395728c`). El esquema R10 es compatible con el código de R9 y de R7.
- **Restricciones de la vuelta atrás del esquema** (`rollback_r10.sh schema`, hasta `0172`). Se detiene, sin cambios a medias, si existe:
  - un equipo anulado cuyo IMEI o serie volvió a entrar en otro equipo (guardia de `0175`, ensayada en el servidor);
  - un equipo en una transferencia (guardia de `0176`, ensayada en el servidor);
  - un equipo sin número de serie (`0174` no puede volver a exigir la serie; falla de forma atómica).

  Esos casos se resuelven antes; nunca se fuerza.
- **Incidencia corregida:** el punto 5 del script de verificación posterior (`f_postcheck_r8c.sh`) esperaba una lista y `catalog_readiness.readiness` devuelve un diccionario: el script falló, no la aplicación. Se comprobó aparte (11 comprobaciones; «Capacidad» en advertencia, como estaba previsto) y se corrigió el script para R10, que pasó 8 de 8.
- **Panel de R9 con un equipo sin número de serie** (sólo importa para volver el código a R9):
  - primera prueba: **401** (sin sesión válida), **no cuenta como verificación**;
  - segunda prueba, sobre una copia aislada, como miembro de la empresa con `inventory.view` e `inventory.adjust`: la API del panel de R9 responde 200 con ese equipo en la lista de equipos, la búsqueda, el filtro por estado, el stock y el Kardex; el humo funcional de R9 pasa 22 de 22;
  - **sin verificar en navegador:** cómo pinta el frontend de R9 ese equipo. Lectura del código de `395728c`: las vistas sólo muestran `serial_number` como texto (vacío si falta) y algunas etiquetas de accesibilidad dirían «null»; los `.trim()` sobre la serie son de borradores locales del formulario, no de datos de la API. No se espera un fallo, pero no está comprobado en pantalla.

## 2026-11-16 — WIN-003C · PRINT-USB-MODEL: impresoras USB del equipo del agente, por id estable — PR #333 en borrador, sin fusionar, sin desplegar (MIGRACIÓN 0173)

- **Rama:** `feat/win003c-print-usb-model`, publicada como PR #333 (DRAFT) con autorización del propietario; sincronizada con `master` `d476874c` (incluye #313 `ec44bc30` y `0172_storefront_design`), que ya contiene WIN-003B (#313 fusionado, con su revisión final: fallos a medio escribir en colas de impresión inmediata quedan INCIERTOS). Fusionarla y desplegarla requieren otra aprobación.
- **Modelo (migración `0173_printer_local_queue`, aditiva, depende de `0172_storefront_design` —P2-F5a, ya en master—; renumerada de 0172 a 0173 al entrar `0172_storefront_design`, para no abrir una segunda hoja; nunca se publicó con otro número):**
  - `Printer.connection` admite `local_queue` además de `network` (por defecto);
  - `host` puede quedar vacío, con un `CheckConstraint` que exige dirección en `network` y ninguna en `local_queue`. Una USB nunca lleva una IP inventada; las impresoras existentes no se tocan;
  - `PrintAgent.last_connections` guarda lo que el agente declaró, para el panel;
  - las tres columnas nuevas llevan `db_default`: el código anterior sigue creando agentes y encolando tickets sobre el esquema `0173` (al desplegar, o tras volver atrás sólo el código);
  - revertir la migración se niega mientras exista alguna impresora `local_queue`.
- **Contrato del agente (aditivo):**
  - el claim admite `{"connections": [...], "printers": [ids]}`, con validación estricta (400). Sólo filtra **dentro de la empresa y la sucursal del token**;
  - sin declaración, el agente se trata como anterior y sólo recibe `network`. Lo que un agente no puede imprimir sigue en la cola sin gastar intentos;
  - la respuesta añade `printer.id` y `printer.connection`.
- **Inciertos en el servidor:**
  - `outcome` `queued_not_printed`/`refused` da el trabajo por fallido de inmediato. El incierto lleva siempre `INCIERTO`, y sólo lo marca el `outcome`, no el texto;
  - reenviarlo exige `confirm_not_printed`, queda auditado (`confirmed_not_printed`) y cambia el `uid`, para que el agente lo imprima.
- **Agente:**
  - `printers` por `id:<n>` (nombres sólo con un servidor anterior, sin mezclar);
  - declara conexiones e ids;
  - rechaza una incoherencia transporte↔conexión;
  - límite de 1 MiB por ticket.
- **Panel:**
  - conexión «Red del local» o «Equipo del agente (USB)», sin dirección para la USB, con su id visible;
  - agente «En línea» o «Desconectado», y aviso si no hay ningún agente compatible conectado;
  - «Entregado a la impresora» en lugar de «Impreso» (también en la caja);
  - reenvío de inciertos en dos pasos.
- **Sin cambios en:** cobro, pagos, stock, SUNAT, numeración, autenticación ni capacidades.
- **Pruebas** (PostgreSQL 16 en Windows, base de test aislada):
  - 435/435 OK sobre `5becdf49` (impresión, agente, fiscal, notas, cancelación y POS), sin omitidas;
  - Jest de impresión 17/17, `tsc` y ESLint limpios;
  - tras sincronizar con `d476874c` y renumerar a `0173`: 446/446 OK (impresión, agente, fiscal, notas, etiquetas, cancelación y POS), 0 omitidos; ensayo de migración en base desechable (ida, vuelta negada con una USB, vuelta sin ella, parada ante una impresora de red sin dirección);
  - tras sincronizar con `ec44bc30`: impresión USB, agente Windows y TCP, impresión, API, pago→ticket, fiscal y notas 230/230 OK, 0 omitidos; Jest 17/17, `tsc` y ESLint limpios;
  - `makemigrations --check` sin cambios; una sola hoja (`0173_printer_local_queue`); `migrate --plan` aplica `0172_storefront_design` y después `0173`.
- **Migración, sobre una base desechable que después se borró:**
  - la ida conserva la impresora de red existente;
  - la vuelta atrás se niega con una USB y funciona sin ella;
  - una impresora de red sin dirección detiene `0173` con sus ids, sin tocar nada.
- **Revisión independiente:** sin P0 ni P1.
  - **P2, corregido:** dos confirmaciones simultáneas de «no salió» reenviaban dos veces, con dos uid. Ahora `retry` bloquea la fila y vuelve a comprobar.
  - **P3, corregidos:** el agente por nombre ya no declara `local_queue`; «en línea» es por impresora (`last_printers`, una consulta por lista); el incierto es un campo (`PrintJob.uncertain`); el foco se gestiona en la confirmación.
  - **Segunda revisión, sin P0–P2; corregidos:** lista `printers` vacía rechazada e ids acotados a bigint; el reenvío confirmado lleva `expected_uid` (409 si el trabajo ya se reenvió); la auditoría sale de la fila bloqueada y un trabajo desaparecido responde 404; foco tras el reenvío y cierre con recarga ante un error; README para actualizar una USB de WIN-003B configurada por nombre.
- **P3 heredados de #313, cerrados en esta rama:** en una cola «directamente a la impresora», 0 bytes aceptados ya no cuenta como fallo seguro; el motivo de un retenido conserva el error de Windows; la respuesta del servidor tiene un tope de 4 MiB; un test fija que no se siguen redirecciones; el instalador rechaza uniones o enlaces en su carpeta, resuelve una ruta relativa desde la carpeta actual y admite `log_file` vacío. Siguen abiertos: las llamadas a `winspool` sin tiempo límite y la cuenta por defecto del instalador (mejor una cuenta estándar dedicada).
- **Revisión adversaria de #333:** sin P0 ni P1.
  - **P2, corregido:** el servidor aceptaba confirmar un incierto sin `expected_uid` (una pestaña vieja o una llamada directa podían reenviar a ciegas un ticket ya reenviado). Ahora es obligatorio: 400 sin él, 409 si no coincide;
  - **P3, corregido:** un rechazo por ruta incoherente (panel ≠ `config.json`) se declara `refused` y falla de inmediato, sin gastar cinco intentos;
  - **P3, pendientes:** el diario no purga los `held` antiguos; la auditoría del reenvío no guarda uid viejo y nuevo; cambiar de sucursal una impresora con trabajos pendientes; dos PC que declaran el mismo `id:` (configuración errónea, como ya pasaba en red); el indicador «en línea» oscila si dos PC comparten token; los tests de la migración llaman a sus funciones, el ensayo real se hace en base desechable;
  - **antes de desplegar:** desplegar el servidor antes que los agentes por `id:`; en un sitio WIN-003B por nombre, cambiar panel y `config.json` antes de actualizar el agente; los trabajos pendientes de una impresora que cambia de conexión esperan a un agente compatible o caducan.
- **Auditoría final antes de fusionar (WIN-003C-MERGE):**
  - **P2, corregido:** las columnas nuevas no tenían valor por defecto en la base. Probado con el código real de `master` `d476874c` sobre una base desechable migrada a `0173`: crear un agente fallaba (`IntegrityError` en `last_connections`) y cada ticket automático habría dejado de encolarse (la venta sigue: el encolado tiene su propio punto de guardado). Con `db_default`, el código anterior crea agentes, elige la impresora de red y no reclama nada de una USB desactivada;
  - **vuelta atrás no destructiva:** sólo del código. El esquema `0173` se queda. **Orden:** primero revocar (o detener) el agente USB y esperar dos minutos a que caduquen sus préstamos; después **desactivar** las USB (el código anterior no reclama ni encola trabajos de una impresora inactiva; no hay que reactivarlas desde el panel anterior). No se borra ningún `PrintJob` ni documento. Revertir `0173` sólo procede sin ninguna `local_queue`; con historial, el `PROTECT` lo impide y es lo correcto. El código anterior compatible es `master` `d476874c` o posterior (esquema ≥ `0172`).
- **Segunda revisión adversaria (código final): GO, sin P0 ni P1.** Confirma las correcciones anteriores.
  - **P2, corregido:** desactivar una impresora mientras el agente imprimía dejaba el trabajo fallido sin más; un reintento lo mandaba a otra impresora con el mismo uid y otro agente lo imprimía. Ahora queda INCIERTO (confirmación y uid nuevo);
  - **P2, corregido:** un agente por nombre (como uno anterior) recibe toda la red de la sucursal; declarar `refused` en una impresora ajena la quitaba al agente que sí la tiene. Ahora `refused` sólo con `id:`;
  - **P3, documentados:** con el código anterior no reactivar una USB desde el panel (no imprime, gasta intentos); un error de restricción en el PATCH sale con un mensaje genérico (la validación lo evita); un préstamo que caduca en el último intento queda fallido sin marca de incierto (comportamiento anterior, sólo con dos agentes de red en una sucursal);
  - **bloquean el despliegue, no la fusión:** las llamadas al spooler sin tiempo límite (vigilancia o aceptación documentada antes del piloto) y un ensayo de `0173` ida y vuelta sobre una copia de producción, con la comprobación de impresoras de red sin dirección.
- **Pendiente:**
  - revisión y fusión de #333 (requiere aprobación);
  - desplegar por etapas y con vuelta atrás (plan en el informe WIN-003C);
  - deuda: la auditoría del PATCH sólo guarda los campos cambiados, no sus valores antes y después;
  - un trabajo que ningún agente puede tomar sólo caduca si algún agente de esa sucursal pregunta (comportamiento anterior).

## 2026-11-17 — INV-OPENING-01 (Excel) · Inventario inicial en la carga de equipos — en PR (sin desplegar, sin migración)

- **Cambio:** la carga Excel de equipos pregunta el «Tipo de ingreso», como «Recibir mercadería»: «Compra a proveedor» (por defecto) o «Inventario inicial». Un inventario inicial queda como `INITIAL_STOCK` en el Kardex.
- **Regla:** la misma que la recepción (`receipt_services.opening_problem`). Una fila de un artículo con historial en esa sucursal, o con stock sin movimiento que lo explique, es error de fila. `apply_units` vuelve a comprobarlo y rechaza todo el archivo si el estante cambió desde la previsualización.
- **Compatibilidad:** los trabajos previsualizados antes de este cambio siguen como compra. La opción se guarda en `options_snapshot.entry_kind`.
- **Pruebas:** `test_unit_import_opening` (5, en rojo primero) junto con las suites de carga de equipos: 56 OK en PostgreSQL. Jest de la pantalla: 9 OK. `tsc` y eslint limpios.

## 2026-11-17 — FONTS-LOCAL-01 · Fuentes servidas desde el proyecto — en PR (sin desplegar)

- **Por qué:** la build descargaba Inter, Unbounded y Montserrat de Google Fonts y fallaba de forma intermitente (`@vercel/turbopack-next/internal/font/google/font`). Pasó en dos builds de release y en varias CI.
- **Cambio:** `next/font/local` con los `.woff2` variables (subconjunto latino, el mismo de antes) en `frontend/app/fonts/`. Mismas variables CSS (`--font-body`, `--font-display`, `--font-v4`), así que no cambia el aspecto.
- **Procedencia y licencia:** `@fontsource-variable/{inter,unbounded,montserrat}@5.3.0`, sacados con `npm pack` (no son dependencias). SIL Open Font License 1.1, con el texto en `*/OFL.txt` y el SHA-256 de cada archivo en `app/fonts/README.md`.
- **Pruebas:** Jest 4 350 OK, `tsc` limpio y `next build` con Turbopack sin red de fuentes (3 `.woff2` en la salida). `.dockerignore` no excluye `app/fonts`.

## 2026-11-17 — INV-OPENING-01 · Compra o inventario inicial en «Recibir mercadería» — en PR (sin desplegar, sin migración)

- **Por qué:** la auditoría del ingreso vio que una recepción siempre quedaba como compra (`PURCHASE_ENTRY`), también el stock que la tienda ya tenía al empezar a usar el sistema.
- **Cambio:**
  - el paso 1 pregunta el «Tipo de ingreso»: «Compra a proveedor» (por defecto, como antes) o «Inventario inicial»;
  - un inventario inicial queda como `INITIAL_STOCK` en el Kardex, por cantidad o por equipo, con su costo, y con el motivo «Inventario inicial …»;
  - la revisión y el resultado dicen el tipo.
- **Regla:** sólo se acepta en un estante sin historial en esa sucursal, la misma regla que la importación de stock (§31). Un artículo con movimientos, o con stock que ningún movimiento explica, se rechaza por línea con el código `opening_has_history` y el consejo de registrarlo como compra. `confirm` vuelve a comprobarlo, así que una vista previa vieja no lo salta.
- **Otros conceptos autorizados:** devoluciones, correcciones y entradas manuales siguen en Movimientos. La API de Movimientos sigue sin poder escribir un inventario inicial a mano.
- **Sin cambios:** los movimientos ya registrados, la idempotencia (el tipo forma parte de la huella) y la multiempresa. Los borradores anteriores se leen como compra.
- **Pendiente:** la carga Excel de equipos sigue registrando compra; necesita su propia opción en la vista previa.
- **Pruebas:** `test_inventory_receipts_opening` (10, en rojo primero) y las suites de recepción, borradores y guardas (151 OK en PostgreSQL); Jest 4 352 OK, `tsc` y eslint limpios.

## 2026-11-17 — INV-INTAKE-GUARD-01 · Guardas de ingreso de equipos — en PR (sin desplegar, sin migración)

- **Por qué:** auditoría del ingreso (huecos B3 y B4). Una variante de equipo se recibía por cantidad por defecto y después ya no podía pasar a por equipo. Un equipo «Usado» entraba en una variante nueva y la web lo vendía como nuevo, al precio de nuevo.
- **Regla de equipos, en todas las puertas:** `stock_unit_services._clean_row` (lo usan `receive_units` y `clean_unit`) rechaza un equipo usado (estado «used» o con estado estético) en una variante nueva de un modelo, y un equipo «new» en una variante seminueva (`condition_line_mismatch`, con `field`). Un equipo sin estado en una variante seminueva se guarda «used». Lo cumplen «Recibir mercadería», «Registrar equipo», la carga Excel de equipos, la recepción de proveedores y «Registrar artículo». Caja abierta y reacondicionado entran en una variante nueva con aviso, a la espera de la decisión del propietario. Los productos fuera del catálogo de modelos siguen aceptando cualquier estado.
- **Regla de cantidades, en el único escritor del Kardex:** `inventory_services.create_stock_movement` rechaza un `purchase_entry` o un `initial_stock` por cantidad de una variante seminueva que no va por equipo (`UsedRequiresUnitsError`, `used_requires_units`). Cubre Movimientos, la API v1, el stock inicial al crear un producto, la recepción de proveedores y la carga Excel de stock en modo inicial (en esta última, como error de fila). Las tres vistas de movimientos responden 400 con `code`. **No se guardan** (mueven stock que ya es de la empresa): salidas, correcciones, la «entrada manual» (la usa «ajustar inventario»), devoluciones (`return_entry`, `return_unit`, devoluciones de cliente y de pedidos cancelados), reversos de servicio técnico y transferencias.
- **Recibir mercadería:** `check()` (que también corre en `confirm`) da los mismos rechazos por línea, con `codes`. Una línea por cantidad de una variante nueva que aún podría ir por equipo entra con el aviso codificado `quantity_locks_tracking`. Interfaz: una variante de un modelo empieza «Contar por equipo». Desmarcarla en una variante nueva pide confirmar un aviso de que no se puede deshacer; en una seminueva la casilla queda fija. El estado se ofrece según la línea. La revisión destaca `quantity_locks_tracking`.
- **Otras pantallas:** «Registrar equipo» empieza en el estado de la línea y no ofrece el opuesto. «Recibir mercadería» desde un producto lleva al asistente cuando es una variante de un modelo (`receiveHref`). La lista pegada recibe `product_model_id` del buscador (`text_preview_match`).
- **Carga Excel de equipos:** la misma regla, como error de fila. `apply_units` la vuelve a comprobar. Si cambió la línea de la variante, dice que cambió el catálogo; si el trabajo se previsualizó antes de esta regla, dice «Las reglas de condición cambiaron desde la previsualización: vuelve a subir el archivo».
- **Sin cambios:** el stock existente, la multiempresa y la idempotencia. Un rechazo no escribe nada: ni Kardex, ni equipos, ni el cambio a por equipo.
- **Revisión independiente (corregida con TDD):**
  - la regla sólo estaba en la recepción y en la carga de equipos. «Registrar equipo» y Movimientos la saltaban, y ahora vive en `_clean_row` y en `create_stock_movement`;
  - un estado estético oculto en una variante nueva se seguía enviando. Ahora el selector sigue visible mientras haya uno, y `validateLines` lo marca;
  - la lista pegada revisaba con `is_serialized` y agregaba con `countsByUnit`. Ahora usa `countsByUnit` en ambos pasos, y el control de IMEI repetidos incluye las líneas por equipo;
  - a las variantes de la lista pegada les faltaba `product_model_id`;
  - un trabajo de carga previsualizado antes de la regla no daba un mensaje propio.

## 2026-11-17 — INV-INTAKE-BULK-01 · Ingreso rápido en «Recibir mercadería» — en PR (sin desplegar, sin migración, sólo interfaz)

- **Por qué:** la auditoría del ingreso (2026-11-17, fricciones 2, 3, 4, 7 y 10) mostró que cientos de equipos se cargaban fila por fila.
- **«Pegar varios»** en cada línea por equipo: series e IMEI pegados (uno por línea, o separados por espacio, coma, punto y coma o tabulador). Un valor de 15 dígitos que supera Luhn va al IMEI; cualquier otro, a la serie. «Serie IMEI [IMEI 2]» en la misma línea es un solo equipo. La vista previa cuenta lo que entra, los repetidos, lo que ya está en la línea y lo que no se reconoce (un IMEI que falla el dígito de control, una serie con formato imposible), siempre enmascarado (•••• y los 4 últimos, como la revisión). Nada se agrega hasta «Agregar N equipos». Hasta 500 códigos por vez; con más no agrega nada.
- **«Aplicar a todos»:** costo (sólo con `costs.view`), estado estético, batería y precio propio (sólo en una variante de seminuevos, y el precio sólo con `products.manage`). Por defecto sólo completa lo vacío; «Reemplazar también lo que ya está escrito» lo pisa. Grado y batería no se escriben en un equipo marcado «Nuevo».
- **Volver a escanear un accesorio** (su código exacto) suma +1 a su línea por cantidad y lo anuncia (`role="status"`); el cursor sigue en el buscador. Elegido por nombre, o si es un equipo con serie, sigue como antes.
- **Atajo Ctrl/⌘+Enter** en «Artículos»: hace lo mismo que «Siguiente: revisar» (mismas comprobaciones). Se anuncia en la ayuda y con `aria-keyshortcuts`.
- **«S» de la caja de Apple (NO VERIFICADO):** una serie de 13 caracteres que empieza con «S» seguida de una serie Apple de 12 muestra «¿Quitar la S inicial?». Nunca se quita sola. En «Pegar varios» es una casilla desmarcada.
  **Quitada el 2026-11-27** (D-SCAN-1, #453): ninguna equivalencia de serie sin fuente verificada; la serie queda como se leyó.
- **Archivos:** `lib/receive-bulk.ts` y `components/ReceivingUnitsBulk.tsx` (nuevos); en `ReceivingLinesEditor.tsx`, tres inserciones y el +1 de `pick`; en `ReceivingWizard.tsx`, el atajo.
- **Revisión independiente (corregida con TDD):**
  - con un lector que sólo teclea, la primera lectura llevaba el cursor a «Cantidad» o a «Contar por equipo», y las siguientes se escribían allí (la cantidad llegaba a 100000) o se perdían. Ahora una línea por cantidad abierta por su código exacto deja el cursor en el buscador. El +1 sólo suma sobre un entero de 1 a 99999; si no, avisa y no toca nada. Nunca recorta al máximo;
  - el texto de «Pegar varios» se perdía al cerrar el panel, al pasar a «Aplicar a todos» o al seguir con Ctrl/⌘+Enter o «Siguiente». Ahora lo guarda el asistente (sólo en memoria, nunca en el borrador). Los paneles cerrados se ocultan, no se desmontan. «Siguiente» se detiene con un aviso mientras quede texto sin agregar;
  - una línea mixta («iPhone 13 NEGRO <IMEI>») se partía en equipos falsos. Ahora una línea con varios códigos sólo vale como «serie IMEI [IMEI 2]», «IMEI IMEI 2» (un equipo), sólo series o tres o más IMEI. Cualquier otra se rechaza entera y se lista enmascarada;
  - un IMEI en grupos sólo se une con la agrupación real de `inventory-text-preview` (`groupedImeiOf`) y si algún grupo es demasiado corto para ser una serie. Así «12345678 1234568» son dos series, no un IMEI;
  - una serie ya conocida que llega con otro IMEI, o con una serie y un IMEI de dos equipos distintos, se lista como conflicto enmascarado y no se agrega a medias;
  - tras «Agregar N equipos» el cursor va a la serie del primer equipo agregado.

## 2026-11-17 — INV-UNIT-CORRECT-01 y SERIAL-TRANSFER-01 · Dos ADR en PROPUESTA, esperan al propietario — sólo documentación (sin código, sin migración)

- **Origen:** huecos bloqueantes B1 y B2 de la auditoría del ingreso de inventario del 2026-11-17 (PR propuestos #4 y #5).
- **`docs/adr-unit-correction.md` (INV-UNIT-CORRECT-01):**
  - «anular ingreso»: un `CORRECTION_NEGATIVE` y el estado nuevo `voided`, que libera el IMEI y la serie con restricciones únicas parciales;
  - «mover a otra variante del mismo modelo»: un par de correcciones;
  - sólo para un equipo disponible cuyo único movimiento es su entrada;
  - corrige una suposición del encargo: un equipo con serie no mueve ningún costo promedio, porque lleva su costo específico (DC1);
  - decisiones UC-D1 a UC-D11.
- **`docs/adr-serial-transfer.md` (SERIAL-TRANSFER-01):**
  - tabla `StockTransferUnit` y estado `in_transit` del equipo;
  - despacho y recepción por lectura, con `TRANSFER_OUT` y `TRANSFER_IN` que llevan `unit_ids`;
  - las carreras se resuelven con el bloqueo de estante que ya existe;
  - la vuelta atrás de código sólo se permite sin equipos en tránsito;
  - decisiones ST-D1 a ST-D11.
- **Estado:** nada implementado. Las dos migraciones tocan `StockUnit.status`, así que se escriben una después de la otra cuando el propietario decida.

## 2026-11-17 — RESOLVER-CAPACITY-FALLBACK · El asistente de proveedores lee la capacidad como la lista pegada — en PR (sin desplegar, sin migración)

- **Por qué:** producción tiene «Capacidad» (texto, rol «Otro», 4 opciones) y «Color» (color, rol «Otro», 2 opciones). La lista pegada encontraba la capacidad por su nombre (A1b), pero el asistente de proveedores sólo por rol, así que en producción nunca la leía.
- **Ahora:** `configuration_resolver.roles_of` aplica la regla A1b. Si ningún atributo tiene rol Capacidad, cuenta como capacidad el ÚNICO atributo con rol «Otro» cuyo nombre cumple `_CAPACITY_NAME` (importado de `catalog_proposal`). Con dos o más nombres así, ninguno. Un rol Capacidad explícito sigue ganando. `role_for` (lista de alias) usa la misma regla. DEC-CATALOG-CAPACITY-NAME-01.
- **«Preparación del catálogo»:** capacidad sólo por nombre es ahora un aviso, no una falta: «"Capacidad" se reconoce por su nombre; asígnale el rol Capacidad para no depender del nombre». Con la forma de producción quedan dos avisos (capacidad y color) y ninguna falta por rol.
- **«Opciones de este modelo»:** «Guardar paleta» envía `expected_option_ids` con la paleta leída, igual que «Paletas por armar».
- **Conflicto al guardar la paleta (pedido del propietario):** ante un 409 `stale` no se pierde lo marcado.
  - Se guarda sólo en la memoria del componente; nunca en localStorage ni sessionStorage.
  - Se relee la paleta y se comparan «En el servidor ahora» y «Tus cambios sin guardar»: opciones agregadas y quitadas por atributo y rol, con sus nombres. El aviso toma el foco; mientras se decide, las casillas y «Guardar paleta» quedan bloqueadas.
  - «Usar la versión del servidor» descarta lo propio.
  - «Aplicar mis cambios sobre la versión actual» arma la selección como servidor + lo que agregaste − lo que quitaste, contado sobre la paleta que habías leído. No guarda: hace falta pulsar «Guardar paleta», que envía como `expected_option_ids` la versión del servidor. Si vuelve a chocar, se repite el mismo paso.
- **Revisión independiente (corregida con TDD):**
  - un alias de color con separador («rojo y negro») se aceptaba en un atributo de tipo color con rol «Otro» cuando otro atributo tenía el rol Color. Si después se quitaba ese rol, quedaba un alias de color partido. Ahora se rechaza si el rol leído es Color **o** si el atributo es de tipo color, al crear y al editar;
  - `_CAPACITY_NAME` pasa a `store/catalog_constants.py`, un módulo sin importaciones de `store`, para que la importación del resolutor nunca sea circular. `catalog_proposal` conserva el nombre para quien lo lea.
  - revisión rápida de la recuperación del conflicto:
    - «Crear variante» no se bloqueaba durante el conflicto; ahora sí;
    - una opción que añadiste y otra persona borró quedaba marcada sin verse y se enviaba al guardar. Ahora «Aplicar mis cambios» se queda sólo con las opciones que existen, la comparación la nombra en «Opciones que ya no existen» con su nombre de antes y el aviso dice «Una opción que añadiste ya no existe: …»;
    - cada control bloqueado por el conflicto apunta con `aria-describedby` a la explicación, y las dos opciones, mientras se relee, apuntan a «Leyendo la paleta actual…»;
    - el panel de la paleta lleva `key={modelId}`: un borrador o un conflicto de un modelo nunca aparece en otro.

## 2026-11-17 — PALETTE-SUGGEST-01 · Proponer la paleta desde las variantes — en PR (sin desplegar, sin migración)

- **Por qué:** producción tiene 0 de 31 modelos con paleta; sin ella el asistente de proveedores y la lista pegada no validan variantes, y eso frena registrar el inventario.
- **Propuesta:** la unión de las opciones que ya usan las variantes del modelo (nuevas y seminuevas, activas e inactivas), sólo de la empresa. Cuentan todos los roles, también «Otro»: `set_palette` acepta cualquier opción de la empresa y producción tiene hoy su «Capacidad» y su «Color» con rol «Otro». Nunca escribe ni audita.
- **Ficha del modelo:** `model_palette.payload` trae `suggested_option_ids` (sin consultas nuevas). «Proponer desde las variantes (N opciones)» marca en el editor de siempre lo que falta; la persona revisa, desmarca y guarda con «Guardar paleta» (`set_palette`, auditado). Nada se guarda solo.
- **«Paletas por armar»** (Productos › Modelos, tras «Preparación del catálogo», que enlaza a ella): `GET /api/admin/catalog/palette-suggestions/` (`products.view`, cuatro consultas fijas) lista los modelos sin paleta con lo sugerido por atributo y avisa cuántas variantes quedarían «Incompleta». Cada modelo se confirma por separado («Guardar esta paleta» → «Confirmar y guardar») con el PUT de la paleta y exactamente los ids mostrados; antes relee la paleta y no reemplaza una guardada entretanto. Sin «guardar todo». Un modelo sin variantes: «Sin variantes: arma la paleta a mano».
- **De paso:** `_variant_rows` cargaba `product_model` diferido, una consulta por variante; ahora va en el `only()`.
- **Revisión independiente (corregida con TDD):**
  - el guardado desde «Paletas por armar» releía la paleta y después la reemplazaba (comprobar y luego actuar), así que podía pisar una paleta guardada entretanto. Ahora el PUT de la paleta admite `expected_option_ids` opcional, como `expected_ids` en accesorios: `set_palette` lo compara con la paleta leída bajo el bloqueo del modelo y responde 409 `stale` sin escribir nada. Si llega malformado, 400; sin él, el PUT reemplaza como antes. «Paletas por armar» envía `expected_option_ids: []`. Si la relectura sugiere otra cosa que la fila, no guarda y vuelve a leer esa fila. Ante un 409 lo dice claro y también vuelve a leerla;
  - el foco se perdía tras «Cancelar» y «Confirmar y guardar». Ahora vuelve a «Guardar esta paleta» al cancelar, y pasa al aviso o al error después de guardar o de un rechazo;
  - el aviso de variantes incompletas dice ahora que, en la vista previa de «Recibir mercadería», esas variantes aparecen como «incompleta», así que conviene completarlas.

## 2026-11-17 — V4-VARIANT-URL · Una dirección por variante en la ficha V4 — en PR (sin desplegar, sin migración)

- **`/v4/modelo/<slug>?variante=<slug de la variante>`** abre la ficha con esa variante NUEVA elegida, ya en el primer HTML del servidor (precio, disponibilidad, opciones y foto).
- **Valor desconocido, de otro modelo, de un seminuevo, vacío o repetido:** se ignora y queda la elección de siempre, sin error. El valor sólo se compara con los `slug` de las variantes del modelo (`requestedVariant` en la página); al configurador llega el slug del propio modelo, nunca el de la petición. No se pinta en el HTML ni se usa en ninguna petición.
- **Al cambiar la elección** la dirección pasa a la variante nueva con `window.history.replaceState`: sin entrada nueva en el historial, sin saltar arriba, sin navegar ni pedir la página al servidor, y conservando las demás consultas (UTM) y el ancla. Next 16 integra esa llamada en su router (`useSearchParams` y `usePathname` ven el valor nuevo). Se descartó `router.replace` porque, al ser la página dinámica, volvería a leer el modelo y la configuración en el servidor en cada clic. Al entrar no se reescribe nada. Al volver de la línea de seminuevos sigue la última variante elegida.
- **Canónica e indexación sin cambios:** la canónica sigue siendo la del modelo, sin el parámetro, y el noindex sigue dependiendo sólo del interruptor de diseño.
- **JSON-LD:** el `Product` y la `Offer` de cada variante nueva apuntan a `…/v4/modelo/<slug>?variante=<slug>` (absoluta, desde el host). El `ProductGroup` sigue en la dirección del modelo. Cierra el pendiente de V4-SEO.
- **La V3 no cambia:** sus 16 instantáneas siguen iguales y no lee ni escribe `?variante=`.
- **A tener en cuenta:** si la lectura del servidor falla, el navegador lee el modelo y empieza por la elección de siempre.

## 2026-11-17 — P2 · F5c · Control de afirmaciones en el panel — en PR (sin desplegar, sin migración)

- **Por qué:** el Manual V4 §21 veta o condiciona afirmaciones sin respaldo («oficial», «batería al 100 %», «impecable», «reparación garantizada», «piezas originales», «1 año de garantía», absolutos). El código de la tienda nunca las escribe, pero el personal escribe texto libre que la tienda publica.
- **Regla única `backend/store/claims_check.py`:** `find(text)` devuelve `[{phrase, rule, advice}]`, sin distinguir mayúsculas ni tildes, con límites de palabra («originales» en «cargadores originales» sí; «originalidad» no). Las seis reglas viven en `RULES`, en español, con «(Manual V4 §21)». Nunca bloquea ni cambia el texto.
- **API `POST /api/admin/claims/check/ {text}`:** sólo lectura, sin auditoría. La pide quien escribe textos de la tienda: `products.manage`, `company.manage` o `inventory.adjust` en la empresa del contexto (o los roles legados de catálogo). Hasta 20 000 caracteres (413 si pasa) y su propio límite, `admin_claims_check` 120/min.
- **Por qué un endpoint y no avisos en cada guardado:** los textos se guardan por seis endpoints con respuestas distintas; un aviso tras guardar llega tarde y tocar todas las respuestas es más invasivo. El endpoint no cambia nada de lo existente y ningún guardado depende de él.
- **Panel:** `ClaimsHint`, región viva (`role="status"`, `aria-live="polite"`) que revisa el texto 700 ms después de dejar de escribir: «Revisa: "batería al 100 %" sólo si el equipo inspeccionado lo respalda (Manual V4 §21)». Está en el editor de descripciones (productos y modelos), la escala de estado, los detalles para el comprador de un usado, la portada, el titular y la nota de garantía de servicios, las campañas y los servicios y preguntas. Si la revisión falla no muestra nada. Nunca deshabilita «Guardar».
- **Informe del catálogo:** no se añade. Habría que leer todas las descripciones de la empresa en cada petición de «Preparación del catálogo», que hoy son tres consultas sin texto. Queda como `PROPUESTA`.
- **Vuelta atrás:** sólo de código.
- **Revisión independiente (corregida con TDD):**
  - dos patrones retrocedían de forma cuadrática ante un tramo largo de espacios (`bateria…\s*:?\s*100` y `n\s*\.?\s*[º°]\s*1`: una «n» seguida de 20 000 espacios tardaba unos 3 s). Ahora son `bateria(…)?[\s:]*100…` y `n[\s.]*[º°]\s*1`, con las mismas coincidencias. Ningún patrón deja dos cuantificadores solapados juntos. `FindIsLinearTest` prueba 173 textos adversarios de 20 000 caracteres; el peor tarda unos 10 ms;
  - `ClaimsHint` podía seguir mostrando una frase ya borrada mientras esperaba la revisión del texto nuevo. Ahora guarda `{text, warnings}` y sólo muestra los avisos del texto que hay en el campo;
  - empresa ajena: `resolve_catalog_company` → `resolve_company_for_user` exige una membresía activa en una empresa activa (o ser master) y, con `?company=`, no cae al puente legado. Una empresa ajena y una inexistente reciben el mismo 403 con el mismo cuerpo, y `has_capability` vuelve a comprobar la capacidad dentro de esa empresa. No había hueco; ahora una prueba lo fija.

## 2026-11-17 — V4-SEO · Datos estructurados y OpenGraph de la V4 — en PR (sin desplegar, sin migración)

- **Sólo con la V4 elegida en el panel** (`storefront_design == 'v4'`). Con V3 las páginas `/v4` siguen sin indexar y no emiten JSON-LD.
- **`/v4/modelo/<slug>`:** un `ProductGroup` con el nombre, el texto plano, la foto absoluta y la dirección V4 del modelo. Cada variante NUEVA es un `Product` con su `Offer` en soles: stock propio → InStock a su precio; bajo pedido → BackOrder al precio bajo pedido; nada → OutOfStock. Los seminuevos no llevan Offer (cada equipo tiene su precio, como SEO-02). Sin marca (el modelo público no la tiene), sin valoraciones ni reseñas. Migas: Inicio (`/v4`) › Catálogo (`/v4#modelos`) › Modelo.
- **`/v4`:** un `ItemList` de los modelos listados con su dirección V4.
- **OpenGraph de la ficha V4:** título, texto, dirección canónica e imagen absoluta (una foto que no puede ser absoluta no se anuncia).
- **Ayudantes:** `modelGroupJsonLd`, `modelListJsonLd` y `v4ModelPath` en `structured-data.ts`; el `Offer` se arma en un solo lugar, también para `productJsonLd`. Mismo `JsonLd` y `serializeJsonLd`.
- **Pendiente:** la V4 no tiene una dirección que preseleccione una variante, así que cada `Offer` apunta a la ficha del modelo. Google pide esa dirección para las variantes de una sola página; añadir `?variante=<slug>` al configurador queda como propuesta aparte. (Resuelto en V4-VARIANT-URL.)
- **Revisión independiente (corregida con TDD):**
  - un modelo malformado (sin `variants`, sin `attributes` o con variantes sin `options`) hacía fallar el render del servidor de la ficha con un 500. Ahora el ayudante lee lo que falta como vacío, y `structuredData()` va dentro de un `try/catch` que devuelve `null`. El JSON-LD nunca rompe la página;
  - las páginas V4 leían la configuración de la tienda dos veces por petición (`generateMetadata` y la página). Ahora la comparten con `readStorefrontConfig`, envuelta en `cache()` de React en `catalog-models-server.ts`: una lectura por petición y nunca compartida entre peticiones. Los demás llamadores (layout raíz, sitemap, robots) siguen con `fetchStorefrontConfig`;
  - un producto agotado sigue con su precio y `OutOfStock`, como en SEO-02 y según la regla del propietario.

## 2026-11-17 — P2 · F5a · Interruptor de diseño por empresa (V3/V4) — en PR (sin desplegar, con migración 0172)

- **Qué es:** `StorefrontPageSettings.storefront_design` (`v3`/`v4`, `default` y `db_default` `v3`). Viene apagado: con `v3` la tienda no cambia en nada y `/v4` sigue como vista previa, sin indexar, sin canónica y fuera del sitemap.
- **Panel:** Configuración › Escaparate › «Diseño de la tienda: V3 (actual) / V4 (vista previa)», con su propio botón «Guardar diseño». Explica que la V4 está en vista previa y que el Manual V4 debe adoptarse antes, enlaza `/v4` y pide confirmación expresa antes de guardar `v4`. Volver a V3 no pide confirmación. «Guardar portada» ya no envía el diseño.
- **API:** se lee con `company.view` y se escribe con `company.manage`. Sólo admite `v3` o `v4`. El cambio queda en la auditoría (`storefront_page_updated`, con `storefront_design: {from, to}`). La configuración pública manda sólo el valor, en `page.storefront_design`.
- **Con `v4`:** `proxy.ts` redirige `/` → `/v4` y `/modelo/<slug>` → `/v4/modelo/<slug>` con un 307 temporal y `Cache-Control: no-store`, conservando la consulta. Las páginas V4 se indexan con canónica absoluta y el sitemap nombra las direcciones V4 en lugar de las que redirigen. Carrito, pago, cuenta y panel siguen en V3.
- **Por qué redirigir y no pintar la V4 en `/`:** las páginas V3 no se tocan, la V4 ya funciona por su cuenta (su layout, fuente y cabecera) y volver atrás es dejar de redirigir. Se hace en el proxy porque el `loading.tsx` raíz convierte un `redirect()` de página en una redirección por `<meta>` con estado 200.
- **Volver a V3:** se elige V3 en el panel. Las páginas y el sitemap leen la configuración en cada petición; el proxy guarda el diseño como mucho 15 s por host. El control lo dice así: unos 15 segundos, y una pestaña ya abierta puede necesitar recargarse.
- **Despliegue:** la migración 0172 es aditiva (una columna con `db_default` en una tabla de una fila por empresa) y necesita su propia ventana de despliegue (`PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`). Vuelta atrás: primero el código; `migrate store 0171` borra sólo la columna.
- **Decisión del propietario:** pasar a `v4` en producción es decisión del propietario después de adoptar formalmente el Manual V4. Este PR no cambia ninguna tienda.
- **Revisión independiente (corregida con TDD):**
  - `deploy/healthcheck.sh` daba una falsa alarma cada 15 minutos con V4 (`/` responde 307). Ahora acepta sólo el 307 de `/` hacia `/v4`, lo sigue una vez y exige 200 en `/v4`; todo lo demás sigue exigiendo 200 (`HealthCheckTest`, `docs/despliegue-produccion.md` §6.1.4);
  - un miembro limitado a algunas sucursales con `company.manage` podía cambiar el diseño de toda la tienda. El PATCH de la portada exige ahora alcance de toda la empresa (WRITE-SCOPE-01, `_require_company_wide_scope`), también para la portada, que es igual de toda la empresa. El panel muestra ambos en sólo lectura para ese miembro (`SelectedBranchMemberScopeTest`, `docs/AUDIT_MEMORY.md`);
  - el control decía «hasta un minuto»; ahora dice unos 15 segundos (la caché del proxy) y que una pestaña abierta puede necesitar recargarse.

## 2026-11-17 — CATALOG-READINESS-01 · «Preparación del catálogo» — en PR (sin desplegar, sin migración)

- **Por qué:** en producción, «Capacidad» y «Color» tienen el rol «Otro», no hay atributos de SIM ni de región y ningún modelo tiene paleta. El asistente de listas de proveedor y «Proponer lo que falta» no resuelven nada por rol, y nada en el panel lo decía.
- **Servicio `catalog_readiness.py` y API `GET /api/admin/catalog/readiness/`:** sólo lectura, `products.view`, la empresa del contexto del servidor. Tres consultas fijas; nunca un precio ni un costo. Cada comprobación trae `key`, `status` (`ok`/`warning`/`missing`), `kind`, título, detalle, conteos, hasta 5 modelos de muestra y la ruta del panel que la corrige.
- **Comprobaciones:** rol Capacidad y rol Color (ver «Revisión independiente»); paleta de cada modelo (falta si ningún modelo la tiene, aviso si faltan algunos); modelos publicados sin variante publicada (aviso); escala de estado activa, sucursal activa y categoría activa (faltan); rol SIM y rol Región (aviso, opcionales); accesorios (aviso); alias de proveedor (informativo).
- **Panel:** primer bloque de «Productos › Modelos». Lo pendiente primero, con su estado en palabras y un botón a la pantalla que lo corrige (`#atributos`, paleta del modelo, `#escala`, sucursales, categorías, `#vocabulario`). Lo que ya está listo queda plegado. Estados de carga, vacío y error con «Reintentar». Sin nada que falte: mensaje breve de éxito. Nueva ancla `#escala` en la escala de estado.
- **Vuelta atrás:** sólo de código; no hay migración.
- **Revisión independiente (corregida con TDD):** los roles dicen ahora lo que hacen hoy las herramientas.
  - **Capacidad:** `ok` sólo con un atributo de rol Capacidad que tenga opciones. Si no, `missing`. Si un atributo se llama como `_CAPACITY_NAME` (la misma expresión de `catalog_proposal`), el detalle dice: "Capacidad" no tiene el rol Capacidad: la lista pegada la reconoce por el nombre, pero el asistente de proveedores no.
  - **Color:** `ok` con un único atributo de tipo color, con opciones, que tenga el rol Color o que sea el único candidato sin que otro lo tenga. `warning` si funciona sólo por su tipo (rol «Otro»). `missing` con un detalle propio en cada caso: ninguno de tipo color, dos o más, rol Color en un atributo de tipo texto, tipo color con otro rol o sin opciones.
  - **SIM y Región:** cuentan como usables sólo con al menos una opción. Ya no se adivinan por nombre.
  - **Con los datos de producción** («Capacidad» de tipo texto con rol «Otro» y 4 opciones, «Color» de tipo color con rol «Otro» y 2 opciones), capacidad sale `missing` con el aviso del nombre y color sale `warning`.
  - **Panel:** al cambiar de empresa, la lista anterior desaparece en el mismo render, y una respuesta tardía (incluida la de un «Reintentar») se descarta.
  - Siguen siendo tres consultas: las opciones se cuentan en la misma consulta de los atributos.

## 2026-11-17 — WIN-003B · Agente de impresión con térmica USB en Windows (`windows_raw`) — PR #313, fusión a master con GO del propietario, sin desplegar

- **Rama:** `feat/win003b-windows-raw-agent` desde `58a2da3`. Sólo `backend/print_agent/` y un test nuevo. **Sin migración, sin cambio de modelo ni de contrato.** Compatible con el servidor desplegado (`b192fff`, contrato de impresión idéntico a `master`).
- **Hallazgo de producción (PRINT-CF-1010):** Cloudflare responde 403 «1010» al `User-Agent` `Python-urllib`. El agente de `master` no llega a Django. Con su propio `User-Agent` sí (401 sin token válido).
- **Transporte `windows_raw`:** bytes ESC/POS en RAW a una cola local por `winspool.drv` (`ctypes`, sin `pywin32`).
  - La cola sale sólo de `config.json`, por el nombre de la impresora en el panel.
  - Se rechazan colas remotas, comas y caracteres de control. Una impresora no listada no recibe nada.
  - Antes de enviar mira si la cola está en pausa, sin papel o desconectada. Si falla la escritura, anula el trabajo. Espera a que Windows lo saque de la cola y retira uno atascado que no empezó.
  - «Impreso» significa «entregado por Windows», no papel confirmado.
- **Lo incierto no se repite solo:**
  - el diario apunta «en vuelo» antes de entregar;
  - si el agente se corta a mitad, o Windows no puede decir si salió, el trabajo queda retenido y se informa como fallido con el motivo `INCIERTO`;
  - se resuelve con una reimpresión nueva, o con `--release-held` seguido de «Reintentar».
- **Diario:**
  - las rutas relativas se resuelven junto a `config.json`;
  - si no se puede escribir antes de imprimir, o si existe y no se puede leer, el agente no arranca;
  - un diario antiguo en la carpeta de trabajo detiene el arranque;
  - un solo agente por diario (candado);
  - no guarda bytes ni datos del cliente.
- **Otros cambios:**
  - sólo ESC/POS: PDF, PostScript y HTML se rechazan;
  - `--check` comprueba sin imprimir ni recoger trabajos;
  - registro rotado;
  - `windows/install-task.ps1`: tarea programada S4U sin elevar, propiedad de Administradores, la cuenta del agente sólo lee el programa y escribe en `data\`. **No ejecutado.**
- **Pruebas:**
  - `test_print_agent_windows` 51 tests nuevos;
  - vecinos de impresión, sobre PostgreSQL 16 en Windows: 206 OK y 0 omitidos;
  - `--check` real contra la cola `POS-80-Series` (lista) y contra producción (401 esperado), sin imprimir;
  - auditoría final de #313: batería focal (agente Windows, agente TCP, impresión, API, pago→ticket) 131/131 sobre `f15d30af` y 138/138, 0 omitidos, con las correcciones.
  - **física (autorizada):** un ticket sintético por el agente real y windows_raw, con un servidor simulado. Windows lo entregó en 0,33 s, salió una sola vez, legible, con Ñ y corte (confirmación visual del propietario).
- **Revisión adversaria:**
  - **P1, corregido:** un error del spooler después de que Windows aceptara el trabajo se trataba como fallo seguro y reimprimía;
  - **P2, corregidos:** diario relativo que podía empezar vacío al actualizar; ACL del instalador si la carpeta ya existía;
  - **P3, corregidos:** `--check` con el agente en marcha; diario malformado; cancelación en la cola Windows.
- **Revisión final antes de fusionar (2026-11-17):** sin P0 ni P1.
  - **P2, corregido:** un fallo a medio escribir o al cerrar el trabajo se daba por «no salió» tras anularlo. Con la cola en «imprimir inmediatamente» (así está `POS-80-Series`) el primer trozo pudo salir y el reintento daba un ticket parcial y otro entero. Ahora sólo es fallo seguro si la cola no aceptó ningún byte o guarda el trabajo entero antes de imprimir (`PRINTER_INFO_5`); si no, INCIERTO y retenido;
  - **P2, corregido:** el instalador rehacía propietario y permisos de la carpeta padre de `-Target`, cualquiera que fuese (`D:\`). Ahora exige una carpeta propia `BlackDogStore`; además, `log_file` tiene que estar en `data\`;
  - **P3, pendientes (no bloquean):** el sondeo de la cola cada 0,25 s puede no ver un «enviándose» muy breve; las llamadas a `winspool` no tienen tiempo límite; el instalador usa por defecto la cuenta que lo ejecuta (mejor una cuenta estándar dedicada, `-AgentUser`); la respuesta del servidor no tiene tope de tamaño.
- **BLOCKED / pendiente del propietario:**
  - PRINT-USB-MODEL: impresora sin dirección e id estable. Necesita migración y contrato, y por tanto aprobación;
  - registrar la tarea programada;
  - prueba desde el celular en producción.

## 2026-11-17 — P2 · F3 · Tres huecos de los accesorios en la ficha V4 — en PR (sólo frontend, sin migración)

- **Pedir al proveedor aunque haya stock:** un accesorio en stock cuya oferta trae `over_stock: true` muestra la misma opción que la ficha de producto y el resumen del equipo (`OverStockOnOrderOption`). Agrega con `on_order` al precio de la oferta y sólo si el comprador la elige.
- **Botones con nombre propio:** cuando varias tarjetas muestran una oferta a la vez, cada botón se nombra con su texto visible primero y el accesorio después («Pedir bajo pedido — entrega en 3 días: Funda X»). Prop opcional `subject` en `OnOrderOffer.tsx`; sin ella (V3) nada cambia.
- **Nueva lectura tras una negativa:** con `unit_taken`, la misma regla que el equipo (`refusalChangedStock`), la ficha vuelve a leer el modelo y la tarjeta deja de decir «En stock».
- **Pendiente:** el carrito responde a un producto sin stock con 400 sin `code`, y eso no provoca una nueva lectura. Decidir si se amplía la regla.

## 2026-11-16 — P2 · F4 · Imágenes propias: informe «Imágenes por reemplazar» — en PR (sin desplegar, sin migración)

- **Por qué:** fichas de modelo y de producto enlazan fotos del CDN de un fabricante. El manual pide fotos propias y una foto ajena es un riesgo de licencia. La tienda ya las rotula «Imagen referencial» (F1); este informe dice qué reemplazar.
- **Qué se informa:** todo lo que la tienda rotula «Imagen referencial», con la regla de `isManagedStorefrontImage`. Sólo es propia una subida (`/api/storefront/images/<id>`, relativa o absoluta). Una ruta del sitio que no es una subida (`/assets/…`) también sale, agrupada aparte como «(ruta del sitio)». Se revisan `ProductModel.image_url`, `Product.image_url` y la galería `ProductImage.image_url`; una variante es un producto con modelo.
- **Servicio `catalog_image_sources.py` y API `GET /api/admin/catalog/image-sources/?page=&page_size=`:** sólo lectura, `products.view`, la empresa del contexto del servidor. Resumen (modelos, variantes, productos, imágenes y dominios agrupados) y lista paginada (50 por defecto, 200 como mucho) con tipo, id, nombre, slug, dominio (sólo el dominio), número de imágenes externas, si está publicado y la página del panel donde se edita. Tres consultas fijas; nunca un precio ni un costo.
- **Panel:** «Productos y variantes › Imágenes por reemplazar» (`/admin/products/images`), una pestaña más del destino. Resumen por dominio, la lista con «Editar» y, con `products.manage`, el enlace «Subir imágenes en lote» (`/admin/inventory/bulk#imagenes`). Estados de carga, vacío y error con «Reintentar».
- **Fuera:** la tienda no cambia. Las categorías, la portada y las fotos de equipos usados no están en el informe.
- **Vuelta atrás:** sólo de código; no hay migración.
- **Revisión independiente (corregida con TDD):**
  - las rutas del sitio que no son subidas quedaban fuera del informe, aunque la tienda las rotula «Imagen referencial». Ahora salen bajo «(ruta del sitio)»;
  - la galería ya no se pasa como una lista de ids en Python: es una subconsulta `Exists`. El resumen sigue siendo del catálogo entero y se calcula en cada petición, en tres consultas;
  - una variante de un modelo oculto ya no aparece como publicada.

## 2026-11-16 — P2 · F3 · Accesorios y selectores por rol en la ficha V4 — en PR (sólo frontend, sin migración)

- **Bloque «Compatible con {modelo}»** en `/v4/modelo/<slug>` (`components/v4/AccessoriesV4.tsx`), hecho sólo con `model.accessories`. Sin accesorios no se dibuja nada. Cada tarjeta muestra la foto (con «Imagen referencial» si no la subió la tienda), el nombre, el precio (el de la oferta si va bajo pedido), la disponibilidad con las mismas palabras que una variante, y un botón que agrega por el mismo camino que la ficha de producto (`addProductToCart`). El enlace va a `/product/<slug>` (V3). Nunca cantidades ni costos. Viene en el primer HTML del servidor.
- **Agotados:** se muestran «Agotado», con el botón desactivado. Es el valor por defecto mientras el propietario no tome la decisión 4 del plan.
- **Selectores por rol:** en la V4, capacidad, color, SIM, región y después los demás (`ATTRIBUTE_ROLE_ORDER`, igual al `ROLE_ORDER` del panel). SIM y región sólo aparecen si las variantes cambian en ellos. La V3 no cambia (mantiene `sort_order`).
- **Pendiente:** la API pública (`public_model`) todavía no manda `role` en los atributos. Hasta que lo mande, la V4 sigue el `sort_order` y no oculta SIM ni región. Hace falta una línea en el backend, en un PR propio.

## 2026-11-16 — D1 · El rol de cada atributo en la API pública de modelos — en PR (sin desplegar)

- **Por qué:** el configurador V4 (#314) ordena capacidad → color → SIM → región y oculta SIM y región cuando no varían. Para eso necesita el rol, que la API pública no enviaba.
- **Cambio:** `public_model()` añade `role` a cada atributo. Es el vocabulario técnico cerrado de la plataforma, no un dato de la empresa. La paleta y el nombre normalizado siguen sin salir; la prueba de contrato lo comprueba.
- **Decisión:** D1 queda resuelta en `05_DECISIONES_TECNICAS.md`.
- **Pruebas:** `test_model_palette` (contrato byte a byte actualizado), `test_device_commerce` y `test_storefront_soldout`. Sin migración.

## 2026-11-16 — P2 · F3 · Accesorios compatibles (backend, API y panel) — en PR (sin desplegar, con migración)

- **Modelo `AccessoryCompatibility(company, model, accessory, sort_order, created_at)`:** un accesorio es un producto sin modelo. `save()`/`clean()` rechazan otra empresa y una variante (un equipo). La base no admite el mismo accesorio dos veces en un modelo.
- **Servicio `accessory_compat.py`:** `set_for_model` reemplaza la lista ordenada entera con el modelo bloqueado (`select_for_update`), rechaza duplicados, ids de otra empresa y equipos, y sólo audita (`product_model_accessories_set`) si algo cambió. `for_model_public` devuelve sólo accesorios activos, publicados y sin modelo, con precio y disponibilidad (estante de la sucursal de despacho y, si no hay, oferta bajo pedido), en dos consultas fijas. Nunca un costo.
- **API:** `GET/PUT /api/admin/catalog/models/<id>/accessories/` (`products.view` lee, `products.manage` escribe; 404 para el modelo de otra empresa, 400 para un cuerpo malo) y `GET /api/admin/catalog/accessories/?search=` (candidatos, máximo 20). `/api/catalog/models/<slug>/` añade `accessories` (lista vacía si no hay).
- **Panel:** sección «Accesorios compatibles» en la página del modelo: buscar, agregar, subir, bajar, quitar y «Guardar accesorios» explícito; aviso «No se muestra en la tienda»; error con «Reintentar».
- **Fuera:** la V4 (`/v4`, `components/v4/*`) todavía no muestra los accesorios. Los agotados llegan con `availability: 'none'`; si se muestran lo decide el propietario (decisión 4 del plan).
- **Migración `0171_accessory_compatibility`:** sólo crea una tabla, sin datos. Necesita su propia ventana de despliegue.
- **Vuelta atrás:** si se vuelve atrás el código pero la tabla de 0171 se queda, borrar desde el admin de Django un `Product` o un `ProductModel` que tenga vínculos falla con `IntegrityError`. Pasa porque las FK de la base no tienen `ON DELETE CASCADE`: el borrado en cascada lo hace Django, y el código anterior no conoce la tabla. Hay dos opciones:
  - revertir la migración junto con el código (`python manage.py migrate store 0170`, que sólo borra esta tabla y sus vínculos);
  - o no borrar esos productos ni modelos mientras tanto.
- **Revisión independiente (corregida con TDD):**
  - un accesorio con stock perdía `on_order`. Ahora lo lleva igual que una variante y que la lista pública, incluido `over_stock`. La disponibilidad sigue diciendo primero el stock propio;
  - un id con dígitos no ASCII («²») daba 500. Ahora sólo se aceptan dígitos ASCII (400), también en la paleta (`model_palette.clean_option_ids`);
  - dos personas que editan a la vez ya no se pisan en silencio. El PUT acepta `expected_ids`, la lista que el panel leyó. Si cambió, responde 409 `accessories_changed` y no escribe nada. El panel lo dice, vuelve a cargar la lista guardada y descarta el borrador viejo. Un PUT sin `expected_ids` sigue funcionando como antes;
  - el foco ya no se pierde al subir, bajar, agregar o quitar.

## 2026-11-16 — CATALOG-FROM-PRICE · «Desde S/» sólo con lo que se puede comprar — en PR (sin desplegar)

- **Fallo (en producción, V3 y V4):** la tarjeta del modelo calculaba «Desde S/» con el precio mínimo de todas las variantes nuevas publicadas, también las agotadas. Un modelo con el 128 GB agotado y el 256 GB en estante anunciaba el precio del 128 GB. Lo encontró la revisión de P2-F2.
- **Cambio:**
  - `device_catalog.new_for_sale_prices` toma, por modelo, el menor precio de lo que se puede comprar ahora: el estante de la sucursal de despacho al precio del producto, o una oferta bajo pedido vigente al precio de la oferta (las mismas dos razones que `models_with_new_for_sale`);
  - si no hay nada que comprar, se mantiene el último precio configurado, como manda SUPPLIER-DEVICE-FLOW-02;
  - el importe sale siempre con dos decimales.
- **Pruebas:** `FromPriceIsBuyableTest` (3), que fallaba antes del cambio; `test_storefront_soldout`: 25 OK. Sin migración.

## 2026-11-16 — P2 · F2 · LCP de la ficha V4, portada `/v4` y cabecera V4 — en PR (sin desplegar; sin migración)

- **Ficha `/v4/modelo/<slug>` pintada en el servidor:** la página lee el modelo con la misma API pública y la misma regla de empresa por host que las otras lecturas del servidor (`no-store`), y se lo pasa al configurador como dato inicial. El primer HTML ya trae el nombre, el precio y la foto principal (`fetchPriority="high"`, precarga en `<head>` y `sizes` del ancho real de la galería). El navegador la vuelve a leer igual que antes. `generateMetadata` y la página comparten una sola lectura por petición (`cache()` de React en `lib/catalog-models-server.ts`). Si la lectura falla, la página llega sin datos y el navegador lo reintenta. Si el modelo no existe, el primer HTML lo dice. Las dos ramas siguen con `noindex`.
- **Portada `/v4`:** sólo datos reales de la tienda. El hero aparece únicamente si la tienda escribió textos (la campaña `home_hero` manda, como en la V3), con un solo botón «Ver modelos». Sin textos, no hay hero. La rejilla de modelos enlaza a `/v4/modelo/<slug>` y muestra el precio «Desde» real o «Agotado». Las campañas vigentes de la portada se muestran con sus textos. No hay precios, existencias, reseñas, horarios ni direcciones inventados, ni muro «La Manada». Lleva `noindex`, sin canónica y fuera del sitemap.
- **Cabecera V4:** logotipo horizontal claro a 240 px en escritorio e isotipo en el móvil (`headerLogos` en `lib/brand-logo.ts`, misma regla que `pickLogo`). Sin variante clara, el nombre. Enlaces Catálogo (`/v4`), Servicio (sólo con servicios publicados, la regla del pie) y Carrito. Foco negro de la V4 (≥ 3:1) y sin movimiento propio. La ruta y el «no encontrado» de la ficha también llevan a `/v4`.
- **V3 sin cambios:** `ModelDetail.tsx`, `/modelo/[slug]` y sus 16 instantáneas no cambian (`model-detail-v3-markup.test.tsx --ci`: 16/16). `ProductImage` sólo añade `fetchPriority` cuando alguien lo pide, y la V3 no lo pide.
- **Pruebas:** `storefront-v4-ssr.test.tsx` (13, entorno `node`: HTML del servidor, una sola lectura, `noindex`), `storefront-v4-home-preview.test.tsx` (27: portada, cabecera y metadata) y 4 nuevas en `storefront-v4-model.test.tsx`. El control de afirmaciones vetadas ahora también recorre `app/v4` y el lector del servidor. Jest completo: 4 001 OK; `tsc`, `eslint` y `next build` sin errores. Comprobado además con `next start` contra un backend falso: una sola lectura del modelo por ficha.
- **Fuera de F2:** el carrito con pasos del plan queda para otra fase, igual que el contenido editorial. No se añadieron tokens de color.
- **Revisión independiente:** un fallo importante, corregido: las dos lecturas del servidor no tenían tope de tiempo, así que una API colgada dejaba `/v4` esperando unos 300 s. Ahora llevan `AbortSignal.timeout(5000)`, como el sitemap y las políticas, y el aborto cae al respaldo del navegador. Anotado para después: «Desde S/» puede mostrar el precio de una variante agotada; viene de `from_price` en el backend y afecta también a la V3.

## 2026-11-16 — A11Y-WARN-01 · El texto de aviso de la V3 llega a AA — en PR (sin desplegar)

- **Fallo:** con el blanco cálido del piloto, `--warning` (`#a15c07`) daba 4,15:1 sobre su propia superficie de aviso, por debajo de 4,5:1. Lo encontró la fase F1 de P2.
- **Cambio:** `--warning` pasa a `#8f5106`, el mismo tono que usa la V4. El relleno sólido de los badges (`--warning-solid`) no cambia.
- **Pruebas:** `contrast.test.ts` comprueba ahora los cuatro estados (error, aviso, éxito e información) sobre el fondo y sobre su propia superficie, en los dos temas y con el piloto y con un tenant sin configurar. Fallaba antes del cambio. Jest completo: 3 973 OK.

## 2026-11-16 — P1-02 · Listas de proveedor: «sellado», importes ambiguos, cabeceras de modelo y alias como «15PM» — en PR (sin desplegar)

- **Decisiones del propietario (2026-11-16)** sobre los pendientes de P1-01, sólo en el navegador (`supplier-list-grammar.ts`, `supplier-list-plan.ts`, `SupplierListAssistant.tsx`):
  - **«sellado»** (y «sellada», «sellados», «selladas») es una pista de «nuevo», no una equivalencia. La línea muestra «nuevo» propuesto por «sellado» y no se guarda ni crea variante hasta que una persona lo confirma. No viaja como `line`: el servidor ya lee «nuevo» por defecto. Junto a «CPO», «caja abierta», «reacondicionado», «seminuevo», «usado» o un porcentaje queda como duda. Si «sellado» es palabra de un color o alias de color de la empresa, gana el color (D-B1-5).
  - **«3,999» / «5.500»:** al marcarlo como costo, la persona elige «3999 (miles)» o «3.999 (decimales)», o escribe el costo exacto. Nunca se adivina. La lectura con decimales sólo vale si cabe en dos decimales («5.500» → 5.50); «3,999» con decimales queda desactivada. Sin `costs.view` no se ve el importe, no se ofrece la lectura y ningún mensaje lo repite.
  - **Cabecera de modelo:** una línea que sólo nombra un modelo conocido de la empresa («*IPH 15*») no es una oferta. Las líneas siguientes sin modelo lo heredan, con «modelo de la cabecera: línea N» y una casilla para confirmarlo, que sólo se activa si el servidor lee un único modelo. La herencia se corta en una línea en blanco, una línea sin oferta, otra cabecera, una línea con modelo propio, una línea detenida o una palabra desconocida donde va el modelo. Una cabecera desconocida o ambigua no pasa nada.
  - **Alias como «15PM»:** la auditoría confirma que el vocabulario ya trae los alias de modelo (A2 `CatalogAlias`). Una palabra desconocida donde va el modelo, o una cabecera desconocida, ofrece «Guardar «15PM» como alias de un modelo…». La persona elige el modelo, revisa y confirma con el endpoint de alias existente (`products.manage`, auditado). Nunca se crea un alias, un modelo, una opción o stock solo.
- **Pruebas:** `supplier-list-p1-decisions.test.ts` (36) y 16 nuevas de pantalla (14 en `supplier-list-assistant.test.tsx`, 2 en `supplier-list-assistant-options.test.tsx`). Las pruebas antiguas que usaban «negro sellado» como color con palabra desconocida ahora usan «negro mate» (misma regla D-B1-5). Suites del asistente: 210 OK; Jest completo: 3 836 OK; `tsc` y `lint` sin errores.
- **Revisión independiente:** sin fugas de costos; herencia, «sellado» y alias correctos. Corregidos con su prueba:
  - **(medio) M1:** un costo escrito tapaba en silencio la lectura elegida después. Ahora son excluyentes: elegir la lectura borra el costo escrito y al revés, y con los dos no hay costo;
  - **(medio) M2:** «Crear «X» como opción», «Es una SIM / región nueva…» y «Añadir «X» a la paleta» se ofrecían sobre el modelo de la cabecera antes de confirmarlo. Ahora sólo aparecen cuando la línea lo confirma y el servidor lee un único modelo;
  - **(bajo) L1:** la cabecera nombraba líneas por encima del tope de 300 que no se muestran;
  - **(bajo) L2:** corregir una cabecera a mano cambiaba el modelo de las líneas siguientes sin rastro. Ahora cada una muestra «La cabecera de esta línea se corrigió a mano: recibida «…», ahora «…»»;
  - **(bajo) L3:** las confirmaciones sobrevivían a la relectura tras crear un alias, una opción o una variante. Ahora se borran si la propuesta cambió o el servidor lee otro modelo, y una confirmación sólo cuenta si el servidor lee un único modelo.
- **Sin backend, sin migraciones.** Las ofertas siguen sin crear stock.
- **Límites conocidos:** sin `costs.view` no se ofrece guardar «15PM» como alias, porque una palabra con cifras se oculta (regla del ALTO de P1-01). Una línea que sólo nombra un modelo ya no se envía como oferta.

## 2026-11-16 — STOREFRONT-CTA-CLEAN · Los botones del héroe se validan por pares — en PR (sin desplegar)

- **Fallo:** la regla «un botón con texto necesita destino, y al revés» estaba en `StorefrontImage.clean()`, un modelo sin esos campos. Nunca se aplicaba al guardar la portada, y si alguien validaba una imagen fallaba con `AttributeError`. Lo encontró la auditoría del plan P2.
- **Cambio:** la regla pasa a `StorefrontPageSettings.clean()`, que `update_page_settings` ya ejecuta con `full_clean()`. Un par a medias responde 400 con el campo que falta.
- **Producción (consulta de sólo lectura, 2026-11-16):** 0 de 1 filas tenían un par a medias, así que nadie queda bloqueado al editar.
- **Pruebas:** dos nuevas, que fallaban antes del cambio; 77 OK en las suites de la portada. Sin migración.

## 2026-11-16 — P2 · F1 · Vista previa del configurador V4 (`/v4/modelo/<slug>`) — en PR (sin desplegar; sin migración)

- **Plan:** `docs/p2-tienda-v4-plan.md`. El Manual V4 sigue pendiente de ratificación: la V3 sigue siendo el diseño de todas las tiendas.
- **Hooks:** la lógica de `ModelDetail` (leer el modelo, elegir línea y variante, galería, carrito) pasa a `frontend/app/lib/model-configurator.ts`. La V3 no cambia: 16 instantáneas de su marcado, tomadas antes de la extracción, siguen iguales.
- **Ruta `/v4`:** `noindex, nofollow`, fuera del sitemap, Montserrat 400/500/700 sólo ahí y `data-design="v4"`. Bajo `/v4` no se pintan la cabecera, el pie ni el botón flotante de WhatsApp de la V3. Para quitarla basta con borrar `frontend/app/v4/`.
- **Ficha V4:** modelo, opción o equipo, condición (nombre de la línea), estado y batería sólo si existen, precio, disponibilidad y fotos. La garantía sólo aparece si la empresa la configuró. «Imagen referencial» marca las fotos que no salen de las subidas de la tienda y «Fotos de este equipo», las de un seminuevo. La franja de soporte muestra el contacto, la garantía si tiene enlace y las reparaciones si hay servicios.
- **Tokens:** `frontend/app/v4/v4.css`, sólo bajo `[data-design="v4"]`. Los colores salen de `--brand-*` con respaldos neutros. El foco es negro (≥ 3:1) y se respeta `prefers-reduced-motion`.
- **Pruebas:**
  - nuevas: marcado V3 (13, 16 instantáneas), ficha V4 (34: campos, garantía vacía, rótulos de fotos, teclado, afirmaciones vetadas, franja de soporte y los dos hallazgos de la revisión), ruta `/v4` (16: noindex, sin canónica, sitemap, armazón) y contraste V4 (+40 en `contrast.test.ts`);
  - Jest completo tras fusionar master: 251 suites y 3905 OK; `tsc`, `eslint` y `next build` limpios.
- **Revisión independiente (dos hallazgos, corregidos con prueba primero):**
  - cambiar de «Condición» dejaba el foco del teclado en `<body>`, porque el selector vivía dentro del componente de la línea, que se vuelve a montar. Ahora el titular y el selector están en una posición fija de la rejilla;
  - tras «unit_taken» y la recarga, el resumen de seminuevos pasaba solo a otro equipo, con el error debajo de su botón habilitado. Ahora, si el equipo elegido ya no está, no se muestra ningún resumen hasta que el comprador elija otro. Cada mensaje de compra va atado a su equipo (`statusUnit`); si se cambia de equipo durante la compra, el mensaje sale aparte y nombra el equipo.
- **Canónica:** tras fusionar SEO-03, `/v4` sigue sin URL canónica (prueba en `storefront-v4-route`).
- **Hallazgo aparte (V3, sin tocar):** el aviso de la V3 (`--warning` #a15c07) rinde 4,15:1 sobre su propio fondo de aviso con el blanco cálido del piloto. La V4 usa #8f5106.

## 2026-11-16 — SEO-03 · Canónicas de las páginas públicas — en PR (sin desplegar)

- **Auditoría en producción (R6):**
  - la portada, `/product` y `/contact` no tenían URL canónica;
  - el catálogo salía sólo con el nombre de la tienda como título;
  - `/product?category=…` competía con `/product` como duplicado.
- **Cambio:**
  - canónica **absoluta** en la portada, el catálogo, contacto, nosotros, servicio técnico y las tres políticas, hecha con el host de la petición (`lib/canonical.ts`; nunca un dominio fijo). Las fichas de producto y de modelo usan la misma función;
  - el catálogo se titula «Productos»;
  - la portada y el catálogo son componentes de cliente: pasan a `home-client.tsx` y `product/catalog-client.tsx`, y `page.tsx` es un envoltorio de servidor que sólo añade los metadatos. No cambia lo que se ve.
- **Revisión independiente:**
  - **ALTO, corregido:** una canónica relativa sin `metadataBase` (empresa sin nombre o host inválido) se resolvía como «http://localhost:3000/…». Ahora, sin un host válido no se emite canónica, y el layout pone `metadataBase` también cuando la empresa no tiene nombre;
  - anotado: el esquema sale de `X-Forwarded-Proto`, que pone Caddy (el frontend no se publica directamente);
  - anotado: `www.` y el dominio raíz son canónicos de sí mismos.
- **Anotado para el propietario, no cambiado:**
  - las fichas usan imágenes del CDN de Apple, y el Manual V4 pide fotos reales propias;
  - nombres como «Airpods Pro 3 OEM» llevan la foto oficial de Apple: conviene revisarlos con el control de afirmaciones del manual;
  - «128Gb» se escribe con «b» minúscula en los datos.
- **Pruebas:**
  - `seo-03-static-meta` (18, incluido el layout sin nombre de empresa);
  - `responsive` lee ahora `home-client.tsx`;
  - Jest completo: 3 802 OK;
  - `tsc` y `next build` correctos.

## 2026-11-16 — INV-RECV-SIMREG · SIM y región en «Proponer lo que falta» (lista pegada de Recibir mercadería) — en PR (sin desplegar)

- **Antes:** `catalog_proposal.clean_rows` rechazaba `sim` y `region`.
- **Ahora:** se leen contra el atributo de la empresa con ese rol (`resolve_option`: etiqueta, luego alias).
  - **Encontrada:** se reutiliza; la variante existente se encuentra con `find_variant` y nunca se duplica.
  - **Ambigua:** la fila no se propone y explica por qué.
  - **Desconocida:** opción pendiente, que sólo se crea si la persona la marca (`approve.options`); si no, `option_not_approved` y no se escribe nada.
  - **Sin atributo con ese rol** (el caso del piloto hoy): la fila se propone como antes, sin esa opción, con un aviso para configurarlo. Nunca se crea un atributo.
- Un IMEI o una serie en la SIM o la región excluye la fila.
- Se mantienen el bloqueo por empresa, la auditoría y la idempotencia (la huella sólo cambia si hay SIM o región). La variante nace oculta y sin stock.
- **Panel:** casillas desmarcadas por defecto para las opciones de SIM o región pendientes. «Crear lo aprobado» se desactiva si falta marcar alguna.
- **Pruebas:**
  - `test_catalog_proposal_simreg`: 27, incluida una carrera de dos hilos (`TransactionTestCase`, registrada en `ci_shard_weights.json`);
  - catálogo, alias, resolución y lista pegada: 381 OK;
  - Jest relacionados: 655 OK.
- **Revisión independiente:**
  - **ALTO, corregido:** sin atributo de SIM, una fila «eSIM» y otra «Chip» del mismo modelo llegaban a la misma variante y el panel no avisaba. Ahora la variante queda marcada como mezclada: no se puede aprobar (el servidor responde `mixed_identity` y el panel apaga la casilla con el motivo), y el panel muestra siempre los avisos de cada fila.
  - **BAJO, corregido:** un color escrito «eSIM» ya no se lee como opción de SIM.
  - **BAJO, corregido:** una región invisible, de caracteres de formato, se ignora.
- **Pendiente del propietario:**
  - una fila con SIM, junto a una variante existente sin SIM, propone otra variante;
  - la búsqueda posterior (`matchPayload`) aún no envía SIM ni región;
  - una etiqueta distinta («Física» frente a «Chip») propone una opción nueva desmarcada: conviene crear antes el alias.

## 2026-11-16 — INV-DRAFT-01 · Borradores de «Recibir mercadería» en el servidor — en PR (sin desplegar; MIGRACIÓN 0170)

- **El problema:** el borrador vivía sólo en la memoria de la página. Una recarga perdía, por ejemplo, 200 series ya escaneadas.
- **El cambio:**
  - modelo `ReceiptDraft`, uno por usuario y empresa, con la sucursal elegida; migración `0170_receipt_draft`, que sólo crea la tabla y se puede revertir;
  - API `GET/PUT/DELETE /api/admin/inventory/receipts/draft/`, con `inventory.adjust`, el alcance de sucursal de la recepción y su propio límite de peticiones;
  - topes: 256 KB y los mismos límites de líneas y equipos que la recepción;
  - los costos de quien no tiene `costs.view` se rechazan con 403;
  - caduca a las 24 h del último guardado (`RECEIPT_DRAFT_TTL_SECONDS`) y se borra al leerlo vencido;
  - se borra al confirmar, en la misma transacción, y al descartar;
  - nunca crea stock, Kardex, equipos ni etiquetas;
  - comando `purge_receipt_drafts` para el cron, cada hora en `deploy/crontab.example`.
- **Pantalla:**
  - guarda sola unos 1,5 s después de cada cambio;
  - al volver ofrece «Recuperar el borrador guardado (hace X min)» o «Descartar», nunca aplica nada sin preguntar;
  - no guarda nada nuevo en el navegador.
- **Pruebas:** `test_receipt_drafts` (29) y las de recepción, migraciones, costos y límites: 308 OK. Jest: `receipt-drafts` (14) y las de recepción, 363 OK.
- **Revisión independiente:** sin hallazgos altos. Corregidos:
  - (medio) un guardado tardío podía resucitar el borrador de una recepción ya confirmada o pisar uno existente: ahora cada guardado lleva la versión (`base`) y el servidor responde 409 `draft_conflict` si no coincide;
  - (medio) una lectura fallida ya no habilita el guardado automático;
  - (bajo) los guardados van en cola;
  - (bajo) un NUL en el texto daba 500, ahora 400;
  - (bajo) la caducidad tiene un tope de 7 días;
  - (bajo) los importes de la lista pegada se tratan como costos sin `costs.view`.
- **Pruebas:** 175 del backend y 375 del frontend.
- **Para desplegar:** la migración `0170` entra en la ventana de la siguiente release, y el comando hay que añadirlo al cron de producción.

## 2026-11-16 — SEO-02 · Datos estructurados (JSON-LD) — en PR (sin desplegar)

- **Store**, en el layout: nombre, razón social, RUC, URL, logo, correo, teléfono, dirección y ciudad tal como están configurados, y redes `https`. Un campo vacío se omite. Sin horario, coordenadas ni valoraciones, que no existen.
- **Product y Offer**, en la ficha de producto: precio propio en soles, imágenes absolutas y URL canónica. La disponibilidad sale del stock real: InStock con stock; BackOrder si se vende «bajo pedido»; OutOfStock si no. Sin precio no hay Offer.
- **BreadcrumbList**, en la ficha de producto: Inicio › Productos › producto.
- **Seguridad:** el JSON se inserta escapado (`serializeJsonLd`, «<», «>», «&»). `theme-coverage` sólo admite esta segunda excepción a `dangerouslySetInnerHTML`, y comprueba que pasa por ese escape.
- **Revisión independiente:** sin hallazgos altos. Corregidos:
  - (medio) en «bajo pedido», la Offer usa el precio que muestra la página (`on_order.price`), no el del estante;
  - (bajo) un seminuevo no lleva Offer, porque cada equipo tiene su propio precio.
  - Anotado: `priceCurrency` está fijo en PEN, como el resto de la tienda.
- **Pruebas:** `seo-02-jsonld` (14), más `theme-coverage` y `seo-01`; `next build` correcto.
- **Pendiente con datos del propietario:** `website_url`, horario, Google Maps y fotos propias.

## 2026-11-16 — INV-GRADES-01 · Escala de estado estético editable por empresa — en PR (sin desplegar)

- **Auditoría:** la escala ya era por empresa: se listaba, se creaba y se sembraba la sugerida sin sobrescribir lo existente (`seed_cosmetic_grades`). No se podía editar ni desactivar.
- **Cambio:** `PATCH /api/admin/catalog/grades/<id>/` con `products.manage`.
  - Descripción, orden y «activo» se pueden cambiar siempre.
  - El nombre sólo mientras ningún equipo tenga el grado; si no, responde 409 `grade_in_use`, porque el grado es una clave foránea y renombrarlo reescribiría el historial.
  - El código no cambia nunca.
  - Un grado inactivo deja de ofrecerse en recepciones nuevas y se conserva en los equipos que ya lo tienen.
  - Los cambios quedan auditados (`cosmetic_grade_updated`).
  - El panel (Catálogo › Modelos › Escala de estado) muestra «Editar», con el nombre bloqueado si el grado está en uso.
- **Revisión independiente:** sin hallazgos altos ni medios. Corregidos dos bajos: al crear o editar, el servidor rechaza un nombre igual al de otro grado (aunque cambien tildes o mayúsculas), igual al código de otro grado o formado sólo por cifras, porque `clean_grade` lee por id, código y nombre y elegiría otro grado. Además, el panel ya no guarda un orden vacío como 0.
- **Pruebas:** `test_grade_edit` (7) más las de equipos y stock: 123 OK. Jest del panel: 72 OK (2 nuevas).
- **Sin migraciones.**

## 2026-11-16 — B1-SIMREG · SIM y región nuevas desde el asistente de listas de proveedor — en PR (sin desplegar)

- **Decisión del propietario (2026-11-16):** se pueden crear variantes de SIM y de región desde el asistente de listas de WhatsApp. Antes hay que reconocer y reutilizar lo que existe; nunca se elige entre varias coincidencias ni se crea nada solo.
- **Auditoría:** el asistente (B1-1) ya hacía casi todo:
  - leía SIM y región con el vocabulario y los alias de la empresa (`resolve_configuration`);
  - reutilizaba la variante existente (`variante_existente`);
  - dejaba en duda lo ambiguo;
  - ofrecía «Crear variante» sólo para una combinación válida sin variante.
  Faltaba crear dentro del propio asistente una SIM o región desconocida, o una que está fuera de la paleta del modelo.
- **Cambio:**
  - **Frontend (`SupplierListAssistant`):** con `products.manage`, y siempre con confirmación:
    - «Crear «X» como opción de SIM / Región», para una duda desconocida o para una palabra sin reconocer de la línea;
    - «Añadir «X» a la paleta de <modelo>», para una opción que está fuera de la paleta.
    Cada acción vuelve a leer el vocabulario y el mismo texto pegado. Nunca se crea un atributo: si la empresa no tiene uno con ese rol, se indica que hay que configurarlo. Un duplicado del servidor se muestra y no se crea una segunda opción.
  - **Backend:** `PUT …/palette/ {"add_option_ids": [...]}` añade a la paleta bajo el bloqueo del modelo y nunca quita nada, para no perder lo que otra pantalla haya añadido entre la lectura y la escritura. Es atómico y está auditado.
- **No toca:** stock, Kardex, publicación, precios ni WhatsApp Cloud API.
- **Revisión independiente:** sin hallazgos altos. Dos medios, corregidos con prueba:
  - una palabra pegada a un color («borgoña oscuro») se ofrecía como SIM o región; ahora sigue siendo una duda del color (D-B1-5);
  - una adición podía dar paleta a un modelo que no la tenía; ahora el servidor lo rechaza bajo bloqueo con 409 `no_palette`.
  Anotado como bajo: el duplicado entre atributos distintos («Negro» como SIM) sólo lo frena la pantalla. Todo pide formulario y confirmación.
- **Pruebas:**
  - `test_palette_add`: 6, una de ellas un `TransactionTestCase` que falla sin `@transaction.atomic`;
  - pruebas de catálogo: 124 OK;
  - `supplier-list-assistant-options`: 16 nuevas;
  - suites del asistente: 157 OK;
  - Jest completo: 3 737 OK.
- **Sin migraciones.**

## 2026-11-15 — INV-SERIAL-01 · Aviso de número de serie repetido en otro producto — en PR (sin desplegar)

- **El problema:** la base sólo impide repetir una serie dentro del mismo producto. Un equipo sin IMEI (Mac, iPad Wi-Fi, AirPods) podía entrar dos veces con dos variantes.
- **El cambio:** «Recibir mercadería» avisa, sin bloquear y sin repetir la serie en la respuesta, cuando esa serie ya está registrada en otro producto de la empresa o aparece en otro producto de la misma recepción.
- **Pendiente del propietario:** si debe rechazarse en lugar de avisar. Rechazar exigiría revisar también la carga de equipos y el registro guiado.
- **Pruebas:** `test_receipt_serial_elsewhere` (4), más las de recepción (124 OK). Sin migraciones.

## 2026-11-15 — SEO-01 · robots, sitemap, canónicas, noindex y 404 reales — en PR (sin desplegar)

- **Auditoría P3, en producción:**
  - no había `robots.txt` útil ni `sitemap.xml` (404);
  - la imagen para compartir apuntaba a `http://localhost:3000`;
  - la descripción del sitio era el texto de garantía;
  - no había URL canónica;
  - panel, carrito, checkout y cuenta no llevaban `noindex`;
  - un producto o modelo inexistente respondía 200.
- **Cambio, sólo frontend:**
  - `app/robots.ts` y `app/sitemap.ts` con el host de la petición (multiempresa, sin dominio fijo); el sitemap incluye páginas públicas, modelos y productos publicados de la API pública;
  - `metadataBase` desde el host y descripción «Compra en <empresa> · <ciudad>»;
  - URL canónica en producto y modelo;
  - `noindex` en `admin`, `auth`, `cart`, `checkout`, `orders`, `account`, `repairs` e `invitacion`;
  - un producto o modelo que la API confirma inexistente lleva `noindex`.
- **Revisión independiente:** sin hallazgos altos. Corregidos:
  - `notFound()` no daba 404 real, porque el `loading.tsx` raíz ya había empezado a enviar la página, y en un montaje con varias empresas convertía las páginas de modelo en 404; se sustituyó por `noindex`;
  - ya no se confía en `X-Forwarded-Host`;
  - el sitemap acepta `_` en los slugs;
  - `robots.txt` sólo bloquea `/admin` y `/api`, para que los buscadores puedan leer el `noindex` de las demás rutas.
- **Pendiente:**
  - JSON-LD (Store, Product/Offer y Breadcrumb), en un PR aparte;
  - datos del propietario: `website_url`, horario, enlace de Google Maps y fotos propias.
- **Pruebas:** `seo-01.test.ts` (7); Jest completo, 3 720 OK; `next build` correcto (robots y sitemap dinámicos).

## 2026-11-15 — P1-01 · Listas de proveedor: estado, disponibilidad, porcentajes e importes con «k» — en PR (sin desplegar)

- **Auditoría P1** (asistente de listas pegadas de WhatsApp):
  - las ofertas nunca crean stock (`supply_services.create_offer`/`update_offer` sólo escriben `SupplierOffer`);
  - huecos con mensajes reales: «agotado», «caja abierta», «CPO» y «batería 89%» podían ignorarse o leerse como importe, y la oferta guardarse como nueva y disponible; «2.5k» dejaba un «2» suelto.
- **Cambio, sólo en la gramática del navegador (`supplier-list-grammar.ts`):**
  - «agotado», «sin stock», «caja abierta», «open box», «CPO», «reacondicionado», «exhibición», un porcentaje y un importe con «k» detienen la línea con una duda que explica por qué. Nunca se ignoran ni se leen como importe;
  - «disponible» y «stock» siguen siendo palabras que decide una persona, como en master.
- **Revisión independiente:**
  - **un ALTO, corregido:** el importe con «k» se mostraba sin enmascarar a quien no tiene permiso de costos y el mensaje lo citaba. Ahora se enmascara como cualquier importe y el mensaje no lo repite;
  - **dos MEDIOS, corregidos:** «disponible» y «stock» como gramática dejaban pasar líneas que antes se detenían; y la regla de la «k» se comía modelos reales como «Apple TV 4K», que ahora respetan el vocabulario de la empresa;
  - anotado como bajo: «caja-abierta» escrito con guion queda detenido como duda de color, no con el mensaje de estado.
- **Pendiente del propietario:**
  - «sellado»: junto a un color sigue siendo una duda (D-B1-5);
  - la coma de miles «3,999» en una lista en soles;
  - la línea de cabecera con el modelo para las líneas siguientes;
  - alias como «15PM».
- **Pruebas:** `supplier-list-words.test.ts`, 16. Suites del asistente: 241 OK.
- Sin backend, sin migraciones.

## 2026-11-15 — INV-S5-01 · La primera recepción decide el control por equipo — en PR (sin desplegar)

- **Problema (auditoría P0 de ingreso de inventario):** una variante creada desde la paleta del modelo o por la carga de productos nace sin control por equipo (decisión S5: «lo decide la primera recepción»), pero «Recibir mercadería» rechazaba recibirla por equipos y sólo ofrecía «Por cantidad». Un iPhone podía entrar sin serie ni IMEI y, ya con stock, el producto no se puede cambiar.
- **Cambio:**
  - una línea «por equipo» de un producto sin control por serie, sin existencias en ninguna sucursal y sin equipos vivos se acepta con un aviso;
  - al confirmar, la recepción pasa el producto a control por equipo con `set_serialized`, que bloquea el producto y vuelve a mirar el stock, y luego recibe los equipos, todo en la misma transacción. Exige IMEI si todos los equipos de la línea lo traen;
  - con existencias, sigue rechazándose, ahora diciendo por qué;
  - una línea por cantidad de una variante de modelo que aún podría ir por equipo avisa.
  - En el asistente: casilla «Contar por equipo (serie o IMEI)» en esas líneas.
- **Revisión independiente:** sin hallazgos altos. Corregidos con prueba:
  - el stock en tránsito no contaba como stock; ahora cuenta también en `set_serialized`, la regla común;
  - `requires_imei` se decidía línea a línea; ahora se decide una vez por producto, y una primera recepción que mezcla equipos con y sin IMEI se rechaza;
  - cantidad y equipos del mismo producto en una recepción se rechazan ya en la vista previa.
  - Anotado: un usuario de una sucursal sabe «sí o no» hay stock en otras, como ya lo dice el endpoint de control por serie.
- **Pruebas:** `test_receipt_first_units` (12) y 42 módulos de inventario (1 554 OK), más las pruebas de serie de `tests.py` (34 OK); Jest del asistente, 306 OK (6 nuevas).
- **Sin migraciones.** No toca precios, costos, finanzas ni POS.

## 2026-11-15 — B1-0b-2 · Importes de las cargas de productos y de stock — FUSIONADO en master `237ed15` (#292), sin desplegar

- **Fusión (2026-11-15, GO del propietario):** #292, HEAD `6ec26b1` comprobado, fusionado como `237ed1508c780adf09b9d76611ee0054c669eb85` sobre master `9c7281e`. CI del PR y CI de master sobre la fusión, en verde: 6 fragmentos y el resumen.
- **Riesgo aceptado por escrito por el propietario:** no hay archivos reales de los trabajadores validados. La validación usó tres libros sintéticos. Algunas filas que antes se aceptaban pueden rechazarse, y las vistas previas anteriores al cambio pueden necesitar otra carga.
- **Producción sigue en `b192fff`.** El despliegue necesita un GO independiente, y master trae además `0165`–`0169` (A1/A2/B1). Volver atrás desde B1-0b-2 sólo requiere cambiar el código.

- **Alcance:** `money_input.py` (`upload_text`, `number_cell`), `import_services.py` (`clean_amount` en lugar de `clean_price`, versión de la política, comprobaciones al aplicar) y `stock_import_services.py`. Sin migraciones; ni finanzas, ni pagos, ni POS, ni promociones, ni frontend.
- **Comportamiento:** texto con 2 decimales como máximo; «S/» sólo con `PEN` guardado (el piloto lo tiene); otras monedas rechazadas sin convertir; nada se repara ni se redondea; celdas numéricas con sus decimales (costo de stock hasta 4) y nunca «ambiguas»; topes en la vista previa; vista previa anterior → 409 `preview_stale`; ningún 500 al aplicar.
- **Pruebas:** `test_import_money.py`, 32 (las 25 preparadas, con 3 expectativas del borrador corregidas, y 7 de las dos revisiones), todas OK. Módulos relacionados más `test_client_sec`: 1 770 OK. Suite completa local (sobre el primer commit): 10 313 pruebas, 1 fallo ajeno (`HealthCheckTest`, aviso de disco al 99 % de este equipo).
- **Revisión independiente:** sin hallazgos altos; un medio (un texto de 27 o más cifras desbordaba el redondeo: 500 en la vista previa) y tres bajos («S/.50», reverificación al aplicar demasiado permisiva, un costo escrito en palabras repetido en el mensaje), todos corregidos con su prueba. Segunda revisión: sin altos; un medio («S/ quinientos» con moneda distinta de PEN repetía la celda en el mensaje) y dos bajos («S/.0» rechazado, máximo del costo de stock mostrado con 2 decimales), corregidos con su prueba.
- **Validación con 3 libros SINTÉTICOS del propietario** (productos, stock y POS de 18 columnas; 32 filas; sólo vistas previas, en local): ninguna regresión, ningún error 500, 0 movimientos de Kardex, catálogo intacto. 16 filas que master aceptaba con un importe mal leído pasan a rechazarse; 5 se corrigen («S/.1500» 0,15 → 1 500; «S/. 2,500.00»; costos de stock de 4 decimales; 12.345 numérico ya no es «ambiguo»). No sustituye la prueba con cargas reales de los trabajadores.
- **Pendiente:** pasar los 2 o 3 archivos reales del propietario por la vista previa (sin aplicar) y medir cuántas filas cambian; después, GO de fusión. No desplegar.

## 2026-11-15 — B1-0b-2 · Decisiones finales (D-B1-0b-2f, 2g y 2h), moneda del piloto comprobada y pruebas de regresión preparadas — sin implementar

- **Decisiones del propietario:**
  - **D-B1-0b-2f, decimal explícito:** «.50» y «,50» se rechazan y se exige «0.50» o «0,50». Sólo cifras 0–9, sin símbolos de moneda incrustados, sin espacios entre cifras y sin formatos ambiguos. El texto nunca se modifica para volverlo válido.
  - **D-B1-0b-2g, precisión:** precio y costo de referencia con 2 decimales, costo de stock hasta 4, también en la celda numérica de Excel; nunca se redondea, y los `Decimal` internos se conservan.
  - **D-B1-0b-2h, opción B:** todo importe escrito como texto lleva 2 decimales como máximo; sustituye la parte de 2g que admitía 4 en texto. Un costo de stock de 3 o 4 decimales sólo llega por una celda numérica o por un valor estructurado ya validado. «13,1234» y «1800,2000» como texto se rechazan; «0,50» se acepta.
- **Moneda de la empresa piloto (consulta de sólo lectura autorizada, 2026-11-15):** existe su fila de `CompanySettings` y `currency` guarda exactamente `'PEN'`. Con la política aprobada, B1-0b-2 aceptará «S/», «s/» y «S/.» para esta empresa. No se consultaron costos, precios ni clientes, y no se modificó nada.
- **Pruebas preparadas** (borrador del futuro `test_import_money.py`, fuera del repositorio mientras sigan en rojo), 24 pruebas. Contra master `9279ca0`:
  - **18 en rojo**, con 204 casos que fallan. Todos son lecturas erróneas confirmadas: monedas, decimales, cifras Unicode, topes, celdas numéricas llamadas «ambiguas», errores 500 al aplicar, versión de la vista previa y los seis casos obligatorios de D-B1-0b-2h;
  - **6 en verde**, que son las garantías que deben conservarse: `costs.view`, otra empresa no aplica un trabajo ajeno (404), fechas, booleanos y fórmulas rechazados, caducidad de la vista previa, lo guardado no se vuelve a leer, y la plantilla oficial carga sus importes.
- **Plantillas oficiales:** las columnas de importe de productos y de historial tienen el formato `0.00`; el costo de la carga de stock lo añade la persona a mano. El repositorio no contiene ningún archivo real del propietario.
- **Estado:** sin GO de implementación. Siguen faltando 2 o 3 archivos representativos anonimizados. No se modificaron los servicios de importación.

## 2026-11-15 — LEGAL-POLICIES-01 (URGENTE · privacidad) · Políticas de privacidad, cookies y WhatsApp/CRM editables — DESPLEGADO en producción (`b192fff`, 2026-11-15 10:40 Lima)

- **Despliegue (2026-11-15):**
  - el hotfix `b192fff` (= `a61a3e2` + la revisión `667482f` + el comando `load_legal_policy`) sustituye a `e0290c1`;
  - copia previa `db-20261115-102645.sql.gz`, con archivos;
  - imágenes `release-b192fff`: backend `7c0ff1a2eaf7`, frontend `36428ca62e6d`;
  - `0165_company_legal_policies` se aplicó a las 10:39:50 con `lock_timeout=5s`, antes de cambiar el código; servicio sano a las 10:40:10;
  - `healthcheck.sh` todo OK; 0 errores en los registros después del cambio.
- **Textos:**
  - los redactó el asistente con datos verificados (identidad de la empresa, AWS `sa-east-1`, integraciones activas: SMTP, Google Analytics e Izipay en TEST; Meta, TikTok y WhatsApp Business sin configurar);
  - se publicaron con `load_legal_policy --publish`, auditado con `source: command`;
  - **no los ha revisado un abogado**; el propietario puede editarlos y volver a publicarlos desde el panel.
- **Verificación externa (2026-11-15):**
  - `/privacy`, `/cookies` y `/privacy/whatsapp` responden 200 por HTTPS (Let's Encrypt, válido hasta 2027-01-05), sin iniciar sesión y sin redirección;
  - el HTML del servidor contiene CMAU CORP E.I.R.L., el RUC 20610159886 y blackdogstoreperu@gmail.com;
  - el pie tiene los tres enlaces y «Preferencias de cookies», que abre el diálogo existente;
  - 390 y 1280 px sin desplazamiento horizontal ni errores de página;
  - la API de administración responde 401 sin sesión.
- **Vuelta atrás:** sólo de código, con las imágenes `release-e0290c1` y `git checkout e0290c1`; la tabla nueva puede quedarse. Script en `~/Library/Caches/blackdog-preflight/legal-20261115/deploy/rollback.sh`.
- **Pendiente:**
  - #290 FUSIONADO en master como `5f29d88` (2026-11-15): une `0165_company_legal_policies` con `0165`–`0168` mediante `0169`;
  - en la próxima ventana, master aplica `0165`–`0169` sobre una base que ya tiene la del hotfix.

- **Prioridad P0 del propietario:** desbloquear la validación de Meta con una política de privacidad pública y real. B1-0b-2 sigue sin implementar.
- **Estrategia: hotfix** `hotfix/legal-policies` sobre el código de producción `e0290c1` (esquema `0164`), independiente de A1/A2/B1:
  - una **tabla nueva** `CompanyLegalPolicy` con la migración `0165_company_legal_policies`, que depende de `0164` y no cambia ninguna tabla existente; la vuelta atrás de sólo código es segura;
  - master la une a `0165`–`0168` con `0169_merge_legal_policies`, vacía, como `0041`. Ruta ensayada en local: `0164` → hotfix `0165` → `0165`–`0168` → `0169`, y vuelta atrás.
- **Modelo:** tres documentos por empresa (`privacy`, `cookies`, `whatsapp`) con `draft_text` y `published_text`. Guardar no publica; «Publicar» copia el borrador. No se publica un texto vacío ni uno con campos como «[RUC]». La auditoría registra quién, qué y la longitud, nunca el texto.
- **Permisos:** los de la configuración de la empresa: `company.view` para leer, y `company.manage` con alcance de toda la empresa para escribir. La API lo comprueba (403); otra empresa responde 404.
- **Panel:** Administración › Configuración › Políticas legales (`/admin/settings/legal`), con tres pestañas: editar, guardar, vista previa, publicar, retirar y abrir la página pública.
- **Páginas públicas** (`/privacy`, `/cookies`, `/privacy/whatsapp`):
  - se renderizan en el servidor con el texto publicado de la empresa del dominio;
  - el texto plano («#», «##», «-») se convierte en elementos React escapados, nunca en HTML;
  - sin publicación, `/privacy` y `/cookies` muestran el aviso existente y `/privacy/whatsapp` un mensaje controlado.
- **Footer:** Política de privacidad, Política de cookies, Privacidad de WhatsApp y CRM, y Preferencias de cookies, que abre el diálogo de consentimiento existente.
- **Sin datos del piloto en el código:** CMAU CORP, el RUC y el correo viven sólo en los textos de la empresa, guardados desde el panel.
- **PR #289** (borrador, columna `privacy_policy_text` con `0169` sobre `0168`) no se puede desplegar sobre `0164`. Su idea (texto plano por empresa, escapado) se reutiliza; **cerrado sin fusionar** como reemplazado por #290 (2026-11-15).

## 2026-11-15 — B1-0b-2 · Política cerrada, sin GO de implementación · prueba aleatoria corregida (#287)

- **#287** (`test/inventory-ai-ref-flake`, sólo pruebas), HEAD `bfcc0b4`, fusionado como `630d49c` con CI 7/7. Las comprobaciones de fugas de `test_inventory_ai_structured` ya no dependen del `ref` aleatorio: se comprueba su forma, se deja en blanco y se fija un `nonce` del peor caso. El módulo de IA no cambia.
- **Decisiones del propietario para B1-0b-2:**
  - «S/», «s/» y «S/.» sólo con un `PEN` guardado; «PEN» y «soles» como palabras, «$», USD y otras monedas, rechazados; nunca convertir (D-B1-0b-2c);
  - precisión por campo (D-B1-0b-2d);
  - topes en la vista previa sin errores 500, aplicación atómica y ninguna vista previa antigua aplicada sin las validaciones nuevas (D-B1-0b-2e).
- **Matriz sintética** (local, fuera del repositorio): las lecturas erróneas de la auditoría se repiten igual en precio, costo de referencia y costo de stock. Además:
  - «S/ 1500» se acepta hoy aunque la moneda de la empresa esté vacía o sea USD;
  - una celda numérica con 4 decimales se redondea en el costo de stock (13,1234 → 13,12);
  - **error 500 al aplicar** con precio ≥ 1e8, costo de referencia ≥ 1e10 o costo de stock ≥ 1e10 (`ValidationError` / `InvalidMovementError` sin capturar; sin datos a medias).
- **Estado:** sin GO de implementación. Faltan 2 o 3 archivos representativos anonimizados del propietario. No se modificaron los servicios de importación.

## 2026-11-15 — B1-0b-1 · Costos de inventario sin importes ambiguos — FUSIONADO en master `9ab8430` (#285), sin desplegar

- **PR #285** `fix/inventory-money-ambiguity`, HEAD `a696110`, fusionado como `9ab8430` con CI 7/7 sobre ese HEAD; CI de master verde 7/7 sobre `9ab8430` (la primera pasada falló por azar en `test_inventory_ai_structured.test_extra_fields_never_travel`: el `ref` aleatorio `c1-29999d` contenía «9999»; ajeno a #285, verde al relanzar). Sólo backend; **sin migraciones** y sin cambios de frontend. Decisión: DEC-INV-MONEY-01 ([docs/adr-money-input.md](docs/adr-money-input.md)).
- **Analizador común** `backend/store/money_input.py`: la política de B1-0 para el texto («5.500» ambiguo, dos importes, más de 2 decimales, moneda, exponente y signo rechazados). `supply_services` la usa en vez de sus expresiones propias.
- **Puertas cubiertas:**
  - costo del equipo (`stock_unit_services._money`);
  - costo de la línea bajo pedido, que se pasa como `Decimal` (los costos internos de 4 decimales ya no se convierten en texto);
  - costo inicial del registro guiado (texto con la política; `float` rechazado);
  - costo de referencia (`admin_views._clean_reference_cost`; números enormes y exponentes con mensaje, sin error 500);
  - carga de equipos: una celda numérica es un número; sus errores de costo llevan el prefijo «Costo del equipo: » y ocultan el importe sin `costs.view`.
- **Sin cambios:** costos e importes históricos, `costs.view`, COST-WRITE-AUTHORITY, aislamiento por empresa, Kardex. No se tocaron devoluciones, reembolsos, finanzas, pagos, POS, promociones, notas de débito, checkout, reservas ni las cargas de productos y de stock.
- **Pruebas:** `test_inventory_money.py`, 27 pruebas (formatos, valores tipados, 4 decimales, permisos, multiempresa, recepción de equipos y bajo pedido, compatibilidad). Base 637 OK; afectadas 2 606 OK; CI 7/7.
- **Revisión adversaria:** primera pasada NO LISTO (código de error que rompía `test_cost_write_authority`, error 500 con 1e30, `float` en el stock inicial, código perdido en el registro guiado, `-0`), todo corregido en `74d2a03`; segunda pasada LISTO, 0 altos.
- **Deuda aceptada (baja):** el mensaje de importe ambiguo muestra 3 decimales cuando la última cifra no es cero.
- **Nota de despliegue:** una vista previa de carga hecha antes del despliegue se aplica con la lectura antigua; caduca a la hora (`IMPORT_PREVIEW_TTL_SECONDS`).
- **Siguiente:** B1-0b-2 (cargas de productos y de stock) con la política de moneda aprobada el 2026-11-15, sin implementar hasta revisar 2 o 3 archivos representativos del propietario; fuente de la moneda (D-B1-0b-2c) y precisión por campo (D-B1-0b-2d) aprobadas el 2026-11-15. B1-0b-3 (finanzas, reembolsos, devoluciones) y los flujos restringidos esperan GO. La consulta de producción sobre costos mal leídos sigue sin ejecutar. No desplegar: `0165`–`0168` necesitan su propia ventana.

## 2026-11-15 — B1-0b-2 · Auditoría de las cargas de productos y de stock — PROPUESTA, sin cambios de código

- Lectura y ejecución local sobre `9ab8430`, sin cambiar código; detalle fuera del repositorio en `~/Library/Caches/blackdog-preflight/b10b2-plan-cargas-20261114.md` (ampliado el 2026-11-15).
- `import_services.clean_price` escribe el **precio al cliente**, el costo de referencia, el costo histórico (sólo informe) y el costo de la carga de stock. Las cargas sólo aceptan `.xlsx`; las plantillas dan formato numérico `0.00` a las columnas de importe.
- **Lecturas erróneas confirmadas hoy (ALTO):**
  - «S/.1500» se guarda como **0,15** (se quita «S/» y queda «.1500»);
  - «1800 2000» se guarda como 18 002 000; «5 500» como 5 500 sin aviso;
  - «$1500» se guarda como S/ 1 500;
  - «1800,2000» como 1 800,20; «5.500,1234» como 5 500,12; «1.2,3» como 12,30; «5.5555» como 5,56;
  - una celda numérica con 3 decimales («12.345») se rechaza como ambigua aunque era un número;
  - no hay tope: un precio de 1e15 pasa la vista previa y al aplicar `apply_products` lanza un `ValidationError` de Django que `import_views` no captura (error 500; MEDIO).
- Las mismas lecturas se confirmaron de punta a punta con una prueba desechable de `preview_products` (precio y costo de referencia), que se borró.
- **Bien hoy:** «5.500» y «5,500» ambiguos, negativos y exponentes rechazados, COST-WRITE-AUTHORITY al previsualizar y al aplicar, caducidad de la vista previa a la hora, ninguna vuelta a leer la celda al aplicar.
- **Decidido (2026-11-15):** D-B1-0b-2c (sólo un `PEN` guardado acepta «S/» y «S/.»; sin valor por defecto) y D-B1-0b-2d (precisión por campo).
- **Pendiente:** archivos representativos del propietario y GO de implementación.

## 2026-11-14 — B1-1 · Asistente «Actualizar lista de proveedor» (WhatsApp) — FUSIONADO en master `f35bd6f` (#283), sin desplegar

- **PR #283** `feat/supplier-whatsapp-assistant`, HEAD `cd0ac50`, fusionado como `f35bd6f` con CI 8/8 sobre ese HEAD y CI de master verde. **Frontend**, más una línea en el manifiesto de paridad de pantallas (`H412b`, `tests.py`); sin cambios de backend ni migraciones. Aplica D-B1-1 a D-B1-4 (DEC-SUPPLIER-LIST-01).
- **Pantalla:** `/admin/products/suppliers/offers/update-list`, a la que se llega desde «Ofertas».
  - **Datos de la lista:** proveedor, fecha del mensaje (Lima), moneda de la lista y plazo.
  - **Por cada línea:** se pega la lista y se ve lo leído y las configuraciones del servidor (`/catalog/vocabulary/` y `/catalog/resolve/`).
  - **Importes:** cada uno se clasifica a mano como Costo, Referencia o Ignorar.
  - **Precio y cantidad:** el precio comercial lo escribe una persona; la cantidad queda «sin confirmar».
- **Guardado:**
  - sólo las configuraciones limpias que se eligen, con una vista previa exacta;
  - la simulación devuelve los errores de cada fila a su fila;
  - después va al importador oficial de B0 como lista parcial: nunca desactiva ofertas omitidas y conserva `already_applied_content`.
- **Colores compuestos (regla del propietario, 2026-11-14):** una palabra desconocida que puede formar parte de un color comercial («Glaciar Blanco») nunca se quita para dejar el resto listo para guardar.
  - Una palabra desconocida pegada a un color bloquea la línea. Sólo la resuelven la paleta del modelo o un alias de la empresa (A2); corregir el texto sólo vale para errores de escritura. Se retiró el selector «Elegir qué palabras son el color».
  - **Texto recibido y corregido** (`supplier-list-corrections.ts`, sólo en memoria): la lista tal como se pegó (también en varios trozos o soltada en el cuadro) se compara con cada lectura posterior. Una línea corregida muestra «Texto recibido» y «Corregido a mano», en la línea y en la vista previa (sin importes sin `costs.view`), con las palabras sin reconocer que se quitaron.
  - Una línea corregida queda **bloqueada** si su color conserva sólo parte de las palabras de un color recibido del mismo modelo (por su id), aunque ese color ya esté en la paleta, salvo que la misma configuración se recibiera con ese color tal cual. Las erratas, también en una línea hermana, siguen permitidas.
  - Sólo «Empezar otra lista» olvida lo recibido; pegar encima cuenta como corrección (con aviso), y lo que se corta, copia o arrastra desde el cuadro nunca vuelve como recibido. Cada lectura vuelve a pedir el vocabulario.
- **Privacidad:**
  - teléfonos, IMEI, series, correos, enlaces y contactos se ocultan;
  - las palabras desconocidas, como los nombres, nunca van a `/resolve/`;
  - el texto pegado no se guarda.
- **Costos:**
  - sin `costs.view` no se ve ningún importe del proveedor;
  - «$» sólo puede ser costo si la moneda de la lista se escribe con «$» y es la de la empresa;
  - nunca se convierte entre monedas.
- **Camino anterior** (`InventoryTextPreview`): el importe suelto ya no se pone solo como costo (DEC-INV-TEXT-03A).
- **Pruebas:** Jest 3 683/3 683; `tsc` y ESLint con 0 errores; `next build` correcto; backend focal 288 OK (2 pendientes de R-4); CI 8/8.
  - **Playwright aislado, 9/9:**
    - las 14 líneas dan 19 configuraciones;
    - una paleta sin colores compuestos bloquea las líneas 6, 9, 11 y 13;
    - guardado parcial y lista repetida;
    - «Crear variante» deja un borrador;
    - un usuario sin `costs.view` y otro sin `products.manage`;
    - un nombre de persona nunca viaja, ni con la duda ni al corregir el texto;
    - borrar «glaciar» del texto no desbloquea la línea;
    - 1280 y 390 px.
- **Revisión independiente adversaria (cuatro pasadas y una verificación final: «lista»; con la regla de colores, seis pasadas más hasta «READY»):** el alto (colores compuestos partidos en el navegador) y todos los medios, corregidos: gramática frente a vocabulario, decisiones de importe, errores al volver a leer, importes visibles sin `costs.view`, paginación, «$», palabras de relleno, privacidad al elegir el color y una respuesta atrasada que pisaba la lectura.
- **Decisión del propietario (2026-11-14):** no se permite quitar una palabra desconocida de un color, ni eligiendo palabras ni borrándola del texto (D-B1-5). Deuda aceptada (LOW, del lado prudente): una línea más corta del mensaje siguiente puede mostrarse como corrección.
- **Siguiente:** B1-0b-1 (costos de inventario) autorizado, en rama aparte `fix/inventory-money-ambiguity`, sin fusionar. B1-0b-2 sólo plan; B1-0b-3 y los demás esperan GO. No desplegar: `0165`–`0168` necesitan su propia ventana.

## 2026-11-14 — B1-0b · Auditoría de los otros analizadores de importes — PROPUESTA, sin cambios de código

- Lectura y ejecución sobre `9f5410a`, sin cambiar código. Detalle fuera del repositorio: `~/Library/Caches/blackdog-preflight/b10b-auditoria-20261114.md`.
- **ALTO:** estos analizadores leen «5.500» (y algunos «5,500» o «1800,2000») como 5,50 sin aviso:
  - el costo de cada equipo (`stock_unit_services._money`), también en las filas de equipos al recibir una línea bajo pedido;
  - el costo inicial del registro guiado (`clean_cost`);
  - el costo de referencia (`admin_views`);
  - la carga de productos y de stock (`import_services.clean_price`), que además lee «1800 2000» como 18 002 000 y «$1500» como soles;
  - el precio fijo de las promociones.
- **MEDIO:** reembolsos, finanzas (pagos fijos), descuento y efectivo del POS, y la nota de débito fiscal.
- **BAJO:** devoluciones (la pantalla ya es estricta) y flete.
- **Trampas:** los costos internos llevan 4 decimales y no se puede volver estricto el texto de `clean_cost`; hay que separar el texto de los valores ya tipados.
- **PR propuestos:**
  - **B1-0b-1:** un analizador compartido para los costos de inventario, sin flujos restringidos;
  - **B1-0b-2:** la carga de productos y de stock, que primero necesita decidir qué hacer con «S/» y «$» y probar con archivos reales;
  - **B1-0b-3:** finanzas, reembolsos y devoluciones, con GO propio.
  - **Sólo con autorización expresa:** promociones, POS y la nota de débito.
- **Pendiente:** una consulta de sólo lectura de producción para detectar lecturas erróneas anteriores a B1-0 (por ejemplo, costos de menos de S/ 100 en productos de más de S/ 1 000). No se ejecutó.

## 2026-11-14 — B1-0 · Importes de abastecimiento nunca ambiguos — IMPLEMENTADO y FUSIONADO en master `9f5410a` (#281), sin desplegar

- **PR #281** `fix/supplier-money-ambiguity`, HEAD `6a35a2f`, base `bc4bbfa`. **Fusionado** el 2026-11-14 en `9f5410a` con GO del propietario: CI 8/8, 0 commits por detrás. Sin migraciones.
- **Problema:** `supply_services.clean_money` cambiaba cada coma por un punto, así que «5,500» se guardaba como **5,50**. Lo leen las ofertas (pantalla, registro guiado y carga de archivos), la recepción de una línea bajo pedido y el costo real.
- **Corrección** (DEC-SUPPLIER-LIST-01):
  - un separador seguido de 3 dígitos que pueden ser miles da `ambiguous_amount`;
  - un separador seguido de 4 o más dígitos (antes «1800,2000» se guardaba como 1800,20) se rechaza;
  - los miles sólo en grupos exactos de tres;
  - dos importes en el mismo texto dan `several_amounts`;
  - los espacios como separador de miles se rechazan nombrando las dos lecturas;
  - una celda numérica de Excel se lee como número;
  - los valores guardados no cambian.
  - En el frontend, la pista del costo pactado se muestra con 2 decimales.
- **Pruebas:**
  - `test_supply_money` 14, más las suites de abastecimiento (338) y Jest 3 555/3 555;
  - suite completa local 10 237, con un único fallo preexistente que depende de la hora (`test_deploy_scripts.HealthCheckTest`, el «respaldo de hoy» de noche en Lima). Falla igual en master.
- **Revisión adversaria en dos pasadas:** el alto (dos precios sin espacio leídos como decimales) y todos los bajos, corregidos. El medio, otros analizadores que no usan `clean_money`, queda como **B1-0b** propuesto, porque toca contratos compartidos.
- **Decisiones D-B1-1 a D-B1-4: APROBADAS** (DEC-SUPPLIER-LIST-01).
- **Riesgos monetarios que B1-0 no cubre** (auditoría B1-0b en curso; no se cambian sin un GO nuevo): el costo de cada equipo en la recepción (`stock_unit_services._money`), `cost_services.clean_cost`, el costo de referencia (`admin_views`), y devoluciones, reembolsos y entregas (`order_returns`, `order_refunds`, `delivery_services`). Todos pueden leer «5.500» como 5,50.
- **Siguiente:** B1-1 (asistente de listas de WhatsApp) en `feat/supplier-whatsapp-assistant`, sin fusionar hasta su revisión final. Auditoría de B1-0b.

## 2026-11-13 — A2-2 · Vocabulario de proveedores (frontend) y deuda de A1b-2b — IMPLEMENTADO y FUSIONADO en master `f0b2c87` (#279), sin desplegar

- **PR #279** `feat/catalog-aliases-ui`, base master `bcab3e4`, HEAD `ff143d2`. **Fusionado** el 2026-11-13 en `f0b2c87` con GO del propietario: CI 8/8 sobre `ff143d2`, 0 commits por detrás, sólo `frontend/`. **Sólo frontend:** no cambia el backend ni el contrato y no hay migraciones. Consume `…/catalog/aliases/`, `…/catalog/vocabulary/` y `…/catalog/resolve/`, más el endpoint de producto que ya existía (`is_pending_draft`).
- **Qué añade:**
  - «Vocabulario de proveedores» (`#vocabulario`):
    - pestañas para palabras de modelo, nombres de modelo y opciones por rol;
    - crear y editar en línea, y borrar con confirmación;
    - destino real de cada alias y marca «Sin efecto» cuando una etiqueta lo tapa;
    - el error del servidor aparece junto a su campo;
    - escritura sólo con `products.manage`.
  - «Probar una descripción» (`#probar-descripcion`): muestra el resultado de `/resolve/` con estados, lecturas, lo que falta, dudas y candidatas. Las acciones son sólo texto; no hay campos de importe, cantidad ni IMEI.
  - Paleta del modelo: los alias de cada opción, leídos una sola vez del vocabulario.
  - Los 9 estados del resolutor explicados en castellano.
- **No duplica la interpretación:** el navegador no parte colores, no pliega acentos ni empareja alias. Todo sale de A2-1.
- **Deuda de A1b-2b corregida, con pruebas de regresión:**
  1. «Publicado» sólo se puede marcar si el producto no es un borrador pendiente y la paleta se leyó bien; mientras no se sepa, la casilla queda deshabilitada.
  2. Una relectura fallida muestra «No se pudo actualizar; datos de hh:mm» y bloquea «Crear variante» y «Habilitar».
  3. Una combinación recién creada queda ocupada hasta que la relectura la confirma.
- **Pruebas:** Jest 3 555/3 555; `tsc` limpio; ESLint sin errores (27 avisos, todos en archivos no tocados, igual que en la base); `next build` correcto. Playwright aislado 24/24: `catalog-aliases` 6, `catalog-editor` 4, `catalog-model-cockpit` 10 y `catalog-model-palette` 4, de 320 a 1280 px sin desborde. Capturas de escritorio y móvil fuera del repositorio.
- **Revisión independiente adversaria, en dos pasadas:**
  - primera: 0 altos, 1 medio y 8 bajos. El medio: una marca de «Publicado» hecha antes del bloqueo se enviaba igual al guardar;
  - segunda: verificó las correcciones y encontró 3 bajos nuevos. Se corrigieron dos: la marca previa al bloqueo ya no reaparece, y el foco ya no se pierde tras editar con una búsqueda activa.
- **Deuda aceptada:** las lecturas de nombres de línea y de atributos para el vocabulario se hacen una vez al abrir la página. Si se renombra una línea o un atributo en otra sección, los nombres se ven al recargar. Sólo afecta lo que se muestra.
- **Siguiente:** auditoría y diseño formal de B1 (D-B1-1 a D-B1-4), sin implementar hasta que se aprueben. El despliegue de `0165`–`0168` necesita una ventana propia y autorización expresa.

## 2026-11-13 — A2-1 · Alias de catálogo por empresa y resolución comercial (backend) — IMPLEMENTADO y FUSIONADO en master `9841966` (#277), sin desplegar

- **PR #277** `feat/catalog-aliases` (base `d0945cb`, HEAD `11fb2da`). Aplica las decisiones del propietario del 2026-11-13: P3/P5, P6, P7, P8 y P9 (DEC-CATALOG-ALIAS-01). **Fusionado** el 2026-11-13 en `9841966` con autorización del propietario: CI 7/7 sobre `11fb2da`, 0 commits por detrás. **Sin despliegue ni migración productiva.** Producción sigue en R4.5 `e0290c1`, esquema `0164`.
- **Migración `0168`:** sólo crea la tabla `CatalogAlias`, con `UNIQUE(company, scope, alias_key)` y dos `CHECK`. Se ensayó ida, vuelta e ida en una base aislada; `makemigrations --check` no detecta cambios y `check_model_names` = 0. Se despliega con `0165`–`0167` en una sola ventana, antes que el código. La vuelta atrás es sólo de código.
- **Qué añade:**
  - `catalog_aliases`: único escritor de alias, con sus colisiones, cadenas, límites y auditoría con la empresa;
  - `configuration_resolver`: resolución de sólo lectura, con 9 estados y la regla R-COL;
  - endpoints `…/catalog/aliases/`, `…/catalog/vocabulary/` y `…/catalog/resolve/`;
  - integración en `resolve_variant_spec`, las vistas previas de productos, ofertas y equipos, el emparejador de texto (SIM y región) y el aviso de `catalog_proposal.propose`.
- **Las 14 líneas** (fixture intacto; cada campo es un fragmento literal de la línea):
  - 19 configuraciones: 4 existentes, 5 válidas sin variante, 2 fuera de paleta y 8 incompletas;
  - con la paleta sin compuestos: 19, con 4 `ambigua` (líneas 6, 9, 11 y 13);
  - «Blanco» A (color de la empresa fuera de la paleta): fuera / existente / válida;
  - «Blanco» B (inexistente): «blanco azul» `ambigua` + naranja, 18 configuraciones;
  - línea 11: `incompleta` (región), con la variante LL/A sólo como candidata, igual en recepción y en ofertas.
- **Pruebas:** `test_configuration_resolver` (47, 2 pendientes con nombre) y `test_catalog_aliases` (36). Suite completa local sobre `f99e2fa`: **10 224 OK** (8 omitidas). Las compuertas del CI quedaron registradas: la entrada externa `docs/catalog-commercial/**` y la clase `AliasConcurrencyTest` en `flushing`. HEAD final `11fb2da`, con el CI del PR sobre él.
- **Revisión independiente adversaria, en dos pasadas:**
  - primera: 1 alto (R-COL partía colores con guion), 8 medios y 6 bajos;
  - segunda: verificó las correcciones y encontró 1 medio nuevo (un alias con guion podía apuntar a otro color) y 3 bajos. Están corregidos en `11fb2da`.
  - Riesgos aceptados y sin lectura silenciosa: no hay bloqueo contra la carrera entre crear una etiqueta y crear un alias (la etiqueta gana y el alias aparece como `shadowed`); un modelo creado después puede volver `ambiguous` un alias, y la lectura lo dice; se admite el reemplazo de una palabra que todavía no está en ningún modelo, pensado para modelos futuros.
- **Cambios de contrato intencionados:**
  - el emparejador de texto admite `sim` y `region`;
  - una oferta que coincide en parte nombra lo que falta («nunca se elige sola»);
  - las vistas previas avisan cuando leen por alias;
  - opciones y modelos no pueden tomar el texto de un alias (`conflict_with_alias`).
- **R-4:** P1 (colores compuestos) y P2 (origen del «22») siguen **PENDIENTES**, con las pruebas `R4_SPLIT_READING_23` y `R4_OWNER_COUNT_22` pendientes con nombre propio. **P4 APROBADA** (2026-11-13): una línea sin color es una configuración `incompleta`, nunca una variante lista; es lo que ya hace A2-1 (línea 2).
- **Eliminación en cascada:** borrar un modelo o una opción borra sus alias. Hoy ninguna ruta de la aplicación borra modelos ni opciones (las opciones además están protegidas por la paleta y las variantes), así que sólo ocurre desde consola. Deuda: auditar esa cascada cuando exista una ruta de borrado.
- **Siguiente:** A2-2 (frontend) autorizado en `feat/catalog-aliases-ui`. B1 espera GO. Despliegue de `0165`–`0168` con GO propio.

## 2026-11-13 — A1b-2b · «Cockpit» del modelo (crear variante desde la paleta, habilitar para la venta) — IMPLEMENTADO y FUSIONADO en master `fc0a513` (#275), sin desplegar

- PR #275 `feat/catalog-model-cockpit`, head `075d998`, base `4cddef5` (código = `e796795`). **Sólo frontend:** sin migraciones y sin cambios de backend; consume los endpoints de A1b-2a (#274). Producción sigue en R4.5 `e0290c1` (esquema `0164`); el cockpit necesita `0165`–`0167`, que siguen pendientes de producción. **Fusionado** el 2026-11-13 en `fc0a513` con autorización del propietario (CI 8/8 en `075d998`). No desplegado.
- **Qué añade en la página del modelo:**
  - **resumen** (`ModelStatusSummary`): completas, borradores, por revisar, configuraciones sin variante y roles que faltan; sale sólo del payload de la paleta;
  - **«Crear variante»** sólo en combinaciones completas sin variante y sólo con `products.manage`. El nombre propuesto es igual al que genera `variant_name` y es editable; la variante nace como borrador;
  - **estados** «Borrador» / «Habilitada» / «Publicada» / «Oculta», con procedencia y fecha de habilitación;
  - **«Habilitar para la venta»**: sólo con `products.manage`, con «publicar» opcional y desmarcado; los problemas `not_ready` se muestran en una lista legible;
  - **filtros** «Sólo sin variante» y «Por revisar» (borrador, sin precio, sin imagen, fuera de paleta, incompleta);
  - **un solo POST** por acción, con 404/409/red/500 explicados y la paleta releída tras cada cambio;
  - **táctil:** botones de 44 px a 390 px, incluidos los que señaló A1.
- **Históricos:** sin procedencia se ven como antes («Publicada»/«Oculta»), nunca como borrador.
- **Pruebas:**
  - Jest 3 495/3 495 (35 nuevas); `tsc`, ESLint (0 errores) y `next build` limpios;
  - Playwright aislado (`blackdog_e2e_a1b2b`, :8634/:3074): `catalog-model-cockpit` 10/10 a 1280 y 390 px, con 0 stock / 0 movimientos / 0 equipos comprobados en base, 403 sin permiso y 404 entre empresas;
  - specs existentes: `catalog-model-palette` 4/4, `catalog-editor` 4/4, `catalog-variant-images` 1/1.
- **Revisión independiente adversaria:** 0 altos; 8 medios y 10 bajos corregidos en `075d998`. La segunda pasada dio OK.
- **Deuda técnica (registrada por el propietario, 2026-11-13; el backend sigue siendo la autoridad):**
  1. La casilla «Publicado» del editor de variante puede marcarse en un borrador mientras la paleta carga o si su lectura falló (el servidor lo rechaza con `draft_pending`). Corrección propuesta: deshabilitar la casilla mientras `palette` no esté cargada y cuando la fila sea `draft_pending` según el serializador de producto (`is_pending_draft`), sin depender de la paleta.
  2. Si una relectura de la paleta falla, la tabla conserva el último estado mostrado. Corrección propuesta: marcar el estado como desactualizado («No se pudo actualizar; datos de hh:mm») y bloquear «Crear variante»/«Habilitar» hasta una lectura correcta.
  3. «Crear variante» puede reaparecer un instante durante una relectura en curso tras crear (el servidor rechaza el segundo intento con `duplicate`). Corrección propuesta: mantener las combinaciones recién creadas como ocupadas en el estado local hasta que la relectura las confirme.
  Se corrigen en un PR pequeño de frontend antes de la auditoría comercial previa a la publicidad; sin cambios de contrato backend.
- **Observación:** los campos de texto del panel miden 42 px por la regla global `.admin-workspace`; los botones, 44.
- **Siguiente:** CI y GO del propietario para fusionar; A2 y B1 esperan GO.

## 2026-11-12 — A1b-2a · Borradores de variante desde la paleta y habilitación comercial — FUSIONADO en master `e796795` (#274), sin desplegar

- PR #274 `feat/catalog-variant-draft`, head `d93ed14`, base `6f342f5`; CI 7/7 y suite local completa 10 144 OK. Sólo backend; frontend sin tocar (A1b-2b).
- **Migración `0167_catalog_variant_draft`** (aditiva, reversible, sin `RunPython`): `Product.draft_origin` (`''` | `'palette'`, `db_default=''`), `sale_enabled_at`, `sale_enabled_by`, índice parcial por empresa. Probada `0166 → 0167 → 0166 → 0167` en base aislada.
- **Crear:** `POST /api/admin/catalog/models/<pk>/variants/` (`products.manage`): el producto que ES la combinación completa de la paleta, oculto, `0.00`, sin serializar, sin stock, nombre generado en orden de rol (editable), auditoría `product_variant_created_from_palette`.
- **Habilitar:** `POST /api/admin/products/<pk>/enable-sale/` (`products.manage`): bloqueo producto → modelo, revalidación bajo bloqueo (empresa, paleta, reglas de publicación, precio > 0; seminuevos por equipo), `sale_enabled_at/by`, auditoría `product_variant_enabled`; `already_enabled` 409, `not_ready` 400, 404 ajeno; concurrencia: una sola habilitación; `publish=True` opcional, sólo ese producto.
- **Defensa central:** un borrador pendiente no se vende ni se habilita por tienda, carrito, checkout, apartados, campañas, API v1, caja (cantidad y equipo), bajo pedido (`set_sale_mode`, `sells_on_order`), formulario, editor, bloque, «publicar listos», carga con «Destino: Tienda online», propuesta de catálogo, visibilidad de modelos ni admin de plataforma. En `unit_hold_services` sólo se añadió la exclusión de equipos de borradores pendientes del tope de apartados web.
- **Históricos intactos** (6 casos probados): seminuevo a precio 0 por equipo, filas de propuesta de catálogo, cargas a 0,00, «sólo stock interno», variante publicada fuera de paleta, ocultar/republicar. Decisión del 2026-10-13 y política de caja a 0,00 (#196) sin cambios. **Contrato público byte a byte igual.**
- **Contratos de administración que cambian:** dos endpoints nuevos; `PATCH …/products/<pk>/` y `PUT …/variant/` responden 400 `draft_pending` al publicar un borrador pendiente; `PATCH …/sale-mode/` 400 `draft_pending`; campos nuevos en `GET …/palette/` y en el serializador de productos del panel.
- **Pruebas:** `test_catalog_variant_draft` 38 (creación, permisos, tenencia, habilitación, seminuevos, `publish`, ciclo borrador → habilitada → publicada → oculta → republicada, carrera, rutas de elusión, históricos, exportaciones, contrato público). Revisión adversaria: 0 altos; medios y bajos corregidos en `d93ed14`.
- **Frente de ventanas:** sin solape con PR recientes; `merge-tree` contra #249 sin conflictos.
- **Política de migración y reversión:** ver DEC-CATALOG-VARIANT-DRAFT-01 (`0165`–`0167` pendientes de producción; migrar antes del código; reversión sólo de código; revertir `0167` borra procedencia y habilitación y exige autorización; `check_model_names` como preflight).
- **Siguiente:** A1b-2b (frontend, `feat/catalog-model-cockpit`) autorizado tras este cierre; A2 y B1 esperan GO.

## 2026-11-12 — A1b-1 · Columnas por rol en cargas y exportaciones, nombre de modelo normalizado (CATALOG-COMMERCIAL-01) — FUSIONADO en master `402ce17` (#271), sin desplegar

PR #271 `feat/catalog-roles-io` (head `3bbd799`, base master `a362a65`), **fusionado en `402ce17`** el 2026-11-12 con autorización del propietario (CI 8/8 en ese head); sólo código y pruebas; esta entrada es su documentación (PR `docs/a1b-1`). Producción sigue en R4.5 `e0290c1` (esquema `0164`); `0165` (A1) y `0166` (A1b-1) se desplegarían juntas, en una sola ventana de migración, con GO aparte. **Nada de esto está desplegado.**

- **Estado inicial (verificado en `a362a65`):** `ProductModel` sólo tenía `slug` único por empresa; SIM/Región se leían sólo en el preset histórico; la plantilla de productos terminaba en Modelo · Capacidad · Color · Línea; `_VariantCells` separaba capacidad/color por `kind`; `_by_model` pasaba dos etiquetas; la capacidad del reconocedor y de las propuestas se buscaba por nombre; `resolve_variant_spec` rechazaba una descripción parcial que una variante histórica sí llevaba; la vista previa de productos consultaba modelo y paleta por fila; `update_attribute` devolvía `role_taken` para un choque de nombre.
- **Qué añade:**
  - `ProductModel.normalized_name` (DEC-CATALOG-NAME-01, D-A1b-1 **aprobada**): minúsculas, sin acentos, espacios colapsados; nada más se quita. Único por empresa donde no está vacío (UNIQUE parcial). `create_model`/`update_model` responden `duplicate`/`name` nombrando el modelo que ya existe; `find_model` es la búsqueda común de lectores y escritor (clave normalizada o, para filas del código anterior, nombre sin mayúsculas).
  - **Migración `0166_catalog_model_normalized_name`** en tres pasos: columna nullable → `RunPython` que rellena y **se detiene listando** empresa, ids y nombres si dos modelos de una empresa normalizan igual (patrón `0115`) → `NOT NULL` con `db_default=''` + índice + UNIQUE parcial. Reversible. Nunca renombra, fusiona ni borra; `slug` y URL intactos. `db_default=''` deja insertar al código anterior (vuelta atrás «código primero»); sus filas quedan con clave vacía, fuera de la regla, hasta su siguiente guardado; el servicio nuevo las pliega igualmente al comparar.
  - `python manage.py check_model_names`: la **compuerta** (código de salida 0 = limpio; 2 = colisión, clave vacía o clave desfasada), antes y después de `0166`; `--fill` rellena las claves vacías o desfasadas y **se detiene sin escribir nada** ante una colisión (mismo texto que la migración, filas bloqueadas mientras mira y escribe). Imprime ids de empresa e ids y nombres de modelo únicamente.
  - **Ventana «código anterior sobre `0166`» (vuelta atrás código primero), probada con tests y sobre la copia:** una fila que inserta el código anterior queda con clave vacía (fuera de la regla) y el código nuevo la lee y la escribe; un **renombrado** del código anterior deja la clave **desfasada**: ningún lector la sigue (`find_model` pliega el nombre, nunca confía sólo en la clave), la base niega esa clave a un modelo nuevo y el servicio lo explica por nombre (`duplicate`/`name`); dos filas del código anterior que normalizan igual (invisibles al UNIQUE parcial) las detecta la compuerta y **el primer guardado de cualquiera de las dos se rechaza** nombrando a la otra (`ProductModel.save()`); nunca se renombra ni fusiona por código: una persona decide. **Runbook:** `check_model_names` debe devolver 0 antes de migrar, después de migrar `0166` y después de cualquier ventana con el código anterior (si no: `--fill`, y ante colisiones decidir desde el panel).
  - «SIM» y «Región» después de «Color» en las plantillas de productos, de equipos y de ofertas de proveedor (lectura por cabecera; un archivo sin ellas carga igual). En la carga de productos sólo se leen si la empresa tiene un atributo con ese rol; si no, se descartan con un aviso del archivo. `_VariantCells` exporta por rol con el criterio por `kind` como respaldo. `_capacity_label` y `catalog_proposal` buscan `role='capacity'` antes que el nombre.
  - `resolve_variant_spec(cache=, strict=)`: devuelve el spec cuando una variante histórica del modelo (misma línea) lleva todas las opciones nombradas; la vista previa de productos usa `strict=True` para una fila que crearía una variante. Caché por pasada: modelo y paleta una vez por modelo.
  - `update_attribute` distingue `duplicate`/`name` de `role_taken`/`role`; `variant_incomplete` nombra lo que lleva el modelo y lo que falta con su rol.
  - Contrato público byte a byte (`PublicContractUnchangedTest` ampliado con SIM/región); API admin sin campos nuevos; historial intacto (`HistoryPreservedTest` ampliado); el catálogo no crea stock (conteos iguales en las pruebas).
- **Migración, evidencia en restauración aislada** (copia `db-20261112-005650` de las 00:56, contenedor `postgres:16` desechable en red interna, borrado después; sin datos personales en la salida): la copia está en `0163` con **31 modelos de 1 empresa** (la cifra «12 modelos» del ADR §4 es del respaldo del 2026-11-09; 19 modelos se crearon el 2026-11-10; además 2 atributos, 6 opciones y 3 productos enlazados a modelo), **0 colisiones**; compuerta antes de migrar: 0. `0164`→`0166` ida (3,5 s; «31 comprobados, 0 colisiones, 31 rellenadas») → vuelta a `0164` → ida (2,7 s); 0 índices inválidos; compuerta después: 0; `makemigrations --check` limpio. **Código anterior (A1, `a362a65`) sobre `0166`:** `check` limpio, INSERT/UPDATE/lectura OK. **Ventana replicada sobre la copia:** una fila creada por el código nuevo y renombrada por el anterior (clave desfasada) + dos filas del anterior que normalizan igual → compuerta `rc=2` listando las tres; `--fill` `rc=2` sin escribir nada; `find_model` por el nombre antiguo → `None`; crear un modelo con el nombre antiguo → `duplicate`/`name` nombrando la fila desfasada; tras renombrar una fila desde el servicio, `--fill` `rc=0` (2 filas rellenadas) y compuerta `rc=0`; filas de prueba borradas, la copia vuelve a 31. Cargas existentes sobre la copia: catálogo exportado y releído con cabeceras de R4.5 → 14 `update`, 0 errores, idéntico con las cabeceras nuevas; vista previa de ofertas con y sin columnas nuevas OK.
- **Archivos de R4.5:** `backend/store/fixtures/r45/` (productos, equipos y ofertas escritos por los exportadores de `a362a65` para una tienda sintética, sin SIM/Región, columnas en las posiciones de esa versión; sin datos reales). `R45WorkbooksTest` los lee con los importadores actuales: mismas acciones y enlaces de variante que la exportación nueva de la misma tienda.
- **Pruebas:** `test_catalog_roles_io` 57 nuevas (dos empresas, permisos, plantillas antiguas, duplicados por mayúsculas/acentos/espacios, atributo nombre vs rol, históricos fuera de paleta, variantes nuevas completas/incompletas/fuera, seguridad de inventario, hallazgos de la revisión); `test_model_palette` 36; backend completo (ver PR #271); Jest 3 460/3 460; tsc, ESLint (0 errores) y `next build` limpios; Playwright aislado (`blackdog_e2e_a1b`, :8633/:3073): `catalog-model-palette` 4/4, `catalog-editor` 4/4, `import-split` 2/2, `inventory-import-stale` 3/3, `product-destination` 3/3, `supplier-offer-reimport` 1/1.
- **Revisiones independientes adversarias (dos, lectores distintos):** 1.ª: 2 altos (la vista previa dejaba pasar una combinación nueva fuera de paleta si una variante histórica llevaba sus opciones; el pre-check moría antes de `0166`), 5 medios y 5 bajos, corregidos en `165bb65`. 2.ª (ventana del código anterior, claves vacías, colisiones tardías, Excel, migración, tenencia): 1 alto (clave **desfasada** tras un renombrado del código anterior, invisible a lectores y compuerta), 4 medios (lectura de filas sin clave sólo por mayúsculas; compuerta nunca 0 antes de migrar; propuesta de catálogo con otra clave; `--fill` sin bloqueos) y 7 bajos; corregidos en `3bbd799` con su prueba (`OldCodeWindowTest`).
- **Fuera, a propósito:** `create_variant_product` / `POST …/models/<pk>/variants/` (D-A1b-2 y D-A1b-3 pendientes), A2, B1, pantallas nuevas (A1b-2), stock, precios, checkout, reservas, pagos, cron, Caddy.
- **Riesgos y deuda:** ventana con código anterior sobre `0166` (filas con clave vacía hasta su siguiente guardado; `check_model_names` tras migrar debe decir 0); NFKD pliega también ligaduras y anchura completa (la migración se detiene y los nombra); un atributo de texto sin rol no tiene columna una vez que la empresa nombró su capacidad (la fila de exportación queda vacía, como hoy); la pantalla de mapeo muestra SIM/Región sin interfaz nueva.
- **Siguiente:** A1b-2 (frontend del modelo) cuando el propietario resuelva D-A1b-2/D-A1b-3; después A2-1 (alias por empresa).

## 2026-11-12 — A1 · Paleta por modelo (CATALOG-COMMERCIAL-01) — FUSIONADO en master `27e3503` (#269), sin desplegar

Inicio oficial de A1 por el propietario (2026-11-12). PR #269 `feat/catalog-model-palette`, head definitivo `36aba37` (master traído), CI 8/8, **fusionado en `27e3503`** con la autorización del propietario tras la auditoría y la validación funcional. Sólo código y pruebas; esta entrada es su documentación. Producción sigue en R4.5 `e0290c1`.

- **Estado inicial (verificado en código):** existían `ProductModel`, `VariantAttribute` (texto/color), `VariantOption`, la unicidad de variante en base (`variant_key` + UNIQUE parcial) y la galería por variante (#254). No existían el rol semántico, la paleta por modelo (cualquier opción de la empresa valía), los estados del ADR §8.3 ni el PATCH de atributo. Producción: 0 atributos y 0 opciones, así que la migración no convierte datos.
- **Qué añade:**
  - `VariantAttribute.role` (capacidad, color, SIM, región, otro; uno por rol y empresa salvo «otro»; `role_taken`).
  - `ModelOption`: la paleta de cada modelo como conjunto. `GET/PUT /api/admin/catalog/models/<id>/palette/` devuelve la matriz de configuraciones (tope 1 000, `truncated`) con los estados `variante_existente`, `combinacion_valida_sin_variante`, `fuera_de_paleta` e `incompleta`, y un resumen. `products.view` lee, `products.manage` escribe, con auditoría.
  - `set_variant` valida contra la paleta (`option_not_in_palette`, `variant_incomplete`, 400); sin paleta, igual que antes. Bloqueo producto → equipos → modelo y prueba de carrera (`DuplicateRaceTest`).
  - Historial intacto: quitar opciones no reescribe ni borra; la variante sigue vendible y se informa como fuera de paleta (`HistoryPreservedTest`).
  - Panel «Opciones de este modelo» (`ModelPalettePanel.tsx`): chips por rol, «Guardar paleta», tabla de configuraciones con estado y producto, filtro «sólo sin variante»; «Agregar/Editar variante» sólo ofrecen la paleta. Sin modelos duplicados por color.
  - Contrato público **sin cambios** (`PublicContractUnchangedTest`, campo por campo). Multiempresa: 404 a lo ajeno. Sin valores de Apple ni de la tienda en código.
  - Cargas existentes compatibles: sólo rechazan opciones fuera de paleta; la vista previa de productos avisa si una variante nueva no trae todos los roles. El catálogo nunca crea stock (prueba).
- **Migración `0165_catalog_model_palette`:** aditiva y reversible (ida → `0164` → ida, 0 índices inválidos); aplicar con `lock_timeout=5s`. Vuelta atrás: primero el código; el esquema sólo si hace falta (se pierden roles y paletas, nunca variantes).
- **Pruebas:** `test_model_palette` 34/34; vecinos 760/760; backend completo 10 047 (único fallo: el healthcheck por el disco del Mac, igual sobre master); Jest 3 460/3 460; tsc, ESLint y `next build` limpios; Playwright aislado: paleta 4/4 (1280 y 390 px), editor 4/4, imágenes por variante 1/1. Revisión independiente adversaria: 1 alto, 2 medios y 4 bajos, corregidos en `e205ee2`.
- **Auditoría independiente previa al merge:** APROBADO CON CONDICIONES, sin hallazgos bloqueantes. Los 10 puntos del propietario: IMPLEMENTADO. La fila A1 del ADR §13 queda **PARCIAL**: faltan las columnas por rol en importar/exportar y la normalización del nombre de modelo (van a A1b). Bajos: `update_attribute` atribuye al rol una colisión de nombre; N+1 en la vista previa de carga para variantes nuevas; una descripción parcial que sólo nombra una opción ya fuera de la paleta no encuentra las variantes históricas (A2 devolverá estado en vez de excepción). Migración `0165`: ida/vuelta/ida, bloqueos por debajo del segundo.
- **Validación funcional en navegador (1280 y 390 px) y API: 14/14 PASS** — roles y `role_taken`, orden capacidad→color→SIM→región→otro, paleta persistente, `option_not_in_palette` / `variant_incomplete` / `duplicate` con mensajes legibles, producto con historial sigue vendiéndose en la tienda y queda `fuera_de_paleta`, `409 variant_in_use`, imágenes por variante independientes y portada, público byte a byte igual, stock y movimientos idénticos tras todas las operaciones, 404 entre empresas, 403 sin `products.manage`, sin valores de marca. Observación baja de UX: varios botones previos de la página del modelo miden 30–42 px a 390 px (los chips sí 44). Trampa de QA: con dos empresas activas y sin `DEFAULT_STOREFRONT_COMPANY_SLUG`, la tienda pública en DEBUG no resuelve empresa.
- **Riesgos:** una paleta con SIM/región y la carga normal por archivo (sin columnas para esos roles) rechaza variantes nuevas en la vista previa hasta A1b; quitar opciones deja variantes «fuera de paleta» a propósito.
- **Siguientes etapas propuestas:** **A1b** (columnas SIM/Región en carga y exportaciones, capacidad por rol en el reconocedor, nombre de modelo normalizado único); **A2** (intérprete por paleta con alias de opciones por empresa, estados del ADR en vez de excepción, pruebas con `training-lines.json` en 19 y 23 configuraciones); **B1** (listas de WhatsApp: una línea por oferta, N colores → N configuraciones, colores compuestos primero, desconocidos como duda, importes sin clasificar; 14 líneas, R-4 por confirmar). Pendientes de decisión del propietario.
## 2026-11-12 — PAY-RECONCILE · `reconcile_payments` ACTIVO en el cron de producción (claves TEST)

Activado el 2026-11-12 a las 02:19 (Lima) con la autorización expresa del propietario, sobre producción R4.5 `e0290c1`, **sin desplegar código** y sin tocar credenciales, checkout, pagos, migraciones, Caddy, SSH ni firewall.

**Preflight (02:16–02:18, sólo lectura):** producción sana (0 reinicios, healthcheck 18/18, 0 errores y 0 5xx desde el despliegue de R4.5: 724 respuestas 200); el comando existe; `flock` 2.39.3 y `timeout` 9.7 disponibles; `EMAIL_BACKEND` no es el de consola; pasarela «Mi Cuenta Web» activa en entorno **TEST**; 0 intentos elegibles en la ventana de 3 min–2 h; los 2 intentos antiguos (pedidos cancelados, TEST, >30 días) están fuera de la ventana y además son «de otra tienda o entorno», así que ni el cron ni `--reference` los consultarían; el código de pagos desplegado es byte a byte el auditado (202/202 pruebas de idempotencia y concurrencia con webhooks); no existía ninguna tarea equivalente; crontab respaldado en `backups/crontab-before-reconcile-202611120217.txt` (md5 `0d41ec06`).

**Primera pasada supervisada (02:18:38–02:18:42):** bajo el mismo `flock` del cron, `rc=0`, sin salida (nada en la ventana), 0 consultas a la pasarela, estados de intentos, salidas de stock, auditorías y pedidos idénticos antes y después, 0 errores.

**Instalación (02:19:10):** se **añadieron** 9 líneas al final del crontab (diff: 9 añadidas, 0 quitadas; 48 → 57 líneas; md5 `2633020f`), sin reemplazar ni modificar las 9 tareas existentes:
- `2-59/5 * * * *`: `flock -n -E 75` sobre `/tmp/bds-reconcile-payments.lock`, `timeout -k 15 240` **dentro** del contenedor, latido `== reconcile_payments <fecha> rc=N` en `backups/reconcile_payments.log`;
- `7-59/15 * * * *`: aviso que lee ese registro y escribe `ATENCIÓN conciliación de pagos: …` en `backups/healthcheck.log` si no hay pasadas en 16 min, el último `rc` no es 0/75, la pasarela rechaza la consulta o no responde 3 veces seguidas.
- **Interruptor:** `touch backups/RECONCILE_PAYMENTS_OFF` (no corre ni avisa mientras exista). **Vuelta atrás:** quitar las 9 líneas o `crontab backups/crontab-before-reconcile-202611120217.txt`. Nada que deshacer en la base.

**Validación (02:22–02:38):**
- 02:22 primera pasada programada: `rc=0`.
- Exclusión: con el lock retenido por otro proceso, la pasada de 02:27 dejó `rc=75` y no corrió; el lock quedó libre después.
- Interruptor: con el archivo presente, la pasada de 02:32 no escribió nada; al quitarlo, la de 02:37 corrió con `rc=0`.
- Aviso: 0 líneas de ATENCIÓN. Pedidos, intentos, stock y auditorías sin cambios; 0 errores, **0 bloqueos mutuos**; healthcheck 18/18.

**Seguimiento 48–72 h (EN CURSO, no cumplido todavía):** `tail backups/reconcile_payments.log` (latidos cada 5 min con `rc=0`, `rc=75` ocasional es normal), `grep conciliaci backups/healthcheck.log` (debe estar vacío), y `payments_pending_readonly.py`. Evidencia a las 6 h (08:17 Lima): 70 latidos, 69 `rc=0` y 1 `rc=75` (el provocado en la validación), 0 avisos, 0 errores, healthcheck 18/18.

**Pendiente para pasar a claves de PRODUCCIÓN:** 48–72 h de latido limpio en TEST; conocer la respuesta real de `Order/Get` a una referencia sin pago (hoy no hay intentos en la ventana para verlo); decidir quién lee `healthcheck.log` (`MAILTO` sigue comentado); aceptar que los 2 intentos TEST antiguos quedan abiertos.

## 2026-11-12 — R4.5 — DESPLEGADO — `e0290c1` en producción (estado vigente)

Producción actualizada de R4.4 `fc72201d24077a20408d1e854dc73988b7991b7f` a **`e0290c156bdcae40843cf79dc35086f45f4333f0`** el 2026-11-12, con el GO escrito del propietario para ese SHA exacto. Incluye #264, #254, #255, #256, #257, #261 (F1), #262 (B0) y #265, más la documentación #258, #259 y #263. **No incluye** #162, #249, #266 ni #267 (documentación de cierre, fusionada después sin volver a desplegar).

**Antes de desplegar (preflight, 00:55–01:06 Lima):**
- Producción en `fc72201`, sana, healthcheck 18/18, 0 errores en 24 h, disco 38 %, cron (`0d41ec06`) y Caddyfile local (`9f0aab33`) sin cambios, `FISCAL_ENABLED=0`.
- Sólo lectura: 8 pedidos, todos cancelados, **F1 no bloquea ninguno**; 2 intentos de pago antiguos pendientes, ajenos a las credenciales actuales de la pasarela (entorno TEST), que el cron nunca consultaría; plan de migraciones vacío.
- **Respaldo nuevo** `20261112-005650` (base sha256 `612e4b8e…`, evidencias `2cb6e60d…`), copiado al Mac con SHA-256 verificado.
- **Restauración aislada en el servidor: PASS** (135 tablas, `0163`, 8 pedidos, 3 cargas, 0 ofertas). Sobre esa copia, con el entorno real de compose: `0164` ida (6,3 s) → vuelta (8,3 s) → ida (9,1 s), 0 índices inválidos; imagen nueva con plan vacío y `check` limpio; **imagen R4.4 sobre `0164`: funciona** (`check`, plan vacío, lecturas); `migrate store 0163` con la imagen R4.4 es un no-op silencioso (confirmado); la vuelta atrás real con la imagen nueva funciona.
- Imágenes compiladas en el servidor (amd64) desde `e0290c1`: `release-e0290c1`, backend `efe368deb5f4`, frontend `019f75df2b46`; procedencia comprobada (`0164`, `order_shortfall.py`, bloqueos acotados, textos nuevos del frontend). Vuelta atrás etiquetada `rollback-fc72201` (backend `3ba843b0a5c3`, frontend `d442090c9782`).

**Migración `0164` en producción:** 01:06:29–01:06:36 (6,3 s), con `lock_timeout=5s` y `statement_timeout=30s`, con R4.4 todavía en servicio y sano después. 7 columnas nuevas e índice `bulk_job_content_fp_idx`; 0 índices inválidos.

**Despliegue:** `up -d --no-deps --no-build backend frontend` a las 01:07:44; ambos sanos a las **01:08:06**. Sin cambios en PostgreSQL, `.env.production`, cron, volúmenes, SSH ni firewall.

**Caddy (#257), aplicado a las 01:15:22 sin reiniciar el contenedor:** fusión a tres vías (sha256 `c29a87ff…`), sólo 2 líneas respecto al respaldo `Caddyfile.before-r45-20261112-005800`; Cloudflare conservado.
- **Trampa encontrada:** el Caddyfile está montado como archivo de sólo lectura; `git checkout` creó otro inodo y el contenedor seguía viendo el antiguo, así que la primera recarga (01:09) reaplicó la configuración R4.4. Se resolvió recargando desde una copia dentro del contenedor (`/tmp/Caddyfile.r45`). Un reinicio futuro del contenedor toma el archivo del host, ya correcto. Regla para el runbook: comparar `md5sum` dentro y fuera del contenedor antes de recargar.
- Sondas anónimas: 8 MiB fotos de unidad → 401 (pasa Caddy), 10 MiB → 413, 10 MiB lista de proveedor → 401, 2 MiB ruta general → 413, 10 MiB imágenes de portada → 413, 8 MiB imágenes de producto → 401.

**Comprobación posterior:**
- El código en ejecución coincide con `e0290c1`: `0164` aplicada, plan vacío, `check` limpio.
- Tienda, modelo, producto, carrito, checkout, acceso, panel, categorías, productos y catálogo responden 200; la API de administración responde 401 sin sesión; la ruta de notificación de pagos responde 405 a GET.
- **Humo R4.5 PASS** (transacción READ ONLY, correo bloqueado): 20 rutas, marcadores de esquema, F1 (0 pedidos pagados con faltante; 8 cancelados con retención `not_paid`), bloqueos acotados, re-comprobación de finanzas, costos ocultos a quien no tiene `costs.view`, recuentos de tablas sin cambios.
- Cabeceras de seguridad sin cambios. iPhone 13 Pro Max PASS a 1280 y 390 px; 11 fichas públicas sin marcas ni errores; imágenes PNG con transparencia (RGBA).
- Primeros 9 minutos: 256 respuestas 200, 17 301, 34 401, 2 404, 1 405, 1 413 (sonda), **0 5xx, 0 bloqueos mutuos**.

**Vigilancia a los 30 minutos (01:37 Lima):**
- Backend y frontend sanos, 0 reinicios. Healthcheck 18/18, 0 avisos.
- Desde el despliegue: 345 respuestas 200, 17 301, 34 401 de visitantes sin sesión, 2 404, 1 405 y 1 413 (sondas), **0 409, 0 5xx**.
- 0 errores en backend y frontend; **0 bloqueos mutuos** (contador de PostgreSQL en 0). Caddy: 0 5xx, sólo los 2 avisos habituales de la recarga (HTTP/2 y HTTP/3 en el puerto 80).
- Recuentos de pedidos, líneas, movimientos, pagos, notificaciones, ofertas y cargas sin cambios. Cron sin cambios y ejecutándose (healthcheck, respaldo, notificaciones).
- Carga 0,85, 2,5 GB de RAM libres, disco al 41 % (imágenes nuevas).
- **Seguimiento de 24 h (sólo lectura):** `backups/healthcheck.log` (cada 15 min), `logs backend` filtrando `ERROR|deadlock| 409 `, y `payments_pending_readonly.py`. Criterios de vuelta atrás en el preflight.

**Vuelta atrás, preparada y no ejecutada:**
1. Si hay que quitar el esquema: `migrate store 0163` **con la imagen `release-e0290c1`** (con la R4.4 no hace nada), y comprobar `django_migrations`.
2. Código: `rollback-fc72201` como `latest` y `up -d --no-deps --no-build backend frontend`. R4.4 funciona sobre `0164`.
3. Caddy: recargar desde `backups/Caddyfile.before-r45-20261112-005800` copiado dentro del contenedor y restaurar el archivo del host.

**Pendiente del propietario:** `reconcile_payments` en el cron (recomendación: activarlo ahora que R4.5 está desplegada, con claves TEST, antes de pasar a producción); seguimiento móvil del 409; borrado de volúmenes Docker locales; la regla temporal del firewall; A1.

## 2026-11-11 — R4.5 · Integración controlada en master — FUSIONADO (desplegado el 2026-11-12, ver arriba)

Integración secuencial autorizada por el propietario: un PR cada vez, con master traído (0 commits detrás), CI verde sobre ese head exacto, diff y escaneo de secretos revisados, y CI de master comprobada después de cada merge.

| # | PR | Head fusionado | Merge en master |
|---|---|---|---|
| 1 | #264 estabilidad de pruebas | `569149f` | `ea60dd2` |
| 2 | #254 imágenes por variante | `5942f9d` | `7ec40bb` |
| 3 | #255 cargas masivas seguras | `d6a8f9e` | `91cb6a8` |
| 4 | #256 «Nuevo pago fijo» | `4d9ec50` | `f7333ce` |
| 5 | #257 tramos de subida | `d1506a1` | `2d10449` |
| 6 | #261 F1 entregas con faltante | `44bf993` | `85064a7` |
| 7 | #262 B0 reimportaciones seguras (`0164`) | `564aa49` | `7d645a8` |
| 8 | #258 → #259 → #263 documentación | — | `7c03307`, `eae7ea8`, `fa9e6d3` |
| 9 | #265 bloqueo mutuo abastecimiento ↔ pago (2026-11-12) | `93ecf08` | `e0290c1` |
| 10 | documentación de este cierre | — | el merge de este PR |

- **Decisiones del propietario aplicadas:** F1 bloquea el despacho también sin pago confirmado (`not_paid`). #255 impide cambiar códigos por una coincidencia sólo de nombre.
- **CI:** GitHub dejó en cola, más de 2 h, el job resumen «Django tests on PostgreSQL» en `91cb6a8` y en #256, con los 6 fragmentos en verde. Se canceló y se relanzó, y quedó verde. No fue un fallo del código.
- **F1 en producción (sólo lectura, sin datos personales):** 8 pedidos, todos cancelados. **Ninguno quedaría bloqueado.**
- **App móvil:** compatible, pero con un mensaje genérico ante el 409. Seguimiento propuesto en la app, que no bloquea.
- **B0 / `0164`:** preflight local sobre el respaldo del 2026-11-09 (PostgreSQL 16): todo PASS.
  - **Trampa de la vuelta atrás:** `migrate store 0163` con la imagen anterior no hace nada y sale con 0. Se ejecuta con la imagen R4.5, antes de cambiar el código.
- **Bloqueo mutuo abastecimiento ↔ pago — FUSIONADO (#265, `e0290c1`, 2026-11-12):** `supply_services._locked_line` bloqueaba también la fila del producto por el `select_related`, y el pago web la necesitaba al confirmar (comprobación diferida de la FK). Ahora cada `select_for_update` que hace un join bloquea sólo su fila (`of=('self',)`): abastecimiento, pagos, finanzas, cobros por cobrar, recuentos, importación de ofertas, WhatsApp y códigos de unidad. Una guarda de código impide volver a introducirlo.
  - Reproducido sobre `fa9e6d3` sin el arreglo: 8 fallos, 11 bloqueos mutuos detectados en las carreras forzadas. Con el arreglo: 16/16 en tres corridas seguidas, y suite completa de 10.013 pruebas.
  - Revisión independiente en dos rondas: la primera encontró una carrera nueva en finanzas (terminar una regla mientras se anula a mano un vencimiento) que el propio PR introducía; corregida con una prueba que falla sin el arreglo. Segunda y tercera ronda: APROBADO. El cambio fusionado es idéntico al auditado (mismo `patch-id`).
- **Seguimiento móvil preparado:** `handoff-mobile-f1-409.md` con los 10 códigos del endpoint de despacho y sus mensajes exactos. La app no cambia hasta coordinarlo con su rama. Hallazgo aparte: retroceder un paso en la app siempre falla, porque nunca envía el motivo (400 `reason_required`).
- **Prueba E2E `catalog-editor`:** desactualizada desde R4.4; PR #266 (sólo pruebas) la acota al `textbox` y añade la comprobación de la barra de formato. 4/4 en QA.
- **`reconcile_payments`:** auditado sin defectos que impidan el cron. Runbook cada 5 min con `flock` preparado, **NO APLICADO**. En producción quedan 2 intentos pendientes de más de 30 días, de pedidos cancelados y en el entorno de pruebas de la pasarela; el cron no los tocaría.
- **Caddy (#257):** la fusión a tres vías con la configuración local de producción (Cloudflare) cambia 2 líneas y pasa `caddy validate` 2.11.7. **NO APLICADO.**
- **No incluidos:** #162 y #249, en borrador; #266, pendiente de merge. A1 no empieza.
- **Candidato R4.5 definitivo:** master tras #265 y esta documentación. Código idéntico a `e0290c1`. Preflight, runbook, plan de Caddy, runbook de `reconcile_payments` (NO APLICADO) e inventario de volúmenes Docker (sin borrar nada) en la carpeta de preflight del 2026-11-11.

## 2026-11-11 — ADR comercial aprobado (#260) · F1 entregas con faltante (#261) · B0 reimportaciones seguras (#262) — FUSIONADO en R4.5 (ver arriba), sin desplegar

- **ADR CATALOG-COMMERCIAL-01** (`docs/adr-catalog-commercial.md`): aprobado por el propietario y fusionado en master `1fa2ecb` (#260, sólo documentación). Las decisiones 1–8 son vinculantes para las etapas A1–E. **A1 no empieza** hasta revisar la integración de #254 y #255.
- **#261 F1 · Un pedido con faltante de stock o sin pagar no se entrega** (`fix/delivery-shortfall-guard`, sin migración).
  - **Problema** (reproducido sobre `1fa2ecb`): un pago web sin stock dejaba el pedido pagado y con faltante, sin aviso al personal, y ese pedido se podía marcar «Listo para retiro», «Enviado» o «Entregado».
  - Ahora un único punto de control, con el pedido bloqueado, rechaza esos estados con 409 `stock_shortfall` o `not_paid`.
  - Envía un aviso interno por pedido a quien puede actuar en su sucursal y deja auditoría con empresa.
  - **Es una protección de la entrega, no la prevención de la sobreventa antes del cobro**, que sigue siendo D-B, no autorizada. Checkout, pagos, apartados y stock sin cambios.
- **#262 B0 · Reimportaciones seguras de listas de proveedor** (`fix/supplier-offer-reimport`, migración aditiva `0164`):
  - fecha del mensaje obligatoria;
  - huella de contenido independiente del Excel generado;
  - una declaración por proveedor y variante: la repetición no escribe;
  - lo vendido no vuelve a la venta;
  - la vigencia no se renueva por repetir;
  - reactivar ofertas vencidas o reutilizar las mismas filas con otra fecha exige confirmación auditada.
  - **Además corrige una fuga ya presente en master:** la vista previa devolvía el costo del proveedor (`offer_state`) a usuarios sin `costs.view`.
- **QA** (integración local de #261 + #262 sobre `1fa2ecb`, base aislada):
  - E2E 43/43 en 8 specs (`delivery-shortfall`, `supplier-offer-reimport`, `fulfillment-safety`, `order-return`, `device-commerce`, `import-split`, `inventory-receive-list` e `inventory-import-stale`; esta última se repitió sola por el límite de inicios de sesión);
  - suites completas registradas en cada PR;
  - revisión independiente de cada PR: sin hallazgos críticos; los altos y medios están corregidos.
- **B0, segunda re-revisión (`d9ce1d0`):** una verificación independiente encontró que la confirmación comparaba sólo con la última declaración. Tres atajos devolvían unidades vendidas a la venta. Ahora una fila pide confirmación + nota si repite la cantidad de **cualquier** declaración anterior del mismo proveedor y variante y volvería a poner en venta unidades vendidas desde entonces. Re-verificado: corregido. Efecto conocido: una reposición real que repite una cantidad usada antes pide confirmación (nunca se rechaza).
- **#264 · Estabilidad de pruebas** (fusionado en `ea60dd2`; `test/stabilise-flaky-tests`, sólo pruebas y configuración de Jest, sin cambios de lógica):
  - `H412bRefreshRevocationTest`: la prueba suponía que el token de acceso y el de refresco tienen el mismo `iat`. Reproducido en 25 de 4.800 corridas; con el arreglo, 0 de 4.800. Una prueba nueva fija el reloj en el borde del segundo.
  - Jest: tiempos medidos con reloj de pared en una máquina con intercambio de memoria. `maxWorkers: '50%'` (que también resuelve `internal-access`) y plazos o medidas robustas en 3 suites (`receiving-list-stage`, `rich-description`, `inventory-count-screen`). No se suavizó ninguna aserción ni presupuesto.
  - Con la máquina muy cargada por otros procesos aún pueden fallar otras suites por tiempo; queda indicado en el PR.
- **Bloqueo mutuo real en master (no lo causa F1):** `FailureDuringPaymentTest` falla a veces porque `supply_services._locked_line` bloquea también la fila del producto (`select_related` sin `of=`), y el pago web la necesita al confirmar. Ciclo producto ↔ oferta, reproducido de forma forzada en master y en F1.
  - En producción es raro: requiere «No se pudo abastecer» (o confirmar/recibir la línea) sobre la misma oferta en el mismo instante que un pago web.
  - Lo normal es que falle la acción del personal (500, sin cambios, se reintenta). Si pierde el pago, el cobro ya está capturado y el pedido queda `pending_payment` hasta que la pasarela reenvíe la notificación o corra `reconcile_payments`, que aún no está en el cron de producción.
  - **Arreglo fusionado en #265 `e0290c1`** (ver R4.5). #249 no lo cubre.
- **Limpieza del catálogo:** propuesta registro por registro, preparada con una copia aislada del respaldo y entregada al propietario fuera del repositorio. No se cambió ningún dato.
- **Sobreventa de productos por cantidad:** investigación registrada en el ADR §11. Las opciones que tocan el cobro o las reservas siguen bloqueadas por D-B.

## 2026-11-10 — Imágenes por variante, cargas masivas más seguras, pagos fijos desde el panel y tramos de subida — FUSIONADO en R4.5 (ver arriba), sin desplegar

Auditoría funcional sobre master `fc72201` (el mismo código que producción R4.4). Son cuatro PR independientes y sin migraciones: #254 imágenes, #255 cargas, #256 pagos fijos y #257 tramos de subida. Ninguno está fusionado ni desplegado.

| Rama | Qué cambia |
|---|---|
| #254 `feat/catalog-variant-images` | En «Modelos y variantes», cada variante tiene su galería. Reutiliza `ProductImage` y `admin/products/<id>/images/`, con vista previa antes de subir, imagen principal y «Usar como portada del modelo». `create_model`/`update_model` hacen `claim`/`release` de la portada: ya no se acepta la imagen de otra empresa ni una inexistente. La ficha del modelo abre en la imagen principal. |
| #255 `fix/bulk-import-safety` | La carga normal de productos rechaza una fila reconocida sólo por su nombre que trae códigos nuevos; antes los añadía a ese producto. Los rechazos por catálogo o galería cambiados responden 409 `preview_stale`. «Continuar en Recibir mercadería» exige además `products.view`. Añade una plantilla de relación para las imágenes en lote y su prueba E2E. |
| #256 `feat/finance-rule-create` | «Nuevo pago fijo» en Finanzas: el endpoint `POST rules/` ya existía, pero sin pantalla (FIN-B2). El formulario se bloquea ante una respuesta incierta, sus textos coinciden con la ventana de 35 días y las reglas anuales y trimestrales muestran sus meses. |
| #257 `fix/unit-photo-upload-limit` | Las fotos de unidad y las listas de precios de proveedor entran en sus tramos de tamaño; antes, por encima de 1 MB respondían 413. **Toca `deploy/Caddyfile`:** al desplegar, hay que aplicarlo sobre el Caddyfile local de producción y recargar Caddy. |

- **Ya funcionaba y no se rehízo:**
  - las cargas de productos, stock y equipos por Excel;
  - las imágenes en lote por código, nunca por nombre;
  - la vista previa con caducidad de 1 h y aplicación única;
  - la lista de WhatsApp y la recepción;
  - los recordatorios (`run_finance_schedule`);
  - registrar, revertir y pausar pagos.
- **QA** (integración local de las cuatro ramas, base aislada):
  - backend 9.884/9.885: el fallo es `H412bRefreshRevocationTest`, de tiempo, y pasa 3/3 solo;
  - Jest 3.427/3.429: `receiving-list-stage` falla sólo en paralelo y pasa 37/37 solo;
  - `tsc` limpio, `next build` OK y sin migraciones pendientes;
  - E2E 34/34: imágenes por variante, imágenes en lote, finanzas (14), descripción, cinco de importación y `media`.
- **Revisión independiente** de las cuatro ramas: sin hallazgos críticos ni altos; los medios y bajos están corregidos.
- **Pendiente o por decidir:**
  - generar vencimientos con más de 35 días de anticipación: hoy un aviso anual de 60 días llega tarde;
  - abrir el detalle de una carga desde el historial;
  - una lista de recepciones;
  - las filas de productos seriados en la carga de stock, que hoy detienen el archivo (INV-EXPORT-LEGACY-SHAPE);
  - el aviso React #418 (hidratación) del entorno local, que también sale en master y no en producción.

## 2026-11-09 — R4.4 — DESPLEGADO — `fc72201` en producción (sustituida por R4.5 `e0290c1` el 2026-11-12; revisión visual del panel por el propietario PENDIENTE)

Producción actualizada de R4.3 `ac6cb6e9ef2719b486a8ee9cb90897365130711d` a **`fc72201d24077a20408d1e854dc73988b7991b7f`** el 2026-11-09, con el GO escrito del propietario para ese SHA exacto.
- Contenedores backend y frontend recreados a las 18:56 (Lima) y sanos.
- Incluye #250 (CATALOG-RICH-DESC-01) y la documentación #248 y #253.
- Sin migraciones (esquema `0163`) y sin dependencias nuevas.
- **No incluye** #249.
- **Acceso:** la regla temporal del firewall para `179.6.165.234/32` sigue abierta. **Pendiente: decisión del propietario.**

**Antes de desplegar:**
- Producción en `ac6cb6e`, sana, healthcheck 18/18 y sin errores en las 2 horas previas.
- Caddyfile local (`9f0aab33`), `.env.production` y cron sin cambios. `FISCAL_ENABLED=0`.
- **Descripciones de producción** (sólo lectura):
  - 12 modelos (7 con descripción, 6 con marcas) y 10 productos (10 con descripción, 3 con marcas);
  - 0 descripciones de más de 20.000 caracteres y 0 con etiquetas HTML; la más larga, 1.215;
  - las 17 se analizan sin marcas sobrantes ni listas accidentales, como máximo 0,7 ms.
- **Respaldo** `20261109-185030`, en `backups/release-fc72201-20261109/` y copiado al Mac con SHA-256 verificado.
- **Restauración aislada: PASS.** 135 tablas, 2.158 filas, 134 secuencias, 0 restricciones o índices inválidos, `0163` y 17 archivos.
- El código candidato sobre la copia restaurada: plan de migraciones vacío, `check` limpio y humo PASS.

**Despliegue:**
- Imágenes de vuelta atrás etiquetadas `rollback-ac6cb6e` (backend `d03a4568fdef`, frontend `8e269bc3205a`).
- Compilación en el servidor desde `fc72201`: `release-fc72201`, backend `3ba843b0a5c3`, frontend `d442090c9782`.
- La procedencia coincide: los 4 archivos del backend y el editor y «Leer más» dentro del frontend.
- Sólo se recrearon backend y frontend. Sin cambios: PostgreSQL, Caddy, `.env.production`, el cron y los volúmenes.

**Comprobación posterior:**
- El código en ejecución coincide con `fc72201`. Plan de migraciones vacío.
- Tienda, modelo, catálogo, carrito, checkout, acceso y panel responden 200. Sin sesión, la API de administración responde 401.
- Cabeceras de seguridad sin cambios. Healthcheck 18/18.
- **Humo R4.4 PASS en producción** (transacción READ ONLY, correo bloqueado): 16 rutas en 200, límite de 20.000 y `description` sigue siendo una cadena.
- **SEO:** `description` y `og:description` sin marcas.
- **iPhone 13 Pro Max** (`/modelo/iphone-13-pro-max`): antes se veían `**` y ` - ` literales; ahora PASS a 1280 y 390 px, con 15 elementos de lista, 0 marcas, un solo h1 y 0 px de desborde.
- «Leer más» abre y cierra la descripción larga.
- Las 7 fichas de producto con descripción se ven sin marcas; las descripciones antiguas siguen como párrafos.
- **No verificado en producción:** el panel de «Modelos y variantes» (editor, vista previa, miniatura y dirección plegada). El agente no tiene sesión de administración. Está cubierto por el E2E y Jest de QA; **falta una revisión visual del propietario, sin guardar cambios.**

**Vigilancia a los 30 minutos (19:24 Lima):**
- Backend y frontend sanos, 0 reinicios. Healthcheck 18/18.
- Desde el despliegue: 281 respuestas 200, 12 redirecciones 301, 26 respuestas 401 de visitantes sin sesión y 0 respuestas 5xx.
- 0 errores en los logs del backend y del frontend.
- Caddy: 2 avisos de respuestas canceladas por el cliente, el mismo ruido de fondo (106 en los 7 días previos).
- Carga 0,22, 2,5 GB de RAM libres y disco al 38 %.

**Vuelta atrás, preparada y no ejecutada:**
1. `git checkout --detach ac6cb6e`;
2. etiquetar `rollback-ac6cb6e` como `latest` para backend y frontend;
3. `up -d --no-deps --no-build backend frontend`.

No hay migraciones que revertir. Las descripciones guardadas mientras tanto siguen siendo texto válido para R4.3, que volvería a mostrar las marcas.

**Riesgo pendiente:** la aplicación móvil (API v1) recibe el Markdown tal cual; antes de publicarla, el propietario debe decidir cómo mostrarlo.

## 2026-11-09 — CATALOG-RICH-DESC-01 · Descripciones con formato — FUSIONADO en master `f3cf39c` (#250) — desplegado después en R4.4 (ver arriba)

- **Integración:** #250 fusionado con autorización del propietario, fijado al commit revisado `ea9127d`.
    - Antes de fusionar: `MERGEABLE`/`CLEAN`, master `d14c997` como ancestro y CI del PR 8/8.
    - El árbol de `f3cf39c` es idéntico al de `ea9127d` (`cd23cb2`).
- **Verificación sobre el master nuevo:**
    - CI de master verde al primer intento: «Backend PostgreSQL Validation» (run 42716810509) y «Frontend UX/UI Validation» (run 42716810760).
    - Jest enfocado: 143/143 (editor, pegado, vista previa, renderizado público, ficha, tarjeta, «Completar producto» y página de modelo).
    - Seguridad y rendimiento del analizador:
        - 4 pruebas de seguridad;
        - 10 entradas hostiles de 20.000 caracteres, la peor en 18 ms (límite: 200 ms).
    - Backend enfocado: 115 OK (descripciones, comercio de equipos, cargas Excel y `V1PublicContractTest`).
    - Navegador: el E2E `rich-description.spec.ts` pasa sobre la compilación de producción de este árbol.
    - **SEO:** `description` y `og:description` sin marcas («Apple iPhone 13 Pro Max. El iPhone 13 Pro Max combina…»).
    - **Descripción antigua** (texto con saltos): 2 párrafos con su salto de línea, igual que antes; metadatos «Equipo revisado. Garantía de 6 meses. Incluye cargador.».
    - **Contratos de API:** `/api/catalog/models/<slug>/` y `/api/v1/storefront/<empresa>/products/<slug>/` siguen entregando `description` como cadena, con el Markdown sin transformar.
- **Riesgo pendiente — presentación en la aplicación móvil.**
    - La API v1 entrega el Markdown tal cual: una app que pinte el texto plano mostrará `**`, `##` y `-`, como ya pasaba con lo pegado desde ChatGPT.
    - No hay app que consuma v1 en producción verificada en este repositorio, así que no bloquea.
    - Antes de publicar una app hay que elegir una de dos opciones, como decisión del propietario: renderizar el mismo subconjunto en la app, o añadir a v1 un campo derivado `description_text` sin quitar `description`.

### 2026-11-07 — CATALOG-RICH-DESC-01 · Descripciones con formato — EN PR (historial: fusionado después en `f3cf39c`)

- **Causa raíz.**
    - Ficha pública: `ModelDetail` y `ProductDetail` pintaban la descripción en un `<p>`, que juntaba los saltos de línea.
    - Panel: el campo era un `textarea`, y el detalle la mostraba con `whitespace-pre-line`.
    - Nada interpretaba el formato, así que el Markdown de ChatGPT se veía literal.
    - Además, el servidor cortaba en silencio la descripción de un modelo a 5000 caracteres.
- **Solución:** la decisión DEC-CATALOG-RICH-DESC-01.
    - Markdown en el mismo campo, renderizado por una gramática cerrada a elementos de React.
    - Editor con barra, vista previa y pegado inteligente.
    - Límite de 20000 caracteres con rechazo explícito.
    - Sin migraciones y sin dependencias nuevas.
- **Pruebas:**
    - backend `test_rich_description` (11, incluida la carga Excel);
    - Jest `rich-description` (47, con 10 entradas hostiles de 20.000 caracteres en menos de 200 ms) y `catalog-rich-description-ui` (9);
    - E2E `rich-description.spec.ts`, con capturas antes y después a 1280 y 390 px, y contenido malicioso sin ejecución;
    - suites completas: backend 9.849 OK y Jest 3.384/3.384.
- **Auditoría independiente:** sin inyección posible.
    - Corregido antes del PR: un título con muchos espacios congelaba el analizador (ALTO).
    - Corregido también: énfasis cuadrático, `***negrita y cursiva***`, el pegado (números, `~~~`, `---`, enlaces) y el deshacer.
    - Además: la vista previa de «Completar producto» y el mismo límite en la carga Excel.

## 2026-11-06 — R4.3 — DESPLEGADO — `ac6cb6e` en producción (sustituida por R4.4 `fc72201` el 2026-11-09; aceptación funcional del propietario PENDIENTE)

Producción actualizada de R4.2 `1894551a7ffdd31d0413ce59d2da3bbc34e3383d` a **`ac6cb6e9ef2719b486a8ee9cb90897365130711d`** el 2026-11-06, con el GO escrito del propietario para ese SHA exacto.
- Contenedores backend y frontend recreados a las 15:36 (Lima) y sanos.
- Incluye #245, #246 y #247.
- **No incluye** #248 ni #249.
- **Ejecución:** la hizo Codex, con la identidad SSH existente de `deploy`. La verificación posterior y el cierre los hizo Claude Code.
- **Acceso:** se abrió una regla temporal en el firewall de Lightsail para `179.6.165.234/32`. **Pendiente: que el propietario la retire.**

**Antes de desplegar:**
- La modificación local de `deploy/Caddyfile` (IP real del cliente detrás de Cloudflare, del 2026-10-08) y su respaldo sin seguimiento se revisaron en sólo lectura. Se conservaron intactos: el delta `1894551..ac6cb6e` no toca el Caddyfile ni `docker-compose.prod.yml`.
- **Respaldo** `20261106T202559Z`: volcado externo hecho antes de migrar.
  - PostgreSQL 16.15, 135 tablas, sobre `0162`.
  - Los archivos tienen la misma huella que el respaldo de R4.2.
  - Copia en el Mac y en `backups/release-ac6cb6e-20261106/`, con SHA-256 verificado en los dos lados.
- **Restauración aislada: PASS.** 135 tablas y 2.073 filas con hash, 134 secuencias, 0 restricciones o índices inválidos y 15 archivos.
- **Ensayo de `0163`** sobre la copia: aplicada, revertida y reaplicada, sin cambiar ninguna tabla de negocio. R4.2 carga sobre el esquema migrado.
- **Recuentos abiertos:** 1 borrador. Su creador no es uno de los 3 miembros activos, y los 3 pueden aprobarlo.
- **Permisos:** 0 roles con `inventory.counts.approve_own`.
- **Imágenes:** backend y frontend AMD64 compiladas fuera del servidor desde `ac6cb6e`; los 643 archivos Python coinciden con el commit. Se transfirieron y se verificaron por ID.

**Despliegue:**
- `0163` se aplicó con `lock_timeout=5000` y `statement_timeout=30000`. La huella de datos es idéntica antes y después.
- Sólo se recrearon backend (`release-ac6cb6e`, `d03a4568fdef`) y frontend (`release-ac6cb6e`, `8e269bc3205a`).
- Sin cambios: PostgreSQL, Caddy y sus contenedores, `.env.production`, el cron y los volúmenes.

**Comprobación posterior:**
- El código en ejecución coincide con `ac6cb6e`.
- 13 páginas y rutas de la API responden 200. Sin sesión, las rutas de administración responden 401.
- `frame-ancestors 'none'` y `X-Frame-Options: DENY` sin cambios.
- Healthcheck 18/18. 0 errores en los logs desde el despliegue. Las tareas del cron siguen corriendo.
- **Humo R4.3 PASS en producción** (transacción READ ONLY, correo bloqueado):
  - 15 rutas de inventario y tienda responden 200;
  - migración `0163`;
  - 0 roles y 0 usuarios con «Aprobar recuentos propios»;
  - el creador del borrador abierto cuenta como participante, y otro aprobador lo ve como aprobable sin excepción;
  - 403 para permisos insuficientes;
  - conteos y hashes sin cambio durante el humo.
- `FISCAL_ENABLED=0`. Pagos sin cambios: ni proveedor, ni webhooks, ni reservas.

**Vuelta atrás, preparada y no ejecutada:**
1. `git checkout --detach 1894551`;
2. etiquetar `release-1894551` como `latest`;
3. `up -d --no-deps --no-build backend frontend`.

La base se conserva: `0163` es compatible con R4.2 y su reversa no hace nada.

**Al operar:** quien cuenta un recuento no lo aprueba. Lo aprueba otra persona con «Aprobar recuentos». Ningún rol tiene «Aprobar recuentos propios»: se da a propósito desde Roles.

## 2026-11-06 — R4.3 candidato — #245 + #246 + #247 FUSIONADOS en master `ac6cb6e` — QA READY FOR PRODUCTION APPROVAL (desplegado después: ver arriba)

Producción sigue en R4.2 `1894551` (entrada siguiente). Antes de integrar se confirmó que R4.2 estaba desplegada y sana: 162 peticiones y 0 errores a los 32 min.

**Integración** (autorización del propietario, en orden, con la cabeza fijada y el CI completo de master en verde tras cada merge):

| PR | Contenido | Merge commit |
|---|---|---|
| #245 | DEC-INV-07: aserciones por resultado en la carrera proveedor/pago (sólo prueba) | `2e866f3050ce9dcd52957c287a3f46ac99c6fda6` |
| #246 | DEC-INV-05: 403 para permisos insuficientes de costo y precio | `16279aa122b7d77b3653d92e3e9a4f44b37d19f3` |
| #247 | DEC-INV-06: quien cuenta no aprueba; permiso explícito «Aprobar recuentos propios»; migración de datos `0163` | `ac6cb6e9ef2719b486a8ee9cb90897365130711d` |

**Comprobación de producción para #247, sólo lectura:**
- 3 miembros activos, los 3 pueden aprobar recuentos.
- 1 borrador de 23 días con 0 líneas.
- 0 roles con `inventory.counts.approve_own`.

El propietario la dio por satisfactoria. No se tocaron los recuentos ni se concedió `approve_own`.

**Migración `0163`:**
- **Ensayo:** se aplicó sobre una copia del respaldo de producción `20261106-094920`, con el código `ac6cb6e`.
  - Roles sin cambio (huella `b74fdbbb…`) y 0 con el permiso.
  - El código de R4.2 sobre ese esquema pasa `check` limpio, con el plan vacío. La vuelta atrás es sólo de código.
  - La copia se borró.
- **Base nueva de QA:** 110 roles, 0 con el permiso.

**QA sobre `ac6cb6e`** (base aislada `blackdog_e2e_qa08`):
- CI de master verde al primer intento: 2 workflows, 6 fragmentos y el build.
- Backend: 9.839 pruebas OK. Jest 3.328/3.328; `tsc` y ESLint sin errores.
- Sin migraciones pendientes.
- Navegador: 18 archivos E2E, 109/109.
  - `inventory-import-ux-04` falló una vez en el `beforeAll`. Causa: un 429 del límite de 5 inicios de sesión por minuto, tras los 5 del archivo anterior. Repetido solo, sin cambiar tiempos de espera: 4/4.
- Recorrido de usuario: 11/11, con 403 en SEC-01 y SEC-07.
- Informe v4 y manual v4, con capturas sólo de este SHA: `~/Desktop/BlackDogStore-QA-Inventario-2026-11-05/v4-master-ac6cb6e/`.

**Pendiente:**
- **Borrador #249**, propuesta para el orden de bloqueos del POS. Sin fusionar: necesita la aprobación del propietario.
- **Cron de producción sin `reconcile_payments`.** Es un hueco operativo. Izipay está en TEST, así que no hay dinero real en juego. Añadirlo necesita autorización aparte.

**Veredicto de `ac6cb6e`: READY FOR PRODUCTION APPROVAL.** El despliegue exige un GO del propietario para este SHA exacto. Al desplegarlo:
- `0163` se aplica con `lock_timeout` y `statement_timeout`; en producción no cambia nada, porque hay `Membership`;
- antes, repetir en sólo lectura la consulta de `docs/dec-inv-06-count-segregation.md`.

## 2026-11-06 — R4.2 — DESPLEGADO — `1894551` en producción (sustituida por R4.3 el mismo día)

Producción actualizada de R4.1 `75a8f2df65a75526769ebd7832ffb92f18cb6e08` a **`1894551a7ffdd31d0413ce59d2da3bbc34e3383d`** el 2026-11-06, con el GO escrito del propietario para ese SHA exacto.
- Contenedores recreados a las 10:01:47 y sanos a las 10:02:03 (hora de Lima).
- Incluye #232–#244: recepción y precio por seminuevo, recuentos, importaciones, centro de operaciones, SEC-IMPORT-01 y las decisiones A–D.
- **No incluye** #245, #246, #247 ni #248 (comprobado: sus cabezas no son ancestros de `1894551`).

**Comprobación inicial, sólo lectura:**
- SHA, Caddyfile local (md5 `9f0aab33…`), contenedores sanos y healthcheck sin avisos.
- 54 GB libres; cron con una línea de finanzas y 0 errores.
- `FISCAL_ENABLED=0` y migración `0162`.
- Ventana de datos: 1 empresa, 2 sucursales, 1 recuento en borrador, 3 vistas previas de más de 1 h (se rechazarán por vencidas), 0 pedidos pendientes, 0 equipos reservados.

**Respaldo:** `20261106-094920` en `backups/release-1894551-20261106/`, con SHA-256 y una copia externa coincidente.
- Restauración aislada PostgreSQL 16.15: PASS.
- 135 tablas, 2.073 filas con hash, 134 secuencias, 0 restricciones o índices inválidos.
- Sobre esa copia, con el código nuevo: plan de migraciones vacío, `check` limpio y humo R4.2 PASS.

**Imágenes:**
- `release-1894551`: backend `5d5693f0d43d`, frontend `7b698cd7da83`. La procedencia de 5 archivos de R4.2 coincide con el commit.
- Vuelta atrás: `rollback-75a8f2d` (backend `502ca1d5ed36`, frontend `f0541f198ff8`).

**Despliegue:**
- Sin migraciones: el plan estaba vacío antes y después.
- Sólo se recrearon backend y frontend; PostgreSQL, Caddy, el cron, las variables y los volúmenes quedaron intactos.

**Comprobación posterior:**
- 11 páginas y rutas de la API responden 200.
- `frame-ancestors 'none'` y `X-Frame-Options: DENY` sin cambios.
- 0 errores en los logs desde el despliegue.
- Humo R4.2 PASS en producción (transacción READ ONLY, correo bloqueado): 15 rutas de inventario y tienda responden 200.
  - Los recuentos llevan `version`.
  - Una importación leída sin `costs.view` no muestra costos.
  - TTL de 3600 s.
  - Conteos y hashes idénticos al respaldo.
- Roles idénticos a la comprobación inicial (huella `63fdb51b…`).
- El aislamiento entre empresas y sucursales no se pudo ejercitar en producción, porque hay una sola empresa y no se crean usuarios de prueba. Está cubierto por el QA del mismo SHA (SEC-05 y SEC-06).

**Vuelta atrás, preparada y no ejecutada:**
1. `git checkout --detach 75a8f2d`;
2. etiquetar `rollback-75a8f2d` como `latest`;
3. `up -d --no-deps backend frontend`.

No hay migraciones que revertir.

**Al operar:**
- Un recuento enviado a revisión queda cerrado hasta que quien aprueba lo devuelve a edición con un motivo.
- Una vista previa de importación vence a la hora o si el stock cambió: hay que volver a subir el archivo.
- Un costo enviado por quien no tiene «Ver costos» se rechaza.

## 2026-11-06 — QA del master final `1894551` — READY FOR PRODUCTION APPROVAL (desplegado después como R4.2)

**QA sobre el SHA final** (sin reutilizar la evidencia del árbol local `f283119`; base aislada `blackdog_e2e_qa07`):
- Backend: 9.791 pruebas OK.
- Jest 3.315/3.315; `tsc` y ESLint sin errores. El build pasó en el CI de `cbd8293`, que tiene el mismo código.
- Sin migraciones pendientes.
- Navegador: 17 archivos E2E, 104/104. `inventory-first` se repitió por la carga de la máquina y pasó 8/8.
- Recorrido de usuario: 11/11.
- Informe v3 y manual v3: `~/Desktop/BlackDogStore-QA-Inventario-2026-11-05/v3-master-1894551/`.

**Decisiones nuevas del propietario:**
- **DEC-INV-07** · `test_supplier_snapshot_race`: es un error de la prueba, **no una violación de integridad**.
  - La carga de la lista y el pago se ordenan por el bloqueo de la oferta. Si gana la carga, la línea queda «por confirmar», como está previsto.
  - Reproducción determinista; la verificación adversarial no lo refutó.
  - PR #245, sólo de prueba. Fusionado después en `2e866f3`.
  - Hallazgo nuevo, BAJO y por confirmar: el POS bloquea el estante antes que la oferta (`pos_services.py:901` y `:1590`). Podría haber un interbloqueo con un pago web, sin corrupción de datos.
- **DEC-INV-05** · 403 para permisos insuficientes en 12 puertas de administración, con el mismo `code`; 401 y v1 sin cambios.
  - PR #246, revisión APROBADA. Fusionado después en `16279aa`.
  - Propuesta aparte para POS v1: de 400 a 404 (`docs/dec-inv-05-http-403.md`).
- **DEC-INV-06** · quien realiza un recuento no lo aprueba: 403 `count_self_approval`.
  - Permiso explícito «Aprobar recuentos propios», con motivo y auditoría.
  - Migración de datos `0163`.
  - PR #247, revisión APROBADA en la ronda 3. Fusionado después en `ac6cb6e`.
  - **Antes de desplegarlo, revisar en producción (sólo lectura) los recuentos abiertos:** su creador pasará a contar como participante.

**Veredicto de `1894551`: READY FOR PRODUCTION APPROVAL.** No hay CRÍTICOS ni ALTOS abiertos.
- El despliegue exige un GO del propietario para el SHA exacto.
- Si antes se fusionan #245, #246 o #247, hay que repetir el QA sobre el SHA nuevo.

## 2026-11-06 — INVENTORY HARDENING (decisiones A–D del propietario) — FUSIONADO en master `cbd8293` (desplegado en R4.2)

**Estado.**
- Producción: R4.1 `75a8f2d`, sin cambios.
- Con autorización del propietario se fusionaron, en orden y con el CI de master en verde tras cada uno: #243 `8ad6af9`, #239 `5a0b538`, #240 `752725e`, #241 `9ffa9a7` y #242 `cbd8293`.
- Cada uno tenía revisión independiente APROBADA.

| PR | Decisión | Qué hace | Migraciones |
|---|---|---|---|
| #241 | A · vistas previas | Toda carga rechaza al aplicar una vista previa vencida (`IMPORT_PREVIEW_TTL_SECONDS`, 3600 por defecto → 409 `preview_expired`) o desfasada: stock distinto del que mostró, o producto guardado después (→ 409 `preview_stale`). Lo comprueba bajo bloqueos, sin escribir nada. | No |
| #240 | B · recuentos | En revisión no se escribe ninguna línea (409 `count_in_review`). «Volver a edición» es una acción explícita: exige `inventory.counts.approve` y un motivo, y queda auditada. La aprobación exige `version` y compara con lo sellado al enviar. La auditoría va dentro de la transacción. | No (usa `metadata`) |
| #242 | C · costos | Cualquier costo no vacío de quien no tiene `costs.view` → `costs_forbidden`, sin escribir. Cubre recepción, registro de equipos, cargas de equipos, stock y productos, recepción de proveedor, ofertas, Excel semanal y lista pegada. Incluye #241. | No |
| #239 | D · transferencias | «Buscar producto» y «Sólo con cantidad» conservan las cantidades. Carga el catálogo completo de productos por cantidad. | No |
| #243 | CI | La prueba de 205 filas baja de 39 s a 3 s, sin subir el límite. | No |

**QA previo a la fusión** (candidato integrado en local, árbol `f283119`; no es evidencia del SHA final):
- Backend: 9.791 pruebas.
- Jest: 3.315/3.315.
- E2E: 104/104 en 17 archivos.
- Recorrido con capturas: 11/11.
- Veredicto: **READY FOR PRODUCTION APPROVAL una vez fusionados** los PR, con el CI de master en verde y la repetición sobre el SHA final.
- El QA sobre el SHA final de master se registra en la entrada siguiente, cuando termine.
- Informe v2 y manual v2: `~/Desktop/BlackDogStore-QA-Inventario-2026-11-05/v2-candidato/`.

**Al desplegar:**
- Las vistas previas anteriores al despliegue se rechazan una vez.
- Una pestaña con la pantalla vieja recibe 400 al aprobar un recuento.
- La vuelta atrás es sólo de código.

**Pendiente:**
- PR #245 (DEC-INV-07): `test_supplier_snapshot_race` era un error de la prueba, no una violación de integridad. Si la carga gana el bloqueo, el pago deja la línea «por confirmar», como está previsto. Corrige sólo la prueba. Abierto.
- PR #246 (DEC-INV-05): 403 para permisos insuficientes en las puertas de administración, con el mismo `code`. Revisión APROBADA y abierto. Hasta fusionarlo, master responde 400 en esas puertas.
- DEC-INV-06 (separar quién cuenta de quién aprueba): en análisis e implementación, en PR aparte.
- B1, la autoaprobación de recuentos: se resuelve con DEC-INV-06;
- pruebas intermitentes QA-01 (hidratación en `next dev`) y QA-06 (`C22BAdversarialTest`);
- **QA-05, MEDIO por confirmar:** `test_supplier_snapshot_race` falla de forma intermitente desde antes de estos PR (1 de 33 corridas solas, más bajo carga).
  - Lo que comprueba es una regla de negocio: una carga de ofertas que corre junto a un pago no debe dejar la línea pagada sin su compromiso con la oferta.
  - Puede ser una carrera real entre ofertas y pagos. Necesita su propia investigación; toca pagos, que este encargo no permitía modificar.

## 2026-11-05 — INVENTORY OPERATIONS REVAMP — FUSIONADO (#232–#235, #236, #237) en master (desplegado en R4.2)

**Estado de producción.** Sigue en R4.1 `75a8f2d` (entrada siguiente); no hubo despliegue. Master pasó de `75a8f2d` a `98d820de73499f6c17655a41a5871f143afcbc94` con cuatro fusiones secuenciales, cada una con su CI 8/8:

| PR | Fase | Merge commit | Qué resuelve |
|---|---|---|---|
| #232 | INV-RECEIVE-FLOW-04 | `5e47817` | Un solo camino para recibir una lista de WhatsApp («Carga masiva» la entrega a «Recibir mercadería»); precio de cada seminuevo en su fila y «mismo precio a los elegidos» |
| #233 | INV-COUNT-UX-04 | `32a5bab` | «Abrir recuento» lleva a la pantalla de conteo; sucursal explícita; productos con stock listados; un pendiente nunca se ajusta |
| #234 | INV-IMPORT-UX-04 | `d01fe19` | Estados claros: «Vista previa · aún no se ha importado nada»; «Subir el archivo corregido»; el historial no aplica una vista previa |
| #235 | INV-OPS-UX-04 | `98d820d` | Centro de operaciones con ocho tareas en orden y el motivo de cada permiso que falta |

Ninguno de los cuatro tiene migraciones. SUNAT sin cambios.

**QA funcional con navegador real** sobre el mismo árbol de código que `98d820d` (árbol git `c2c0bbc`, verificable con `git rev-parse 98d820d^{tree}`):
- Entorno local aislado, con datos ficticios.
- Pruebas: 89/90 en los E2E de inventario (el fallo es un aviso de hidratación de `next dev`; la repetición dio 10/10) y 11/11 en el recorrido con capturas.
- Seis roles probados.
- Informe y manual fuera del repositorio: `~/Desktop/BlackDogStore-QA-Inventario-2026-11-05/` (`INFORME_AUDITORIA_FUNCIONAL_INVENTARIO.pdf/.md`, `MANUAL_OPERATIVO_INVENTARIO_BLACK_DOG_STORE.pdf/.md`, `INDICE_EVIDENCIAS.md`).

**Veredicto de la auditoría: NOT READY FOR PRODUCTION.**
- **A1 (ALTO).** El detalle, la previsualización y el CSV de errores de una importación muestran costos a quien no tiene `costs.view`.
  - Ya existía en R4.1.
  - **Corregido después de la auditoría:** PR #236 (SEC-IMPORT-01). Revisión independiente APROBADA en la segunda ronda (`0d1aa02`) y fusionado el 2026-11-05 con autorización del propietario (`bbeeff6`, CI 7/7).
- **MEDIO abiertos:**
  - I-M2: la API aplica una vista previa de stock de cualquier antigüedad.
  - C-M1: un recuento en revisión se puede cambiar sin auditoría.
  - U-M1: se guarda un costo de quien no ve costos (decisión del propietario).
  - UX-01: el borrador de transferencia lista todos los productos, sin buscador.
- I-M1 (lectura de trabajos de stock de otra sucursal) también quedó corregido en #236.

**Otros:**
- PR #237: arreglo sólo de prueba del escenario 7 de `inventory-receive-list.spec.ts` (carrera con la salida de sesión). Fusionado (`c55cfee`).
- ECOM-BRANCH-STOCK-01: diseño D-A aprobado por el propietario y sin implementar; D-B no autorizado (`docs/adr-ecom-branch-stock.md`).

**Pendiente:**
- `RECUENTO DE EQUIPOS POR IMEI — PENDIENTE` (necesita un ADR).
- El propietario aprobó corregir I-M2 (vistas previas vencidas o incompatibles), C-M1 (recuento bloqueado en revisión), U-M1 (costos rechazados sin permiso) y UX-01 (búsqueda en transferencias). Se corrigen en PR aparte, sin fusionar hasta su aprobación.
- El próximo despliegue necesita un GO nuevo para un SHA exacto.

## 2026-11-04 — R4.1 — DESPLEGADO — `75a8f2d` (histórico: sustituido por R4.2 `1894551` y R4.3 `ac6cb6e` el 2026-11-06)

Producción actualizada desde `17ed87f049d33855b5fba29275cc2536e3ebcf8b` (R4) a **`75a8f2df65a75526769ebd7832ffb92f18cb6e08`** el 2026-11-04 (~12:40 Lima) con GO explícito del propietario (SHA exacto y alcance). Incluye #226 DOC-PREVIEW-03, #227 SALES-EMAIL-03, #228 INV-RECEIVE-PRICE-03, #229 INV-TEXT-03 y #230 DOC-DESIGN-03. Las entradas de esos cinco PR más abajo describen cada cambio; su estado productivo es éste.

- **Esquema**: `0161_document_copy_capability` (sólo datos) y `0162_company_document_design` (crea `CompanyDocumentDesign`, vacía) aplicadas con `lock_timeout`/`statement_timeout`; después, sin migraciones pendientes. `0161` concedió `sales.documents.send_copy` a **1 rol, «Administrador» (1 miembro activo)**; ningún otro rol cambió.
- **Datos que condicionan la venta**: 0 seminuevos disponibles en ambas sucursales; 0 con precio nulo, cero o negativo; 0 seminuevos no serializados: la regla de precio positivo no retiró nada de la venta.
- **Verificado en el despliegue**: comprobación inicial de sólo lectura (SHA, contenedores, esquema, roles, seminuevos, cron, Caddyfile, SUNAT); respaldo nuevo `20261104-122806` con SHA-256 y copia externa coincidentes; restauración aislada PASS (134 tablas, 2.088 filas con hash, 133 secuencias, 0 restricciones o índices inválidos) con ensayo de las migraciones, del código R4 sobre el esquema nuevo y del humo posdespliegue; imágenes del SHA exacto con procedencia comprobada; sólo backend y frontend recreados (sanos en 17 s; PostgreSQL y Caddy intactos); `healthcheck` sin ATENCIÓN; 11 páginas 200 y cabeceras de seguridad sin cambio; humo posdespliegue en transacción PostgreSQL READ ONLY con correo bloqueado: PASS; 0 errores en logs desde el despliegue.
- **Sin cambios**: cron (incluido `run_finance_schedule`), `Caddyfile` local (md5 igual), variables, volúmenes, certificados. **SUNAT desactivado** (`FISCAL_ENABLED=0`); ningún comprobante, correo de prueba ni pago real.
- **Evidencia**: `/srv/blackdogstore/backups/release-75a8f2d-20261104/` (respaldo, SHA256SUMS, crontab previo, plan y salida de `migrate`, imágenes, `build.log`) y copia externa fuera del servidor (`deployment.json`, verificación de la restauración, salidas de cada paso).
- **Vuelta atrás preparada (no ejecutada)**: sólo código — `git checkout --detach 17ed87f…`, `blackdog-*:rollback-17ed87f` como `latest`, recrear sólo backend y frontend. **No** revertir `0161`/`0162` (el código R4 funciona con ese esquema: ensayado); el permiso de `0161` permanece (reversa sin efecto, a propósito). Nunca restaurar el respaldo encima de operaciones nuevas sin plan de reconciliación y GO aparte.
- **Pendiente**:
  - **Aceptación funcional del propietario** con sesión real: recepción con lista pegada de WhatsApp, precio propio de un seminuevo en web y caja, copia a otro correo con un destinatario legítimo, diseño de documentos y vista previa en Safari, caja. **No realizada aún.**
  - **Deuda P3**: impresión del ticket de caja en Safari (descarga el PDF en vez de abrir el diálogo; arreglarlo exige una decisión de seguridad sobre `frame-ancestors`); impresión ESC/POS en impresora física sin verificar; iPhone/iPad reales sin verificar; escenario 7 de `inventory-receive-list.spec.ts` depende del orden de los escenarios; la prueba de 205 filas corre a ~58 s de un límite de 60 s; el reenvío al cliente guarda la dirección completa en su auditoría; la tabla de la ficha del pedido se desborda a 390 px; casos menores del lector de listas.
  - **Decisiones del propietario**: límites de la copia por correo (5/min, 30/h) y si queda sólo para administradores; seminuevos no serializados vendidos por cantidad; cambiar precios con `products.manage` sin `inventory.adjust`; precio de equipos dados de baja; nombre de la sucursal de despacho visible a otras sucursales; aprobación de la marca V4; mensaje de agradecimiento de Black Dog Store (lo escribe el propietario en la pantalla); correo en el ticket de 80 mm; lectura de «Funda iPhone 15 x 25».
  - **BLOQUEADO POR DECISIÓN**: si enviar el comprobante electrónico a un tercero cuenta como otorgamiento (legal); aplicar el diseño a boletas y facturas y congelarlo al emitir (propietario y contador). Hoy inalcanzables: SUNAT en beta y desactivado.

## 2026-11-02 — INV-TEXT-03 (R4.1) — FUSIONADO (#229) — desplegado en R4.1 (2026-11-04)

- **Causas raíz.** (1) `costOf` leía `costo|precio` como costo: un «Precio: 2500» del proveedor entraba como costo. (2) «Cable x5» sobre una línea de 1 terminaba en 6: una fila de accesorio se sumaba sola a la línea existente. (3) Muchos formatos de WhatsApp no se reconocían (`S/ 4,250.00`, `x2`, `sem`, `bat 89%`, varios equipos por línea, `9/10` como RAM) y ensuciaban el modelo.
- **Reglas.** Sólo la etiqueta decide: «costo / costo de compra / precio de compra / Cto» es candidato a costo; «precio de venta / público / final / cliente / PVP» es candidato a precio de venta. Todo lo demás (un «Precio» suelto, dos importes sin etiqueta, «N x importe», un importe suelto con palabra de venta o cantidad > 1, dólares) es **ambiguo** y lo decide una persona; ni el único importe sin etiqueta se escribe solo como costo. Nunca se deriva un precio del costo. Una cantidad leída del texto se confirma; la de un accesorio ya presente exige «Sumar» o «Reemplazar», y la decisión sólo vale en el contexto en que se tomó.
- **Identificadores.** IMEI (con o sin espacios, puntos o guiones; agrupaciones reales 15 / 2-6-6-1 / 3-3-3-3-3 / 8-7) y series se recortan antes de leer importes, cantidades o contactos; cualquier serie de números que forme un IMEI válido (Luhn) nunca se ofrece como importe ni se muestra completa. Teléfonos, RUC/DNI, pedidos, descuentos y fechas se quitan antes de leer.
- **Flujo.** Pegar → Analizar → Revisar → Asociar → Preparar → Confirmar, con «Siguiente error» (Alt+N), dudas en ámbar que se confirman, «Deshacer» y texto enmascarado tras analizar. Todo en el navegador: al catálogo sólo viajan modelo, capacidad, color, tipo y línea. Convive con INV-RECEIVE-PRICE-03 («Datos del equipo» / «Información comercial»).
- **Pruebas.** Jest 3193 (fixtures sintéticos con IMEI ficticios `35999900…`, prueba de propiedad 5 IMEI × 6 agrupaciones × 5 posiciones); E2E con Django real 11a–11d y las de precio de seminuevos y destino comercial (escritorio, 390 px y WebKit). Más de 50 mutaciones muertas. Cinco rondas de revisión independiente (P1: 5+1=6 por «Sumar las dos» y «2 x 650» leído al revés; P2: importe suelto como costo, IMEI troceado en importes, IMEI falso con números sueltos, entre otros), todas corregidas con prueba; la quinta APROBADA.
- **Pendiente.** Escenario 7 de `inventory-receive-list.spec.ts` (cambio de usuario en la misma pestaña) falla en la secuencia completa también en master: depende del orden de los escenarios, no de esta rama. P3 de seguimiento: orden del enmascarado con un número de 13 dígitos pegado a un IMEI, IMEI en grupos 9-6, «caja abierta», conversión de dólares.
- **Para confirmar con el propietario.** «Funda iPhone 15 x 25» se lee como modelo «Funda iPhone 15» y cantidad 25 con una duda que confirmar.
## 2026-11-02 — DOC-DESIGN-03 (R4.1) — FUSIONADO (#230) — desplegado en R4.1 (2026-11-04)

- **Hecho.** Diseño de los documentos internos por empresa en `/admin/settings/documents`: tamaño del logo (pequeño/mediano/grande), qué datos de contacto ya guardados se imprimen (teléfono; correo en los A4; correo en el ticket de 80 mm y la impresión térmica, interruptor aparte y apagado; dirección; web), línea de pie (≤ 200), mensaje final (≤ 120, vacío por defecto para toda empresa, nunca sembrado) y ocultar «P. lista»/«Dscto.» cuando ninguna línea tiene descuento. Vista previa del borrador antes de guardar (nunca se guarda; sigue marcada «MUESTRA · NO FISCAL») y confirmación con la lista de cambios. Modelo `CompanyDocumentDesign`, migración `0162` aditiva sin datos; `company.manage` para escribir; auditoría con antes y después.
- **Dónde se aplica.** Nota de venta A4, ticket de 80 mm y su copia por correo, constancia de pedido e impresión térmica ESC/POS. «Sin validez tributaria» y «No es una serie fiscal» no son opcionales. **Boletas y facturas no leen el diseño**: una prueba exige operadores de dibujo idénticos con cualquier diseño; las representaciones fiscales reales no cambian.
- **Diseño visual.** Identidad V3 (monocroma); V4 no se aplica (pendiente de aprobación interna). Sin fila de diseño cada papel dice lo mismo que antes; sólo cambia la tipografía (ticket con mínimo 6,5 pt, nombres en negrita y TOTAL de 12 pt; A4 con serie/IMEI a 8 pt y totales alineados). Marca «MUESTRA» más sobria: diagonal tenue (alfa 0,13) y franja blanca enmarcada en tinta plena.
- **Pruebas.** Backend 9634 (66 del diseño) y goldens (A4 y fiscales idénticos; los dos de ticket sólo cambian de alto); Jest 2847; E2E Chromium 1280/390 y WebKit 1280 (borrador en el visor). 31 mutaciones muertas. Dos revisiones independientes: la primera pidió cambios (P2 correo en el rollo por defecto, P2 cupo de la vista previa), corregidos con prueba; la segunda APROBADA.
- **BLOQUEADO POR DECISIÓN.** Aplicar el diseño a boletas y facturas y congelarlo al emitir (propietario y contador).
- **Decisiones del propietario.** Congelar o no el diseño por nota interna (hoy una reimpresión usa el vigente); aprobar V4; el mensaje de Black Dog Store («¡Gracias por confiar en Black Dog Store! Tecnología con actitud. Somos Manada.») lo escribe el propietario en la pantalla si lo aprueba; encender o no el correo en el rollo.
- **No verificado.** Impresión ESC/POS en impresora física.

## 2026-10-31 — INV-RECEIVE-PRICE-03 (R4.1) — FUSIONADO (#228) — desplegado en R4.1 (2026-11-04)

- **Hallazgos.** (1) `/admin/inventory/used` habilitaba la edición con `inventory.adjust` y enviaba siempre `sale_price`: quien no tenía `products.manage` recibía 403 y no podía guardar ni la batería. (2) Cuatro textos decían que un seminuevo sin precio se vende «al precio del producto»: nunca cae al `Product.price`. (3) **Bug real**: un seminuevo con precio 0,00 se mostraba en la tienda en línea a S/ 0,00 y podía apartarse y pagarse (la caja ya lo rechazaba). (4) «Registrar equipos» (`POST /units/`) aceptaba un precio de quien no tiene `products.manage` (anterior a esta rama).
- **Arreglo.** Toda escritura del precio de un equipo pasa por `clean_sale_price` (mayor que cero, hasta 2 decimales, sin floats ni redondeos; la importación tolera el ruido binario de Excel en celdas numéricas) y toda lectura (caja, página del modelo, carrito, checkout, apartados) por `has_usable_price`. Sin `products.manage` el precio es de sólo lectura y se explica por qué; sólo se envían los campos cambiados; `POST /units/` con precio y sin permiso responde 403 sin escribir nada.
- **Recepción.** Los seminuevos muestran «Datos del equipo» e «Información comercial»; sin permiso de precio: «Pendiente de precio de venta: este equipo no podrá ofrecerse en línea ni venderse en caja hasta configurarlo.». Al confirmar, cada línea trae un seguimiento (conteos y códigos, sin importes) de lo que falta para ofrecerla, con enlaces; nada se publica solo. Filtro «Precio de venta» (`?priced=yes|no`) en seminuevos.
- **Pruebas.** Backend 37 del módulo + 583 relacionadas; Jest 2802; E2E escritorio y 390 px; 24 mutaciones muertas (una equivalente). Dos revisiones independientes: la primera pidió cambios (P1 precio por `POST /units/`, P2 ruido de Excel), corregidos con prueba; la segunda APROBADA. Sin migraciones.
- **Antes de desplegar.** Contar en producción (sólo lectura) los seminuevos disponibles con `sale_price` ≤ 0: dejarán de ofrecerse.
- **Decisiones del propietario.** (1) Variante seminueva no serializada: hoy se vende por cantidad al `Product.price`; ¿prohibirla o permitirla? (2) ¿`products.manage` sin `inventory.adjust` puede cambiar el precio? Hoy no. (3) ¿Bloquear el precio de equipos dados de baja como el de los vendidos? (4) El seguimiento muestra el nombre de la sucursal de despacho a quien sólo ve otras sucursales.

## 2026-10-31 — SALES-EMAIL-03 (R4.1) — FUSIONADO (#227) — desplegado en R4.1 (2026-11-04)

- **Hecho.** Desde la ficha del pedido se envía una copia de un documento de la venta (constancia de pedido, nota de venta interna NV- o comprobante electrónico) a OTRO correo, sin tocar los datos del cliente: se elige el documento, se escribe la dirección dos veces, se revisa (destinatario exacto, documento, adjunto, aviso de datos personales) y se confirma. `GET/POST /api/admin/orders/{pk}/document-copy/`.
- **Autoridad.** Capacidad nueva `sales.documents.send_copy` además de `sales.orders.manage` y de la capacidad del PDF de cada documento (`sales.notes.manage`, `sales.fiscal.view`). La tienen el preset Administrador, admin/superadmin legacy y —migración de datos `0161_document_copy_capability`— los roles con `company.manage`; nunca Ventas, Inventario ni Técnico. Otra empresa u otra sucursal: 404.
- **Seguridad.** Una sola dirección simple (sin nombre, lista, comillas, saltos de línea, palabras codificadas `=?`, `localhost` ni caracteres fuera de ASCII; además `sanitize_address` debe devolverla igual). Cupo por usuario 5/min y 30/h. Auditoría con la dirección enmascarada y una huella HMAC; la dirección completa nunca va al registro del servidor (los errores del correo se anotan sin traza). Si el PDF falla no se envía nada; un fallo del servidor de correo responde 502 y nunca se informa «enviado».
- **Nombres veraces.** La constancia dice «Constancia de pedido N.º X» y «No es un comprobante electrónico» (no reutiliza el correo del comprador); la nota interna nunca se llama boleta ni factura; el comprobante sólo se ofrece si es de producción, aceptado por SUNAT, sin baja en curso ni nota de crédito total (hoy todos son beta: la opción explica por qué no está disponible).
- **Pruebas.** Backend 99 del módulo y del correo + 736 de capacidades/RBAC; Jest 2796; E2E con Django real y correo de consola (escritorio y 390 px: un `To:` por copia, sin Cc/Bcc). 41 mutaciones muertas. Dos revisiones independientes: la primera pidió cambios (P1 dirección en la traza del registro, P2 palabras codificadas y texto de la constancia), corregidos con prueba; la segunda APROBADA.
- **BLOQUEADO POR DECISIÓN.** Si enviar el comprobante electrónico a un correo que no es del comprador cuenta como otorgamiento (`record_grant`): propietario/legal. **Decisiones del propietario**: límites 5/min y 30/h; si la copia queda sólo para administradores. **Deuda aparte**: el reenvío al cliente existente guarda la dirección completa en su auditoría; la tabla de productos de la ficha del pedido se desborda a 390 px.

## 2026-10-31 — DOC-PREVIEW-03 (R4.1) — FUSIONADO (#226) — desplegado en R4.1 (2026-11-04)

- **Causa raíz (reproducida en WebKit real).** El PDF de muestra se mostraba en un `<iframe>` con una URL `blob:`. Un documento `blob:` hereda la CSP de la página que lo crea (`frame-ancestors 'none'`, `next.config.ts`) y WebKit la aplica al blob dentro del iframe: «Refused to load blob:… frame-ancestors». La pantalla decía «Vista previa lista» sobre un recuadro vacío. Chromium no aplica esa herencia, por eso el E2E anterior (sólo Chromium) no lo vio.
- **Arreglo.** Visor `<object type="application/pdf">` (WebKit, Chromium y Firefox lo dibujan con la misma CSP); detección de visor en el navegador (`pdf-inline-support.ts`: `navigator.pdfViewerEnabled`, iPhone/iPad incluidos los iPad que se presentan como Mac); sin visor, una tarjeta explica por qué y quedan «Abrir PDF» y «Descargar PDF»; «Vista previa lista» sólo con el visor en pantalla; el blob mostrado nunca se revoca y los anteriores se revocan a los 10 s. CSP, backend, permisos y renderizadores sin cambios.
- **Pruebas.** Jest 2794/2794 (28 del visor) con 10 mutaciones muertas; E2E con Django real: WebKit 1280 (A4 y ticket de 80 mm medidos por la forma de la hoja), WebKit perfil iPhone 13 a 390 px (tarjeta), Chromium con visor a 1280/390 y sin visor; los siete documentos también en WebKit. Revisión independiente: APROBADA, sin P0/P1/P2 en el PR.
- **Pendiente fuera de este PR (P2).** La impresión del ticket de caja en Safari (`app/lib/print-pdf.ts`, iframe oculto con blob) choca con la misma CSP: el navegador cae a «descargado» y nunca abre el diálogo de impresión (falla de forma honesta, no dice «impreso»). Arreglo propuesto como PR aparte (abrir el blob en una ventana nueva, o `frame-ancestors 'self'` con decisión de seguridad).
- **No verificado.** Safari.app real, iPhone/iPad físicos (el perfil iPhone es WebKit de escritorio con su UA).

## 2026-10-31 — R4 — DESPLEGADO — `17ed87f` (histórico: sustituido por R4.1 `75a8f2d` el 2026-11-04)

Producción actualizada desde `d52e9b8794151c2abca1061ee7b3c483886e8440` a **`17ed87f049d33855b5fba29275cc2536e3ebcf8b`** con GO explícito del propietario. Incluye INV-COM-01A/B/C, FIN-REMIND-01, SALES-UX-02 y DOC-UX-02 (parte 1). Fuera: TRADE-IN-01B/C, SUNAT producción, pagos mixtos.

- **Esquema**: `0160_finance_reminders` aplicada (sólo crea `FinanceReminderPolicy` y `ObligationReminderSnooze`).
- **Cron de finanzas**: activo (`run_finance_schedule`, 15 min, `flock`). Hoy la empresa tiene 0 reglas y 0 obligaciones por pagar: no hay avisos que enviar hasta que se registren.
- **Datos que condicionan la caja**: 0 seminuevos disponibles sin precio propio; ningún equipo queda bloqueado por la regla de INV-COM-01C.
- **Evidencia**: `/srv/blackdogstore/backups/release-17ed87f-20261031/` (respaldo, SHA256SUMS, crontab antes y después, conteos, `deployment.json`, verificación de la restauración) y copia externa fuera del servidor.
- **Vuelta atrás** (sólo código): quitar primero la línea `run_finance_schedule` del crontab; después `blackdog-backend:rollback-d52e9b8` y `blackdog-frontend:rollback-d52e9b8`; no revertir la `0160`.
- **Pendiente**: aceptación funcional del propietario con sesión real (pantalla de finanzas, caja en cinco pasos, vista previa de documentos); prueba con impresora ESC/POS física.

## 2026-10-31 — DOC-UX-02 — IMPLEMENTADO (parte 1) — histórico: fusionado (#224) y desplegado en R4 (2026-10-31)

- **Hecho.** Robustez de la impresión (escapado, caracteres, filas del ticket, cantidades), refactor sin cambio de salida (nueve documentos dorados; comparados contra el código anterior: idénticos salvo la cantidad) y vista previa marcada de los siete documentos con su pantalla. Dos revisiones independientes del backend: sin P0/P1; P2/P3 corregidos con prueba.
- **Pruebas.** Backend 361 en los módulos de documentos y 12 mutaciones muertas; frontend 2615 (24 nuevas de la pantalla y 2 de menú); E2E Chromium a 1280/768/390 (siete documentos, sin acceso, menú). El E2E ignora el aviso de hidratación del layout raíz de `next dev`, ajeno a esta pantalla y registrado como problema aparte.
- **Pendiente (necesita decisiones del propietario / contador).** Opciones de diseño por empresa (modelo `CompanyDocumentDesign`: tamaño de logo, línea de encabezado, pie, bloque de garantía, ocultar columnas en cero); franja «DOCUMENTO INTERNO» en la nota (revierte SALES-NOTE-DESIGN-01); política de IMEI/serie por papel; congelar o no el diseño en fiscales; qué datos no fiscales caben en boleta/factura (toca el XML: contador); 58 mm; liquidación comercial de parte de pago (depende de TRADE-IN).
- **No verificado.** Impresión física ESC/POS (`cp858` frente a impresoras reales), el PDF dentro del iframe en un navegador con visor, WebKit.

## 2026-10-31 — TRADE-IN-01 (R4) — PROPUESTA — BLOQUEADO POR DECISIÓN

- D1–D12 clasificadas por responsable (técnico / propietario / contador / legal) con la propuesta operativa recomendada. 01B necesita D2, D3, D6, D7, D9 y D10; 01C necesita D1, D4, D5, D8 y D11. Sin código, sin migración y sin tocar producción ni SUNAT.
## 2026-10-31 — FISCAL-PROD-01 F1 — AUDITADO — BLOQUEADO POR DECISIÓN (SUNAT producción no habilitado)

- **Veredicto.** La integración es madura para BETA y está blindada contra los errores caros (doble envío, respuesta incierta, «aceptado» sin CDR, secretos en logs, PDF distinto del XML), pero **no puede emitir en producción por diseño** (`fiscal_config.py`: `ONLY_SUPPORTED_ENVIRONMENT = BETA`, ambiente que falla cerrado, endpoint de producción no declarado).
- **Brechas de código** (sección 2 del documento): credenciales por instalación y no por empresa; sin comprobación RUC SOL = RUC emisor = RUC del certificado ni vigencia al firmar; sin alta de series de producción; sin control de plazos (factura 3 días, resumen y baja 7 días) ni cron fiscal; boleta sigue «firmada» con su resumen aceptado; la firma reconstruye desde datos vivos sin compararlos con los importes congelados; estado de factura incierta provisional; defecto H-14 (endpoint de consulta vacío) y H-06 (CDR de `sendBill` sin ligar al documento).
- **Normativa leída** (fuentes oficiales en el documento): RS 287-2017, 114-2019, 003-2023, 000048-2026 y 000143-2026 (entra el 1-ene-2027), manual del programador. **No se pudieron leer** las páginas HTML de `cpe.sunat.gob.pe` (403), las reglas de validación vigentes (xlsx) ni la tabla de errores: marcado NO VERIFICADO.
- **Pendiente del propietario / contador / SUNAT** (sección 6): canal (SEE-Del contribuyente, PSE u OSE), alta como emisor y certificado registrado en SOL, usuario SOL secundario, datos y series del emisor, afectación de IGV por producto, política de plazos y huecos de numeración, y el GO escrito del primer comprobante real.
- **Qué NO se hizo.** No se implementó soporte productivo (el diseño debe revisarse formalmente antes), no se activó nada, no se emitió nada. Los cambios de código son PR posteriores (P1–P11 del documento) y P11 no se fusiona sin GO escrito.
## 2026-10-31 — SALES-UX-02 — IMPLEMENTADO — PR abierto, NO desplegado (caja en cinco pasos)

- **Alcance.** Frontend de la caja (`/admin/sales/pos`) sobre INV-COM-01C. Ninguna regla de precio, descuento, impuesto o total se movió al navegador: la revisión muestra lo que calculó el servidor (precio unitario y cantidad; sin multiplicar dinero en el cliente) y se muestra sólo cuando la vista previa corresponde a la cesta actual.
- **Pagos mixtos en dinero.** NO se implementaron: `Order.payment_method` es único y `create_pos_sale` cobra con un solo medio y un solo efectivo recibido. Dividir un cobro entre medios exige un contrato propio de servidor (importes por medio que sumen el total, idempotencia, reembolsos, arqueo y comprobantes) y una decisión del propietario; queda como PROPUESTA.
- **Parte de pago.** Sólo anunciada, deshabilitada.
- **Pruebas.** Jest 2630 (nuevos: pasos, panel de revisión, selector de documento, diálogo de cliente) con 11 mutaciones muertas; E2E real a 1280/768/390 px (5 casos propios + las especificaciones de caja anteriores: precio por unidad, selección de serie) 12/12. Revisión independiente: sin P0/P1; 5 P2 y los P3 corregidos con prueba.
- **No se hizo.** Pagos divididos, pantalla de caja separada por pasos, edición de precios desde la caja (un cajero sin `products.manage` sigue sin poder), WebKit.
## 2026-10-31 — FIN-REMIND-01 — IMPLEMENTADO — PR abierto, NO desplegado (pagos fijos y recordatorios)

Base `master` `6c63235` (producción en `d52e9b8`). Migración `0160` (aditiva).

- **Motor.** Un evento por (obligación, punto del calendario, fecha de vencimiento): una segunda pasada, un cron repetido o dos pasadas a la vez no repiten un aviso (clave única de `NotificationEvent` + candado consultivo de PostgreSQL). Tras un hueco del cron sólo se envía el último punto vencido; los avisos de vencido se espacian y se topan. Sólo obligaciones por pagar, abiertas, con saldo y sin pausa; una en disputa sigue avisando.
- **Destinatarios.** `finance.view` en la empresa, con acceso a la sucursal de la obligación (una general exige alcance de empresa); nunca el master de la plataforma. Quien pospone sólo se silencia a sí mismo y recibe UN «aviso pospuesto» al terminar.
- **Escala.** Una pasada sin novedades usa menos de 60 consultas para 30 pagos (antes ~68 por pago): los puntos ya enviados se descartan con una consulta, los destinatarios se resuelven una vez por sucursal. Presupuesto de 10 min por pasada; lo que queda se hace en la siguiente.
- **Correo.** Opt-in por empresa, sólo para los puntos elegidos (subconjunto de los avisos), después del commit; un fallo queda en `NotificationDelivery` y no pierde el aviso.
- **Cron.** Producción (`d52e9b8`) NO tiene programado ningún comando de finanzas ni tiene todavía este código. Al desplegar hay que instalar la línea de `deploy/crontab.example`.
- **Pruebas.** Backend 182 (finanzas, API, `ops_status`, despliegue, correo, fragmentos de CI) y 8 mutaciones muertas; frontend 2711 (jest), E2E 13/13 en Chromium a 1280/768/390 px con datos sintéticos (incluye otra empresa y un usuario de una sola sucursal). Dos revisiones independientes (backend y frontend): sin P0/P1; P2/P3 corregidos con prueba.
- **No se hizo.** Recordatorios de cuentas por cobrar a clientes, WhatsApp (descartado en el ADR), recordatorios por correo a destinatarios fuera del equipo, y un filtro de «pagos generales» en la pantalla.

## 2026-10-30 — INV-COM-01C — IMPLEMENTADO — PR abierto, NO desplegado (precio por unidad seminueva en caja)

Base: `master` `a6e2f81` (producción en `d52e9b8`). **Sin migraciones.**

- **Contrato de precio.** Seminuevo identificado → `StockUnit.sale_price`; nuevo y accesorio → `Product.price`; bajo pedido → su oferta. Sin precio válido ese equipo no se vende (mensaje único para la vista previa, la venta y la pantalla). El costo nunca decide el precio y nada que envíe el cliente lo fija. Predicado `priced_by_unit` = serializado + `condition_line == used` (el mismo de `device_catalog._unit_price` de la tienda en línea).
- **Motor.** `pos_services.unit_prices` es la autoridad única; en la venta bloquea las filas (primero el stock de la sucursal, luego las unidades, orden documentado del módulo) para que el precio leído sea el cobrado. Cada equipo es un `OrderItem` con `stock_unit`; la salida de Kardex sigue siendo una por (venta, producto) y nombra los equipos; el margen usa el costo propio de cada unidad; el descuento manual se reparte por mayor resto. `_sell_chosen_units(strict=True)` vende los equipos que el cajero identificó, sin retenciones web.
- **Cambio de precio.** `expected_total` opcional → 409 `price_changed` con vista previa nueva, evaluado antes del efectivo; reintento con la misma clave posible; sin él, la venta usa el precio del servidor.
- **Paridad.** Caja web y POS v1 comparten servicio, mensajes y 409. Tienda en línea sin cambios.
- **Caja (UI).** Ficha por equipo, aviso sin precio, «Cobrar» bloqueado con vista previa desactualizada, subtotal y precios de la vista previa. Un cajero sin `products.manage` no puede cambiar precios.
- **Pruebas.** Backend 42 casos nuevos; regresión dirigida de 31 módulos (949 pruebas, OK); frontend 2590 (25 nuevos), tsc y lint limpios; E2E real 4/4 (dos equipos de una variante con precios distintos, sin precio, precio cambiado tras la vista previa, móvil 390 px); mutaciones: 15 de 16 muertas, la superviviente es equivalente (la transición de estado de la unidad repite la comprobación de disponibilidad).
- **Auditoría independiente.** Sin P0/P1. P2 (el 409 no se alcanzaba con efectivo exacto; orden de bloqueos) y P3 corregidos con prueba. Queda como nota de despliegue: seminuevos sin precio dejarán de venderse.
- **TRADE-IN.** Sigue en PROPUESTA. `docs/decisiones-propietario-trade-in.md` (D1–D12) y ADR corregido; nada de 01B/01C implementado; sin decisiones fiscales.

## 2026-10-30 — INV-COM-01B — IMPLEMENTADO — PR abierto, NO desplegado (destino comercial de cada línea)

Lectura del servidor sobre INV-COM-01A; **sin migraciones y sin escrituras nuevas**.

- **Qué dice el paso 3.** «Destino comercial» por línea: la cadena **modelo → línea → variante → unidades identificadas** (p. ej. iPhone 13 → Seminuevos → iPhone 13 128 GB Azul Seminuevo → 2 unidades identificadas), dónde se ofrece (un seminuevo, equipo por equipo en la **página de su modelo**, sin tarjeta pública propia; lo demás, tarjeta propia) y el estado: **publicado** (activo y marcado para la tienda; no promete que el cliente lo vea: eso además depende de las existencias de la sucursal de despacho y, en seminuevos, del precio de cada equipo), **preparado** (oculto y sin nada que falte: publicarlo es decisión aparte, en «Publicación e-commerce») o **pendiente** (qué falta: activar, categoría, imagen si la empresa la pide, precio propio de N equipos). Avisa si el modelo está oculto aunque la variante esté publicada y si la sucursal de la recepción **no es la de despacho** (o la empresa no tiene una): lo recibido ahí no se ofrece en línea hasta que esté en la de despacho.
- **Reglas.** Usa `product_publication.publication_problems` (la definición de siempre); en un seminuevo con modelo el precio del producto (0.00) no es un problema: cada equipo se precia. La recepción **no activa, no publica ni cambia el precio de nada**. El bloque no repite precios ni identificadores.
- **Paso 4.** «Para completar en la ficha de cada seminuevo»: cuántos equipos quedaron sin precio propio (con quién debe fijarlo según la autoridad de quien recibió) y que las fotos se añaden en su ficha, con enlace a Equipos seminuevos.
- **Pruebas.** Backend 8 casos nuevos (ubicación, pendiente/preparado/publicado, inactivo, sin precio, sucursal de despacho, sin sucursal de despacho) con 6 mutaciones muertas; frontend 12 de componente con 6 mutaciones muertas y 3 de pantalla; E2E real (Chromium 1280, iPhone 13 y WebKit) 4/4 con el destino y el paso 4.
- **No se hizo (PROPUESTA).** Fotos por unidad dentro de la recepción (una unidad no existe antes de recibirse; se añaden en su ficha), garantía por unidad (el modelo solo tiene la política de la empresa), accesorios incluidos y evaluación técnica como campos propios (hoy van en las notas), y verificar bloqueo de activación/MDM como casilla de elegibilidad: requieren ampliar el modelo y decisión del propietario.

## 2026-10-30 — INV-COM-01A — IMPLEMENTADO — PR abierto, NO desplegado (precio propio y detalles de un seminuevo en la recepción)

Contrato mínimo de `receipts/preview|confirm`; **sin migraciones**. Base: `master` `0f143a7` (producción en `d52e9b8`).

- **Qué cambia.** Una unidad de un artículo de línea **seminuevo** puede llevar su `sale_price` (lo que pide la tienda en línea por ESE equipo) y `public_notes` (lo que lee el comprador, hasta 500 caracteres): los campos que «Registrar equipos» y la carga de equipos ya aceptaban, ahora también en la recepción (`_unit` los descartaba). Un artículo nuevo o una línea por cantidad **no llevan precio propio**: se venden al `Product.price`, que una recepción nunca cambia, publica ni crea.
- **Tres importes que no se confunden.** Costo de adquisición (`costs.view`), precio de venta del equipo (`products.manage`, la misma autoridad que `PATCH` de la ficha: el precio es decisión del catálogo, no del almacén) y, más adelante, la valorización de un equipo recibido como parte de pago (TRADE-IN, solo diseño). Sin autoridad sobre precios: 400 `prices_forbidden` **solo si se envía un precio**; el equipo se recibe sin precio y queda pendiente (la vista previa lo avisa y el paso 3 lo dice). Un precio es un importe ASCII con hasta 2 decimales y mayor que cero (nunca float, booleano ni cero).
- **Huella e idempotencia.** El precio forma parte de la huella: la misma clave con otro precio es 409; el reintento no duplica. La respuesta y la auditoría **no llevan importes** (solo el conteo `units_unpriced`).
- **Frontend.** Campos «Precio de venta del equipo» (solo seminuevos y con autoridad), «Detalles para el comprador» y «Observaciones internas» en la fila de la lista pegada y en el editor individual; el precio y los detalles viajan en el cuerpo solo cuando corresponde; la revisión muestra «precio S/ x» o «sin precio propio (pendiente)».
- **Pruebas.** Backend `test_receipt_commercial` (17 casos: precio y notas guardados, varios equipos de una variante con distintos precios, sin autoridad, costos y precios como autoridades separadas, pérdida posterior de la autoridad, empresa ajena y sucursal, importes inválidos, nuevos sin precio, sin efectos de publicación) con 8 mutaciones muertas, más las 82 de recepción y el flujo de 11 equipos; frontend 19 de contrato y 3 de pantalla con 6 mutaciones muertas; E2E real (Chromium 1280, iPhone 13 y WebKit) 4/4.
- **Hallazgo que condiciona lo siguiente.** **La caja precia por `Product.price`, nunca por `StockUnit.sale_price`**, y rechaza productos con precio ≤ 0: hoy el precio propio de un seminuevo solo rige en la tienda en línea y en la etiqueta. Queda como INV-COM-01C (PROPUESTA, necesita diseño propio): `docs/AUDIT_MEMORY.md`.
- **Siguiente.** INV-COM-01B (destino comercial: dónde queda cada línea en la tienda y qué falta), en su propio PR.

## 2026-10-30 — INV-RECEIVE-UX-02 + NAV-UX-01 + NAV-UX-02 — IMPLEMENTADO — DESPLEGADO

Producción actualizada desde `b21c7d7efbe7e26b4678eb478def56419d4ae9d5` a **`d52e9b8794151c2abca1061ee7b3c483886e8440`**, el 30 de octubre a las **11:58 (Lima)**, con GO explícito del propietario. Esta entrada sustituye los estados «no desplegado» históricos de estas tres fases que siguen abajo.

- **Imágenes:** backend `blackdog-backend:release-d52e9b8` / `37cb59d55205`; frontend `blackdog-frontend:release-d52e9b8` / `6f67fc548f35`; ambos healthy, construidos del SHA exacto. CI 8/8 PASS sobre ese SHA. Sin cambios de infraestructura, configuración, dependencias ni migraciones respecto de `b21c7d7`; el único cambio funcional de backend está en el reconocimiento de candidatos de texto.
- **Respaldo previo obligatorio:** 30/10/2026 11:55 (Lima), BD 149 KB y archivos 13 MB. Gzip e integridad PASS; copia externa local, fuera del repositorio, con SHA-256 coincidentes con el servidor. Restauración aislada en PostgreSQL 16.15 local, sin red ni puertos: 132 tablas / 2.102 filas coinciden por cantidad y hash, 131 secuencias coinciden, 15 archivos íntegros; ningún índice ni restricción inválidos. Recursos desechables eliminados. BD consistente; archivos copiados en vivo, sin atomicidad conjunta garantizada.
- **Comprobaciones de la imagen nueva:** `manage.py check` PASS; `migrate --plan` sin operaciones pendientes, conexión forzada a sólo lectura. **No se ejecutaron migraciones**; esquema `0159_label_batches`.
- **Despliegue limitado:** sólo backend y frontend, `up -d --no-build --no-deps --wait`. PostgreSQL y Caddy conservaron ID y arranque; archivos de variables, Compose y Caddyfile sin cambio. Caddyfile MD5 `9f0aab332b6b2b29931afb6d72d9d6e7`. Sin cambios de firewall, certificados, credenciales, permisos ni SUNAT.
- **Humo técnico PASS:** healthcheck exit 0, web/acceso/caja/productos/inventario/asistente/herramientas HTTP 200, panel `no-store`, APIs de recepción 401 sin sesión. Lecturas autenticadas en proceso, sin crear sesión y con BD forzada a sólo lectura: contexto de caja, productos, stock y equipos 200; preview 200 con permiso y 403 sin `inventory.adjust`; coincidencia de candidatos de lista 200. Hash del módulo backend coincide con el candidato; rutas frontend nuevas presentes. Sin operaciones comerciales ficticias.
- **Baseline antes/después:** movimientos 29, obligaciones 0, lotes 8, auditorías 214, unidades 1, pedidos 7, transacciones de pago 6, productos 9 y existencias por sucursal 10: todos sin cambio durante el humo. Registros examinados desde el despliegue: 0 errores y 0 HTTP 5xx. SUNAT BETA efectivo desactivado antes y después.
- **Rollback conservado:** `blackdog-{backend,frontend}:rollback-b21c7d7`, IDs `f01b8b68e239` / `2461a31ee95c`, fijados a las imágenes anteriores verificadas; el procedimiento impide sobrescribir una etiqueta existente distinta. También se conservan `ops-b21c7d7` y R3. No fue necesario rollback; una vuelta atrás sería sólo de código, sin borrar datos ni restaurar automáticamente la BD productiva.
- **Humo visual autenticado PASS**, tras el inicio de sesión proporcionado por el propietario: nueve destinos del menú, «Más herramientas», pestañas de Stock y equipos y selección de Existencias, enlace de Productos a Recibir, paso 1 al 2 del asistente, «Pegar una lista» vacía y «Atrás» al paso 1; caja sin alertas. Menú móvil, stock, caja y asistente sin desborde a 390 px; recorridos de escritorio a 1280 px. No se añadieron líneas ni se confirmó ninguna operación. **PENDIENTE:** aceptación funcional expresa del propietario del release; no se confunde con el humo técnico. LABEL-B, LABEL-C, INV-OPS-02, deudas P3 y propuestas de precio por equipo/buscador de acciones/recepción por fila conservan su estado.
- **Evidencia:** informes privados locales `deployment.json` y `verification.json` del release `d52e9b8`, fuera del repositorio público; aquí sólo se registra su resumen sin datos sensibles.

## 2026-10-30 — NAV-UX-02 — IMPLEMENTADO — PR #214 (pestañas, página de herramientas, recibir desde Productos), NO desplegado

Sólo frontend de navegación sobre NAV-UX-01 (#213); **sin migraciones, sin cambios de backend y sin tocar rutas, permisos ni endpoints**.

- **Pestañas por destino** (`SectionTabs`, montado una sola vez en `AdminShell`): Stock y equipos, Productos y variantes, Proveedores, Etiquetas y Movimientos muestran dentro de la página las mismas pantallas, con el mismo nombre y la misma regla de acceso que el menú (`sectionTabsFor` sobre `sidebarSections`). Solo en la pantalla misma (no en fichas, formularios ni asistentes), después de conocer el acceso, con la franja desplazándose por dentro y la pestaña actual a la vista. Directorio y Ofertas siguen siendo dos pestañas con su nombre: una oferta nunca es stock propio. «Más herramientas» no lleva pestañas (son tareas distintas).
- **«Más herramientas»** tiene su página (`/admin/inventory/tools`, módulo `inventory.tools` con `anyCapabilities`): cargas con Excel, análisis y reposición por tarea; cada tarjeta es una pantalla de siempre con su permiso. El «Modo avanzado» del Centro de operaciones también va por tarea y no pierde ninguna pantalla.
- **Recibir mercadería.** Enlace en la cabecera de Productos (con permiso de ajustar inventario) hacia el asistente; los enlaces por fila «Recibir mercadería de <producto>» conservan su pantalla de siempre. En el paso 2, enlaces a las cargas oficiales de Excel (equipos / cantidades), fuera del grupo de botones y diciendo que salen del asistente; conservan su vista previa y confirmación. No hay un segundo asistente.
- **«Publicado» sin prometer.** Un artículo inactivo y publicado dice que la tienda no lo muestra (el catálogo público solo lista activos y publicados).
- **Medido** (escritorio): de Existencias a Equipos seminuevos 2 → 1 clic (pestaña); de Productos a Recibir mercadería 2 → 1; abrir la carga de equipos 2 → 2 (Más herramientas › tarjeta).
- **Pruebas.** 20 nuevas, 8 mutaciones muertas. E2E real (Chromium 1280 / 768 / iPhone 13 con toque, WebKit): 6/6 de este PR y 9/9 del menú sobre este código. Frontend 2512 verdes, `tsc` limpio, lint 0 errores.
- **Revisión independiente.** 0 P0/P1, 3 P2 (texto «sólo lectura» falso para Costos, pestañas que aparecían tarde en la configuración de etiquetas, franja móvil sin pista de desplazamiento) y varios P3; todos los P2 y los P3 aplicables corregidos.
- **Propuesto, no hecho.** Buscador de acciones del menú, que el enlace por fila de Productos abra el asistente (cambia un contrato con E2E existentes: decisión del propietario) y una sola «carcasa» del panel en `admin/layout`. Ver `docs/AUDIT_MEMORY.md` (NAV-*).

## 2026-10-30 — NAV-UX-01 — IMPLEMENTADO — PR #213 (menú lateral por destinos), NO desplegado

Sólo frontend de navegación; **sin migraciones, sin cambios de backend y sin tocar rutas, permisos ni endpoints**. Base: `master` `f3be2fa`.

- **Problema.** Productos e Inventario mostraban 25 enlaces planos para un usuario con todos los permisos (el propietario contó 23), varios de ellos puertas distintas a una misma tarea.
- **Menú nuevo (9 destinos).** Catálogo: *Productos y variantes*, *Proveedores*. Inventario: *Centro de operaciones*, *Recibir mercadería*, *Stock y equipos*, *Recuentos*, *Etiquetas*, *Movimientos*, *Más herramientas*. Las pantallas que eran enlaces son las opciones del destino en el que estás (se abre solo) o de su botón «Opciones de …» (`aria-expanded`, 44 px). «Más herramientas» agrupa por tarea las cargas con Excel y el análisis; todavía no tiene página propia.
- **Cómo está hecho.** `INTERNAL_MODULES` no cambia (lo siguen leyendo el Dashboard, las acciones rápidas, el Centro de operaciones y los permisos). Encima hay una capa de destinos (`sidebarSections`, `SIDEBAR_DESTINATIONS` en `internal-modules.ts`): cada módulo de Productos/Inventario pertenece a exactamente un destino (prueba que falla si aparece uno sin destino), el destino usa el mismo `isNavigable` que el registro y, si la pantalla principal no se puede abrir, cae en la primera que sí. El menú es UX, no autorización.
- **Medido** (escritorio, menú a la vista): entradas de primer nivel 25 → 9; iniciar una recepción 1 → 1 clic; encontrar etiquetas 1 → 1; consultar un equipo seminuevo 1 → 2; abrir la carga de equipos 1 → 2. En pantalla estrecha todo suma un clic para abrir el cajón, antes y ahora.
- **Pruebas.** 61 nuevas (invariantes del registro y los permisos para 10 perfiles de acceso: todo enlace del menú es un módulo al que se puede entrar y viceversa; activo correcto; ids únicos con barra y cajón a la vez; encabezados de grupo; teclado). E2E real (Chromium 1280 / 768 / iPhone 13 con toque, WebKit): 9/9 — nueve destinos, las 26 rutas de siempre abren y marcan un solo destino, Atrás/Adelante, teclado, cajón, tres perfiles de permisos y otra empresa. Frontend 2492 verdes, `tsc` limpio, lint 0 errores. Mutaciones del menú y de los ids/encabezados: todas muertas.
- **Revisión independiente.** 1 P1 (un E2E existente, `import-split.spec.ts`, seguía un enlace antiguo), 2 P2 (ids duplicados entre barra y cajón; encabezado que se perdía sin `costs.view`) y 5 P3; los P1/P2 y tres P3 corregidos.
- **Observado, fuera de alcance.** `/admin` desborda 24–45 px a 390 px por una tabla `sr-only` de sus gráficos (preexistente). `import-split.spec.ts` A y B fallan en el entorno local también sin este cambio. En WebKit/macOS Tab no llega a enlaces ni botones y el foco no vuelve al botón del cajón (comportamiento de Safari): allí no se exigen.
- **P3 abiertos.** Un usuario que sólo gestiona productos (sin `inventory.view`) ve «Inventario» con una sola entrada (Más herramientas › Carga de productos); sin permiso de imprimir, «Etiquetas» cae en la configuración (como antes con `company.view`).

## 2026-10-30 — INV-RECEIVE-UX-02 — IMPLEMENTADO — EN MASTER (#210, `b49bcf2`), NO desplegado

Fusionado en `master` por #210 (merge `b49bcf2`, cabeza de la rama `d0c3f1e`, CI verde 8/8 sobre ese SHA exacto). Base: `master` `2607c6b` (producción ya en INV-OPS-01 `b21c7d7`, esquema `0159`). **Sin migraciones** y sin cambios de producción.

- **Causa raíz.** El reconocedor de listas vivía en otra pantalla (carga masiva) y obligaba a elegir a mano la variante de cada fila: «Buscar en el catálogo» era un clic aparte, sólo la coincidencia exacta se preseleccionaba y cada fila bloqueaba con «Elige la variante del catálogo». Con 11 seminuevos cuyas variantes no existían, las 11 filas quedaban bloqueadas por el mismo motivo repetido, sin una acción única que las resolviera.
- **Flujo nuevo.** Dentro del paso 2 del asistente de recepción hay una pestaña «Pegar una lista» (`ReceivingListStage`, lógica pura en `receive-list.ts`): pegar → «Analizar y preparar» (el texto se vacía) → el catálogo se busca solo, **una pregunta por combinación** de modelo, capacidad, color y línea (en tandas de 100) → la coincidencia exacta se asocia sola; la sugerida (una opción parcial) y la ambigua (varias) las confirma una persona **una vez por grupo** («Usar para N equipos»); lo que no existe se propone con `CatalogProposalPanel` (sólo `products.manage` + `inventory.adjust`, atómico, idempotente, oculto de la web) y se vuelve a buscar sin perder la lista → cada equipo se revisa en su fila (serie, IMEI, estado, batería, estado estético, observaciones, costo con `costs.view`) → «Agregar N equipos listos» los pasa a las líneas → vista previa y confirmación idempotente de siempre (`receipts/preview` y `receipts/confirm`; no hay segundo escritor).
- **Resumen persistente** (listos · requieren asociación · falta información · duplicados o inválidos) y «Resolver pendientes» (catálogo primero, luego la primera fila con algo por corregir). Filas resumidas y expandibles. El lector de códigos (teclado + Enter) avanza de campo en campo.
- **Bloqueos vs avisos.** Bloquean: artículo sin asociar o desactivado, tipo de control incompatible, serie/IMEI ausentes cuando se exigen, IMEI inválido (Luhn) o repetido, batería/costo mal escritos. Avisan: línea del artículo distinta de la de la fila, RAM/chip/región que el catálogo no distingue.
- **Datos por equipo.** `battery_health`, `cosmetic_grade` (escala de la empresa) y `notes` viajan por unidad (el servidor ya los aceptaba); un equipo nuevo no lleva batería ni estado estético. La vista de revisión lista cada equipo con identificadores enmascarados. Sin `sale_price` (ver PROPUESTA en `05_` y `AUDIT_MEMORY` INV-RECEIVE-SALE-PRICE).
- **Topes.** 200 equipos y 50 artículos por recepción: se dice cuántas caben antes de agregar y el resto queda en la lista; las filas que no se pueden recibir aún pueden «dejarse para otra recepción» (memoria de la página). Nunca se confirma una parte en silencio.
- **Backend.** Un único cambio, de sólo lectura: `text_preview_match._option_payload` añade `is_serialized`, `requires_imei` e `is_active` (nada que un lector del catálogo no vea).
- **Memoria y privacidad.** Serie, IMEI, batería, costos y texto original sólo en memoria de la página (nada en `localStorage`, `sessionStorage`, URL, registros ni analítica); el borrador «crear artículo» se entrega una sola vez a la misma persona y empresa.
- **Pruebas.** Frontend 2431 verdes (lógica `receive-list.test.ts` con 10 + 9 mutaciones muertas y 2 más en la pantalla; pantalla `receiving-list-stage.test.tsx` con un catálogo falso en memoria y el caso de los 11 equipos de punta a punta). Backend `store.test_receive_list_flow` (13) contra los endpoints reales: 11 unidades, una entrada de Kardex y un lote de etiquetas por artículo, reintento y conflicto idempotentes, permisos, aislamiento entre empresas, costos, IMEI repetido o ya registrado y tope de 200 (3 mutaciones muertas); focal 194 verdes.
- **E2E real** (`frontend/e2e/inventory-receive-list.spec.ts`, navegador real + Django real + base desechable): 25/25 en la corrida final sobre el código definitivo — Chromium 1280, 768, iPhone 13 a 390 con toque y WebKit (sin desborde, botones principales y del panel de propuesta ≥ 44 px, foco visible, sin identificadores en almacenamiento, URL ni consola). El lector simulado a 0 ms por carácter no pierde ninguno (60 campos en Chromium y 60 en WebKit; antes de la corrección fallaban 4 de 6). No se probó con un lector físico, ni Firefox, ni anchos distintos de 390/768/1280.
- **Revisión independiente** (agente sin acceso a mis conclusiones), en dos rondas: 0 P0, 4 P1 y 9 P2 reales (segunda pegada sin asociar, colisión de ids, edición que reconstruía la tarjeta bajo el cursor, batería en equipos nuevos, artículo inactivo, costos de accesorios, topes, tandas, «dejar en espera») y, en la segunda, 3 P2 más (números de fila reutilizados que heredaban «en espera», aviso que tapaba el bloqueo real, fusión de accesorios con costos alternados). Todos corregidos con RED → GREEN. La validación E2E añadió un P2 real (el clic en «Quitar» se perdía justo tras editar el modelo porque la tarjeta se movía al salir del campo): ahora el cambio se aplica con Enter o con su botón.
- **Puerta de seguridad final (PR #212).** Una segunda auditoría independiente, sobre el código definitivo y sin acceso a mis conclusiones, no encontró P0 ni P1 y confirmó del lado del servidor (confirmación idempotente, permisos, costos, creación de catálogo) y de la privacidad (sin identificadores hacia el catálogo, borradores por usuario y empresa). Encontró cuatro P2 del manejo de la lista en el cliente, corregidos con prueba RED→GREEN: «Descartar lo que falta» borraba toda la lista (ahora pregunta con las cuentas y solo descarta lo que no se puede recibir); las filas en espera podían entrar a la recepción actual (ahora quedan fuera, marcadas «En espera»); una fila nueva de una combinación con artículo elegido a mano tomaba la respuesta del servidor (ahora hereda el del grupo); «Son nuevos» borraba batería y estado (ahora los conserva sin mostrarlos ni enviarlos). Más P3: el color también se limpia de identificadores, la clave de «crear lo aprobado» sale del generador seguro y cambia con la aprobación. La revisión del arreglo no halló P0–P2; sus P3 aplicables también se corrigieron. Precio de venta por equipo: auditado en `docs/AUDIT_MEMORY.md` (INV-RECEIVE-SALE-PRICE), sigue PROPUESTA.
- **Deuda y propuestas.** Precio de venta por equipo en la recepción (PROPUESTA, requiere decisión); RAM/chip/región como opciones del catálogo (P3); la zona de trabajo no se guarda por diseño; barra de acción fija en móvil (P3); controles de 42 px en filas (P3). LABEL-B sigue como fase independiente. **No desplegado:** requiere GO aparte.

## 2026-10-29 — INV-OPS-01 — IMPLEMENTADO — DESPLEGADO — ACEPTADO

Código desplegado: `b21c7d7efbe7e26b4678eb478def56419d4ae9d5` (29 de octubre, 23:12, hora Lima). El propietario confirma **8/8 PASS** de aceptación funcional en producción. Esta entrada sustituye como estado vigente los predeploy históricos de abajo.

- **Imágenes:** backend `blackdog-backend:ops-b21c7d7`, ID `f01b8b68e239`; frontend `blackdog-frontend:ops-b21c7d7`, ID `2461a31ee95c`. Ambos sanos según el informe de despliegue de Codex.
- **Verificación ya realizada:** CI del SHA exacto 7/7 PASS; frontend idéntico al árbol con CI verde de `f4240cd`; build, `manage.py check`, healthcheck (exit 0), humo HTTP y permisos de preview PASS (administrador 200, sin `inventory.adjust` 403, sin sesión 401). Tienda y acceso sin desborde a 390 y 1280 px. Los conteos de negocio comparados no cambiaron durante el humo.
- **Esquema:** `0159_label_batches`, sin migraciones nuevas ni ejecución de migraciones. Sólo se recrearon backend y frontend; PostgreSQL y Caddy conservaron identidad y fecha de arranque.
- **Respaldo y restauración:** copia nueva del 29 de octubre, 21:36, íntegra y con SHA-256 coincidente tras descargarla; restauración local aislada en PostgreSQL 16.15, sin red, 132 tablas / 2.044 filas comparadas por cantidad y hash, 131 secuencias coincidentes y 14 archivos leídos íntegramente. Sin índices ni restricciones inválidos; contenedor desechable eliminado. La BD es una instantánea consistente; los archivos se copiaron con la aplicación activa, sin simultaneidad exacta garantizada entre ambos.
- **Configuración observada:** SUNAT BETA desactivado en preflight y al terminar el despliegue; Caddyfile MD5 `9f0aab332b6b2b29931afb6d72d9d6e7` conservado. No se cambiaron firewall, certificados, credenciales, permisos ni SUNAT.
- **Rollback:** imágenes R3 `blackdog-{backend,frontend}:r3-a1a94a7` conservadas (`92f1275c4f9f` / `2da21e607288`); también las anteriores `rollback-42eccc8`. No fue necesario volver atrás. La recuperación de INV-OPS-01 es de código, sin borrar datos ni restaurar sobre transacciones posteriores.
- **Pendientes:** LABEL-B (bandeja, lectura/impresión y recuperación de movimientos sin lote), LABEL-C (plantillas y logotipo) e INV-OPS-02 (recuento). LABEL-D sigue BLOCKED: HARDWARE. Deudas P3 de navegación tras recarga, foco tras «Corregir» + «Atrás», texto de líneas con error y selector de empresa: [registro vigente](docs/release-inv-ops-01.md#deudas-y-siguientes-entregas).
- **Fuentes:** informes locales existentes de Codex `deployment.json` y `verification.json` (no se publican copias, volcados ni datos privados), resumidos en [el runbook](docs/release-inv-ops-01.md#0-cierre-del-despliegue). La aceptación 8/8 es declaración del propietario; este cierre es exclusivamente documental y no repite verificaciones del servidor.

> **Historial:** las entradas siguientes conservan el estado y las fechas originales de cada fase; «no desplegado», «sin GO» y «pendiente de aceptación» describen ese momento, no el estado vigente de INV-OPS-01.

## 2026-10-30 — INV-OPS-01 PREDEPLOY: READY FOR DEPLOY (código `b21c7d7`), NO desplegado

Candidato de código: `b21c7d7efbe7e26b4678eb478def56419d4ae9d5` (master tras #206). Producción sigue en R3 `a1a94a7`, esquema `0159`. Sin migraciones: son cambios de código sobre R3 (imágenes nuevas y `up -d`, sin `migrate`).

- **Incluye** desde R3: #203 (API de recepción), #204 (centro de operaciones y asistente) y #206 (la repetición idempotente revalida el acceso a la sucursal de la recepción: sin ello, un operador sin acceso podía releer una recepción repitiendo su clave; ahora responde 404 sin datos, también con registros dañados).
- **Verificado:** CI en verde sobre cada cabeza exacta; revisión independiente GO en backend, frontend y #206; E2E con backend real 11/11 (también contra #206, 2 corridas) y `inventory-first` 8/8.
- **Antes del GO de despliegue:** CI de master sobre `b21c7d7`; preflight de solo lectura; respaldo y restauración de prueba; imágenes nuevas construidas desde el código exacto y etiquetadas aparte; la vuelta atrás es de código (imágenes R3 `r3-a1a94a7`, ya etiquetadas en el servidor).
- **PENDIENTE:** pasada manual del botón «atrás» en navegador real; LABEL-B, LABEL-C, INV-OPS-02 (recuento).

## 2026-10-29 — INV-OPS-01: autorización de la repetición idempotente (rama `fix/receipt-replay-authz`) — IMPLEMENTADO EN RAMA, sin PR

- **P2:** `InventoryReceiptConfirmView` devolvía la recepción guardada al repetir la misma clave y cuerpo sin volver a comprobar que el operador alcanza hoy la sucursal de esa recepción (nombres de sucursal, proveedor y productos, cantidades y lotes de etiquetas quedaban legibles tras revocar su acceso).
- **Corrección:** al repetir, antes de cualquier otra cosa y en la misma transacción (tras el bloqueo asesor), se autoriza la sucursal GUARDADA en el registro con el mismo `_branch` / `resolve_branch_for_user` de la ruta nueva: sucursal fuera de alcance, desactivada o sin asignación → 404 `not_found` sin datos de la recepción. Se usa la sucursal almacenada, no la del cuerpo (que puede omitirse) ni la predeterminada actual. **Orden:** la autorización va ANTES de comparar la huella, de modo que un operador revocado que envía otro cuerpo con la misma clave recibe 404 y no 409 (no se revela que la clave existe). `inventory.adjust` sigue exigiéndose primero (403), otra empresa sigue en 404, la misma clave con otro cuerpo y acceso vigente sigue siendo 409. Registro histórico intacto (movimientos, existencias, unidades, auditoría y lotes idénticos antes y después).
- **Pruebas:** `ReplayAuthorizationTest` (8) en `store.test_inventory_receipts` (82); sin la corrección fallan 5 de las 7 primeras.
- **Robustez (revisión #206):** la sucursal guardada se lee de forma defensiva (`_stored_branch`): un rastro sin `record`, sin `branch_id`, nulo, no entero, booleano, fuera de rango o de una sucursal inexistente es una DENEGACIÓN explícita (404 `not_found`, sin datos, sin 500 y sin caer jamás en la sucursal predeterminada del llamante); probado con diez daños.

## 2026-10-30 — INV-OPS-01 CERRADO EN MASTER (`f4240cd`), NO DESPLEGADO

Producción sigue en R3 (`a1a94a7`, `0159`). En `master`: #203 (API de recepción, `18b8047`) y #204 (centro de operaciones y asistente, `f4240cd`). Sin migraciones.

- **IMPLEMENTADO:** `POST /api/admin/inventory/receipts/preview|confirm` (todo o nada, idempotente, auditoría sin series ni IMEI, proveedor y documento en el motivo del movimiento, costos con `costs.view`, bloqueo asesor por identificador para evitar IMEI duplicado entre `imei` e `imei2`, 409 `busy` ante interbloqueo); centro de operaciones con cinco acciones; asistente de cuatro pasos con clave de idempotencia criptográfica, panel de fallo ambiguo, aviso de salida, historial por paso, foco accesible y borrador solo en memoria ligado a usuario y empresa; E2E con backend real (11 pruebas) y capturas reales en móvil y escritorio.
- **PARCIAL:** el enlace «Etiquetas pendientes» lleva a la pantalla de etiquetas existente (LABEL-B construirá la bandeja).
- **PENDIENTE:** pasada manual en navegador real del botón «atrás» (pasos 2, 3, 4, enlace directo y pestaña nueva); simplificación del recuento (INV-OPS-02); LABEL-B (bandeja de lotes pendientes, recuperación de movimientos sin lote, estado de impresión real) y LABEL-C (plantillas por empresa y logotipo); LABEL-D (impresora, bloqueada por hardware).
- **Deuda P3:** «Registrar equipos» sin las mismas guardas de entrada que la API nueva; el selector de empresa no actúa en la pantalla de recepción; el resumen de finanzas no escala a decenas de miles de obligaciones; la espera mutua entre identificadores de distintas líneas se resuelve con reintento (409 `busy`).
- **Para desplegarlo** hace falta un GO específico: son cambios de código sin migraciones sobre R3 (imágenes nuevas, `up -d`).

## 2026-10-29 — INV-OPS-01 (frontend): correcciones de la revisión independiente (#204) — en rama

- **IMPLEMENTADO en la rama:** edición bloqueada mientras una confirmación no tiene respuesta (panel con reintento de la misma clave, historial en otra pestaña y descarte explícito); un 2xx sin forma de recepción se trata como ambiguo; un paso por entrada del historial y diálogo accesible al salir con algo que perder (más fuerte con una confirmación en vuelo o sin respuesta); el borrador en memoria queda atado a persona y empresa y se vacía al cerrar sesión o cambiar de empresa; carga de todas las páginas de proveedores (tope 40); recibir pide `inventory.adjust` **y** `products.view`; números de equipo del servidor traducidos a las filas de la pantalla; aviso de filas que no se envían; series repetidas por producto; el resultado nombra todos los artículos y sólo ofrece enlaces permitidos.
- E2E (pendiente de repetir por el agente de E2E): caso peligroso de respuesta perdida, usuario sin `products.view`, escenario 7 independiente y limpieza que falla en voz alta.

## 2026-10-29 — INV-OPS-01 (frontend): centro de operaciones y asistente de recepción — PARCIAL (rama `feat/inv-ops-01-ui`, sin fusionar)

- **IMPLEMENTADO en la rama (frontend):** `/admin/inventory/operations` (cinco tarjetas por capacidad, desactivadas con el motivo cuando falta el permiso, y «Modo avanzado» con todas las pantallas) y `/admin/inventory/receive` (asistente de cuatro pasos: Procedencia, Artículos, Revisar y confirmar, Terminado). Ambas entradas están primero en el grupo Inventario de `internal-modules.ts`; las URL anteriores no cambian.
- **PARCIAL:** el asistente habla con `POST /api/admin/inventory/receipts/preview/` y `/confirm/` (cliente en `app/admin/lib/inventory-receipts.ts`), alineado con el contrato real de la rama de la API de recibos (c78b91b) y probado sólo con simulacros (jest y Playwright con `page.route`). **No** se ha probado de punta a punta contra el backend real.
- Reglas: borrador sólo en memoria (nada de serie, IMEI o costo en `localStorage`/`sessionStorage`); `Idempotency-Key` por intento (CSPRNG), reutilizada al reintentar y nueva sólo si cambia el contenido; costos sólo con `costs.view`; «crear artículo» sólo con `products.manage` (reutiliza `ArticleRegistrationWizard`, que vuelve con `?product=`).

## 2026-10-29 — INV-OPS-01 E2E re-ejecutado sobre `ca32a3d` (revisión independiente P2/P3 + sin trampa al volver atrás) — VERDE

- 11/11 en 3 corridas seguidas y 1 desde base vacía con `next dev` frío; `inventory-first` 8/8; `storefront` + `service-pos` 84/84.
- Nuevo en el E2E: 5b (la respuesta se pierde DESPUÉS de procesarse: +10 una sola vez, sin editar, panel de confirmación sin respuesta y aviso fuerte al salir), usuario sin `products.view` (recibir desactivado con su motivo), 9b (historial por paso, «atrás» desde el paso 1 y enlaces preguntan con la lista armada, Escape = quedarse, los botones del asistente no preguntan; a 390 y 1280 px) y, al terminar, «atrás» del navegador sale del flujo de un salto y «Volver al centro de operaciones» no pregunta.
- Observación menor: tras un «Corregir» y volver con «Atrás», el foco cae en el primer campo de la línea corregida (el estado `focus` del editor no se limpia) y no en el encabezado del paso 2; nunca en `<body>`.
- Trampa del E2E: reutilizar una página cuyo historial trae entradas de escenarios previos hace que «atrás» salte a ellas; los escenarios de historial entran por la tarjeta del centro de operaciones o en una pestaña nueva.

## 2026-10-29 — INV-OPS-01 E2E re-ejecutado sobre `eed042d` (API con bloqueos por identificador + correcciones de UX) — VERDE

- 9/9 en 3 corridas seguidas y 1 desde base vacía con `next dev` frío; `inventory-first` 8/8; `storefront` + `service-pos` 84/84. El E2E ahora también exige: foco en el encabezado de cada paso y del resultado (390 y 1280 px) con el anuncio «Paso N de 4», ningún «Entrarán …» mientras una línea tiene errores, los títulos «Repetidos en esta recepción» / «Ya registrados en el sistema», y mensajes del servidor sin la serie ni el IMEI escritos.
- Resto menor (no bloquea): en una línea con error la tarjeta aún dice «Entran 0 equipos identificados».

## 2026-10-29 — INV-OPS-01 (frontend + API): E2E de punta a punta — VALIDADO EN LOCAL (rama `feat/inv-ops-01-ui`, sin PR)

- **Prueba:** `frontend/e2e/inventory-receive.spec.ts` (+ `inventory-receive-support.ts`), interfaz real y API real, sin simulacros salvo cortar la RESPUESTA de «confirm» después de que el servidor la procesó. Mismo molde que `inventory-first`: guarda de base local y desechable, marca `TAG`, limpieza por marca, escenarios seriales.
- **Escenarios (9, todos verdes; 3 corridas seguidas + 1 desde base vacía con `next dev` frío):** 1 centro de operaciones (cinco tarjetas, desactivadas con motivo para quien sólo ve, modo avanzado, 390 px); 2 seminuevo (1 equipo, 1 movimiento `purchase_entry` con documento y proveedor, +1 existencia, 1 lote de 1); 3 equipos nuevos (3 identidades distintas, repetido marcado en su fila por la pantalla y por el servidor, equipo ya en stock, IMEI de otra empresa sin filtración); 4 accesorios (+50 sobre 100 = 150, un lote de 50, ningún producto nuevo, costo oculto sin `costs.view` y 400 `costs_forbidden` por API; con permiso se guarda); 5 respuesta perdida (misma `Idempotency-Key`, respuesta `replayed`, nada duplicado; contenido distinto ⇒ clave nueva; 409 por API con otro cuerpo); 6 errores (403 llano en revisión y confirmación, 404 de producto y de enlace ajeno, sucursal fuera de alcance 404, `invalid_lines` tras una carrera sin recibir nada); 7 aislamiento (B no previsualiza ni confirma en A: 404 exactos, con control positivo, sin repetir recibos de A; B intacta); 8 conciliación (BranchStock = suma del Kardex, equipos = entradas); 9 los cuatro pasos y el resultado a 390 y 1280 px sin desborde, teclado (Tab, Enter serie→IMEI→fila nueva) y nada sensible en `localStorage`/`sessionStorage`.
- **Cómo correrla:** como `inventory-first` (AGENTS.md §6): `next dev` con la tarjeta de accesos, backend con `DEBUG=1`, `DEFAULT_STOREFRONT_COMPANY_SLUG=black-dog-store`, base cuyo nombre lleve la PALABRA `e2e` (p. ej. `blackdog_ops_e2e_x`; `opse2e` no pasa la guarda), sembrada con `seed_demo_users --company-slug black-dog-store --e2e-fixtures`. `E2E_KEEP=1` conserva los datos; `OPS_SHOTS=<carpeta>` cambia dónde caen las capturas (`m390-`/`d1280-`).
- **Trampas:** el servidor guarda la serie en MAYÚSCULAS; el navegador llama a `/api/...` por el proxy de Next (un 308 de barra final precede a cada POST: esperar la respuesta que no sea 308); los usuarios por API necesitan `GET /auth/csrf/` antes de escribir; el límite de 5 inicios/min obliga a una espera de ~60 s en la corrida (se entra una vez por usuario).
- **Hallazgos (no corregidos, ver NEXT_ACTION):** tras cambiar de paso el foco no se mueve al encabezado y al terminar cae en `<body>`; el título «Ya existen en el sistema:» también encabeza los repetidos DENTRO de la misma recepción; con errores, el resumen de la revisión cuenta sólo las líneas buenas («Entrarán 0 … equipos»).

## 2026-10-29 — INV-OPS-01 (backend): recepción unificada de mercadería — IMPLEMENTADO EN RAMA `feat/inv-ops-01-api`, sin PR ni despliegue

- **Contrato:** `POST /api/admin/inventory/receipts/preview/` (sólo lectura: no escribe unidades, movimientos, códigos, lotes, auditoría ni trabajos) y `POST /api/admin/inventory/receipts/confirm/` (cabecera `Idempotency-Key`, 1–64 caracteres). Cuerpo: sucursal, proveedor opcional, referencia de documento (≤60), notas (≤300) y hasta 50 líneas, cada una `quantity` (producto no serializado, 1..100000) o `units` (producto serializado; hasta `MAX_BATCH`=200 equipos en total). Sin modelo ni migración.
- **Compone, no escribe:** `stock_unit_services.receive_units` (equipos, `purchase_entry`), `inventory_services.apply_manual_stock_movement` (cantidades, `purchase_entry`; gana un `unit_cost` opcional que sólo viaja al escritor único) y LABEL-A (`label_batches.create_for_movement`, un lote por movimiento que etiqueta). Los módulos nuevos (`receipt_services.py`, `receipt_views.py`) no crean `StockUnit`/`StockMovement`/`BranchStock`; una prueba lo fija.
- **Todo o nada:** cada línea se valida con la misma función que responde la vista previa (`clean_unit` de «Registrar equipos»; duplicados contra el stock de la empresa y dentro de la petición); una línea inválida → 400 `invalid_lines` y no se recibe nada. Las escrituras van en una transacción, en orden de producto (dos recepciones sobre los mismos estantes no se interbloquean). Un fallo de etiquetas no deshace nada: `label_error: true` por línea y global (regla LABEL-A).
- **Idempotencia:** `AdminAuditLog` `inventory_receipt_confirmed` (empresa, sucursal, proveedor, documento, clave, huella del cuerpo normalizado y un registro de ids y conteos; nunca serie, IMEI ni importes). Misma clave y cuerpo → 200 `replayed: true` sin escribir; otro cuerpo → 409 `idempotency_conflict`; bloqueo asesor por (empresa, autor, clave).
- **Proveedor y documento:** en el `reason` de cada línea del Kardex («Recepción [doc] · proveedor [nombre] · [notas]», cortado a 300) y en la auditoría.
- **Autoridad:** `inventory.adjust` y sucursal dentro de las asignadas; producto, proveedor o sucursal de otra empresa → 404; costos sólo con `costs.view` (400 `costs_forbidden` si no) y nunca en las respuestas. Cuerpos mal formados (tipos, NaN, enteros enormes, NUL, sustitutos, IMEI no ASCII, JSON anidado) → 400, nunca 500.
- **Pruebas:** `store.test_inventory_receipts` (60) + `TwoConfirmsAtOnceTest` en la lista `flushing`; `test_label_batches` fija a `receipt_services.py` entre los llamantes permitidos del servicio de lotes.
- **Revisión independiente (PR #203), correcciones:** P2 — un mismo IMEI como `imei` en un equipo e `imei2` en otro podía entrar dos veces con dos recepciones simultáneas (las restricciones únicas son por columna y la comprobación de duplicados es una lectura sin bloqueo). `receive_units` toma ahora, antes de cualquier consulta, un `pg_advisory_xact_lock` por identificador del lote (IMEI de cualquiera de las dos columnas = una sola clave por empresa; serie por producto), en orden determinista y dentro de la transacción de quien llama; la perdedora ve la fila de la ganadora y falla con el error de duplicado de siempre (también «Registrar equipos» y la carga masiva, que usan `receive_units`). P3 — (a) interbloqueo/fallo de serialización (`40P01`/`40001`) → 409 `busy` con la transacción deshecha y la clave libre; (b) ningún mensaje repite la serie ni el IMEI enviados («Equipo N» y el campo); (c) `serial`/`serial_number` o `unit_cost`/`cost` con valores distintos → 400 con el campo; (d) la respuesta (`present`) se lee DESPUÉS del commit, fuera de `atomic`, y una lectura de lotes que falla da `label_error: true`, nunca un 201 de algo deshecho; (e) el índice/rendimiento de la búsqueda por clave en `AdminAuditLog` queda sólo documentado (la consulta filtra por empresa, autor y acción; sin índice sobre `metadata`). Contrato sin cambios (sólo aditivo: el código `busy`).
- **CI #203 (`test_request_limits`):** las vistas de recepción vuelven a los parsers por defecto (no reciben archivos ni son una ruta de subida; aplica el nivel por defecto de 1 MB de `request_limits`, que cubre con holgura el peor cuerpo legal, < 600 KB, probado). El JSON anidado en exceso se atrapa en la vista (400) y un cuerpo de formulario es 400 en lugar de 415. Se corrió además `test_request_limits`, `test_production_url_surface`, `test_deploy_scripts`, `test_image_import` y 38 módulos que tocan inventario (1387 pruebas).
- **Pendiente:** CI en PR #203, frontend (otro worktree). Producción sigue en R3 `a1a94a7`.

## 2026-10-29 — RELEASE R3 DESPLEGADO (`a1a94a7`) — DEPLOYED / PENDING ACCEPTANCE

Producción sirve `a1a94a7d901f3dd9fc9ad191707d2246033fc90f` (antes R2 `42eccc8`) desde 2026-10-29 ~13:45 Lima, por orden expresa del propietario (la ventana de las 22:00 se sustituyó por ejecución inmediata). Migraciones `0156`–`0159` aplicadas con `lock_timeout=5000` (0156 6,9 s; 0157 0,16 s; 0158 1,1 s; 0159 1,9 s); `store` termina en `0159_label_batches`; `makemigrations --check` y `check` sin hallazgos; 19 restricciones nuevas, 0 índices inválidos, tablas nuevas vacías.

- **Imágenes activas:** backend `92f1275c4f9f`, frontend `2da21e607288` (el ID del frontend informado antes, `5cb271bd10b2`, ya no existe en el almacén de imágenes; la imagen se creó en una única compilación del 2026-10-29 11:45 y contiene las funciones de R3 —«Completar ficha» y «Publicar listos»—, que la de R2 no tiene). Vuelta atrás disponible: `blackdog-{backend,frontend}:rollback-42eccc8` (`5630f5977d83`, `8995ea7b418d`).
- **Respaldo previo:** `db-20261029-134309.sql.gz` y `evidence-20261029-134309.tar.gz`, `gzip -t` correcto y restauración en una base desechable correcta (1 empresa, 6 usuarios, 2 productos, 7 pedidos, `0155`), borrada después.
- **Permisos:** el único rol con `company.manage` (administrador) pasó de 50 a 53 capacidades (`finance.view/manage/payments.record`); ningún permiso explícito concedido.
- **Sin cambios:** Caddy, PostgreSQL, `Caddyfile` (md5 `9f0aab33…`), `.env.production`; `DEBUG=False`, cookies seguras, HSTS, `FISCAL_ENABLED=0`.
- **Hallazgo previo (no causado por R3):** existe una integración `sunat` activa en la consola (alta del 2026-10-27 por la consola, con certificado y usuario SOL); el código la limita al ambiente BETA y hay 0 documentos fiscales emitidos. Pendiente de decisión del propietario.
- **Humo sin ventas ni cobros reales:** externo (HTTPS, DNS por Cloudflare, certificado de Let's Encrypt hasta 2027-01-05), páginas públicas a 390 y 1280 px sin desborde, APIs protegidas 401 sin sesión, administrador 200 en inventario, publicación, vista previa, etiquetas, contabilidad y finanzas; el rol sin finanzas 403; `backfill_repair_receivables --dry-run`: 0. No se comprobó el inicio de sesión real ni la caducidad por falta de credenciales; el catálogo público está vacío (no hay productos publicados).

## 2026-10-29 — R3 PREDEPLOY: candidato `a1a94a7`, a la espera del GO del propietario (NO desplegado)

Candidato de **código**: `a1a94a7d901f3dd9fc9ad191707d2246033fc90f` (master tras #199). Producción sigue en R2 `42eccc8` (`0155`). Migraciones previstas `0156`–`0159` (aditivas). Ensayo local y procedimiento: `docs/release-r3-rehearsal.md` (scripts `strip_r3_capabilities.sql`, `regrant_r3_capabilities.py` —sólo añade—, `predeploy_checks.sql`). Revisión independiente transversal R2 → R3: GO con condiciones; sus dos P2 se cerraron en #199 (verificado, GO). Preflight de solo lectura en producción (2026-10-28): 0 productos activos a precio 0, 1 rol con `company.manage`, 0 claves POS en vuelo. Estado: IMPLEMENTADO (ensayo, revisión, correcciones); PENDIENTE (CI de master en el SHA final, preflight el día de la ventana, GO). Sin GO no se toca el servidor.

## 2026-10-29 — Revisión R3: errores 500 de INV-FAST-B y dos P3 (rama `fix/r3-review-p2`)

- **Precios e ids de la propuesta:** `catalog_proposal.parse_price` / `parse_id` validan en estricto (dígitos ASCII, hasta 2 decimales, id 1..2³¹−1; sin NaN, Infinity, exponentes, booleanos ni contenedores): un valor mal formado es 400, nunca 500, en `catalog-proposal/`, `…/apply/` (`prices`, `category_id`) y en la vista previa de equipos (`branch`, `product_id`). Un id desconocido sigue siendo 404.
- **Etiquetas:** `answer()`, `summaries()` y `summaries_for_job()` devuelven el marcador de error si la lectura posterior al commit falla; el aplicar de equipos y el alta guiada ponen `label_error` a partir de él. El movimiento queda registrado y no se reintenta.
- **Serie financiera:** su prefijo no se puede cambiar (400), igual que desactivarla.
- Sin cambios: precio cero en caja y rendimiento de totales financieros (notas P3 documentadas).
## 2026-10-28 — INV-QA-E: validación integral del flujo inventario primero (rama `test/inv-qa-e`, sin PR)

- **Qué es:** `frontend/e2e/inventory-first.spec.ts` (+ `inventory-first-support.ts`), 8 pruebas seriales con navegador y API reales, sin mocks: 12 equipos pegados → «Proponer lo que falta» (nace desmarcado) → «Crear lo aprobado» → «Revisar y registrar» con confirmación → 12 equipos, 12 IMEI distintos, ningún producto por IMEI, etiquetas listas; repetir (reenvío del aplicar y la misma lista otra vez) no suma nada; «Recibir mercadería» +50 → un movimiento `purchase_entry`, un lote de 50 copias con 100 previas, y entrada manual / corrección positiva sin lote; ficha → precio/categoría/foto → «Publicar listos» sin nada marcado → sólo lo marcado sale a `/api/products/` y a la tienda (`Últimas 3 unidades` / `Agotado`, sin costo, IMEI, serie ni proveedor); aislamiento entre empresas; conciliación BranchStock = suma del Kardex; 390 px sin desborde y con foco atrapado; almacenamiento del navegador sin datos sensibles.
- **Hallazgo corregido:** a 390 px el Centro de Publicación medía 556 px: sus tablas desplazaban en un contenedor sin `relative`, y el `sr-only` de la cabecera escapaba y ensanchaba la página. Arreglo de una palabra (`relative`) en las dos tablas de `PublicationCentre.tsx` + prueba de jest.
- **Datos:** sintéticos (IMEI Luhn inventados) con una marca única por corrida (`Qae…`, sólo letras: una palabra con dígitos parecería una serie al buscar el modelo); `afterAll` borra lo marcado y desactiva la empresa auxiliar (una empresa no se borra). `E2E_KEEP=1` conserva los datos; `E2E_VERBOSE=1` imprime la limpieza.
- **Observaciones, no cambiadas:** la tienda responde 200 con «Producto no encontrado» (no 404) para un producto sin publicar; no existe API de lectura de lotes de etiquetas (LABEL-B), así que su aislamiento se prueba por los intentos de escritura y la vista previa de etiquetas.
- **Revisión de #198 (cerrada en la rama):** el ayudante de siembra/limpieza se niega a correr sin DEBUG, con servidor no local o con una base cuyo nombre no contenga `qae`/`e2e`/`test` (o no sea la que acepta `E2E_DB_OK=<nombre exacto>`); la guarda es una función pura probada con jest. El aislamiento publica un producto oculto y oculta uno publicado desde la otra empresa y exige 403/404 exactos con el estado intacto; cada negativa tiene su control positivo y revisa que el cuerpo ajeno no traiga nombre, dirección ni ids. `signIn` falla en voz alta sin la tarjeta de desarrollo salvo `E2E_ALLOW_SKIP=1`. La conciliación suma `stock_after - stock_before` (una salida lleva cantidad positiva). Catálogo que persiste a propósito: atributos Capacidad/Color y opciones 128/256/512 GB, Negro/Azul/Rojo (documentado en el encabezado del ayudante).
- **Ensayo R3:** los `getByText` de página excluyen el `<title>` (con `next dev` 16.3.8 viaja en el cuerpo y rompía el modo estricto); la guarda de la base compara `qae`/`e2e`/`test` como palabra completa (`latest_dev` se rechaza; en SQLite, el nombre del archivo); los controles que cambian estado restauran en `finally`; el producto de la empresa auxiliar lleva un código propio (`AUX…`) para que la búsqueda no coincida por subcadena con `P000001`/`P000002`. El servidor debe correr con `DEFAULT_STOREFRONT_COMPANY_SLUG=black-dog-store`: con dos empresas activas la tienda pública queda vacía en DEBUG por diseño.

## 2026-10-28 — INV-FAST-B: correcciones de la revisión de #196 (rama `feat/inv-fast-b1`)

- **IMEI:** toda variante creada exige IMEI; sólo es opcional si la persona marca «Sin IMEI» en esa variante (`without_imei`). La fila sin IMEI ya no envía ninguna pista.
- **Precio 0.00 y caja:** `build_pos_sale` (vista previa, venta y caja móvil) rechaza una línea cuyo producto no tiene precio; la vista previa de equipos avisa «Sin precio». Las ventas ya hechas se reproducen antes de fijar precios.
- **Nombres:** modelos y opciones se comparan NFC + minúsculas + espacios colapsados; un color con identificador no se propone. El panel de propuesta empieza sin nada marcado; una fila `skip` del importador es «Necesita revisión»; si no cargan las sucursales se dice y se puede reintentar.
- Vistas previas sin aplicar y ventana propuesta → aplicar: documentadas y acotadas en `docs/adr-inv-text-03.md` (adenda de la revisión).

## 2026-10-28 — INV-FAST-B: lista de WhatsApp → catálogo → equipos registrados (rama `feat/inv-fast-b1`, sin fusionar ni desplegar)

Dos tramos sobre la vista previa de texto (#142/#154), sin migraciones y sin reglas nuevas.

- **B1 — «Proponer lo que falta» (IMPLEMENTADO en rama).** `POST /api/admin/inventory/text-preview/catalog-proposal/` (`products.view`, sólo lectura) devuelve el plan de las filas sin variante: modelos, opciones (capacidad / color) y variantes que faltan, con su nombre sugerido y lo que crearía cada aprobación. `…/catalog-proposal/apply/` (`products.manage` **y** `inventory.adjust`, como el alta guiada, porque la variante se cuenta por unidad) crea **sólo lo aprobado**, en una transacción, con un candado por empresa y el plan recalculado tras el candado: repetir la aprobación no crea nada (referencias estables por nombre, no por id). `Idempotency-Key` repite la respuesta guardada en `AdminAuditLog` (misma clave con otra solicitud: 409). Escribe con los escritores del catálogo (`create_model`, `create_option`, `set_variant`, `ensure_code`, `set_serialized`). Lo creado: oculto de la web (modelo y variante), activo, por unidad, con código de producto y **precio 0.00 si la fila no sugiere uno** (el mismo valor que escribe la carga de productos; `publication_problems` lo marca `no_price` y no se publica en masa hasta fijarlo). Un color nuevo lleva una muestra gris neutra (`#9CA3AF`) para ajustar. Nunca crea atributos ni inventa nombres de fabricante; una fila sin atributo de capacidad / color único, sin capacidad, con un color de varios atributos o con un identificador en el modelo queda **sin propuesta y con su motivo**.
- **B2 — «Revisar y registrar» (IMPLEMENTADO en rama).** `POST …/text-preview/units/preview/` (`inventory.adjust`) escribe las filas del borrador como la plantilla oficial «Equipos» en memoria y corre `unit_import_services.preview_units` (mismo lector, mismas validaciones de serie / IMEI / unicidad / sucursal, mismo `BulkImportJob`); cada fila vuelve con la `key` que traía. Registrar es el aplicar oficial `…/units/import/<id>/apply/` **sin cambios** (`receive_units` sigue siendo el único escritor; devuelve `label_batches` / `label_error` de LABEL-A). La vista previa no mueve stock, Kardex ni etiquetas. En pantalla: estado por fila (borrador / listo / necesita revisión / registrado), confirmación explícita, `NextStepBar` (Etiquetas / Publicación, con los lotes de etiquetas y el aviso de `label_error`); «copiar a Excel» sigue disponible. La serie sigue siendo obligatoria y los duplicados sin serie siguen sin sumarse, pero ahora cada fila dice por qué queda fuera.
- **Decisión de privacidad:** las series e IMEI siguen sin guardarse en el navegador; ahora viajan al servidor **sólo** al pedir «Revisar y registrar», a la ruta oficial de equipos de la empresa (ADR INV-TEXT-03 §2.2 actualizado).
- **eSIM / región / RAM:** no son opciones de variante; se avisan por fila («sin reflejo en el catálogo») y no se descartan en silencio.
- **Pruebas:** `test_catalog_proposal` (34), `test_unit_receive_draft` (14), jest `inventory-catalog-proposal` y `inventory-unit-receive`.

## 2026-10-28 — ECOM-READY-D1: completar ficha y publicar desde una pantalla (rama `feat/ecom-ready-d1`, sin PR)

Primera rebanada de «completar ficha y publicar online» en Productos › Publicación e-commerce. **PARCIAL** (rama; no está en `master` ni en producción). Sin migración.

| Pieza | Estado |
|---|---|
| `GET /api/admin/products/<id>/storefront-preview/` (`products.view`, de la empresa; otra empresa = 404): la tarjeta pública (`ProductSerializer`, la misma de `/api/products/`) también si el producto está oculto, más visibilidad, disponibilidad (stock propio de la sucursal de despacho / bajo pedido / ninguna) y pendientes. Sin costo, IMEI ni serie | IMPLEMENTADO (rama) |
| Seminuevos: «Unidades ofrecidas» de la sucursal de despacho con código de etiqueta (nunca IMEI, serie ni sus últimos dígitos) y el motivo si no se ofrece («Falta el precio de este equipo») | IMPLEMENTADO (rama) |
| Filtro `ready_to_publish` en la lista y en la acción en bloque (la regla de `publication_problems` hecha consulta, con la regla de imagen de la empresa) | IMPLEMENTADO (rama) |
| Panel «Completar ficha» (precio, categoría, descripción, foto por la galería, pendientes en vivo, tarjeta del cliente, publicar/ocultar de un id con `AdminAuditLog`), «Listos para publicar» y «Publicar listos»: diálogo con TODOS los candidatos de la página (máx. 50 por lote; nombre, código, precio, categoría), ninguno marcado por defecto, «Seleccionar todos los visibles», «Publicar N»; publica por los ids marcados (nunca por filtro + conteo) | IMPLEMENTADO (rama) |
| Fotos por unidad, edición por lotes, categoría/precio masivos, tema | PENDIENTE (D2) |

Reglas que no cambian: publicar en bloque rechaza lo que tiene problemas; ocultar siempre se puede; publicado no es disponible; `imei_hint` público intacto. Revisión independiente (#197): P2-1 (publicar listos por elección explícita) y P2-2 (pruebas de trampa de foco, retorno de foco, carreras, bloqueo de scroll y almacenamiento, con mutaciones) corregidos, más P3 (empresa en la dirección de subida/detalle, tabla estable al recargar, filtro «En e-commerce» explicado). Pruebas: 32 backend (`store.test_ecom_ready_d1`) y 44 frontend (`complete-product-panel`, `admin-company-urls`); jest completo 2200 verdes.

## 2026-10-28 — INV-UX-A1: selector de producto, «Recibir mercadería» y «Siguiente paso» (rama `feat/inv-ux-a1`, sin PR)

Primera rebanada de INVENTORY-FIRST-01: cargar mercadería con los menos pasos y sin recrear fichas. **PARCIAL** (rama; no está en `master` ni en producción).

| Pieza | Estado |
|---|---|
| Búsqueda de la lista de productos por nombre, slug, **código** (SKU interno o escaneado, `ProductBarcode` activos de la propia empresa); coincidencia exacta primero (`search_exact`), `primary_code` en cada fila; sin migración ni consultas extra | IMPLEMENTADO (rama) |
| `ProductPicker` (debounce, teclado, Enter de escáner con coincidencia exacta o única) en «Registrar entrada o salida» y «Registrar equipo»; ya no hay `<select>` de 100 productos | IMPLEMENTADO (rama) |
| «Recibir mercadería» en filas y detalle de producto: equipos por serie → Equipos (`?register=1&product=`), por cantidad → Movimientos (`?receive=1&product=`, entrada por compra) | IMPLEMENTADO (rama) |
| Última sucursal usada: sólo en memoria de la página (no en `localStorage`/`sessionStorage`) | IMPLEMENTADO (rama) |
| «Siguiente paso» (Etiquetas, Publicación filtrada con `?search=`, Ver en la tienda si está publicado, «Guardar y recibir más stock»); anuncia `label_batch`/`label_batches` si el servidor los envía (LABEL-A aún no) | IMPLEMENTADO (rama) |

Notas: `Product` no tiene campo `sku`; el SKU es el código principal de `ProductBarcode`. La cantidad mostrada en el selector es el stock total de la empresa (la lista no trae stock por sucursal). El asistente de alta conserva sus enlaces y añade la barra; sus mejoras son INV-UX-A2.

## 2026-10-28 — LABEL-A: lotes de etiquetas automáticos (rama `feat/label-auto-a`, sin fusionar ni desplegar)

Backend de LABEL-AUTO-01. Migración `0159_label_batches` (aditiva; se renumera al fusionar si FIN-F entra antes).

- **Modelos:** `LabelBatch` (empresa, sucursal, `reason` auto/manual/reprint, `source_key` único por empresa, movimiento PROTECT, estado `ready/printed/void`), `LabelBatchItem` (una unidad con 1 copia, o un producto con cantidad; `needs_review` en vez de descartar) y `LabelPrintEvent` (sólo la tabla; no guarda IMEI ni serie).
- **Servicio:** `store/label_batches.py`, llamado de forma **explícita** tras cada entrada confirmada, en un punto de guardado propio que incluye las lecturas de preparación (nunca desde `create_stock_movement`). Equipos: un ítem por `StockUnit` recién recibida. Accesorios: copias = cantidad **recibida** del movimiento (no el total de la sucursal), partida en ítems de 500 como máximo (sin otro tope: ceil(cantidad/500) filas pequeñas).
- **Qué etiqueta:** sólo `purchase_entry` e `initial_stock`. `manual_entry` **no** etiqueta (los ajustes manuales positivos suelen ser correcciones o hallazgos; decisión tras la revisión de #194).
- **Transacción:** dentro de la del evento en el alta guiada, la carga masiva y el alta de producto con stock inicial. En `inventory_views`, `v1_inventory_views` y «Registrar equipos» el gancho corre **después** del commit propio del servicio: una caída entre ambos deja un movimiento sin lote, que recupera la lista derivada «pendientes sin lote» de LABEL-B (no un reintento de la petición).
- **Fallos:** se registran (`logger.exception`) y no deshacen la recepción, pero ya no son silenciosos: el servicio devuelve `FAILED` (distinto de `None`, «este movimiento no etiqueta») y la respuesta lleva `label_error: true` con un resumen de estado `error`; el replay de un registro o de una carga ya aplicada lo repite.
- **Entradas que etiquetan:** alta guiada (`registration_services.register`, no en `dry_run`), «Registrar equipos» (`stock_unit_views`), carga masiva de equipos aplicada (un lote por trabajo y sucursal, clave `auto:label:job:<trabajo>:branch:<sucursal>`), alta de producto con stock inicial (`admin_views`) y compras manuales `purchase_entry` (`inventory_views`, `v1_inventory_views`). El ajuste de inventario de `admin_views` sólo escribe `manual_entry`/`manual_exit`, así que nunca etiqueta.
- **No etiquetan (fijado por pruebas):** `manual_entry`, conciliación de stock, traslados, recuentos, devoluciones, correcciones, ofertas de proveedor, recepción bajo pedido, cambios de estado de una unidad y `dry_run`.
- **Respuestas:** las APIs de recepción devuelven `label_batch` / `label_batches` (`id`, `status`, `items`, `labels_total`, `needs_review`) y `label_error`; el replay con `Idempotency-Key` muestra el mismo lote y no crea otro.
- **Pruebas:** `store.test_label_batches` (65), con comprobaciones de mutación. Pendiente: LABEL-B (API de lectura, pestañas, PDF), LABEL-C (plantillas y logotipo), LABEL-D (BLOCKED: HARDWARE).

## 2026-10-26 — LABEL-AUTO-01: etiquetas automáticas, logotipo editable y reimpresión (auditoría hecha; sin código aún)

Orden del propietario tras cerrar R2. Auditoría dirigida sobre `master` 5a735e6 (R2 no se toca):

| Requisito | Estado |
|---|---|
| Lote automático al ingresar stock físico | PENDIENTE (ningún servicio de entrada llama a etiquetas; no hay modelo de lote) |
| Pestañas Pendientes / Manual / Reimpresión / Diseños | PARCIAL (solo la pantalla manual y los ajustes de prefijo y símbolo) |
| Logotipo editable por empresa | PARCIAL (usa el logotipo de documentos, sin logotipo propio ni congelado por lote) |
| Etiquetas personalizadas sin movimiento | PARCIAL (vista previa y PDF son de solo lectura; faltan texto libre y registro de lo impreso) |
| Diseños 30×20, 50×25, técnica | PARCIAL (constantes en `labels/layout.py`; sin plantillas por empresa) |
| Lotes, historial de reimpresión, trazabilidad | PENDIENTE |
| Impresora Advance ADV-9010N | **BLOCKED: HARDWARE** (el repositorio no trae driver, comandos ni manual; el PDF a escala real sigue siendo la vía) |
| Seguridad (`inventory.labels.print`/`.sensitive`, IMEI solo con perfil y capacidad) | IMPLEMENTADO (base) |

Partición en PR pequeños: LABEL-A (backend: `LabelBatch`, `LabelBatchItem`, `LabelPrintEvent`, ganchos en las entradas físicas), LABEL-B (API y pestañas), LABEL-C (`LabelTemplate` y logotipo propio), LABEL-D (impresora, bloqueada). Entradas que etiquetan: alta guiada, registro de equipos, carga masiva de equipos aplicada, alta de producto con stock inicial y entradas manuales de compra o ingreso. No etiquetan: conciliaciones, traslados, recuentos, devoluciones, correcciones, ofertas de proveedor ni recepciones bajo pedido. Nada se despliega ni se imprime físicamente sin GO.

## 2026-10-26 — RELEASE R2 DEPLOYED / ACCEPTED (`42eccc8`)

Producción sirve `42eccc807b07170f81c3ab55a2fcf5c79851b823` (antes R1 `6834bc2`). Migraciones `0146`–`0155` aplicadas (`0150` no existe) con `lock_timeout`; `store` termina en `0155_pos_sale_key_reservation`. No incluye finanzas (`0156`–`0158`). Estado: **`R2 DEPLOYED / ACCEPTED`**. La aceptación funcional del propietario se confirmó el 2026-10-26, después de seis verificaciones manuales satisfactorias: inicio de sesión, navegación en caja sin vender, servicio técnico, inventario y etiquetas, contabilidad y ausencia de publicación de stock ficticio. La aceptación no constituye un ensayo con cobros reales ni una comprobación de caducidad por tiempo o sesión móvil real.

- **Respaldo previo:** `backups/db-20261026-080641.sql.gz` y `evidence-20261026-080641.tar.gz`, `gzip -t` correcto y restauración comprobada en una base desechable (ya borrada). Imágenes de vuelta atrás: `blackdog-{backend,frontend}:rollback-6834bc2`.
- **Roles tras migrar:** `inventory.counts.approve`, `accounting.view/export` y `inventory.labels.print` según lo concedido por `0148`, `0149` y `0152`; ningún rol con el permiso base sin el nuevo; `inventory.labels.sensitive` sólo para el Administrador. Códigos de equipo sin asignar (`assign_unit_codes` no se ejecutó).
- **Sin cambios:** `deploy/Caddyfile` (md5 `9f0aab33…`), `.env.production`, crontab. SUNAT sin configurar y `FISCAL_ENABLED=0`; sin integraciones nuevas.
- **Pendiente fuera de la aceptación:** `assign_unit_codes --apply` (sólo con GO separado), datos de Izipay y SMTP (preflight); pedidos TEST antiguos (2 `pending_payment`) sin dinero real. No borrar datos ni mover inventario sin decisión expresa.
- **Código posterior separado:** `master` ya integra FIN-B1 (#188, `0156`/`0157`) y FIN-E (#190, `0158`), pero producción R2 **no** ejecuta estas migraciones ni expone FIN-F/FIN-B2/FIN-D. #192 permanece pendiente de gates. Desplegar finanzas requiere release propio y GO nuevo.

## 2026-10-26 — FIN-E: cuentas por cobrar (rama local `feat/finance-receivables`, NO fusionado, NO desplegado)

Rama sobre `master` 95d2993 (FIN-B1 #188 y #186 dentro). Diseño: `docs/adr-finance-obligations.md` §6. Sólo backend; la
pantalla es FIN-B2. La venta al crédito sigue **BLOCKED** y no se crea; ningún mensaje se envía (FIN-F/G).

- **IMPLEMENTADO en la rama:**
  - migración `0158_finance_receivable_origin` (aditiva y reversible: `Obligation.repair_order` OneToOne,
    `creation_reason` y tres restricciones CHECK), sin migración de datos;
  - `store/finance/receivables.py`, comando `backfill_repair_receivables`, y la extensión de `services.py`,
    `finance_views.py` y de dos puntos de `service_services.py` (gancho al aprobar la cotización y al escribir el
    historial de la orden).
- **Reparación, derivada al leer:** al aprobarse la cotización, en la misma transacción y con el orden de bloqueo
  `RepairOrder → Obligation`, se crea `Obligation(origin_type=repair, origin_key=repair:<id>)` con cliente, sucursal
  y vencimiento. Importe, pagado, saldo, crédito y estado salen de la cotización y de `RepairPayment` (las listas
  los anotan con la misma aritmética que `service_payment_summary`; una prueba compara ambas). No hay importes
  copiados ni `ObligationPayment` en una reparación: el cobro sigue siendo `record_service_payment`.
  - No existe para orden cancelada, cotización sin aprobar ni total 0. Una orden cancelada sale de los pendientes y
    el historial la muestra como `origin_cancelled` («origen cancelado»).
  - Re-cotización: `quote_review` («en revisión de cotización») con el saldo de la última revisión aprobada.
    Sobrepago: `paid`, con `credit` aparte.
  - Vencimiento: fecha local de la empresa en que la orden llega por primera vez a «Listo para recoger» (o, si no, se
    entrega) más `REPAIR_DUE_DAYS` (0 por defecto, constante documentada; **pregunta 5 del propietario sin
    responder**). Antes: sin vencimiento y nunca vencida. Una vez fijado no se mueve.
  - Si el gancho fallara, la aprobación de la cotización no se deshace (queda registrado con traza) y el comando
    lo reconstruye.
- **Cuentas por cobrar manuales:** `finance.receivables.manual` (ya en el catálogo y de asignación explícita desde
  FIN-B1), motivo obligatorio (columna `creation_reason`), cliente de la empresa, sin vínculo a reparación ni venta
  (el servidor rechaza `repair_order`, `order`, `sale`, `origin_*`…), y se rechaza (409) la que nombre la referencia de
  una reparación abierta del mismo cliente. Ajustes, castigo, anulación con motivo (no con pagos confirmados) y
  disputa usan el motor de FIN-B1.
- **Comando** `backfill_repair_receivables [--company <slug>] [--dry-run]`: idempotente, por empresa, rellena también el
  vencimiento desde el historial.
- Lista, detalle y totales de `/api/admin/finance/…` incluyen ya las reparaciones (cliente, reparación, crédito);
  los totales siguen por moneda; empresa y sucursal se filtran en cada consulta.
- **Pruebas:** `test_finance_receivables.py`, `_manual.py`, `_backfill.py` (la clase `LocksTest`, con hilos, va en
  `flushing`). Una prueba de FIN-B1 que fabricaba una fila `repair` falsa (404) pasó a comprobar que la base de
  datos la rechaza.

## 2026-10-25 — FIN-B1: pagos fijos y obligaciones, núcleo de backend (rama local, NO fusionado, NO desplegado)

Rama `feat/finance-core`. Diseño: `docs/adr-finance-obligations.md` (#185), con los valores por defecto provisionales de
§2. Sólo backend; la pantalla es FIN-B2.

- **IMPLEMENTADO en la rama:**
  - modelos `FinanceCategory`, `RecurringObligationRule`, `RulePause`, `Obligation` (con «en disputa»),
    `ObligationPayment` y `ObligationAdjustment`;
  - migraciones `0156_finance_core` y `0157_finance_capabilities`, con numeración provisional que se renumera al
    fusionar.
- **Calendario calculado** desde el ancla y el índice: el día 31 cae el 28 o 29 en febrero y vuelve al 31; también
  trimestral, anual y semanal. Un período existe mientras venza en `end_date` o antes. Por defecto, una regla genera
  desde el primer período que vence hoy o después; los anteriores sólo si se piden, y queda auditado.
- **Generación idempotente:** la regla se bloquea y la clave (regla, índice) es única; dos procesos dan un solo
  período. Se generan los que vencen en los próximos 35 días; el comando `generate_finance_obligations` corre cada
  hora en `deploy/crontab.example`.
- **Pausa por intervalos, sin relleno al reanudar. Pausar no anula nada.** Un período generado, sin pagos ni ajustes, que
  vence dentro de la pausa queda «En pausa» por estado derivado (filtro `state=paused`, fuera de los totales, con su
  historial). Lo vencido antes de la pausa, o con pagos o ajustes, sigue debiéndose. Las fechas son las de la empresa. Si se reanuda antes, o si se incluye a mano con «Generar este
  período», vuelve a deberse. Al **terminar** la regla se anulan como «nunca llegó a deberse», con auditoría, sólo los
  períodos que todavía no vencen, es decir, los que vencen después del fin y de hoy. Lo ya vencido sólo se anula con
  `finance.void`.
- Una referencia como el CCI (20 dígitos) es válida; sólo se rechaza un número de tarjeta (13–19 dígitos que pasan
  Luhn), con 400. Tampoco se admiten importes con más de dos decimales: se rechazan y no se redondean.
- **Saldo derivado y libro sólo de altas:**
  - pagos parciales, sin sobrepago;
  - reversión con motivo que reabre;
  - ajustes con motivo y el importe variable de un solo período;
  - anulación sólo sin pagos confirmados;
  - disputa con motivo.

  Todo bloquea primero la obligación, y la clave de idempotencia incluye la obligación.
- **Fechas y totales:** estados derivados en la fecha local de la empresa; totales por moneda, sin sumar PEN y USD.
- **Capacidades `finance.*` (12):** la migración concede `view`, `manage` y `payments.record` a los roles con
  `company.manage`. Las otras nueve son de asignación explícita y el preset Administrador de las empresas nuevas no
  las incluye.
- **API:** `/api/admin/finance/…` (categorías, reglas, obligaciones, pagos, ajustes, anulación, disputa y resumen).
  Otra empresa ⇒ 404; otra sucursal ⇒ 404; una obligación general exige alcance de toda la empresa.

## 2026-10-25 — FIN-H1: integridad del cobro de reparaciones (PR en borrador, NO fusionado, NO desplegado)

Rama `fix/repair-reversal-lock`. Hallazgos de la auditoría de FINANCE-OBLIGATIONS-01 (`docs/adr-finance-obligations.md`, #185). Sin migraciones.
- **H-1:** `reverse_service_payment` bloquea ahora la `RepairOrder` antes del pago (mismo orden que la entrega y el registro). Antes, una reversión podía sellarse en medio de una entrega que ya había leído «pagado»: con «exigir pago antes de entregar» activado, el equipo salía con saldo.
- **Pagos perdidos en el panel:** la clave de idempotencia se guardaba por «orden:importe:medio:referencia» toda la sesión. Dos pagos reales idénticos (dos S/ 100 en efectivo sin referencia) usaban la misma clave, el servidor respondía el segundo como repetición del primero y **el segundo nunca se registraba**. Lo mismo pasaba con el consumo de repuestos. Ahora hay una clave por intento (`createAttemptKeys`, aleatoria por `crypto`): se conserva en los reintentos del mismo intento y se descarta tras el éxito.
- **Alcance de la clave:** la huella del pago y la de la entrega incluyen la orden. Una clave usada en otra reparación de la misma empresa es un conflicto (409), no la repetición de lo de otra orden. Las filas anteriores se siguen aceptando como repetición en su propia orden.
- H-2: corregido el comentario que decía que se puede cobrar un depósito antes de cotizar (el código lo rechaza).

## 2026-10-25 — AUTH-C: aviso de sesión e inactividad en el navegador (PR en borrador sobre AUTH-B, NO fusionado)

Rama `feat/auth-session-frontend`, apilada sobre `feat/auth-session-idle` (#181): se fusionan una tras otra, nunca
AUTH-B sola. Diseño: `docs/adr-auth-sessions.md` §4 y §2.10.

- **IMPLEMENTADO en la rama:** `X-Session-Activity` sólo en escrituras o lecturas pedidas por una persona y sólo
  segundos después de una pulsación real (`event.isTrusted` / `navigator.userActivation`): ningún temporizador,
  sondeo, foco, efecto al montar ni sincronización de la URL mantiene viva una sesión. `session_expired` o
  `X-Session-Expired` terminan la sesión en todas las pestañas y nada la renueva hasta un nuevo inicio de sesión.
- Aviso a los 25 min (la última sexta parte) con cuenta atrás del servidor, «Continuar sesión» (keepalive) y «Cerrar
  sesión»; a cero se oculta la pantalla, se pregunta al servidor y lo interno va al login con el motivo (inactividad o
  tope de 8 h). `/admin` va `no-store` y la bfcache se oculta hasta que el servidor responde.
- Checkout: antes de crear el pedido pregunta si la sesión sigue; si no, se detiene y pregunta (nunca reenvía solo).
  Caja: guarda sólo `{clave, huella de la cesta, hora}` de la venta en curso y, al volver a entrar, consulta por clave
  (`GET /api/admin/pos/sales/by-key/`, sólo lectura) y no deja cobrar hasta que la persona confirma.
- Validaciones del propietario (2026-10-25): una respuesta anterior a un nuevo inicio de sesión no puede cerrar la
  sesión nueva (época de petición; aviso «started» entre pestañas, también desde el login); clave de caja sólo de
  `crypto` (sin ella no se cobra); la venta en curso se resuelve con la consulta o con la decisión «no se cobró» que
  registra el servidor (`POST /api/admin/pos/sales/by-key/decision/`, 409 si la venta existe); el checkout iniciado
  con sesión envía `signed_in` y el servidor lo rechaza sin sesión en vez de crear un pedido de invitado; el
  almacenamiento del navegador pasa por un único módulo con sus claves listadas (ESLint + prueba de fuente).
- Revisión de #184: «no se cobró» **reserva la clave** (una venta posterior con ella responde 409 `key_reserved`;
  la reserva vive en `PosSaleKeyReservation`, migración `0155`, única por empresa y clave; venta y decisión comparten un bloqueo consultivo de PostgreSQL y gana una sola; la auditoría se sigue escribiendo); la generación del
  inicio de sesión se comparte entre pestañas y un «terminó» más viejo se ignora; el vigilante sólo da por terminada
  la sesión con `session_expired`.
- Playwright contra el backend real (inactividad de 60 s), Chromium y WebKit: aviso, continuar, caducidad, dos
  pestañas, respuesta tardía de la sesión anterior y venta de caja sin duplicar.

## 2026-10-25 — AUTH-B: caducidad de la sesión web por inactividad (PR en borrador, NO fusionado, NO desplegado)

Rama `feat/auth-session-idle`. Diseño: `docs/adr-auth-sessions.md` (PR #180), con los valores por defecto
provisionales de §12.1 y los cambios de la revisión independiente (§2.10). Sólo backend.

- **IMPLEMENTADO en la rama (PENDIENTE de fusionar):** `AuthSession` (migración `0154_auth_session`, tras la `0153`
  fiscal de #179), una fila por navegador con sesión; su `sid` va en el refresh y en el
  access y sobrevive a la rotación. `CookieJWTAuthentication` la consulta en cada petición (sustituye a la consulta
  del usuario). 30 min sin actividad real ⇒ sesión terminada; 8 h para personal (unión de membresías, master,
  puente heredado y roles heredados), 7 días para clientes, sin deslizar; endurecimiento inmediato al ganar una
  membresía o un rol de personal.
- Actividad = `X-Session-Activity: 1` con CSRF válido (también en GET), registrada después de la respuesta y sólo
  si fue 2xx/3xx, como mucho cada 30 s; la renovación, el logout y `GET /api/auth/session/` nunca cuentan.
  `POST /api/auth/session/keepalive/` es «Continuar sesión».
- Sesión muerta ⇒ lecturas como invitado y cookies borradas; escrituras 401 `session_expired` (el checkout incluido),
  salvo login, registro, carrito, cupón, cotización y la propia renovación. Un access caducado de una sesión viva
  sigue en 401 para renovar (salvo en las entradas: login, CSRF y renovación, donde es invitado). Toda respuesta a
  una sesión muerta lleva `X-Session-Expired: 1`, la única señal legible (las cookies son HttpOnly).
- Renovación: bloqueo de la fila y lista negra preguntada otra vez bajo el bloqueo (dos renovaciones con el mismo
  refresh ya no ganan las dos). Logout, cambio y restablecimiento de contraseña y cuenta desactivada terminan la
  sesión. `sid` separa los canales: un token web no sirve en V1 ni un token V1 en la cookie.
- **Despliegue: BLOCKED (GO del propietario).** Al desplegar, todas las sesiones web abiertas caen una vez (P4 del
  ADR). AUTH-B no se despliega sin AUTH-C: el frontend actual no envía la señal de actividad y toda sesión caería a
  los 30 min del inicio aunque se trabaje.
- Fuera de esta fase (AUTH-D): la regla de autoridad del correo de Google (H-5) y el uso único del `nonce` de Google
  en la base (H-3).

## 2026-10-23 — RELEASE R1 DESPLEGADO (`6834bc2`) — R1 DEPLOYED / VERIFIED (smoke) · PENDING OWNER ACCEPTANCE

Autorización del propietario para el SHA exacto `6834bc28a78fb496a8356e24d6a99b1dbb637c84`; producción de
partida `6daf9ae`. Ejecutado el 2026-10-23 (~14:40–14:50 UTC):
1. Preflight: servidor `ip-172-26-14-2`, `6daf9ae`, 4 contenedores sanos, `ops_status` todo OK (sin pagos,
   pedidos ni apartados pendientes; Izipay TEST; SUNAT sin configurar), 59 GB libres.
2. Copia `db-20261023-094219` + evidencias; `Caddyfile` local (md5 `9f0aab33…`), `crontab` y md5 del env
   guardados en `backups/*.before-r1-20261023-094219`. Imágenes `rollback-6daf9ae` etiquetadas.
3. Checkout `6834bc2` (el `Caddyfile` local se conserva: no cambia en el código), imágenes construidas con
   la tienda sirviendo.
4. Ensayo con la imagen nueva sobre esa copia (PostgreSQL desechable, red interna): `0142`/`0143` con la
   imagen anterior funcionando encima, `0144`/`0145`, vuelta a `0143`, ida; esquema idéntico (diferencia
   sólo en las claves `\restrict` de `pg_dump`); conteos iguales. Primer intento abortado sin efectos (al
   `docker run` le faltaba el entorno de compose; se resolvió con el entorno de `compose config`).
5. Producción: `migrate store 0143` con `6daf9ae` sirviendo → `up -d` backend y frontend nuevos (sanos) →
   `migrate` (`0144`, `0145`). `makemigrations --check` y `check` limpios.
6. Verificación: `healthcheck.sh` y `ops_status` todo OK; `INVENTORY_AI_ENABLED=False`, `FISCAL_ENABLED=False`,
   `_PROVIDERS = {}`; conteos iguales a la copia (2 productos, 2 modelos, 7 pedidos, 0 ofertas, 1 equipo);
   tienda, `/product`, `/modelo/iphone-17-pro`, API pública y pantallas del panel en 200; API de
   administración sin sesión 401; el build servido contiene «Gestionar variantes», «Continuar al importador
   oficial» y «Generar borrador»; sin errores en los registros; `Caddyfile`, `crontab` y env sin cambios.
No se hizo ninguna escritura sobre datos comerciales. Aceptación funcional: `docs/acceptance-r1.md`
(PENDING OWNER ACCEPTANCE; antes de las variantes, crear atributos y opciones: sección B0).

## 2026-10-23 — Checkpoint de integración (master `fa9db72`, NO desplegado; producción sigue en `6daf9ae`)

| PR | Fase | Estado | SHA de integración |
|---|---|---|---|
| #153 | CATALOG-EDITOR-FIX-01 | MERGED · TESTED (CI 8/8, Playwright 4/4 Chromium y 4/4 WebKit, revisión GO) | `29fd780` |
| #148 | INV-AI-01 | MERGED · TESTED (CI 8/8, auditoría GO; `_PROVIDERS = {}`, IA apagada) | `b593148` |
| #154 | INV-TEXT-03 | MERGED · TESTED (CI 8/8, revisión GO sin P0/P1/P2) | `fa9db72` |
| #156 | INV-TEXT-04 | MERGED · TESTED (CI 8/8, revisión GO; P3 corregidos) | `94d1f3f` |
| #155 | TEST-FIXTURE-SEQ-01 | MERGED · TESTED (CI 7/7 backend, revisión GO) | `1c3db64` |
| #158 · #159 · #160 | Guía de aceptación R1 · cierre de deuda de pruebas · ensayo local de migraciones R1 | MERGED (docs) | `ad4ace9` · `20a8618` · `b3da8f7` |

**INV-TEXT-03 (#154):** de la lista de WhatsApp revisada a un BORRADOR. Ofertas: ensayo en seco del importador
oficial (`supplier_offer_import.preview` sin cambios, dentro de una transacción que siempre se revierte; sin
filas, trabajos, auditorías ni efectos externos; deja huecos en las secuencias de ids). Stock propio: TSV en el
navegador; IMEI y series no salen de él. `products.manage` como el preview oficial; lista completa sólo con
alcance de toda la empresa (403); otra empresa, 404. Sin botón de aplicar. ADR `docs/adr-inv-text-03.md`.
**Deuda de pruebas (preexistente):** `C15InitialRaceTest` y `M12BConcurrencyTest` fallan solas en una base recién
migrada (`reset_sequences=True` frente a la empresa pk 1 que crean las migraciones 0019/0022); en CI pasan por
el orden. Corregido en #155 sin desactivar pruebas: las cinco clases afectadas pasan solas y en la suite.
**INV-TEXT-04 (#156):** «Continuar al importador oficial» abre el importador oficial de ofertas con el libro
ensayado ya cargado y la elección de lista completa; sólo su «Aplicar», con sus confirmaciones, escribe. En
prueba local con backend real: 0 ofertas tras la vista previa, 1 tras aplicar.
**Ensayo local de migraciones R1 (#160):** código `6daf9ae` sobre `0142`/`0143` sigue funcionando; `0144`
corrige lo que escribe entretanto; vuelta atrás a `0143` y de nuevo adelante; esquema final idéntico al de
una base nueva (`docs/release-r1-rehearsal.md`).
**Seminuevos externos (ADR #150, Decisión 2, D3/D4):** PENDIENTE; plan en `feat/inv-used-ext-01` (migración
`0146`), fuera del lanzamiento R1. BLOCKED por decisión del propietario: sustitución legítima de un equipo
distinto (B1) y tratamiento fiscal de IMEI de equipos externos (B2).

## 2026-10-23 — INV-AI-01 autorizado para integrar (#148, registro de proveedores vacío, NO desplegado)

El propietario autorizó fusionar el adaptador con `_PROVIDERS = {}`, `INVENTORY_AI_ENABLED=false`, sin
claves ni llamadas externas, tras auditoría independiente GO en `e4d36ac` (sin P0/P1): prueba de punta a
punta reconocedor #142 → petición estructurada con datos ficticios (nada sensible llega al proveedor
simulado), `item_from_preview` resiste 21 candidatos hostiles, ninguna ruta de producción llama a
`propose`. Aprobó la excepción de AGENTS.md §2 sólo para vocabularios técnicos cerrados de varios
fabricantes (ADR §6). Migración `0145_inventory_ai_usage` tras `0144`. **INV-AI-02 (proveedor real):
NO-GO** hasta probar la ruta HTTP con `clean()` del servidor, nueva auditoría y autorización específica.

## 2026-10-22 — INV-AI-01 (rama `feat/inv-ai-01`, #148, borrador, NO-GO del propietario hasta la auditoría, NO desplegado)

Migración `0145_inventory_ai_usage` (aditiva; renumerada desde `0143` tras integrarse #151). Puerta del adaptador de IA: redacción de identificadores,
respuesta de forma fija, cuotas, presupuesto mensual y cortacircuitos; sin proveedor real ni clave, no se
envía nada. DEC-INV-AI-01. Aún no hay pantalla que lo use: la vista previa de texto (#142) es local.

Arquitectura decidida por el propietario (2026-10-22): la IA no recibe texto libre; sólo una representación
estructurada, mínima y validada por el reconocedor local (ADR `docs/adr-inv-ai-structured.md`). Contrato
implementado: `inventory_ai_payload.build_request`/`validate_answer` e `inventory_ai.propose`, que sólo acepta
un `StructuredRequest`; la ruta de texto libre se eliminó. NO-GO del propietario para cualquier proveedor
externo; sin integrar hasta revisión independiente GO. **Numeración:** #151 entró antes (`b25ef1d`); esta migración pasó a
`0145_inventory_ai_usage`, después de `0144_supplier_offer_confirmed_has_quantity`.

## 2026-10-22 — CATALOG-EDITOR-FIX-01 (rama `fix/catalog-model-variant-editor-ux`, NO desplegado)

El propietario no podía editar modelos ni variantes en producción (`6daf9ae`, #137 desplegado).
**Causa raíz confirmada:** en los registros de producción (sólo lectura), el propietario abrió el listado
de modelos cuatro veces el 22/10 (18:38–18:48) y **nunca** pidió el detalle de un modelo ni guardó nada.
El listado no tenía acciones visibles y el nombre (único enlace al editor) parecía texto. Además, la
empresa no tiene atributos: el editor de variante no ofrecía capacidad ni color y no decía por qué.
Datos productivos leídos sin modificar: «iPhone 17 Pro» con una variante seminuevo sin opciones; «Nuevos»
es un modelo vacío.
Cambios: columna «Acciones» (Ver detalles · Editar modelo · Gestionar variantes); «Editar modelo» con
«Guardar cambios»/«Cancelar», precargado, y confirmación al cambiar la dirección de un modelo publicado;
variantes con columna «Tienda» y aviso con enlace a «Atributos y opciones» si no hay atributos; la
variante se guarda en UNA operación (modelo, línea, opciones, precio y publicación juntos o nada),
DEC-CATALOG-EDITOR-FIX-01. Sin migraciones. Aceptación funcional de #137 sigue pendiente del propietario.

## 2026-10-22 — INV-TEXT-02 (rama `feat/inv-safe-text-preview-01`, #142, borrador, NO desplegado)

Sin migraciones. El reconocedor local de #142 lee listas reales por etapas
(`inventory-text-stages.ts`): limpieza conservadora de WhatsApp, segmentación, equipo o accesorio,
atributos por significado (capacidad con o sin GB, RAM, SIM, región LL/A·ZA/A, vatios, longitud,
generación, color), costo = un único importe o «Costo:» explícito (dos o más: vacío y aviso), duplicados
por variante completa, y cada línea no reconocida con su motivo. Revisión editable: línea, modelo,
capacidad, color y costo (con `costs.view`) corregibles, texto original visible con IMEI enmascarado, y
conciliación con las variantes reales por `POST /api/admin/inventory/text-preview/match/` (sólo lectura,
`products.view`; viajan sólo modelo, capacidad, color, tipo y línea; costos e identificadores = 400). Sigue
siendo vista previa: sin escrituras, cantidad desconocida, nada se aplica.

## 2026-10-21 — INV-TEXT-01 (rama feat/inv-safe-text-preview-01; NO MERGEADO, NO DESPLEGADO)

- Vista previa local de texto de WhatsApp montada en Gestión masiva de inventario; solo en navegador, sin red, sin IA API, sin stock/precios/comprobantes escritos.
- Clasificación declarada nuevo/seminuevo/accesorio, origen propio/proveedor, extracción orientativa de características, comprobación Luhn, detección conservadora de repetidos y cantidad siempre NO CONFIRMADA.
- La propuesta conserva modo minucioso existente; no incorpora importación de lotes, IA remota, exportación adicional ni autocompletado IMEI en formularios: esos puntos están PROPUESTOS en docs/inventory-ai-safe-rollout.md.
- Archivos: frontend/app/admin/lib/inventory-text-preview.ts; frontend/app/admin/components/InventoryTextPreview.tsx; frontend/app/admin/components/BulkInventoryCentre.tsx; frontend/__tests__/inventory-text-preview.test.ts; docs/inventory-ai-safe-rollout.md.
- Migraciones: ninguna. Tests añadidos (ejecutados después en INV-TEXT-02: Jest, tsc, lint y CI en verde); baseline real de repo no ejecutable en este entorno (sin clone). GitHub no devolvió checks del commit base. PR borrador, revisión y CI obligatorios antes de merge.

## 2026-10-22 — INV-SNAPSHOT-01 integrado (#151, en master `b25ef1d`, NO desplegado)

Integrado tras CI 8/8 en `05e28e0` y revisión independiente GO (dos rondas: corte por lista truncada
recalculado bajo bloqueo, edición manual sin confirmación silenciosa, restricción separada en `0144`,
confirmación explícita y su reinicio con cantidad en blanco probados). Ensayo de migraciones: adelante,
atrás a `0142` y adelante en dos pasos. Migraciones en master, sin aplicar en producción: `0143_supplier_offer_availability_confirmed` (campo y
relleno) y `0144_supplier_offer_confirmed_has_quantity` (restricción). Despliegue en dos pasos según
`docs/NEXT_ACTION.md`; producción (`6daf9ae`)
NO-GO hasta el GO del propietario para esa versión. #148 renumeró su migración a `0145_inventory_ai_usage`.

## 2026-10-22 — INV-SNAPSHOT-01 (rama `feat/inv-snapshot-01`, NO desplegado)

Migraciones `0143_supplier_offer_availability_confirmed` (campo y relleno) y `0144_supplier_offer_confirmed_has_quantity`
(restricción, se aplica después de reiniciar con el código nuevo). Lista completa de un
proveedor en la carga semanal, con confirmación del número de ofertas ausentes a desactivar y de que la lista
está completa; las programadas no cambian; las ausentes con ventas siguen sus compromisos. Disponibilidad no
confirmada como estado explícito. DEC-INV-SNAPSHOT-01. **Numeración:** #148 propone `0143_inventory_ai_usage`
(sin aplicar en ninguna parte); si esta entra antes, #148 pasa a `0145`.

## 2026-10-22 — ADR listas completas y seminuevos externos (#150, documentación, NO implementado)

`docs/adr-inv-snapshot-external-used.md` con las decisiones del propietario D1–D4: las ofertas programadas no
se desactivan por ausencia; las vigentes ausentes dejan de venderse sin tocar compromisos, pagos ni
reembolsos; un seminuevo externo sólo publica datos comerciales; una discrepancia de IMEI/serie al recibir
bloquea y se revisa, nunca se sustituye en silencio. Disponibilidad no confirmada como estado explícito
(`availability_confirmed`). Implementación en una rama aparte; venta bajo pedido de seminuevos externos y
fiscal, sin cambios.

**Deuda fiscal registrada (aparte de #149, sin tocar inventario):** un intento queda abierto si el proveedor
falla fuera del transporte (reenviable a los 10 minutos sin consultar el CDR); un timeout incierto se reenvía
sin reconciliar antes; una baja en curso no bloquea el envío individual. Facturación sigue deshabilitada en
producción.

## 2026-10-22 — FISCAL-DOUBLE-SUBMIT (#149, en master `97c2dd0`, NO desplegado)

Sin migraciones. Un comprobante no se vuelve a transmitir a SUNAT si un segundo envío llega justo después de
la respuesta del primero (DEC-FISCAL-DOUBLE-SUBMIT-01). Era la causa de la falla intermitente de
`C22A1ConcurrencyTest` en CI de #142; nueva prueba determinista `test_fiscal_double_submit`. Quedan
pendientes aparte (DEC-FISCAL-DOUBLE-SUBMIT-01): excepción del proveedor fuera del transporte, reenvío tras
un timeout incierto sin reconciliar, y una baja en curso que no bloquea el envío.

## 2026-10-22 — INV-EXP-02 (#146, en master `fb7fcee`, NO desplegado)

Sin migraciones. «Reporte integral»: un Excel de consulta con «Stock propio», «Equipos» y «Disponibilidad de
proveedores» en hojas separadas; nada se suma entre hojas; cantidad no informada = «Desconocida»; «Se puede
vender» con la regla de la tienda (`valid_offer_q`); costo pactado sólo con `costs.view`; las ofertas son de
toda la empresa, el filtro de sucursal acota stock y equipos.

## 2026-10-22 — INV-ID-01 (#147, en master `c1c0ad9`, NO desplegado)

Sólo frontend. Con exactamente 14 dígitos de IMEI se ofrece el decimoquinto (Luhn) mostrando el número
completo, y se completa sólo si la persona lo pide; con 15 sólo se valida, nunca se cambia el último. En la
recepción de proveedor y el registro de seminuevos. El backend (`device_identity`) sigue siendo la
autoridad; Luhn no prueba que el IMEI sea de ese equipo.

## 2026-10-22 — INV-EXP-01 (#145, en master `5474c52`, NO desplegado)

Sin migraciones. Exportaciones de inventario con filtro «Línea»: todo, solo nuevos, solo seminuevos,
nuevos y seminuevos, solo accesorios (`line=new,used,accessory`). Un equipo pertenece a un modelo o va por
serie; lo demás de la línea nueva es accesorio. Sólo elige filas: los archivos para volver a cargar
conservan sus columnas.

## 2026-10-22 — INV-SWITCH-01 (#144, en master `b54ca45`, NO desplegado)

Migración `0142_inventory_ai_settings` (aditiva). Interruptor de IA: global `INVENTORY_AI_ENABLED=false`,
por empresa en Configuración › «Inventario · Inteligencia artificial», y por importación («Usar IA en esta
importación» en la lista semanal). Sin proveedor de IA: nunca se envía nada; la vista previa dice por qué
no se usó (p. ej. «IA no configurada»). Inventario con «Modo rápido» (tareas del día, enlaces a las
pantallas existentes) y «Modo avanzado» (el tablero de siempre). DEC-INV-SWITCH-01.

## 2026-10-22 — CANCEL-CROSSED-PAYMENT (#143, en master `0d484a0`, NO desplegado)

Sin migraciones. Cancelar un pedido envía el modo que se vio; si llegó un pago entre medio, 409
`order_changed` y nada escrito (DEC-CANCEL-CROSSED-PAYMENT-01). Corrige la prueba de carrera que fallaba de
forma intermitente en CI (#142 shard 6/6, `'paid' != 'duplicate'`): era un hueco real, no del PR #142.

## 2026-10-22 — Desplegado #137 + #138 + #139 + #140 (`acf20fc` → `6daf9ae`, 0140–0141)

Autorizado por el propietario. Migración 2026-10-22 03:59 UTC (22:59 Lima del 21) con
`lock_timeout=5000`/`statement_timeout=300000`; servicios arriba a las 04:00 UTC.
- Preflight: identidad (sa-east-1, clave de host conocida), 17 OK, Caddyfile md5 `9f0aab332b6b`
  intacto, 63 GB libres, 0 líneas al pase, 0 ofertas, 2 pagos `pending` de ~10 días (pedidos sin
  pagar, no se tocaron) y 1 reembolso pendiente (no se tocó).
- Copia `db-20261021-224936` (`gzip -t` OK) restaurada en un PostgreSQL desechable: recuentos
  iguales a producción; 0140/0141 ida, vuelta a 0139 (esquema idéntico), ida (idéntico); huella de
  montos y cantidades igual en todos los pasos; imagen `rollback-acf20fc` funciona sobre el esquema
  nuevo.
- Imágenes de vuelta atrás `blackdog-{backend,frontend}:rollback-acf20fc` = las que corrían.
  Respaldos `backups/Caddyfile.before-6daf9ae` y `backups/crontab.before-6daf9ae`.
- El primer build del frontend falló al descargar Google Fonts; se repitió sin cambios y pasó.
- Después: 17 OK, recuentos iguales, crontab igual, sin errores; smoke de sólo lectura (catálogo
  con reglas de edición, proveedores, plantilla, alertas, pedidos; otra empresa 403, anónimo 401,
  liquidación sólo con costos; sin escrituras). El editor de variantes está en el frontend servido.
- Pendiente: aceptación del propietario (editor #137 con guardado y persistencia, lista semanal,
  agotado/bajo pedido en tienda, compra al pase con Izipay TEST, recepción con IMEI, margen).
  Vuelta atrás sólo con las imágenes y sólo sin datos nuevos de proveedores o costos.

## 2026-10-21 — D3: una falla del proveedor no libera disponibilidad (#140, desplegado el 2026-10-22)

Sin migraciones. Decisión del propietario D3 (en DEC-SUPPLIER-WEEKLY-01). La causa se lee del
pedido: marcar «No se pudo abastecer» en un pedido pagado es una falla del proveedor y resuelve el
compromiso sin aumentar lo disponible (comprometido y confirmado bajan lo mismo); cancelar el
pedido (o marcar la falla de uno ya cancelado o reembolsado) es una liberación ordinaria y devuelve
lo disponible una sola vez. Nunca negativo ni dos veces. 9 pruebas nuevas (`test_supply_failure`,
con carrera falla/pago).

## 2026-10-21 — D1/D2: cantidad neta semanal y margen realizado con costo real (#139 en `master` `1b3e093`, NO desplegado)

Desde `master` `a9dfd00`. Migración `0141_orderitem_received_cost` (aditiva, columnas nulas).
- **D1:** la cantidad de la lista semanal es la disponibilidad neta del proveedor a la fecha de
  corte: al actualizar, confirmado = comprometido actual + cantidad del archivo (disponible =
  archivo); nueva oferta = archivo; 0 = agotada. Mismo archivo otra vez: sin cambios.
- **D2:** margen estimado con el costo acordado (instantánea de la venta, nunca reescrita);
  margen realizado con el costo real registrado al recibir (`OrderItem.received_unit_cost`). Sin
  costo real (no recibido, recibido sin `costs.view` o antes de este cambio) = «costo real
  pendiente», aparte y nunca como realizado; `costs.view` lo registra después
  (`POST …/supply/<línea>/real-cost/`), sin tocar Kardex ni costo promedio.

## 2026-10-21 — SUPPLIER-DEVICE-FLOW-02 (#138 en `master` `a9dfd00`, NO desplegado)

Desde `master` `f3f6c29` (con #137). Migración `0140_supplier_product_ref` (aditiva). Decisiones:
DEC-SUPPLIER-WEEKLY-01 y la sección de recepción en 05.
- **Ya IMPLEMENTADO antes (se reutilizó):** asistente con cuatro tipos (nuevo propio, al pase,
  seminuevo, accesorio); seminuevos por unidad; ofertas sin IMEI ni stock; venta bajo pedido con
  Izipay, revalidación y `to_confirm`; recepción `receive_line`; consulta de disponibilidad.
- **Implementado ahora:** lista semanal **parcial** (sólo cambian las filas del archivo; las
  ausentes quedan intactas; cantidad 0 = agotada), diferencias antes/después, decisión explícita y
  auditada del precio comercial, vista previa obsoleta rechazada, códigos de proveedor reutilizables,
  una oferta por proveedor y producto sin ventanas solapadas (la lista de la semana siguiente nunca
  detiene la vigente). Recepción rápida: datos precargados, escáner (Enter al siguiente),
  observación, costo real junto al acordado (sólo `costs.view`), repetición = 409, rechazada con
  devolución abierta. Alertas operativas por empresa en el tablero. «Agotado» visible y no
  comprable en la tienda. «Vender en caja» desde disponibilidad. IMEI 2 en seminuevos.
- **Fiscal:** la boleta/factura no espera a la recepción (contrato actual: pedido pagado).
- Decisiones D1/D2 del propietario aplicadas en la corrección siguiente.
- Pruebas: suite completa 7945 OK (antes de las correcciones de la revisión); Jest 1727;
  `next build`; Playwright 101/101. Revisión independiente: NO-GO (oferta solapada desde el
  asistente; la lista de la semana siguiente detenía la vigente; solape al aplicar), corregido.

## 2026-10-20 — CATALOG-VARIANTS-UX + auditoría de módulos (#137 en `master` `f3f6c29`, NO desplegado)

Desde `master` `50e7afe`. Sin migraciones. Decisión **DEC-CATALOG-VARIANTS-UX-01**.
- **IMPLEMENTADO:** «Editar variante» en cada fila del modelo (modelo, línea, opciones, precio,
  publicación) con reglas por historial; «Quitar del modelo» con la misma regla; catálogo de
  módulos corregido; tablero con «Herramientas operativas» y «En desarrollo» aparte.
- Sigue PENDIENTE de verdad: cotizaciones, caja (sesiones, movimientos, caja chica), cuentas por
  cobrar, órdenes de compra y recepciones de compra, cuentas por pagar (PAYABLES-01), garantías,
  reportes por técnico. PARCIAL: equipos de clientes, facturación (resúmenes diarios y bajas sin
  pantalla).
- Pruebas: 19 en `test_variant_edit` (mutación 12/13, la restante equivalente); suite completa
  7853 OK sobre `e11702d`; focal 357 OK al final; Jest 1682; `next build`; Playwright 24/24.
  Revisión independiente: NO-GO (quitar y volver a ubicar saltaba la regla), corregido en
  `bb35a74`; segunda pasada GO con dos P2 (checkouts abandonados, productos sueltos usados)
  corregidos en `c529792`.

## 2026-10-20 — ORDER-RETURN-01: verificación automática; aceptación funcional PENDIENTE

Estado: **IMPLEMENTADO y DESPLEGADO** (última comprobación por SSH, 2026-10-19: `acf20fc`, `0139`
aplicada, 17 OK). **Aceptación funcional del propietario: PENDIENTE** (`docs/NEXT_ACTION.md`).
- Verificación automática (evidencia técnica, no aceptación): 323 pruebas OK sobre `1448a5d`
  (R1–R9) y 6 nuevas en `test_order_return_amounts`. Una venta de S/ 5,000 con S/ 500 de
  descuento comercial (cobrado S/ 4,500) reembolsa S/ 4,500; con S/ 100 descontados por la
  devolución, S/ 4,400; S/ 4,000 se rechaza. El descuento comercial nunca se resta dos veces
  (mutación que lo resta otra vez: detectada).
- **Verificación de producción pendiente:** el 2026-10-20 el SSH no respondió desde la IP del
  equipo de trabajo; el sitio respondía 200 por HTTPS. No es una caída del servidor; no se tocó el
  firewall. Repetir SHA, migraciones y salud cuando vuelva el acceso.

## 2026-10-19 — ORDER-RETURN-01 fase 1 desplegada en producción (#134)

**Producción en `acf20fc`** desde `055cf0d`, el 2026-10-19 (noche, Lima). Migración `0139` aplicada
con `lock_timeout` y `statement_timeout`.
- Antes: copia `20261019-192121` (`gzip -t` OK) restaurada en una base desechable: `0139` de ida en
  6 s, vuelta a `0138` con esquema idéntico, reaplicación idéntica; la imagen anterior
  (`rollback-055cf0d`) funciona sobre el esquema nuevo. Caddyfile respaldado
  (`backups/Caddyfile.before-134`) y sin cambios. Pagos pendientes: 2 intentos de hace casi 8 días.
- Después: `deploy/healthcheck.sh` 17 OK; recuentos iguales (6 pedidos, 4 cancelaciones, 3
  reembolsos pendientes, 10 movimientos); sin errores en el backend.
- Smoke: tienda en 200; endpoints de devolución piden sesión (401). Con las 3 membresías, sólo
  lectura (0 escrituras): `return_block` en cada pedido; ninguno elegible hoy (los pagados ya
  están cancelados); otra empresa 403.
- **Vuelta atrás:** imágenes `rollback-055cf0d` sólo mientras no haya devoluciones ni movimientos
  «Devolución de cliente»; después, corregir hacia adelante.

Desde `master` `91b927c`. Decisión **DEC-ORDER-RETURN-01**; migración `0139`.
- **IMPLEMENTADO:** devolución del pedido completo después de la entrega: registrar, recibir
  (stock al costo de la venta, estado del equipo), cerrar (cancelación por devolución, reembolso
  pendiente menos descuento) y retirar; panel «Devolución» en el pedido; historial de despacho.
- **PENDIENTE (fase 2):** devolución parcial; «a revisión» para cantidades; liberar un apartado
  por devolución desde su propia acción.
- Pruebas: 60 en `test_order_returns` (mutación 12/12 en las guardas); suite completa 7824 OK
  sobre `75ff3fa`; Jest 1655; Playwright 10/10 (incluye la devolución en navegador); `next build`.
- Revisión independiente: NO-GO con dos P1 (un gestor podía registrar el descuento como otro
  reembolso; un equipo podía perderse si se identificaba tras la recepción) y un P2 (doble entrada
  tras una devolución manual), corregidos en `29cbf85`.

## 2026-10-19 — #132 desplegado: corrección de salida con equipos identificados

**Producción en `055cf0d`** desde `7903a49`. Sin migraciones. Decisión del propietario: el sello
`OrderUnit.left_at` que puso el mismo «Enviado»/«Entregado» erróneo no cuenta
(`excused_unit_ids`: sellado por una salida corregida y por ninguna posterior sin corregir); el
equipo vuelve a poder cambiarse o devolverse como si no hubiera salido, y una salida real
posterior lo vuelve a sellar. Dos revisiones independientes: la primera NO-GO (P1: el sello
ignorado congelaba el registro del equipo; P2: enviado→entregado con equipo no se podía
corregir), corregido; la segunda GO. Focal 1191 OK; CI en verde.
- Antes: copia `20261019-153213` (`gzip -t` OK) restaurada en una base desechable; imagen nueva
  probada sobre la copia; imágenes `rollback-7903a49`; Caddyfile sin cambios.
- Después: 17 OK; recuentos iguales; sin errores; smoke de solo lectura con las 3 membresías
  (0 escrituras); otra empresa 403.
- **Prueba 5 del propietario hecha (observada, sólo lectura):** el 2026-10-19 la cuenta
  `administrador` corrigió el «Enviado» de la orden #4 y la canceló con un reembolso pendiente;
  el registro original sigue y figura «Corregido». El pago fue Izipay TEST: no hay dinero real
  que devolver.
- Devolución posterior a la entrega: propuesta en `docs/diseno-devolucion-post-entrega.md`,
  pendiente de decisiones D1–D8.

## 2026-10-17 — ORDER-FULFILLMENT-SAFETY-01 desplegado en producción (#128)

**Producción en `7903a49`** desde el 2026-10-17, 01:39 (Lima), desde `68137e5`. Sólo #128; sin
migraciones (`migrate --check` limpio).
- Antes: copia `20261017-013840` (`gzip -t` OK), restaurada en un PostgreSQL desechable de red
  interna (esquema igual al de producción); la imagen nueva arrancó sobre esa copia. Imágenes en
  uso etiquetadas `rollback-68137e5`; Caddyfile respaldado en `backups/Caddyfile.before-128` y
  sin cambios. Pagos pendientes: 2 intentos de hace más de 5 días, ninguno en curso.
- Después: `deploy/healthcheck.sh` 17 OK; recuentos iguales (6 pedidos, 3 cancelaciones y 2
  reembolsos pendientes de las pruebas del propietario, 7 movimientos, 5 intentos); sin errores
  en los registros del backend.
- Smoke: tienda en 200; panel y corrección piden sesión (401). Con las 3 membresías, sólo
  lectura (GET con `force_authenticate`, 0 filas de auditoría escritas): la #4 se ve como
  recojo (sin «Enviado»), con su historial (6 entradas, sin correos), sin pasos disponibles y
  con la cancelación bloqueada por `goods_left`; «Corregir» sólo para la membresía
  `administrador`, sin bloqueos. Otra empresa: 403.
- **Orden #4 (sin modificar): elegible para corrección.** Evidencia: ninguna fecha de envío,
  guía, seguimiento ni equipo identificado; una sola entrada de salida (12/10, cuenta de
  plataforma); su única edición de entrega cambió `freight_paid_by`. Quién: la cuenta con el rol
  `administrador`. Pasos en `docs/NEXT_ACTION.md`.
- **Vuelta atrás:** imágenes `rollback-68137e5` (sin migraciones). La versión anterior ignora
  las correcciones: una orden corregida volvería a quedar bloqueada (dirección segura).

Desde `master` `ebde440`. Sin migraciones. Decisión: **DEC-ORDER-FULFILLMENT-SAFETY-01**.
- **IMPLEMENTADO:** despacho por pasos según la modalidad (recojo / envío), sin saltos, un paso
  atrás con motivo sólo si nunca salió, «Cancelado operativo» sólo por cancelación comercial,
  guía y transportista antes de «Enviado» por transportista; panel «Estado de despacho» siempre
  visible con pasos, responsable, fecha, motivo del bloqueo e historial; corrección auditada del
  marcado de salida por un superior. Mismas reglas en la app V1.
- **PENDIENTE:** devolución posterior a la entrega de un pedido web (decisiones abiertas en la
  DEC); estado propio de «retenido».
- Pruebas: 45 nuevas en `test_fulfillment_safety` (mutación 22/23, la restante equivalente);
  suites existentes ajustadas al paso a paso sin perder lo que protegían; suite completa 7763 OK
  sobre `f20de11`; Jest 1633 + 21 del panel; Playwright: pedidos, caja y equipos 11/11 y el caso
  #4 en navegador; `next build` OK; `ENSAYO: OK`.
- Revisión independiente: un P1 (borrar guía/fecha antes de corregir) corregido en `97e0fbe`.
- Orden #4: elegible para corrección (sin guía, fecha ni equipos; su única edición de entrega
  cambió `freight_paid_by`). No se tocó.

## 2026-10-16 — #125 y #126 (COMMERCE-ADMIN-UX-01 y su cierre financiero) desplegados en producción

**Producción en `68137e5`** desde el 2026-10-16, 22:58 (Lima), desde `04640cf`. Sólo `master`:
#120 y #122 siguen abiertos y sin desplegar.
- Antes: copia `20261016-225654` (base y evidencias, `gzip -t` OK), restaurada en un PostgreSQL
  desechable de red interna. Imágenes en uso etiquetadas `blackdog-{backend,frontend}:rollback-04640cf`.
  Caddyfile local respaldado en `backups/Caddyfile.before-126` y sin cambios (md5 igual).
- Abiertos al desplegar: 3 pedidos `pending_payment` y 2 intentos `pending`, todos de hace unos
  5 días (pruebas TEST); ningún pago en curso.
- Ensayo sobre la copia con la imagen nueva, `lock_timeout=5s` y `statement_timeout=300s`:
  `0124`, `0125`, `0136`, `0137`, `0138` de ida en 8 s; vuelta a `0124_order_cancellation` y
  reaplicación con esquema idéntico; la imagen anterior funciona sobre el esquema nuevo.
- En producción: `migrate` con los mismos límites aplicó las cinco; `up -d` cambió `backend` y
  `frontend` (sanos). `deploy/healthcheck.sh`: 17 OK. Recuentos iguales antes y después
  (6 pedidos, total pagado 14970.00, 5 intentos, 2 notas emitidas, 1 producto, 5 movimientos);
  0 cancelaciones, 0 reembolsos, 0 ajustes; plazo de anulación 7 días.
- Smoke sin sesión: tienda, `/auth`, carrito, servicios y nosotros en 200; catálogo público sin
  campos de costo ni margen; panel de ventas, comisiones, anular, reembolsos, inventario,
  Kardex y disponibilidad piden sesión (401).
- Smoke autenticado de sólo lectura dentro del servidor (GET con `force_authenticate`, sin
  sesión ni contraseña), por cada una de las 3 membresías: tablero con el bloque de cobros,
  comisiones, pedidos, disponibilidad, stock, movimientos, tarjeta de existencias, clientes y
  configuración en 200. Margen y costos sólo para `administrador` (las otras dos: margen 403,
  stock sin campos de costo). Otra empresa: pedidos 403, tablero 404. KPIs de 7/30/90 días =
  14970.00 en 3 pedidos (los impagos no cuentan).
- No probado por el agente (cambia datos comerciales): anular, reembolsar, liquidar comisiones,
  registrar artículos y pagar con Izipay TEST. Lista en `docs/NEXT_ACTION.md`.
- **Vuelta atrás:** sólo imágenes `rollback-04640cf`, con las migraciones aplicadas (DEC del
  cierre financiero en `05_DECISIONES_TECNICAS.md`).

## 2026-10-16 — Cierre financiero de COMMERCE-ADMIN-UX-01 (#126, desplegado arriba)

Desde `master` `315bedf`. Decisiones del propietario del
2026-10-16, aprobadas: **DEC-COMMERCE-ADMIN-UX-01 · Cierre financiero**. Migración `0138`
(aditiva, reversible).
- **Anular venta POS:** simple como hasta hoy; antigua (más de `pos_cancel_simple_days`, 7),
  con boleta/factura viva (nunca se anula aquí), con comisión liquidada o con stock de varias
  sucursales → sólo un superior (`company.manage`); la negativa dice por qué; ajuste nuevo en
  Configuración.
- **Reembolso confirmado:** `company.manage` + referencia + evidencia + importe exacto del
  pendiente; la auditoría guarda la huella de la evidencia. Cancelar nunca confirma.
- **Comisiones:** estado `settled` y ajuste compensatorio único («saldo a recuperar»); el
  informe separa devengada, liquidada, anulada y por recuperar. Sin pantalla de liquidación aún.
- **Tableros:** auditados todos (tabla en la DEC); corregidos previsión de demanda, tablero
  interno, resumen del cliente, `?paid=true`, promociones y pendiente al proveedor.
- Costo promedio por sucursal: sigue PENDIENTE (fase aparte); ninguna instantánea de venta se
  reescribe (probado).
- Pruebas: focal 1001 OK (cancelaciones, reembolsos, margen, comisiones, analítica, pagos,
  clientes, `test_ci_shards`, paridades); Jest 1613 OK; `tsc` y ESLint sin errores;
  `makemigrations --check` sin cambios; mutación 27/26 + 1 equivalente. Después: suite completa
  7716 OK sobre `b7ae083`, `ENSAYO: OK`, revisión independiente GO sin P0/P1 (sus P2 corregidos
  en `14a6c01` y `ed43fc9`, focal 362 OK) y CI en verde sobre `2ebbc5b`.

## 2026-10-16 — COMMERCE-ADMIN-UX-01 completo (PR a `master`, NO desplegado)

Rama `feat/commerce-admin-ux` desde `master` `5317114`. Integra #121 (y con él #119) por merge
commit y añade, en ramas de trabajo fusionadas aquí:
- **Cancelaciones** (abajo): pedido web pagado o impago, anulación de venta de caja con
  mercadería devuelta, reembolsos registrados (pendiente/confirmado) sin tocar la pasarela,
  métricas de cobros y margen sin doble conteo.
- **Costos y precios (A1):** entrada propia en Inventario para `costs.view`; margen, valor al
  costo, costo promedio por sucursal y costo por equipo, con estados de carga/vacío/error;
  edición de costo de referencia y corrección de costo con motivo. Causa de A1: la sección no
  tenía entrada de menú y desaparecía en silencio; el backend ya respondía bien.
- **Consultar disponibilidad** (Ventas, `sales.pos.use`): stock propio por estado y ofertas
  de proveedor aparte, sin costos, IMEI enmascarado; filtros nuevos en Inventario › Equipos.
- **Registro único de artículos** (nuevo, seminuevo, accesorio, por proveedor) que compone los
  servicios existentes en una transacción idempotente; **Publicación e-commerce** para todos
  los tipos; menú reordenado según el propietario, rutas antiguas vigentes.
- Base local SQLite: `migrate` vuelve a pasar `0131`.

Migraciones nuevas para `master`: `0124`, `0125` (de #119/#121), `0136` (fusión vacía) y `0137`
(reembolsos). Suite completa 7664 OK sobre `b664f1f`; ensayo `ENSAYO: OK`; Jest 1597; navegador
8 specs en verde tras alinear dos pruebas viejas; cuatro revisiones independientes sin P0/P1.

## 2026-10-15 — COMMERCE-ADMIN-UX-01 · cancelaciones (rama `feat/commerce-admin-ux`, incluida arriba)

**EN LA RAMA, sin push ni PR, sin desplegar.** Sobre `master` `5317114` (producción `04640cf`).

- **Integra #121 (y #119)** con un merge (`6472bef`): ORDER-CANCEL-01, SALES-NOTE-DESIGN-01 y
  SALES-NOTE-CONTROL-01. Conflictos resueltos conservando ambos lados (despacho: códigos
  `supply_pending` y `order_cancelled`; detalle del pedido: panel de abastecimiento y de
  cancelación; documentos: ambas entradas). Migraciones `0124`, `0125` (desde `0123`) y
  `0126`–`0135` unidas por `0136_merge_cancellations_device_commerce` (vacía, sin renumerar).
- **Checklist DEVICE-COMMERCE con la cancelación** (`ad5a765`): la devolución
  `order_cancel_return` lleva `order=`, así que vuelve al costo de su salida (probado: promedio y
  «costo pendiente» intactos tras ida y vuelta; un equipo vuelve a su costo; la línea de
  equipo exacto devuelve ESE equipo). Las líneas bajo pedido que esperan al proveedor quedan
  «No se pudo abastecer» y devuelven a la oferta lo comprometido, una vez, auditado.
- **Lo que pidió el propietario** (`800a798`, `9446f35`, migración `0137`):
  cancelar un pedido web **sin pagar** (motivo, sin ingreso, libera los equipos apartados; un
  pago tardío queda como cobro a devolver y marcado en el pedido, nunca lo reabre); **anular una
  venta POS** cuando quien anula marca «la mercadería volvió al local» (stock al costo de la
  venta, nota interna anulada, boleta/factura conservada con «nota de crédito pendiente»,
  comisión anulada); **reembolsos registrados** (`OrderRefund`: pendiente → confirmado con
  referencia, hasta lo cobrado; nunca toca `PaymentTransaction` ni la pasarela); **métricas**:
  ventas sin cancelados, «Cobros» aparte (vigentes, cancelados con cobro, cobros tardíos,
  reembolsos, neto, aún en la tienda), margen con los cancelados listados aparte.
- Decisiones a confirmar por el propietario: **DEC-COMMERCE-CANCEL-01**. Deuda en
  `docs/AUDIT_MEMORY.md` §10. Despliegue: `docs/despliegue-produccion.md` §7 (`0124`, `0125`,
  `0136`, `0137`).

## 2026-10-15 — #123 (DEVICE-COMMERCE-01) desplegado en producción

**Producción en `04640cf`** desde el 2026-10-15, 14:52 (Lima), desde `041d0fd`. Sólo #123:
#119–#122 siguen abiertos y sin desplegar.
- Antes: copia `20261015-144747` (base y evidencias), restaurada en un PostgreSQL desechable
  (103 tablas, 6 usuarios, 1 empresa, 1 producto, 6 pedidos). Imágenes en uso etiquetadas
  `blackdog-{backend,frontend}:rollback-041d0fd`. Caddyfile local respaldado y sin cambios.
- Ensayo sobre una copia con la imagen nueva, con `lock_timeout=5s` y `statement_timeout=300s`:
  `0126`–`0135` de ida en 13 s, vuelta a `0123` con esquema idéntico, reaplicación idéntica.
- En producción: `migrate` con los mismos límites aplicó `0126`–`0135` en 21 s; `up -d`
  cambió `backend` y `frontend` (sanos). `deploy/healthcheck.sh`: 17 OK. Recuentos de
  productos, imágenes, movimientos, pedidos por estado, total pagado e intentos: iguales.
- `costs.view`: sólo el rol `administrador` (por `0126`); `costs_view_report` sin roles
  personalizados pendientes. Ningún otro rol recibió permisos financieros.
- Cron nuevo con `flock`: `release_expired_unit_holds` cada 5 min y `expire_supplier_offers`
  cada hora; ejecutados dos veces a mano sin cambios (idempotentes). Crontab anterior en
  `backups/crontab.before-123`.
- Smoke sin sesión: tienda, carrito, checkout, `/auth`, `/orders`, panel e inventario en 200;
  catálogo y `/api/catalog/models/` sin ningún campo de costo, proveedor, IMEI ni serie;
  margen, proveedores y unidades del panel piden sesión (401); notificación de pago 405 a
  un GET. `ops_status`: abastecimiento y apartados web en OK.
- **Pendiente del propietario (con sesión):** ver la lista en `docs/NEXT_ACTION.md`.
- **Vuelta atrás:** §7 de la guía (pausar pagos, `cancel_pending_unit_orders --apply`,
  `cancel_pending_on_order_orders --apply`, `release_expired_unit_holds --all-web`, quitar
  las dos líneas de cron, `rollback-041d0fd`, dejar las migraciones aplicadas y luego
  `uncosted_after_rollback`).

## 2026-10-15 — DEVICE-COMMERCE-01 en `master` por el PR #123 — IMPLEMENTADO (desplegado: ver arriba)

El propietario autorizó el merge de #123 (no el despliegue). Producción sigue en `041d0fd`
(migraciones hasta `0123`); nada de esta fase corre allí.

**Migraciones `0126`–`0135`:** cadena lineal desde `0123`, una sola hoja. Medidas en una base
desechable con 200 000 pedidos y líneas y 50 000 equipos: ida completa 4–6 s, vuelta a `0123`
7–9 s; `0131` 2,8 s y `0132` 1,2 s. Son cambios de catálogo salvo `0131` (reescribe
`store_stockunit`). Una primera corrida quedó 9 minutos en `0128` **esperando un bloqueo**
(ALTER TABLE pide ACCESS EXCLUSIVE y espera detrás de cualquier transacción abierta sobre
`store_orderitem`); repetida, tardó 0 s. En producción, `migrate` debe correr con
`lock_timeout` (p. ej. `PGOPTIONS='-c lock_timeout=5s'`) para fallar rápido en vez de
encolar el checkout detrás.

**PR abiertos #119–#122:** #119 y #120 traen cada uno su `0124` y #121 una `0125`. No se
renumera nada: el PR que se fusione después de #123 añade su migración de fusión
(`makemigrations --merge`), sin AlterField pendientes (revisado sobre los grafos).

**Preflight para autorizar el despliegue (pendiente, no hecho):**
1. Copia de seguridad y restauración verificada; imágenes etiquetadas `rollback-<sha>`.
2. Ensayo de `0126`–`0135` sobre una copia de la base de producción con la imagen nueva
   (ida, vuelta, ida; esquema idéntico), y `migrate` en producción con `lock_timeout`.
3. `costs_view_report` tras migrar: asignar `costs.view` a mano sólo en empresas cuyo rol
   Administrador fue personalizado; nunca a vendedores por defecto.
4. Cron: `release_expired_unit_holds` y `expire_supplier_offers`; `ops_status` revisado.
5. Prueba con sesión (propietario): reserva y compra de una unidad exacta con pago TEST de
   Izipay, POS con stock y bajo pedido, oferta vencida → «por confirmar», margen y
   «Valor al costo» con y sin `costs.view`, carga de ofertas por Excel.
6. Al fusionar #119 (cancelación): su devolución debe heredar el costo de la salida de venta
   (lista en `docs/despliegue-produccion.md` §7).
7. No tocar el `deploy/Caddyfile` local del servidor ni las variables de entorno.

## 2026-10-15 — DEVICE-COMMERCE-01 · decisiones del propietario implementadas en rama local

- Rama `feat/device-commerce`, commits locales sin push; **no desplegado**. Tres decisiones del
  propietario aprobadas el 2026-10-15 (DEC-DEVICE-COMMERCE-01 · Decisiones del propietario):
  1. Apartados de equipos con duración por empresa y canal (carrito 15, checkout 45, tope 60
     al crear; con límites) y un apartado cuyo pedido tiene un pago que la pasarela aún puede
     confirmar no se libera por vencimiento hasta que la conciliación decida (2 h, o mientras
     la respuesta sea indecidible); liberación idempotente bajo bloqueo.
  2. «Bajo pedido» con stock propio sólo por elección explícita: en caja con
     `sales.orders.manage` y motivo; en la web sólo si la empresa lo permite (apagado al
     crear). La línea guarda fuente, costo, plazo, la marca y el motivo; queda auditado.
  3. Margen estimado y realizado, costo desconocido y reembolsos aparte, con importe y %.
- Migración `0135` (aditiva). Sin cron nuevo.
- Sigue pendiente (deuda): seminuevos de proveedor externo, reembolsos a mano, bajo pedido
  en la app nativa, fricciones del carrito.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC3 en rama local (y segunda revisión de DC2)

- Rama `feat/device-commerce`, commits locales sin push. DC3 (DEC-DEVICE-COMMERCE-01 · DC3):
  proveedores y ofertas por variante (precio comercial, costo pactado sólo con
  `costs.view`, cantidad confirmada, vigencia, plazo), modo «Bajo pedido» por producto,
  venta bajo pedido en la web y en caja (la oferta se compromete al pagar, sin movimiento
  de stock; oferta vencida o agotada al pagar → pago registrado y «abastecimiento por
  confirmar»), recibir del proveedor (entrada + salida, neto cero), «no se pudo abastecer»,
  carga Excel semanal y exportación, resumen «pendiente de liquidar al proveedor» (sólo
  lectura, gancho de PAYABLES-01).
- Segunda revisión de DC2: el reparto del estante sólo desde 4 equipos más un techo por
  empresa; el pedido pagado gana su equipo; orden de bloqueos en el apartado; costo de
  entrada de equipos sin costo propio.
- Migración `0134` (aditiva). Nuevo cron: `expire_supplier_offers` cada hora.
- PENDIENTE: seminuevos de proveedor externo (diseño en la DEC). Pendiente del
  propietario: las decisiones «por confirmar» de DC3 y del techo de apartados.

## 2026-10-14 — DEVICE-COMMERCE-01 · DC2 en rama local (y revisión de DC1)

- Rama `feat/device-commerce`, commits locales sin push. DC2 (DEC-DEVICE-COMMERCE-01 · DC2):
  modelos con variantes (capacidad, color… configurables por empresa), pestañas
  «Nuevos» / «Seminuevos» con rótulos de la empresa, página de modelo, seminuevos uno por
  uno (batería o «no informado», estado estético, fotos reales, precio propio, IMEI sólo
  en sus 4 últimos dígitos) y **compra de unidad concreta** para nuevos y seminuevos: el
  carrito aparta el equipo y el pago vende ese equipo. Excel con las columnas nuevas.
- Revisión independiente de DC1: cinco P2 y los P3 corregidos (ver la DEC). Tras `migrate`,
  correr `costs_view_report`.
- Migraciones: `0129` (DC1 revisión, `uncosted_quantity` + marca del stock sin costo),
  `0130`–`0132` (DC2). Dependen de `0128` → `0123`; hay PR abiertos con `0124`/`0125`:
  se renumeran al fusionar.
- Nuevo cron: `release_expired_unit_holds` cada pocos minutos (también se libera al leer).
- Pendiente del propietario: confirmar las decisiones marcadas «por confirmar» (precio por
  equipo en líneas separadas, productos serializados sin modelo con SERIAL-PICK, salida
  primero de lo que no tiene costo), y crear modelos/opciones/escala en su empresa.
- Siguiente: DC3 (disponibilidad de proveedor sobre `availability`).

## 2026-10-14 — DEVICE-COMMERCE-01 · DC1 en rama local

- Rama `feat/device-commerce` desde `master` `abfc6bd`, commits locales sin push.
- Costos y margen comercial (DEC-DEVICE-COMMERCE-01): `costs.view`, costo promedio por
  sucursal y costo específico por equipo en el Kardex, instantáneas de costo y base sin IGV
  en cada línea vendida, `GET /api/admin/sales/margin/`, inventario al costo y columnas de
  costo en las cargas y descargas. Cierra la fuga de costo de la lista de equipos.
- Migraciones `0126`–`0128` dependen de `0123`; hay PR abiertos con `0124`/`0125`: se
  renumeran al fusionar.
- Pendiente del propietario: confirmar las decisiones marcadas en DEC-DEVICE-COMMERCE-01
  (costos sin IGV, «Precio costo» como referencia, margen sólo sobre líneas con costo).
- Siguiente: DC2 (desgloses por unidad/variante).

## 2026-10-14 — SALES-NOTE-CONTROL-01 (rama, sin push)

Rama `feat/sales-note-control`, apilada sobre `feat/order-cancel-sales-note` (#119, `3dd4f54`).
**EN LA RAMA: sin push, sin PR, sin desplegar.** Una migración nueva, `0125` (aditiva: cuatro
columnas en `store_salesnote`, las de texto con `db_default`, y la tabla
`store_salesnoteremark`; no escribe datos). Sin
capacidades nuevas ni cambios de rol.

- **Anular una nota de venta es un acto del usuario Master**: el master de plataforma
  (`is_platform_admin`, hoy `is_superuser`) actuando en la empresa que nombra. Un
  administrador de empresa con todas las capacidades recibe 403. `POST
  /api/admin/sales-notes/<id>/void/` con `reason_type` (`prueba`, `error`, `otro`) y motivo
  obligatorio (5–500 caracteres); una nota ya anulada, 409 `already_void`. Guarda
  `voided_at`, `voided_by`, `void_reason_type`, `void_reason` y la auditoría
  `sales_note_voided` (empresa, sucursal, número, motivo). La nota conserva número, ordinal,
  fecha de emisión, emisor y lo que imprimió; sus PDF y la térmica dicen ANULADA.
- **No toca nada más**: ni el pedido (sigue pagado), ni pagos, ni stock, ni comprobantes
  SUNAT, ni la serie (el número no se reutiliza y «Próximo número» sigue bloqueado). Los
  tableros leen pedidos pagados, no notas: el dinero cobrado no cambia. La cancelación de
  pedidos de #119 escribe ahora el mismo registro con `pedido_cancelado`.
- **Observaciones internas** (`SalesNoteRemark`): sólo se añaden (ni editar ni borrar), las
  añade el Master o quien tenga `sales.notes.manage`, quedan en auditoría
  (`sales_note_remark_added`) y no se imprimen.
- **Panel › Ventas › Notas de venta** (`/admin/sales/notes`): filtros vigentes / anuladas /
  prueba, fechas, sucursal y emisor, con el alcance de empresa y sucursal de los pedidos;
  marca ANULADA (y «Prueba»); «Anular» sólo si el servidor dice `can_void`. Las notas ya
  emitidas no se marcan solas: «prueba» lo escribe el Master al anularlas.
- La térmica no reimprime una nota anulada, y un ticket encolado antes sale con ANULADA. El
  admin de Django de `SalesNote` queda entero de sólo lectura (antes `status`, `sequence` y
  `sequence_value` se podían editar sin auditoría).
- Revisión independiente (`093ea47`): las dos columnas de texto de `0125` llevan
  `db_default=''` (P1: sin él, la versión anterior fallaba al emitir una nota mientras se
  migra); las observaciones tampoco se reescriben ni se borran en bloque; una nota de un
  pedido cancelado ya cuenta como anulada (409); un ticket encolado antes de anular se
  cancela al entregarlo al agente; en el panel, la nota anulada sale de «Vigentes» y el
  tipo de motivo es un solo grupo de radio (una parada de Tab, flechas).
- Pruebas: `test_sales_note_control` (41, con dos carreras de dos conexiones; mutación 18/20 muertas, M2 cubierta después, M19 equivalente); regresión
  focal de 417 pruebas (notas, series, POS, analítica, impresión, `test_order_cancel`,
  `test_document_design`, `test_ci_shards`) en verde; Jest 1370/1370; `tsc` y lint sin
  errores (Jest 1372/1372 tras la revisión); `makemigrations --check` sin cambios (sólo `0125`). Decisión en
  DEC-SALES-NOTE-CONTROL-01; deuda en `docs/AUDIT_MEMORY.md` §10.

## 2026-10-14 — ORDER-CANCEL-01 y SALES-NOTE-DESIGN-01 (rama, sin push)

Rama `feat/order-cancel-sales-note` desde `abfc6bd`. **EN LA RAMA: sin push, sin PR, sin
desplegar.** Una migración nueva, `0124` (aditiva). Sin capacidades nuevas ni cambios de rol.

- **SALES-NOTE-DESIGN-01** (`2ba90e7`). La nota de venta (A4, ticket de 80 mm y térmica
  ESC/POS) se titula «NOTA DE VENTA» y la franja inferior enmarcada se sustituye por una línea
  discreta: «Documento de control interno, sin validez tributaria» (una sola constante,
  `SALES_NOTE_CONTROL_LINE`, que también repite el aviso de la API). RUC, datos de la empresa,
  numeración `NV-`, importes e información comercial sin cambios. La constancia de pedido
  conserva su franja (`legal` de `render_a4` intacto). Comprobantes fiscales sin tocar.
- **ORDER-CANCEL-01** (`169362b`). Cancelar desde el detalle del pedido un pedido EN LÍNEA
  PAGADO cuyos productos no han salido (pendiente, confirmado, en preparación, listo para
  retiro o «Cancelado operativo»), con motivo obligatorio (5–500 caracteres). Enviado o
  entregado: 409 «requiere devolución»; caja (POS) y pedidos sin pagar: fuera de este flujo.
  El stock vuelve una vez (`order_cancel_return`, con el pedido, a la misma sucursal; los
  equipos con serie a «disponible» y sin su identificación). La nota interna queda anulada y
  se conserva; sus PDF y la constancia se descargan con «ANULADA» / «PEDIDO ANULADO»; la
  térmica no imprime un pedido cancelado. Una boleta/factura viva se conserva y queda
  «nota de crédito / baja pendiente» (nada fiscal se emite solo). **No es un reembolso:**
  `paid` sigue verdadero, ningún intento de pago cambia y no se llama a la pasarela; un cobro
  que llegue después queda como cobro duplicado (evidencia) y el pedido sigue cancelado.
  Detalle de decisiones en DEC-ORDER-CANCEL-01; deuda en `docs/AUDIT_MEMORY.md` §10.
- Revisión independiente (`e142874`): «no ha salido» se lee de la historia del pedido (P1),
  boleta/factura y nota interna re-comprueban el pago con el pedido bloqueado (P2), un
  equipo devuelto antes no impide ni duplica la reposición, estadísticas del cliente sin
  cancelados y pruebas que antes no fijaban nada.
- Pruebas en la rama: `test_order_cancel` (44, con tres carreras de dos conexiones),
  regresión focal 2451 pruebas en verde; Jest 1356/1356; `tsc` y lint sin errores;
  `makemigrations --check` sin cambios (sólo `0124`).

## 2026-10-14 — #115, #116 y #117 en `master` y desplegados

| | #115 | #116 | #117 |
|---|---|---|---|
| Qué | Registro de los despliegues de #110 y #111 | CI del backend en seis fragmentos | INVENTORY-UNIFIED-01 |
| Merge en `master` | `071e021` | `133a3ec` | `041d0fd` |
| CI del SHA fusionado | sin CI (sólo docs) | 6791 pruebas, verde (`0bd808a`) | 7109 pruebas, verde (`ce2f8d0`) |

**Producción en `041d0fd`** desde el 2026-10-14, 01:14 (Lima), desde `14e658c`.
- Antes: copia `20261014-011108` (base y evidencias), restaurada en un PostgreSQL
  desechable (103 tablas, 6 usuarios, 1 empresa, 1 producto, 5 pedidos). Imágenes en uso
  etiquetadas `blackdog-{backend,frontend}:rollback-14e658c`.
- Ensayo sobre una copia de esa base con la imagen nueva: `0122` y `0123` aplicadas,
  deshechas (`migrate store 0121`) y aplicadas otra vez; esquema idéntico en cada vuelta.
- En producción: `migrate` aplicó `0122` y `0123`; `up -d` cambió `backend` y `frontend`
  (sanos). `deploy/healthcheck.sh`: todo OK. Recuentos de empresas, productos, imágenes,
  movimientos, pedidos por estado, total pagado e intentos de pago: iguales antes y después.
  Pasarela «Mi Cuenta Web» en TEST, sin pausa, sin cambios. Caddyfile y cron sin tocar.
- Smoke sin sesión: `/`, `/cart`, `/checkout`, `/auth`, `/product`, `/services`, `/orders`,
  `/admin/inventory/bulk`, catálogo, categorías y configuración de la tienda en 200; carrito
  por clave en 200; exportaciones, reglas de imágenes y acción en bloque piden sesión (401);
  la notificación de pago responde 405 a un GET.
- **Pendiente del propietario (con sesión):** ocultar y publicar un producto en bloque,
  descargar un archivo, subir una imagen en lote a un producto real y un pago TEST. No creo
  cuentas ni escribo contraseñas en producción.

**Vuelta atrás:** volver los contenedores a `rollback-14e658c` (`git checkout 14e658c`,
`docker tag … :latest`, `up -d`) y dejar `0122`/`0123` aplicadas: la versión anterior
funciona con ellas. Deshacer `0123` borraría la elección de imagen de cada empresa.

## 2026-10-14 — INVENTORY-UNIFIED-01: decisión del propietario sobre imágenes en lote

PR #117 (fusionado y desplegado, ver arriba). `41c164f`, `7099642` (prueba) y `f780088` (docs), luego `master` (#115, #116) fusionado
en la rama. Sólo la carga de imágenes en lote: el código se compara con NFKC, sin mayúsculas y
con los espacios normalizados, contra todos los códigos de la empresa; si coincide con dos o más
productos no se asigna y se dice. Una fila del libro «Imágenes» sin producto (o ambigua) se
lista como los archivos huérfanos y ya no frena el resto; un error en las imágenes de un producto
encontrado (archivo roto, dos archivos distintos con un nombre, más del límite) sigue frenando
la carga. Fotos opcionales sin cambio. La carga de productos sigue comparando exacto
(deuda IMG-IMPORT-KEY-ONLY-IMAGES). Sin migración.

## 2026-10-13 — INVENTORY-UNIFIED-01: las siete decisiones del propietario

Misma rama (`feat/inventory-unified`), sobre `8dd3e59`: `e2c9c84`…`4a46012`, un commit por
decisión, más `a94c8fa` y `0dbf3b3` (pruebas que cerraron mutantes; la segunda es G01 de la
tercera revisión) y `1f21cfe` (F1 de la tercera revisión: «Estado» lee Sí/No, 1/0,
verdadero/falso, y un valor ilegible sólo es error al CREAR; al actualizar, aviso). **EN LA RAMA, probado por partes: sin push, sin PR, sin desplegar.** Una migración
nueva, `0123` (aditiva); una variable opcional, `ADMIN_EXPORT_RATE`. Sin capacidades nuevas,
sin rutas nuevas, sin tocar el Kardex ni `StockUnit`, ni el Caddyfile ni `request_limits.py`.

| | Decisión | Qué hace ahora |
|---|---|---|
| D1 | Productos nuevos importados: «Solo stock interno» por defecto | Un producto NUEVO sin «Destino» (celda vacía o sin columna) nace interno. Un «Destino» explícito se respeta (con D2). Uno existente sin «Destino» se queda como está. La ficha y las demás altas no cambian |
| D2 | Publicación masiva: rechazar sólo lo inelegible, con motivo por fila; imagen sólo si se configura | Regla única: activo, con precio y con categoría; imagen sólo con `CompanySettings.publication_requires_image` (casilla en Configuración, apagada). En la carga, una fila que pide la web para algo inelegible NO es error: se carga, queda interna y dice el motivo; la vista previa y el resultado cuentan los rechazos. Aplicar vuelve a preguntar con el producto bloqueado. Lo ya publicado no se despublica por esta regla |
| D3 | Exportación reimportable: activos e inactivos; no reactivar al importar | El archivo para volver a cargar (y el ZIP) lleva activos e inactivos y respeta el filtro de estado; gana la columna «Estado» (se lee Activo/Inactivo, Sí/No, 1/0, verdadero/falso). La carga nunca cambia `is_active` de un producto existente (lo avisa si el archivo dice otra cosa); un producto nuevo «Inactivo» nace inactivo e interno |
| D4 | Descargas: 6/min configurable, 429 claro | `ADMIN_EXPORT_RATE` (6/min), comprobado al arrancar: un valor inválido vuelve al de por omisión con una línea en el registro. El 429 dice en castellano que están limitadas y en cuántos segundos volver, con `Retry-After`; el panel lo muestra. Las cinco tarjetas seguidas caben |
| D5 | Productos sin código: identidad estable, sin emparejar nombres ambiguos | El archivo para volver a cargar lleva «Identificador» (`<empresa>-<producto>`). Si nombra un producto de ESTA empresa decide: un renombrado se actualiza. Otro, ajeno o inexistente: se ignora con un aviso y deciden los códigos. Identificador y código en productos distintos: error. Sin identificador ni código, un nombre que llevan dos productos es error (ya lo era) |
| D6 | App v1: lo oculto no se expone; el pedido conserva lo suyo | «Mis pedidos» de la app: de un producto que ya no se vende, nombre e imagen (lo mismo que la web) y `product_slug` vacío; cantidad y precio son los del pedido. Lo que se vende no cambia |
| D7 | Excel sin apóstrofos visibles, sin fórmulas | Un texto que empieza por `= + - @`, tabulador o retorno se escribe como celda de texto (`quotePrefix`), sin apóstrofo. El lector ya no quita ninguno y rechaza las fórmulas por el tipo de celda. `errors.csv` conserva el apóstrofo: un CSV no tiene tipos |

**Cambió, además de lo pedido.** El lector de Excel lee como texto una celda de TEXTO que
empieza por `=` (antes la rechazaba como fórmula); una celda que ES fórmula se sigue
rechazando. `effective_filters` desapareció y la auditoría de una descarga anota los
filtros tal como se pidieron. En la carga, el `destination` de la vista previa es lo que
va a pasar (un rechazo de D2 muestra «Sin cambios» o «Solo stock interno»). La columna
«Estado» se lee por el campo de carga `is_active`, que ya existía y no se usaba. La línea
cerrada de «Mis pedidos» en la web ya no construye el producto entero (deuda
ORDER-LINE-CLOSED-WASTE). Dos especificaciones de Playwright (`product-destination.spec.ts`
e `import-split.spec.ts`) se ajustaron a D1/D2 sin correrlas aquí.

**Pruebas.** Cada decisión con su prueba vista en rojo antes del código. Pasadas focales
(PostgreSQL, `blackdog_focal`) sobre `4a46012`: 656 OK (módulos nuevos, importación,
plantilla, equipos, medios, límites, visibilidad, stock por serie, `test_preflight`,
`test_deploy_scripts`); sobre los commits de D1–D6, las clases de importación, producto,
pedidos, carrito, checkout y configuración de `store/tests.py`, `Ip1ParityManifestTest`,
`test_delivery_base` y `test_serial_pick`, en verde. Mutaciones: 32 sobre el código de D1–D7; 28 detectadas en la
primera pasada; tres supervivientes eran huecos de prueba y se cerraron (`a94c8fa`, `0dbf3b3`);
la cuarta es equivalente (marcar como texto una cabecera: ninguna cabecera puede empezar por
`=`, `+`, `-` o `@`).
`makemigrations --check`: una migración nueva, `0123`.
- Suite completa del backend en PostgreSQL sobre `6e556c9`: 7056 pruebas, 0 fallos, 6 omitidas
  (6716 en `master` `14e658c`).
- Jest 1341/1341 en 121 suites, `tsc --noEmit` limpio, lint 0 errores y 22 avisos, sobre
  `4a46012` (el frontend no cambia después).
- Playwright 97/97 sobre `6e556c9` (`product-destination` e `import-split` ya con D1/D2,
  `storefront`, `tax-breakdown`, `krypton-smartform`), y recorrido en navegador real sin
  errores de consola: acción en bloque con `?company=`, carrito y pago con un producto
  ocultado, descarga del catálogo.
- `sh deploy/rehearsal.sh` sobre `6e556c9`: `ENSAYO: OK` (149), con `0122` y `0123`.
- Tercera revisión independiente (`8dd3e59..4a46012`): sin P0, sin P1, sin regresiones; sus
  dos hallazgos menores (F1, G01) corregidos en `1f21cfe` y `0dbf3b3`.

## 2026-10-13 — INVENTORY-UNIFIED-01: correcciones tras la revisión independiente

Misma rama (`feat/inventory-unified`), sobre `ac6a061`. **Sólo en la rama: sin push, sin PR, sin
desplegar.** La revisión no encontró nada P0/P1; estos son sus P2/P3. Sin migraciones nuevas (sigue
habiendo una, `0122`), sin capacidades, sin cambios en `deploy/` ni en `request_limits.py`. Una
variable nueva en la configuración de DRF: el cupo `admin_export`.

| | Hallazgo | Estado |
|---|---|---|
| N1, O1 | La descarga anterior del inventario escribía nombres y códigos que empiezan por `=`, `+`, `-`, `@` como fórmulas vivas; `errors.csv` repetía lo que traía el archivo | CORREGIDO: los dos pasan por `guard_text`; la descarga anterior sigue recargándose igual |
| N6 | «Todo lo que coincide» contaba y luego leía los ids en otra consulta, sin compararlos: `expected_count=1` cambió 2 | CORREGIDO: una sola lectura, y es ésa la que se compara |
| N9 | Un NUL en `search` daba 500 en la lista de productos y en la acción en bloque | CORREGIDO: 400 en la acción; la lista no encuentra nada |
| N7 | La carga de productos bloqueaba en el orden del archivo; contra la acción en bloque daba abrazo mortal (500) | CORREGIDO: bloquea todo lo que edita, de menor a mayor id, antes de escribir |
| N2 | El archivo del catálogo «para volver a cargar» incluía productos inactivos, que al recargar podían nacer activos y publicados | CORREGIDO: sólo activos (el reporte los lleva todos) |
| N3 | La carga de productos publica por «Destino» lo que la acción en bloque dejaría fuera, y un archivo viejo vuelve a publicar lo ocultado después | SE DICE ANTES (no se rechaza): aviso por fila con los motivos y conteo de cambios de destino en la vista previa |
| N15, N16 | Textos: recargar stock lo deja como dice el archivo; los archivos cubren sucursales activas y «Stock total» es de toda la empresa | CORREGIDO (sólo palabras: nota del ZIP y panel) |
| N4 | Las descargas compartían el cupo de las cargas (30/min) | CORREGIDO: cupo propio `admin_export`, 6/min |
| N10 | Un carácter de control en el nombre de una sucursal daba 500 al descargar stock | CORREGIDO: las cabeceras se limpian como las celdas |
| N11 | Aplicar imágenes no notaba un cambio de principal o de orden desde la vista previa | CORREGIDO: compara imágenes, orden y principal |
| N13 | Cada vista previa guardaba otra copia de lo que ya estaba en la galería | CORREGIDO: sólo queda en espera lo que se va a colocar |
| F1 | El resultado de la carga de imágenes nunca listaba las galerías (la respuesta de aplicar no trae filas) | CORREGIDO, y la prueba responde lo que responde el servidor |
| O2 | «Mis pedidos» mostraba entero el producto actual de cada línea, también de uno oculto o inactivo: precio de hoy, descripción, dirección, stock y galería (anterior a la fase) | CORREGIDO: esa línea lleva el producto cerrado a id, nombre e imagen; la línea no cambia |
| N5 | La empresa de la acción en bloque se leía del navegador al enviar: con dos pestañas podía caer en otra empresa | CORREGIDO: la lista y la acción mandan explícita la empresa de la pantalla |
| 9 a–i | Panel: respuesta lenta que pisa a la nueva; selección que sobrevive a desactivar una fila; confirmación con selección vacía; última página vacía; vista previa de imágenes que no se invalida; ZIP filtrado sin decirlo; pago que deja enviar con una línea no disponible y no dice qué producto falló; contador del carrito; enlace a una pantalla que niega al operador antiguo | TODOS REALES, CORREGIDOS |
| 9 j | Pruebas que leían el código de una página como texto | SUSTITUIDAS por pruebas que montan la página |
| M03, M04, M06, M53, M54 | Mutantes que sobrevivían en la revisión | FIJADOS con pruebas |
| N8, N12, N14 | Código que empieza por apóstrofo; `<código>-12.png`; apóstrofo visible en reportes | DEUDA, a propósito (`docs/AUDIT_MEMORY.md` §10) |

**Cambió, además de lo pedido.** `Stager.keep_only` (lo usa también `discard`) en `import_media`;
el ZIP sigue aplicando los filtros pero su tarjeta avisa cuando los hay (se eligió decirlo, no
ignorarlos); «Añadir imágenes en lote» sólo se ofrece con empresa resuelta. Cuatro pruebas de las
partes anteriores cambiaron a propósito: las del catálogo «para volver a cargar» (ya sin el
producto inactivo) y la del límite de descargas (ahora su propio cupo).

**Pruebas (sobre `179d75c`, PostgreSQL, base `blackdog_focal`).** `test_bulk_visibility` 69,
`test_inventory_exports` 59, `test_import_assistant` 42, `test_image_import` 71,
`test_product_destination_import` 53. Pasadas focales: 527 OK (esos módulos más
`test_import_media`, `test_import_template`, `test_unit_import`, `test_request_limits`,
`test_storefront_image_cleanup`, `test_storefront_media`, `test_product_visibility`,
`test_stock_units`) y 327 OK (clases de importación, producto, pedidos, carrito y checkout de
`store/tests.py`). Jest completo 1331/1331 en 120 suites; `tsc --noEmit` limpio; lint 0 errores y
22 avisos; `makemigrations --check --dry-run` sin cambios. **La suite completa del backend,
Playwright y el ensayo NO se corrieron aquí.** Mutaciones de estas correcciones: 64, todas
detectadas (una sobrevivió a la primera pasada y se cerró con una prueba).

**Validación final de la rama (2026-10-13).** Sobre `0ed1b33`: suite completa del backend en
PostgreSQL, 6996 pruebas, 0 fallos, 6 omitidas (6716 en `master` `14e658c`); `sh deploy/rehearsal.sh` `ENSAYO: OK` (149);
Playwright 97/97 (`product-destination`, `import-split`, `storefront`, `tax-breakdown`,
`krypton-smartform`) contra servidores locales de la rama; y un recorrido en navegador real, sin
errores de consola: la acción en bloque viaja con `?company=` explícito y deja la selección vacía;
un producto ocultado con el carrito ya armado sale en el carrito como «Ya no está disponible»,
el pago no deja enviar y enlaza al carrito, y al quitar la línea el pago vuelve a abrirse; una
imagen en lote por nombre de archivo se aplica y su resultado enlaza a la galería; la descarga
del catálogo llega como `productos-para-cargar.xlsx`.

**Segunda revisión independiente (`ac6a061..0ed1b33`).** Sin P0, sin P1, sin regresiones. Cada
corrección cierra su hallazgo contra la prueba original; 24 mutantes sobre el código de las
correcciones, 24 detectados. De lo que dejó anotado se corrigió uno (`af0b374`): las tarjetas del
catálogo y del ZIP avisan cuando se pidió «Inactivos», porque un archivo para volver a cargar
lleva sólo activos. El resto queda como deuda en `docs/AUDIT_MEMORY.md` §10:
IMPORT-RELOAD-RENAMED-NO-CODE, ORDERS-V1-HIDDEN-PRODUCT, ORDER-LINE-CLOSED-WASTE e
IMG-IMPORT-OLD-JOB-WORDING. Sobre `af0b374` (sólo cambia el frontend): Jest 1332/1332 en 120
suites, `tsc --noEmit` limpio, lint 0 errores y 22 avisos, `ENSAYO: OK` (149).

## 2026-10-13 — INVENTORY-UNIFIED-01 (partes 3 y 4): centro de gestión masiva e imágenes en lote

Misma rama (`feat/inventory-unified`), sobre `74c6112`. **Sólo en la rama: sin push, sin PR, sin
desplegar.** Una migración, `0122` (sólo opciones de un campo: el tipo de trabajo
`product_images`). Sin capacidades nuevas, sin rutas bajo `api/v1/internal/`, sin cambios en
`deploy/` ni en `request_limits.py`, y sin ninguna vista multipart nueva. Decisión:
DEC-INVENTORY-UNIFIED-01 (ampliada).

| | Qué | Estado |
|---|---|---|
| 3.1 | Pantalla `/admin/inventory/bulk` y UNA entrada de menú «Gestión masiva de inventario», visible con cualquiera de `products.manage`, `inventory.adjust`, `products.view`, `inventory.view`. Las tres cargas conservan entrada, ruta y asistente | EN LA RAMA, probado |
| 3.2 | Secciones: «Importar» (tres tarjetas con qué hace y qué no cada carga, del mismo texto que sus avisos), «Exportar» (el panel de la parte 2, que sigue además en Carga de stock), «Imágenes» e «Historial» (todas las cargas que la persona puede ver, con «Descargar errores») | EN LA RAMA, probado |
| 3.3 | «¿Qué archivo tengo?»: `POST /api/admin/imports/inspect/` (misma ruta y vista) responde `suggested_import_type` (`products`, `stock`, `units`, `images`, `report`, `unknown`; `forbidden` si no puede hacer esa carga) con un código de motivo y su frase, sólo por hojas y cabeceras. No lee filas ni escribe nada | EN LA RAMA, probado |
| 3.4 | Pruebas: cada plantilla, cada descarga en sus dos modos, los libros históricos (plantillas de varias hojas, exportaciones del POS con su rótulo y su columna de stock, libro del propietario), ambiguos, permisos y empresa | EN LA RAMA |
| 4.1 | Carga sólo de imágenes: muchos archivos y/o un ZIP; cada archivo va a su producto por el nombre (`<código>.<ext>`, `_N` / `-N` / ` (N)` para el orden) o por un libro «Imágenes» opcional | EN LA RAMA, probado |
| 4.2 | Vista previa sin efecto (trabajo `product_images`): por producto, qué se añade, cuál será la principal, qué ya estaba, qué pasa de 12; archivos sin producto o ambiguos; modos `add` y `replace` (éste, con palabra de confirmación) | EN LA RAMA, probado |
| 4.3 | Aplicar: todo o nada, una vez, trabajo y productos bloqueados en orden, por `product_media`; se detiene si el catálogo o una galería cambiaron; una línea de auditoría por carga | EN LA RAMA, probado |
| 4.4 | Sólo se escriben filas de galería e `image_url` (fijado con una prueba) | EN LA RAMA, probado |
| 4.5 | Todas las protecciones de `import_media` por este camino; un código de otra empresa nunca casa; `products.manage`; lo guardado de una vista previa fallida o abandonada se retira | EN LA RAMA, probado |
| 4.6 | Sección «Imágenes» del centro y enlace «Añadir imágenes en lote» desde Productos | EN LA RAMA, probado |
| 4.7 | Auditoría de almacenamiento, sobre código y archivos de despliegue: `docs/imagenes-y-evidencias.md` §3.7, §5.3 y §5.4 | DOCUMENTADO (sin acceso al servidor) |

**La restricción de la ruta se cumplió.** El lote de imágenes entra por
`POST /api/admin/products/import/preview/` con `kind=images` —la misma ruta y la misma vista, la
única con nivel `product_import`—. `store/test_request_limits.py` pasa sin cambios.

**Decidido aquí, para confirmar con el propietario.** Un archivo sin producto o con nombre
ambiguo se lista y no se carga, pero no impide aplicar el resto; el código se compara exacto,
mayúsculas incluidas (deuda IMG-IMPORT-CASE); un catálogo con una columna de stock sigue yendo a la
carga de productos (como ya lo trataba esa carga) y la respuesta lo dice.

**Pruebas (sobre `406107e`, PostgreSQL, base `blackdog_focal`).** Nuevas:
`store/test_import_assistant.py` (42) y `store/test_image_import.py` (68, dos con dos conexiones
reales; la última se añadió en `8786d56`, tras las pasadas de abajo, y el módulo se volvió a correr
entero: 68 OK); Jest `bulk-inventory-centre` (29) y `bulk-image-import` (27). Pasadas focales: 560 OK
(los cuatro módulos nuevos de la fase, `test_import_media`, `test_import_template`,
`test_product_destination_import`, `test_unit_import`, `test_request_limits`,
`test_storefront_image_cleanup`, `test_storefront_media`, `test_stock_units`, `test_serial_pick`,
`test_product_visibility`) y 380 OK (clases C14/C15 de importación, las de producto, carrito y
checkout de `store/tests.py`, y la matriz de paridad). Jest completo 1303/1303 en 115 suites;
`tsc --noEmit` limpio; lint 0 errores y 22 avisos (ninguno nuevo); `makemigrations --check
--dry-run` sin cambios. **La suite completa del backend, Playwright y el ensayo NO se corrieron.**
Mutaciones de estas dos partes: 138; 9 sobrevivieron a la primera pasada: 6 se cerraron con
pruebas, 2 quitando una comprobación duplicada, y 1 queda como equivalente (el filtro de empresa
al bloquear productos: la comprobación del catálogo ya rechaza ese caso).

**Deuda registrada** (`docs/AUDIT_MEMORY.md` §10): IMG-IMPORT-CASE, IMG-IMPORT-CODE-CHARS,
IMG-IMPORT-REUPLOAD, IMG-IMPORT-REPLACE-REENCODE, IMG-IMPORT-ALT-TEXT, IMG-STORAGE-S3,
ASSISTANT-HEADERS-ONLY, BULK-CENTRE-LEGACY-BRIDGE, DOCS-CADDY-LIMIT-NOTE.

## 2026-10-13 — INVENTORY-UNIFIED-01 (partes 1 y 2): visibilidad en bloque y exportaciones

Rama `feat/inventory-unified`, desde `master` `14e658c`. **Sólo en la rama: sin push, sin PR, sin
desplegar.** Sin migraciones, sin capacidades nuevas, sin rutas bajo `api/v1/internal/`, sin cambios
en `deploy/` ni en `request_limits.py`. Decisión: DEC-INVENTORY-UNIFIED-01.

| | Qué | Estado |
|---|---|---|
| 1.1 | Una definición de «puede publicarse en bloque» (`store/product_publication.py`): activo, con precio, con imagen, con categoría. La ficha individual guarda como siempre | EN LA RAMA, probado |
| 1.2 | `POST /api/admin/products/bulk-visibility/` (`products.manage`): por ids o por el filtro de la lista + total esperado; 409 `selection_changed`; tope de 2000; una transacción con filas bloqueadas en orden; sólo escribe `is_published_online` y `updated_at`; resultado parcial con motivos; una línea de auditoría por lote | EN LA RAMA, probado |
| 1.3 | La lista `GET /api/admin/products/` filtra por `is_serialized` y cada fila trae `publication_problems`, sin una consulta por fila; el filtro es una función compartida con la acción en bloque | EN LA RAMA, probado |
| 1.4 | Un producto oculto o desactivado DESPUÉS de entrar a un carrito: la lectura del carrito lo devuelve `available: false` con id, nombre e imagen (sin precio ni stock), el cambio de cantidad se rechaza y quitarlo sigue funcionando. Matriz de exposición pública para oculto e inactivo | EN LA RAMA, probado |
| 1.5 | Panel › Productos: columna «E-commerce», filtros rápidos Todos / Publicados / Internos, filtro de tipo, casilla por fila y por página, «Seleccionar los N productos que coinciden», acciones con confirmación y resultado, 409 explicado | EN LA RAMA, probado |
| 2.1 | `GET /api/admin/inventory/exports/{products,stock,units,full}/` con `mode=reimport\|report` y filtros de sucursal, categoría, tipo, existencia, condición, visibilidad y estado | EN LA RAMA, probado |
| 2.2 | `products.view` para el catálogo; `inventory.view` y sucursales visibles para stock y equipos; las dos para el ZIP; «Costo» sólo con `inventory.adjust` | EN LA RAMA, probado |
| 2.3 | Celdas que no se ejecutan como fórmula (y se leen igual al recargar), códigos / series / IMEI como texto, libros en modo write-only, tope de 20 000 filas y de 25 MB para el ZIP, nombres de archivo fijos, `no-store`, límite de peticiones y una línea de auditoría por descarga | EN LA RAMA, probado |
| 2.4 | `GET /api/admin/inventory/export/` responde igual que antes (fijado con pruebas) | EN LA RAMA, probado |
| 2.5 | Panel «Exportar» (`InventoryExportPanel` / `InventoryExports`), por ahora en Inventario › Carga de stock junto a «Descargar inventario» | EN LA RAMA, probado |

**Lo que cambió de comportamiento existente, a propósito.**
- La lectura del carrito añade `available` a cada línea y recorta el producto de una línea que ya
  no se vende. `test_the_cart_that_holds_it_still_opens` sigue igual y sigue pasando: el carrito abre.
- Las tres cargas masivas rechazan una hoja llamada «Reporte de productos», «Reporte de stock» o
  «Reporte de equipos», y quitan UN apóstrofo inicial cuando va delante de `=`, `+`, `-`, `@`,
  tabulador o retorno (deuda IMPORT-UNGUARD).
- En la lista de productos, «Solo stock interno» pasa de la columna Estado a la columna E-commerce.

**No hay campo de marca** en el catálogo: no se añadió filtro ni columna de marca.

**Pruebas (sobre `0a229fb`, PostgreSQL, base `blackdog_focal`).** Nuevas: `store/test_bulk_visibility.py`
(58, dos con dos conexiones reales) y `store/test_inventory_exports.py` (53); Jest
`product-bulk-visibility` (34), `cart-unavailable` (10) e `inventory-export-panel` (33). Pasadas
focales: 550 pruebas OK (módulos nuevos, `test_import_template`, `test_product_destination_import`,
`test_unit_import`, `test_import_media`, `test_stock_units`, `test_serial_pick`,
`test_product_visibility`, `test_request_limits`, clases C14/C15 de importación y la matriz de
paridad) y 392 OK (carrito, `Phase40CheckoutValidationTest`, `M5Checkout*` y las clases que usan
`/api/admin/products/`). Jest completo 1247/1247 en 113 suites; `tsc --noEmit` limpio; lint 0
errores y 22 avisos (ninguno nuevo). `makemigrations --check --dry-run`: sin cambios. **La suite
completa del backend y Playwright NO se corrieron en esta fase.** Mutaciones: 164, las 164
detectadas (4 sobrevivieron a la primera pasada y se cerraron: tres pruebas que no podían fallar y
una comprobación duplicada).

**Encontrado, anterior a la fase.** `store.tests.P0ECartConcurrencyTest.test_many_at_once_still_add_up`
falla en su `setUp` cuando esa clase es la primera `TransactionTestCase` del proceso (reproducido
igual sobre `14e658c`); deuda P0E-CART-RACE-ORDER.

**Deuda registrada** (`docs/AUDIT_MEMORY.md` §10): INV-EXPORT-LEGACY-GUARD, INV-EXPORT-RESTORE-GAPS,
INV-EXPORT-IMPORT-LIMITS, INV-EXPORT-NAME-MATCH, INV-EXPORT-SYNC, INV-EXPORT-THROTTLE-SHARED,
INV-EXPORT-LEGACY-BRIDGE-UI, INV-REPORT-RENAMED-SHEET, IMPORT-UNGUARD, BULK-VIS-CAP,
BULK-VIS-FORM-HINT, CART-UNAVAILABLE-COUNT, P0E-CART-RACE-ORDER.

## 2026-10-13 — CI-OPTIMIZATION-01: auditoría de GitHub Actions y suite del backend en fragmentos

Rama `chore/ci-optimization` (desde `14e658c`), commits locales, **sin push**: PARCIAL hasta que corra en
GitHub. Sólo CI, dos scripts de desarrollo y sus pruebas. Cómo queda organizado: `docs/CODEBASE_MAP.md` § CI.

**Auditoría (85 runs del backend, 2026-10-02 → 10-13).** El paso de tests es más del 99 % del trabajo;
checkout, Python, `pip` (caché ya activa, acierta) y migraciones (~30 s) suman menos de 1 min. 60 runs
verdes: mediana 72 min, de 43 a 99, bimodal según la máquina que toca (los últimos 30: mediana 82). 21
cancelados, 10 de ellos en `master` (el grupo de concurrencia cancelaba también ahí: el 2026-10-11, de
siete merges seguidos sólo se probó el último). El 28 % de los minutos son runs verdes de `master`, que
con el PR al día repiten el árbol que ese PR ya validó. Frontend: 1–2 min; su caché de npm nunca se guardaba donde otro PR
pudiera leerla. `master` no tiene protección de rama ni checks obligatorios.

| | Antes (medido) | Después |
|---|---|---|
| Backend, un run en GitHub | mediana 72 min (43–99) | **esperado** 12–20 min: 6 fragmentos a la vez; sin medir hasta el primer push |
| Aviso de un fallo | a los 15–73 min, un solo trabajo | cada fragmento informa por separado, con su lista de fallos en el resumen |
| Suite completa en local, un proceso | 6747 tests, 2285 s (38 min) | igual; los 6 fragmentos uno tras otro: 6783 tests, 2316 s |
| Fragmento más pesado / media (local) | — | 394 s / 386 s medido en el primer reparto; 385 s / 383 s por pesos en el definitivo |
| Runs de `master` cancelados | 10 de 30 | 0 (cada merge se valida) |
| Disparo por `deploy/**`, `frontend/app/admin/**`… | no | sí (los leen tests del backend) |

**Equivalencia.** Descubrimiento del runner: 923 clases, 6791 tests (6747 + 44 nuevos), ningún id
repetido. De 1 a 16 fragmentos, la unión es la suite y ninguna clase está en dos; las etiquetas de cada
fragmento cargan por el runner exactamente sus tests; cada fragmento conserva el orden de la suite
entera. Corridos en local los seis fragmentos del primer reparto: 1141 + 1039 + 1057 + 1054 + 1405 +
1087 = 6783 = la suite de ese commit, 6 omitidos como en la corrida entera, y **un error**, que es el
hallazgo de abajo. Del reparto definitivo (`5f22aff`) se corrieron de punta a punta dos fragmentos: el 6,
que lleva las 24 clases que vacían la base (1120 tests, 374 s, OK), y el 3, el más numeroso (1566 tests,
385 s, OK); en los dos, «Ran» coincide con lo repartido. 22 mutaciones deliberadas de los scripts y del
workflow (quitar un fragmento de la matriz, una puerta que se puede saltar, una clase en dos fragmentos,
un import roto que se calla, un archivo externo olvidado…): las pruebas de guarda detectan todas.

**Hallazgo: dependencia de orden que la suite entera esconde.** `store.tests.C15InitialRaceTest`
(`TransactionTestCase` con `reset_sequences`) sólo pasa si antes corrió otra clase que vacía la base; sola
falla con «duplicate key store_company_pkey (id)=(1)» — también en `master`, a mano. Hay cinco clases
así. No se tocó ningún test: las 24 `TransactionTestCase` van siempre juntas al último fragmento, en el
orden de la suite, y el reparto dejó de depender de qué otras clases existen (añadir un test no mueve a
ningún otro). Queda como deuda **TEST-TTC-RESET-SEQ** (PENDIENTE, baja): que esas cinco clases no
dependan de que otra limpie antes. **RESUELTO el 2026-10-23 en #155 (TEST-FIXTURE-SEQ-01):** ninguna usa ya
`reset_sequences`, cada una pasa sola en una base recién migrada, y `test_ci_shards` lo impide en adelante.

**Lo que no se implementó, y por qué.**
- `--parallel`: en un subconjunto de 601 tests (7 clases de concurrencia real) pasa y va 3,7× más rápido,
  pero aquí arranca procesos con `spawn` y el CI con `fork`: no es prueba. PROPUESTA.
- Hasher de contraseñas rápido en tests: ~74 % del tiempo medido en tres módulos es PBKDF2 (229 tests,
  150,6 s → 39,3 s con MD5, todos verdes). Cambia lo que ejercitan los tests de autenticación: decisión
  del propietario. PROPUESTA **TEST-HASHER**.
- Saltarse en `master` la suite de un árbol idéntico al del PR: ahorra minutos, no tiempo de espera, y
  añade lógica que podría saltarse algo. No.

**Del propietario.** Nada en los ajustes de GitHub para mergear esto (no hay checks obligatorios y el
nombre `Django tests on PostgreSQL` se conserva). Si algún día se exigen checks, ver la advertencia de
`docs/CODEBASE_MAP.md` § CI sobre los filtros por ruta.

**Sin verificar hasta el push.** La duración real; la sintaxis del workflow en GitHub (no hay
`actionlint` aquí: se analizó el YAML y se contrastaron las expresiones con la documentación); Python
3.12 y PostgreSQL 16 (en local: 3.14 y 14); los fragmentos 1, 2, 4 y 5 del reparto definitivo de punta
a punta.

## 2026-10-13 — #110 y #111 en `master` y desplegados

**#111 (CLIENT-SEC-01 fase 1 y base de DELIVERY-01)** se fusionó con commit de merge y CI
verde en `c76317e`. `master` quedó en `14e658c`, con el mismo árbol: el que pasó la
suite completa (6747, 0 fallos, 6 omitidas), el ensayo (`ENSAYO: OK`) y cuatro
revisiones independientes, la última sin P0 ni P1.

**Desplegado el 2026-10-13, 15:35 (Lima).** El servidor pasó de `dfc817a` a `14e658c`
siguiendo `docs/despliegue-produccion.md` §7: copia previa `db-20261013-152521.sql.gz` y
`evidence-20261013-152521.tar.gz`, imágenes construidas con la web en línea, `migrate
--plan` con cuatro operaciones (`0118`–`0121`), `migrate` sin incidencias, contenedores
reemplazados y sanos, `deploy/healthcheck.sh` en verde, `manage.py check` sin
incidencias y sin errores en el registro. El `deploy/Caddyfile` local del servidor no
cambió. No se tocó la pasarela ni ninguna variable.

**Antes de migrar:** 5 pedidos en línea (2 pagados, 3 por pagar), 5 intentos de pago, 1
cliente, 6 usuarios; pasarela «Mi Cuenta Web» en TEST. La copia previa se restauró en un
PostgreSQL desechable sin red; sobre esa copia, con la imagen nueva, `0118`–`0121` se
aplicaron, se deshicieron y se aplicaron otra vez, y tras deshacerlas el esquema es
idéntico al de `0117`.

**Lo que hicieron las migraciones aquí:** un registro de entrega por cada uno de los 5
pedidos (los cinco «recojo en tienda») y «correo verificado» en 2 cuentas. Pedidos,
totales (S/ 24 950,00), pagos e intentos, iguales que antes. Ninguna evaluación de
riesgo: se crean con los pedidos nuevos.

**Vuelta atrás.** Lo recomendado es volver sólo los contenedores a las imágenes
guardadas como `rollback-dfc817a` y dejar las migraciones aplicadas: el código anterior
funciona sobre el esquema nuevo. Revertir el esquema (`migrate store 0117` con la
imagen nueva) borra transportistas, libretas, registros de entrega, evaluaciones y
decisiones; sólo como último recurso y con la copia previa a mano.

**Comprobado en producción después**, sin sesión y sin enviar formularios: tienda,
carrito, checkout, «Mi cuenta», pedidos y panel responden 200; el perfil, la libreta de
direcciones, los transportistas, la entrega y la revisión de un pedido responden 401
sin sesión; las rutas de pago responden 405 a una lectura. `PAYMENTS_PUBLIC_TEST`
apagado; la retención de envíos y el importe de revisión, sin configurar.

**#110 («Mi Cuenta Web»)** estaba desplegado desde el 2026-10-11, 22:46 (Lima), de
`3057dd2` a `dfc817a`, con la migración `0117`; no quedó escrito entonces. El 12 de
octubre el propietario escribió sus claves de TEST en la consola y completó pagos de
prueba con Mastercard y American Express; con VISA la autenticación 3DS de la tienda en
TEST falla en Izipay (`PSP_727`), también en el formulario mínimo oficial.

**Falta, y sólo puede hacerlo el propietario con su sesión:** abrir «Mi cuenta»,
verificar el correo con el código, guardar una dirección, y en el panel revisar un
pedido y completar su entrega con transportista y guía.

## 2026-10-13 — CLIENT-SEC-01: ajustes tras la revisión previa al despliegue

Misma rama (`feat/client-sec-delivery`, PR #111, detenido hasta estos ajustes). La revisión de
`8ea3fe4..ab86212` encontró una regresión alta frente a producción y varios menores. Sin
migraciones, rutas ni capacidades nuevas.

| | Hallazgo | Estado |
|---|---|---|
| F1 | El pedido de un invitado cuyo documento está en la ficha de una CUENTA no se archivaba nunca: sin ficha no hay aviso, y el comprador no recibía «listo para recoger» ni «enviado». Caso honesto: quien compró una vez con sesión y ahora compra sin ella | CORREGIDO: al pagarse recibe una ficha propia SIN documento; la ficha de la cuenta no se toca y la cuenta no ve ese pedido |
| F2 | «La misma persona reintentando» se decidía sólo por el correo, que cualquiera puede escribir | CORREGIDO: nombre, teléfono y correo, los tres presentes e iguales |
| F4 | Un pedido pagado que perdía una carrera al archivarse quedaba sin ficha | CORREGIDO: se reintenta una vez |
| F5 | Si el archivado fallaba después de asignar la ficha, el pedido la conservaba en memoria y la confirmación del pago moría al confirmar | CORREGIDO: el pedido queda como estaba |
| F6 | Una ficha provisional inválida por otro motivo bloqueaba al personal con un 400 engañoso | CORREGIDO: al personal, el 409 con esa ficha; al pedido pagado, una ficha sin documento |
| F9 | `ops_status` iba a decir «N pedidos sin evaluar» durante 24 h tras cualquier despliegue | CORREGIDO: sólo cuenta los posteriores a la primera evaluación |
| F11 | Prueba que fallaba por azar (`'15.50'` dentro de una marca de tiempo) | CORREGIDA: compara claves y valores |
| F12 | Dos personas archivando el mismo documento a la vez: la segunda recibía un 500 | CORREGIDO: el mismo 409 |
| — | `test_tracking…test_every_order_is_born_with_a_link_nobody_can_guess` fallaba 1 de cada 100 veces | CORREGIDA: comprueba que el enlace no sale de la orden (identificador aleatorio; rotarlo da otro) |

**Queda como deuda, a propósito** (`docs/AUDIT_MEMORY.md`): CLIENT-SEC-PAID-SEED (F3),
CLIENT-SEC-CREATED-BY-SETNULL (F7), CLIENT-SEC-COUNTER-TYPO (F8), CLIENT-SEC-APP-CE (F10),
CLIENT-SEC-ORDER-NO-EMAIL (F13). Se cerró CLIENT-SEC-UNLINKED-GUEST.

**Pruebas.** `store/test_client_sec.py` pasa de 322 a 352 pruebas (cinco con dos conexiones reales: personal y pago a la vez, dos pagos, dos personas archivando, y los dos bloqueos de fila), `test_ops_status` gana una. Cambió una prueba de la ronda anterior, la que esperaba que el pedido de un invitado con el documento en la ficha de una cuenta quedara sin ficha tras pagarse. Mutaciones de esta ronda: 33; 5 sobrevivieron a la primera pasada — 4 se cerraron con pruebas (datos vacíos en los dos lados; un solo nombre; los dos bloqueos, que las pruebas de carrera no necesitaban porque el reintento las salvaba) y 1 es equivalente (si la ficha provisional no puede soltar el documento, el personal recibe el mismo 409 por la regla de la base). Corridas sobre el código de `a7e38d0` (PostgreSQL): `test_client_sec`, `test_ops_status` y `test_tracking`, 425; `test_delivery_base`, `test_mail_notifications`, `test_deploy_scripts` y los diez módulos de pagos, 504 y 3 omitidas; las clases de clientes, checkout, avisos y despacho de `store/tests.py`, 902. Cero fallos. `makemigrations --check` sin cambios. `store.tests.M12BConcurrencyTest` falla si se ejecuta SOLA (deuda M12B-CONCURRENCY-ISOLATION, anterior a esta rama); dentro de la selección pasa. **No se corrió** la suite completa del backend, el frontend (no cambió), Playwright ni el ensayo de despliegue.

## 2026-10-13 — CLIENT-SEC-01 y DELIVERY-01: correcciones tras la tercera revisión independiente

Misma rama (`feat/client-sec-delivery`). **Sólo en la rama: sin push, sin PR, sin desplegar.**
La tercera revisión (`8ea3fe4`) confirmó las siete correcciones de la ronda anterior y no
encontró nada crítico, pero dejó abierto un camino de gravedad alta **anterior a la fase**, y
la regla del propietario es no abrir un PR con uno abierto. Se corrige aquí, con varios
menores. Sin migraciones nuevas.

| | Hallazgo | Estado |
|---|---|---|
| F1 | Un checkout anónimo y SIN PAGAR con el DNI de otra persona y el contacto propio dejaba una ficha con ese documento. El pedido posterior de la persona real se enlazaba a ella y sus avisos iban al correo de la ficha; en el mostrador el personal recibía «ya existe» hacia esa ficha, una reparación abierta ahí avisaba a quien la sembró, y con el enlace y el DNI se quedaba con la ficha | CORREGIDO en tres partes: (a) el aviso de un pedido va al correo escrito en ese pedido; (b) un invitado sólo se enlaza por documento con una ficha ESTABLECIDA (creada por el personal, o con un pedido pagado o una reparación), y su pedido se archiva al pagarse; (c) en el mostrador una ficha no establecida suelta el documento, en una transacción y con auditoría, y una establecida conserva el 409 |
| F2 | Un checkout con sesión y correo probado seguía escribiendo un documento libre en la ficha, por encima del cupo diario y sin auditoría, y el perfil servía de oráculo | CORREGIDO: un checkout con sesión nunca escribe el documento en la ficha de la cuenta; se añade en «Mi cuenta» |
| F3 | Una cuenta con el correo probado podía guardar en «Mi cuenta» el DNI libre de un extraño, y el personal recibía el 409 hacia esa ficha | CORREGIDO por F1(c): la ficha que una cuenta declaró para sí, sin pedido pagado ni reparación, no es establecida; suelta el documento, conserva la ficha y no se le dice nada |
| F4 | Consecuencia de F2: quien compró con cuenta y pagó no podía añadir nunca su documento (ficha congelada) | CORREGIDO: un documento VACÍO no está congelado; su titular lo completa una vez con el correo probado, el cupo y la comprobación de conflicto. Cambiar uno existente sigue siendo de la tienda |
| F5 | Al desvincular una cuenta de una ficha, la siguiente cuenta enlazada leía las direcciones de la anterior | CORREGIDO: desvincular apaga las direcciones de la ficha |
| F6 | Enviar otra guía junto con el enlace derivado anterior lo dejaba como «escrito» y caducado | CORREGIDO: un enlace devuelto tal como estaba no es un enlace escrito; `tracking_url_typed` viaja en la respuesta del personal |
| F7 | CE de la app sin regla; medio carácter en los dos enlaces (500); 200 filas quitadas bloqueaban la libreta; teléfono pegado con espacios duros; la frase de la retención omitía «listo para retiro» | CORREGIDOS los cinco |
| Auditoría B | `ops_status` no decía nada de la revisión; una persona en tres dispositivos contaba como tres compradores | HECHO: dos notas (nunca alarmas) —pedidos pagados que esperan revisión con la antigüedad del más viejo, y pedidos en línea del último día sin evaluación—; mismo teléfono, correo y documento es un solo comprador |
| Auditoría C | El mutante «`settle` sin propósito» sobrevivía | FIJADO con una prueba |

**Una decisión tomada aquí, para que el propietario la conozca.** La regla (b) tal como se
pidió dejaba sin ficha para siempre a quien reintenta un pago: su primer intento (sin pagar)
crea la ficha provisional y el segundo ya no se enlazaba a ella. Por eso el pedido de un
invitado se archiva **al pagarse**: si la ficha provisional lleva el mismo correo que el
pedido, es la misma persona y se enlaza; si no, esa ficha suelta el documento (auditado) y el
pedido recibe la suya. Sin esto, además, la persona real del caso F1 no recibiría ningún
aviso de su pedido.

**No se tocó, por ser decisión del propietario:** los pesos y umbrales de la evaluación, y si
el monto por sí solo abre una revisión (deuda CLIENT-SEC-RISK-TUNING, con lo que midió la
revisión); el caso «mismo número con otro tipo de documento»; y la IP en las filas de
auditoría del comprador. Queda anotado también CLIENT-SEC-PAID-SEED: quien PAGA un pedido con
el documento de otra persona sí deja una ficha establecida con su contacto.

**Rutas, capacidades, límites y migraciones:** ninguno nuevo. Una acción de auditoría nueva,
`customer_document_released`. La superficie interna de v1 sigue en 89.

**Pruebas.** `store/test_client_sec.py` pasa de 285 a 322 pruebas, `store/test_delivery_base.py` de 117 a 129 y `store/test_ops_status.py` gana 5. Las de F1 y F3 se vieron fallar antes de su código; las de F2, F4–F7 y las dos auditorías se escribieron antes que el código pero se ejecutaron por primera vez junto con él, y cada regla se rompió después a propósito. Cambiaron pruebas existentes, todas por una regla que cambió: `Phase4OrderLinkTest.test_an_authenticated_buyer_without_a_record_gets_their_own` (la ficha nace sin documento); las dos de `Phase4ApiTest` sobre el 409 marcan su ficha como creada por el personal; en `test_mail_notifications`, el pedido de las pruebas lleva el correo de su comprador, el aviso sobre un pedido de OTRA empresa ya no envía ningún correo (antes: un correo sin botón) y el de la otra empresa usa un pedido real; en `test_client_sec`, las fichas de mostrador de las pruebas de la primera revisión llevan `created_by`, «el siguiente pedido encuentra la ficha» vale tras pagar el primero, y las pruebas de la segunda revisión sobre el documento del checkout con correo probado se sustituyeron; en `test_delivery_base`, la respuesta del personal gana `tracking_url_typed` y la prueba del tope espera reutilización en vez de rechazo. Mutaciones de esta ronda: 68; 6 sobrevivieron a la primera pasada — 4 se cerraron con pruebas (la ficha establecida de una cuenta se enlazaba a un invitado en el checkout; la prueba de «todo o nada» rompía la propia liberación; se podía reutilizar la fila de otro comprador; un pedido con menos datos de contacto contaba como el mismo comprador) y 2 eran código muerto que se retiró (un parámetro `exclude_pk` inalcanzable y una comprobación ASCII que el patrón ya hace). Corridas finales sobre el código de `09a80c9` (PostgreSQL): los dos módulos de la rama, 451; pagos (diez módulos), verificación, Google, invitaciones, registro, equipos con serie, seguimiento, correo y avisos por correo, impresión y documentos, 781 y 3 omitidas; las clases de checkout, clientes, pedidos, avisos, despacho, v1 y documentos de `store/tests.py`, 2184; y `test_ops_status`, `test_whatsapp`, `test_service_notifications` y `test_deploy_scripts`, 105. En la primera pasada el segundo grupo tuvo UN fallo, de una prueba anterior que falla por azar (`test_tracking…test_every_order_is_born_with_a_link_nobody_can_guess`: el número de la orden apareció dentro de un token aleatorio; deuda TRACKING-TOKEN-TEST-FLAKE); repetido el grupo entero sobre el mismo commit, 781 sin fallos. Lo demás, cero fallos. `makemigrations --check` sin cambios (esta ronda no toca modelos ni migraciones). Frontend, sobre `a1ae970` (el árbol de frontend es el mismo): Jest 1170 en 110 suites, `tsc` y lint sin errores (22 avisos anteriores). **No se corrió** la suite completa del backend, Playwright, `npm run build` ni el ensayo de despliegue, y nada se miró en un navegador.

## 2026-10-12 — CLIENT-SEC-01 y DELIVERY-01: correcciones tras la segunda revisión independiente

Misma rama (`feat/client-sec-delivery`). **Sólo en la rama: sin push, sin PR, sin desplegar.**
Una segunda revisión independiente (`06df091..ba20986`) no dejó ningún hallazgo crítico, pero
sí dos altos y cuatro medios que impedían fusionar, y una lista de menores. Todos corregidos,
cada uno con su prueba vista fallar antes. Sin migraciones nuevas: `0118` y `0119` —que no
están publicadas— cambian (el tercer propósito de `AccountToken`; `OrderDelivery` con
`tracking_url_typed` y sin `source_address`) y deshacer `0121` ya no borra nada.

| | Hallazgo | Estado |
|---|---|---|
| P1-1 | Un checkout con sesión, sin pagar y repetible, dejaba en la ficha de la cuenta el documento de un extraño: sin correo probado y sin cupo | CORREGIDO: la ficha de una cuenta toma el documento del checkout sólo si la cuenta probó su correo y nadie en la tienda lo tiene; si no, nace sin documento y el pedido conserva lo escrito. La ficha de un invitado, como siempre |
| P1-2 | Una cuenta apagada después de pedir el código de «Verificar mi correo» se reactivaba sola por la recuperación, el enlace o el reenvío | CORREGIDO: ese código tiene su propio propósito de token (`own_email_proof`), que ninguno de esos caminos mira, y su correo no lleva enlace |
| P2-1 | Una fecha de envío del año 9999 se guardaba y dejaba el pedido ilegible (500 en todas sus lecturas); un flete «1e30» y un texto con medio carácter respondían 500 | CORREGIDO: fecha entre 2000-01-01 y hoy + 1 año; la escritura se relee antes de confirmarse; el flete se acota antes de redondearse; el medio carácter se rechaza donde los caracteres de control |
| P2-2 | El enlace de seguimiento se quedaba con la página del transportista anterior, o se borraba al corregir la guía | CORREGIDO: `tracking_url_typed` dice si el enlace es escrito o derivado; el derivado sigue a transportista y guía, el escrito sólo cambia al escribirlo |
| P2-3 | El cupo de documento vivía en la memoria del proceso; un doble toque gastaba dos | CORREGIDO: se cuenta en la auditoría (`customer_document_change_attempted`, sólo el resultado) con la fila de la cuenta bloqueada; el doble toque gasta uno. `CACHES` no se tocó: los límites de DRF siguen en memoria (deuda CLIENT-SEC-THROTTLE-MEMORY, junto a THROTTLE-CACHE-01) |
| P2-4 | La velocidad ya no veía lo que busca: el séptimo pedido de una sesión tras seis pagados salía `low`; cuatro invitados de una dirección que piden y luego pagan no dejaban señal | CORREGIDO: cuenta también pedidos pagados (el sexto, por origen en una hora o por contacto en un día) y se vuelve a preguntar cuando el pedido se paga. Los pedidos sin pagar siguen sin contar: reintentar UNA compra es una compra |
| P3 | Dígitos de otros alfabetos en los dos checkout; una ficha archivada se borraba al reclamar una reparación y admitía direcciones; el código no estaba ligado a la dirección; una entrada de agencia con el transportista apagado no se podía corregir; la tarjeta de entrega mostraba el usuario; deshacer `0121` borraba todo; las direcciones quitadas crecían sin tope; `source_address` no la escribía nadie | CORREGIDOS los nueve: 0-9 en documento y teléfono del checkout web y v1; una ficha archivada nunca es «vacía» y su libreta no admite direcciones nuevas (respuesta neutra); la dirección entra en el HMAC del código; el transportista sólo se juzga cuando cambia; «Personal de la tienda»; marcha atrás sin efecto; tope de 200 filas por comprador; columna retirada |

**Reglas que ninguna prueba fijaba, ahora fijadas:** que una ficha hecha por el personal o
con razón social no es «vacía»; el efecto de los límites de los dos pasos de verificación en
v1 (dejan de responder, no sólo figuran en la clase); y la línea del registro de seguridad
cuando un código se agota.

**Lo que se decidió aquí y conviene que el propietario sepa.** (1) Cuando el documento del
checkout ya está en otra ficha, la ficha de la cuenta nace sin documento y la del titular no
se toca; nadie recibe un aviso. (2) Los umbrales de «pedidos pagados» son seis y seis. (3) El
tope de la libreta es de 200 filas y, al llegar, no hay salida sin que la tienda decida borrar
las quitadas. (4) En una ficha archivada se puede seguir quitando una entrada o cambiando la
predeterminada; lo que no se puede es añadir o reescribir una dirección. Las cuatro están en
`docs/AUDIT_MEMORY.md`.

**Rutas, capacidades y límites:** ninguno nuevo. La superficie interna de v1 sigue en 89.

**Pruebas.** Cada corrección empezó por una prueba vista fallar; las reglas que sólo se fijaron se comprobaron rompiéndolas. `store/test_client_sec.py` pasa de 228 a 285 pruebas (una más con dos conexiones reales: dos intentos de documento a la vez en dos tiendas gastan dos) y `store/test_delivery_base.py` de 88 a 117. Cambiaron pruebas existentes: `Phase4OrderLinkTest.test_an_authenticated_buyer_without_a_record_gets_their_own` prueba antes el correo de la cuenta (la ficha ya no toma el documento sin eso); la prueba del enlace del correo de verificación propia se sustituyó por la que exige que NO lleve enlace; la del nombre de quien escribió la entrega espera «Personal de la tienda» y no el usuario; la de la marcha atrás de `0121` espera que no borre; y las que nombraban `source_address` dejaron de hacerlo. Mutaciones de esta ronda: 93 (57 de cuentas, clientes y evaluación; 36 de entrega); 3 sobrevivieron a la primera pasada y las tres se cerraron con pruebas (el titular de un documento se buscaba en cualquier empresa; `confirm_own` podía leer un token de registro; los teléfonos de la prueba del checkout no llegaban al patrón). Corridas finales sobre el código de `36970eb` (PostgreSQL): los dos módulos de la rama, 402; pagos (diez módulos), verificación, Google, invitaciones, registro, equipos con serie, seguimiento, correo, impresión y documentos, 781 y 3 omitidas (las de credenciales reales y el `Caddyfile`); y las clases de checkout, clientes, pedidos, avisos, despacho, v1 y documentos de `store/tests.py`, 2184. Cero fallos. Las migraciones `0118`–`0121` se deshicieron y se volvieron a aplicar en una base de PostgreSQL con un registro de entrega escrito por el personal: deshacer `0121` lo conservó, deshacer hasta `0117` quitó las cuatro tablas, y al volver `OrderDelivery` tiene `tracking_url_typed` y no tiene `source_address`; `makemigrations --check` sin cambios. Frontend (sólo cambió un comentario): Jest 1169 en 110 suites, `tsc` y lint sin errores (22 avisos anteriores). **No se corrió** la suite completa del backend, Playwright, `npm run build` ni el ensayo de despliegue, y nada se miró en un navegador.

## 2026-10-12 — DELIVERY-01 (base): transportistas, libreta de direcciones y registro de entrega

Rama `feat/client-sec-delivery`, sobre CLIENT-SEC-01. **Sólo en la rama: sin push, sin PR, sin
desplegar.** Migraciones `0119_delivery_base` (tablas) y `0121_delivery_records_backfill`
(datos, por lotes, no atómica). Decisión: DEC-DELIVERY-01. **Aditivo: no cambia ningún
comportamiento anterior.** `Order.delivery_method` y sus opciones, el checkout web y v1 (su
huella y sus campos prohibidos incluidos), los precios, los documentos y los correos son los de
antes; el flete es un dato y no entra a ningún total.

| | Punto | Estado |
|---|---|---|
| 1 | `Carrier` por empresa (agencia o courier, plantilla de seguimiento https con `{guia}`). `GET/POST /api/admin/carriers/`, `PATCH /api/admin/carriers/<id>/`: leer con `sales.orders.view`, cambiar con `settings.manage` sobre toda la empresa; se desactivan, no se borran; nada sembrado. Sección «Transportistas» en Configuración, con dos sugerencias que sólo rellenan el nombre | IMPLEMENTADO en la rama |
| 2 | `CustomerAddress`: la libreta del comprador en cada tienda (puerta o agencia, destinatario distinto, una predeterminada, tope de diez). `/api/account/addresses/…` y `/api/v1/customer/<slug>/addresses/…`. Lo ajeno responde 404 en todos los verbos. Límite propio de escrituras; auditoría con nombres de campo | IMPLEMENTADO en la rama |
| 3 | `OrderDelivery`: el registro de entrega de cada pedido en línea, creado con el pedido desde las columnas del pedido, sin poder hacer fallar un checkout; nunca para una venta de caja. La migración 0121 lo escribe para los pedidos en línea que ya existían | IMPLEMENTADO en la rama |
| 4 | El personal escribe la entrega: `GET/PATCH /api/admin/orders/<id>/delivery/` y `GET/PATCH /api/v1/internal/<slug>/orders/<id>/delivery/` (`sales.orders.view` / `sales.orders.manage`, por `visible_orders`). Tarjeta «Entrega» en el detalle del pedido | IMPLEMENTADO en la rama |
| 5 | El comprador ve transportista, agencia, guía y enlace de seguimiento (sólo https) en sus pedidos, en la web y en `V1CustomerOrderSerializer`, como un bloque añadido `delivery` | IMPLEMENTADO en la rama |
| 6 | «Mis direcciones» en `/account`; en el checkout, «Usar una dirección guardada», que sólo rellena el formulario en el navegador | IMPLEMENTADO en la rama |

**Rutas nuevas:** 10 (dos de transportistas, tres de libreta en la web, tres en v1, una de
entrega en el panel y una en v1). La superficie interna de v1 pasa de 88 a 89. **Capacidades:**
ninguna nueva. **Un límite nuevo:** `account_address_write`.

**Lo que no se hizo, y por qué.** Ofrecer «recojo en agencia» en el checkout, cobrar el flete
e imprimir los datos nuevos en documentos o correos son decisiones del propietario para otra
fase. El checkout no envía qué dirección de la libreta se usó (y el registro de entrega no
apunta a la libreta). El comprador no ve la clave de recojo ni el destinatario del pedido. La app no dibuja
nada de esto todavía (las rutas v1 existen y están probadas).

**Pruebas.** Cada prueba se vio fallar antes de su código. `store/test_delivery_base.py`: 88 pruebas, con dos de concurrencia real (dos conexiones) para la dirección predeterminada. Cambiaron pruebas existentes: las tres de pagos que borran pedidos borran antes su registro de entrega; el contador de rutas internas pasa a 89; y las dos pruebas que fijan lo que el comprador lee de un pedido ganan la clave `delivery`. Mutaciones: 94 de backend, 5 sobrevivieron a la primera pasada — 3 se cerraron con pruebas y 2 son equivalentes (la base de datos repite la regla del nombre único, y `ignore_conflicts` la del relleno) —; 65 de frontend con las de la revisión, 1 sobrevivió y se cerró. Corridas finales sobre el código de `b6fa027` (PostgreSQL): los dos módulos de la rama, 316; pagos (diez módulos), verificación, Google, invitaciones, registro, equipos con serie, seguimiento, correo, impresión y documentos, 781 y 3 omitidas (las de credenciales reales y el `Caddyfile`); y las clases de checkout, clientes, pedidos, avisos, despacho, v1 y documentos de `store/tests.py`, 2184. Cero fallos. Las migraciones `0118`–`0121` se deshicieron y se volvieron a aplicar; `makemigrations --check` sin cambios. Frontend: Jest 1169 en 110 suites, `tsc` y lint sin errores (22 avisos anteriores). **No se corrió** la suite completa del backend, Playwright, `npm run build` ni el ensayo de despliegue, y nada se miró en un navegador.

## 2026-10-12 — CLIENT-SEC-01: correcciones tras la revisión independiente

Misma rama. Una revisión independiente de `06df091` dejó un hallazgo grave (de raíz anterior a
la fase), cuatro medios y varios menores. Todos corregidos, cada uno con su prueba vista fallar
antes. Migración nueva `0120_client_sec_verified_backfill`; `0118` queda sólo con esquema.

| | Hallazgo | Estado |
|---|---|---|
| F1 | Una cuenta podía dejar en su ficha el documento de un extraño y recibir después el pedido de invitado de ese extraño, con sus avisos | CORREGIDO EN LA RAÍZ: un invitado sólo enlaza por documento con una ficha sin cuenta; si no, el pedido queda sin enlazar. Enmienda a DEC-CUSTOMER-01 |
| F2 | Guardar un documento servía para averiguar si era de otro cliente, 20 veces por hora, y lo tomaba | CORREGIDO: sólo una cuenta con el correo verificado, y tres cambios de documento al día por cuenta |
| F3 | La cola de revisión y la campana se llenaban con pedidos sin pagar; reintentar un pago disparaba `velocity_ip`; dos pedidos sin pagar marcaban el siguiente pedido de un tercero | CORREGIDO: la revisión empieza al pagar; la velocidad cuenta compradores, y a los demás sólo si pagaron |
| F4 | Guardar «Mi cuenta» antes de reclamar una reparación bloqueaba el reclamo para siempre | CORREGIDO: una ficha vacía cede el paso al reclamo probado |
| F5 | El titular podía borrar o cambiar el documento de una ficha archivada | CORREGIDO: una ficha archivada no cambia; el documento queda fijo si la ficha la creó el personal o tiene un pedido pagado; no se puede dejar en blanco |
| F6 | Con la retención encendida, «listo para retiro» salía y avisaba al comprador | CORREGIDO: la retención lo incluye |
| F7 | Una cuenta activa no tenía cómo verificar su correo | CORREGIDO: código de 6 dígitos a su propio correo (`account/verify-email/send/` y `confirm/`, web y v1); todo enlace de recuperación consumido deja la prueba |
| F8 | Dígitos de otros alfabetos pasaban por DNI, RUC o teléfono | CORREGIDO: sólo 0-9 |
| F9 | Un carácter nulo en un nombre respondía 500 | CORREGIDO: se rechazan los caracteres de control |
| F10 | `velocity_ip` usaba la dirección IPv6 completa; `first_order` hacía un OR a través de un JOIN | CORREGIDO: /64, y dos consultas |
| F11 | La migración 0118 rellenaba datos dentro de la transacción del `ALTER TABLE` | CORREGIDO: 0118 y 0119 sólo esquema; 0120 y 0121 sólo datos |
| F12 | Quien revisa aparecía por su nombre de usuario; `ip_hash` no caduca; IP del comprador en la auditoría del perfil | El nombre: CORREGIDO («Personal de la tienda»). Lo demás: deuda CLIENT-SEC-IPHASH-RETENTION, y la auditoría sigue el precedente de toda escritura auditada |

**Rutas nuevas:** 4 (enviar y confirmar el código, en la web y en v1). **Dos límites nuevos:**
`account_verify_send` y `account_verify_confirm`. Sin capacidades nuevas.

**Pruebas.** Cada corrección empezó por una prueba vista fallar. `store/test_client_sec.py` pasa de 155 a 228 pruebas, tres de ellas con dos conexiones reales (el bloqueo de una revisión y el de un guardado de perfil, que ninguna prueba fijaba). Mutaciones de las correcciones: 78, 3 sobrevivieron a la primera pasada y las tres se cerraron con pruebas. Corridas finales sobre el código de `b6fa027` (PostgreSQL): los dos módulos de la rama, 316; pagos (diez módulos), verificación, Google, invitaciones, registro, equipos con serie, seguimiento, correo, impresión y documentos, 781 y 3 omitidas (las de credenciales reales y el `Caddyfile`); y las clases de checkout, clientes, pedidos, avisos, despacho, v1 y documentos de `store/tests.py`, 2184. Cero fallos. Las migraciones `0118`–`0121` se deshicieron y se volvieron a aplicar; `makemigrations --check` sin cambios. Frontend: Jest 1169 en 110 suites, `tsc` y lint sin errores (22 avisos anteriores). **No se corrió** la suite completa del backend, Playwright, `npm run build` ni el ensayo de despliegue, y nada se miró en un navegador.

## 2026-10-12 — CLIENT-SEC-01 (fase 1): perfil del comprador, correo verificado, evaluación y revisión de pedidos

Rama `feat/client-sec-delivery` (desde `master` `dfc817a`). **Sólo en la rama: sin push, sin
PR, sin desplegar.** **Migración `0118_client_sec`** (aditiva y reversible; sus datos, en `0120`). Decisión:
DEC-CLIENT-SEC-01. **Todo es consultivo por defecto:** con los ajustes como nacen, ningún
checkout, pago o despacho se comporta distinto que antes.

| | Punto | Estado |
|---|---|---|
| 1 | El correo verificado es un hecho propio (`UserProfile.email_verified_at`), escrito por los caminos que lo prueban: enlace, código, recuperación que termina una cuenta, Google con esa misma dirección, invitación de personal. La migración copia las pruebas que ya existían; los demás quedan en «desconocido». Campo añadido en `auth/me/` (web) y `v1/auth/me/` | IMPLEMENTADO en la rama |
| 2 | Perfil propio del comprador: `GET/PATCH /api/account/profile/` (tienda por Host) y `GET/PATCH /api/v1/customer/<slug>/profile/`. Un solo validador (`identity_validation`): celular peruano, DNI de 8 dígitos, RUC de 11 con prefijo y dígito de control, CE de 6 a 12. Un documento que ya es de otro cliente de la tienda se rechaza con UNA frase genérica. Límite propio de guardados (20 por hora y cuenta). Auditoría con nombres de campo. Página «Mi cuenta» | IMPLEMENTADO en la rama (ver las correcciones de arriba: F2, F5, F7) |
| 3 | Evaluación de cada pedido de la web y de la app al crearse (`OrderRiskAssessment`, `order_risk.assess`): ocho señales con peso, nivel por umbrales, revisión pendiente —desde que el pedido se paga— con nivel alto o cliente archivado. Guarda códigos, no datos; el origen, como HMAC (`ip_hash`). Nunca hace fallar un checkout. Las ventas de caja no se evalúan | IMPLEMENTADO en la rama |
| 4 | Revisión manual: `POST /api/admin/orders/<id>/risk-review/` y `POST /api/v1/internal/<slug>/orders/<id>/risk-review/` (`sales.orders.manage`, alcance de `visible_orders`, una decisión por pedido, 409 después). La evaluación aparece en el detalle del pedido (`sales.orders.view`); las listas llevan `risk_level` y `review_status` y aceptan `?review=`. El comprador no ve nada | IMPLEMENTADO en la rama |
| 5 | Aviso interno `commerce.order.review_needed` (advertencia, sólo en el panel) a quien tiene `sales.orders.manage` y puede ver el pedido: número y nivel, sin motivos ni datos del comprador | IMPLEMENTADO en la rama |
| 6 | Retención opcional, APAGADA: `CompanySettings.hold_orders_pending_review`. Sólo encendida, «listo para retiro», «enviado» y «entregado» responden 409 (`review_pending`) mientras la revisión esté pendiente; la levanta aprobar o rechazar. Las dos opciones (con `risk_review_amount`) están en Configuración › Revisión de pedidos | IMPLEMENTADO en la rama |
| 7 | Panel: etiqueta en la lista de pedidos, filtro «Por revisar», tarjeta «Revisión del pedido» con Aprobar / Rechazar | IMPLEMENTADO en la rama |

**Rutas nuevas:** 4 (dos del comprador, dos de revisión). La superficie interna de v1 pasa de
87 a 88 rutas. **Capacidades:** ninguna nueva; cambiar las dos opciones exige `company.manage`
(la de la pantalla) **y además** `settings.manage`. **Un límite nuevo:** `account_profile_write`.
**Un evento nuevo** en el catálogo de avisos.

**Lo que no se hizo, y por qué.**
- **Los tres validadores anteriores** (checkout web, checkout v1, ficha del panel) no se
  tocaron: siguen juzgando teléfono y documento cada uno a su manera (CLIENT-SEC-VALIDATORS).
- **El nombre del evento** es `commerce.order.review_needed`, con la forma del catálogo, no
  `order_review_needed`.
- **En `v1/auth/me/` el campo va junto a `user`, no dentro:** el objeto `user` es el mismo que
  devuelve el login, clave por clave, y hay una prueba de contrato que los compara.
- **Las dos opciones de empresa** van por la API de configuración que ya existía, que pide
  `company.manage`; `settings.manage` se exige ADEMÁS para cambiarlas (no en su lugar).
- **En la app el perfil exige ser ya cliente de la empresa** (el portón de toda la superficie
  `customer/`); en la web basta la sesión, en la tienda que se está mirando.
- **Google prueba el correo sólo si la dirección que nombra es la de la cuenta**; la migración
  aplica la misma condición a las identidades ya vinculadas.

**Queda como deuda** (`docs/AUDIT_MEMORY.md`): CLIENT-SEC-VALIDATORS, CLIENT-SEC-RUC-CHECK,
CLIENT-SEC-IPHASH-RETENTION, CLIENT-SEC-V1-FIRST-PROFILE, CLIENT-SEC-MEASUREMENT-IP,
CLIENT-SEC-ORDER-PROTECT, CLIENT-SEC-APP-UI, CLIENT-SEC-NOTICE-LINK. (CLIENT-SEC-DOC-CLAIM,
CLIENT-SEC-VERIFY-ACTIVE, CLIENT-SEC-RESET-PROOF y CLIENT-SEC-DOC-ORACLE se cerraron con las
correcciones de arriba.)

**Pruebas** (al cerrar la fase 1, antes de la revisión; los números finales están en las dos
entradas de arriba)**.** Cada prueba se vio fallar antes de su código. Backend: `store/test_client_sec.py`,
155 pruebas; con los módulos de pagos, verificación, Google, invitaciones, registro, equipos
con serie, límites y correo: 862, 0 fallos, 3 omitidas (las de siempre: credenciales reales
y el `Caddyfile`). Cambiaron cuatro pruebas existentes: tres de pagos borran la evaluación
antes que el pedido (la protege, como ya hacían con los intentos de pago) y el contador de
rutas internas pasa de 87 a 88. Mutaciones de backend: 180, 11 sobrevivieron a la primera
pasada; 7 se cerraron con pruebas, 1 estaba mal planteada y se sustituyó, y 3 son
equivalentes (una condición de la migración que el mínimo ya hace, y la comprobación previa
de documento, que repite la regla de la base). Frontend: Jest 1123 en 107 suites, `tsc` y
lint sin errores (22 avisos anteriores); 41 mutaciones, 4 sobrevivieron y se cerraron.
La migración se deshizo y se volvió a aplicar en PostgreSQL. **No se corrió** la suite
completa del backend, Playwright, `npm run build` ni el ensayo de despliegue; el ancho de
la cabecera con el enlace nuevo no se midió en un navegador (por eso sólo aparece desde `xl`).

## 2026-10-11 — PAY-GUARD-03: la tercera auditoría — seis ajustes

Rama `feat/izipay-smartform-v4` (PR #110). **Sin migración, sin rutas, sin ajustes
nuevos.** La auditoría dio por cumplidos los puntos de aceptación; quedaban seis defectos
pequeños. En `master` y desplegado el 2026-10-11 (`dfc817a`). Nada se probó contra la pasarela real.

| | Defecto | Estado |
|---|---|---|
| 1 | El checkout de la web no tenía límite para una cuenta con sesión | CORREGIDO: el mismo límite por usuario que la app |
| 2 | «SDK web» con `IZIPAY_ENV` en mayúsculas: el guardia buscaba cobros del entorno equivocado | CORREGIDO |
| 3 | Una pausa volvía sola con una fila apagada por un cambio de producto | CORREGIDO |
| 4 | El preflight no avisaba de `PAYMENTS_PUBLIC_TEST=2` (y la aplicación lo lee encendido) | CORREGIDO: avisa de todo lo que no sea vacío, `0`, `false`, `no` u `off` |
| 5 | El servidor en marcha no decía que el interruptor estaba encendido | CORREGIDO: ATENCIÓN en la comprobación de estado |
| 6 | El rechazo de un cambio ofrecía pausar cuando la pasarela cobra por variables del servidor y no hay nada que pausar | CORREGIDO |

**Queda como deuda** (`docs/AUDIT_MEMORY.md`): PAY-CAP-ATOMIC, PAY-WEB-ORPHAN-ORDER,
PAY-FOREIGN-GOLIVE, PAY-RECONCILE-CAPACITY, PAY-DEFERRED-WINDOW, PAY-NOGATEWAY-500.

**Pruebas.** Cada prueba se vio fallar antes de su corrección; 12 mutaciones, todas
detectadas. 13 pruebas nuevas (`test_payment_audit3`, `test_preflight`). Módulos de
pagos, checkout, consola, medición, preflight, estado y despliegue: 1017, 0 fallos, 3
omitidas. Las pruebas de la comprobación de estado miran una tienda con el interruptor
apagado (las pruebas corren con él encendido); una de ellas fallaba cuando el pedido
era el número 24 y se corrigió. No se corrió la suite completa, Playwright ni el ensayo.

## 2026-10-11 — PAY-GUARD-02: la segunda auditoría — TEST por entorno, pausar pagos, «no se pudo preguntar»

Rama `feat/izipay-smartform-v4`. **Migración `0117_payment_attempt_origin` ampliada**
(no estaba en ningún historial): añade `IntegrationConfig.paused`. **Sin rutas nuevas**
(pausar y reanudar son acciones de la ruta de acciones que ya existía). **Un ajuste
nuevo, `PAYMENTS_PUBLIC_TEST`, apagado por defecto.** Decisión: DEC-PAY-07. No
desplegado. **Nada se probó contra la pasarela real.**

| | Hallazgo | Estado |
|---|---|---|
| 1 | La puerta de TEST ignoraba las claves de las variables del servidor, y revocar la consola volvía a ellas | CORREGIDO: depende del entorno de lo que cobra; `PAYMENTS_PUBLIC_TEST` es la única excepción; revocar no cede la tienda al entorno |
| 2 | Con la pasarela caída o rechazando, la palabra sólo se ofrecía con un único intento abierto | CORREGIDO |
| 3 | Un comprador podía mantener bloqueado para siempre apagar, revocar o cambiar | CORREGIDO: «Pausar pagos nuevos» |
| 4 | Si `Order/Get` contesta con error a una referencia sin usar, cada compra abandonada bloqueaba dos horas | CORREGIDO: es «no se pudo preguntar» (palabra y auditoría) |
| 5 | La app podía multiplicar sin límite las consultas a la pasarela | CORREGIDO: límite por usuario, tope de formularios, parada al primer fallo |
| 6 | Se preguntaba a una tienda por intentos abiertos con otra, y se cerraban | CORREGIDO |
| 7 | Un intento se cerraba al primer «no hay nada» | CORREGIDO: al final de su ventana |
| 8 | Veinte intentos nuevos por pasada dejaban sin turno a los ya consultados | CORREGIDO: una cuarta parte de la pasada es suya |
| 9 | Un rechazo con el formulario vivo no dejaba rastro | CORREGIDO |
| 10 | La tienda se guardaba cortada y se comparaba entera | CORREGIDO |
| 11 | Las credenciales de «SDK web» se imprimían con sus claves | CORREGIDO |
| 12 | A la app no se le decía por qué no recibía formulario; un cambio de pasarela fallaba el pedido | CORREGIDO (`code`, campo añadido) |
| 13 | La consulta previa a un cambio podía durar minutos | CORREGIDO: 20 segundos |
| 14 | El preflight aceptaba una dirección de API que la aplicación rechaza | CORREGIDO |
| 15 | Textos para quien opera que no decían lo que había pasado | CORREGIDO |

**Pruebas que cambiaron a propósito:** `KeysFromTheEnvironmentTest` fijaba el hueco del
hallazgo 1 (las claves de TEST del entorno cobraban a cualquiera) y ahora fija lo
contrario; tres pruebas del preflight llamaban «completo» a un archivo con claves de
TEST; las que esperaban el cierre a los 45 minutos lo esperan al final de la ventana; y
la consulta con credenciales de otra tienda ya no llega a preguntar.

**Para el propietario.** Cómo pausar los pagos y por qué: `docs/pagos-equipos-documentos.md`
§1.6. Las claves de TEST son sólo para MASTER vengan de donde vengan (§1.3).

**Para quien despliega.** `deploy/rehearsal.sh` no cambia. `deploy/preflight.py` sí:
`PAYMENTS_PUBLIC_TEST` encendido es ATENCIÓN, las claves de TEST del archivo ya no son
«OK» y `MICUENTAWEB_API_URL` tiene que ser la oficial.

**Pruebas.** Esta vez, cada prueba se escribió y se vio fallar antes de su corrección.
Mutaciones, una a una: 60, todas detectadas (una sobrevivió a la primera pasada y obligó
a añadir su prueba). Pruebas nuevas: 74 en `test_payment_audit2`, 5 en `test_preflight`
y 4 de Jest. Módulos de pagos, checkout, consola, medición, preflight y despliegue: 996,
0 fallos, 3 omitidas (las pruebas contra la pasarela real). Jest 1072 de 1072, `tsc` y
`lint` sin errores. **No se corrió en esta sesión** la suite completa de backend,
Playwright ni el ensayo Docker.

## 2026-10-11 — PAY-GUARD-01: cambios de pasarela, claves de TEST y lo que encontró la auditoría

Rama `feat/izipay-smartform-v4`. **Con migración (`0117_payment_attempt_origin`). Sin
rutas nuevas. Sin dependencias nuevas.** Decisiones: DEC-PAY-04, DEC-PAY-05, DEC-PAY-06.
En `master` y desplegado el 2026-10-11 (`dfc817a`). **Nada se probó contra la pasarela real: no hay credenciales.**

**1. Un cambio de pasarela que dejaría un cobro sin confirmar no se hace** (DEC-PAY-04).
Activar el otro producto, apagar o revocar el que cobra, cambiar de tienda o de entorno:
con «Mi Cuenta Web» cobrando, el servidor pregunta antes a la pasarela por los cobros
abiertos y rechaza el cambio (409, no cambia nada) mientras alguno pueda cobrarse o siga
sin resolver. `INTERRUMPIR` ya no lo salta; queda para «SDK web / Checkout», que no se
puede consultar, y para una pasarela que no responde, y deja en la auditoría los
intentos interrumpidos. Renovar las claves de la misma tienda y entorno sigue permitido.

**2. Las claves de TEST de la consola no son para compradores** (DEC-PAY-05). Sólo un
MASTER con sesión abre un pago; a los demás la tienda les dice que el pago en línea
todavía no está disponible. Un pedido pagado en TEST queda señalado en su intento y en
la auditoría.

**3. La auditoría independiente de la conciliación** (DEC-PAY-06): doce hallazgos.

| | Hallazgo | Estado |
|---|---|---|
| 1 | Tarjeta rechazada y luego aceptada en el mismo formulario, con la notificación del pago perdida: no se conciliaba nunca | CORREGIDO |
| 2 | Dos cobros de un pedido archivados como un pago normal; segundo formulario sin preguntar por el primero | CORREGIDO |
| 3 | Veinte compras abandonadas dejaban sin turno a un pago perdido; no se podía consultar una referencia | CORREGIDO |
| 4 | Una respuesta sin decidir sólo dejaba un aviso en el registro de la tarea | CORREGIDO |
| 5 | Varias pasadas a la vez escribían varios `payment_reconciled` | CORREGIDO |
| 6 | Una pasarela que rechaza a quien llama se consultaba por cada intento | CORREGIDO |
| 7 | Una respuesta cortada escapaba como excepción; lectura sin tope | CORREGIDO |
| 8 | El intento no guardaba tienda ni entorno | CORREGIDO (intentos anteriores a `0117`: como antes) |
| 9 | Un pago repetido volvía a pagar un pedido que había dejado de estarlo | CORREGIDO |
| 10 | Una redirección reenviaba la contraseña | CORREGIDO; servidor de la API fijado al oficial |
| 11 | Las credenciales se imprimían con su contraseña | CORREGIDO («Mi Cuenta Web»; las de «SDK web»: PAY-SDK-SECRETS-REPR) |
| 12 | `--hours 0`, firma por defecto, textos y registro de los fallos de integridad | CORREGIDO; los medios de pago de más de 2 h quedan como límite documentado |

**Pruebas que cambiaron, y por qué** (ninguna se relajó): las de la consola y las de
medición pagaban como comprador anónimo con claves de TEST de la consola; ahora pagan
como MASTER o con claves de producción simuladas. Un rechazo firmado deja el intento
esperando en lugar de rechazado (hallazgo 1). El orden de consulta es «quien más lleva
sin respuesta» en lugar de «el más reciente» (hallazgo 3).

**Para el propietario.** Los pasos de TEST cambiaron: `docs/pagos-equipos-documentos.md`
§1.3 (el pago de prueba se hace con la sesión de MASTER iniciada). Un cliente que dice
que pagó: `reconcile_payments --reference <referencia>` (§1.5). Qué hace falta saber
con claves de TEST: §1.5, al final.

**Deuda que queda registrada** (`docs/AUDIT_MEMORY.md`): PAY-GET-UNKNOWNS,
PAY-DEFERRED-WINDOW, PAY-TEST-ENV, PAY-TEST-BADGE, PAY-SDK-SECRETS-REPR, KRYPTON-GLUE,
PAY-RECONCILE-REHEARSAL.

**Pruebas.** RED antes que GREEN en lo nuevo de los cambios de pasarela y de las claves
de TEST; los hallazgos de la auditoría venían ya demostrados por sus propias sondas.
Mutaciones, una a una: 41 de las dos primeras partes y 59 de la tercera, todas
detectadas (cinco sobrevivieron a la primera pasada y obligaron a añadir su prueba).
Pruebas nuevas: 101 de backend (`test_payment_change_guard`, `test_payment_test_access`,
`test_payment_hardening`) y 3 de Jest. Módulos de pagos, checkout, consola, medición y
despliegue: 871, 0 fallos, 3 omitidas (las pruebas contra la pasarela real). Jest 1068
de 1068, `tsc` y `lint` sin errores. **No se corrió en esta sesión** la suite completa
de backend, Playwright ni el ensayo Docker.

## 2026-10-11 — IZIPAY-MCW-AUDIT-01: «Mi Cuenta Web» contra su documentación, y la consulta que faltaba

Rama `feat/izipay-smartform-v4`. **Sin migración. Sin rutas nuevas. Sin dependencias
nuevas.** Decisión: DEC-PAY-03. En `master` y desplegado el 2026-10-11 (`dfc817a`). **Nada se probó contra la pasarela real:
no hay credenciales.**

Se leyó la documentación oficial de la API REST V4 (inicio rápido del SmartForm, claves,
`Charge/CreatePayment`, IPN, retorno al navegador, estados, `Order/Get`, reglas de
notificación del Back Office, tarjetas de prueba, CSP) y se comparó con el código. La
tabla completa, con la página de cada punto, está en
`docs/pagos-equipos-documentos.md` §1.1.

**Lo que ya cumplía y no se tocó:** crear el pago (dirección, `Basic`, importe entero
en céntimos, `PEN`, `orderId` por intento), el guion y el tema oficiales como constantes
del código, la firma del IPN con la contraseña, el rechazo de la copia del navegador,
`PAID` como único pagado, la comparación de importe, moneda, tienda y referencia, el
pago único ante notificaciones repetidas, TEST y PRODUCCIÓN decididos por las claves, y
la consola (sólo MASTER, secretos cifrados y nunca devueltos).

**Diferencias encontradas y qué se hizo.**

| | Documentación | Antes | Ahora |
|---|---|---|---|
| Consulta si el IPN no llega | `Order/Get` devuelve las transacciones de una referencia | No existía (PAY-RECONCILE) | `reconcile_payments`: pregunta y paga por el mismo camino que una notificación |
| Firma del IPN | el ejemplo oficial calcula el hash tras cambiar `\/` por `/` | sólo la cadena recibida: una notificación con barras escapadas se rechazaba | se acepta también esa lectura, y se interpreta lo que cubrió la firma |
| Qué respuesta espera el IPN | falla si no es `200`–`206` o `301`/`302`/`303`/`307`/`308` | «sin verificar» | documentado; el código ya respondía así. Sin cambio |
| React | «requiere» `embedded-form-glue` | guion oficial insertado directamente | sin cambio: no se añaden dependencias (KRYPTON-GLUE) |
| CSP | abrir `static.micuentaweb.pe` si el sitio usa CSP | la política no restringe guiones ni conexiones | sin cambio: ya estaba fijada por una prueba |

**La consulta, en una frase:** para cada intento de «Mi Cuenta Web» que sigue esperando
(entre 3 minutos y 2 horas, los más recientes primero, hasta 20 por pasada), el servidor
pregunta `Order/Get`, sólo cree un cobro pagado y completo de esta tienda, esta
referencia y este entorno, y lo demás lo deja esperando. Detalle en
`docs/pagos-equipos-documentos.md` §1.5.

**Para el propietario.** Las claves de TEST se escriben en Configuración ›
Integraciones › «Izipay · Mi Cuenta Web»: los pasos están en
`docs/pagos-equipos-documentos.md` §1.3. En el servidor hay que añadir la línea de
`reconcile_payments` de `deploy/crontab.example`.

**Estado por punto del encargo.**

| Punto | Estado |
|---|---|
| SmartForm V4: crear el pago, `Basic`, `formToken`, importes, guion, CSP, errores | IMPLEMENTADO con pasarela falsa · BLOCKED/CREDENTIALS para la prueba real |
| IPN: firma, importe, moneda, pedido, tienda, estados, repetición, reintentos | IMPLEMENTADO con pasarela falsa · BLOCKED/CREDENTIALS |
| Configuración desde Panel › Integraciones | IMPLEMENTADO (INTEGRATIONS-CONSOLE-01, sin cambios) |
| Conciliación por `Order/Get` | IMPLEMENTADO con pasarela falsa · BLOCKED/CREDENTIALS |
| Pruebas y flujo en TEST | IMPLEMENTADO con pasarela falsa; las dos pruebas reales se omiten sin claves |
| Cambiar de proveedor o de claves sin romper cobros abiertos | PARCIAL en esta entrada; resuelto en PAY-GUARD-01 (arriba) |

**Deuda que queda registrada** (`docs/AUDIT_MEMORY.md`): PAY-RECONCILE para el otro
producto, PAY-TEST-PUBLIC, KRYPTON-GLUE, PAY-RECONCILE-REHEARSAL, PAY-SWITCH-PENDING.

**Pruebas.** RED antes que GREEN en cada regla nueva; después, 34 mutaciones, una a
una, todas detectadas (tres sobrevivieron a la primera pasada y obligaron a endurecer
sus pruebas). Backend completo: 6057 pruebas, 0 fallos, 6 omitidas (tres son las pruebas
contra la pasarela real, que piden claves). Módulos de pagos, consola y despliegue: 232,
0 fallos, 3 omitidas. Frontend sin cambios: Jest 1059 de 1059, `tsc` y `lint` sin
errores. La suite completa corrió antes de añadir dos pruebas de regresión, que sólo
están en la pasada de módulos. Sin Playwright ni ensayo Docker en esta fase.

## 2026-10-11 — #102–#108 en `master` y desplegados

Los siete PR apilados se fusionaron en orden, con commit de merge y CI verde en cada
cabeza: #102 → #103 → #104 → #105 → #106 → #107 → #108. `master` quedó en `3057dd2`,
con el mismo árbol que la cabeza de #108 (`7296372`), la que pasó la suite completa y
el ensayo.

**Desplegado el 2026-10-11, 16:32 (Lima).** El servidor pasó de `36c2fa4` a `3057dd2`
siguiendo `docs/despliegue-produccion.md` §7: copia previa `db-20261011-162832.sql.gz`
y `evidence-20261011-162832.tar.gz`, imágenes construidas con la web en línea,
`migrate --plan` con cuatro operaciones (`0113`–`0116`), `migrate` sin incidencias,
contenedores reemplazados y sanos, `deploy/healthcheck.sh` en verde, `manage.py check`
sin incidencias y sin errores en el registro. El `deploy/Caddyfile` local del servidor
no cambió. No se tocó la pasarela de pago ni ninguna variable.

**Antes de migrar** se leyó producción, sólo lectura: 1 empresa, 6 usuarios, 1 producto,
0 pedidos, 0 equipos, 0 cobros y ningún correo con más de una cuenta. No había pedidos
pagados sin entregar, así que ninguno quedó pidiendo identificar su equipo.

**Copia y vuelta atrás, comprobadas.** La copia previa se restauró en un PostgreSQL
desechable sin red (98 tablas, los mismos recuentos). Sobre esa copia, con la imagen
nueva, se aplicaron `0113`–`0116`, se deshicieron y se aplicaron otra vez: tras
deshacerlas el esquema es idéntico al de `0112`. La vuelta atrás es, en este orden:
`migrate store 0112` con la imagen nueva, `git checkout 36c2fa4`, levantar las imágenes
guardadas como `rollback-36c2fa4` (o `build`) y `up -d`. Volver al commit anterior no
deshace el esquema por sí solo. La otra vía es `deploy/restore.sh` con la copia previa.

**Comprobado en producción después**, sin crear cuentas, pedidos ni pagos: tienda,
producto, carrito, acceso, recuperación, verificación, checkout, servicios y panel
responden 200; catálogo y categorías 200; las rutas nuevas de plantillas y de
identificación de equipos responden 401 sin sesión; las rutas de notificación de pago
responden 405 a una lectura (no se envió ninguna notificación). En la base: índice
único del correo creado, tabla de equipos identificados vacía, columna `price_override`
conservada (deuda SERIAL-PRICE-DROP) y fuera del modelo, el producto existente sigue
publicado. Las dos plantillas salen con una hoja y nueve cabeceras.

**Falta, y sólo puede hacerlo el propietario con su sesión:** entrar, registrar una
cuenta y verificarla con el código, crear un producto «sólo stock interno», descargar y
subir las dos plantillas, vender un equipo en caja identificándolo, y entregar un
pedido web identificando su equipo. La tienda sigue sin poder cobrar en línea: la
pasarela no tiene credenciales (fase aparte).

## 2026-10-11 — IMPORT-SPLIT-01: dos cargas diferenciadas, cada una con su plantilla de una hoja

Rama `feat/bulk-import-split`, apilada sobre `feat/serial-pick`. **Sin migración.**
Decisión: DEC-IMPORT-SPLIT-01. En `master` y desplegado el 2026-10-11 (`3057dd2`).

Reutiliza lo que ya había: el importador de productos con «Destino» (#105), el de
equipos (`unit_import_services`) y el Kardex (`receive_units`). No añade un importador
ni otro camino al stock.

**Qué cambia.**
- **Plantillas de una hoja.** `carga-masiva-productos.xlsx` (hoja «Productos») y
  `carga-masiva-equipos.xlsx` (hoja «Equipos»): cabeceras y nada debajo. La ayuda pasa a
  una nota en cada cabecera y a la pantalla.
- **Productos y accesorios.** Categorías de la empresa en una lista, leída al descargar;
  imágenes opcionales, editables después en la ficha; «Destino» con sus dos valores,
  aparte de «activo». No mueve stock: una columna de stock, serie o IMEI se dice a la
  vista que no entra por ahí.
- **Equipos.** Una fila por unidad, serie obligatoria; serie sola, serie + IMEI o serie
  + dos IMEI según lo que lleve el producto. Listas de sucursal (las de quien carga) y
  de condición. Una columna de cantidad o de stock rechaza el archivo.
- **Listas que ofrecen y no bloquean**, como en los archivos del propietario. Si los
  nombres de categorías o sucursales no caben en una lista de celda, la plantilla sale
  sin ella y el dato se escribe.
- **Tres entradas en el menú con nombre propio:** «Carga de productos», «Carga de
  equipos» (nueva) y «Carga de stock». Antes había dos «Carga masiva».
- **Compatibilidad.** Los archivos hechos con las plantillas anteriores se importan
  igual.

**Sin cambio:** previsualización, errores por fila, aplicación todo o nada, auditoría
(`product_import_applied`, `stock_units_import_applied`), permisos (`products.manage`,
`inventory.adjust`) y aislamiento por empresa y sucursal.

**Decisiones del propietario (2026-10-11).**
- Un IMEI en una fila cuyo producto no está marcado «lleva IMEI» se guarda y se avisa;
  no se rechaza. La regla de «Registrar equipo» no cambia. Queda trazado en la fila, en
  el resumen del trabajo y en la auditoría de la carga, con la cuenta y sin los IMEI.
- El IMEI 2 es opcional. No se añade una capacidad «doble IMEI» por producto ni una
  migración. Cuando viene, se valida su formato, su dígito de control y su unicidad.
- Menú: «Carga de productos», «Carga de equipos» y «Carga de stock».

## 2026-10-11 — SERIAL-PICK-01: el equipo que sale es el que alguien identificó

Rama `feat/serial-pick`, apilada sobre `fix/register-race`. **Con migración**
(`0116_serial_pick`). Decisión: DEC-SERIAL-02. En `master` y desplegado el 2026-10-11 (`3057dd2`).

**Qué pasaba.** Un producto con serie se vendía como «uno de ellos»: el sistema tomaba
el equipo más antiguo de la sucursal y la nota imprimía ese IMEI, fuera cual fuera el
que se entregaba. Si se entregaba otro, quedaba vendido un equipo que seguía en la
tienda y la garantía a nombre de la serie equivocada.

**Qué hay ahora.**
- **Caja.** Nada con serie se vende sin decir qué equipo. Se escanea su IMEI o su serie,
  o se escribe a mano si el lector no lee. A mano: el IMEI se valida (15 dígitos y su
  dígito de control), el sistema muestra qué equipo es —modelo, estado, IMEI y serie— y
  la persona lo confirma. Queda registrado que fue a mano y quién lo hizo. Hasta que cada
  línea con serie tiene sus equipos, «Cobrar» está apagado y el servidor rechaza la venta.
- **Pedido web.** El pago aparta un equipo; cuál sale lo dice quien lo entrega, en la
  ficha del pedido («Equipos que se entregan»), con el lector o a mano y la misma
  validación. Puede ser otro equipo del mismo modelo: el apartado vuelve al estante y el
  cambio queda en el Kardex. Sin identificar, el pedido no pasa a «enviado» ni a
  «entregado». Lo entregado ya no se cambia.
- **Documentos.** La nota de venta y el ticket imprimen el equipo identificado, y nada
  antes de que alguien lo identifique.
- **Precio.** Se retira el «precio propio» del equipo: se cobra el del producto.
- **Dos pedidos del mismo modelo.** Mientras nadie los identifique, cualquiera de las
  cajas apartadas sirve para cualquiera de los dos pedidos.
- **Devoluciones.** Un equipo devuelto antes de entregarse deja de ser el del pedido, que
  vuelve a pedir uno. Devuelto después, la venta lo sigue nombrando.
- **Lo que salió no se cambia**, aunque el pedido se devuelva a un estado anterior.
- **La app (API v1)** identifica y quita equipos de un pedido igual que el panel.
- **Lo anterior.** Las ventas ya entregadas quedan registradas como «asignado por el
  sistema (regla anterior)» y sus documentos se reimprimen igual. Un pedido web pagado
  antes del cambio y aún sin entregar pedirá identificar su equipo.

**Lecturas que el propietario debe conocer.**
- «Igual que en caja al entregar» se aplicó como obligatorio: no hay «enviado» ni
  «entregado» sin identificar.
- El producto no tiene campos de modelo ni de color: se muestra su nombre, que los
  lleva, además del estado, el IMEI y la serie.
- Si fue lector o a mano lo declara el panel (por el ritmo de las teclas o el botón «a
  mano»). Un lector lento se trata como escrito a mano: pide confirmar, no deja pasar.

**Deuda.**
- SERIAL-PRICE-DROP: la columna `price_override` sigue en la base, sin uso. Se borra en
  la versión siguiente, cuando ninguna versión en línea la lea.
- La caja registra en auditoría quién identificó cada equipo, sin la dirección de red
  (las ventas de caja no la llevan en ninguna de sus líneas de auditoría).
- SERIAL-TRANSFER y SERIAL-COUNT siguen pendientes.

## 2026-10-08 — REGISTER-RACE-01: un correo, una cuenta, también en la base

Rama `fix/register-race`, apilada sobre `feat/product-visibility-import`. **Con
migración** (`0115_user_email_unique_ci`). Decisión: DEC-REGISTER-01. En `master` y desplegado el 2026-10-11 (`3057dd2`).

**Qué pasaba.** El registro preguntaba «¿este correo ya está?» y después creaba la
cuenta. Dos peticiones en el mismo instante oían «no» las dos y creaban una cada una.
Desde ahí ese correo no podía verificarse, ni pedir otra verificación, ni recuperar la
contraseña: todo eso se niega a elegir entre dos cuentas. Una ráfaga dejaba un correo
bloqueado para siempre. Reproducido: cinco registros simultáneos, cinco cuentas.

**Qué hay ahora.**
- La base rechaza una segunda cuenta con el mismo correo, sin distinguir mayúsculas
  (índice único sobre `UPPER(email)`, la misma expresión con que el código compara un
  correo). Las cuentas sin correo no cuentan.
- Un correo de cuenta se escribe con letras sin tildes ni caracteres especiales: una
  dirección como «ınfo@tienda.com» (con «ı» sin punto) pasa por otra y la base las
  considera la misma.
- Quien pierde la carrera recibe la misma respuesta que quien llega tarde: «Este correo
  ya está registrado». Sin error 500 y sin nada a medio escribir. Lo mismo con un nombre
  de usuario, y con la entrada con Google.
- La migración **se detiene** si ya hay duplicados: dice cuántos, no cuáles, y no fusiona
  ni borra nada.
- `python manage.py list_duplicate_emails` los lista para que una persona decida (sólo
  lectura; el correo sale enmascarado).

**Producción, consultado el 2026-10-08 (sólo lectura):** 6 cuentas, **0 correos
duplicados**, ninguna sin correo y ninguna con caracteres no ASCII. La migración no
encontraría nada que la detenga. La base usa `en_US.utf8`.

**Revisión independiente antes del PR:** la primera versión ponía el índice sobre
`LOWER(email)`. El código compara con `UPPER`, y en una base UTF-8 —la de producción lo
es— «ınfo@» e «info@» son la misma dirección para `UPPER` y distintas para `LOWER`: dos
cuentas seguían cabiendo. Corregido, con dos pruebas antiguas que la regla rompía y
que la corrida parcial no había ejecutado.

**Deuda:** `createsuperuser` con un correo ya usado termina en un error de la base que
cita el correo (sólo en la terminal de quien administra).

## 2026-10-08 — PRODUCT-DESTINATION-01: «sólo stock interno» y la plantilla de carga masiva

Rama `feat/product-visibility-import`, apilada sobre `feat/mail-verification-code`. **Con migración**
(`0114_product_is_published_online`). Decisión: DEC-PRODUCT-DEST-01. En `master` y desplegado el 2026-10-11 (`3057dd2`).

**Qué hay.** Un producto tiene un dato nuevo, independiente de «activo»:
`Product.is_published_online`. En `false` es **«sólo stock interno»**: sigue en
inventario y se vende en caja y en servicio técnico según los permisos de cada persona,
y no existe para la tienda en línea: ni catálogo, ni búsqueda, ni su dirección, ni
carrito, ni compra, ni campañas, ni reseñas. Todos los productos existentes quedan
publicados, como estaban.

**Dónde se decide.** En la ficha del producto («Destino») y en la carga masiva (columna
«Destino»). Lo cambia quien puede gestionar productos; queda en el registro de auditoría.

**Carga masiva.**
- La columna «Destino» —y «Destino (pendiente web)», como venía en la plantilla del
  propietario— se reconoce sola, se valida y se ve en la vista previa. Vacía: lo nuevo se
  publica, lo existente no cambia. Un archivo de antes de esta columna se importa igual.
- La plantilla descargable trae las categorías **de esa empresa** en una hoja
  «Categorías» y las ofrece como lista en la columna «Categoría»; «Destino» también es
  una lista. Los códigos van como texto. Las imágenes siguen siendo opcionales y se
  añaden o cambian después desde la ficha (la galería que ya existía).
- En la pantalla se puede elegir una categoría para las filas que no traen una. Se
  comprueba que es de esa empresa.
- Ninguna categoría está escrita en el código.

**Lo que no cambia.** Caja, inventario, traslados, recuentos y servicio técnico ven y
usan estos productos como cualquier otro. «Activo» significa lo mismo que antes.

**Deuda y límites conocidos**
- Un producto que deja la web estando en un carrito: el carrito sigue abriendo y la
  compra se rechaza, igual que con un producto desactivado.
- La imagen de un producto que deja la web sigue respondiendo por su dirección de 32
  caracteres, igual que la de un producto desactivado (PRODUCT-IMAGE-HIDDEN).
- Las categorías públicas no cuentan productos: una categoría cuyos productos son todos
  internos se sigue listando, vacía.
- **Orden de unión (decisión del propietario, 2026-10-08):** primero el código de
  verificación (MAIL-TEMPLATE-01 3A, migración `0113`); esta rama va apilada sobre ella
  y su migración es la `0114`.
- Un pedido creado mientras el producto estaba publicado se puede terminar de pagar
  después de que deje la web (igual que con un producto desactivado).
- Una campaña enlazada a un producto interno se sigue pudiendo publicar; sale sin el
  enlace al producto.
- No se probó en navegador real (sólo backend y Jest).

**Revisión independiente antes de commitear:** dos fugas reales —un perfil de columnas
recordado hacía ignorar «Destino» y publicaba lo que debía quedar interno; el checkout
de la app confirmaba que un producto interno existe y daba su nombre— y un defecto más,
todos corregidos con su prueba.
## 2026-10-08 — MAIL-TEMPLATE-01 (fase 1 de 3): los correos llevan la plantilla de la tienda

Rama `feat/mail-template`, desde `master` `6266402` (#101). Sin migraciones y sin
variables de entorno nuevas. Decisión: DEC-MAIL-01. En `master` y desplegado el 2026-10-11 (`3057dd2`).

**Qué hay.** Un motor de correo (`backend/store/mail/`) que rellena una sola plantilla
HTML —la que entregó el propietario, sin editar— con un diccionario de datos, y produce
con los mismos datos la versión de texto plano. Cinco correos lo usan ya: verificar
correo, restablecer contraseña, invitación de personal, compra confirmada (con su PDF) y
aviso interno de pedido. Guía: `docs/correos.md`.

**De quién es la plantilla.** Su pie lleva el nombre, la dirección, el teléfono y las
redes de una tienda; `store/mail/plantilla/marca.json` dice de cuál. La usan los correos
de esa empresa, y los de plataforma sólo si `DEFAULT_STOREFRONT_COMPANY_SLUG` es esa
empresa (en producción lo es) y la persona no lo pidió desde la dirección de otra.
Cualquier otra empresa conserva el correo neutro de antes.

**Un correo no se pierde por cómo se ve.** Si la plantilla no se puede rellenar —falta
la razón social o el RUC, un dato no cumple el contrato, falla el motor— sale el correo
neutro y queda un error en el registro, sin el cuerpo. Enviar se intenta una sola vez,
con o sin plantilla.

**Revisión independiente antes del PR:** sin hallazgos graves; dos defectos (un correo
podía salir dos veces si el servidor fallaba al confirmar; la plantilla en correos de
cuenta pedidos desde la dirección de otra empresa) y cinco menores, todos corregidos con
su prueba. El ensayo de producción detectó por su cuenta el primero (el doble de espera
con el servidor de correo mudo).

**Vista previa**, sólo con `DEBUG`: `/api/dev/mail-preview/`. En producción responde 404.

**Dependencia nueva:** `chevron==0.14.0` (Mustache en Python puro, MIT).

**Fase 2** (rama `feat/mail-template-notifications`, sobre la fase 1): los avisos de
`notification_services` y la prueba del servidor de correo salen con la plantilla. De
los 15 eventos, hoy van por correo cuatro (`EMAIL_WORTHY_EVENTS`); esa decisión no se
toca. Un aviso lleva un botón a donde está el detalle, nunca el detalle; y sólo cuando
esa página se lo va a mostrar a quien lo recibe.

**MAIL-TRACKING-LINK (decidido por el propietario el 2026-10-08):** el aviso de una
reparación lleva al cliente su enlace de seguimiento, tenga cuenta o no. Sólo al cliente
de esa reparación; un enlace revocado no se recrea; la copia del personal no lo lleva.

**Fase 3**, aprobada por el propietario el 2026-10-08, en tres PR:

- **3A · código de verificación** (rama `feat/mail-verification-code`, sobre la fase 2):
  el correo de verificación lleva enlace y código de 6 dígitos. Migración
  `0113_account_token_code`. Decisión DEC-MAIL-03.
- **3B · garantía y posventa:** pendiente. Va después de SERIAL-PICK-01, que deja
  registrado qué equipo se entregó: el correo de garantía sólo saldrá con un equipo
  identificado por una persona.
- **3C · promociones con consentimiento y baja:** pendiente.

## 2026-10-07 — STAFF-ONBOARDING-01: una persona invitada siempre puede terminar

Rama `fix/staff-invitation-onboarding`, desde `master` `54b26ac` (#98). Sin migraciones.
Decisión: DEC-ONBOARD-01. En `master` desde el 2026-10-08: PR #100, merge `36c2fa4`.

**Desplegado el 2026-10-08, 10:09 (Lima).** El servidor pasó de `9fd9536` a `36c2fa4`
siguiendo `docs/despliegue-produccion.md` §7: copia previa `db-20261008-100724.sql.gz`
y `evidence-20261008-100724.tar.gz`, imágenes construidas con la web en línea,
`migrate --plan` sin operaciones, `check --deploy` con el único aviso esperado
(`security.W008`), contenedores reemplazados y sanos, sin errores en el registro.

Comprobado en producción después: tienda, acceso, registro, invitación, recuperación y
privacidad responden 200; `/api/dev/demo-accounts` 404; una invitación inexistente
responde 404 con un solo mensaje; la pantalla de invitación es la nueva. Recuentos
iguales antes y después: 4 usuarios, 2 de ellos inactivos, 1 superusuario, 0 membresías,
2 invitaciones pendientes; la verificación de correo sigue activa.

**El caso real, confirmado con los datos del servidor** (sólo recuentos): las dos
invitaciones pendientes siguen vigentes y la cuenta de cada una estaba registrada y sin
verificar. Es la primera de las variantes descritas abajo. Con el código nuevo cada
persona abre su invitación, pide «Establecer mi contraseña», elige una y acepta; no hubo
que tocar ninguna cuenta a mano.

**Qué pasaba en producción.** Una persona abría su invitación, veía «Crear cuenta» y al
registrarse se le decía que la cuenta ya existía. No conocía ninguna contraseña que
sirviera y no podía terminar.

**Causa.** La invitación y el registro coinciden en quién es alguien (comparan el correo
sin mayúsculas ni espacios), así que no era un desacuerdo. Era el recorrido:

1. la invitación mandaba al registro ordinario, que además se abría en la pantalla de
   iniciar sesión y sin el correo;
2. con la verificación de correo activa (producción), registrarse crea una cuenta
   INACTIVA y envía un segundo correo;
3. desde ahí el correo «ya está registrado», la cuenta no puede iniciar sesión y la
   recuperación de contraseña la ignoraba por no estar activa.

Reproducido con los ajustes de producción antes de tocar nada. Ninguna prueba recorría el
camino entero con la verificación activa. Lo que no se pudo saber desde el código: cuál
de las variantes sufrió la persona real (cuenta a medio crear, cuenta abandonada de
antes, o un nombre de usuario ya ocupado).

**Qué cambia.**

| Caso | Antes | Ahora |
|---|---|---|
| El correo no tiene cuenta | Registro ordinario: cuenta inactiva, segundo correo, sin vuelta | «Crear mi cuenta» abre el registro con el correo de la invitación, que no se puede cambiar. La cuenta nace activa: el enlace ya prueba el buzón. Queda dentro y de vuelta en la invitación |
| Tiene cuenta y sabe la contraseña | Iniciar sesión y aceptar | Igual |
| Tiene cuenta y no la sabe, o nunca tuvo una (Google) | Sin enlace desde la invitación y sin vuelta | «No conozco mi contraseña» pide la recuperación de siempre para ese correo; el enlace vuelve a la invitación y dice con qué usuario se entra |
| Cuenta registrada y nunca verificada | No entraba, no se registraba, no recuperaba | La invitación lo dice («a medio terminar») y ofrece establecer la contraseña; al hacerlo la cuenta queda activa |
| Sesión de otra cuenta | No se podía aceptar | Igual, y se puede cerrar esa sesión ahí mismo |

- La contraseña la elige siempre la persona. Nadie más la escribe ni la ve, y no se
  envía ninguna por correo.
- Aceptar sigue exigiendo una sesión del correo invitado: lo comprueba el servidor.
- La recuperación también sirve a una cuenta registrada y nunca verificada, con o sin
  invitación. Una cuenta apagada después de haber sido verificada no se reactiva.
- El enlace de recuperación sólo puede volver a una invitación; cualquier otra
  dirección se descarta, en el navegador y en el servidor.
- `GET /api/staff/invitations/accept/` añade `account_state` (`none`, `active`,
  `unverified`); `POST /api/auth/password-reset/confirm/` añade `username`. Lo demás no
  cambia, y las invitaciones ya enviadas siguen sirviendo.

**Lo que encontró el navegador real**, que las pruebas unitarias no:
- La lectura de una invitación tiene un cupo por red (20 por minuto). La pantalla
  preguntaba de más y, con el cupo agotado, decía «Invitación no válida». Ahora pregunta
  una vez, conserva lo que sabía y distingue «no pudimos comprobarla».
- Si la invitación no se puede leer, el registro no sigue sin ella.
- Dos cuentas con el mismo correo hacían que pedir la recuperación respondiera 500.

**Lo que encontró la revisión de seguridad independiente**, antes de abrir el PR:

| | Qué | Corrección |
|---|---|---|
| P1 | El registro guardaba la cuenta activa y después miraba la invitación. Un token malformado hacía fallar esa consulta: respuesta 500 y una cuenta activa, sin verificar, en cualquier correo | La decisión se toma antes de crear la cuenta, que se escribe una vez y en su estado final junto con su enlace de verificación. Lo que no tiene forma de token no se consulta; una consulta que falla es un «no» |
| P2 | Una cuenta terminada por recuperación seguía pareciendo «nunca verificada»: apagada después, una recuperación la habría reactivado | Al terminarla se gastan sus enlaces de verificación |
| P3 | La vuelta a la invitación en el correo de recuperación sólo se comprobaba por su forma | Se conserva sólo si es una invitación vigente de ese mismo correo |
| P3 | Reenviar la verificación de un correo con dos cuentas respondía 500 | Misma respuesta discreta que un correo desconocido |

Aceptado y dicho, no corregido: **para un correo sin cuenta, el enlace de invitación
basta por sí solo** para crear la cuenta y aceptar. Antes hacía falta leer además un
segundo correo. Es la consecuencia de que la invitación pruebe el buzón (DEC-ONBOARD-01)
y es lo que desbloquea a quien recibe una; lo acotan su caducidad de siete días, el uso
único, la revocación y el reenvío, que anula el enlace anterior. Decide el propietario.

**Verificación**

| Medida | Antes (`master` `54b26ac`) | Después |
|---|---|---|
| Backend, suite completa en PostgreSQL | 5679, 0 fallos, 5 omitidas | 5714, 0 fallos, 5 omitidas (35 nuevas), sobre `6264176` |
| Jest | 936/936 | 977/977: 37 nuevas, más las 4 que trajo #99 al unir `master` |
| Tipos · lint | limpio · 0 errores, 22 avisos | limpio · 0 errores, los mismos 22 avisos |
| Navegador, specs de personal y de sesión | 20/20 | 22/22, 0 omitidas |
| Navegador, con verificación de correo obligatoria | no se probaba | los dos recorridos nuevos, 2/2 |
| `manage.py check` · `makemigrations --check` | — | sin incidencias · sin cambios: 0 migraciones |
| Ensayo de producción | — | `ENSAYO: OK` sobre `25b6666`: 149 comprobaciones y 49 pasos de navegador; no deja nada en el equipo |

- Pruebas nuevas vistas primero en rojo: 15 de las 28 iniciales de backend fallaban contra
  el código anterior; las 7 de la revisión, también.
- Mutaciones: 17 reglas del backend y 12 del frontend rotas a propósito; todas detectadas
  menos una, que es la segunda capa de una defensa doble (la forma del token) y cuya
  ausencia sigue cubierta por la primera.
- Revisión de seguridad independiente: 1 P1, 1 P2 y 2 P3 corregidos con prueba; un P2 de
  diseño aceptado y dicho arriba.
- Corridas del ensayo que NO se cuentan, y por qué: una con el equipo en reposo (falló
  el inicio de sesión del navegador); dos en las que `pip install` falló al construir la
  imagen sin caché (intermitente: la misma imagen construye bien por separado, y el
  resto de esas corridas pasó); y una que destapó un fallo que ya estaba en `master`:
  desde #99 el aviso de cookies nombra a Google Analytics y la comprobación «sin
  Continuar con Google» buscaba esa palabra en la página de acceso. Ahora busca el botón.

**Deuda que deja**
- LOGIN-BY-EMAIL: se inicia sesión con un nombre de usuario, que la persona tiene que
  elegir y recordar. La recuperación ya se lo dice; entrar con el correo sería mejor.
- INVITE-REGISTER-USERNAME: el registro desde una invitación pide un nombre de usuario;
  si está ocupado, se dice y hay que elegir otro.
- VERIFY-RESEND-UI: reenviar la verificación existe en la API y ninguna pantalla lo
  ofrece. Ya no bloquea a nadie: la recuperación termina esas cuentas.
- INVITE-PENDING-LIST: una persona con sesión no ve sus invitaciones pendientes si
  pierde el correo; la empresa puede reenviarla.

## 2026-10-07 — Aviso de medición y renovación del consentimiento

**PARCIAL · pendiente de publicación y validación del responsable.** Se prepara `/privacy`,
con identidad y contacto del tenant, datos de navegación y compra, envío al confirmar
el pago, proveedores, conservación técnica y cambio de preferencias. Enlaces desde
el banner y pie; consentimiento v2: las respuestas del aviso anterior no habilitan
medición. No se cambian conversiones, credenciales ni ajustes de producción.

El aviso describe medición, no sustituye la política completa de cuentas, pedidos,
comprobantes y servicio técnico. No se declara cumplimiento legal, ni se acepta en
nombre del titular la declaración de Google. Antes de publicar: validar identidad y
contacto configurados, conservación de Analytics y política para las demás finalidades.

## 2026-10-07 — CHECKPOINT 2: servidor preparado, despliegue pendiente

**PARCIAL · 25% · BLOCKED/OWNER-DATA.** El propietario autorizó `GO AWS` para
crear y configurar el servidor; `GO DNS` y la apertura pública son autorizaciones
independientes y siguen pendientes. Baseline verificado por fetch: `c5f8c935a8b16072a6424184fc814efbe1babaf1`
(#95). FRESH-PRODUCTION-DATA-01 está IMPLEMENTADO / MERGED.

- AWS: cuenta BlackDogStore terminada en 7704; Lightsail `blackdogstore-prod-01`,
  `sa-east-1a`, Ubuntu 24.04 LTS, 4 GB RAM, 2 vCPU, 80 GB SSD, US$24/mes.
- Static IP `blackdogstore-prod-ip`: `54.94.236.23`, adjunta; IPv6 desactivado.
  Firewall AWS: sólo SSH desde la IP administrativa y Lightsail browser SSH.
  HTTP/HTTPS cerrados; sin balanceador, CDN, snapshots automáticos ni otros servicios.
- Docker 29.8.2 / Compose 5.6.0, usuario `deploy` en grupo docker, UFW activo,
  swap 2 GiB, hora America/Lima sincronizada. Repositorio limpio en
  `/srv/blackdogstore`, HEAD exacto del baseline. Directorio 750, backups 700.
- Los tres secretos de arranque se generaron directamente en el servidor; archivo
  `deploy/.env.production` propiedad de deploy, 600; sin imprimir ni copiar valores.
  `compose config --quiet`: OK. Preflight: CONFIGURACIÓN INCOMPLETA,
  exclusivamente por `ORDER_NOTIFICATION_EMAIL`; SMTP e Izipay quedan para el panel.
- Cloudflare autenticado: zona `blackdogstoreperu.com` con cero registros. Propuesta
  pendiente de `GO DNS`: A `@` y A `www` hacia la Static IP, DNS only, TTL Auto.
  No se modificó DNS, nameservers ni proxy.
- El launch script de Lightsail falló antes de instalar por el envoltorio sh
  (`pipefail`); se ejecutó explícitamente con Bash y se comprobó su finalización.
  Actualizaciones oficiales aplicadas y reinicio verificado: Docker, UFW, swap
  y Compose config correctos después de arrancar con el kernel actualizado.
- Sin contenedores, base, migraciones, bootstrap, MASTER, cron ni tráfico público.
  Build, healthcheck y backup/restore reales pendientes. No se tocó código productivo
  ni el árbol principal del propietario. Analítica y pagos permanecen sin configurar.

25% = plan/servidor 10% + host 15%; los otros bloques no se dan por terminados.
No es READY FOR PRODUCTION. Siguiente dato: destinatario real de avisos de pedidos;
después preflight, imágenes, PostgreSQL vacío, migrate y bootstrap, sin Caddy hasta DNS.

## 2026-10-07 — FRESH-PRODUCTION-DATA-01: producción nace de una base vacía

Rama `feat/fresh-production-data-01`, desde `master` `52a4ba3` (documentación de #94 sobre
`a1d2a29`, merge de #93). Sin migraciones, sin cambios de modelo, de API ni de frontend.
Decisión: DEC-FRESH-DATA-01. Operación: `docs/despliegue-produccion.md` §4.3, §4.4 y §5.
Nada publicado y nada creado en AWS.

**Qué se midió.** PostgreSQL vacío, las 154 migraciones, `DEBUG=False`, ninguna semilla:

| | Filas | Clase |
|---|---|---|
| Usuarios, membresías, invitaciones | 0 | — |
| Clientes, equipos, órdenes de servicio, pedidos, pagos, carritos, reseñas | 0 | — |
| Movimientos de stock, documentos fiscales, integraciones, medición | 0 | — |
| Roles · áreas · estados de reparación · series internas · lista de calidad | 5 · 7 · 12 · 2 · 1 | estructura |
| Empresa piloto, sucursal y configuración (`0015`, `0028`) | 1 · 1 · 1 | tenant piloto |
| Portada: 5 preguntas, 8 servicios, campaña «iPhone 18 Pro Max» publicada (`0075`, `0078`) | — | contenido piloto, aprobado |
| Categorías iPhone y Accesorios (`0002`) | 2 | tenant piloto, aprobadas |
| **iPhone 15 Pro, Apple Watch Series 9, AirPods Pro, con 10, 15 y 20 unidades** (`0002`, `0025`) | 3 | **dato de ejemplo** |

Los tres productos salían por `/api/products/` y se podían comprar: 45 unidades que no
existen, sin una línea de Kardex.

**Qué cambia.**
- `manage.py bootstrap_pilot_store`: retira esos tres productos y su stock sólo si están
  exactamente como los dejó la migración, nada los referencia y la base no tiene
  actividad; si no, se niega y no cambia nada. Deja a la tienda piloto con sus cinco
  categorías aprobadas (iPhone, Mac, iPad, Apple Watch, Accesorios). Sin `--apply` sólo
  informa. Repetirlo no hace nada.
- Tres guardas añadidas tras la revisión del propietario en el PR: se niega si quedan uno
  o dos de los tres productos; no se ejecuta con `DEBUG` activo; y con la base ya en uso
  no escribe nada, ni para reponer una categoría que la tienda quitó.
- No es una migración: correría también en cada base de desarrollo y de pruebas.
- Es de la tienda piloto: una empresa nueva no hereda categorías, campaña ni productos.
- El ensayo mide la base recién migrada (paso 3b) y al primer administrador.

**MASTER.** Es `is_superuser`, se crea con `createsuperuser` y no hay contraseña en el
repositorio, en las migraciones ni en los archivos de variables. Medido: sin membresía
tiene las 44 capacidades en la empresa que nombre, ve la consola de integraciones y usa
el panel entero; no figura como personal ni como vendedor de caja. No se le da una
membresía por ser superusuario.

**Login.** La tarjeta «Accesos de desarrollo» no entra en los archivos que sirve el build
de producción y `/api/dev/demo-accounts/` responde 404 con `DEBUG=False`.

**Verificación**

| Medida | Resultado |
|---|---|
| Línea base, `master` `52a4ba3` (código de `a1d2a29`) | CI backend 5654, 0 fallos, 5 omitidas · ensayo 139 + 49 (CHECKPOINT 1B) |
| Pruebas nuevas (`test_pilot_bootstrap`) | 25/25. Primero en rojo: las 17 iniciales porque el comando no existía; las 8 de las tres guardas, 7 fallaban contra el comando anterior |
| Mutaciones | 11 reglas del comando rotas a propósito sobre la versión final (`DEBUG`, catálogo parcial, actividad sin productos, comprobación tras escribir, referencias, actividad, edición, stock, empresa, simulación, orden): las 11 detectadas |
| Backend, suite completa en PostgreSQL, sobre `3b63400` | 5679 pruebas, 0 fallos, 5 omitidas |
| `manage.py check` · `makemigrations --check` | sin incidencias · sin cambios: 0 migraciones nuevas |
| Ensayo de producción (`sh deploy/rehearsal.sh`), sobre `3b63400` | `ENSAYO: OK`, 149 comprobaciones (10 nuevas) y 49 pasos de navegador; no deja nada en el equipo |
| Base nueva, tras `bootstrap_pilot_store --apply` (ensayo, paso 3b) | `Product=0 \| BranchStock=0 \| StockMovement=0`; categorías: iPhone, Mac, iPad, Apple Watch, Accesorios; campaña publicada: 1; usuarios: 0 |
| Segunda empresa (prueba) | 0 categorías, 0 campañas y 0 productos heredados; una con un producto del mismo slug lo conserva |
| Primer administrador (ensayo, paso 6) | tras `createsuperuser`: 1 usuario, MASTER, 0 membresías, 0 cuentas de demostración |

Frontend sin cambios: Jest, tipos, lint, build y Playwright no se repitieron.

**Deuda que deja**
- FRESH-CATEGORY-ORDER: el comando da posición a una categoría aprobada sólo si su orden
  es 0, el valor por defecto. Una tienda que hubiera puesto una a propósito en 0 la vería
  moverse.
- FRESH-SAMPLE-DEV: las bases de desarrollo y de pruebas siguen naciendo con los tres
  productos de ejemplo. Es deliberado: las pruebas los usan.
- La campaña «iPhone 18 Pro Max» queda publicada sin producto que la respalde hasta que
  se cargue el catálogo real.

## 2026-10-07 — CHECKPOINT 1B: revalidación del master actual

**READY FOR CHECKPOINT 2**, pendiente de aprobación del propietario para crear
Lightsail. Nada creado en AWS, nada publicado y ningún cambio en el árbol principal.
Dominio comprado por el propietario: `blackdogstoreperu.com`.

SHA ensayado: `a1d2a29a11f324071b849f0100ccc85d4a756bb1`, merge de #93.
FIX-MEAS-LOG-TEST-01 queda IMPLEMENTADO: defecto exclusivo del test, sin cambio
productivo. CI backend completo sobre `dff943f7a240c7c101742b584e5baaac7dc0f0d1`:
5654 pruebas, OK, 5 omitidas (3 de catálogo sin capacidades reservadas y 2 de
pasarelas reales sin credenciales). El árbol de código de ese HEAD y el master
ensayado es idéntico. CI: https://github.com/PapiCuche/BlackDogStore-web/actions/runs/37580138775

Revalidación local fresca en copia limpia de master: frontend 933/933 (97 suites),
typecheck limpio, lint 0 errores / 22 avisos existentes, build correcto; backend
relevante 445 pruebas, OK, 2 omitidas exclusivamente por credenciales de pasarela;
redacción/logging/integraciones en la corrección 333/333 sin omitidas.
`makemigrations --check --dry-run`: sin cambios. Imágenes productivas reconstruidas
sin caché, `compose config --quiet` correcto. Preflight con dominio comprado y
secretos/destinatario sintéticos: SUFICIENTE PARA ARRANCAR, no prueba datos reales.
Ensayo COMPLETO: `ENSAYO: OK`, 139 comprobaciones, navegador incluido, backup,
restore tras daño y restore en otro proyecto con volúmenes vacíos. Limpieza:
0 contenedores, volúmenes, imágenes y env del ensayo. Escaneo del diff añadido limpio.

Desde `643ba90`: analítica de #91, documentación de #92 y prueba de #93. Topología,
compose, Caddy, Dockerfiles y healthcheck sin cambios. Una migración nueva:
`0112_measurement_conversions`; 124 migraciones de store aplicadas en el ensayo.
Variable opcional nueva: `MEASUREMENT_SEND_INLINE=1`. IDs y secretos de proveedores
se guardan en la consola cifrada; no hay secretos nuevos obligatorios para arrancar.
Sin IDs/integraciones activas no se carga ni envía analítica; consentimiento denegado
por defecto. Se excluyen las rutas privadas/tokenizadas documentadas; Meta/TikTok
además no se cargan en formularios `/auth` y `/checkout` (excepto success).
Dominios externos y límites de la exclusión: `docs/analytics-marketing.md` §6–7.

Sin bloqueadores técnicos para CHECKPOINT 2. Antes de abrir producción: SMTP,
pasarela TEST/producción, destinatario real de pedidos, servidor/DNS y secretos
reales; analítica desactivada hasta cerrar CSP-01 y MEAS-PRIVACY-NOTICE y validar
proveedores reales. Backup externo queda en su fase autorizable separada.

## 2026-10-07 — FIX-MEAS-LOG-TEST-01: comprobar el error de conversión, no un aviso de correo

Rama `fix/measurement-log-test`, desde `master` `cc6a785`. Sólo cambia una prueba;
sin código productivo, migraciones ni configuración de despliegue.

El test de ausencia de secretos pasaba en CI por un INFO de `store.email_services`
cuando faltaba el destinatario interno de pedidos. Con `ORDER_NOTIFICATION_EMAIL`
configurado desaparecía ese aviso y `assertLogs('store')` fallaba: los errores
HTTP/red de Meta y TikTok se convierten en respuestas seguras sin logging.
Reproducido dos veces aislado, con la clase y con el módulo; con el entorno de CI,
tres aisladas, clase y módulo pasaban. Es un defecto del test, no una fuga demostrada.

Ahora la frontera HTTP simulada lanza una excepción inesperada con tokens,
identificadores del navegador y PII ficticia en su mensaje. El código real registra
tres ERROR en `store.measurement`, sólo con el tipo de excepción y sin traceback.
La prueba exige esos registros, comprueba que ningún dato sensible aparece y que
el pago sigue confirmado con las conversiones pendientes de reintento.

RED → GREEN en PostgreSQL 16 / Python 3.12: aislado con y sin destinatario, clase
10/10 y módulo 35/35; redacción, logging e integraciones 333/333, sin omitidas;
`makemigrations --check --dry-run`, sin cambios por generar. El merge exige CI backend completo sobre el HEAD exacto;
CHECKPOINT 1B se repite después sobre el nuevo master. Sin recursos AWS.

## 2026-10-06 — ANALYTICS-MARKETING-INTEGRATIONS-01: medir, con permiso y una sola vez

En `master` desde el 2026-10-07: PR #91, merge `021ad13` (rama `feat/analytics-marketing`,
desde `643ba90`, merge de #90). Una migración
(`0112_measurement_conversions`). Operación:
[docs/analytics-marketing.md](docs/analytics-marketing.md). Decisiones: DEC-MEAS-01 a 07 y
DEC-BRAND-ICON-01. Nada está publicado en Internet.

**Qué cambia.** Google Analytics 4, Meta y TikTok se configuran en la consola de #90
(Panel › Configuración › Integraciones › Analítica y marketing). Quien visita la tienda
decide con un aviso de cookies; sin su permiso no se carga nada de terceros y el servidor
no envía nada. La compra se mide una vez, desde la confirmación firmada del pago. El icono
de la pestaña es el isotipo oficial.

**Estado: NOT READY, por datos del propietario**, como antes. Las tres integraciones están
implementadas y probadas con respuestas simuladas; ninguna contra su servicio real.

| | Estado |
|---|---|
| FAVICON | IMPLEMENTADO |
| CONSENT | IMPLEMENTADO |
| GA4 | IMPLEMENTADO · validación real BLOCKED/CREDENTIALS |
| META PIXEL | IMPLEMENTADO · validación real BLOCKED/CREDENTIALS |
| META CAPI | IMPLEMENTADO (compra) · validación real BLOCKED/CREDENTIALS |
| TIKTOK PIXEL | IMPLEMENTADO · validación real BLOCKED/CREDENTIALS |
| TIKTOK EVENTS API | IMPLEMENTADO (compra) · validación real BLOCKED/CREDENTIALS |
| ECOMMERCE TRACKING | IMPLEMENTADO; Meta y TikTok sin `AddPaymentInfo` ni `CompleteRegistration` por decisión de privacidad |
| PURCHASE DEDUP | IMPLEMENTADO |
| CSP | PENDIENTE (CSP-01): auditada, no implantada; lista de dominios en `docs/analytics-marketing.md` §7 |

**Decisiones del propietario al cerrar (2026-10-07)**, en DEC-MEAS-08:

| | Clasificación |
|---|---|
| ANALYTICS-MARKETING-INTEGRATIONS-01 | IMPLEMENTADO |
| Validación real de GA4 | BLOCKED/CREDENTIALS |
| Validación real de Meta | BLOCKED/CREDENTIALS |
| Validación real de TikTok | BLOCKED/CREDENTIALS |
| CSP-01 | PENDIENTE / BLOQUEANTE PARA ACTIVACIÓN EN PRODUCCIÓN. Sin lista especulativa: se cierra validando los dominios reales de la pasarela y de los SDK |
| INT-IMPORT-CYCLE | PENDIENTE / DEUDA TÉCNICA. Se corrige en una microfase propia, INT-IMPORT-CYCLE-01, no en esta fase |
| MEAS-IP-UA | APROBADO BAJO CONSENTIMIENTO MARKETING. Falta decirlo en la política de privacidad y cookies antes de producción (MEAS-PRIVACY-NOTICE) |
| Coincidencia avanzada automática | DESACTIVADA, en el código y en los paneles de Meta y TikTok |
| Producción | NO DESPLEGADA |

**Línea base, sobre `master` `643ba90`** (mismo árbol de código que `2a5632d`): backend
5581 pruebas, 0 fallos, 5 omitidas (también en CI) · Jest 830 · Playwright 187 · lint 0
errores, 22 avisos · `ENSAYO: OK` (138 + 49).

**Grafo de dependencias.** Al empezar la fase «Graphify» no estaba instalado y no se
instaló: el grafo inicial se construyó con análisis estático propio (imports de Python con
`ast`, imports de TypeScript). El propietario lo instaló durante la fase y el grafo final
es de Graphify 0.9.79, sobre `62ed3b8`: todo el código por AST (702 archivos) y, por
extracción semántica, sólo `docs/analytics-marketing.md` y
`docs/integraciones-y-secretos.md`. Quedaron fuera los otros 49 documentos y las 23
imágenes. 18 591 nodos, 46 883 aristas, 616 comunidades. El grafo no se versiona.

| | Antes (análisis propio) | Después (Graphify) |
|---|---|---|
| Ciclos de imports | 1, contado por paquete: `integrations` y sus proveedores | 12, contados por archivo, todos a través de `integrations/__init__.py`. 10 ya estaban en `master`; 2 son de esta fase y repiten el patrón de #90 (ver abajo) |
| Proveedores sin consumidor en ejecución | 0 | 0: `store/measurement/conversions.py` y `store/measurement_views.py` consumen los tres nuevos |
| Llamadas `gtag` / `fbq` / `ttq` | 0 | los tres adaptadores sólo los importa `frontend/app/lib/analytics/service.ts` |
| Código que habla con los tres desde el servidor | — | `store/measurement/adapters.py`, importado sólo por el módulo de proveedores y por `conversions.py` |
| Quién dispara la compra en el servidor | — | `store/views.py` (confirmación del pago) y el comando `send_pending_conversions`; nadie más importa `conversions.py` |
| Consentimiento | — | `lib/consent.ts` lo leen el aviso, el pie, el servicio y los adaptadores; ninguna página lo escribe por su cuenta |

**Corrección.** El análisis propio decía «ningún ciclo nuevo». Contando por archivo,
Graphify encuentra dos: el módulo `providers/measurement.py` con el paquete que lo
registra (igual que los otros cinco proveedores de #90), y ese mismo módulo con
`store/measurement/__init__.py`, que importa `integrations` dentro de una función (igual
que `payments/izipay.py`, `messaging` y `google_identity.py`). Ninguno es un ciclo al
cargar: el paquete importa sus proveedores al final y el otro import es diferido. No se
cambió el código al cierre; queda anotado como INT-IMPORT-CYCLE.

**Límites del grafo.** Graphify no resuelve las llamadas escritas como
`conversions.record_purchase(...)` a su función: la relación entre `views.py` y los
ganchos de compra está a nivel de archivo. No hay arista entre el frontend y el backend
(se hablan por HTTP); los unen los nodos de la documentación. El informe marca 1513
aristas hacia módulos de fuera del repositorio (biblioteca estándar, Django, React), 18
autoreferencias y 1037 aristas repetidas que se funden, casi todas imports repetidos de
`store/tests.py`. Las aristas `indirect_call` de las pruebas de navegador hacia
`service.ts` son coincidencias de nombre, no llamadas.

**Defectos encontrados en la fase**

| ID | Qué pasaba |
|---|---|
| FAVICON-DEFAULT | El icono de la pestaña era el triángulo por defecto del framework, y el que declaraba la página, un círculo de un prototipo |
| PAY-REFERENCE-URL | La referencia del pago viajaba en la dirección de la página de éxito |
| VIEW-ITEM-TWICE | Una ficha de producto se contaba dos veces si su efecto se ejecutaba dos veces (hallado en navegador real) |
| SPA-PRIVATE (revisión, P1) | Con un script de medición ya cargado, navegar dentro de la tienda a una dirección privada lo dejaba presente: lee la dirección por su cuenta. Ahora esa navegación abre un documento nuevo, sin él |
| FORM-PIXELS (revisión, P2) | Los píxeles de marketing estaban en el checkout y el acceso, donde su panel puede hacerles leer los campos |
| MAIL-AFTER-PROVIDERS (revisión, P2) | El primer envío a los proveedores se programaba antes del correo de confirmación y podía retrasarlo o cancelarlo |
| CONTEXT-KEPT (revisión, P2) | Los identificadores del navegador se guardaban en cada checkout aunque nadie fuera a leerlos, y los de pedidos abandonados dependían de una tarea para borrarse |
| STATUS-REPLAY (revisión, P2) | La página de estado daba el evento de compra indefinidamente, con el cupón |
| TIKTOK-CONSENT (revisión, P2) | Retirar el permiso sólo apagaba la cookie de TikTok, no su estado de consentimiento |
| Propio | Durante la fase se sobrescribió `store/tracking_views.py` (seguimiento de reparaciones) al crear un archivo con ese nombre; se restauró desde git en el acto y lo nuevo se llama `measurement` |

**Verificación**

| Medida | Resultado |
|---|---|
| Backend, suite completa en PostgreSQL, sobre `62ed3b8` | 5654 pruebas, 0 fallos, 5 omitidas (73 nuevas) |
| Jest | 933/933 (97 suites; 103 nuevas) |
| Tipos · lint · build | limpio · 0 errores, 22 avisos (los de antes) · correcto |
| `manage.py check` · `makemigrations --check` | sin incidencias · sin cambios |
| Playwright completo, sobre `62ed3b8` | 194/194, 0 omitidas (7 nuevas) |
| Ensayo de producción, sobre `62ed3b8` | `ENSAYO: OK`, 139 comprobaciones y 49 pasos de navegador; no deja nada en el equipo |
| Mutaciones | cada regla nueva de consentimiento, privacidad y compra única se rompió a propósito y una prueba lo detectó |
| Revisión de seguridad independiente | 1 P1 y 6 P2 corregidos con prueba; 1 P2 no corregido: CSP-01, que sigue PENDIENTE y es condición para activar un proveedor en producción; P3 revisados uno a uno |
| Llamadas reales a Google, Meta o TikTok | ninguna: respuestas simuladas en las pruebas, dominios interceptados en el navegador |

El equipo de trabajo no entró en reposo durante las tres corridas largas.

## 2026-10-06 — INTEGRATIONS-CONSOLE-01: los servicios externos se configuran en el panel

Rama `feat/integrations-console`, desde `master` `5da4e99` (merge de #89). Una migración
(`0111_integration_config`). Operación:
[docs/integraciones-y-secretos.md](docs/integraciones-y-secretos.md). Decisiones:
DEC-INT-01 a 07. Nada está publicado en Internet.

**Qué cambia.** Un usuario MASTER configura, prueba y activa el correo, la pasarela de
pago, WhatsApp (por empresa), el ID de cliente de Google y SUNAT desde **Panel ›
Configuración › Integraciones**, sin editar `.env`, sin recompilar el frontend, sin
reconstruir imágenes y sin reiniciar. Las credenciales se guardan cifradas y no vuelven a
mostrarse. Las variables de entorno quedan como respaldo de una instalación que no haya
usado el panel.

**Estado: NOT READY, por datos del propietario.** Igual que al cerrar la fase anterior: no
hay servidor, dominio, SMTP ni claves de Izipay. Lo que cambia es dónde se escribirán.

**Línea base, medida sobre `master` `5da4e99`:** backend 5375 pruebas, 0 fallos, 5
omitidas · Jest 795/795 · Playwright 184/184 · tipos limpios · lint 0 errores, 22 avisos ·
build correcto · `ENSAYO: OK` (131 comprobaciones y 49 pasos de navegador).

**Cada integración, y cómo se demostró que el panel manda**

| Integración | Alcance | Lo que el sistema usa tras activarla en el panel | Prueba |
|---|---|---|---|
| Correo SMTP | instalación | El registro de un usuario sale por el servidor, el usuario y el remitente del panel; cambiarlo cambia el siguiente envío | `test_integrations_smtp` (servidor SMTP real en la prueba) y el ensayo, paso 11c, en la pila de producción |
| Izipay (2 productos) | instalación | El checkout abre el cobro con el producto y las claves del panel; la notificación se verifica con su clave hash; cambiar de producto cambia la ruta de notificación | `test_integrations_payments` (pasarelas falsas de contrato) |
| WhatsApp Business | empresa | El aviso sale con el número y el token de esa empresa; su webhook sólo cree su secreto de aplicación; otra empresa no ve nada | `test_integrations_whatsapp` |
| Google | instalación | El botón recibe ese ID de cliente y un token sólo se acepta para esa audiencia | `test_integrations_google` |
| SUNAT (sólo BETA) | instalación | La emisión recibe esas credenciales SOL y firma con el certificado subido | `test_integrations_sunat` |

En las cinco: desactivada en el panel no recurre al entorno; lo que el servidor no puede
leer no rompe ninguna petición; ningún secreto vuelve por la API, la auditoría, los
registros ni `ops_status`.

**Lo que NO se cerró.** IZIPAY-PRODUCT e IZIPAY-TOKEN-CONTRACT siguen abiertas: «Probar
conexión» con claves de TEST existe y está probado contra las pasarelas falsas, pero no se
ha ejecutado contra Izipay porque no hay claves. Ninguna integración se probó contra su
servicio real: no hay credenciales de ninguno.

**Defectos encontrados en la fase**

| ID | Qué pasaba |
|---|---|
| PAY-TEST-BY-TEXT | La validación de la pasarela distinguía «no responde» de «rechaza las claves» por el texto del error del adaptador (y «red» está dentro de «credenciales»). Ahora por su tipo |
| MAIL-OFF-BYPASS | Un correo apagado en el panel seguía saliendo si el entorno nombraba un backend de desarrollo |
| WHATSAPP-DEFAULT-OFF | El archivo de ejemplo traía `WHATSAPP_PROVIDER=disabled`: WhatsApp no se podía activar desde el panel sin editar el servidor |
| MAIL-UNREADABLE-CRASH | Con la clave raíz cambiada, enviar un correo lanzaba un error dentro de la petición que lo pedía |
| TEST-RACE (revisión, P2) | Una prueba tarda segundos y al terminar marcaba como probado lo que hubiera guardado: un borrador guardado entretanto quedaba validado sin haberse probado |
| OPS-DRAFT-CRASH (revisión, P2) | Un primer borrador con la prueba fallida tumbaba `ops_status` y `healthcheck.sh`, y la consola lo llamaba «activa» |
| PROD-KEYS-CORRECT (revisión, P2) | Las claves de producción de la pasarela salían como «Correcto» sin que nada las comprobara. Ahora «Coherente, sin verificar», y la prueba de TEST dice que la clave hash sólo la prueba una notificación |
| PAY-IN-FLIGHT (revisión, P2) | Apagar, revocar o cambiar la pasarela con un comprador en el formulario de la tarjeta no avisaba. Ahora cuenta los cobros abiertos y pide escribir `INTERRUMPIR` |
| LAST-FOUR (revisión, P3) | Se guardaban en claro los cuatro últimos caracteres de cada secreto |
| IMPORT-PLAIN-SMTP (regla, no defecto) | Hallado en la pila de producción: el panel se niega a copiar del entorno un correo sin cifrar hacia otro equipo. Se mantiene; el ensayo usa un servidor de correo en la máquina del backend |

**Verificación**

| Medida | Resultado |
|---|---|
| Pruebas nuevas de backend (`test_integrations_*`: núcleo, correo, pagos, WhatsApp, Google, SUNAT) | 178, verdes. Cada módulo se comprobó con mutaciones: quitar la lectura del panel, el filtro por empresa, la confirmación o el «apagado es apagado» hace fallar pruebas |
| `test_ops_status` · `test_preflight` · `test_production_settings` | 23 · 46 · 22, verdes |
| Suites existentes de pagos, checkout, fiscal, WhatsApp y Google | verdes (357 de pagos y checkout; 482 con las fiscales) |
| Jest | 830/830 (35 nuevas) |
| Tipos · lint | limpio · 0 errores, 22 avisos (los de siempre) |
| Playwright, spec nueva (`integrations-console`) | 3/3 |
| Revisión independiente de la rama | 0 P1, 4 P2 y 7 P3. Corregidos con prueba los cuatro P2 y seis P3; el séptimo (IZIPAY-MODE-DECLARED) queda anotado como deuda: es una sospecha sin claves reales con que confirmarla |
| Backend, suite completa (PostgreSQL local) | 5581 pruebas, 0 fallos, 5 omitidas (línea base 5375), sobre `2a5632d` |
| Playwright completo, base limpia | 187/187, 0 omitidas, sobre `2a5632d` |
| Build · `manage.py check` · `makemigrations --check` | correcto · sin incidencias · sin cambios pendientes |
| Ensayo de producción (`sh deploy/rehearsal.sh`) | `ENSAYO: OK`, 138 comprobaciones y 49 pasos de navegador, sobre `2a5632d`. Incluye la consola en la pila de producción (28 comprobaciones). Los commits posteriores sólo tocan documentación |

## 2026-10-05 — EXTERNAL-PRODUCTION-CONFIG-01: configuración externa, sin publicar

Rama `chore/external-production-config-01`, desde `master` `7829685` (merge de #88). Sin
migraciones. Operación: [docs/despliegue-produccion.md](docs/despliegue-produccion.md)
(§3 entrega de datos y `preflight`, §9 ensayo, §11 qué tiene que estar comprobado antes
de abrir). Nada está publicado en Internet.

**Estado: NOT READY.** No por el código, que está verde y ensayado, sino porque **no se
recibió ningún dato del propietario**: no hay servidor, dominio, SMTP, claves de Izipay ni
destino de la copia externa. Sin Izipay validado en TEST y sin correo real probado, la
tienda no se puede abrir si va a cobrar en línea.

**Línea base, medida sobre `master` `7829685`:**

| Medida | Resultado |
|---|---|
| Jest · tipos · lint · build | 795/795 · limpio · 0 errores, 22 avisos · correcto |
| `manage.py check` · `makemigrations --check` | sin incidencias · sin cambios pendientes |
| Ensayo de producción | `ENSAYO: OK`, 107 comprobaciones y 49 pasos de navegador |
| Backend, suite completa en local | 5332 pruebas, 1 fallo, 5 omitidas. El fallo es una prueba de límite por minuto (`P0BThrottleSpoofingTest`) cuyas peticiones se repartieron en más de un minuto porque el equipo entró en reposo a mitad; sola pasa (6 de 6). En CI, sobre el mismo árbol: 5332, 0 fallos |
| Playwright completo | 184/184, 0 omitidas, con el equipo ya despierto. Antes hubo cuatro intentos no válidos (entre 158 y 172 pasadas, fallos distintos cada vez y todos por tiempo agotado) mientras el equipo estaba en reposo |

**El equipo de trabajo estuvo en reposo buena parte de la fase** (tapa cerrada, a
batería). Lo que necesita media hora seguida despierto —Playwright y el ensayo— se midió
al final, con el equipo abierto. No se cambió ningún ajuste de energía.

| Asunto | Estado | Por qué |
|---|---|---|
| Producto de Izipay contratado (IZIPAY-PRODUCT) | BLOCKED/OWNER-DATA | No se ha dicho cuál de los dos. No se asume: los dos adaptadores siguen detrás de `PAYMENT_PROVIDER` |
| Prueba contra la pasarela en TEST (IZIPAY-TOKEN-CONTRACT) | BLOCKED/OWNER-DATA | Sin claves de TEST, `IzipaySandboxSmokeTest` y `MiCuentaWebSandboxSmokeTest` se omiten. Ninguna de las dos incidencias se cierra |
| Servidor, dominio, DNS | BLOCKED/OWNER-DATA | No hay servidor al que entrar ni dominio que configurar. No se tocó ningún DNS |
| SMTP real | BLOCKED/OWNER-DATA | Sin credenciales. Lo que sí se comprobó: la tienda envía por SMTP de verdad a un servidor de correo del ensayo |
| Copia externa | BLOCKED/OWNER-DATA | No hay destino. La restauración sí quedó probada en un «servidor nuevo» |
| Tareas programadas y comprobación de estado en el servidor | BLOCKED/OWNER-DATA | No hay servidor. Los cinco comandos corren en el ensayo |
| «Continuar con Google» | BLOCKED/OPTIONAL | Sin ID de cliente. La tienda funciona sin él (ensayado) |
| WhatsApp | BLOCKED/OPTIONAL | Sin credenciales. Las órdenes de servicio funcionan sin él (ensayado) |
| SUNAT | BLOCKED/OPTIONAL | La emisión real no entra en la primera publicación (`FISCAL_ENABLED=0`) |
| Ensayo con configuración equivalente a producción | `ENSAYO: OK`, 131 comprobaciones y 49 pasos de navegador, sobre `4c291a6` | Con correo por SMTP —servidor caído, mudo o rechazando la contraseña incluidos— y restauración en servidor nuevo. Los commits posteriores sólo tocan documentación |

**Hecho en la fase, sin datos externos**

| Qué | Para qué |
|---|---|
| `deploy/preflight.py` | Dice qué falta, qué es opcional y qué se contradice en el archivo de variables, **sin imprimir ningún valor**. Sabe a cuál de los dos productos de Izipay pertenecen las claves y rechaza un juego mezclado. Es la forma de entregar los datos sin pasarlos por un chat |
| Correo por SMTP en el ensayo | Registro con verificación, recuperación de contraseña, servidor de correo caído y contraseña rechazada, contra un servidor de correo propio. Ningún enlace de un solo uso queda en el registro |
| Restauración en un «servidor nuevo» | El procedimiento de la guía (§6.4), hecho: otro proyecto de Docker, volúmenes vacíos, el mismo archivo de variables. Datos, archivos y enlace de seguimiento, iguales |
| Guía: entrega de datos, criterios de salida y tabla exacta de lo que falta | §3 y §11 |

**Corregido en la fase**

| ID | Qué pasaba |
|---|---|
| MAIL-TIMEOUT (P2) | Django espera a un servidor de correo sin límite, y un registro o una recuperación de contraseña envían su mensaje dentro de la petición. Con ocho hilos, un proveedor que dejara de responder tumbaría la API registro a registro. Ahora espera 10 segundos (`EMAIL_TIMEOUT`) |
| MAIL-SSL (P3) | Sólo se podía configurar STARTTLS (puerto 587). Hay proveedores que sólo ofrecen el 465. Se lee `EMAIL_USE_SSL`, y pedir los dos cifrados a la vez se rechaza al arrancar |

**Revisión independiente de la rama:** 2 P1, 5 P2 y 7 P3, todos en la herramienta nueva o
en el ensayo; corregidos con prueba (`5cd9a3d`, `072509f`).

| ID | Qué pasaba |
|---|---|
| PREFLIGHT-ECHO (P1) | `preflight.py` rompía su propia regla: escribía tal cual el servidor y el puerto del correo (una dirección con la contraseña dentro salía entera), aceptaba como dominio cualquier cosa con un punto, y un número mal escrito terminaba en una traza que lo citaba. Ahora sólo imprime un dominio o un servidor si tienen forma de serlo, y ningún error se muestra con el texto que lo provocó |
| PREFLIGHT-PARSE (P2) | Leía el archivo a su manera, no como Compose y Django: una línea `EMAIL_USE_TLS=` vacía le parecía STARTTLS (Django la lee como «no»: la contraseña del correo habría viajado en claro), no entendía un comentario tras un valor ni las líneas con `export`, y daba por apagado un WhatsApp que la aplicación da por encendido |
| PREFLIGHT-PLAIN-AUTH (P2) | Con `--smtp` entraba al servidor de correo con la contraseña real justo después de avisar de que la conexión iba sin cifrar |
| REHEARSAL-TIMEOUT-UNTESTED (P2) | Los dos casos de «servidor de correo caído» fallaban al instante y no ejercitaban `EMAIL_TIMEOUT`. Se añadió un servidor que acepta la conexión y calla: la tienda espera lo configurado (medido: 10,1 s con el valor por omisión de 10) y contesta |
| REHEARSAL-CLEANUP (P3) | Un fallo en mitad del paso de «servidor nuevo» dejaba atrás los volúmenes del primer proyecto |

**Sin cambios, a propósito:** SERIAL-PICK, SERIAL-TRANSFER, SERIAL-COUNT, PAY-RECONCILE,
TypeScript 6 (#80), @types/node (#85) y el resto de la deuda P4 siguen para después de
publicar.

**Medido al cerrar, sobre `4c291a6`:** backend 5375 pruebas, 0 fallos, 5 omitidas (local y CI); Jest 795/795; Playwright 184/184, 0
omitidas; tipos limpio; lint 0 errores / 22 avisos; build correcto; `manage.py check` y
`makemigrations --check` sin incidencias; ensayo `ENSAYO: OK` (131 + 49).

## 2026-10-05 — PRODUCTION-READINESS-01: ensayo, endurecimiento y lista de publicación

Rama `chore/production-readiness-01`, desde `master` `78ad79c` (merge de #87). Sin
migraciones. Decisiones: DEC-LIMIT-01, DEC-LOG-01. Operación:
[docs/despliegue-produccion.md](docs/despliegue-produccion.md) (§1 límites, §6 copias y
estado, §9 ensayo, §10 lista de publicación). Nada está publicado en Internet.

**Clasificación: READY WITH CONDITIONS.** El código está listo y ensayado; publicar
depende de infraestructura y datos que sólo puede dar el propietario (lista completa en
la guía, §10).

**Línea base, medida sobre `master` `78ad79c`:** backend 5255 pruebas, 0 fallos, 5
omitidas (local y CI); Jest 787/787; Playwright 184/184; tipos, lint y build limpios. El
ensayo de producción dio `ENSAYO: 7 FALLO(S)`: una sola comprobación del guion, que
pedía a la portada una variante de hero que la V3 no tiene (REHEARSAL-HERO-V3).

| Asunto | Antes | Ahora |
|---|---|---|
| Ensayo de producción sobre el código actual | DESACTUALIZADO (anterior a cinco fases) y en rojo sobre `master` | `ENSAYO: OK`, 107 comprobaciones y 49 pasos de navegador |
| Lo que recorre el ensayo | Rutas, cabeceras, imágenes, evidencias, límites de acceso, copia y restauración | Además: tamaño de petición, notificación de pago, equipo con serie de punta a punta, documentos, seguimiento, WhatsApp y Google apagados, registros, estado |
| Tope de tamaño de una petición (IMPORT-BODY-LIMIT) | PENDIENTE: ni Caddy ni Django limitaban nada | IMPLEMENTADO: por ruta, en Caddy, en Django y en la pantalla |
| Peticiones a medio enviar (SLOW-BODY) | Nueve bastaban para dejar la API sin responder | Caddy lee el cuerpo antes; tiempos de espera |
| Registros | Guardaban enlaces de seguimiento, tokens de invitación e IMEI buscados; crecían sin límite | Sin lo que una dirección puede llevar; rotan |
| Copia de seguridad | Un archivo cortado quedaba como copia | Sólo se guarda entera; deja la hora de la última completa |
| Restauración | Comprobaba un archivo después de reemplazar la base | Comprueba todo antes de tocar nada; prueba de recuperación en el ensayo |
| Saber que algo va mal | PENDIENTE | `deploy/healthcheck.sh` y `manage.py ops_status` |
| Tareas programadas | Cuatro líneas sueltas en la guía | `deploy/crontab.example` |
| Deshacer una vinculación cuenta–cliente (CUSTOMER-UNLINK-UI) | Sólo por la API | En la ficha del cliente |
| Izipay contra la pasarela real (IZIPAY-TOKEN-CONTRACT) | BLOCKED/CREDENTIALS | BLOCKED/CREDENTIALS |
| WhatsApp real · Google real | BLOCKED/CREDENTIALS | BLOCKED/CREDENTIALS. Sin credenciales no rompen nada (ensayado) |
| Elegir el equipo al vender, transferirlo, recuento por series | PENDIENTE | PENDIENTE POST-LAUNCH (abajo) |

**Corregido en la fase**

| ID | Qué pasaba |
|---|---|
| SLOW-BODY (P2) | Django atiende con ocho hilos y Caddy le pasaba cada cuerpo según llegaba. Nueve peticiones sin sesión que anunciaban un cuerpo y no lo terminaban dejaban la API sin responder. Reproducido en la pila de producción: sin respuesta en 8 s; corregido: 200 en 0,1 s |
| IMPORT-BODY-LIMIT (P2) | Ningún tope de tamaño. Cualquier ruta, el inicio de sesión incluido, aceptaba un formulario con archivos de cualquier tamaño y lo escribía en disco |
| LOG-REDACT (P2) | El registro de acceso guardaba el enlace de seguimiento de cada reparación (quien lo tiene responde la cotización como el cliente), el token de las invitaciones, el token de verificación de WhatsApp y los IMEI, documentos y teléfonos escritos en un buscador |
| DOC-TIMEZONE (P2) | La nota de venta, su ticket, la salida térmica y el comprobante de pedido imprimían la hora en UTC: una venta de las 21:30 salía fechada a las 02:30 del día siguiente. También la fecha de caducidad en el correo de invitación |
| RESTORE-LATE-CHECK (P2) | `restore.sh` buscaba el archivo de imágenes después de borrar y reemplazar la base. Con el nombre mal escrito dejaba la tienda detenida y los datos anteriores borrados |
| BACKUP-FILES-PARTIAL (P3) | Un archivo de imágenes y evidencias cortado, o que no era un archivo, quedaba en la carpeta como una copia buena y el guion terminaba bien |
| MAIL-CONSOLE-DEFAULT (P3) | Sin la línea `EMAIL_BACKEND`, producción arrancaba escribiendo cada correo —con sus enlaces de un solo uso— en el registro |
| LOG-ROTATION (P3) | Docker guardaba el registro de cada contenedor en un archivo sin límite |
| PROXY-TIMEOUTS (P3) | Caddy no tenía tiempos de espera |
| TRACKING-REFERRER-HEADER (P3) | La página de seguimiento pedía «sin referente» sólo con una etiqueta del documento, no en la cabecera |
| GUNICORN-CONTROL-SOCKET (P3) | Un `[ERROR]` en cada arranque del backend: gunicorn 26 intentaba crear su socket de control donde no puede escribir |
| IGNORE-GAPS (P3) | Variantes de `.env`, claves `.key` y volcados SQL se podían confirmar en Git; la imagen del backend copiaba certificados, copias o la configuración del agente de impresión si estaban junto al código |
| REHEARSAL-HERO-V3 | El ensayo fallaba sobre `master` por una comprobación de la portada anterior |

**Revisión independiente de la rama:** 1 P1, 3 P2 y 7 P3; corregidos con prueba los que
tenían corrección en el código (`f500342`, `e033aee`, `d14a1cd`).

| ID | Qué pasaba |
|---|---|
| SLOW-BODY-WEBHOOKS (P1) | La primera corrección de SLOW-BODY cubría la ruta general y dejaba fuera las dos que reciben llamadas de fuera. Nueve peticiones a medio enviar al webhook de WhatsApp dejaban la API sin responder (reproducido: sin respuesta en 8 s; corregido: 200 en 0,1 s) |
| CSRF-BODY-READ (P2) | La comprobación CSRF buscaba el token en el formulario antes que en la cabecera, y para eso leía el cuerpo entero: cualquier cuenta con sesión, la de un cliente incluida, podía hacer que el servidor recibiera y guardara hasta 111 MiB en una ruta que después le negaba. El token se lee ahora sólo de la cabecera |
| OPS-FALSE-ALARM (P2) | `ops_status` daba la alarma durante un día por cada compra abandonada (cada una deja un pago esperando). Ahora es una nota; un mensaje de WhatsApp sin entregar también, y tres sin ninguno entregado es la alarma |
| OPS-PENDING-BLIND (P2) | Un aviso de WhatsApp que nadie intentó enviar no tiene reintento programado, y la consulta que buscaba atrasados por ese campo no lo veía |
| PROXY-ERROR-LOG · GUNICORN-ERROR-LOG (P3) | Caddy, cuando no alcanza a una aplicación, y gunicorn, cuando falla al atender una petición, anotaban su dirección entera |
| BODY-LIMIT-502 (P2, hallado por el ensayo) | Django rechaza una petición demasiado grande y cierra sin leerla; Caddy, que aún le estaba enviando el cuerpo, respondía 502 en vez de 413 una de cada diez veces (8 de 80 en la pila de producción; hizo fallar el ensayo dos veces). Caddy compara ahora él mismo lo que la petición anuncia y responde 413 sin llamar a ninguna aplicación: 200 de 200 |
| CRON-NO-DIR · HEALTH-QUOTED-DOMAIN · BACKUP-TRAILER (P3) | Las tareas programadas fallaban hasta que existiera `backups/`; un `SITE_DOMAIN` entre comillas rompía la comprobación de estado; la marca de volcado completo se buscaba justo en la última línea donde cabía |

**Auditado sin cambios**

- **Ajustes de producción** (leídos del contenedor en el ensayo): `DEBUG=False`; cookies
  `Secure`, `HttpOnly`, `SameSite=Lax`; HSTS; `X-Frame-Options: DENY`; CORS y CSRF sólo
  para el dominio propio; sólo JSON; sin admin de Django; un proxy de confianza.
- **Izipay**: el entorno es explícito (`IZIPAY_ENV`, o el prefijo de las claves en «Mi
  Cuenta Web») y no se deduce de `DEBUG`; lo que tiene el navegador no paga un pedido; la
  notificación repetida paga una vez. Cubierto por `test_izipay_contract` y
  `test_micuentaweb`, y por el ensayo con claves propias.
- **Secretos**: ningún secreto real en los archivos versionados ni en el historial; ningún
  secreto del servidor en los archivos del frontend (comprobado en la imagen). El
  historial conserva `backend/db.sqlite3` de 2026 sin usuarios, pedidos ni sesiones.
- **Almacén**: fotos de producto, imágenes de la tienda y evidencias sobreviven a apagar,
  reconstruir, recrear y restaurar.
- **Tareas**: `flushexpiredtokens`, `cleanup_storefront_images` y
  `send_pending_notifications` corren en el contenedor. No hay tareas fiscales
  periódicas. No hace falta ningún servicio más.
- **Documentos**: nota de venta A4 (con serie, con descuento, con logotipo, sin él),
  ticket de 80 mm y ticket de cotización, revisados a la vista.

**PENDIENTE POST-LAUNCH** (el flujo actual opera sin ello)

| ID | Qué falta | Qué hacer mientras |
|---|---|---|
| SERIAL-PICK | Resuelto en SERIAL-PICK-01 (2026-10-11): el equipo se identifica al vender o al entregar | — |
| SERIAL-TRANSFER | Un equipo con serie no se transfiere entre sucursales | No afecta a una empresa con una sucursal |
| SERIAL-COUNT | No hay recuento por lectura de series | La lista de Inventario › Equipos sirve de hoja de comprobación |
| PAY-RECONCILE | Si la notificación de la pasarela no llega, el pedido cobrado queda esperando | La comprobación de estado anota cuántos pagos siguen sin respuesta (sin alarma: no se distingue de una compra abandonada); si un cliente dice que pagó, se comprueba en el panel de la pasarela |
| PAY-UNCONFIGURED-500 | Sin credenciales de Izipay, la notificación y el inicio de un pago responden 500 con «la pasarela no está configurada» | Es el estado «sin Izipay»: el catálogo, el carrito y la caja funcionan |
| LOGIN-IDENTIFIER-LOG | Un inicio de sesión fallido deja en el registro lo escrito como usuario | — |

**Medido:** backend 5332 pruebas, 0 fallos, 5 omitidas; Jest 795/795; Playwright 184/184, 0 omitidas; tipos limpio; lint 0
errores / 22 avisos; build correcto; `manage.py check` y `makemigrations --check` sin
incidencias; ensayo `ENSAYO: OK`.

**Bloqueado por datos del propietario:** dominio, DNS y servidor; SMTP; cuál de los dos
productos de Izipay tiene contratado y sus claves; destino de la copia externa; y,
opcionales, WhatsApp Business, ID de cliente de Google y credenciales de SUNAT.

## 2026-10-05 — PAYMENTS-EQUIPMENT-DOCUMENTS: Izipay, registro de equipos, plantillas y documentos

Rama `feat/payments-equipment-documents`. Migración `0110` (sólo opciones de un campo).
Decisiones: DEC-PAY-01 (actualizada), DEC-PAY-02, DEC-UNIT-IMPORT-01, DEC-DOC-01. Guía:
[docs/pagos-equipos-documentos.md](docs/pagos-equipos-documentos.md). Nada está
publicado en Internet.

| Funcionalidad | Antes | Ahora |
|---|---|---|
| Izipay «SDK web / Checkout» (developers.izipay.pe) | IMPLEMENTADO con pasarela falsa · BLOCKED/CREDENTIALS | Sin cambios de contrato; corregido un 500 sin autenticar |
| Izipay «Mi Cuenta Web», API REST V4 (la página oficial indicada) | PENDIENTE (no existía) | IMPLEMENTADO con pasarela falsa · BLOCKED/CREDENTIALS para la prueba real |
| Un proveedor de pago por instalación (`PAYMENT_PROVIDER`) | PARCIAL (el ajuste existía y no decidía nada) | IMPLEMENTADO |
| Consultar a la pasarela si la notificación no llega (PAY-RECONCILE) | PENDIENTE | PENDIENTE |
| «+ Registrar equipo» con serie e IMEI a la vista | PARCIAL (la recepción iba incrustada en el panel y callaba sobre productos sin serie) | IMPLEMENTADO |
| Plantilla de productos con instrucciones y ejemplo de imágenes | PARCIAL (una hoja, sin explicación) | IMPLEMENTADO |
| Carga masiva de equipos con serie | PENDIENTE (el archivo de stock los rechaza) | IMPLEMENTADO («Equipos serializados.xlsx») |
| Nota de venta A4 con logotipo, sucursal, tipo de pago, código por línea, serie e IMEI, importe en letras | PARCIAL (cuatro columnas, sin logotipo) | IMPLEMENTADO |
| Ticket de 80 mm y salida térmica con los mismos datos | PARCIAL | IMPLEMENTADO |
| Comprobante de pedido y ticket de cotización con el mismo diseño | PARCIAL (cada uno el suyo) | IMPLEMENTADO |
| Descuento por línea en la nota de venta (NOTE-LINE-DISCOUNT) | — | PENDIENTE: la venta guarda el descuento del pedido entero |
| Representaciones impresas de boleta y factura | IMPLEMENTADO | Sin cambios (formato regulado) |

**Izipay.** El código implementa un producto oficial de Izipay y la página indicada
documenta otro. Veredicto de la auditoría: B, integración oficial válida pero distinta
de la página. Se añadió el segundo como adaptador aparte; `PAYMENT_PROVIDER` elige uno
y la notificación del otro responde 404. La comparación punto por punto está en la guía,
§1.1. Falta saber de cuál de los dos tiene credenciales el propietario.

**Equipos.** Registrar un equipo es un formulario con su serie y su IMEI desde el primer
momento; un producto que no lleva serie se explica y se puede activar ahí. Los errores
del servidor nombran su campo.

**Carga masiva.** La plantilla de productos explica cómo viajan las imágenes y sus hojas
de ayuda no se importan. Los equipos con serie tienen plantilla propia: una fila es un
equipo, se previsualiza y entra todo o nada, por el mismo escritor que el formulario.

**Documentos.** Un solo trazado A4 y una sola cabecera de ticket. Serie e IMEI se leen
de los movimientos de Kardex de la venta. El logotipo es el de la empresa y se guarda
con cada nota.

**Corregido en la fase**

| ID | Qué pasaba |
|---|---|
| IZIPAY-SIG-ASCII | Una firma con un carácter no ASCII hacía responder 500 a la notificación de pagos, sin autenticar. No cambiaba ningún estado |
| DOC-DELIVERY-CITY | «Delivery Arequipa» se imprimía en los documentos de cualquier empresa; ahora nombra la ciudad de cada una |
| DOC-MARKUP | El nombre de un producto con «&» o «<» se interpretaba como formato del PDF |
| PANEL-OPTION-AMBIGUA | Una prueba del panel de equipos pedía «una opción iPhone 16» sin decir en qué lista; pasaba por el orden de carga |
| WEBHOOK-BODY (P2, revisión) | La notificación de «Mi Cuenta Web» leía un cuerpo de cualquier tamaño, sin sesión ni límite de peticiones. Las dos notificaciones de pago rechazan ahora más de 128 KB por la longitud declarada, antes de leer |
| WEBHOOK-CHARSET, IZIPAY-SURROGATE (P3) | Un juego de caracteres inventado en la cabecera, o un sustituto UTF-16 suelto en la firma, daban 500 en la notificación; ahora se rechazan |
| UNIT-IMPORT-REACH (P3) | Una carga de equipos se podía leer sin alcanzar una sucursal cuyas únicas filas eran errores; esas filas también llevan serie e IMEI |
| UNIT-COST-NAN (P3) | Un costo «NaN» hacía fallar la previsualización y el formulario de un equipo |
| TEST-TRACKING-RANDOM | Una prueba de navegador buscaba el id de la orden («24») dentro de un código aleatorio de 43 caracteres; fallaba sola una de cada cien veces |
| UNIT-PRODUCTS-SCOPE (P3) | La lista de productos del formulario sumaba el stock de toda la empresa para quien sólo opera en algunas sucursales |

**Revisión independiente de seguridad de la rama:** sin P1; 1 P2 y 5 P3, corregidos con
prueba (`2d76298`).

**Bloqueado por datos del propietario:** qué producto de Izipay tiene contratado y sus
claves de TEST (`MiCuentaWebSandboxSmokeTest` o `IzipaySandboxSmokeTest`).

**Medido:** backend 5255 pruebas, 0 fallos, 5 omitidas; Jest 787/787; Playwright 184/184, 0 omitidas; tipos y build
limpios; lint 0 errores y 22 avisos (los de siempre).

## 2026-10-05 — SERVICE-TRACKING: seguimiento, cotizaciones, WhatsApp, equipos con serie, portada y Google

Rama `feat/service-tracking-equipment`. Migraciones `0102`–`0109`. Decisiones:
DEC-DEVICE-01, DEC-TRACKING-01, DEC-QUOTE-01, DEC-WHATSAPP-01, DEC-SERIAL-01,
DEC-CUSTOMER-01, DEC-STOREFRONT-CAT-01, DEC-GOOGLE-01. Guía de uso y operación:
[docs/seguimiento-whatsapp-equipos.md](docs/seguimiento-whatsapp-equipos.md).
Nada está publicado en Internet.

| Funcionalidad | Antes | Ahora |
|---|---|---|
| Serie e IMEI según el tipo de equipo, con dígito de control; segundo IMEI; «este equipo ya estuvo aquí» | PARCIAL (texto libre) | IMPLEMENTADO |
| Seguimiento del cliente por enlace seguro, sin cuenta | PENDIENTE | IMPLEMENTADO |
| «Mis reparaciones» en la web, con cuenta | PENDIENTE (EVIDENCE-CUSTOMER-WEB) | IMPLEMENTADO |
| Fotos compartidas visibles para el cliente en la web | PENDIENTE | IMPLEMENTADO (en el enlace de seguimiento) |
| Aprobación de cotización por el cliente | IMPLEMENTADO (sólo app) | IMPLEMENTADO (app y enlace) |
| Aprobación anotada por el personal, con canal y autor | PENDIENTE | IMPLEMENTADO |
| Reabrir una cotización aprobada (anula la aprobación) | PENDIENTE | IMPLEMENTADO |
| Ticket de 80 mm de la cotización aprobada | PENDIENTE | IMPLEMENTADO |
| Avisos al cliente en los pasos reales del servicio | PARCIAL (defecto: no se emitían) | IMPLEMENTADO |
| Avisos por WhatsApp (API oficial): consentimiento, plantillas, reintentos, webhook, estados | PENDIENTE | IMPLEMENTADO con proveedor falso · BLOCKED/CREDENTIALS para el envío real |
| Inventario › Equipos (productos con número de serie) | PENDIENTE | IMPLEMENTADO |
| KPI «Equipos disponibles» | PENDIENTE | IMPLEMENTADO |
| Categorías de la portada configurables por tienda; pantalla de categorías | PARCIAL (lista completa por nombre; sin pantalla) | IMPLEMENTADO |
| Carrusel de productos: arrastre, reposo fuera de pantalla, sin retener la rueda | PARCIAL | IMPLEMENTADO |
| «Continuar con Google» | PENDIENTE | IMPLEMENTADO · BLOCKED/CREDENTIALS (falta el ID de cliente) |
| Transferir equipos con serie entre sucursales; recuento por series; elegir el equipo al vender | — | PENDIENTE |
| Pantalla para deshacer la vinculación cuenta–cliente (CUSTOMER-UNLINK-UI) | — | PENDIENTE (la API existe) |
| `hero_variant` | OBSOLETO | OBSOLETO (sin cambios) |

**Equipo.** Qué identificadores pide cada tipo lo decide el servidor. El IMEI se valida
con su dígito de control; lo ausente es vacío, nunca un marcador. La recepción ve si
el equipo ya estuvo en el taller.

**Seguimiento.** Cada orden nace con un enlace opaco (`/seguimiento/<código>`): estado,
avance, cotización, pagos, fotos compartidas y garantía, con serie e IMEI
enmascarados. Quien tiene cuenta lista sus reparaciones en `/repairs`.

**Cotizaciones.** El registro dice quién decidió y por dónde. El personal anota lo que
el cliente le dijo con una capacidad propia. Reabrir anula la aprobación. El ticket
sólo existe para una aprobación vigente.

**WhatsApp.** Proveedor oficial detrás de una interfaz; configuración por empresa sin
secretos en la base; consentimiento; bandeja de salida con reintentos; webhook
firmado. Un fallo no deshace el trabajo.

**Equipos con serie.** Son parte del stock: la cantidad del producto es la de equipos
disponibles, impuesto en el escritor único del Kardex.

**Corregido en la fase**

| ID | Qué pasaba |
|---|---|
| NOTIFY-REAL-PATHS | «Listo para recoger», «entregado» y «esperando repuesto» nunca se avisaban: los pasos reales no pasaban por el único punto que avisaba |
| TRACKING-REVOKE | Un enlace revocado se recreaba al listar las reparaciones |
| TRACKING-BORN | Una orden recién creada no mostraba su enlace (hallado por la prueba de navegador) |
| TRACKING-SPELLING | Tres variantes del último carácter del enlace abrían la misma orden |
| SERVICE-REVIEW | 2 P2 y 5 P3 de una revisión independiente (ver `07_CHANGELOG.md`) |
| CAROUSEL-JUMP | «Inicio» o «Fin» justo después de una flecha dejaban la fila entre dos tarjetas: en Chromium un salto no cancela un desplazamiento suave en marcha |
| CAROUSEL-RESUME | Reanudar el carrusel enseguida de pausarlo lo dejaba inmóvil |
| READ-ONLY-GET | Consultar el estado del enlace o imprimir el ticket escribían en la base; en la superficie interna una lectura no escribe |

| Medida | Resultado |
|---|---|
| Backend | 5172 pruebas en PostgreSQL, 0 fallos, 4 omitidas (suite completa local) |
| Jest | 765/765 |
| Tipos · lint · build | limpio · 0 errores, 22 avisos · correcto |
| Playwright | 183/183, 0 omitidas |

## 2026-10-04 — MEDIA-EVIDENCE: imágenes de producto, carga masiva con imágenes y evidencias de servicio

Rama `feat/media-evidence`. Migraciones `0100` (galería de producto) y `0101` (nota y
etapas de evidencia). Decisiones: DEC-MEDIA-01, DEC-IMPORT-MEDIA-01, DEC-EVIDENCE-01.
Guía de uso y de operación: [docs/imagenes-y-evidencias.md](docs/imagenes-y-evidencias.md).
Nada está publicado en Internet.

| Funcionalidad | Antes | Ahora |
|---|---|---|
| Imagen de producto subida desde el panel | PENDIENTE (sólo una URL absoluta) | IMPLEMENTADO |
| Galería por producto: varias, principal, orden, texto alternativo | PENDIENTE | IMPLEMENTADO |
| Carga masiva de productos (inspeccionar → previsualizar → aplicar) | IMPLEMENTADO | IMPLEMENTADO, sin cambios de contrato |
| Carga masiva con imágenes (archivos sueltos o ZIP) | PENDIENTE | IMPLEMENTADO |
| Evidencias de servicio: privadas, por etapa, anulables | IMPLEMENTADO | IMPLEMENTADO |
| Nota por foto; etapas de repuestos, listo para entrega y garantía | PENDIENTE | IMPLEMENTADO |
| Varias fotos a la vez, cámara del teléfono, visor, antes/después | PARCIAL (una foto por vez) | IMPLEMENTADO |
| Galería de evidencias para el cliente en la web | PENDIENTE | PENDIENTE (el contrato existe; no hay pantalla) |
| Requerir evidencia por etapa, plantillas de evidencia, ZIP de evidencias, miniaturas en el PDF de recepción | — | PROPUESTA |
| `hero_variant` | en uso hasta la V3 | OBSOLETO (la V3 no lo lee; sin migración en esta fase) |

**Imágenes de producto.** Una tubería, no dos: los píxeles pasan por la de las imágenes
de la tienda (recodifica, aísla por empresa, limpia lo que nadie muestra). `ProductImage`
sólo dice qué producto muestra qué imagen. `Product.image_url` sigue siendo lo que leen el
catálogo, el carrito, los pedidos y la caja: ahora es la dirección de la principal. El
producto público gana `images`.

**Carga masiva con imágenes.** Dos columnas nuevas con nombres de archivo («Imagen
principal», «Imágenes» separadas por `|`). Los archivos viajan con el Excel, sueltos o
en un ZIP. La previsualización dice, por fila y con el archivo nombrado, qué falta o qué
está mal; con un error no se aplica. Entre previsualizar y aplicar las imágenes esperan
como imágenes sin colocar de la empresa (24 h). Aplicar es todo o nada.

**Evidencias de servicio.** Lo que había se extiende: nota por foto (corregible, con el
texto anterior en la auditoría), etapas de repuestos, listo para entrega y
garantía/reingreso, conteo por etapa. En el panel: varias fotos a la vez, cámara del
teléfono, visor a pantalla completa y antes/después. Una foto no se reemplaza ni se
borra; no mueve el estado de la orden.

**Corregido en la fase**

| ID | Qué pasaba |
|---|---|
| IMPORT-ERRORS-404 | El reporte de errores de una importación respondía 404 desde el navegador |
| AUTH-REGISTER-CSRF | Registrarse con una sesión abierta en otra pestaña respondía «CSRF Failed» |
| DEV-PROXY-UPLOAD | El proxy de desarrollo reenviaba `Expect` y convertía una subida en 502 (sólo con curl; el panel no lo sufría) |
| EVIDENCE-THROTTLE | La galería de evidencias gastaba el cupo de «cambios de estado»: con muchas fotos no se podía subir |
| IMPORT-TEMPLATE | La plantilla de la plataforma no se reconocía y su fila de ayuda se importaba como producto |
| MEDIA-REVIEW | 12 hallazgos de una revisión independiente (ver `07_CHANGELOG.md`) |

| Medida | Resultado |
|---|---|
| Backend | 4965 pruebas en PostgreSQL 16, 0 fallos, 4 omitidas (suite completa local) |
| Jest | 659/659 |
| Tipos · lint · build | limpio · 0 errores, 22 avisos · correcto |
| Playwright | 179/179, 0 omitidas |
| Ensayo de producción | NO repetido: el último (`9043c89`) es anterior a #81, #82 y a esta fase |

**Pendiente real**

| ID | Estado | Qué falta |
|---|---|---|
| IMPORT-BODY-LIMIT | PENDIENTE | Caddy no pone tope al cuerpo de una petición; el de 100 MB se comprueba cuando el servidor ya la recibió |
| EVIDENCE-CUSTOMER-WEB | PENDIENTE | El cliente no tiene pantalla web para ver las evidencias que se le comparten |
| TEST-ORDER-C15 | PENDIENTE | `C15InitialRaceTest` falla si es la primera clase en ejecutarse (ya ocurría en `master`) |
| HERO-VARIANT-LEGACY | OBSOLETO | Retirar `hero_variant` del modelo y de la API |
| DEP-TS6 | PROPUESTA | TypeScript 6 (#80) |

## 2026-10-04 — Cierre: frontend V3 como único diseño

`master` en `23d2603`. PR #82 (V3), #81 (PAYMENT-FISCAL-PRINT-01), #67 (`reportlab` 5),
#64 (`actions/setup-python` 7) y #59 (infraestructura de producción) están integrados.
Nada está publicado en Internet.

**Frontend V3.** La presentación V3 del propietario es el único diseño de la tienda, las
páginas de cuenta y el panel, sobre la lógica que ya tenía `master`. Cada archivo se
comparó a tres bandas; no se copió ninguna carpeta encima.

- Portada en la composición V3: hero partido, firma de marca con el isotipo como marca de
  agua al 13 % en ambos temas, categorías ilustradas, proceso de servicio, carrusel,
  soluciones, cercanía, preguntas y campaña.
- Todo sale del backend. Los rótulos del hero son las categorías de la tienda y el taller
  sólo se nombra si hay servicios publicados. Ninguna imagen está compilada: son las que
  la tienda sube desde su panel.
- Un solo hero, que sigue al tema. Desaparecen la losa oscura y la opción «Estilo del
  hero» del panel. La API sigue enviando `hero_variant`; el frontend lo ignora
  (HERO-VARIANT-LEGACY).
- El carrusel avanza despacio y de forma continua, cede el control al tocar, enfocar o
  desplazar, y se reanuda con su botón. Con «reducir movimiento» no avanza.
- El frontend anterior queda en la etiqueta `frontend-anterior-2026-10-04`.

**Corregido al verificar — CART-CSRF-01.** Con la sesión iniciada, agregar al carrito,
cambiar una cantidad, quitar una línea o validar un cupón respondían «CSRF token missing».
Esas peticiones salían sin el token y la cookie de acceso hace que el servidor lo exija.
Un visitante anónimo no lo sufría. Ahora salen por `fetchWithAuth`.

**Dependencias.** #67 se integró tras comparar a la vista los PDF con `reportlab` 4.4.10 y
5.0.1: nota de venta A4, ticket y recibo idénticos; factura A4 y ticket fiscal sólo
difieren en hora, resumen y QR. #64 se integró. #80 (TypeScript 6) queda abierta como
DEP-TS6: su CI pasa, no hace falta para el lanzamiento y se decide con calma.

| Medida | Resultado |
|---|---|
| Backend | 4865 pruebas en PostgreSQL 16, 0 fallos, 4 omitidas (CI de `1b62f31`) |
| Jest | 609/609 |
| Tipos · lint · build | limpio · 0 errores, 23 avisos · correcto |
| Playwright | 176/176, 0 omitidas |
| Ensayo de producción | `ENSAYO: OK` (83 + 26) sobre `9043c89`; hay que repetirlo sobre el commit que se despliegue |

**Pendiente real**

| ID | Estado | Qué falta |
|---|---|---|
| PRODUCT-PHOTO-UPLOAD | PENDIENTE | La foto de un producto sólo admite una dirección absoluta; no se puede subir desde el panel como las del hero y las categorías |
| DEV-PROXY-UPLOAD | PENDIENTE | En desarrollo, el proxy de Next rechaza subidas de más de ~1 MB. Producción no pasa por ese proxy |
| HERO-VARIANT-LEGACY | PROPUESTA | Retirar `hero_variant` del modelo y de la API |
| DEP-TS6 | PROPUESTA | TypeScript 6 (#80) |
| Texto de marca | DECISIÓN DEL PROPIETARIO | La V3 nombra a Apple en sus textos; no se compiló. El titular es el que la tienda escribe en su panel |

## 2026-10-04 — PAYMENT-FISCAL-PRINT-01: pago, comprobante impreso e impresión en tienda

Rama `feat/payment-fiscal-print`. Migraciones `0098` (logotipo) y `0099` (impresión).
Decisiones: DEC-PAY-01, DEC-FISC-PRINT-01, DEC-FISC-LOGO-01 y DEC-PRINT-01.

**Izipay.** Auditoría de la integración y un Izipay falso para pruebas
(`payments/fake_izipay.py`): el checkout corre hasta el socket y el falso comprueba el
contrato del token; firma, manipula y repite notificaciones. Ninguna prueba necesita
credenciales. Encontrado y corregido: una notificación contradictoria, bien firmada,
que llegaba después de autorizar marcaba el intento como «fallo de integridad» con el
pedido ya pagado (IZIPAY-REPLAY-INTEGRITY).

- **BLOCKED/CREDENTIALS**: la prueba contra el sandbox real (`IzipaySandboxSmokeTest`).
  La forma exacta del cuerpo de `Token/Generate` no se pudo leer en la referencia
  pública de Izipay; el arnés no la exige y sólo el sandbox la confirma
  (IZIPAY-TOKEN-CONTRACT).

**Representación impresa.** Auditada contra los Anexos I y II de la RS 114-2019/SUNAT.
No se encontró un «Anexo B» vigente sobre el papel.

- La etiqueta del documento del adquirente sigue su tipo (RUC, DNI, carné de
  extranjería, pasaporte). Antes decía «RUC» también en una boleta a un DNI.
- La leyenda nombra el comprobante; cada ítem lleva su unidad de medida; el ticket de
  80 mm imprime el precio de venta unitario y el valor resumen; el importe en letras y
  la forma de pago llegan al papel.
- Pendiente: totales exonerado/inafecto y descuentos por separado (FISCAL-PRINT-EXO).

**Logotipo.** La tienda elige el de sus comprobantes en Configuración › Comprobantes
(una imagen subida por ella). Cada comprobante congela el logotipo con el que se emitió:
una reimpresión lo conserva aunque la tienda lo cambie o lo borre. Se dibuja tal cual,
sin sombra, en el papel y en la vista previa.

**Impresión en tienda.** Cola por sucursal (`Printer`, `PrintAgent`, `PrintJob`) y un
agente local de un solo archivo (`backend/print_agent/`) para térmicas de 80 mm en red.

- El ticket se encola solo cuando un comprobante queda firmado o una nota de venta se
  crea, sobre un pedido pagado, en un local con impresora automática.
- Un trabajo por documento; cada entrega con su token; el agente no imprime dos veces
  lo que ya imprimió. Tras cinco intentos, una persona lo reenvía.
- Un agente sólo ve los trabajos de su sucursal. Las direcciones de impresora tienen
  que ser de una red local.
- La venta en caja responde con el trabajo que encoló: cobrar desde un teléfono no abre
  ningún diálogo de impresión. Pantalla nueva: Administración › Impresoras.

**De la tienda en línea al papel**, con las piezas de verdad y sin credenciales
(`test_payment_to_print.py`): carrito → checkout → Izipay falso firma → pagado →
comprobante firmado → PDF A4 y ticket → trabajo → el agente lo entrega a una impresora
simulada. Un pago rechazado, manipulado o repetido no deja ni un comprobante ni un
ticket de más.

**Revisión independiente del código** antes de subir: sin P0 ni P1; 12 hallazgos P2–P4,
todos corregidos con su prueba. Los tres P2: un `ESC` en el nombre del comprador llegaba
a la impresora como orden; no había espera entre reintentos; y la caja decía «enviado»
sin ningún agente escuchando. El detalle está en DEC-PRINT-01.

Validación local: 121 pruebas nuevas de backend (pago 21, papel 10, logotipo 10, cola 32,
API 29, agente 16, extremo a extremo 3), en SQLite y en PostgreSQL, más 796 de las clases
de pago, fiscal y caja existentes; Jest 602/602 (64 suites), typecheck, lint 0 errores /
23 avisos, build. La suite completa corre en la CI del PR.

## 2026-10-04 — Infraestructura de producción: ensayo final

Rama `deploy/production-vps` con `master` `1b748b1` incorporado. No se ha publicado nada en
Internet.

**El ensayo es un guion.** `sh deploy/rehearsal.sh` construye la pila de producción sin
caché, arranca PostgreSQL vacío, la recorre a través de Caddy como un cliente y la desmonta.
Proyecto, puertos y dominio reservados; certificado interno; sin correo ni cobros. Resultado
sobre `9043c89` (con gunicorn 26.2.0 y DRF 3.18.1): `ENSAYO: OK` — 83 comprobaciones del guion y 26 pasos de navegador, 0 fallos.
La tabla completa está en `docs/despliegue-produccion.md` §9.

**Imágenes públicas y evidencias privadas.** Comparten volumen y almacén, no autorización:

- cinco PNG sin fondo subidos por la API (hero, categoría, servicio, ubicación, campaña) se
  sirven a cualquiera con su transparencia intacta y caché inmutable, y se ven en la portada
  a 320, 390, 768 y 1440 px en claro y en oscuro, con sombra por silueta y sin fondo detrás;
- una evidencia del servicio técnico, en el mismo volumen, no se entrega sin sesión ni a
  quien no trabaja en la empresa;
- las claves reales del almacén no se alcanzan por ninguna ruta de archivos: Caddy no tiene
  `file_server`;
- SVG, GIF, HTML con extensión de imagen, PNG truncado y archivos de más de 8 MB se rechazan.

**Persistencia.** Datos y archivos sobreviven a apagar y encender, a reconstruir las imágenes
y recrear los contenedores, y a borrar todos los archivos y restaurar la copia.

**Cambios en la rama.** PostgreSQL 16 en producción, el mismo que valida la CI (no hay datos
de producción que migrar). Limpieza diaria de imágenes sin uso en la guía (§6.1.2).
Dependabot vigila también las imágenes base de los `Dockerfile.prod`.

**Lo que el ensayo enseñó del propio ensayo.** `seed_demo_users` se niega en producción, así
que el guion crea su orden de servicio. El inicio de sesión se limita a 5 por minuto: un
arnés que inicia más sesiones que eso se falla a sí mismo.

Estado: **READY FOR EXTERNAL PRODUCTION CONFIGURATION**. Falta lo que sólo el propietario
puede dar: dominio y DNS, servidor, credenciales SMTP, credenciales de producción de Izipay,
host de las fotos de producto y destino de la copia externa.
## 2026-10-04 — Playwright completo y aislamiento de tres pruebas

La pasada completa tras subir Playwright a 1.63 y reconstruir el entorno local encontró tres
pruebas que dependían de algo ajeno a la propia pasada. Ninguna era un defecto del producto.

- `demo-accounts`: comparaba la tarjeta de accesos con un backend en una dirección escrita a
  mano (`127.0.0.1:8000`). Pasaba sólo mientras ese otro servidor estuviera encendido y
  sembrado igual. Ahora pregunta al backend de la pasada (`E2E_API_BASE`).
- `pos-ticket`: leía el cuerpo del PDF de la respuesta que la página consume como blob. Desde
  Playwright 1.63 ese cuerpo llega vacío al arnés aunque el navegador lo recibe entero
  (comprobado: 2628 bytes, `%PDF`). El PDF se pide otra vez con la misma sesión, y la respuesta
  de la página se comprueba por estado, tipo y tamaño.
- `skip-link`: iniciaba sesión sin respetar el límite de 5 por minuto y fallaba cuando las
  pruebas anteriores habían gastado la ventana. Espera y reintenta, como el resto.

La base de E2E se pierde con `/tmp`; `AGENTS.md` §6 dice ahora cómo se reconstruye. Una base
sembrada desde cero omite las 9 pruebas de `fiscal-invoice` (no tiene un pedido pagado con
factura), y la copia de la base de desarrollo apunta sus fotos a un host externo que
`next/image` rechaza. Una prueba omitida no cuenta como verde.

Validación sobre `master` `a46b5d3` más estas tres correcciones: **Playwright 171/171, 0
omitidas, 10,2 min.** Jest 590/590, typecheck y lint sin cambios.

Dependabot: mergeados #63 (`actions/checkout` 7) y #66 (DRF 3.18.1, gunicorn 26.2.0,
pillow-heif 1.8.0, urllib3 2.8.0; CI 4744 pruebas). #64 (`actions/setup-python` 7) tiene la CI
verde pero GitHub rechaza el merge con el token de esta sesión («sin permiso `workflow`»):
lo mergea el propietario. #67 (`reportlab` 5) queda abierta como DEP-REPORTLAB5: es la
librería de los PDF y pide comparar un ticket y un A4 a la vista.

## 2026-10-04 — Limpieza de imágenes de la tienda (STOREFRONT-IMAGE-CLEANUP)

Una imagen subida se quedaba para siempre en el almacén: reemplazar la del hero dejaba la
anterior, y también una subida que nunca se guardó.

- Al reemplazar o vaciar una imagen (portada, servicio, ubicación, categoría, campaña), la
  anterior se borra **sólo si ningún campo de ninguna empresa la sigue usando**. Las
  referencias son direcciones en campos de texto, así que se cuentan en todos los campos que
  pueden llevar una dirección (`storefront_media.reference_fields()` los calcula; hoy son 23).
- El recuento se hace con la fila de la imagen bloqueada, y colocar una imagen toma el mismo
  bloqueo: un borrado y una colocación no pueden cruzarse. El archivo se borra al confirmarse
  la transacción.
- Colocar una imagen que ya no existe, o que es de otra empresa, responde 400 con el mismo
  mensaje: no se confirma que exista la de otra tienda.
- `python manage.py cleanup_storefront_images [--older-than-hours 24] [--dry-run]` borra las
  subidas que nunca se colocaron. Cada borrado se audita bajo su empresa
  (`storefront_image_deleted`).
- De la revisión de #60: un PNG con transparencia por color clave (tRNS en RGB o en escala de
  grises) conserva su transparencia, y la ruta pública responde 404 para una empresa
  desactivada.

Sin migraciones nuevas. Validación (CI de #73, PostgreSQL 16): 4744 pruebas, 0 fallos,
3 omitidas, 2516 s.

Trabajo local: un reinicio del equipo vació `/tmp` con los worktrees dentro. No se perdió nada
confirmado. Los worktrees pasan a `~/Library/Caches/blackdog-worktrees/` (`AGENTS.md` §5).

## 2026-10-04 — Cierre previo al despliegue: menú, cabeceras y clasificación

**Menú del panel.** Dos pantallas tenían dos entradas cada una (`/admin/inventory/reports`
bajo Inventario y bajo Reportes; `/admin/settings` como «Empresa» y como «Configuración»,
con la misma capacidad), y `admin.areas` estaba definido dos veces, la segunda diciendo
«pantalla pendiente» de una pantalla que existe. Queda una entrada por pantalla y un
identificador por módulo, con prueba que lo exige.

**Cabeceras.** Auditoría de la política de contenido: no usa `unsafe-inline`,
`unsafe-eval` ni comodines; sólo limita quién puede enmarcar la página y a dónde apunta
`<base>`. Se añade `Permissions-Policy: camera=(), microphone=(), geolocation=()` (la
aplicación no usa ninguna de las tres). Una política de scripts queda como CSP-01.

**Clasificación.**

| ID | Estado | Motivo |
|---|---|---|
| AUDIT-01…06 | PROPUESTA | Ediciones de borradores sin fila de auditoría; todos los cierres se auditan. Detalle por función en `docs/AUDIT_MEMORY.md` |
| CSP-01 | PROPUESTA | Exige nonce por petición y la captura de red del SDK de Izipay |
| LINT-EFFECT-01 | PROPUESTA | 23 avisos; cambia el patrón de carga de 20 pantallas |
| INTERNAL-UI-KIT | PROPUESTA | Componentes del panel definidos en tres sitios |
| `uxui/phase-03-internal-ui` | OBSOLETO | 578 commits detrás; mergearla revertiría el panel y la portada |
| DEP-TS7, DEP-ESLINT10 | PROPUESTA | Las versiones mayores rompen la CI |

Dependabot: mergeados #65 (`setup-node`), #68 (menores y parches del frontend) y #70
(`jest-dom`); cerrados #69, #71 y #72 con su motivo.

Validación: Jest 590/590 (62 suites), typecheck OK, lint 0 errores/23 avisos.

## 2026-10-04 — Cabecera y pie V4

La cabecera y el pie ya salían enteros de la configuración de la tienda; no cambia qué
muestran. Se corrigen los defectos reales del armazón:

- **Categorías sin ratón.** Sólo se abrían al pasar el puntero. Ahora «Catálogo» es un
  enlace y a su lado hay un botón («Categorías del catálogo») con `aria-expanded` y
  `aria-controls`. Se abre con teclado, Escape lo cierra y devuelve el foco, y se cierra
  cuando el foco sale. Una tienda sin categorías no muestra el botón.
- **Móvil.** El carrito era un icono sin nombre accesible; ahora dice «Carrito» y cuántos
  artículos lleva. Escape cierra el menú y devuelve el foco. Carrito y menú miden 44 px.
- **Pie.** La banda de cierre ya no repite el logotipo que el pie pinta debajo; usa la
  tipografía de V4. Las columnas «Tienda» y «Servicios» son navegaciones con nombre. Las
  redes miden 44 px y sólo aparecen si la tienda las publicó.
- **Cierre de sesión.** Sigue siendo una carga completa (tira lo que la sesión tenía en
  memoria) y ya no deja la página anterior en el historial.

Dependencias: Next 16.3.8, React 19.3.0, Playwright 1.63.0 (#68, Dependabot).

Validación: Jest 587/587 (62 suites), typecheck OK, lint 0 errores/23 avisos (los 23 son
`react-hooks/set-state-in-effect`; ver LINT-EFFECT-01). Playwright de tienda y sesión:
112/112, con una prueba nueva que abre y cierra las categorías con el teclado.

**LINT-EFFECT-01 (P4, propuesta).** Los 23 avisos restantes señalan pantallas que cargan
datos con `setState` dentro de un efecto. No hay un defecto asociado; quitarlos exige
cambiar el patrón de carga de 20 pantallas del panel. No se silencian.

## 2026-10-04 — Profundidad de los recortes (revisión de #60)

La revisión de Storefront V4 no dejó hallazgos P0 ni P1. Corregido en el frontend:

- **Sombra sobre superficies oscuras (P2).** En el hero oscuro el estilo en línea
  pisaba el halo claro y el recorte quedaba sin profundidad; lo mismo en la promoción
  inferior y en todo el tema oscuro. El valor vive ahora en dos variables de CSS
  (`--cutout-shadow`, `--cutout-shadow-on-slab`); el tema oscuro apunta la primera a la
  segunda. `storefrontMediaStyle(src, "page" | "slab")` sólo dice sobre qué superficie
  está la imagen. La regla duplicada `.v3-cutout` desaparece.
- Las imágenes de servicio y de ubicación ya no pintan un azulejo detrás del recorte.
- La imagen propia de la portada es decorativa: no toma el título de una campaña sin imagen.
- El nombre accesible del campo de subida empieza por el texto visible del botón
  («Subir imagen: …», «Cambiar imagen: …») — WCAG 2.5.3.
- Los títulos de sección parten una palabra larga antes que desbordar.

Validación: Jest 575/575 (61 suites), typecheck OK, lint 0 errores/25 avisos. Playwright
de la tienda (imágenes V4, contraste, hero, ajuste de texto, tienda V3, enlace de salto):
116 pruebas OK; una falló en la pasada conjunta por el límite del carrito y pasó sola.

Las dos correcciones de backend de la misma revisión (transparencia por color clave,
imágenes de una empresa desactivada) van con la limpieza de imágenes en el PR #73.

## 2026-10-04 — Actualización de dependencias (CI-03)

`.github/dependabot.yml`: una vez por semana (lunes 06:00, Lima) Dependabot abre pull
requests para `pip` (`/backend`), `npm` (`/frontend`) y GitHub Actions. Las versiones
menores y de parche llegan agrupadas por ecosistema; las mayores, por separado. Django se
queda en su línea LTS 5.2 y Next/React en su versión mayor: moverlos es una migración
planificada. Nada se mergea solo: cada PR pasa la misma CI que cualquier cambio.

Pendiente del propietario en la configuración del repositorio: activar las alertas de
vulnerabilidad, el escaneo de secretos y la protección de push (hoy apagados).

## 2026-10-04 — Sistema de agentes

Se incorpora política persistente de agentes y eficiencia de contexto: `AGENTS.md`,
`docs/NEXT_ACTION.md`, `docs/AGENT_TOKEN_POLICY.md`, `docs/AGENT_BOOTSTRAP.md` y
`docs/CODEBASE_MAP.md`. Sin cambios de código. PR #60 (Storefront V4) ya está en
`master` por merge `e40e440`.

## 2026-10-03 — Portada V4: imágenes que la tienda sube desde su panel

Rama `feat/storefront-v4-images`, desde `master` `833fdec`. Código en `3fa9b42`.
Estado: **IMPLEMENTADO en esta rama**, pendiente de revisión y merge.

El propietario pidió la portada del diseño V4 con los huecos de imagen listos
para llenarlos desde el panel, y que un PNG sin fondo se vea sin fondo.

Qué hay ahora:

- **Subida de imágenes (`0e9db9d`).** `POST /api/admin/storefront/images/`
  (`company.manage`). Acepta PNG, JPEG y WebP; el tipo lo decide el
  decodificador, no el nombre del archivo. La imagen se vuelve a codificar desde
  sus píxeles, así que no sale ningún metadato, y se reduce si pasa de 2400 px.
  **PNG y WebP conservan la transparencia.** La dirección pública es
  `/api/storefront/images/<id>`, con un identificador aleatorio.
- **Huecos de imagen tenant-aware.** Hero, una imagen por categoría, una imagen
  opcional del bloque de servicio y una de «Cerca de ti». `0096` introduce la
  tubería de imágenes y `0097` añade los dos huecos editoriales sin reescribir la
  migración ya aplicada en entornos locales.
- **Panel (`57ed321` + seguimiento V4).** En «Escaparate» hay huecos de imagen
  para hero, campaña, categorías, servicio técnico y ubicación. La vista previa
  usa cuadrícula para comprobar transparencia. Toda imagen servida por la tubería
  propia del escaparate recibe una sombra `drop-shadow` suave; en PNG/WebP
  transparentes sigue el contorno del recorte en vez de dibujar una caja.
- **Portada V4 (`9c39716`).** El hero tiene dos estilos y lo elige la tienda; el
  oscuro sigue siendo el de quien no eligió. Las categorías son tarjetas con su
  imagen; una sin imagen muestra un hueco tranquilo, no una imagen rota. Con el
  hero claro sigue una franja de marca oscura con el isotipo. El bloque de
  servicio lista los servicios de la tienda. «Cerca de ti» sólo aparece con una
  dirección publicada.

Lo que no cambia: ninguna imagen, categoría ni texto del piloto está en el
código. Las imágenes de la propuesta de Figma siguen fuera del repositorio; la
tienda sube las suyas (STOREFRONT-IMAGES-LICENSE sigue BLOQUEADO para subirlas
al repositorio, y ya no hace falta que estén en él).

Decisiones que esto cambia:

- STOREFRONT-HERO-VARIANT = IMPLEMENTADO. Sustituye a «el hero es una losa
  oscura para todas las tiendas»: la losa es el valor por defecto, no la única.
  Las pruebas que protegen la losa siguen midiéndola tal cual.
- STOREFRONT-EDITORIAL-CMS = PARCIAL. Hay imagen por categoría e imagen de hero;
  no hay más material editorial.

Dónde se guardan: en el mismo almacenamiento que las evidencias, bajo
`companies/<id>/storefront/`, y se sirven por la API. En el despliegue preparado
eso es el volumen `evidence`, que ya entra en la copia de seguridad.

Encontrado y corregido por el camino:

- **IMPORT-UPLOAD-415 (`b5de287`).** Importar productos o stock desde el panel
  respondía 415: el archivo salía con una cabecera `Content-Type` vacía. Ya estaba
  roto en `master`. Confirmado en navegador antes y después.
- **`backend/private-media/` no estaba en `.gitignore` (`3fa9b42`).** Ahí viven
  las evidencias de servicio. Un `git add -A` en una copia usada podía publicarlas.
  Nunca llegó a ocurrir: no hay ningún archivo de esa carpeta en el historial.

Pruebas nuevas: `test_storefront_media` (26, backend), `image-upload-field` (7),
`category-images-editor` (3), `storefront-v4-home` (12), tres casos en
`fetch-with-auth`, y `e2e/storefront-v4-images.spec.ts`, que sube un recorte en el
panel con un navegador real y comprueba en la portada pública que sus esquinas
siguen transparentes y que nada pinta un fondo detrás.

Validación sobre `3fa9b42`: backend, 26 pruebas propias y 161 vecinas en
PostgreSQL, `makemigrations --check` sin cambios; la suite completa la da el CI.
Frontend 563 pruebas en 60 suites, OK; typecheck OK; lint 0 errores y 25
advertencias; build OK (52 páginas); Playwright 170 de 170, sin fallos, omitidas ni reintentos, 10,5 min.

Una pasada anterior de Playwright no cuenta: el equipo se suspendió veinte
minutos a mitad de la ejecución y dos pruebas agotaron su tiempo. Se repitió
entera.

Deuda nueva:

- STOREFRONT-IMAGE-CLEANUP. Una imagen subida y luego sustituida queda guardada.
  No hay listado ni borrado.
- La cabecera y el pie siguen con el diseño anterior; el diseño V4 los simplifica.
## 2026-10-03 — DEPLOY-PREP: la infraestructura de producción, sobre el master actual

Rama `deploy/production-vps`, con `master` `833fdec` incorporado. Estado:
**PARCIAL** hasta que el PR esté integrado; nada desplegado.

Qué añade: `backend/Dockerfile.prod` y `frontend/Dockerfile.prod`,
`docker-compose.prod.yml`, `deploy/Caddyfile`, `deploy/.env.production.example`,
los guiones de copia y restauración, y la guía
[docs/despliegue-produccion.md](docs/despliegue-produccion.md). No cambia código de
la aplicación ni migraciones.

Topología: internet → Caddy (único que publica puertos, HTTPS automático) →
`/api/*` a Django con gunicorn, lo demás a Next → PostgreSQL en la red privada.
Un solo proxy delante de Django: Caddy sobrescribe las cabeceras de dirección del
cliente y Django la lee con `TRUSTED_PROXY_COUNT=1`.

Decisiones que quedan fijadas:

- **Un proceso de Django, ocho hilos.** Los límites de peticiones se cuentan en la
  memoria del proceso y así son exactos. THROTTLE-CACHE-01 queda controlado, no
  cerrado: subir procesos exige antes una caché compartida, y la guía lo dice.
- **TOKEN-HYGIENE-01 resuelto en la guía.** `flushexpiredtokens` una vez al día
  desde el `crontab` del servidor, en el contenedor `backend`, con cómo comprobarlo.
- **Las migraciones no se aplican al arrancar.** Son un paso explícito de cada
  despliegue.
- **Almacenamiento.** Fotos de producto, imagen de campaña y logotipos son URL
  públicas que la tienda carga donde elija. Las evidencias del servicio técnico
  son lo único que guarda la aplicación y nunca tienen URL pública.

Ajustes hechos al traer `master`: Caddy ya no pisa la política de referente que
envía la aplicación; el frontend tiene comprobación de salud y Caddy espera a que
las dos aplicaciones respondan; los guiones de copia se pueden ensayar con otro
nombre de proyecto.

Ensayo completo sobre `f0c29ce` (2026-10-03): imágenes sin caché, PostgreSQL
vacío, 31 comprobaciones, con navegador real a través de Caddy. Todas pasan; el
detalle está en la sección 9 de la guía. Un primer ensayo dio tres fallos en
comprobaciones hechas con `curl`; eran comillas mal anidadas en el guion de
ensayo, no la aplicación. Se corrigió el guion y se repitió entero.

Escaneo de los commits a publicar: sin secretos, sin datos, sin copias de
seguridad. El archivo de ejemplo lleva todos los secretos vacíos.

El respaldo de los datos locales sigue fuera del repositorio y sin tocar
(integridad correcta, sin relaciones rotas; sus ocho usuarios son de
demostración y no pasan a producción).

Pendiente de datos del propietario, sin los cuales no se publica:

| Dato | Estado |
|---|---|
| Dominio y DNS, certificado público | PENDIENTE DOMINIO/DNS |
| Servidor (VPS) | PENDIENTE CONTRATACIÓN |
| SMTP | PENDIENTE CREDENCIALES |
| Izipay producción | PENDIENTE CREDENCIALES (queda en `sandbox`) |
| Host de las fotos de producto | PENDIENTE DECISIÓN |
| Destino de la copia externa | PENDIENTE DECISIÓN |
| Imágenes del trabajo paralelo | BLOQUEADO: LICENCIA |

Deuda nueva: LOGIN-CSRF-01 (baja). El inicio de sesión no rechaza por origen;
las operaciones con sesión sí.

## 2026-10-02 — FE-AUTH-06 y enlace «Saltar al contenido»

Rama `fix/frontend-proxy-redirects-skip-link`. Código en `085aa2e` y `cf72ee5`,
juntos en `abfda62`. Estado: **IMPLEMENTADO / MERGED** por PR #57 (`833fdec`). Sin backend, sin
migraciones.

- **FE-AUTH-06 — el proxy `/api` sólo sigue las redirecciones del propio backend
  (`085aa2e`).** Seguía en el servidor cualquier redirección reenviando las
  cabeceras del visitante. Hay una que sale del sitio: con las evidencias en un
  almacenamiento externo, el backend responde 302 hacia una URL firmada de ese
  proveedor, y el proxy le entregaba el `X-CSRFToken` del visitante. Ahora una
  redirección hacia otro origen vuelve al navegador, que la sigue solo. Dentro
  del backend se sigue, con la sesión, sólo bajo `/api/` y como mucho tres saltos.
- **Enlace «Saltar al contenido» (`cf72ee5`).** Quien navega con teclado o lector
  de pantalla recorría la cabecera entera en cada página. El enlace existió y se
  perdió al reconciliar la interfaz; el panel conservaba el destino sin nadie que
  apuntara a él. Es el primer tabulador, invisible hasta recibir el foco, y mueve
  el foco al contenido, en la tienda y en el panel.

Pruebas: `api-proxy-redirects.test.ts` (8; 6 fallan sobre `master`),
`skip-link.test.tsx` (3; 2 fallan sobre `master`) y `e2e/skip-link.spec.ts` (5,
con teclado real).

Validación sobre `abfda62`: frontend 538 pruebas en 57 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 169 de 169,
sin fallos, omitidas ni reintentos, 9,1 min, sin suspensiones del equipo. El
árbol de `frontend/` de esta rama no cambió al incorporar `master`.

## 2026-10-02 — AUDIT-07 y DEP-05: auditoría del catálogo y versiones de parche

Rama `fix/audit-log-company`, sobre `security/backend-hardening`. Estado:
**IMPLEMENTADO / MERGED** por PR #56 (`f7fd6e6`). CI de backend sobre una
instalación limpia con las versiones nuevas: 4686 pruebas, 0 fallos, 3 omitidas.
Sin migraciones.

- **AUDIT-07 (`06cd798`).** El registro de auditoría de una empresa sólo enseña
  las filas que llevan esa empresa. Cambiar un producto (precio, nombre,
  publicación) y crear una categoría escribían la fila sin empresa: existía, pero
  ningún administrador del tenant podía verla. Ahora la llevan. El cambio de rol
  global sigue sin empresa a propósito: es una operación de plataforma. Las filas
  antiguas de catálogo sin empresa no se rellenan; en una base nueva no existen.
- **DEP-05 (`65d34ad`).** Cinco dependencias del backend pasan al último parche
  de su línea: djangorestframework 3.17.2, psycopg2-binary 2.9.13, boto3
  1.43.107, reportlab 4.4.10 y cryptography 50.0.2.

Pruebas: `test_audit_company` (4; 3 fallan antes del cambio). La suite completa
sobre una instalación limpia con las versiones nuevas la da el CI de backend de
este PR.

AUDIT-01…06 = PROPUESTA. Son ediciones de borrador sin fila de auditoría: líneas
de presupuesto, líneas de transferencia, cantidades de un recuento y audiencia de
un comunicado. Sus cierres (publicar, despachar, aprobar) sí se auditan y el
resultado queda en el Kardex o en el documento. Falta decidir si cada edición de
un borrador merece su propia fila.

## 2026-10-02 — Endurecimiento del backend: sesión, configuración, transferencias y admin

Rama `security/backend-hardening`, desde `master` `dbe30b2`. Estado:
**IMPLEMENTADO / MERGED** por PR #55 (`bd6dbc2`). CI de backend: 4682 pruebas, 0
fallos, 3 omitidas. Sin migraciones. Sin cambios en contratos de la API salvo los que
se dicen.

- **SEC-SET-04-A — renovar la sesión tiene límite (`e066183`).** Las dos rutas de
  renovación (cookie para la web, cuerpo para la app) no tenían limitador, y cada
  renovación válida escribe una fila de token. Ahora comparten un cupo de 30 por
  minuto por dirección. Sólo cuentan las peticiones que traen un refresh: la web
  intenta renovar en cada 401, también para visitantes sin sesión, y esas
  peticiones no gastan el cupo de quien sí la tiene.
- **AUTH-LOGGING-01 — cada intento de inicio de sesión deja registro
  (`7d5efc8`).** Ningún canal lo hacía. Fallos a nivel de aviso con canal,
  dirección y el nombre escrito; aciertos con el identificador del usuario. La
  contraseña no se registra nunca. Son líneas de registro, no filas: un anónimo no
  puede llenar una tabla.
- **Configuración que falla cerrada (`e2dff73`).** `JWT_COOKIE_SAMESITE` sólo
  admite `Lax` o `Strict` (SEC-SET-03). Producción responde sólo JSON; la API
  navegable queda en desarrollo (SEC-SET-09). Producción no arranca con
  `FRONTEND_URL` o `CHECKOUT_RETURN_URL` ausentes o en `localhost` (SEC-SET-10,
  ENV-02). Hay configuración de registro: antes no había ninguna y los eventos de
  seguridad de Django se descartaban en producción (SEC-SET-06).
- **SEC-SET-05 — la importación de Excel aplica su límite antes de leer
  (`e2dff73`).** Leía el archivo entero y después comparaba con 10 MB.
- **ENV-04 — `.env.example` describe todas las variables que lee el backend
  (`a6beda6`).** Faltaban 27.
- **INV-LEGACY-V1-F2 — una línea no se edita sobre una transferencia ya despachada
  (`1f965f7`).** Se decidía si era borrador mirando el objeto en la mano, sin
  bloquear la fila; un despacho simultáneo dejaba la línea escrita sobre un
  documento cuyas unidades ya habían salido. Ahora se bloquea y se relee, con el
  mismo bloqueo que toma el despacho.
- **INV-LEGACY-V1-F3 — `page_size` negativo ya no responde 500 (`1f965f7`).**
- **SEC-SET-02 — el admin de Django no se registra en producción (`79d1077`,
  `b0d2434`).** Trabajo de la otra sesión, incorporado aquí. En producción no
  existe la ruta `/admin/` del backend; en desarrollo sigue disponible.

Cambios que ve quien despliega: producción exige `FRONTEND_URL` y
`CHECKOUT_RETURN_URL` reales, y el admin de Django deja de existir allí. El primer
administrador se crea con `createsuperuser`, como ya decía la guía de despliegue.

Pruebas nuevas: `test_refresh_throttle` (8), `test_security_log` (6),
`test_production_settings` (14; cada ajuste se comprueba arrancando un proceso
nuevo con ese entorno), `test_transfer_line_lock` (8) y
`test_production_url_surface` (3). Todas se vieron fallar antes del cambio.

Validación local: las 55 pruebas del área, OK en PostgreSQL; `check` y
`makemigrations --check` sin cambios. La suite completa se midió por separado
sobre el límite de renovación (`e066183`: 4651 pruebas, 0 fallos, 3 omitidas) y
sobre el cambio del admin (`7f0f459`: 4646, 0 fallos, 3 omitidas); la del conjunto
la da el CI de backend de este PR. Con el backend del límite de renovación,
Playwright completo: 164 de 164.

Queda abierto, con el motivo:

- **F-TENANT-01 = CORREGIDO en rama, pendiente de CI/merge.** El alta directa
  por `POST /api/admin/memberships/` queda reservada al administrador de
  plataforma. Un administrador de empresa incorpora personal mediante
  `StaffInvitation` + aceptación, que ya es el flujo de la interfaz. Así no
  puede vincular por id a una cuenta global que nunca aceptó entrar al tenant.
- **THROTTLE-CACHE-01 = PENDIENTE.** Los límites se cuentan en la memoria de cada
  proceso. Con un proceso (lo que usa el despliegue preparado) son exactos; con
  varios, cada uno cuenta por su lado. Compartirlos necesita una caché común.
- **TOKEN-HYGIENE-01 = PENDIENTE.** Las filas de token caducadas no se purgan
  solas; falta programar `flushexpiredtokens` en el servidor.

## 2026-10-02 — F-TENANT-01: alta de personal con consentimiento

Rama `security/f-tenant-01-consent-based-membership`, desde `master`
`833fdec`. Estado: **PARCIAL / pendiente de CI y merge**.

El endpoint de bajo nivel `POST /api/admin/memberships/` deja de aceptar altas
directas hechas por administradores de empresa. Se conserva para el administrador
de plataforma como herramienta de bootstrap/migración. El flujo normal de empresa
es la invitación existente: la persona recibe la invitación y su aceptación crea
la membresía.

No hay migraciones. GET/PATCH de membresías siguen tenant-scoped; no se cambia
RBAC, branch scope ni la interfaz de Personal.

Cobertura nueva: `test_membership_consent.py` comprueba que un admin de empresa
recibe 403 sin crear la membresía ni obtener el username y que un platform admin
conserva el alta directa.

## 2026-10-02 — Backend CI sobre PostgreSQL

Rama `ci/backend-postgres-validation`, desde `master` `1815ac1`.
Estado: **IMPLEMENTADO / MERGED** por PR #49 (`dbe30b2`). La tercera ejecución, sobre
`d195632`, terminó en verde. La primera ejecución se canceló al
llegar a su límite de 35 minutos con la suite aún corriendo, sin ninguna prueba
fallida; el límite pasa a 120 minutos (`0a17afd`).

La segunda ejecución terminó en 53 minutos: 4643 pruebas, 1 fallo y 16 errores.
Los dos eran defectos reales que las máquinas de desarrollo escondían:

- **`qrcode` no estaba en `requirements.txt`.** Lo importa `store/fiscal/qr.py`
  para el código QR del comprobante electrónico. Estaba instalado en las máquinas
  de desarrollo, así que las pruebas pasaban allí; en una instalación limpia —el
  runner de CI y la imagen de producción— todo PDF fiscal fallaba con
  `ModuleNotFoundError` (16 errores). Se declara `qrcode==8.2`. Se revisaron los
  demás paquetes que importa el backend: no falta ninguno más.
- **Una prueba dependía de la colación de la base.** `test_ordering_name_asc`
  esperaba «Mac Studio» antes de «MacBook Air», que es el orden por bytes de la
  base local (colación `C`). La imagen de PostgreSQL usa una colación lingüística
  (`en_US`), que ignora el espacio y pone «MacBook» primero. Los dos órdenes son
  alfabéticos. La prueba compara ahora contra el orden por nombre de la propia
  base y fija el par en el que todas las colaciones coinciden. El catálogo en
  producción ordena por nombre con la colación de su base.

Se añade una compuerta reproducible para cualquier cambio de backend:
PostgreSQL 16, Python 3.12, instalación desde `backend/requirements.txt`,
`manage.py check`, `makemigrations --check --dry-run` y la suite completa
`manage.py test`. La suite corre en un solo proceso, sobre PostgreSQL, para que
los cambios de seguridad y persistencia no dependan de una base SQLite local.

No cambia código de aplicación, modelos, migraciones, auth, RBAC ni contratos API.

## 2026-10-02 — Endurecimiento del frontend: FE-AUTH-02, FE-AUTH-04, FE-AUTH-07

Rama `security/frontend-hardening`, desde `master` `3f70ca0`. Código en `113a8dd`.
Estado: **CORREGIDO** en esta rama. Sin backend, sin migraciones. Eran hallazgos
«sin veredicto» de la auditoría F1; se verificaron en el código antes de tocarlos.

- **FE-AUTH-02 — clave del carrito anónimo (`5adcd28`).** Esa clave es lo único
  que elige un carrito de invitado en el servidor. Se fabricaba con la hora y seis
  caracteres de `Math.random()`. Las claves nuevas salen de `crypto.randomUUID`
  (o de `crypto.getRandomValues` donde falta). Quien ya tenía una clave la
  conserva, así que nadie pierde su carrito.
- **FE-AUTH-07 — la sesión sólo viaja a la API propia (`40f9769`).**
  `fetchWithAuth` añadía cookies y token CSRF a cualquier URL que le pasaran.
  Ningún llamador le pasaba una ajena (revisados los 105), pero era una costumbre
  de los llamadores, no una propiedad de la función. Ahora rechaza antes de la red
  cualquier URL que no esté bajo `API_BASE`.
- **FE-AUTH-04 — cabeceras de seguridad (`113a8dd`).** El frontend no enviaba
  ninguna. Todas las rutas envían ahora `X-Frame-Options: DENY`, una política de
  contenido estrecha (`frame-ancestors 'none'; base-uri 'self'`), `nosniff` y
  política de referente. Las tres páginas que reciben un token de un solo uso en
  la URL (verificar correo, restablecer contraseña, aceptar invitación) envían
  `no-referrer`. No hay política de scripts ni de estilos: exigiría un nonce en
  cada script que emite Next y es un cambio aparte (CSP-SCRIPT = PROPUESTA).
  Tampoco `object-src`: el ticket de caja se imprime como PDF en un marco y esa
  directiva puede bloquear el visor.

Revisados y sin cambio: FE-AUTH-08 (la tarjeta de cuentas de demostración sólo se
pinta en desarrollo y el servidor responde 404 fuera de él: aceptado) y FE-AUTH-09
(la configuración de la tienda se pide desde el servidor sin reenviar el host;
con una sola tienda por despliegue resuelve por `DEFAULT_STOREFRONT_COMPANY_SLUG`;
para varias tiendas por dominio es una decisión de arquitectura: PROPUESTA).
FE-AUTH-06 (el proxy sigue redirecciones reenviando cabeceras) queda PENDIENTE.

Pruebas: `cart-session-key.test.ts` (4; 3 fallan sobre `master`),
`fetch-with-auth.test.ts` (6 casos nuevos; 5 fallan sobre `master`) y
`security-headers.test.ts` (6; los 6 fallan sobre `master`). Cabeceras
comprobadas contra un servidor real.

Validación sobre `113a8dd`: frontend 527 pruebas en 55 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 164 de 164,
sin fallos, omitidas ni reintentos, 10,2 min. La impresión del ticket de caja
sigue pasando con las cabeceras nuevas.

## 2026-10-02 — DRIFT-02: el ajuste de inventario dice en qué sucursal se aplica

Rama `fix/inventory-adjust-branch`. Código en `068bee1`, con `master` `a6d725b`
incorporado en `1fa05af`. Estado: **IMPLEMENTADO / MERGED** por PR #53 (`3f70ca0`). Sin backend, sin
migraciones.

El servidor acepta `branch` en el ajuste de inventario y, si no llega, lo aplica a
la sucursal por defecto de quien ajusta. La pantalla nunca lo enviaba: en una
empresa con varias sucursales todos los ajustes caían en la sucursal por defecto,
sin decirlo y sin poder elegir otra.

Ahora, con más de una sucursal al alcance, el formulario pregunta, parte de la
sucursal por defecto y envía la elegida. Si no hay sucursal por defecto, pide
escogerla antes de enviar. Con una sola sucursal —el caso del piloto— no pregunta
nada y la petición es la de siempre. El servidor sigue decidiendo si quien ajusta
alcanza esa sucursal.

Pruebas: `inventory-adjust-branch.test.tsx` (5 casos; 3 fallan sobre `master`).
Contrato del servidor comprobado sobre una copia desechable de la base con dos
sucursales: con `branch` el movimiento queda en esa sucursal; sin `branch`, en la
de por defecto; con una sucursal inexistente responde 404.

Validación sobre `1fa05af`: frontend 511 pruebas en 53 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 164 de 164,
sin fallos, omitidas ni reintentos.

## 2026-10-02 — RBAC-F3 y RBAC-F4: el panel no ofrece lo que el servidor niega

Rama `fix/staff-actions-capability`, desde `master` `64b4d5e`. Código en
`4f5d736`. Estado: **IMPLEMENTADO / MERGED** por PR #52 (`a6d725b`). Sin backend, sin migraciones. La
autoridad sigue en el servidor; cambia sólo qué enseña la interfaz.

- **Personal (RBAC-F4, `58d17de`).** Ver al personal pide `memberships.view`;
  invitar, desactivar el acceso y reenviar o revocar una invitación piden
  `memberships.manage`. La pantalla pintaba todos los botones a quien pudiera
  entrar, y a quien sólo podía ver cada clic le devolvía un 403. Ahora los botones
  siguen la capacidad que comprueba el servidor.
- **Menú del panel (RBAC-F3, `847d3bf`).** Cada página decide con las capacidades
  cuando hay empresa, y con el rol antiguo sólo para el operador sin empresa. El
  menú seguía otra regla: si las capacidades no alcanzaban, caía al rol antiguo y
  listaba módulos cuya página respondía «sin permiso». Ahora usa la misma regla
  que las páginas. Auditoría declara `memberships.view`, que es lo que piden su
  página y el servidor; antes sólo declaraba rol antiguo y quien tenía la
  capacidad no la veía en el menú.
- **Código sin uso (`4f5d736`).** Se elimina `BranchAccessPanel.tsx` (334 líneas):
  ninguna pantalla lo monta y nada lo importa. Conservaba la oferta de «Todas».

Revisados y ya corregidos en `master` por trabajo posterior a la auditoría F1, sin
cambio aquí: RBAC-F6 (detalle de transferencia: las acciones piden
`inventory.adjust`), RBAC-F7 (accesos del personal: `memberships.manage`) y
RBAC-F11 (detalle de pedido: reenviar correo, nota de venta y comprobante piden
su capacidad). RBAC-F5 era el mismo defecto del menú que RBAC-F3.

Pruebas: `staff-screen-authority.test.tsx` (3 casos; el de sólo lectura falla
sobre `master`) e `internal-modules-access.test.ts` (9 casos; 6 fallan sobre
`master`). En navegador, con las cuentas de ventas, inventario y técnico: cada
entrada del menú abre su página, ninguna responde «sin permiso».

Validación sobre `4f5d736`: frontend 506 pruebas en 52 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 164 de 164,
sin fallos, omitidas ni reintentos, 9,0 min.

Deuda menor observada: el menú lista dos entradas hacia `/admin/settings`
(«Empresa» y «Configuración») y dos hacia `/admin/inventory/reports`.

## 2026-10-02 — ADMIN-MENU-ARIA: el botón del menú móvil del panel dice qué abre

Rama `fix/admin-menu-trigger-aria`. Código en `e2ce0e2`, con `master` `2d9cc97`
incorporado en `02b8ba4`. Estado: **IMPLEMENTADO / MERGED** por PR #51 (`64b4d5e`). Sin backend, sin
migraciones, sin cambios de permisos.

El cajón de navegación del panel en un teléfono ya era un diálogo con el foco
atrapado. El botón que lo abre no llevaba estado: un lector de pantalla anunciaba
un botón sin más y nada cambiaba al pulsarlo. Ahora lleva
`aria-haspopup="dialog"` y `aria-expanded`, y mientras el cajón está abierto
apunta a él con `aria-controls`.

Pruebas: `__tests__/admin-menu-trigger-a11y.test.tsx` (3 casos, los 3 fallan
sobre `master`). La prueba del selector de empresa buscaba «el botón plegado»;
ahora hay dos y elige el que abre una lista. Comprobado en navegador a 375 px:
plegado, abierto con 32 enlaces, y Escape devuelve el foco al botón.

Validación sobre `02b8ba4`: frontend 494 pruebas en 50 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 164 de 164,
sin fallos, omitidas ni reintentos, 9,3 min.

## 2026-10-02 — FE-AUTH-05: el proxy `/api` pone tope al cuerpo que acepta

Rama `fix/api-proxy-body-limit`, desde `master` `1815ac1`. Código en `4fad36b`.
Estado: **IMPLEMENTADO / MERGED** por PR #50 (`2d9cc97`). Sin backend, sin migraciones, sin cambios de
autenticación, permisos ni contratos de la API.

El proxy de Next (`frontend/app/api/[...path]/route.ts`) leía entero en memoria el
cuerpo de cada petición antes de reenviarlo, sin límite. Cualquiera, con sesión o
sin ella, podía enviar un cuerpo de cualquier tamaño a cualquier ruta bajo `/api/`
y el proceso de Next lo retenía completo. Los topes del backend se aplicaban
después.

Ahora el cuerpo se lee a trozos hasta un tope y se rechaza con 413 en cuanto lo
supera, sin llamar al backend. `Content-Length` sólo sirve para rechazar antes;
deciden los bytes leídos, así que un tamaño declarado falso o un envío a trozos no
lo evitan. El tope es 32 MiB: por encima de la subida más grande que acepta el
backend (una foto de evidencia de servicio, 25 MB, más su envoltorio). Se cambia
con `API_PROXY_MAX_BODY_BYTES`.

Alcance: en la topología de producción aprobada Caddy envía `/api/*` directo a
Django, así que este proxy no atiende al navegador allí. Sí lo atiende en
desarrollo y en cualquier despliegue que publique Next sin un proxy delante.

Pruebas: `__tests__/api-proxy-body-limit.test.ts` (7 casos; 4 fallan sobre
`master`). Comprobado además contra un servidor real: 34 MB declarados y 34 MB a
trozos responden 413; 1 MB y un inicio de sesión llegan al backend.

Validación sobre `4fad36b`: frontend 491 pruebas en 49 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 164 de 164,
sin fallos, omitidas ni reintentos, 9,0 min.

Dos pasadas anteriores de Playwright sobre el mismo commit no fueron limpias, por
el entorno de pruebas y no por el cambio. En la primera, `fiscal-invoice` no pudo
iniciar sesión: una prueba manual mía acababa de gastar el límite de inicios de
sesión. En la segunda se omitieron 9 casos de `tax-breakdown`: la base de pruebas
se había quedado sin ningún producto con 4 unidades tras varias pasadas seguidas.
Se repuso el stock y la tercera pasada fue completa.

Además, sobre `master` `1815ac1`:

- Playwright completo en local: 164 de 164.
- Barrido del panel en un teléfono: 37 rutas de `/admin` (33 fijas y 4 de
  detalle) en 320, 360, 375, 390, 414 y 768 px, con sesión de administrador.
  Ninguna desborda la página y ningún texto queda cortado fuera de un contenedor
  desplazable. El menú móvil del panel ya existe en `master` (diálogo, foco
  atrapado, Escape, foco devuelto).

## 2026-10-02 — ADMIN-INVENTORY-MOBILE-OVERFLOW

Rama `fix/admin-inventory-mobile-overflow`, desde `master` `03581ea`.
Estado: **CORREGIDO** en esta fase; sin backend, migraciones, auth, RBAC ni contratos API.

Causa: los paneles del dashboard de inventario son ítems de grid. `TableWrap` ya
encapsulaba las tablas de mínimo 640 px con `overflow-x-auto`, pero el `Panel` y
su cuerpo conservaban `min-width:auto`; por el cálculo de min-content de CSS Grid,
la tabla podía imponer su ancho al panel completo y ensanchar `/admin/inventory`
en pantallas móviles.

Corrección: `InventoryUi.Panel` y su cuerpo declaran `min-w-0`. La tabla mantiene
su ancho y se desplaza únicamente dentro de `TableWrap`; no se cambia contenido,
permisos ni comportamiento de inventario.

Cobertura: `inventory-mobile-layout.test.tsx` protege el contrato estructural y
`admin-inventory-mobile.spec.ts` mide que la página no desborde en 320, 360, 375,
390 y 414 px con sesión interna real.

## 2026-10-02 — HERO-MOBILE-CLIP y cierre del frontend V3

Rama `fix/hero-mobile-clip`, sobre `master` `c47c538`. Código en `42ef631`.
Estado: **IMPLEMENTADO / MERGED** por PR #47 (`03581ea`). Sin backend, sin
migraciones, sin cambios en el panel interno.

Qué se corrigió:

- **Hero (`ff564e9`).** Hasta 414 px el titular y el párrafo se cortaban por la
  derecha. La columna de texto no podía encogerse por debajo de su palabra más
  larga y la sección escondía lo que sobraba. Ahora la columna puede encogerse,
  el titular escala con el ancho de la pantalla hasta su tamaño de siempre, y el
  marco y la etiqueta superior ocupan menos en pantallas estrechas. No hay ningún
  valor escrito para un ancho concreto. De 640 px en adelante el hero sale
  idéntico píxel a píxel al de `master`, en tema claro y oscuro (medido en 640,
  768, 1024 y 1440 px). La losa oscura, los temas y el logotipo no cambian.
- **Titular del catálogo y «Productos relacionados» (`e082b26`).** Al barrer el
  resto de la tienda con la misma medición aparecieron dos titulares con el mismo
  defecto: el de `/product` entre 320 y 390 px y el de la ficha a 320 px. Ambos
  escalan ahora con el ancho. A 640 y 1440 px salen idénticos a `master`.

Pruebas nuevas, las dos de navegador:

- `e2e/hero-mobile-clip.spec.ts` mide cada trozo de texto del hero contra el área
  visible en 320, 360, 375, 390 y 414 px, en tema claro y oscuro; comprueba que
  ninguna palabra del titular se parte, que la letra no baja de 20 px, que la losa
  sigue oscura y que en escritorio el tamaño del titular es el de antes. Sobre
  `master` fallan 10 de sus 12 casos.
- `e2e/storefront-text-fit.spec.ts` aplica la misma medición a `/`, `/product`,
  una ficha con relacionados, `/services`, `/about`, `/contact`, `/cart` y `/auth`
  en los cinco anchos. Cada ruta se carga una sola vez y se redimensiona
  (`42ef631`): cargarla una vez por ancho agotaba el límite de peticiones del
  carrito y hacía fallar la prueba siguiente.

La prueba de desbordamiento que ya existía compara el ancho de la página con el
de la pantalla. No ve un texto cortado dentro de una sección con
`overflow-hidden`; por eso el defecto pasó. Las pruebas nuevas miden el texto.

Validación sobre `42ef631`: frontend 483 pruebas en 47 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 163 de 163,
sin fallos, omitidas ni reintentos, 10,1 min. `backend/` es idéntico al de
`master`; vale su medición de 4643 pruebas, 0 fallos, 3 omitidas.

Una pasada anterior, sobre `e082b26`, dio 194 de 195: falló «una línea del
carrito vuelve a la ficha de su producto» con un 429 del límite del carrito,
provocado por la primera versión de la prueba nueva. No era un defecto de la
tienda; se corrigió la prueba y se repitió la pasada completa.

### Qué queda del diseño V3

Se comparó `master`, el trabajo paralelo sin integrar y el manual de marca.

Ya está en `master` y no se rehízo: categorías reales en cabecera, pie y portada;
navegación móvil; pie con datos de la tienda; hero con campaña opcional; carrusel;
`/about` y `/contact`; temas; línea del carrito enlazada; separación entre tienda
y panel; movimiento reducido.

- **Perrito decorativo = IMPLEMENTADO como marca de la tienda.** Es el isotipo que
  cada empresa sube en su configuración (`logo_isotype_on_*_url`). Aparece como
  marca de agua del hero, en el bloque de promoción, en el acceso y en el menú del
  panel. Otra empresa ve el suyo. En móvil la marca de agua del hero no se
  muestra: PROPUESTA, no defecto.
- **STOREFRONT-IMAGES-LICENSE = PENDIENTE.** El trabajo paralelo trae diez
  ilustraciones (`assets/editorial/`: hero, iphone, mac, ipad y accesorios, cada
  una con y sin fondo) y cuatro fotos de producto (`assets/products/`) con su
  manifiesto. Según su propia nota, las ilustraciones salen de una propuesta de
  Figma con el fondo quitado y muestran productos Apple; las fotos son copias de
  imágenes del sitio de Apple. No hay evidencia de origen ni de licencia de
  ninguna. No se integran. Los originales no se borraron. Para integrarlas hace
  falta, por cada imagen: quién la hizo, de dónde salió y un permiso de uso
  comercial por escrito.
- **TENANT-TYPOGRAPHY = PROPUESTA.** Sin cambio.
- **STOREFRONT-PILLARS-CMS = PROPUESTA.** La portada funciona con los pilares
  compilados; no es imprescindible.
- **INTERNAL-UI-V3 = PENDIENTE.** El trabajo paralelo cambia sólo piezas
  compartidas del panel, ninguna página: el armazón (`AdminShell`), el menú
  lateral con diálogo móvil, la barra superior, los selectores de empresa y
  sucursal, la campana, los gráficos y los estilos globales `.admin-workspace`.
  Por eso alcanza a todas las rutas a la vez (`/admin`, productos, inventario,
  ventas, caja, clientes, servicio y configuración) y no se puede portar una ruta
  sin las demás. Seis de los nueve archivos chocan con `master`, que ya cambió
  esas piezas en SVC-FUNC-01 y UX-RECON-SVC-01. No hay un port pequeño y seguro;
  necesita fase propia con sus pruebas.

Deuda nueva:

- **ADMIN-INVENTORY-MOBILE-OVERFLOW.** `/admin/inventory` desborda la página entre
  284 y 378 px en pantallas de hasta 414 px. Ya ocurre en `master`. No se tocó: es
  del panel.
- **HERO-WATERMARK-MOBILE = PROPUESTA.** Mostrar el isotipo del hero también en
  móvil.

## 2026-10-01 — STOREFRONT-V3: la tienda pública converge sobre el master auditado

Rama `reconcile/storefront-v3-after-ux`, sobre `master` `0c83381`. Código en
`7f49168`. Estado: **PARCIAL** — se portó lo aprobado del trabajo paralelo «V3»;
el contenido editorial por tienda, las imágenes de producto y el rediseño del panel
quedan fuera a propósito.

`master` decide comportamiento, autenticación, multiempresa, comercio y temas. Del
trabajo paralelo se tomó, archivo por archivo, sólo presentación. El PR #38 no se
usó.

Qué cambia para quien visita una tienda:

- **Categorías reales.** La cabecera, el pie y la portada tenían cada uno una lista
  de categorías escrita a mano para el piloto. Ahora las tres leen el catálogo de
  la tienda (`useCatalogCategories`). El pie enlazaba con `?cat=`, que el catálogo
  no lee: no filtraba nada. Usa `?category=`.
- **Portada.** Productos en un carrusel (flechas, teclado, avance lento que cede
  al tocar, quieto con «reducir movimiento»). Preguntas frecuentes de la tienda.
  Los bloques de servicio sólo si la tienda publicó servicios. El código ya no
  escribe copy que nombre una marca de equipos: el titular y el texto del bloque
  «Cómo trabajamos» salen de `services_hero_title` y `services_hero_subtitle` de la
  tienda (los mismos de `/services`), con un respaldo neutro. El primer pilar pasó
  de «Productos y equipos Apple» a «Conocemos lo que vendemos y reparamos»: ese
  texto sigue compilado y **no** tiene campo en el CMS.
- **Hero.** Sigue siendo una losa oscura en los dos temas; sus pruebas no se
  tocaron. Si la tienda publica la campaña `home_hero`, aporta texto, botones e
  imagen; sin campaña, el hero es el de antes. Ninguna imagen se elige por el
  identificador de la empresa.
- **Nosotros y Contacto** (`/about`, `/contact`): sólo datos que la tienda
  publicó. Sin datos, lo dicen.
- **Carrito.** La línea enlaza a la ficha del producto y cada campo de cantidad
  dice de qué producto es.
- **Navegación móvil.** El menú declara su estado y lleva a Contacto y Nosotros.
  «Control interno» sigue dependiendo de la respuesta del servidor.

Sin cambios: checkout, pagos, desglose fiscal, pedidos, autenticación, proveedor
de tema y `backend/` (subárbol idéntico a `master`, `736690e`; vale su medición de
4643 pruebas, 0 fallos, 3 omitidas). Sin migraciones.

Panel interno: ningún archivo bajo `frontend/app/admin` cambia. Sí cambia lo que lo
envuelve: `layout.tsx` y `StorefrontChrome.tsx` ponen el contenido dentro de un
`div` con clase `internal-surface` (antes un `div` sin clase). Comprobado en
navegador contra `master`, con la misma cuenta y los mismos datos: `/admin`,
`/admin/sales/pos`, `/admin/service/orders` y `/admin/inventory` salen idénticos
píxel a píxel y sin diferencias de estilo calculado.

CSS: lo añadido a `globals.css` son clases `v3-*`, una variable en `:root`
(`--v3-ease-out`), reglas `@starting-style` y un `@keyframes`. No se añadió ningún
selector de elemento (`table`, `h1`, `input`, `button`) que alcance al panel.

El defecto «identificador repetido en las líneas del carrito» no existe en
`master`: lo corrigió la reconciliación anterior. No se tocó.

Validación sobre `7f49168`: frontend 483 pruebas en 47 suites, OK; typecheck OK;
lint 0 errores y 25 advertencias; build OK (52 páginas); Playwright 143 de 143,
sin fallos, omitidas ni reintentos, 8,6 min.

Aceptación visual del piloto (2026-10-02) sobre `743aa5e`: siete rutas (`/`,
`/product`, una ficha, `/cart`, `/services`, `/about`, `/contact`) en 1440 y 390 px,
temas claro y oscuro. Sin desbordamiento, logotipo correcto por contraste, hero
oscuro en ambos temas, categorías reales, carrusel, navegación móvil y movimiento
reducido correctos.

Defecto encontrado, **anterior a esta rama** (idéntico en `master`): en móvil, hasta
414 px, el titular y el párrafo del hero se cortan por la derecha. La columna de
texto mide 367 px fijos y la sección oculta lo que sobra, así que la prueba de
desbordamiento no lo detecta. Queda como HERO-MOBILE-CLIP, sin corregir aquí
(corregido después en `ff564e9`, rama `fix/hero-mobile-clip`).

Queda fuera, registrado:

- STOREFRONT-PILLARS-CMS = PROPUESTA. Los cuatro pilares de la portada están
  compilados; para que una tienda los redacte hace falta un campo propio.

- STOREFRONT-EDITORIAL-CMS = PENDIENTE. Ilustraciones por categoría y material
  editorial deben ser contenido subido por la tienda. Hoy sólo existe la imagen
  de campaña.
- STOREFRONT-FEATURED-CATEGORIES = PROPUESTA. La portada muestra las primeras seis
  categorías en el orden del servidor; no hay forma de destacar u ordenar.
- TENANT-TYPOGRAPHY = PROPUESTA. El manual del piloto pide Montserrat; la
  plataforma usa Inter y Unbounded para todas las tiendas.
- INTERNAL-UI-V3 = PENDIENTE. Menú móvil del panel, gráficos y estilos del
  trabajo paralelo.
- Imágenes de producto con licencia: el comando `populate_storefront_images`, el
  manifiesto y los recortes del trabajo paralelo no se portaron.
- Hero configurable por tienda (variante clara u oscura): PENDIENTE.

La deuda de SVC-FUNC-01 no cambia.

## 2026-10-01 — UX-RECON-SVC-01: la interfaz de #43 sobre el master con servicio y caja

Rama `reconcile/uxui-after-svc`, sobre `master` `d98d70c` (que ya incluye SVC-FUNC-01
por el PR #44). Merge de reconciliación `ee3a8d3`, con padres `d98d70c` y `9c1486b`
(la cabeza del PR #43). El PR #43 no se modifica: se reconcilió contra un `master`
anterior a la navegación del servicio, a las autoridades de asignación y cobro y a
la recepción desde la caja.

Regla aplicada: `master` decide comportamiento, seguridad y flujo; #43 decide la
presentación donde es compatible.

- `/admin/service` sigue siendo una redirección a `/admin/service/orders`. #43 traía
  ahí la consola antigua de una sola pantalla; no vuelve.
- Las seis colas (`intake`, `orders`, `diagnostics`, `repairs`, `quality`, `delivery`)
  conservan su ruta y su entrada propia en la barra lateral. La presentación que #43
  dio a aquella consola (cabecera, barra de filtros, tabla, estilos compartidos y
  búsqueda con pausa) se aplicó a `ServiceQueue`, que es lo que dibujan las seis.
- La caja conserva «Productos / Servicio técnico» y la recepción de servicio con
  técnico obligatorio, con la cabecera y los estilos de #43. El flujo de productos
  no cambia.
- El detalle de la orden conserva `mayAssignTechnician`, `mayCollectPayment`,
  «Quitar» sólo con `service.orders.manage` y «Reversar» sólo con
  `service.payments.manage`; sólo cambia la cabecera.
- Las seis pantallas de F2 y `branch-authority.ts`, `internal-modules.ts`,
  `InternalControlGuard.tsx`, `auth.ts` y `service-console.ts` quedan como en `master`
  en lo que deciden. Ningún archivo de `master` se elimina.

Sin backend ni migraciones: el subárbol `backend/` es idéntico al de `master`
(`736690e`), así que vale su medición: 4643 pruebas, 0 fallos, 3 omitidas.

Validación sobre el árbol del merge (`99dbca6`): frontend 437 pruebas en 43 suites,
OK; typecheck OK; lint 0 errores y 26 advertencias; build OK (50 páginas);
Playwright 121 de 121, sin fallos, omitidas ni reintentos, 7,9 min.

Sigue sin adoptarse lo que ya quedó fuera en la primera reconciliación (portada,
cabecera, pie, servicios, inicio de sesión de la tienda). La deuda de SVC-FUNC-01
se mantiene: POS-CUSTOM-PRODUCT (propuesta), FISCAL-SERVICE y SVC-QUOTE-INSHOP
(pendientes), MIG-ADMIN-LIVE, SVC-POS-DRAFT y SVC-ELIGIBLE-COST.

## 2026-10-01 — SVC-FUNC-01: servicio técnico operativo e integrado con la caja

Rama `feature/service-pos-functional-integration`, sobre `master` `ef9890f`. Código
en `9b59a31`.

Qué cambia para quien usa el sistema:

- **Navegación del servicio técnico (SVC-NAV-01, `937cf82`).** Recepción, Órdenes,
  Diagnóstico, Reparación, Control de calidad y Entrega tienen cada una su ruta
  (`/admin/service/intake`, `orders`, `diagnostics`, `repairs`, `quality`,
  `delivery`) y su cola de trabajo. Antes las seis abrían la misma pantalla y la
  barra lateral las marcaba todas a la vez. `/admin/service` redirige a Órdenes.
  Una cola agrupa estados reales del servidor y sólo filtra.
- **Asignar técnico (SVC-ASSIGN-01, `1928b05`).** Nueva capacidad
  `service.orders.assign`. Asigna quien tiene `assign` o `service.orders.manage`.
  El rol estándar Ventas recibe `assign`, y no `manage`. Sólo se puede asignar a
  una persona activa de la empresa, que puede ver órdenes de servicio y alcanza
  la sucursal de la orden; cualquier otro identificador responde «no encontrado».
  Con `assign` se asigna y se reasigna; dejar una orden sin técnico exige
  `service.orders.manage` (SVC-ASSIGN-UNASSIGN, `4796db0`): con sólo `assign` el
  servidor responde 403 y no cambia nada.
  La regla de quién puede nombrar a un técnico es una sola (SVC-ASSIGN-VIEW-01,
  `9b59a31`): `service.orders.manage`, o `service.orders.assign` junto con
  `service.orders.view`. Vale igual para asignar una orden existente, para pedir
  los candidatos de una sucursal y para recibir un equipo indicando el técnico.
  Recibir un equipo sin técnico exige lo mismo que antes.
- **Cobrar el servicio (SVC-PAY-01, `d62fa30`).** Nueva capacidad
  `service.payments.collect`. Registra un pago quien tiene `collect` o
  `service.payments.manage`; reversar sigue exigiendo `manage`. Los roles estándar
  Servicio Técnico y Supervisor Técnico reciben `collect`. Sigue haciendo falta
  una cotización aprobada para cobrar.
- **Servicio técnico desde la caja (POS-SVC-01, `6caa88c`).** `/admin/sales/pos`
  tiene un conmutador «Productos / Servicio técnico». En servicio se recibe un
  equipo eligiendo cliente, equipo, sucursal, falla y técnico por nombre
  (obligatorio). Una sola petición crea la orden y la asigna; se muestra el número
  y «Abrir orden», y el técnico la ve en «Mis reparaciones».

Lo que este flujo **no** hace: no crea pedido, línea de pedido, movimiento de
stock, comprobante ni comisión, y no cobra nada. Una orden de servicio no es una
venta. El importe de un servicio es una línea de la cotización de la reparación
(tipo «Servicio», con descripción, cantidad y precio, sin producto).

Clasificación funcional, con prueba:

| Función | Estado | Prueba |
|---|---|---|
| Servicio desde la caja | IMPLEMENTADO | `SvcIntakeWithAssignmentTest`, `pos-service-intake.test.tsx`, E2E `service-pos` |
| Línea de servicio personalizada | IMPLEMENTADO (ya existía) | `SvcCustomServiceLineTest` |
| Cobro por el técnico | IMPLEMENTADO | `SvcPaymentCollectTest`, E2E `service-pos` |
| Producto personalizado en la caja (POS-CUSTOM-PRODUCT) | PROPUESTA | — |
| Comprobante fiscal de un pago de servicio (FISCAL-SERVICE) | PENDIENTE | — |
| Aprobar la cotización en tienda (SVC-QUOTE-INSHOP) | PENDIENTE | — |

Migraciones: `0094_service_orders_assign` y `0095_service_payments_collect`. Sólo
amplían roles estándar que la empresa no modificó, comparando contra conjuntos
congelados. No cambian el esquema y no se revierten.

Cambios de comportamiento a tener presentes:

- Una membresía con el rol antiguo `technician` que nunca pasó a roles de empresa
  ya no es asignable: no puede ver órdenes de servicio, así que la orden sería suya
  e invisible para ella. La migración 0057 ya trasladó a esas personas al rol
  estándar.
- La lista de candidatos de una orden se limita a quienes alcanzan su sucursal.
- Con sólo `service.orders.assign` hace falta además `service.orders.view` para
  asignar, ver candidatos o recibir un equipo con técnico. Ningún rol estándar
  tiene `assign` sin `view`; un rol creado por la empresa sí puede tenerlo.

Defecto corregido de paso: el `@transaction.atomic` de `assign_technician` había
quedado sobre `_notify` desde `108a904`. `assign_technician` bloquea la fila de la
orden y, fuera de una transacción, PostgreSQL lo rechaza. Lo cubre
`SvcAssignOutsideATransactionTest`.

Validación sobre `9b59a31`: backend PostgreSQL 4643 pruebas (4640 OK, 3 omitidas,
0 fallos), 1600,8 s; `check` sin problemas; `makemigrations --check` sin cambios.
Playwright 121 de 121, sin fallos, omitidas ni reintentos, 9,0 min. El frontend no cambió desde `4796db0` (árbol `frontend/`
idéntico, `7ea6870`), donde se midió: 428 pruebas en 40 suites, OK; typecheck OK;
lint 0 errores y 33 advertencias (las del baseline); build OK (50 páginas). Los
commits de código anteriores se comprobaron además por separado (pruebas del
área, typecheck y migraciones).

Deuda y límites conocidos: al volver de «Servicio técnico» a «Productos» se pierde
una recepción a medio llenar (la cesta sí se conserva); si el contexto de la caja
no carga, tampoco se llega al modo servicio; una orden recién recibida aparece en
Órdenes › «Mis reparaciones», y en la cola Reparación sólo cuando su cotización
está aprobada; un
superusuario de plataforma con membresía de personal figura como candidato. Detalle:
[docs/AUDIT_MEMORY.md](docs/AUDIT_MEMORY.md).
## 2026-10-01 — Integración en master y reconciliación UX/UI (#39)

ERP y las fases F1/F2 de la auditoría están en `master` desde el PR #42 (merge
`ef9890f`): una sola transición, con el árbol exactamente igual al que pasó todas las
compuertas.

La rama de UX/UI (#39) se diseñó sobre el `master` anterior y chocaba en 75 archivos. Su
reconciliación vive en `reconcile/uxui-after-f2` (merge `1fea6b9`), todavía sin
integrar. Criterio: `master` decide el comportamiento y #39 la presentación cuando es
compatible. **IMPLEMENTADO** en esa rama: el lenguaje visual de #39 en el control
interno (cabeceras de página, botones y campos compartidos, navegación lateral con
foco atrapado en móvil), las páginas de error, carga y no encontrado, y la presentación
de carrito, catálogo, detalle de producto, pedidos y recuperación de contraseña. Las
reglas de F2 no cambian: qué puede hacer cada persona y en qué sucursales se decide
igual que antes. **PARCIAL**: el rediseño de #39 para la portada, la cabecera y el pie
de la tienda, la página de servicios y la pantalla de inicio de sesión no se adoptó,
porque `master` ya los había rehecho con contenido editable, tema claro/oscuro y
logotipo por empresa, que #39 no conoce. Los colores de estado de #39, pensados sólo
para tema oscuro, se expresan con los tokens del tema.

Validación sobre `1fea6b9`: frontend 411 pruebas en 40 suites, OK; typecheck OK; lint 0
errores y 26 advertencias; build de producción OK (44 páginas); Playwright 118 de 118.
Sin archivos de backend ni migraciones en el cambio, por lo que la corrida completa de
backend vigente es la de `c191a84` (4566 OK).

## 2026-09-30 — F2 completada: delegación y alcance por sucursal

La fase F2 de la auditoría queda cerrada sobre `c191a84`. Qué puede hacer una persona
(capacidades) y dónde puede hacerlo (alcance por sucursal) se exigen juntos, en el
servidor y reflejados en la interfaz: nadie concede, retira ni modifica lo que no
alcanza; abrir saldo exige autoridad de inventario; pertenecer a una empresa no
basta para leerla; las modificaciones de nivel empresa exigen alcance sobre toda la
empresa; y ningún identificador de sucursal sirve para sondear si existe.

Últimos dos cierres. E2E-02: la prueba de personal desactivaba una cuenta demo
compartida y la dejaba sin capacidades para la corrida siguiente; ahora usa un
trabajador propio (`seed_demo_users --e2e-fixtures`, `9c3445f`). E2E-01: la prueba
fiscal esperaba «Emitir factura»; el panel dice «Preparar factura» porque ese paso
numera y firma sin hablar con SUNAT, y el envío es otro botón. Era la prueba la que
estaba desfasada, y al corregirla volvieron a ejecutarse cuatro pruebas que no
corrían (`c191a84`).

Validación final: backend PostgreSQL 4569 pruebas (4566 OK, 3 omitidas, 0
fallos), 1544,8 s; `check` sin problemas; 0 migraciones nuevas en toda la fase.
Frontend 402 pruebas en 37 suites, OK; typecheck OK; lint 0 errores y 33
advertencias (las mismas del baseline); build de producción OK (44 páginas).
Playwright 118 de 118, sin omitidas ni reintentos. Nada se ha empujado al remoto.

Deuda que sigue abierta: `BranchAccessPanel.tsx` sin uso; el botón «Añadir
trabajador» no comprueba capacidad (RBAC-F4); el admin de Django permite editar
`Product.inventory` sin Kardex; `C15InitialRaceTest` falla aislado (TEST-ENV-01);
`storefront_content_views` sin auditar bajo WRITE-SCOPE-01; una persona con
sucursales seleccionadas no puede reactivar una sucursal propia inactiva. Detalle:
[docs/AUDIT_MEMORY.md](docs/AUDIT_MEMORY.md).

## 2026-09-30 — F2 · DRIFT-01 y DRIFT-07: la interfaz refleja el contrato

Asignar técnico desde la web vuelve a funcionar: la consola leía `technicians` y el
servidor responde `candidates`, así que el selector salía siempre vacío. El tipo
TypeScript describe ahora la respuesta real (`a4be03b`).

La interfaz de administración tiene en cuenta dónde puede actuar cada persona, no
sólo qué puede hacer. A quien tiene sucursales seleccionadas ya no se le ofrece
«Todas», sucursales que no alcanza, crear sucursales, elegir la sucursal de
despacho, guardar los ajustes de la empresa, editar la serie de empresa ni cambiar
el alcance de la numeración; tampoco archivar promociones que funcionan fuera de sus
sucursales, y un combo nuevo se aplica sólo en las suyas. Sigue viendo la plantilla
completa, los ajustes y las series, y edita su sucursal y la serie de su sucursal.
El alcance sale del contexto que envía el servidor; el backend sigue rechazando todo
lo anterior (`6958ec0`, `f6dc9ca`).

Validación: frontend 400 pruebas en 37 suites, OK; typecheck OK; lint 0 errores y 33
advertencias (sin cambio); build de producción OK (44 páginas). Backend sin cambios:
regresiones de contrato (73 pruebas) OK; la corrida completa vigente es la de
`c076120` (4560 OK). E2E pendiente (E2E-02, E2E-01).

## 2026-09-30 — F2 · WRITE-SCOPE-01: el alcance por sucursal limita también lo que se modifica

`company.manage` dice qué se puede cambiar; el alcance por sucursales dice dónde. Una
persona limitada a sucursales seleccionadas podía, con esa capacidad, crear
sucursales, editar o desactivar una que no alcanza, elegir la sucursal de despacho de
la tienda online, editar la serie de empresa, cambiar el alcance de la numeración y
modificar los ajustes de la empresa (identidad, marca, moneda). Ahora esas
operaciones de nivel empresa exigen, además de la capacidad, alcance sobre toda la
empresa (plataforma, modo «todas» o puente legacy: `tenancy.has_company_wide_scope`).
Editar una sucursal propia y la serie de una sucursal propia siguen permitidos; las
lecturas no cambian. Una sucursal inexistente o ajena sigue respondiendo 404; una de
la propia empresa fuera de alcance, 403 (ya figura en su plantilla). Commits
`fa85d41` (sucursales y despacho) y `c076120` (numeración y ajustes).

Validación: backend PostgreSQL 4563 pruebas (4560 OK, 3 omitidas, 0 fallos),
1519,8 s; `check` sin problemas; 0 migraciones por generar. Frontend sin cambios.

## 2026-09-30 — F2 · RBAC-01 y RBAC-02: lecturas de empresa y sucursal por defecto

Pertenecer a una empresa ya no autoriza a leerla. La ficha de la empresa (lista y
detalle) exige `company.view` o `company.manage`; la plantilla de sucursales, además,
acepta `memberships.view/manage`, porque conceder acceso por sucursal la usa como
selector. Sin esas capacidades las listas salen vacías y los detalles responden 404,
igual que un id inexistente o de otra empresa. La plantilla sigue siendo de nivel
empresa (incluye las inactivas, que se reactivan desde ahí); el maestro de plataforma
conserva su alcance global. Se reutiliza el helper con el que M11 ya protegía áreas y
roles (`5afdb81`).

La sucursal por defecto de una membresía ya no revela si un id existe: inexistente, de
otra empresa o fuera del alcance de quien la asigna responden igual, 404 «Sucursal no
encontrada o sin acceso.», antes de escribir nada. Antes respondía 404, 400 con otro
mensaje o, para una sucursal no alcanzada, la aceptaba (`d18e983`).

Validación: backend PostgreSQL 4545 pruebas (4542 OK, 3 omitidas, 0 fallos), 1517,6 s;
`check` sin problemas; 0 migraciones por generar. Frontend sin cambios. Queda abierta,
pendiente de decisión, la autoridad de `company.manage` con alcance por sucursales
sobre la configuración de nivel empresa (alta y edición de sucursales, serie de empresa).

## 2026-09-30 — F2 · F-CAP-01: el stock inicial exige autoridad de inventario

`products.manage` es autoridad sobre el catálogo; `inventory.adjust`, sobre las
existencias. Crear un producto con `inventory > 0` abre saldo con una línea
`initial_stock` en el Kardex y ahora exige ambas, con la misma puerta que el ajuste
directo (puente legacy incluido) y antes de escribir nada: sin `inventory.adjust`
responde 403 y no quedan producto, stock, movimiento ni auditoría. Con `inventory`
omitido o 0 basta `products.manage`. La sucursal del saldo la sigue eligiendo el
servidor dentro del alcance de quien crea. Es la única ruta pública que abre saldo:
la edición de producto rechaza `inventory`, la importación de productos no crea stock
y la de stock ya exigía `inventory.adjust` y acceso a la sucursal. Los presets
actuales sólo dan `products.manage` al rol «administrador», que también tiene
`inventory.adjust`. Commit `c042fea`.

Validación: backend PostgreSQL 4528 pruebas, OK (3 omitidas), 1511,2 s; `check` sin
problemas; 0 migraciones por generar. Frontend sin cambios.

## 2026-09-30 — Auditoría F2 (eje «dónde»): delegación por sucursal

El eje «dónde» ya tiene regla de delegación, como el eje «qué» la tenía desde G3:
nadie concede, retira ni modifica por escritura una sucursal que no alcanza.
`tenancy.can_delegate_branch_scope` es la autoridad única. Quien opera toda la
empresa (plataforma, modo «todas», puente legacy) sigue concediendo cualquier cosa;
una persona limitada a sucursales seleccionadas sólo nombra un subconjunto de las
suyas, nunca «todas», y no toca a quien llega más lejos que ella. Se aplica al alta y
edición de membresías, a las invitaciones de personal (tenían el mismo hueco) y a las
promociones. Además, la edición de una membresía es ahora una sola transacción, y la
serie interna de una sucursal que la persona no alcanza responde 404 también en el
detalle, igual que ya pasaba en el listado. Cerrados: F-BRANCH-01 (`20d110c`),
F-BRANCH-02 (`cccb4d2`), F-BRANCH-03 (`70286d1`).

Validación: backend PostgreSQL 4520 pruebas, OK (3 omitidas), 1520,6 s (31 nuevas);
`check` sin problemas; 0 migraciones por generar. Frontend sin cambios. Pendiente
en F2: F-CAP-01 (requiere decisión), RBAC-01/02, DRIFT-01, DRIFT-07 (la interfaz sigue
ofreciendo «todas» a quien no puede concederlo; el backend responde 403 con un
mensaje legible), E2E-02 y E2E-01.

## 2026-09-30 — Auditoría F1 (seguridad, tenancy, autorización) cerrada

F1 completada sobre `4a9dd5c`. Único HIGH, FE-AUTH-01, corregido en ese commit: el
proxy `frontend/app/api/[...path]/route.ts` rechaza con 400 los segmentos que tras
decodificar son `.`/`..` o contienen `/` o `\`, y ya no sirve el admin de Django por el
origen público (regresión `frontend/__tests__/api-proxy-scope.test.ts`, 11 casos;
jest 368/368 en 34 suites, typecheck OK, lint 0/33). El backend no cambió. Quedan
confirmados y pendientes, entre otros: F-BRANCH-01/02/03 (el eje «dónde» no tiene
regla de delegación), F-CAP-01, F-TENANT-01, DRIFT-01, E2E-01, E2E-02, SEC-SET-02,
SEC-SET-04-A y THROTTLE-CACHE-01. IDOR-01 refutado. Índice verificado de hallazgos,
invariantes, símbolos y tests: [docs/AUDIT_MEMORY.md](docs/AUDIT_MEMORY.md).
Siguiente fase: F2, delegación y alcance por sucursal.

## 2026-09-29 — ERP-FISCAL-6 cerrado · auditoría integral abierta

ERP-FISCAL-6 queda cerrado en `erp/sales-fiscal-ui` con cuatro commits: `97043d6`
(capa comercial), `c9e64b9` (POS: orden del snapshot y caja BETA), `fabfa38` (tests de
promociones) y `9525b08` (fiscal); la rama está empujada a `origin` con ese HEAD. La
auditoría integral se abre en `audit/full-system-2026-09`, creada desde `9525b08` e
integrando `origin/master` `2dca0a3` (dos commits, sólo `docs/internal-parity-matrix.md`,
merge limpio `65aa8c1`). **Baseline oficial medido sobre `65aa8c1`**, árbol limpio:
backend PostgreSQL 14 · Python 3.14.6 · Django 5.2.17 · DRF 3.17.1 — 4489 pruebas, OK
(3 omitidas), 1477,8 s; `check` sin problemas; migraciones 105 aplicadas / 0 pendientes /
0 por generar. Frontend Node 24.16.0 · Next 16.3.4 · React 19.2.4 · TypeScript 5.9.3 —
357 pruebas en 33 suites OK, typecheck OK, lint 0 errores / 33 advertencias, build OK
(44 páginas). Playwright 118 pruebas: 113 pasan, 1 falla preexistente (E2E-01:
`fiscal-invoice.spec.ts` espera «Emitir factura» y el panel dice «Preparar factura»
desde `b3b1cfc`), 4 no ejecutadas por modo serie tras ese fallo. `npm audit`
(producción): 0 vulnerabilidades. Sin CI propio (CI-01, MEDIUM): no hay
`.github/workflows`, cero check-runs; `dynamic/dependabot/update-graph` es el grafo de
dependencias de GitHub. Este documento y `07_CHANGELOG.md` se actualizan en un commit
posterior al SHA medido, que sólo toca `.md`.

## 2026-09-29 — ERP-FISCAL-6: descuentos declarados

Una venta con descuento ya se emite como factura (01) o boleta (03) en BETA. El
descuento se declara con `cac:AllowanceCharge` donde nació: cupón y manual como
descuento global (Catálogo N.º 53 vigente, código `02`); promoción automática en
cada línea rebajada (código `00`), con la atribución por componente que el motor
comercial congela en la venta (ADR-42) y que las ventas anteriores reconstruyen en
memoria sin reescribir su historial. Los totales siguen las reglas oficiales de
validación (ADR-43): `PayableAmount` es lo cobrado, la base imponible es la del
snapshot y `AllowanceTotalAmount` se omite para no declarar la rebaja dos veces. Un
descuento que el snapshot no explica falla cerrado sin gastar correlativo.

La caja ofrece nota interna, boleta y factura con el nuevo contrato de
`receipt_options`: quien puede emitir ve cada opción con `enabled` y una causa segura
cuando no está disponible (`FISCAL_DISABLED`, `NO_SERIES_FOR_BRANCH`,
`AMBIGUOUS_SERIES`, `UNSUPPORTED_ENVIRONMENT`); quien no puede emitir no recibe
opciones fiscales. Tras cobrar, la pantalla muestra el comprobante electrónico real
(serie-correlativo, ambiente, estado del backend) en vez de una nota interna
disfrazada. `seed_demo_users --fiscal-beta` prepara F001/B001 DEMO en BETA
(DEBUG=True y `FISCAL_ENVIRONMENT=beta`, idempotente, sin tocar correlativos).
`FISCAL_ENABLED` sigue apagado por defecto; se enciende sólo en el `.env` local.

Validación: backend PostgreSQL 4489 pruebas, OK (3 omitidas), 1917,4 s; frontend 357 pruebas en 33 suites,
OK; typecheck y build de producción PASAN; lint 0 errores y 33 advertencias (las
mismas de antes). Playwright: `pos-ticket.spec.ts` PASA; `pos-receipt-options.spec.ts`
PASA (humo real con `dev_admin`: las tres opciones habilitadas para «Tienda
principal»). Migraciones nuevas: 0. Pendiente: verificación directa en
SUNAT BETA de un comprobante con descuento; producción no implementada; el PDF aún
no imprime la línea de descuentos globales (FISCAL-PDF-01).

Detalle: [ADR-42 y ADR-43](docs/adr-fiscal-c22a1.md) ·
[matriz UBL](docs/sunat-factura-ubl21-matriz.md) ·
[Catálogo 53 y reglas](docs/sunat-cpe-requisitos.md).

## 2026-09-28 — Estabilización funcional

La estabilización de POS y recepción técnica está implementada en el árbol de
trabajo. El alcance fiscal continúa limitado a BETA. La entrega de recepción usa
la capacidad existente y la migración selectiva 0093; se preservan permisos
personalizados, empresas, sucursales, historial y auditoría.

Validación final: backend PostgreSQL 4412 pruebas, OK (3 omitidas), 1448,6 s;
frontend 350 pruebas en 33 suites, OK. Lint: 0 errores y 33 advertencias.
**Typecheck y build de producción PASAN**: los dos badges de inventario que se
exportaban desde `page.tsx` viven ahora en el módulo compartido
`app/admin/components/InventoryUi.tsx`, de donde esas páginas ya importaban el
resto de sus primitivas. **Playwright: 17 de 17** en POS y acceso interno.
SQLite local actualizado hasta 0093 con respaldo; sin migraciones pendientes.

Resultados, límites y hallazgos:
[Auditoría de estabilización](docs/estabilizacion-funcional-2026-09-28.md).

Historial técnico completo:
[Estado y auditoría técnica](docs/estado-actual-y-auditoria-tecnica.md).

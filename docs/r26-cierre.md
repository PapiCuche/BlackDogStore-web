# R26 — Informe de cierre y plan de activación del personal

Fecha: 2026-12-28. Producción: prod-02. Todo lo de este informe se comprobó **en sólo lectura**: no se concedió
ningún permiso, no se cambió ningún mecanismo y no se desplegó nada después de R26.

## 1. Estado verificado en producción (17:25–17:28 Lima)

| Control | Resultado | Evidencia |
|---|---|---|
| SHA activo | `4ffeab5a679877633d0ab7a7cdbd0306b7b6bac2`, árbol limpio | `git rev-parse HEAD` en `/srv/blackdogstore` |
| Imágenes | backend `c379076505ce`, frontend `62d771897031` (`rc-4ffeab5` = `latest` = `release-4ffeab5`) | `docker inspect` |
| Esquema | `0218_pos_custom_lines`, nada pendiente | R26POST `schema … plan empty=yes` |
| Salud | backend y frontend `healthy`; tienda local y pública 200; `/api/admin/pos/context/` 401 sin sesión | `docker ps`, `curl` por Caddy |
| SUNAT | producción viva (consola production/1/0), `fiscal_preflight --target production` = GO | R26POST `FISCAL_OK yes` |
| Correlativos | siguiente F001-64, B001-194, FC01/FD01/BC01/BD01 en 1; 0 comprobantes nuevos durante el despliegue | R26POST `fiscal series` |
| Comprobantes pendientes | F001-60, 61, 62 y 63 **aceptadas**; B001-193 `signed`, informada en el resumen RC-20261205-1 **aceptado** (las boletas se aceptan por resumen); 0 envíos inciertos; 0 copias atrasadas | consulta de sólo lectura, `fiscal_submission_unknown --mark` (simulación) |
| Inventario | Kardex 95 líneas, 31 estantes, 0 rupturas, 0 diferencias | R26POST `KARDEX` |
| Imágenes | 222 legibles con la lista estricta (#551), 0 fallidas | R26POST `IMAGES mode=strict ok=222` |
| Créditos de imágenes | API `200 application/json`, 0 créditos; página `200` | R26POST |
| Tareas programadas | crontab md5 `b054928e7ea7` (igual que antes del despliegue); últimas pasadas `rc=0` (copias fiscales, conciliación de pagos, notificaciones, salud, finanzas) | `crontab -l`, `backups/*.log` |
| Permiso nuevo | `sales.pos.custom_lines`: 0 roles; 0 líneas personalizadas; 0 productos de sistema | R26POST, `check_custom_line_rollback` salida 0 |
| Errores | 1 traza desde el cambio (ver §2); frontend sin errores | `docker logs` |

### 2. Errores del kit frente a defectos de la aplicación

| Hallazgo | Origen | Defecto de la aplicación |
|---|---|---|
| `D_DONE fails=1`: «credits api 200 (text/html)» | **Kit.** `credits_probe` usaba `$R26_CREDITS_API`, que no existe; pidió la portada. Corregido a `R25_CREDITS_*` (MANIFEST `1e243ab5f408`) | No. La API responde JSON |
| `R26POST_DONE fails=1`: «1 traceback» | **Operador.** Una consulta manual de diagnóstico a `127.0.0.1:8000` dentro del contenedor dio `DisallowedHost` (16:01:07) | No. Ningún usuario recibió un error. La traza seguirá contando en R26POST mientras el registro la conserve |
| Ensayo: «lock timeout», «unapply … RuntimeError» | **Pruebas previstas** (intento bloqueado a propósito; guardas de reversa) | No |

No se encontró ningún defecto de la aplicación.

## 3. Permiso `sales.pos.custom_lines`

- **Definición:** permiso de concesión explícita (`EXPLICIT_GRANT_CODES`). No está en el preset Administrador
  (`DEFAULT_ADMIN_CAPABILITY_CODES`), ni en Ventas, ni en la matriz heredada.
- **Alcance:** por empresa. Los roles (`CompanyRole`) son de una empresa, y la caja comprueba el permiso con
  `has_capability(usuario, empresa, …)`. **No hay alcance por sucursal para el permiso.** La sucursal donde se vende
  la limita el acceso a sucursales de la membresía (hoy las dos membresías activas ven las dos sucursales).
- **Quién puede concederlo:** sólo quien ya lo tiene (regla anti-escalada `can_delegate_capabilities`). Hoy ningún
  rol lo tiene, así que **sólo el usuario Master** puede concederlo.
- **Cómo se resuelve:** es la unión de los roles activos de la membresía. Un rol nuevo con sólo este permiso se suma
  al rol que la persona ya tiene. Retirar el último rol deja a la persona sin permisos: nunca se vuelve a la matriz
  heredada.
- **Restricciones al vender:** máximo 20 líneas por venta, descripción de 3 a 250 caracteres, cantidad entera, precio
  con IGV y dos decimales, sólo gravado, sin stock. Rechaza nombres, códigos de barras, IMEI y series del catálogo.
  Un equipo exige el motivo. La app móvil v1 lo rechaza.
- **Auditoría:** se registran la creación y edición de roles (`company_role_created`/`updated`) y la asignación,
  cambio y retiro de roles (`role_assignment_created`/`updated`/`disabled`). Cada venta registra
  `pos_custom_lines_sold` (empresa, sucursal, actor, tipos, sin el texto escrito).
- **Estado en producción:** 6 roles; 2 membresías activas (una con «Venta + Servicio tecnico + inventario», otra con
  «Administrador») y 1 inactiva; ninguna con el permiso.

### Forma segura de asignarlo y retirarlo

- **Asignar:** el Master crea un rol aparte, «Caja · artículo rápido», que tenga sólo `sales.pos.custom_lines`, y lo
  asigna a la persona del piloto. No hay que tocar su rol actual.
- **Retirar:** el Master desactiva esa asignación (`role_assignment_disabled`) o el rol. Es inmediato y queda
  auditado.
- **Efecto sobre la vuelta atrás:** mientras exista un rol con el permiso (activo o no),
  `check_custom_line_rollback` sale 2 y la vuelta atrás de código se niega. Para volver a R24 hay que **quitar el
  permiso del rol** (no basta desactivarlo) y firmar o anular los comprobantes de ventas personalizadas.

## 4. Plan de activación gradual

| Fase | Qué | Quién | Salida |
|---|---|---|---|
| 0 | Leer el manual (capítulo «Artículo rápido — Disponible desde R26»). Decidir D-CUS-1 | Propietario | GO de piloto |
| 1 · piloto (7 días) | Rol «Caja · artículo rápido» para **una** persona de caja | Master, con GO «GO permiso venta personalizada piloto» | Ventas de prueba reales del día a día, nunca comprobantes inventados |
| Seguimiento diario | Revisar `pos_custom_lines_sold`, que cada comprobante quede firmado y aceptado (sobre todo facturas, por el caso F001-62), entregas pendientes y Kardex sin movimientos de productos de sistema | Coordinador, en sólo lectura | Informe corto diario |
| 2 | Ampliar a la otra membresía activa, o añadir el permiso al rol Administrador (entonces el administrador podrá concederlo a otros) | Propietario decide | GO aparte |
| Retirada | Desactivar la asignación. Si hiciera falta volver atrás de código: quitar el permiso del rol, firmar o anular, y `check_custom_line_rollback` = 0 | Master | — |

**Criterio para pasar a la fase 2:** 0 comprobantes sin firmar con más de 24 h, 0 rechazos de SUNAT, 0 movimientos de
stock de productos de sistema y ninguna línea que debió venderse desde el catálogo.

## 5. Vuelta atrás: `R26_GATE_SQL_FALLBACK`

**Cómo funciona:** `rollback_r26_code.sh` ejecuta la puerta con el comando `check_custom_line_rollback`, primero en el
backend R26 en marcha o, si no está, en un contenedor desechable de la imagen R26 con sesión de sólo lectura. A su
lado calcula el gemelo SQL. El gemelo SQL **sólo decide** si se cumplen las tres condiciones:
- el comando no pudo responder (estado `unreadable`, no `blocked`);
- es la vuelta atrás automática del lanzador tras un cambio fallido (`R26_GATE_SQL_FALLBACK=1`, que sólo pone
  `go_r26_driver.sh`);
- el SQL da 0/0.

Si el comando responde «bloqueado», el SQL nunca lo anula.

**Equivalencia (comparada línea a línea):**

| Regla | Comando | SQL | ¿Igual? |
|---|---|---|---|
| Comprobantes sin firmar de ventas personalizadas | `FiscalDocument(order ∈ pedidos con línea ≠ catalog, signed_xml='')` | `store_fiscaldocument where signed_xml='' and order_id in (…line_kind <> 'catalog')` | Sí. Las notas de crédito llevan el mismo `order` (FK no nula), así que entran en las dos |
| Roles con el permiso | `CAPABILITY in role.capabilities`, roles activos e inactivos | `capabilities::text like '%"sales.pos.custom_lines"%'` | Sí, y el SQL es algo más estricto (en `LIKE`, `_` es comodín: puede contar de más, nunca de menos) |
| Sesión | sólo lectura | sólo lectura | Sí |

**Conclusión:** el gemelo es equivalente y, en el peor caso, más conservador. **Recomendación: mantenerlo** sólo para
la vuelta atrás automática. Es lo que evita dejar la tienda caída si la imagen R26 se rompiera durante el cambio. No
se cambió nada.

**Hueco compartido por las dos (P3, no del gemelo):** si un comprobante de una venta personalizada fuera
**rechazado** por SUNAT, tiene `signed_xml` y no cuenta como «sin firmar». Bajo R24, reemitirlo crearía uno nuevo con
el nombre genérico del producto de sistema. Propuesta para una release futura: que la puerta también se niegue
cuando un pedido con líneas personalizadas tiene como último comprobante uno rechazado. Mientras tanto, antes de
cualquier vuelta atrás, revisar a mano que no haya rechazos de ventas personalizadas.

## 6. Riesgos residuales

1. **Acceso SSH por IP:** si la IP pública del Mac cambia, el puerto 22 se cierra (pasó el 2026-12-25 y el
   2026-12-28). Retirar de la regla de Lightsail las IP que ya no se usan. Ver §7.D.
2. **Firma diferida de facturas** (D-CUS-9): la caja numera y no firma. Con ventas personalizadas, una factura sin
   firmar además bloquea la vuelta atrás de código.
3. **Hueco P3 de la puerta** con comprobantes rechazados (§5).
4. **Sondas autenticadas de caja:** en producción no hay credenciales del kit. Se cubrieron en el ensayo y en las
   pruebas locales; producción sólo se comprueba en sólo lectura.
5. **R26POST** seguirá mostrando `fails=1` por la traza del diagnóstico mientras el registro la conserve. No es un
   defecto.

## 7. Próximas fases (análisis; nada implementado)

### A. Ficha completa de equipos con IMEI y SN

Hoy un equipo vendido como artículo rápido no entra al inventario: su IMEI o serie sólo puede ir en el texto libre, y
la caja rechaza los que ya están registrados. Hay dos caminos:
- **A1. Equipo de la tienda: «registrar y vender».** Desde la caja se abre la recepción de un equipo (modelo, IMEI o
  SN validados, costo, procedencia) y se vende desde el catálogo. Así tiene Kardex, garantía y la entrega por IMEI que
  ya existen. Reutiliza los flujos de recepción. Pide decisiones sobre costo, proveedor y quién puede recibir.
- **A2. Equipo ajeno (consignación).** Columnas estructuradas en la línea (IMEI o SN validado, unicidad contra el
  inventario, impresos en el comprobante y la garantía). Necesita migración y una decisión sobre la garantía de lo que
  no es de la tienda.

Recomendación: A1 primero, porque cubre el caso común con piezas que ya existen. A2 sólo si la consignación es
frecuente.

### B. Decisiones D-CUS-1 a D-CUS-11

| Código | Tema | Recomendación |
|---|---|---|
| D-CUS-1 | ¿Preset? | Mantener concesión explícita durante el piloto |
| D-CUS-2 | Exonerado o inafecto | Fase fiscal aparte, con asesoría tributaria |
| D-CUS-3 | Descuento por línea | Mantener el descuento por venta |
| D-CUS-4 | Unidades y decimales | Esperar demanda real (hora o metro) |
| D-CUS-5 | Cupones | Mantener |
| D-CUS-6 | Adelantos | Fase propia (tratamiento tributario del anticipo) |
| D-CUS-7 | Devoluciones | Siguiente prioridad funcional si el piloto vende productos |
| D-CUS-8 | Cotizaciones | Después del piloto |
| D-CUS-9 | Firmar al cobrar | **Prioridad alta**: reduce el riesgo F001-62 y libera la vuelta atrás |
| D-CUS-10 | Comisiones | Mantener |
| D-CUS-11 | Guardar el tipo para informes | Pequeño (una columna); juntar con A2 si se hace |

### C. Activación del permiso

Ver §4. Hace falta un GO por fase.

### D. Seguridad del acceso SSH

Hoy la clave ed25519 dedicada da acceso al usuario `deploy` (sin sudo, en el grupo docker, lo que en la práctica
equivale a root). El firewall abre el 22 sólo a IP concretas. Opciones, de menor a mayor cambio:
1. **Higiene:** quitar IP viejas de la regla, confirmar `PasswordAuthentication no` y rotar la clave.
2. **Red privada (Tailscale o WireGuard):** el 22 deja de estar abierto a Internet y deja de depender de la IP del
   Mac.
3. **Cloudflare Tunnel con Access para SSH:** el dominio ya está en Cloudflare. No queda puerto abierto y el acceso
   se da por identidad.

Recomendación: 1 ya, y después 2 o 3 con un plan aparte. Cualquiera de ellas toca el firewall o la red, que son del
propietario: cada una necesita su propio GO.

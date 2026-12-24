# ADR — Venta personalizada en caja (POS-CUSTOM-01)

Estado: **IMPLEMENTADO en rama** `feat/pos-custom-lines`, sin fusionar ni desplegar (requiere la migración 0218).
Origen: orden del propietario «VENTA PERSONALIZADA» (2026-12-24).

## 1. Qué se pide

Vender en caja productos o servicios que no están en el catálogo, junto con productos del catálogo, y emitir
la boleta o la factura con el sistema fiscal que ya existe. Sin stock ficticio, sin eludir los controles de
stock, con permisos y auditoría, y con la descripción y el precio congelados en la venta.

## 2. Qué existía (auditoría de `master` `4af6b964`)

- **No hay ningún mecanismo de línea libre.** Toda línea de venta (`OrderItem`) apunta a un `Product`
  (`product` es obligatorio, `on_delete=PROTECT`). Lo mismo pasa con las cotizaciones (`SalesQuoteItem`).
- La recepción de servicio técnico desde la caja (`PosServiceIntake`) no cobra nada: no es una venta.
- `OrderItem.description_snapshot` (ORDERITEM-SNAPSHOT-01) ya congela el texto que imprimen la nota de venta,
  los correos y el PDF interno (`order_line_snapshot.line_description`).
- El generador fiscal (`fiscal_services._order_to_invoice_data`) imprime `item.product.name`, la unidad `NIU`
  fija y sólo sabe declarar operaciones **gravadas** con IGV (falla cerrado con cualquier otra afectación).
- Una restricción de base (`unique_order_line_per_product`) impide dos líneas del mismo producto en un pedido:
  la salida de stock es idempotente por `(pedido, producto)`.
- Descuentos: uno por venta (cupón, manual con `sales.discounts.apply`, o promoción automática). No hay
  descuento manual por línea.
- La caja exige el pago completo: no hay adelantos ni pagos parciales.

## 3. Decisión técnica

### 3.1 Modelo: extender `OrderItem`, no una tabla nueva

Se descartaron:

- **Tabla aparte de líneas libres.** Cada consumidor que suma las líneas de un pedido (generador fiscal, PDF,
  correos, márgenes, devoluciones, API) tendría que leer dos tablas. El que no lo hiciera mostraría un pedido
  cuyas líneas no suman su total. Es la peor opción para la integridad.
- **`OrderItem.product` nulable.** Un cambio de esquema barato, pero unas 40 rutas de código leen
  `item.product.<campo>` y fallarían con `None`, incluidas las API que consumen la app móvil y la tienda.

Elegida: **un producto de sistema por empresa y por tipo** (`Product.system_role` = `custom_good` o
`custom_service`). Es un producto oculto que nunca se vende por catálogo:

- inactivo, archivado y no publicado en la web;
- sin series ni stock;
- creado bajo demanda en la primera venta personalizada de la empresa, con un texto genérico.

Las líneas personalizadas apuntan a él. La línea lleva:

| Campo | Uso |
|---|---|
| `line_kind` | `catalog` (todas las líneas existentes, por `db_default`), `custom_good` o `custom_service` |
| `description_snapshot` | la descripción escrita, congelada (ya existía) |
| `price`, `quantity` | precio unitario con IGV escrito y cantidad entera (ya existían) |
| `unit_code` | unidad del catálogo N.º 03 de SUNAT; vacía en líneas de catálogo (siguen siendo `NIU`) |
| `custom_availability` | sólo bienes: `to_deliver` (está en tienda, falta registrar la entrega) o `on_order` (bajo pedido) |
| `custom_note` | observación interna; no va al comprobante |
| `custom_reference` | referencia de pedido o compra especial; no va al comprobante |

La restricción `unique_order_line_per_product` pasa a aplicarse sólo a `line_kind='catalog'`. Así, varias
líneas personalizadas comparten el producto de sistema sin tocar la regla de las líneas de catálogo.

### 3.2 Petición de la caja

Las líneas personalizadas viajan en un campo aparte, `custom_lines`, no dentro de `items`:

- `normalize_items` (que fusiona líneas por producto) no las toca;
- una cesta sin líneas personalizadas produce exactamente la misma huella de idempotencia que antes;
- la app móvil v1 y cualquier cliente antiguo siguen igual.

La huella incluye cada línea personalizada tal como se escribió (tipo, descripción, cantidad, precio, unidad,
disponibilidad, nota y referencia). El mismo código de venta con otra línea es otra venta y se rechaza como
conflicto.

### 3.3 Precio, impuesto y descuentos

- El precio unitario es **con IGV**, como el del catálogo. Debe ser mayor que cero, con dos decimales como
  máximo y por debajo de un tope. La cantidad es entera, entre 1 y el máximo por línea de la caja.
- El total, el desglose de IGV y el descuento salen del mismo cálculo que el resto de la cesta
  (`calculate_pos_totals`). La vista previa y la venta no pueden diferir.
- **Tratamiento tributario:** sólo «Gravado (IGV)». El generador fiscal no sabe declarar exonerado, inafecto,
  exportación ni gratuito; esta fase no lo cambia. Cualquier otro valor se rechaza.
- **Descuento:** el que ya existe por venta (cupón o descuento manual con `sales.discounts.apply` y motivo).
  No hay descuento por línea. Las promociones automáticas sólo evalúan las líneas de catálogo.

### 3.4 Stock y entrega

- Una línea personalizada **nunca** escribe movimientos de stock, nunca reserva ni asigna equipos y nunca
  repone stock al anular o devolver.
- **Un bien físico personalizado no se da por entregado automáticamente.** La venta queda con entrega
  pendiente, tanto `to_deliver` como `on_order`. La entrega se registra después con el flujo de entrega que ya
  existe, que anota quién y cuándo.
- Un servicio no cambia el estado de entrega de la venta.
- **Antielusión:** se rechaza una línea personalizada cuya descripción coincide con el nombre de un producto
  activo de la empresa, o que contiene un código de barras, IMEI o serie registrados en la empresa. El mensaje
  pide venderlo desde el catálogo. No es infalible (una errata lo esquiva), y por eso la capacidad es explícita
  y cada venta queda auditada.
- **Equipos con IMEI o serie:** no se registran en la línea personalizada. Un equipo identificable se ingresa
  primero en inventario (Recibir) y se vende desde el catálogo. Guardar un IMEI en una línea libre crearía un
  equipo que el inventario no conoce.

### 3.5 Comprobante

- El mismo generador, la misma numeración, la misma firma, el mismo envío y el mismo PDF. No hay un segundo
  generador.
- Para una línea personalizada, el XML lleva `description_snapshot` y su `unit_code`. Las líneas de catálogo
  no cambian (siguen con el nombre del producto y `NIU`), así que un comprobante sin líneas personalizadas
  produce el mismo XML que antes.
- La descripción admite como máximo 250 caracteres, el límite que ya aplica el generador. Se rechaza en caja,
  nunca se recorta en el comprobante.
- **No se firma al cobrar.** La firma automática en caja es una decisión fiscal aparte (incidente F001-62),
  pendiente del propietario, y este desarrollo no la incluye.

### 3.6 Permisos y auditoría

- Capacidad nueva `sales.pos.custom_lines` («Vender productos o servicios personalizados»). Es de concesión
  explícita: no la reciben ni el rol Ventas ni el preset Administrador. Se asigna desde Roles; el MASTER de la
  plataforma la tiene, como todas.
- Poner el precio es parte de la línea personalizada: no hay una capacidad aparte para «modificar precios».
  Los precios del catálogo siguen sin poder editarse en caja.
- Cada venta con líneas personalizadas deja una entrada `pos_custom_lines_sold` en `AdminAuditLog`, con
  empresa, sucursal, usuario, cantidad de líneas, tipos e importes. No guarda las descripciones, que podrían
  traer un IMEI o un dato del cliente.

## 4. Decisiones pendientes del propietario

| Código | Pregunta | Mientras tanto |
|---|---|---|
| D-CUS-1 | ¿La capacidad entra en el preset Administrador o en Ventas? | concesión explícita |
| D-CUS-2 | ¿Exonerado, inafecto o mixto en una misma venta? | sólo gravado; requiere una fase fiscal |
| D-CUS-3 | ¿Descuento por línea? | sólo el descuento por venta existente |
| D-CUS-4 | ¿Más unidades del catálogo N.º 03 (hora, kilo, metro) o cantidades decimales? | `NIU` para bienes, `ZZ` para servicios, cantidad entera |
| D-CUS-5 | ¿Un cupón se aplica también a las líneas personalizadas? | sí, sobre el subtotal de la venta, como hoy |
| D-CUS-6 | ¿Adelantos y pagos parciales para bienes bajo pedido? | no; la caja cobra completo. Un adelanto tiene su propio tratamiento tributario |
| D-CUS-7 | ¿Devolución post-entrega de una línea personalizada? | ver §5 |
| D-CUS-8 | ¿Líneas personalizadas en cotizaciones? | fuera de esta fase |
| D-CUS-9 | ¿Firmar el comprobante al cobrar? | decisión aparte (incidente F001-62) |

## 5. Anulación y devoluciones

- **Anular la venta** («Cancelar pedido»): funciona igual que hoy. Repone sólo lo que salió del Kardex
  (`order_cancellation._restore_stock` lee las salidas, no las líneas), así que las líneas personalizadas no
  reponen nada. El comprobante se anula o se ajusta por sus flujos fiscales de siempre.
- **Devolución post-entrega** (ORDER-RETURN-01): es del pedido completo y repone stock por línea. Para un
  servicio o un bien que nunca fue stock no hay regla, así que **se rechaza** con el motivo
  `custom_lines` («Esta venta tiene productos o servicios personalizados y su devolución todavía no está
  definida»). Decisión pendiente D-CUS-7.
- **Nota de crédito:** copia las líneas del XML original con su unidad (`ZZ` para un servicio).

## 6. Consumidores de `OrderItem` revisados

| Ruta | Qué haría una línea personalizada | Guarda |
|---|---|---|
| `inventory_services.record_sale_stock_movements` | bloquearía el estante del producto de sistema y rechazaría la venta | sólo líneas de catálogo |
| `inventory_services.shortfall_rows` / `order_ids_with_stock_shortfall` | faltante permanente, bloquearía la entrega y avisaría por correo | excluidas |
| `inventory_services.create_stock_movement` | cualquier puerta (ajuste, importación, conteo) podría dar stock al producto de sistema | rechaza todo producto de sistema |
| `inventory_services.get_best_selling_products` | el producto de sistema saldría como más vendido | sólo catálogo |
| `order_returns` | devolución imposible o reposición ficticia | bloqueada con motivo (§5) |
| `fiscal_services._order_to_invoice_data` | imprimiría «Producto personalizado» con `NIU` | descripción congelada y su unidad |
| `fiscal_note_services` | nota de crédito con `NIU` fijo | copia la unidad del original |
| `pos_payloads.sale_payload` | respuesta de caja con el nombre genérico | descripción, `line_kind`, sin producto |
| `serializers` (admin, tienda), `v1_customer_serializers`, `v1_internal_serializers` | nombre genérico y enlace a un producto inactivo | descripción, sin enlace ni foto |
| Panel de productos (`admin/products/`, detalle, archivar/desarchivar) | el producto de sistema aparecería y se podría reactivar | excluido (404); restricción de base |
| `supply_services`, `unit_identification`, cotizaciones | sólo líneas de proveedor o con serie | sin cambio: una línea personalizada no es ninguna de las dos (restricción `custom_line_is_never_stock`) |
| Nota de venta NV-, PDF interno, correos | ya leen `line_description` | sin cambio |
| Analítica de margen | agrupa las líneas bajo el nombre del producto de sistema y las cuenta como «costo pendiente» | sin cambio: es verdad (no hay costo) y el nombre lo dice |
| Comisión | sobre el total neto de la venta, incluidas las líneas personalizadas | sin cambio; política del propietario |

## 7. Migración

`0218`. Añade columnas con `db_default` (la versión anterior sigue insertando líneas mientras migra) y
cambia la condición de un índice único parcial de `store_orderitem`. El cambio del índice bloquea la tabla
mientras se reconstruye; con las filas actuales tarda milisegundos, pero se corre con `lock_timeout` y se
mide en el ensayo.

**Vuelta atrás:** el código anterior ignora las columnas nuevas. Tras una venta con líneas personalizadas, deshacer
0218 fallaría: la restricción antigua no admite dos líneas del mismo producto de sistema. Por eso, la vuelta
atrás es **sólo de código**, conservando 0218.

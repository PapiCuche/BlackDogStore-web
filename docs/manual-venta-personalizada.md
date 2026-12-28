# Artículo rápido en caja — Disponible desde R26 (28/12/2026)

Para vender en caja **cualquier artículo o servicio que todavía no está en el catálogo**: un cargador, una funda,
una mica, un cable, un repuesto, la instalación de una mica, una reparación, mano de obra u otro artículo.
Requiere el permiso «Vender productos o servicios personalizados», que asigna un administrador desde Roles.

No hace falta crear la ficha, subir fotos, crear una categoría ni publicar nada.

## Paso a paso

1. Abre **Caja**.
2. Busca el artículo en «Buscar producto».
3. Si no está, aparece **«… no está en el catálogo»**. Pulsa **«+ Agregar artículo rápido»**: el formulario se abre
   con lo que escribiste. También puedes pulsar «+ Agregar artículo rápido» en el carrito.
4. Elige el **tipo**: Accesorio, Equipo, Repuesto, Servicio u Otro.
5. Revisa la **descripción**. Va impresa tal cual en la boleta o factura (máximo 250 caracteres).
6. Escribe la **cantidad** (número entero) y el **precio unitario con IGV**.
7. Para un producto, elige la **entrega**:
   - **En tienda · entrega por registrar**: lo tienes, pero la entrega se registra después en el pedido.
   - **Bajo pedido**: todavía no lo tienes.
8. Pulsa **«Agregar a la venta»**. Puedes agregar varios, editarlos o quitarlos, y mezclarlos con productos del
   catálogo.
9. Elige el cliente, el comprobante (boleta o factura) y cobra como siempre.

## Reglas

- **¿Está en el catálogo?** Véndelo desde el catálogo. La caja rechaza un artículo rápido con el nombre o el código
  de un producto del catálogo: no sirve para cambiar su precio.
- **Equipos:** un equipo de la tienda se ingresa primero en inventario (con su IMEI o serie) y se vende desde el
  catálogo. Usa el artículo rápido sólo para un equipo que no entra al stock (por ejemplo, en consignación). En ese
  caso es **obligatorio** escribir el motivo. La caja rechaza un IMEI o una serie que ya está en el inventario.
- **Descuento:** usa el descuento de la venta (pide su permiso y su motivo).
- **Impuesto:** todo artículo rápido es gravado con IGV.

## Después de cobrar

- Si la venta tiene productos rápidos, la pantalla avisa **«Entrega pendiente»**. Cuando el cliente se lleve el
  producto, registra la entrega en **Pedidos › el pedido › estado de despacho**.
- La boleta o factura queda **numerada**. Firmarla y enviarla a SUNAT es el mismo paso de siempre en el panel del
  comprobante: tener número no significa que SUNAT la aceptó.
- Una venta con artículos rápidos **se puede anular** como cualquier otra. Su **devolución** todavía no está
  disponible: consulta a un superior.

## Guardar para futuras ventas

Si lo vas a vender seguido y tienes permiso para registrar productos, pulsa **«Guardar para futuras ventas»** en la
línea. Se abre «Registrar artículo» en otra pestaña con el nombre y el precio, y **sin publicarlo en la tienda**.
Completa la categoría y, si corresponde, el stock: esa pantalla aplica sus reglas de siempre. La venta que estás
haciendo no cambia.

## Ejemplos por tipo

- **Accesorio** (cargador, funda, mica, cable): tipo «Accesorio», descripción como debe salir en el comprobante,
  cantidad, precio con IGV y entrega («En tienda» si se lo lleva ahora).
- **Servicio** (instalación de mica, configuración, reparación, mano de obra): tipo «Servicio». No pide entrega; en
  el comprobante va con la unidad de servicio (`ZZ`).
- **Equipo no registrado** (por ejemplo, en consignación): tipo «Equipo» y el **motivo** en la observación
  (10 caracteres o más). Si el equipo es de la tienda, primero se ingresa en inventario con su IMEI o serie y se vende
  desde el catálogo.
- **Repuesto u otro:** igual que un accesorio.

## Permisos

- Hace falta el permiso «Vender productos o servicios personalizados» (`sales.pos.custom_lines`). Ningún rol lo trae
  por defecto: ni Ventas ni el Administrador inicial. Al principio sólo el usuario Master puede concederlo.
- El permiso vale para toda la empresa. La sucursal donde se vende sigue limitada por el acceso a sucursales de cada
  persona.
- «Guardar para futuras ventas» además pide el permiso de registrar productos.

## Errores habituales

| Mensaje | Qué hacer |
|---|---|
| «No tienes permiso para vender productos o servicios personalizados.» | Pide el permiso a un administrador. |
| «“…” está en el catálogo: véndelo desde el catálogo para que descuente su stock.» | Agrégalo desde «Buscar producto». |
| «La descripción lleva el código de un producto del catálogo: véndelo desde el catálogo.» | Quita el código o vende el producto del catálogo. |
| «La descripción identifica un equipo registrado en el inventario: …» | Véndelo con su IMEI o serie desde el catálogo. |
| «Un equipo que no está en el inventario lleva el motivo en la observación …» | Escribe el motivo (10 caracteres o más). |
| «Escribe una descripción de al menos 3 caracteres.» | Describe el artículo. |
| «Indica el precio unitario con IGV.» / «El precio unitario admite dos decimales.» | Precio por unidad, IGV incluido, con hasta dos decimales. |
| «La cantidad de una línea personalizada es un número entero.» | Usa unidades enteras. |
| «Indica la entrega del producto: en tienda o bajo pedido.» | Elige la entrega (un servicio no la lleva). |
| «Una venta admite 20 líneas personalizadas como máximo.» | Divide la venta. |
| «… tiene caracteres no válidos.» | Borra los símbolos copiados de otra página y escribe el texto de nuevo. |
| No aparece «+ Agregar artículo rápido» | Falta el permiso. |

## Qué no hace

- No descuenta ni crea stock, ni aparece en el inventario.
- No permite exonerado, inafecto ni gratuito.
- No está en la app móvil ni en las cotizaciones (por ahora).

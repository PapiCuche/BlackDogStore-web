# Auditoría de las 205 imágenes de acabado importadas (2026-12-17)

**Alcance.** Son las 205 imágenes que `import_finish_images` cargó en producción el 2026-12-17 a las 01:17, una por cada
combinación de modelo y color del catálogo de Black Dog Store. Las 13 imágenes de modelos que no existen en la tienda
(iPhone 3G, 3GS, 4, 4s y 5c) quedan fuera de alcance. El detalle por imagen está en
[`finish-images-audit-2026-12-17.csv`](finish-images-audit-2026-12-17.csv), con estas columnas: identificador
(`ModelFinishImage`), modelo, color, fuente, tipo de licencia, URL de prueba y su estado HTTP, autor, condiciones de uso,
fecha de revisión y resultado.

**Estado en la tienda.** Ninguna está publicada. La tienda sólo muestra una imagen de acabado cuando una persona verifica
su licencia en el panel (`finish_media.is_public`), y las 205 tienen la licencia sin verificar. Esta auditoría **no**
verificó ninguna ni atribuyó una verificación a nadie.

## Resultado

| Clasificación | Imágenes | Puede publicarse |
|---|---:|---|
| Render de demostración | 154 | No como foto. Sólo como «recurso demostrativo», si el propietario lo decide; la tienda lo indica. |
| Atribución obligatoria (CC BY 2.0/4.0, CC BY-SA 3.0/4.0) | 43 | **No por ahora.** La tienda no muestra créditos: de la procedencia, al público sólo llega `is_demo`. BY-SA exige además que la adaptación (fondo eliminado) se ofrezca bajo la misma licencia. |
| Licencia verificable, sin atribución obligatoria (CC0 1.0) | 3 | Sí, después de que una persona la verifique en el panel: ids 60 (iPhone 13 Pro Azul Sierra), 113 (iPhone 17 Pro Plata) y 183 (iPhone SE 1.ª gen. Plata). |
| Licencia verificable con comprobación manual (Unsplash License) | 5 | Después de que una persona abra la página de origen, que rechaza las consultas automáticas (HTTP 401), y verifique en el panel: ids 5, 44, 47, 161 y 185. |
| Sin evidencia suficiente | 0 | — |
| Restricciones incompatibles (NC/ND) | 0 | — |

Las 46 URL de Wikimedia Commons respondieron 200. Ninguna licencia es no comercial (NC) ni prohíbe obras derivadas
(ND).

## Advertencias

- Una licencia de la foto no da derechos de marca. Apple y los nombres de los modelos siguen siendo marcas de terceros.
- Los renders no representan el estado físico de un seminuevo y no deben presentarse como fotos oficiales.
- La biblioteca marca como «aprobadas visualmente» sólo 5 de las 218 imágenes. El propietario dijo el 2026-12-17 que
  las había revisado; esa revisión no queda registrada en el sistema como verificación de licencia.

## Para publicar las 43 con atribución

Hace falta una función nueva: mostrar en la ficha el autor, la licencia y el enlace de cada imagen que lo exige. Queda
como deuda y no forma parte de R24.

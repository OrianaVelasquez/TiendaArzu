# Productos: gestión desde el panel

Este documento explica cómo funcionan los productos desde la etapa D1. El código está en:

- `models/producto.py`: validación de los datos (límites, categorías, colores, descripción);
- `servicios/productos.py`: reglas del negocio (estados, stock, fotos, auditoría) y lecturas de la tienda;
- `routers/productos.py`: API pública y API con token (`/productos…`);
- `panel/api.py` y `panel/paginas.py`: rutas y pantallas del panel (`/admin/productos…`, `/admin/api/productos…`);
- `templates/admin/productos.html`, `templates/admin/producto.html` y `static/admin/producto.js`: la interfaz.

Las capas están separadas: las rutas revisan **quién** pide algo (sesión, token, permiso, CSRF), el modelo
revisa **qué** se manda (tipos y límites) y el servicio decide **si se puede** (estado, versión, stock, fotos)
y lo registra en Actividad. El panel y la API usan el mismo servicio, así que siguen las mismas reglas.

Desde la etapa D2 un producto puede tener **colores con su propio stock** (variantes) y hay una **paleta**
de colores para elegirlos: está todo en [`docs/sistema-colores-variantes.md`](sistema-colores-variantes.md).
Las categorías son las seis fijas del modelo (`models/producto.py`): no se crean ni se borran. Su nombre, bajada,
foto, orden y si aparecen en el menú se editan en el panel, en **Productos → Categorías**
(ver [`docs/contenido.md`](contenido.md)).

## Gestión de productos

En **Productos** del panel se ve la lista, con buscador (nombre, tipo o descripción), filtro por categoría
y tres pestañas: **En la tienda**, **Borradores** y **Archivados**. Cada fila muestra la foto principal,
el nombre, la categoría, el precio y el stock, con aviso de «Sin stock», stock bajo o «Sin fotos».

La ficha de un producto tiene:

| Campo | Reglas |
|---|---|
| Nombre | Obligatorio, hasta 80 caracteres. |
| Categoría | Obligatoria. Una de las seis actuales: aros, pulseras, collares, anillos, tobilleras, gargantillas. Se acepta en singular o plural, con o sin tildes y mayúsculas, y se guarda en plural. |
| Tipo | Opcional, hasta 40 caracteres (por ejemplo «chokers»). |
| Precio | Mayor que 0 y hasta 10.000.000, redondeado a 2 decimales. No se aceptan infinito ni `NaN`. El panel entiende «12.500», «12500,50» o «$ 12.500». |
| Descripción | Opcional, hasta 1000 caracteres. Texto simple: se conservan los saltos de línea, se quitan los caracteres de control y no se interpreta HTML. La tienda la muestra con `textContent`. |
| Colores | Hasta 12 códigos `#rgb` o `#rrggbb`; se guardan en minúscula y sin repetir. |
| Fotos | Hasta 8, elegidas de la biblioteca. La primera es la principal. |
| Stock | De 0 a 100.000 unidades. Se indica al crear; después se cambia aparte (ver más abajo). |

Un producto nuevo se puede guardar como borrador o publicar directamente.

## Estados y ciclo de vida

| Estado | Se ve en la tienda | Se puede comprar | Dónde aparece en el panel |
|---|---|---|---|
| `publicado` | Sí | Sí | En la tienda |
| `borrador` | No | No | Borradores |
| `archivado` | No | No | Archivados |

Un producto **sin el campo `estado`** (todos los anteriores a D1) cuenta como `publicado`.

```
            publicar                     archivar
 borrador ───────────► publicado ──────────────────► archivado
     ▲  ◄─────────────     │                            │  │
     │   pasar a borrador  └──────── archivar ──────────┘  │
     │                                                     │
     └──────────── restaurar (vuelve al estado previo) ◄───┘
                                                           │
                              borrar del todo (solo dueña) ▼
                                                       eliminado
```

- **Publicar**: de borrador a publicado.
- **Pasar a borrador**: de publicado a borrador. Deja de verse sin archivarlo.
- **Archivar**: desde publicado o borrador. Guarda `estado_previo` y `archivado_en`. Es lo que antes era
  «borrar»: **no se pierde nada**; el producto conserva sus datos, su stock y sus fotos.
- **Restaurar**: vuelve al estado que tenía antes de archivarse (o a borrador si no se sabe).
- **Borrar del todo**: solo la dueña, solo desde Archivados y solo si no hay pedidos `pendiente_pago` que
  lo incluyan. Es la única operación que borra el documento. Los pedidos ya hechos no se tocan: guardan
  nombre y precio del momento de la compra.

Cambiar de estado no modifica ningún otro campo.

## Integración con la biblioteca de imágenes

El producto guarda **referencias** a la biblioteca, no direcciones:

```json
"imagenes": [{"medio_id": ObjectId("…")}, {"medio_id": ObjectId("…")}]
```

- Al elegir fotos, solo se aceptan fotos **activas** de la biblioteca (las de la papelera, no).
- La tienda arma las direcciones al leer: la versión de **1280 px** de cada foto activa (el `srcset` con
  todos los tamaños queda para la etapa F). Si una foto se reemplaza en la biblioteca, el producto muestra
  la nueva sin tocarlo.
- La página de cada foto muestra en **«Dónde se usa»** los productos que la tienen, con enlace, y si es la
  foto principal o el producto está en borrador o archivado.
- **Una foto en uso no puede ir a la papelera.** Esto cubre también los productos archivados, para que
  restaurarlos no los deje sin fotos.
- Hay dos comprobaciones para cuando dos acciones ocurren a la vez:
  - después de guardar un producto, el servicio vuelve a revisar que sus fotos nuevas sigan activas; si
    alguna fue a la papelera en ese instante, deshace el cambio de fotos;
  - después de mandar una foto a la papelera, la biblioteca vuelve a revisar si alguien la usa; si
    apareció un uso, la devuelve a activa.

## Permisos por rol

| Acción | Dueña | Editora |
|---|---|---|
| Ver productos, crear, editar (precio incluido) | Sí | Sí |
| Cambiar el stock | Sí | Sí |
| Publicar, pasar a borrador, archivar, restaurar | Sí | Sí |
| Elegir fotos de la biblioteca | Sí | Sí |
| Subir fotos nuevas desde el selector | Sí | Sí (permiso `imagenes`) |
| Borrar del todo | Sí (permiso `productos_eliminar`) | No |

Cada cambio de precio queda en Actividad con el valor anterior y el nuevo.

En el panel, toda escritura exige sesión, el permiso correspondiente, el encabezado `X-CSRF-Token` y un
origen válido. En la API con token, se exige una cuenta activa de esta tienda con el permiso `productos`;
un token emitido antes del último cambio de contraseña ya no sirve (401; 403 si falta el permiso).

## Stock independiente y concurrencia

**Editar un producto nunca toca el stock.** El stock se cambia por una operación propia que compara antes de
escribir: se manda el valor que se estaba viendo (`anterior`) y el nuevo (`nuevo`). Si entretanto entró una
venta y el stock ya no es `anterior`, no se pisa: se responde 409 `stock_cambio` con el stock actual, y el
panel lo muestra para decidir de nuevo.

Las ediciones del resto de los campos usan una **versión** (`version`, que sube en cada edición). Si dos
personas editan a la vez, la segunda recibe 409 `producto_cambio` («Alguien guardó cambios en este producto
mientras lo editabas…») en vez de pisar los cambios. El panel siempre manda la versión que cargó; en la API es
opcional, pero la escritura igual se hace comparando la versión leída, así que dos guardados simultáneos
nunca se mezclan. Un producto sin `version` cuenta como versión 0.

Las ventas siguen descontando stock con una operación atómica que además exige que el producto esté visible:
no se puede reservar un borrador ni un archivado, aunque alguien tenga la página abierta.

## Auditoría

Todo queda en **Actividad**, con la cuenta, la fecha, la IP y si vino del panel (`origen: "panel"`) o de la
API (`origen: "api"`):

| Acción | Texto en Actividad | Detalle |
|---|---|---|
| `producto_creado` | Creó un producto | nombre, estado, precio, stock |
| `producto_editado` | Editó un producto | campos cambiados; `precio_antes` y `precio_despues` si cambió el precio |
| `producto_stock` | Cambió el stock de un producto | `antes` y `despues` |
| `producto_publicado` | Publicó un producto en la tienda | nombre |
| `producto_oculto` | Pasó un producto a borrador | nombre |
| `producto_archivado` | Archivó un producto | nombre |
| `producto_restaurado` | Restauró un producto archivado | nombre |
| `producto_eliminado` | Borró un producto del todo | nombre (sin enlace: el producto ya no existe) |
| `producto_colores` | Cambió los colores de un producto | cada cambio: agregado (con su stock), nombre, código, habilitado/deshabilitado, orden |
| `producto_color_quitado` | Quitó un color de un producto | color, id y código |
| `producto_stock_separado` | Separó el stock por color | stock, colores compartidos anteriores y reparto |
| `color_creado`, `color_editado`, `color_desactivado`, `color_activado` | Paleta de colores | nombre y código (antes y después al editar) |

`producto_stock` en un producto con colores lleva `colores: [{id, color, antes, despues}]` además del total.

Una edición que no cambia nada no se registra.

## Cambios en la API

API pública (sin cambios de forma, pero ahora filtrada):

| Ruta | Antes | Ahora |
|---|---|---|
| `GET /productos/` | Todos los documentos, con todos sus campos | Solo los publicados (hasta 500), solo los campos públicos: `_id`, `nombre`, `categoria`, `tipo`, `precio`, `colores`, `fotos`, `stock`, `descripcion` |
| `GET /productos/{id}` | Cualquier producto | Solo publicados; 404 si es borrador o archivado; 422 si el id es inválido |

API con token (`Authorization: Bearer …`):

| Ruta | Antes | Ahora |
|---|---|---|
| `POST /productos/` | Sin auditoría, `fotos` libres | 201 `{id}`. Las fotos van en `imagenes` (ids de la biblioteca); `fotos` se rechaza. Acepta `stock` y `estado` (`publicado` o `borrador`). |
| `PUT /productos/{id}` | Reemplazaba campos, incluido el stock | Cambia solo lo enviado. **Rechaza `stock`, `estado` y `fotos`** (422). Acepta `version` opcional para detectar conflictos. Responde `{mensaje, version}`. |
| `PATCH /productos/{id}/stock` | No existía | Cuerpo `{anterior, nuevo}`. Responde `{stock}`, o 409 `stock_cambio`. En productos con colores (D2): cuerpo `{colores: [{id, anterior, nuevo}]}`, responde `{stock, colores: {id: stock}}`; el cuerpo simple → 409 `stock_por_color`. |
| `DELETE /productos/{id}` | Borraba el documento | **Archiva** (204). El borrado definitivo solo existe en el panel. |

Desde D2, `POST /productos/` acepta `variantes: [{nombre, hex, stock, activa}]` (sin `stock` general) y
rechaza `colores` en productos nuevos; la respuesta pública suma `variantes` (solo los colores habilitados,
con su stock) y `stock` pasa a ser lo que se puede vender. Detalle en `docs/sistema-colores-variantes.md`.

En la respuesta pública, `fotos` se **calcula**: primero las de la biblioteca y después las direcciones
anteriores que sean seguras. Por eso la API la trata como de solo lectura.

## Compatibilidad con productos anteriores

No hay migración: los productos existentes funcionan sin tocarlos.

- **Sin `estado`**: cuentan como publicados.
- **Sin `tienda_id`**: se consideran de esta tienda. Al editarlos se les agrega.
- **Sin `version`**: cuentan como versión 0.
- **Categoría en singular** («collar», «anillo»): se muestran y filtran bien. Al editarlos se guarda en
  plural («collares»).
- **Fotos anteriores** (campo `fotos` con direcciones, por ejemplo de `static/fotos/`): se siguen mostrando
  después de las de la biblioteca, siempre que sean seguras (relativas que empiezan con `/` pero no con `//`,
  o `https://`, sin espacios ni barras invertidas). En el panel aparecen aparte como «Fotos anteriores» y se
  pueden quitar, pero no agregar. El importador de `static/fotos/` no se usa en esta etapa.
- **Pedidos**: guardan `producto_id` como texto y el nombre y precio del momento; nada de esto cambia.
- **Colores compartidos** (`colores` con un solo `stock`): siguen funcionando igual. Al editarlos solo se
  pueden quitar colores; para tener stock por color se usa «Separar el stock por color». No hay migración
  automática.

## Índices

Se crean al iniciar el servidor, en `ciclo_de_vida` de `main.py` con `servicios.productos.asegurar_indices()`,
sobre la base que indique `MONGODB_DB`:

| Nombre | Colección | Campos | Opciones | Para qué |
|---|---|---|---|---|
| `catalogo` | `productos` | `tienda_id` ↑, `estado` ↑, `categoria` ↑ | Compuesto; no único; no disperso | Listar el catálogo de la tienda y las pestañas del panel, filtrando por tienda, estado y categoría. |
| `por_foto` | `productos` | `imagenes.medio_id` ↑ | Multiclave (un producto con 3 fotos aporta 3 entradas); disperso (`sparse`) | Encontrar rápido qué productos usan una foto: «Dónde se usa» y el control antes de mandarla a la papelera. |
| `nombre_unico` (D2) | `colores` | `tienda_id` ↑, `clave` ↑ | **Único** | Que la paleta no tenga dos colores con el mismo nombre (sin distinguir mayúsculas, tildes ni espacios). Lo crea `servicios.colores.asegurar_indices()`. |

Cómo se comportan:

- **No modifican documentos** ni pueden fallar por los datos existentes: `catalogo` y `por_foto` no son
  únicos, y `nombre_unico` está en la colección `colores`, nueva y vacía en la base real.
- `catalogo` incluye también los productos sin `tienda_id` o sin `estado`, con esos campos como `null`.
  `por_foto` deja fuera los productos sin `imagenes`, que no hace falta buscar por foto.
- Crearlos es **idempotente**: si ya existen igual, MongoDB no hace nada. Si existiera otro índice con el
  mismo nombre y distinta definición, la creación falla, se anota en el registro («No se pudieron verificar
  los índices de los productos») y **el servidor arranca igual**; lo mismo si no hay conexión al iniciar.
- Con el tamaño actual del catálogo, construirlos es instantáneo y la ganancia de velocidad es chica; quedan
  preparados para cuando crezca. No cambian ningún resultado.
- **Base real**: la primera vez que el servidor arranque con este código apuntando a `mi_tienda` (en local
  o en Render), se van a crear ahí. Hasta ahora solo se crearon en bases de prueba descartables.
- Si hiciera falta quitarlos, se borran por nombre (`dropIndex("catalogo")`, `dropIndex("por_foto")`) sin
  tocar ningún producto; el siguiente arranque los vuelve a crear.

## Pruebas

`python -m pruebas.probar_panel_productos` (156 verificaciones; las de colores, en
`pruebas/probar_panel_variantes.py`) usa una base `arzu_pruebas_…` y una carpeta
temporal que se borran al terminar, y comprueba que `mi_tienda` y `static/fotos/` no cambien.

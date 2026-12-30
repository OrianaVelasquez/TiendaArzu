# Colores con su propio stock (etapa D2)

Desde la etapa D2 un producto puede tener **colores con stock propio** (variantes). Este documento explica
cómo se guardan, cómo se venden, qué controles hay y cómo conviven con los productos anteriores.

Código:

- `models/producto.py`: `VarianteNueva`, `VarianteEditada`, `CambioStockColores`, `SepararStock`;
  `models/color.py`: `ColorPaleta`;
- `servicios/productos.py`: reglas (crear, editar, stock por color, separar, quitar) y lo que ve la tienda;
- `servicios/pedidos.py` y `servicios/checkout.py`: reserva, devolución y resumen por color;
- `servicios/colores.py`: la paleta;
- `templates/admin/producto.html`, `static/admin/producto.js`, `static/admin/colores-editor.js`,
  `templates/admin/colores.html`, `static/admin/colores.js`: el panel;
- `static/js/detalle.js`, `piezas.js`, `carrito-estado.js`, `carrito.js`, `checkout.js`: la tienda.

## Tres formas de producto

| Forma | Cómo se reconoce | Stock |
|---|---|---|
| Sin colores | sin `variantes` y `colores` vacío | un solo `stock` |
| Colores compartidos (anterior a D2) | `colores: ["#hex", …]` y sin `variantes` | un solo `stock` para todos los colores |
| **Stock por color** | `variantes` con al menos un color | cada color tiene el suyo |

Los productos nuevos solo pueden ser «sin colores» o «stock por color». Los de colores compartidos siguen
funcionando igual hasta que alguien decida separar su stock (no hay migración automática).

## Cómo se guarda

```json
{
  "nombre": "Aros Trío",
  "stock": 5,
  "colores": [],
  "variantes": [
    {"id": "v1a2b3c4d", "nombre": "Rojo",  "hex": "#c0392b", "stock": 3, "activa": true,  "orden": 0},
    {"id": "v5e6f7a8b", "nombre": "Negro", "hex": "#222222", "stock": 0, "activa": true,  "orden": 1},
    {"id": "v9c0d1e2f", "nombre": "Verde", "hex": "#2e8b57", "stock": 2, "activa": false, "orden": 2}
  ]
}
```

- `id`: permanente, `v` + 8 hexadecimales. No cambia al renombrar ni al cambiar el código.
- `nombre`: hasta 30 caracteres, único dentro del producto sin distinguir mayúsculas, tildes ni espacios.
- `hex`: código `#rrggbb` (o `#rgb`), siempre en minúsculas.
- Hasta 12 colores por producto.
- **`stock` del producto = suma del stock de todos sus colores**, habilitados o no. Cada operación que
  cambia el stock de un color cambia el total en la misma escritura, así que nunca se desincronizan.
- **Stock que se puede vender** = suma de los colores habilitados. Se calcula al leer; es el `stock` que
  ve la tienda.
- `colores` queda como estaba (en productos separados, como historia); la tienda lo arma con los colores
  habilitados.

## Paleta

Colección `colores` (`{nombre, clave, hex, activo, …}`), con el índice único `nombre_unico`
(`tienda_id`, `clave`). Es solo una **ayuda para elegir**: al agregar un color a un producto se copia su
nombre y código. Por eso editar o desactivar un color de la paleta **no cambia productos ni pedidos**.

Desde la ficha se puede elegir un color de la paleta o escribir uno nuevo; con «Guardar también en la
paleta» (marcado por defecto) se agrega a la paleta si no hay otro con ese nombre.

## Panel

- **Producto nuevo**: los colores se cargan con su stock; el total es la suma.
- **Producto con stock por color**: la tarjeta «Colores» permite renombrar, cambiar el código, ordenar,
  habilitar/deshabilitar, agregar (con stock inicial) y quitar. El stock de cada color se cambia en
  «Stock por color», aparte, comparando con el valor que se vio.
- **Producto sin colores o con colores compartidos**: «Separar el stock por color» / «Agregar colores con
  su stock» abre un reparto que tiene que sumar **exactamente** el stock actual («Repartiste 7 de 10»).
- Listado: «3 colores · Negro sin stock». Inicio: avisos de stock por color.

## Reglas que protegen el stock

| Operación | Control |
|---|---|
| Vender | Descuenta de ese color y del total en una sola operación, si el color está habilitado y alcanza. Todo o nada entre líneas. |
| Editar colores | Nunca toca el stock de los colores existentes; cada cambio se aplica por id (`arrayFilters`), con control de versión. Un color nuevo suma su stock inicial al total en la misma transacción. Un color existente no se puede quitar desde la edición. |
| Stock por color | Cada color cambia solo si su stock sigue siendo el que se vio; si no, 409 `stock_cambio` con el stock actual de cada color. Todo o nada. |
| Separar | El reparto suma exactamente el stock que hay (`anterior`). Bloqueado si hay **cualquier pedido abierto del producto**: reservó stock compartido y no sabríamos a qué color devolverlo. |
| Quitar un color | Solo sin stock y sin **pedidos abiertos que incluyan ese color** (los de otros colores no bloquean). Nunca el último color. Si no se puede, se deshabilita. |
| Deshabilitar | El color deja de venderse; su stock queda guardado. |
| Cancelar o vencer | Las unidades vuelven a ese color aunque esté deshabilitado, sin habilitarlo. |

Pedidos abiertos: `pendiente_pago`, `pagado` y `preparando`.

Separar y quitar se hacen en una **transacción que escribe el producto**, igual que la reserva de un
pedido: MongoDB las ordena, así que un pedido no puede colarse entre el control y el cambio.

## Tienda, carrito y checkout

- La ficha muestra los colores habilitados; los agotados se ven **tachados**, con «Sin stock: …», y no se
  pueden elegir. Si queda un solo color con stock, se elige solo. El tope de cantidad es el stock del color.
- El carrito guarda una línea por color (`variante_id`, nombre y código). Al abrirlo se actualiza con la
  tienda: si un color ya no está o se quedó sin stock, la línea se marca con «Elegir otro color» y
  «Quitar», y no se puede seguir. **Nunca se cambia el color por otro.**
- El checkout manda `variante_id`. El resumen devuelve por línea `variante_id`, `variante`, `stock` y, si hay
  problema, `motivo`: `color` (no disponible), `elegir_color`, `sin_colores`, `sin_stock` o
  `stock_insuficiente`. Confirmar queda bloqueado mientras haya problemas.
- Carritos anteriores con solo el código: ver `docs/pedidos.md`.

## API

| Ruta | Qué cambia |
|---|---|
| `GET /productos/`, `GET /productos/{id}` | Suman `variantes: [{id, nombre, hex, stock}]` (solo habilitados). `colores` y `stock` salen de ahí. |
| `POST /productos/` | Acepta `variantes: [{nombre, hex, stock, activa}]`; con `variantes` no va `stock`; `colores` se rechaza. |
| `PUT /productos/{id}` | Acepta `variantes: [{id?, nombre, hex, activa, stock_inicial?}]` con todos los colores existentes. Sin `stock`. |
| `PATCH /productos/{id}/stock` | `{colores: [{id, anterior, nuevo}]}` → `{stock, colores}`. |
| `POST /checkout/…` | Cada ítem acepta `variante_id`. (`POST /pedidos/` se retiró en la etapa F.) |

Panel (`/admin/api`, sesión + CSRF, permiso `productos`):

| Ruta | Para qué |
|---|---|
| `POST /productos/{id}/stock` | Igual que arriba, con `{colores: […]}`. |
| `POST /productos/{id}/separar` | `{anterior, variantes: [{nombre, hex, stock, a_paleta}]}`. |
| `POST /productos/{id}/colores/{variante}/quitar` | Quitar un color. |
| `GET /colores?todos=` · `POST /colores` · `POST /colores/{id}` · `POST /colores/{id}/{activar\|desactivar}` | Paleta. |

Códigos de error: `stock_cambio`, `stock_por_color`, `sin_colores`, `quitar_color`, `ya_separado`,
`pedidos_abiertos`, `color_con_stock`, `ultimo_color`, `producto_cambio`, `color_repetido`.

## Permisos y auditoría

Las dos cuentas (dueña y editor) tienen `productos`, así que pueden hacer todo lo de colores y paleta.
Cada cambio queda en Actividad (ver la tabla en `docs/productos.md`).

## Fuera de esta etapa

Fotos y precios por color.

## Pruebas

`.venv/Scripts/python.exe pruebas/probar_panel_variantes.py` (127 verificaciones), en una base
descartable que se borra al terminar; comprueba que `mi_tienda` y `static/fotos/` no cambien.

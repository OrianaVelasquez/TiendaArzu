# Pedidos: estados, stock y migración

Este documento explica cómo funcionan los pedidos desde la etapa 1. El código está en
`servicios/pedidos.py`, `routers/pedidos.py` y `models/pedido.py`.

## Qué guarda cada pedido

| Campo | Para qué sirve |
|---|---|
| `numero` | Número legible, por ejemplo `ARZ-000008`. Sale del contador `contadores` → `pedidos`. |
| `creado`, `actualizado` | Fecha de creación y del último cambio (UTC). |
| `comprador` | `nombre`, `telefono`, `email` (opcional), `dni` (opcional). |
| `nombre`, `telefono` | Copias en la raíz del documento. Se mantienen para que nada de lo anterior se rompa. |
| `items` | Cada ítem guarda `nombre`, `precio_unitario` y `subtotal` **del momento de la compra**. Si después cambia el precio del producto, el pedido no cambia. |
| `total` | Suma de los subtotales, calculada en el servidor. |
| `estado` | Ver la sección de estados. |
| `stock_estado` | Qué pasó con el stock de este pedido (ver más abajo). |
| `reserva_vence` | Hasta cuándo se guarda el stock reservado de un pedido sin pagar. |
| `historial` | Lista de cambios: `{estado, fecha, origen, motivo}`. |
| `notas` | Comentario opcional de quien compra (máximo 500 caracteres). |
| `version_esquema` | `2` en los pedidos nuevos y en los migrados. |

## Estados

```
pendiente_pago ──► pagado ──► preparando ──► despachado ──► entregado
      │              │            │                            ▲
      │              │            └────────────────────────────┘ (retiro en mano)
      ├──► vencido   ├──► cancelado
      └──► cancelado └─ (preparando también puede pasar a cancelado)
```

- `entregado`, `cancelado` y `vencido` son finales: desde ahí no se puede pasar a otro estado.
- Pedir el mismo estado que ya tiene el pedido no hace nada (no duplica historial ni stock).
- Una transición que no está permitida responde **409**.

El cambio de estado se hace con `PATCH /pedidos/{id o número}/estado` (requiere sesión de
administrador) y un cuerpo `{"estado": "...", "motivo": "..."}`.

## Stock

| `stock_estado` | Significado |
|---|---|
| `reservado` | El stock se descontó al crear el pedido y se está esperando el pago. |
| `confirmado` | El pedido se pagó; el descuento de stock queda firme. |
| `liberado` | El pedido se canceló o venció y las unidades volvieron al stock. |
| `sin_reserva` | Pedido anterior a la etapa 1. Nunca descontó stock, así que cancelarlo o pagarlo no toca el stock y no vence solo. |

- **Al crear** un pedido se descuenta el stock de todos los productos dentro de una transacción.
  Si un solo producto no alcanza, no se descuenta nada (todo o nada) y la respuesta es **409**
  con un mensaje como «Pulsera Amber se quedó sin stock.».
- **Última unidad:** el descuento se hace con una condición `stock >= cantidad` en la misma
  operación. Si dos personas compran la última unidad al mismo tiempo, solo una lo consigue; la
  otra recibe 409. Se probó con 25 compras simultáneas.
- **Vencimiento:** cada 60 segundos el servidor busca pedidos `pendiente_pago` con la reserva
  vencida, los pasa a `vencido` y devuelve las unidades. La duración se configura con
  `RESERVA_MINUTOS` en `.env` (por defecto 2880 = 48 horas, porque hoy el pago se coordina a
  mano). Cuando haya pago en línea conviene bajarlo, por ejemplo a 30.
- **Devolución única:** cancelar o vencer devuelve el stock una sola vez, aunque lleguen varias
  órdenes a la vez (se probó con 5 cancelaciones y 3 barridos simultáneos).

## Reintentos (idempotencia)

El carrito genera una clave única por intento de compra y la envía en el encabezado
`Idempotency-Key`. Si la misma clave llega dos veces (doble clic, conexión que se corta y el
navegador reintenta), el servidor devuelve el pedido ya creado en vez de crear otro y no vuelve
a descontar stock. Si el carrito cambia, se usa una clave nueva. El encabezado es opcional: sin
él, el endpoint funciona igual que antes.

## Endpoints

| Método y ruta | Acceso | Qué hace |
|---|---|---|
| `POST /pedidos/` | Público | Crea el pedido. Responde `{id, total, numero, estado, reserva_vence}`. |
| `GET /pedidos/?estado=...` | Admin | Lista pedidos, más nuevos primero. |
| `GET /pedidos/{id o número}` | Admin | Un pedido, por id de Mongo o por `ARZ-000001`. |
| `PATCH /pedidos/{id o número}/estado` | Admin | Cambia el estado. Responde `{pedido, cambio}`. |
| `POST /checkout/pedidos` | Público | Checkout de la etapa 2: datos obligatorios y entrega. Ver `docs/checkout.md`. |

### Compatibilidad del `POST /pedidos/` actual

El cuerpo que envía el carrito (`nombre`, `telefono`, `items`) sigue siendo válido y la
respuesta sigue incluyendo `id` y `total`. Lo único que cambió es que ahora se valida el stock en
el servidor: un pedido sin stock suficiente recibe 409 en lugar de crearse.

**Cuándo dejaría de usarse:** desde la etapa 2 la tienda ya no lo usa: el carrito lleva a
`/checkout`, que confirma con `POST /checkout/pedidos`. Se mantiene para pestañas que quedaron
abiertas con la versión anterior del carrito. Cuando los pagos de la etapa 4 estén funcionando,
se marcará como obsoleto y se retirará cuando los registros del servidor muestren que ya nadie lo
usa. Los pedidos que entren por acá llevan `origen: "carrito"` y no tienen `entrega`.

## Migración de los pedidos anteriores

Script: `herramientas/migrar_pedidos.py`.

```bash
.venv/Scripts/python.exe herramientas/migrar_pedidos.py            # solo muestra qué haría
.venv/Scripts/python.exe herramientas/migrar_pedidos.py --aplicar  # respalda y migra
```

- Antes de modificar nada guarda un respaldo completo en
  `respaldos/pedidos-<base>-<fecha>.json`. Esa carpeta está en `.gitignore` porque contiene datos
  personales de clientes.
- Solo agrega campos con `$set`; no borra documentos ni campos. El estado viejo `pendiente` pasa
  a `pendiente_pago` y el valor original queda en `estado_anterior`.
- Asigna números en orden de creación y usa la fecha del `_id` como `creado`.
- Los ítems reciben el nombre actual del producto; `precio_unitario` queda en `null` porque no se
  guardó en su momento y no se puede saber con certeza.
- Marca `stock_estado: "sin_reserva"`: estos pedidos no descontaron stock, así que no vencen
  solos y cancelarlos no suma unidades.
- Volver a ejecutarlo no cambia nada (solo toma pedidos sin `version_esquema`).

Ya se aplicó sobre `mi_tienda` (7 pedidos → `ARZ-000001` a `ARZ-000007`).

## Índices

Se crean solos al arrancar el servidor (`asegurar_indices`):

- `numero_unico` y `clave_idempotencia_unica`: únicos y **parciales**, así los pedidos que no
  tienen el campo no chocan entre sí.
- `reservas_por_vencer` (`estado`, `reserva_vence`) y `por_fecha` (`creado`).

## Pruebas

```bash
.venv/Scripts/python.exe pruebas/probar_pedidos.py
```

Usa una base temporal `arzu_pruebas_<aleatorio>` que se borra al terminar, y nunca `mi_tienda`.
Cubre el contrato anterior, las validaciones, la reserva todo o nada, la carrera por la última
unidad, la idempotencia, las transiciones, la cancelación concurrente, el vencimiento y la
migración.

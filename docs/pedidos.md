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
| `items` | Cada ítem guarda `nombre`, `precio_unitario` y `subtotal` **del momento de la compra**. Si después cambia el precio del producto, el pedido no cambia. En productos con stock por color (etapa D2), además `variante: {id, nombre, hex}`: una copia del color elegido, que no cambia si después se renombra, se cambia el código o se quita ese color; `color` lleva el mismo código. |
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

El cambio de estado se hace desde el panel (ver «Panel de pedidos») o con
`PATCH /pedidos/{id o número}/estado` (token de `POST /auth/login`) y un cuerpo `{"estado": "...", "motivo": "..."}`.

Cada token de la API queda registrado como sesión: aparece en «Mi cuenta → Sesiones
abiertas» como «Token de la API», se puede cerrar uno por uno, y «Cerrar las demás
sesiones» o cambiar la contraseña los invalida al instante. `/docs`, `/redoc` y
`/openapi.json` existen solo en desarrollo; en producción responden 404.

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
  `RESERVA_MINUTOS` en `.env` (por defecto 2880 = 48 horas, porque el pago se coordina a mano
  por correo). La etapa E no lo cambió; con envíos a cotizar conviene revisar si alcanza
  (ver `docs/correo.md`). Cotizar el envío no extiende la reserva.
- **Devolución única:** cancelar o vencer devuelve el stock una sola vez, aunque lleguen varias
  órdenes a la vez (se probó con 5 cancelaciones y 3 barridos simultáneos).

### Stock por color (etapa D2)

- **Reserva:** en un producto con colores, cada línea dice qué color (`variante_id`). Se descuenta
  de ese color y del total del producto **en la misma operación**, con la condición de que el
  color esté habilitado y tenga `stock >= cantidad`. Varias líneas del mismo color se suman antes
  de reservar. Sigue siendo todo o nada: si un color no alcanza, no se descuenta ningún otro.
- **Nunca se reemplaza un color.** Si el color ya no está (deshabilitado o quitado) → 409 «El
  color elegido de X ya no está disponible. Elegí otro color o quitalo del carrito.». Si falta
  elegirlo → 422 «Elegí un color para X.». La persona actualiza su carrito.
- **Carritos anteriores** que solo guardaron el código del color: se aceptan solo si ese código
  es exactamente el de **un único** color habilitado del producto. Si lo comparten dos colores,
  o es de uno deshabilitado, se pide elegir.
- **Devolución:** al cancelar o vencer, las unidades vuelven a **ese color** (por su id) y al
  total, aunque el color esté deshabilitado. No se vuelve a habilitar: esas unidades no se venden
  hasta que alguien lo habilite desde el panel. Si el color no existiera, no se devuelve nada y
  queda un error en el registro, antes que desincronizar el total (quitar un color con pedidos
  abiertos está bloqueado, así que no debería pasar).
- **Pedidos abiertos** para estas reglas: `pendiente_pago`, `pagado` y `preparando` (los tres
  pueden cancelarse y devolver stock).

## Reintentos (idempotencia)

El carrito genera una clave única por intento de compra y la envía en el encabezado
`Idempotency-Key`. Si la misma clave llega dos veces (doble clic, conexión que se corta y el
navegador reintenta), el servidor devuelve el pedido ya creado en vez de crear otro y no vuelve
a descontar stock. Si el carrito cambia, se usa una clave nueva. El encabezado es opcional: sin
él, cada envío crea un pedido nuevo. Un reintento con una clave que ya creó un pedido no cuenta
para el límite de pedidos por IP (ver más abajo).

## Endpoints

| Método y ruta | Acceso | Qué hace |
|---|---|---|
| `POST /pedidos/` | Retirada | Responde **410** sin crear nada. Se compra con `POST /checkout/pedidos`. |
| `GET /pedidos/?estado=&pagina=&limite=` | Admin | Pedidos de esta tienda, más nuevos primero, de a `limite` (50 por defecto, máximo 100). Devuelve un **resumen** por pedido (`_id`, `numero`, `creado`, `estado`, `cliente`, `unidades`, `total`, `entrega`, `total_pendiente`), sin datos de contacto ni dirección. El total va en la cabecera `X-Total-Count`. |
| `GET /pedidos/{id o número}` | Admin | Un pedido completo de esta tienda, por id de Mongo, `ARZ-000001` o `1`. |
| `PATCH /pedidos/{id o número}/estado` | Admin | Cambia el estado. Responde `{pedido, cambio}`. |
| `POST /checkout/pedidos` | Público, con límite por IP | Checkout de la etapa 2: datos obligatorios y entrega. Ver `docs/checkout.md`. |

### `POST /pedidos/` retirada (etapa F)

Era la ruta de compra del carrito anterior (`nombre`, `telefono`, `items`, sin correo ni entrega).
Desde la etapa 2 ninguna página la usa: el carrito lleva a `/checkout`, que confirma con
`POST /checkout/pedidos`. Antes de publicar la tienda se retiró: ahora responde
**410 Gone** con `detail = {codigo: "ruta_retirada", mensaje, usar: "/checkout/pedidos"}`, sin
leer el cuerpo y sin crear pedidos ni tocar stock. Las consultas y el cambio de estado
(`GET`/`PATCH` de arriba) siguen iguales.

Los pedidos viejos que hayan entrado por esa ruta (`origen: "carrito"`, sin `entrega`) se siguen
viendo y gestionando en el panel como siempre.

### Límite de pedidos por IP (etapa F)

`POST /checkout/pedidos` cuenta los pedidos **nuevos** de cada dirección IP en dos ventanas:

| Variable | Por defecto | Ventana |
|---|---|---|
| `PEDIDOS_POR_IP_15_MIN` | 10 | 15 minutos |
| `PEDIDOS_POR_IP_DIA` | 30 | 1 día (de 0 a 24 h UTC) |

Pasado cualquiera de los dos, responde **429** con el encabezado `Retry-After` (segundos) y
`detail = {codigo: "demasiados_pedidos", mensaje}`; el checkout muestra ese mensaje. No cuentan
los reintentos de una compra ya creada (misma `Idempotency-Key`): devuelven el mismo pedido.

Cómo está hecho (`servicios/limites.py`):

- Los contadores viven en MongoDB (colección `limites`), no en la memoria del proceso: valen
  aunque haya varios procesos y sobreviven a reinicios y a que Render Free duerma el servicio.
  Cada intento hace un único `$inc` atómico; un índice TTL sobre `vence` borra los contadores
  vencidos.
- No se guarda la IP: se guarda una huella HMAC-SHA256 con `SECRET_KEY` (si cambia la clave,
  los contadores empiezan de cero).
- La IP es la que entrega uvicorn con `--proxy-headers` y `FORWARDED_ALLOW_IPS` (ver
  `docs/despliegue.md`). Si el proxy no está en la lista de confianza, todas las compras
  aparecerían con la IP del proxy y compartirían el límite.

Limitaciones conocidas:

- Son ventanas fijas (de reloj, en UTC: el día cambia a las 21 h de Argentina): justo en el
  cambio de ventana alguien podría hacer hasta el doble de pedidos en poco tiempo. Para frenar
  abusos alcanza; no es un límite exacto.
- Personas distintas detrás de la misma IP (una oficina, una red móvil con NAT) comparten el
  límite. Por eso los valores por defecto son holgados para una tienda chica.
- Quien cambie de IP (VPN, otra red) no queda frenado. El límite frena el abuso simple y los
  scripts, no un ataque distribuido.
- Cuenta los pedidos admitidos por el límite aunque después fallen (sin stock, precio cambiado);
  no cuenta los datos inválidos (422) ni los rechazados por el propio límite (429). El reintento
  de una persona real no llega a 10 en 15 minutos.
- Si MongoDB no responde, la compra falla igual que fallaría sin el límite (el pedido también
  necesita la base).

## Panel de pedidos (etapa B)

Pantallas en `/admin/pedidos` (listado) y `/admin/pedidos/ARZ-000123` (detalle). Solo las ve la
cuenta con permiso `pedidos` (hoy, la dueña). Código: `servicios/panel_pedidos.py`,
`panel/paginas.py`, `panel/api.py`.

**Qué puede cambiar el panel de un pedido: solo el estado y las notas internas.** No existe
ninguna ruta del panel que edite items, precios, totales, envío ni los datos de quien compra; los
modelos `CambioEstadoPanel` y `NotaInterna` rechazan cualquier campo extra (`extra="forbid"`).

| Ruta | Qué hace |
|---|---|
| `POST /admin/api/pedidos/{número}/estado` | `{estado, desde, motivo}`. Sesión, permiso, CSRF y mismo origen. |
| `POST /admin/api/pedidos/{número}/notas` | `{texto}` (hasta 1000 caracteres). Mismas protecciones. |

- **Transiciones:** las mismas de arriba, validadas en el servidor por `cambiar_estado`, que
  también mueve el stock una sola vez. El panel no puede marcar `vencido` (eso lo hace el sistema).
- **`desde`:** el estado que se veía en pantalla. Si el pedido ya está en otro estado (otra
  pestaña, otro dispositivo, el vencimiento automático), responde **409** y no toca nada.
- **Cancelar** exige un motivo, que queda en el historial.
- **Historial:** cada cambio desde el panel agrega `usuario` a la entrada.
- **Notas internas:** `notas_internas: [{id, texto, fecha, usuario}]`. Se agregan con `$push`;
  no se editan ni se borran (máximo 200 por pedido). La nota de quien compra (`notas`) no se toca.
- **Auditoría:** `pedido_estado` (número, desde, hasta) y `pedido_nota` (número). Nunca guarda
  datos de quien compra ni el texto de la nota o del motivo.
- **`tienda_id`:** los pedidos nuevos lo guardan. El panel muestra los de esta tienda y los
  anteriores que no lo tienen.

### Qué pide atención

| Estado | Qué falta |
|---|---|
| `pendiente_pago` | Confirmar el pago. Si el envío está a cotizar (otra localidad, moto sin tarifa o un pedido anterior con Andreani): cotizarlo y esperar que quien compra lo acepte antes de cobrar. Si el correo de confirmación no salió: reenviarlo o escribirle. Si a la reserva le quedan menos de `RESERVA_AVISO_HORAS` (12 por defecto): aviso en rosa. |
| `pagado` | Empezar a prepararlo. |
| `preparando` | Despacharlo, o coordinar el retiro. |

### Tablero del inicio

- **Ventas del mes:** suma `total` de los pedidos que hoy están `pagado`, `preparando`,
  `despachado` o `entregado` y cuyo pago se confirmó este mes (hora de Argentina). La fecha de pago
  es la primera entrada `pagado` del historial; si no la tiene, la de creación. Un pedido pagado y
  después cancelado no cuenta.
- **Reservas por vencer:** `pendiente_pago` con reserva que vence dentro de `RESERVA_AVISO_HORAS`.
- **Stock bajo:** productos con `STOCK_BAJO` unidades o menos (2 por defecto) y más de cero. En
  productos con stock por color, el aviso es **por color** («Aros Trío · Negro»); los colores
  deshabilitados no avisan.
- **Sin fotos:** productos cuya lista `fotos` está vacía o solo tiene textos en blanco.
- Las unidades reservadas por pedidos sin pagar ya están descontadas del stock; el tablero las
  informa junto al producto.

Pruebas: `.venv/Scripts/python.exe pruebas/probar_panel_pedidos.py`.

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
migración. Las reglas por color están en `pruebas/probar_panel_variantes.py`.

## Etapa E: entregas manuales y correo

- Modalidades nuevas (moto en Córdoba capital, retiro en Nueva Córdoba, otra localidad) y cálculo
  del total: `docs/checkout.md`.
- Correos automáticos, reenvío desde el panel y «Responder por correo»: `docs/correo.md`.
- Estados y transiciones: **sin cambios**. Un pedido con el envío «a cotizar», o cotizado pero sin
  la aceptación registrada, sigue sin poder pasar a `pagado` (409). La moto con tarifa fija se
  puede cobrar directamente; si la tienda corrige ese costo (por ejemplo, fuera de Circunvalación),
  pasa a `cotizado` y vuelve a hacer falta la aceptación.
- Pedidos anteriores con Andreani: se muestran como se guardaron, sin cambios.

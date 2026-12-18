# Checkout (etapa 2)

Compra como invitado: sin cuenta ni inicio de sesión. Se apoya en el sistema de pedidos de la
etapa 1 (`docs/pedidos.md`): la misma reserva de stock, los números `ARZ-…`, el historial, el
vencimiento automático y la protección contra pedidos duplicados.

## Recorrido

1. **Carrito** (`/carrito`): revisar piezas y cantidades → «Continuar con la compra». Si hay
   productos sin stock o que ya no existen, no deja avanzar hasta quitarlos.
2. **Finalizar compra** (`/checkout`):
   - *Tus datos*: nombre y apellido, email, teléfono y DNI (todos obligatorios).
   - *Entrega*: Andreani a domicilio, Andreani a sucursal o retiro en Nueva Córdoba.
   - *Revisá y confirmá*: nota opcional, total y botón «Confirmar pedido».
   - El resumen (fotos, color, cantidades, precio unitario, subtotal, envío y total) lo calcula
     el servidor. En el celular se pliega arriba y muestra cantidad y total.
3. **Confirmación**: número de pedido, total, método de entrega y próximo paso. No repite datos
   personales y no dice que se envió un correo (todavía no hay servicio de correo).

## Qué pasa en el servidor

| Ruta | Qué hace |
|---|---|
| `GET /checkout` | La página. |
| `POST /checkout/resumen` | Recibe `{items, metodo}` y devuelve precios, fotos, stock y envío reales. **No reserva stock.** Marca líneas sin stock, con stock insuficiente, inexistentes o con un color que el producto no tiene. |
| `POST /checkout/pedidos` | Crea el pedido con `servicios.pedidos.crear_pedido` (la misma función de la etapa 1). Acepta `Idempotency-Key`. |
| `GET /checkout/sucursales?codigo_postal=` | Hoy responde `disponible: false` y una lista vacía (ver «Pendiente para la etapa 3»). |

### Reglas de seguridad

- **Precios:** el navegador manda solamente producto, cantidad y color. Cualquier precio o total
  que agregue se ignora; el importe sale de la base.
- **Precio que cambió:** el checkout envía `total_esperado`, el total que la persona vio. Si al
  confirmar no coincide con el real, responde **409** (`codigo: "total_cambio"`) sin reservar
  nada y la página muestra el total nuevo.
- **Stock:** igual que la etapa 1. Todo o nada, la última unidad para una sola persona, y **409**
  si falta.
- **Validación en el servidor** (además de la del navegador):
  - Nombre con apellido.
  - Email válido.
  - Teléfono de 8 a 15 dígitos.
  - DNI de 7 u 8 dígitos.
  - Código postal de 4 dígitos o en formato CPA (`X5000ABC`).
  - Provincia de la lista de las 24 jurisdicciones.
  - Localidad, calle y número según el método.
  - Color existente en el producto.
  - Límites de largo en todos los textos.
  - Se quitan los caracteres de control.
- **Datos personales:**
  - La respuesta de `POST /checkout/pedidos` no incluye nombre, teléfono, email, DNI ni dirección.
  - Los pedidos solo se consultan con sesión de administrador, como antes.
  - El navegador no guarda los datos del formulario.
- **Datos que no se guardan:**
  - Tarjetas y credenciales de pago: no se piden ni se guardan.
  - Retiro: no se guarda dirección, aunque llegue.
  - Sucursal: se guarda solo la zona (código postal, provincia, localidad).
- **Reintentos:**
  - La clave anti-duplicados depende solo de los productos.
  - Si se corta la conexión y la persona reintenta, aunque corrija un dato, recibe el mismo
    pedido y el stock se descuenta una sola vez.

## Campos nuevos en los pedidos del checkout

Solo en pedidos nuevos con `origen: "checkout"`. Los pedidos anteriores no cambian y no hace falta
migrar.

```js
{
  subtotal: 79555,           // productos
  costo_envio: null,         // 0 en retiro; null mientras Andreani no cotice
  total: 79555,              // subtotal + costo_envio conocido
  entrega: {
    metodo: "andreani_domicilio" | "andreani_sucursal" | "retiro",
    nombre: "Andreani a domicilio",
    proveedor: "andreani" | null,
    direccion: { codigo_postal, provincia, localidad, calle, numero, piso, departamento, referencias } | null,
    sucursal: null,          // etapa 3: sucursal real elegida
    costo: null,
    costo_estado: "sin_costo" | "a_cotizar"   // etapa 3: "cotizado"
  },
  origen: "checkout"
}
```

`comprador` ahora trae siempre `email` y `dni`.

## Envío mientras Andreani no está conectado

- **Retiro en Nueva Córdoba:** $0. Se avisa que el día, el horario y el punto exacto se coordinan
  después de confirmar.
- **Andreani (domicilio y sucursal):** el pedido se puede confirmar. El costo queda «a confirmar»
  (`costo_estado: "a_cotizar"`) y la tienda lo informa antes del pago. El total que se muestra es
  el de los productos, aclarando que falta el envío.
- **Sucursal:** se pide código postal, provincia y localidad; la sucursal se elige con la persona.
  No se muestran sucursales inventadas.

## Pendiente para la etapa 3 (Andreani)

Todo está en `servicios/envios.py`:

- `cotizar(metodo, direccion, items)`: devolver el costo real (`costo_estado: "cotizado"`). El
  checkout ya muestra un costo numérico y lo suma al total.
- `listar_sucursales(codigo_postal)`: devolver `{disponible: true, sucursales: [{id, nombre, direccion}]}`.
  La página ya tiene el selector, que hoy queda oculto.
- `armar_entrega`: validar `sucursal_id` contra Andreani y guardar la sucursal. Hoy se descarta
  porque no se puede verificar.
- Falta saber peso y medidas de cada producto para cotizar: hoy no están en la base.

## Pendiente para la etapa 4 (Naranja X)

- Después de crear el pedido (`pendiente_pago`), iniciar el pago en lugar de mostrar «te
  contactamos para coordinar el pago».
- Pasar a `pagado` con `servicios.pedidos.cambiar_estado(..., origen="pago")` desde el webhook,
  que ya respeta las transiciones y no repite cambios.
- Bajar `RESERVA_MINUTOS` (por ejemplo a 30) cuando el pago sea en línea.

## Pruebas

```bash
.venv/Scripts/python.exe pruebas/probar_checkout.py   # 72 pruebas del checkout
.venv/Scripts/python.exe pruebas/probar_pedidos.py    # 56 pruebas de la etapa 1
```

Las dos usan una base temporal que se borra al terminar.

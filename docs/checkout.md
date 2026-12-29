# Checkout

Compra como invitado: sin cuenta ni inicio de sesión. Se apoya en el sistema de pedidos
(`docs/pedidos.md`): la misma reserva de stock, los números `ARZ-…`, el historial, el
vencimiento automático y la protección contra pedidos duplicados.

Desde la **etapa E** las entregas son manuales y el pago se coordina por correo: no hay
integración con Andreani, Correo Argentino ni ninguna plataforma de pago.

## Recorrido

1. **Carrito** (`/carrito`): revisar piezas y cantidades → «Continuar con la compra». Si hay
   productos sin stock o que ya no existen, no deja avanzar hasta quitarlos.
2. **Finalizar compra** (`/checkout`):
   - *Tus datos*: nombre y apellido, email y teléfono (obligatorios); DNI opcional. No se pide
     WhatsApp.
   - *Entrega*: una de las tres modalidades (abajo). Los campos de dirección aparecen según la
     modalidad elegida.
   - *Revisá y confirmá*: nota opcional, total y botón «Confirmar pedido». Aclara que todavía no se
     cobra y que no hay que pagar hasta recibir el correo con las indicaciones.
   - El resumen (fotos, color, cantidades, precio unitario, subtotal, envío y total) lo calcula
     el servidor. En el celular se pliega arriba y muestra cantidad y total.
3. **«¡Recibimos tu pedido!»**: número de pedido, importes, modalidad de entrega y próximos
   pasos. Dice que el pago (y, si corresponde, el costo de envío) todavía no está confirmado y que
   la tienda escribe por correo. No repite datos personales.
4. **Correos automáticos** al cliente y a la tienda: ver `docs/correo.md`.

## Modalidades de entrega

Todo se decide en `servicios/envios.py`.

| Modalidad (`metodo`) | Qué se pide | Costo (`costo_estado`) |
|---|---|---|
| **Moto en Córdoba capital** (`moto`) | Calle y número (piso, depto. e indicaciones opcionales) y la casilla «Mi domicilio está dentro de Circunvalación». Provincia y localidad quedan siempre en Córdoba. | Con `COSTO_ENVIO_MOTO`: ese importe fijo (`tarifa_fija`). Sin la variable: `a_cotizar`. |
| **Retiro coordinado en Nueva Córdoba** (`retiro`) | Nada: no se guarda dirección aunque llegue. | $0 (`sin_costo`). El día, horario y punto se coordinan por correo. |
| **Otra localidad o provincia** (`otra_localidad`) | Código postal, provincia, localidad, calle y número. | Siempre `a_cotizar`. |

- La casilla de Circunvalación es una **declaración** de quien compra: no se valida con mapas. Se
  guarda como `entrega.dentro_circunvalacion: true` y la tienda la verifica a mano. Si el domicilio
  queda afuera, desde el panel se corrige el costo (pasa a `cotizado` y hay que registrar que
  quien compra lo aceptó) o se le pide que elija otra modalidad.
- `COSTO_ENVIO_MOTO` se lee de las variables de entorno: pesos enteros, mayor que cero. Si no
  está o no es válido, la moto queda «A cotizar». **La tienda nunca inventa un precio.**
- Andreani ya no se ofrece: `andreani_domicilio` y `andreani_sucursal` se rechazan con 422 en
  pedidos nuevos, y se quitó la consulta de sucursales (`/checkout/sucursales`).

### Pedidos anteriores con Andreani

No se modifican ni se migran. Guardaron su `metodo`, `nombre` y `proveedor` en el propio pedido,
así que el panel los sigue mostrando tal cual («Andreani a domicilio», «Andreani a sucursal») con
una aclaración de que esa modalidad ya no se ofrece. Su costo «a cotizar» se sigue cargando y
aceptando como antes. No tienen correos automáticos (son anteriores): el panel lo indica.

## Cómo se calcula el total

El servidor es la única fuente de los importes:

- **Subtotal** = suma de `precio × cantidad` con los precios de la base, de las líneas disponibles.
- **Envío** según la modalidad (tabla de arriba).
- **Total** = subtotal + envío, **solo si el envío tiene costo conocido**. Con el envío «a
  cotizar», el resumen y la respuesta del pedido devuelven `total: null` y
  `total_confirmado: false`, y todas las pantallas y correos muestran:
  - Productos: $ X
  - Envío: A cotizar
  - Total: A confirmar

  Nunca se muestra un total final que incluya un costo de envío que todavía no existe.
- En la base, un pedido «a cotizar» guarda `total` = subtotal (el formato de siempre, para no
  romper reportes). Las pantallas lo leen junto con `entrega.costo_estado` y lo muestran «a
  confirmar». Cuando la tienda carga el costo desde el panel, el servidor recalcula
  `total = subtotal + costo`, guarda el total del momento de la compra en `total_original` y deja
  el cambio en `envio_historial` y en la auditoría.

## Qué pasa en el servidor

| Ruta | Qué hace |
|---|---|
| `GET /checkout` | La página. |
| `POST /checkout/resumen` | Recibe `{items, metodo}` y devuelve precios, fotos, stock, envío y total (o `null`). **No reserva stock.** Marca líneas sin stock, con stock insuficiente, inexistentes o con un color que el producto no tiene. |
| `POST /checkout/pedidos` | Crea el pedido con `servicios.pedidos.crear_pedido` y, **ya guardado**, programa los dos correos. Acepta `Idempotency-Key`. |

### Reglas de seguridad

- **Precios:** el navegador manda solamente producto, cantidad y color. Cualquier precio, envío o
  total que agregue se ignora; el importe sale de la base.
- **Precio que cambió:** el checkout envía `subtotal_esperado` (y `total_esperado` cuando hay
  total). Si al confirmar no coincide con el real, responde **409** (`codigo: "total_cambio"`) sin
  reservar nada y la página muestra el resumen nuevo. Funciona también con el envío a cotizar.
- **Stock:** todo o nada, la última unidad para una sola persona, y **409** si falta.
- **Validación en el servidor** (además de la del navegador):
  - Nombre con apellido; email válido; teléfono de 8 a 15 dígitos.
  - DNI opcional; si se escribe, 7 u 8 dígitos.
  - Código postal de 4 dígitos o CPA (`X5000ABC`); provincia de la lista de las 24 jurisdicciones.
  - Calle, número, localidad y código postal según la modalidad; casilla de Circunvalación en la moto.
  - Color existente en el producto; límites de largo en todos los textos; sin caracteres de control.
- **Datos personales:**
  - La respuesta de `POST /checkout/pedidos` no incluye nombre, teléfono, email, DNI ni dirección.
  - Los pedidos solo se consultan con sesión de administración.
  - El navegador no guarda los datos del formulario.
- **Datos que no se guardan:** tarjetas ni credenciales de pago (no se piden). En el retiro, la
  dirección.
- **Reintentos:** la clave anti-duplicados depende solo de los productos. Si se corta la conexión y
  la persona reintenta, recibe el mismo pedido, el stock se descuenta una sola vez y los correos no
  se repiten.

## Campos de los pedidos del checkout

```js
{
  subtotal: 33000,           // productos
  costo_envio: null,         // 0 en retiro; COSTO_ENVIO_MOTO en la moto con tarifa; null si está a cotizar
  total: 33000,              // subtotal + envío conocido (a cotizar: solo productos, se muestra "a confirmar")
  entrega: {
    metodo: "moto" | "retiro" | "otra_localidad",   // pedidos anteriores: "andreani_domicilio" | "andreani_sucursal"
    nombre: "Envío a otra localidad o provincia",
    proveedor: null,                                  // pedidos anteriores: "andreani"
    direccion: { codigo_postal, provincia, localidad, calle, numero, piso, departamento, referencias } | null,
    dentro_circunvalacion: true,                      // solo moto: lo declara quien compra
    costo: null,
    costo_estado: "sin_costo" | "tarifa_fija" | "a_cotizar" | "cotizado",
    costo_aceptado: false,                            // solo después de cotizar a mano
  },
  correos: { cliente: {...}, tienda: {...} },         // ver docs/correo.md
  correos_historial: [...],
  origen: "checkout"
}
```

`comprador` trae `nombre`, `telefono`, `email` y `dni` (este último puede ser `null`).

## Pendiente

- **Pago:** se coordina a mano por correo (transferencia y comprobante respondiendo el correo). Si
  algún día se integra un medio de pago, el paso a `pagado` puede usar
  `servicios.pedidos.cambiar_estado`, que ya respeta las transiciones y no repite cambios.
- **Reserva de 48 horas — revisar antes de publicar:** se mantiene por ahora (decisión del
  cierre de la etapa E). Con el envío a cotizar, la tienda tiene que
  cotizar y la persona pagar dentro de ese plazo; si en la práctica no alcanza, conviene subir
  `RESERVA_MINUTOS` (por ejemplo a 72 horas) o extender la reserva al cotizar. Ver `docs/correo.md`.

## Pruebas

```bash
.venv/Scripts/python.exe pruebas/probar_checkout.py          # checkout
.venv/Scripts/python.exe pruebas/probar_entregas_correo.py   # etapa E: entregas, importes y correos
.venv/Scripts/python.exe pruebas/probar_pedidos.py           # pedidos (etapa 1)
```

Todas usan una base temporal que se borra al terminar y el correo en modo `prueba` (en memoria).

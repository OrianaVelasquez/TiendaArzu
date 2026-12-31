# Correos automáticos de los pedidos (etapa E)

El canal principal con quien compra es el correo. La tienda manda dos correos automáticos por
cada pedido nuevo del checkout y, a partir de ahí, la persona responsable responde **a mano**
desde Gmail. No hay pasarela de pago, ni carga de comprobantes en la página, ni página de
seguimiento, ni WhatsApp obligatorio.

## El flujo completo

1. Quien compra confirma el pedido en la página.
2. El pedido se guarda, se reserva el stock y se genera el número `ARZ-…`.
3. **Ya guardado**, salen los dos correos (en segundo plano, después de responder a la página):
   - **A quien compra** — «Recibimos tu pedido ARZ-000123».
   - **A la tienda** — «Nuevo pedido ARZ-000123», con `Reply-To` de quien compra.
4. La tienda revisa el pedido en el panel (si el envío está a cotizar, carga el costo).
5. La tienda responde por correo con los datos de pago y, si corresponde, el costo del envío. Desde
   el panel, «Responder por correo» abre el programa de correo con el destinatario y el número de
   pedido en el asunto; «Avisar el costo por correo» lo abre con el costo y el total ya escritos.
6. Quien compra responde a ese mismo correo con el comprobante de la transferencia.
7. La tienda verifica la transferencia a mano.
8. En el panel: registra que aceptó el costo de envío (si se cotizó), confirma el pago y sigue con
   la preparación y la entrega.

### Qué dice cada correo

**A quien compra:** número, productos con su color, cantidades, productos (subtotal), modalidad de
entrega, dirección cuando corresponde, envío y total cuando se conocen. Aclara expresamente:

- que recibimos el pedido;
- que todavía no se confirmó el pago;
- que, con el envío a cotizar, el total todavía no está confirmado («Total: A confirmar»);
- que la tienda le va a escribir por este mismo medio con los datos para continuar;
- que no haga ningún pago hasta recibir esas indicaciones;
- que puede responder el correo para cualquier consulta.

No incluye el DNI. Nunca dice que el pago o la compra están confirmados.

**A la tienda:** nombre, correo, teléfono y DNI (si lo dio), productos con color, cantidad y precio,
subtotal, modalidad, dirección completa, aviso de Circunvalación en la moto, envío o «A cotizar»,
total o «A confirmar», nota de quien compra, número y enlace directo al pedido en el panel
(`SITIO_URL/admin/pedidos/ARZ-…`). Como tiene `Reply-To` de quien compra, «Responder» en Gmail le
escribe directamente a ella.

Las plantillas están en `templates/correos/` (texto y HTML). En la versión HTML todo dato de quien
compra se escapa (Jinja con autoescape): un nombre o una nota con etiquetas llegan como texto.

## Garantías

- **El pedido nunca depende del correo.** Si el envío falla, el pedido ya está guardado y la compra
  no se pierde. El estado del correo queda en el pedido y el panel lo marca para atender.
- **Sin duplicados.** Cada correo se "reserva" con una actualización condicional sobre el pedido
  (`correos.<destino>.estado` pasa a `enviando`). Por eso:
  - un reintento de la misma compra (misma `Idempotency-Key`) no reenvía lo que ya salió;
  - varios procesos a la vez mandan uno solo;
  - en el panel, «Reenviar» manda los intentos que se veían en pantalla: un doble clic responde
    409 y no manda otro.
  - Si un envío queda «enviando» más de 10 minutos (por ejemplo, el servidor se reinició en el
    medio), el panel avisa que se interrumpió y permite volver a intentarlo.
- **Registros sin datos personales.** En los registros del servidor solo quedan el número de
  pedido, a quién (cliente o tienda) y el resultado. Nunca direcciones de correo, teléfonos ni
  domicilios. Los errores de Gmail se guardan como un texto corto propio (por ejemplo «Gmail
  rechazó el correo (código 400)»), sin copiar la respuesta de Google.
- **Sin credenciales, sin conexión.** Si faltan las credenciales de Gmail, no se intenta ninguna
  conexión: el correo queda «sin configurar» y el pedido sigue normalmente.

## Lo que se guarda en el pedido

```js
correos: {
  cliente: { estado, intentos, ultimo_intento, enviado, modo, error, id_mensaje },
  tienda:  { ... }
},
correos_historial: [   // cada intento, automático o desde el panel (máximo 100)
  { fecha, destino: "cliente" | "tienda", estado, modo, error, origen: "tienda" | "panel",
    reenvio: true | false, usuario }
]
```

`estado`: `pendiente`, `enviando`, `enviado`, `fallido` o `sin_configurar`. `modo`: `gmail`,
`simulado`, `prueba` o `desactivado`. Los pedidos anteriores a la etapa E no tienen `correos`: no se
les agrega nada y no se les pueden mandar correos automáticos.

## Panel

En el detalle de cada pedido:

- **Correos automáticos:** el estado de la confirmación a quien compra y del aviso a la tienda, la
  fecha del envío o del último intento, y el botón «Reenviar» / «Volver a intentar». Los reenvíos
  quedan en el historial del pedido (con el usuario) y en la auditoría
  (`pedido_correo_reenviado`: número, destino y resultado, sin direcciones). No se reenvía
  «Recibimos tu pedido» de un pedido cancelado o vencido.
- **Responder por correo:** enlace `mailto:` con el destinatario, el asunto «Tu pedido ARZ-… en
  Arzú» y un saludo. WhatsApp queda como opción secundaria.
- **Avisar el costo por correo:** después de cotizar el envío, abre el correo con el costo y el
  total.

Requiere el permiso `pedidos` (rol dueña). Usa el mismo CSRF y control de origen que el resto del
panel.

## Modos (variable `CORREO_MODO`)

| Modo | Qué hace | Cuándo |
|---|---|---|
| `gmail` | Envía con la Gmail API (HTTPS + OAuth2). | Producción, con las credenciales cargadas. |
| `simulado` | No envía nada: guarda cada correo como archivo `.eml` en `CORREO_LOCAL_DIR` (por defecto `correo_local/`, ignorada por Git). | Desarrollo local. |
| `prueba` | No envía nada: los guarda en memoria. | Pruebas automáticas. |
| `desactivado` | No genera nada; el pedido queda «sin configurar». | Si se quiere apagar el correo. |

Sin valor: `simulado` en desarrollo; en producción, `gmail` si están todas las credenciales y
`desactivado` si falta alguna.

## Cómo probar los correos en local

1. No hace falta configurar nada: en desarrollo el modo por defecto es `simulado`.
2. Levantar la tienda y hacer una compra en `/checkout`.
3. Los dos correos aparecen en `correo_local/` como `Recibimos_tu_pedido_ARZ-…eml` y
   `Nuevo_pedido_ARZ-…eml`. Se abren con cualquier programa de correo (Outlook, Thunderbird, Correo
   de Windows) para ver la versión HTML, o con un editor de texto.
4. En el panel, el pedido muestra «Generado en modo de prueba: no salió ningún correo real».
5. La carpeta contiene datos de pedidos de prueba: no se sube a Git (ya está en `.gitignore`).

Las pruebas automáticas (`pruebas/probar_entregas_correo.py`) usan el modo `prueba` y prueban la
Gmail API contra un servidor falso (`httpx.MockTransport`) con credenciales inventadas: no hay
ninguna conexión a Google.

## Variables de entorno para conectar Gmail (más adelante)

Se cargan **solo en el servidor** (en Render: *Environment*), nunca en Git, en la documentación
ni en el navegador:

| Variable | Qué es |
|---|---|
| `CORREO_MODO` | `gmail` (o vacío en producción). |
| `CORREO_REMITENTE` | La cuenta de Gmail de la tienda: envía los correos y recibe las respuestas. |
| `CORREO_NOMBRE` | Nombre que ve quien recibe el correo (por defecto «Arzú»). |
| `CORREO_TIENDA` | A dónde llega el aviso de pedido nuevo (por defecto, la misma cuenta). |
| `GMAIL_CLIENT_ID` | ID de cliente OAuth 2.0 del proyecto de Google Cloud. |
| `GMAIL_CLIENT_SECRET` | Secreto de ese cliente. |
| `GMAIL_REFRESH_TOKEN` | Token de actualización de la cuenta de la tienda, con el permiso `https://www.googleapis.com/auth/gmail.send`. |
| `SITIO_URL` | Dirección pública del sitio, para el enlace al pedido en el correo de la tienda. |

Pasos para cuando se decida conectar (no se hizo en esta etapa):

1. Crear un proyecto en Google Cloud con la cuenta de la tienda y habilitar la **Gmail API**.
2. Configurar la pantalla de consentimiento de OAuth y **publicar la app («En producción»)**. Si
   queda en modo «Testing», Google vence el refresh token a los 7 días y los correos dejan de salir.
3. Crear un cliente OAuth 2.0 y obtener el refresh token de la cuenta de la tienda con el permiso
   `gmail.send` (solo enviar: no da acceso a leer la casilla).
4. Cargar las variables en Render y hacer una compra de prueba.
5. Revisar las cuotas de la Gmail API del proyecto (cambiaron en mayo de 2026).

Cómo funciona por dentro: pide un token de acceso a `https://oauth2.googleapis.com/token` con el
refresh token, lo reutiliza hasta que vence y manda el mensaje a
`https://gmail.googleapis.com/gmail/v1/users/me/messages/send` (`raw` en base64url). Un 401 renueva
el token una vez. No usa SMTP: el plan gratuito de Render bloquea los puertos de correo.

## Pendiente para el despliegue en Render Free

- **Conectar Gmail** (pasos de arriba). Hasta entonces, en producción el correo queda «sin
  configurar» y la tienda tiene que escribir a mano desde el panel.
- **Probar un envío real** con la cuenta de la tienda y revisar que no caiga en spam (conviene que
  la primera respuesta de la tienda salga del mismo hilo).
- **Servidor dormido:** Render Free apaga el servicio después de 15 minutos sin visitas. Los
  correos se mandan en segundo plano después de responder la compra; si el servicio se apagara en
  ese momento, el correo quedaría «enviando» y el panel permite reintentarlo pasados 10 minutos.
  No hay reintento automático.
- **`SITIO_URL`** con la dirección pública definitiva, para que el enlace del correo de la tienda
  funcione.
- **`COSTO_ENVIO_MOTO`** con la tarifa vigente (o vacío para cotizar cada moto).
- **Reserva de 48 horas — revisar antes de publicar:** se mantiene por ahora. Con envíos a cotizar, la tienda tiene que cotizar y la
  persona pagar dentro de ese plazo. Si no alcanza, revisar `RESERVA_MINUTOS`.

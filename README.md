# TiendaArzú

Tienda en línea de accesorios hechos a mano: aros, pulseras, collares, anillos y tobilleras.
Incluye la tienda pública, un panel de administración propio y una API pequeña, sin
plataformas de e-commerce de terceros.

> **Estado:** en desarrollo. Hay un entorno de prueba (staging) publicado en Render, con la
> versión de `main` y una base de datos separada de la real. La tienda todavía no usa la base
> real. Ver [Despliegue](#despliegue).

## Funcionalidades

### Implementadas

**Tienda**
- Inicio, catálogo por categoría, detalle de cada pieza, «Nosotros» y «Contacto».
- Carrito y checkout sin crear cuenta, con tres formas de entrega: moto en Córdoba capital,
  retiro coordinado en Nueva Córdoba y envío a otra localidad (a cotizar).
- Stock reservado por pedido durante un plazo configurable; las reservas vencidas se liberan solas.
- Productos con un solo stock o con colores que tienen stock propio.

**Panel de administración** (`/admin`), con dos roles: dueña y editor
- Productos: alta, edición, borrador, publicación, archivo y restauración.
- Paleta de colores y stock por color.
- Biblioteca de fotos con papelera y control de dónde se usa cada foto.
- Pedidos: estados, entregas, costo de envío a cotizar y correos de cada pedido.
- Contenido editable: categorías, marca (lema y redes), portada (con borrador y vista previa),
  «Nosotros», «Contacto» y testimonios.
- Mi cuenta: cambio de contraseña y sesiones abiertas, que se pueden cerrar una por una.
- Actividad: registro de ingresos y cambios.

**API**
- Catálogo público (`/productos/`) y checkout (`/checkout/pedidos`).
- Pedidos con token (`/auth/login`), solo para cuentas con permiso de pedidos.

**Seguridad**
- Contraseñas con argon2, sesiones del panel con CSRF y límite de intentos de ingreso.
- Límite de pedidos por IP en el checkout.
- Cabeceras de seguridad y CSP en la tienda y en el panel.
- Tokens de la API revocables desde «Mi cuenta».
- La documentación interactiva de la API (`/docs`) solo existe en desarrollo.

### Pendientes o sin conectar

| Integración | Estado |
|---|---|
| Pago en línea | No existe. El pago se coordina a mano (transferencia y comprobante por correo). |
| Correo (Gmail API) | Preparado, sin conectar. En desarrollo los correos se simulan; en producción quedan «sin configurar» y se escriben a mano desde el panel. Ver [docs/correo.md](docs/correo.md). |
| Fotos en Cloudflare R2 | Preparado, sin conectar. En producción el panel todavía no permite subir fotos. Ver [docs/imagenes.md](docs/imagenes.md). |
| Base de datos real | El staging usa una base separada. El paso a la base real está descrito en [docs/despliegue.md](docs/despliegue.md). |

## Stack

- **Frontend:** HTML con plantillas **Jinja**, CSS y JavaScript puro, sin frameworks frontend
  (ni librerías de interfaz como React, Vue o Angular).
- **Backend:** **Python 3.15** con **FastAPI**.
- **Servidor:** **Uvicorn**.
- **Base de datos:** **MongoDB Atlas** con el cliente asíncrono de **pymongo**.
- **Pillow** (y `pillow-heif`) para procesar fotos, **argon2** para contraseñas y **JWT** para la API.
- Dependencias con **uv** (`pyproject.toml` y `uv.lock`); `requirements.txt` se genera desde el lock.
- Despliegue en **Render** (plan gratuito).

## Estructura

| Carpeta | Contenido |
|---|---|
| `main.py`, `config.py`, `database.py`, `security.py` | Arranque, configuración, conexión a MongoDB y seguridad de la API |
| `routers/` | Páginas de la tienda y API pública |
| `panel/` | Páginas y API del panel de administración |
| `servicios/` | Lógica: pedidos, productos, fotos, contenido, correo, accesos |
| `models/` | Modelos y validaciones (Pydantic) |
| `templates/`, `static/` | Plantillas, estilos, scripts y fotos de la tienda y del panel |
| `herramientas/` | Scripts de línea de comandos (cuentas del panel, migraciones, fotos) |
| `pruebas/` | Suites de pruebas |
| `docs/` | Documentación detallada |

## Ejecutar localmente

Requisitos: [uv](https://docs.astral.sh/uv/) y una base de MongoDB (por ejemplo, un cluster de
Atlas). uv instala la versión de Python indicada en `.python-version`.

```bash
uv sync                  # crea .venv con las dependencias de uv.lock
cp .env.example .env     # y completá los valores (ver abajo)
.venv/Scripts/python.exe -m uvicorn main:app --reload        # Windows
.venv/bin/python -m uvicorn main:app --reload                # Linux / macOS
```

La tienda queda en `http://127.0.0.1:8000` y el panel en `http://127.0.0.1:8000/admin`.

Para crear la primera cuenta del panel (la contraseña se escribe por teclado y se guarda solo su hash):

```bash
.venv/Scripts/python.exe herramientas/admin.py crear
```

> **`mi_tienda` es la base de datos real.** Para desarrollar usá siempre otra base en
> `MONGODB_DB`. Las herramientas muestran la base de destino antes de escribir y, si es
> `mi_tienda`, piden confirmarlo.

En desarrollo los correos se guardan como archivos en `correo_local/` y las fotos subidas en
`media_local/` (las dos carpetas están ignoradas por Git).

## Variables de entorno

Se definen en `.env` (nunca se sube a Git). Todas están listadas y explicadas en
[`.env.example`](.env.example).

| Variable | Obligatoria | Para qué |
|---|---|---|
| `MONGODB_URL` | Sí | Conexión a MongoDB (incluye usuario y contraseña de la base) |
| `MONGODB_DB` | Sí | Nombre de la base. No hay valor por defecto: si falta, la aplicación no arranca |
| `SECRET_KEY` | Sí | Firma los tokens de la API y la huella de IP del límite de pedidos |

Las demás son opcionales y tienen valores por defecto: plazos de reserva, sesiones, límites,
entregas, fotos, correo (`GMAIL_*`) y R2 (`R2_*`). Las de producción están descritas en
[docs/despliegue.md](docs/despliegue.md).

## Pruebas

Son 10 suites independientes, en `pruebas/`. Cada una se ejecuta sola:

```bash
.venv/Scripts/python.exe pruebas/probar_checkout.py
```

Suites: `probar_pedidos`, `probar_checkout`, `probar_seguridad`, `probar_panel_acceso`,
`probar_panel_medios`, `probar_panel_productos`, `probar_panel_variantes`, `probar_panel_pedidos`,
`probar_entregas_correo` y `probar_contenido`.

> **Las pruebas necesitan una conexión real a MongoDB.** Usan el `MONGODB_URL` del `.env`. Cada
> suite crea su propia base descartable (`arzu_pruebas_<código>`) en ese cluster, la borra al
> terminar (también si una prueba falla) y comprueba que la base real no haya cambiado.
>
> **Nunca las ejecutes contra `mi_tienda`** ni cambies el nombre de la base que usan. No necesitan
> ni deben usar datos reales: los productos, cuentas y pedidos que crean son inventados, los
> correos se simulan y las fotos van a una carpeta temporal.

## Despliegue

- **Staging:** publicado en Render (plan gratuito) desde la rama `despliegue/render-free`, con una
  base separada de la real (`arzu_staging`). La configuración está en `render.yaml`.
- **Versión publicada:** la de `main`. `despliegue/render-free` se adelanta hasta `main` solo
  agregando commits, y cada despliegue se lanza a mano desde Render.
- **Pruebas en staging (31/12/2026):** ingreso y cierre de sesión del panel, compras de prueba,
  gestión de pedidos, publicación de Nosotros, registro de ingresos fallidos y avisos de Gmail y R2
  sin conectar funcionan. Falta confirmar que la IP registrada sea la real de quien visita (hay un
  proxy de Cloudflare delante de Render). Detalle en [docs/despliegue.md](docs/despliegue.md).
- **Limitaciones del plan gratuito:** el disco se borra en cada despliegue (por eso las fotos de
  producción van a R2 y el correo no se simula), el servicio se duerme tras 15 minutos sin visitas
  y no hay consola para correr comandos.

Los pasos, las variables de producción y el paso a la base real están en
[docs/despliegue.md](docs/despliegue.md).

## Documentación

| Documento | Qué cubre |
|---|---|
| [docs/despliegue.md](docs/despliegue.md) | Render, variables de producción, proxy, limitaciones y dependencias |
| [docs/checkout.md](docs/checkout.md) | Recorrido de compra, formas de entrega y cálculo del total |
| [docs/pedidos.md](docs/pedidos.md) | Estados, stock, reservas, API y panel de pedidos |
| [docs/correo.md](docs/correo.md) | Correos de los pedidos, modos y conexión con Gmail |
| [docs/productos.md](docs/productos.md) | Gestión de productos, estados, permisos y API |
| [docs/sistema-colores-variantes.md](docs/sistema-colores-variantes.md) | Colores con stock propio y paleta |
| [docs/imagenes.md](docs/imagenes.md) | Biblioteca de fotos, papelera, almacenamiento y R2 |
| [docs/contenido.md](docs/contenido.md) | Contenido editable desde el panel |
| [docs/guia-fotos.md](docs/guia-fotos.md) | Cómo sacar y preparar las fotos de producto |

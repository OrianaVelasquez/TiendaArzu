# Despliegue en Render (plan gratuito)

Cómo publicar la tienda en Render Free. La configuración está en `render.yaml` (un *Blueprint* de
Render) y declara **dos servicios**: `tiendaarzu` y `tiendaarzu-staging` (ver «Dos servicios»).
Este documento describe el primer despliegue, contra una base de staging, cómo actualizar cada
servicio y el paso posterior a la base real.

## Estado actual

- **`tiendaarzu`** publicado en `https://tiendaarzu.onrender.com`, desde la rama
  `despliegue/render-free`. **Todavía no es producción:** sigue usando la base `arzu_staging` y
  los buckets de staging. Se convierte en producción en la etapa 3 (ver «Dos servicios»).
- **`tiendaarzu-staging`** declarado en `render.yaml`, desde la rama `main`. **Todavía no existe en
  Render:** se crea al sincronizar el Blueprint (etapa 1, ver «Crear el servicio de staging»).
- **Validado en `tiendaarzu`, con la configuración de staging:** MongoDB (`arzu_staging`),
  Cloudflare R2 (buckets de staging) y Gmail.
- **La base real (`mi_tienda`) no se usa todavía.** Ver «Paso a la base real».

## Dos servicios

| | `tiendaarzu` | `tiendaarzu-staging` |
|---|---|---|
| Rama | `despliegue/render-free` | `main` |
| Dirección | `https://tiendaarzu.onrender.com` | La que asigne Render (por ejemplo `https://tiendaarzu-staging.onrender.com`) |
| Papel | Producción desde la etapa 3; hasta entonces, staging | Staging |
| `MONGODB_DB` | `arzu_staging` hoy (fijada en `render.yaml`); `mi_tienda` desde la etapa 3 | `arzu_staging` (fijada en `render.yaml`) |
| `R2_BUCKET` / `R2_BUCKET_PRIVADO` | Los de staging, cargados en el panel (`sync: false`); desde la etapa 3, `tiendaarzu-media` / `tiendaarzu-media-privado` fijados en `render.yaml` | `tiendaarzu-media-staging` / `tiendaarzu-media-staging-privado` (fijados en `render.yaml`) |
| Plan, build, start, despliegue automático | Free, los mismos comandos, apagado | Free, los mismos comandos, apagado |

**Las variables `sync: false` son de cada servicio.** Render las pide al crear cada servicio y las
guarda en el panel de ese servicio (*Environment*). Cargar o cambiar una en `tiendaarzu-staging` no
cambia nada en `tiendaarzu`, ni al revés. Son independientes aunque tengan el mismo nombre: hay que
cargar cada una en los dos servicios, con el valor de su entorno.

**Para que no compartan nada por accidente:**

- La base y los buckets de staging están **fijados** en `render.yaml` para `tiendaarzu-staging`: un
  error ahí se ve en la revisión del commit, no queda escondido en el panel.
- Cada servicio usa **sus propias credenciales**: un usuario de Atlas con permiso solo sobre su base,
  un token de R2 limitado a sus dos buckets, su `SECRET_KEY` y su `GMAIL_REFRESH_TOKEN`. Si se pega
  una credencial del otro entorno, la operación falla por permisos en lugar de escribir donde no
  corresponde. Solo pueden repetirse `R2_ACCOUNT_ID` y el cliente OAuth de Google
  (`GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET`), que no autorizan nada por sí solos.
- En `tiendaarzu-staging`, `CORREO_TIENDA` conviene que sea una casilla de pruebas.
- Los dos servicios generan las claves de R2 con el mismo prefijo (`prod/…`, porque en Render los
  dos cuentan como producción): solo los buckets separan las fotos de uno y otro.

**Ramas y promoción:** lo que se integra en `main` se despliega primero en `tiendaarzu-staging`
(a mano). Recién después de validarlo se adelanta `despliegue/render-free` hasta `main`, solo
agregando commits, y se despliega `tiendaarzu` (ver «Actualizar los servicios»).

**Etapas de la separación:**

1. **Etapa 1 (esta):** `render.yaml` declara `tiendaarzu-staging`; `tiendaarzu` no cambia de
   comportamiento ni de variables (solo se escribe su rama, que es la misma que usa).
2. **Etapa 2:** preparar los recursos de producción (usuario de Atlas para `mi_tienda`, buckets y
   token de R2 de producción, refresh token de Gmail, `SECRET_KEY` nueva, respaldo de `mi_tienda`,
   cuenta de la dueña).
3. **Etapa 3:** convertir `tiendaarzu` en producción (ver «Paso a la base real»).

## Qué hay en el repositorio

| Archivo | Para qué |
|---|---|
| `render.yaml` | Los dos servicios web: plan, rama, comandos y variables de entorno (sin valores secretos). |
| `.python-version` | La versión de Python que usa Render. |
| `requirements.txt` | Las dependencias. Se genera desde `uv.lock` (ver «Dependencias»). |
| `.env.example` | Todas las variables, con su explicación y sin valores. |

- **Build:** `pip install -r requirements.txt`
- **Start:** `uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers`, con la variable
  `FORWARDED_ALLOW_IPS` (ver «Proxy de Render»).
- **Despliegue automático apagado** (`autoDeployTrigger: "off"`): un push no publica nada; cada
  despliegue se lanza a mano desde Render («Manual Deploy»).

## Antes de crear el servicio

1. **El código tiene que estar en GitHub.** Render despliega desde una rama del repositorio
   remoto: `despliegue/render-free` para `tiendaarzu` y `main` para `tiendaarzu-staging` (ver
   «Actualizar los servicios»).
2. **Base de staging en Atlas.** El primer despliegue usa la base `arzu_staging`, separada de la
   real (`render.yaml` la fija en `MONGODB_DB`). Conviene un usuario de Atlas propio para Render,
   con permiso de lectura y escritura **solo** sobre esa base.
3. **Acceso de red en Atlas.** Render Free no tiene una IP de salida propia. En *Network Access*
   hay que permitir los rangos de salida de la región del servicio (Render los informa en el panel
   del servicio, como direcciones IP de salida) o, si no, `0.0.0.0/0`. En ese último caso la
   protección queda en la contraseña del usuario de Atlas: larga, única y con permisos mínimos.
4. **Una `SECRET_KEY` nueva**, distinta de la de desarrollo. Se genera en la computadora propia y
   se pega directamente en Render, sin guardarla en ningún archivo:
   `.venv/Scripts/python.exe -c "import secrets; print(secrets.token_hex(32))"`
5. **Una cuenta del panel en la base de staging.** Render Free no ofrece consola, así que se crea
   desde la computadora propia, apuntando a la base de staging solo durante ese comando (las
   variables de la terminal tienen prioridad sobre `.env`):

   ```bash
   # Git Bash
   MONGODB_DB=arzu_staging .venv/Scripts/python.exe herramientas/admin.py crear
   ```

   ```powershell
   # PowerShell (la variable vale solo para esa ventana; cerrarla al terminar)
   $env:MONGODB_DB = "arzu_staging"; .venv/Scripts/python.exe herramientas/admin.py crear
   ```

   Requiere que `MONGODB_URL` del `.env` local apunte al mismo clúster de Atlas. La contraseña se
   escribe por teclado y no se guarda en ningún lado.

## Crear el servicio en Render

1. En Render: **New → Blueprint**, elegir el repositorio y la rama a desplegar.
2. Render lee `render.yaml` y pide las variables marcadas `sync: false`. Completar las
   obligatorias (abajo); las de Gmail y R2 se pueden dejar vacías.
3. Crear el Blueprint y lanzar el despliegue a mano.
4. Hacer las comprobaciones de «Después del primer despliegue».

Las variables `sync: false` Render las pide **solo al crear el Blueprint**; en cada actualización
posterior las ignora y conserva lo que se cargó en el panel. Para agregarlas o cambiarlas después:
panel del servicio → *Environment*.

Las variables con valor en `render.yaml` (`MONGODB_DB`, `FORWARDED_ALLOW_IPS` y, en
`tiendaarzu-staging`, `R2_BUCKET` y `R2_BUCKET_PRIVADO`) las fija el archivo: se cambian con un
commit revisado, no desde el panel.

## Crear el servicio de staging

El Blueprint lee `render.yaml` desde **su** rama (`despliegue/render-free`): el servicio nuevo
aparece en Render recién cuando esa rama incluye el cambio.

1. Integrar el cambio de `render.yaml` en `main` (Pull Request revisado) y adelantar
   `despliegue/render-free` hasta `main` (pasos 2 y 3 de «Actualizar los servicios»).
2. En Render, **sincronizar el Blueprint**. Render crea `tiendaarzu-staging` y pide sus variables
   `sync: false`. Cargar las de staging: un usuario de Atlas con permiso solo sobre `arzu_staging`,
   el token de R2 limitado a los buckets de staging, una `SECRET_KEY` propia, su `SITIO_URL`, y
   Gmail con `CORREO_TIENDA` apuntando a una casilla de pruebas.
3. Comprobar en la sincronización que `tiendaarzu` **no** figure con cambios de variables: su
   entrada no cambió salvo el campo `branch`, que es la misma rama que ya usa.
4. **Manual Deploy** de `tiendaarzu-staging` y las comprobaciones de «Después del primer
   despliegue», con la cuenta del panel de `arzu_staging` (es la misma base, así que la cuenta ya
   existe).

Mientras dure la etapa 1, los dos servicios usan la base y los buckets de staging: los cambios de
uno se ven en el otro. Es esperable y se termina en la etapa 3.

## Actualizar los servicios

`tiendaarzu-staging` despliega `main`. `tiendaarzu` despliega `despliegue/render-free`, que se
adelanta hasta `main` solo después de validar staging. Para publicar una versión nueva, sin tocar
la configuración de Render:

1. Integrar los cambios en `main` (por un Pull Request revisado) y desplegar `tiendaarzu-staging`
   (**Manual Deploy → Deploy latest commit**). Validarlo.
2. Comprobar que `despliegue/render-free` no tenga commits propios:
   `git fetch origin` y `git log --oneline origin/main..origin/despliegue/render-free` (no debe
   mostrar nada).
3. Adelantar la rama hasta `main`, solo agregando commits (sin `--force`: si la rama hubiera
   divergido, Git rechaza el push):
   `git push origin origin/main:refs/heads/despliegue/render-free`
4. Con el despliegue automático apagado, el push no publica nada. En Render, en `tiendaarzu`:
   **Manual Deploy → Deploy latest commit**, y comprobar que el despliegue muestre el commit
   esperado.
5. Hacer las comprobaciones de «Después del primer despliegue».

Si el Blueprint relee `render.yaml` después del push, aplica lo que cambió en el archivo; las
variables `sync: false` conservan lo cargado en el panel. Antes de adelantar la rama, revisar con
`git diff origin/despliegue/render-free origin/main -- render.yaml` si cambió algo del servicio.

**Volver atrás:** desplegar desde Render un despliegue o commit anterior. La rama no se reescribe y
la base de datos no se toca.

## Variables de entorno

**Obligatorias para iniciar** (sin ellas el servidor no arranca):

| Variable | Qué es |
|---|---|
| `MONGODB_URL` | Conexión a Atlas, con el usuario de Render. Secreta. |
| `SECRET_KEY` | Secreta. Firma los tokens de la API (`/auth/login`, `security.py`) y la huella de la IP del límite de pedidos (`servicios/limites.py`). **No** interviene en las sesiones del panel: son un token al azar guardado como hash en la base, así que cambiarla no cierra esas sesiones (sí invalida los tokens de la API y reinicia los contadores del límite). |
| `MONGODB_DB` | Fijada en `render.yaml`: `arzu_staging`. Desde la etapa F no hay base por defecto: si falta o está vacía, el servidor se detiene al arrancar con el error «Falta la variable MONGODB_DB» en vez de usar `mi_tienda`. Lo mismo en la computadora propia (va en `.env`). |

**Necesaria para confiar en el proxy configurado:**

| Variable | Qué es |
|---|---|
| `FORWARDED_ALLOW_IPS` | Fijada en `render.yaml`. Sin ella el servidor arranca igual, pero uvicorn solo confía en `127.0.0.1` y `::1`: no toma la IP de quien visita y todas las visitas quedan con la IP del proxy. Ver «Proxy de Render». |

**Recomendadas:**

| Variable | Qué es |
|---|---|
| `SITIO_URL` | Dirección pública, por ejemplo `https://tiendaarzu.onrender.com`. Sin ella, el correo a la tienda muestra la ruta del pedido sin el dominio. |
| `COSTO_ENVIO_MOTO` | Tarifa fija de la moto en pesos enteros. Vacía: la moto queda «a cotizar». |

**Gmail** (vacías: los pedidos se guardan y el correo queda «sin configurar»): `CORREO_MODO`,
`CORREO_REMITENTE`, `CORREO_NOMBRE`, `CORREO_TIENDA`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`,
`GMAIL_REFRESH_TOKEN`. Ver `docs/correo.md`.

**R2** (vacías: no se pueden subir fotos desde el panel): `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `R2_BUCKET_PRIVADO`, `MEDIA_BASE_URL`. Ver `docs/imagenes.md`.

**Opcionales** (tienen valores por defecto; ver `.env.example`): `RESERVA_MINUTOS`,
`RESERVA_AVISO_HORAS`, `STOCK_BAJO`, `TIENDA_ID`, `SESION_HORAS`, `SESION_INACTIVIDAD_MINUTOS`,
`LOGIN_INTENTOS_USUARIO`, `LOGIN_INTENTOS_IP`, `LOGIN_VENTANA_MINUTOS`,
`INTERVALO_LIMPIEZA_SEGUNDOS`, `IMAGEN_MAX_MB`, `IMAGEN_LOTE`, `IMAGEN_MAX_MEGAPIXELES`,
`SUBIDAS_POR_HORA`, `PAPELERA_DIAS`, `PEDIDOS_POR_IP_15_MIN`, `PEDIDOS_POR_IP_DIA` (límite de
pedidos del checkout; ver `docs/pedidos.md`), `MONGODB_ESPERA_MS` (cuánto se espera a MongoDB
antes de darse por vencido: 5000 por defecto, entre 1000 y 60000; con Atlas caído, las páginas
aparecen con el contenido por defecto en ese tiempo en lugar de 30 s).

**No definir en Render:**

- `ENTORNO`: la tienda detecta la producción sola (Render define `RENDER`).
- `ALMACENAMIENTO`: en producción vale `r2`; el disco local nunca se usa.
- `COOKIE_SEGURA`: por defecto la cookie del panel viaja solo por HTTPS.
- `CORREO_LOCAL_DIR`, `MEDIA_LOCAL_DIR`: son solo para desarrollo.

## Proxy de Render y la IP de quien visita

Render recibe las visitas en su propio proxy y se las pasa a la aplicación. La aplicación ve la IP
del proxy, no la de quien visita; la real llega en la cabecera `X-Forwarded-For`. El panel usa esa
IP en el límite de ingresos fallidos por IP (`LOGIN_INTENTOS_IP`), en el límite de subidas de fotos,
en el límite de pedidos del checkout (`PEDIDOS_POR_IP_*`) y en la auditoría.

**Por qué no `--forwarded-allow-ips="*"`.** Con `*`, uvicorn toma la **primera** dirección de
`X-Forwarded-For`. Los proxies **agregan** su entrada al final y no borran lo que mandó el
visitante, así que la primera dirección la puede escribir cualquiera: alcanzaría con mandar una
cabecera inventada para esquivar el límite por IP o para dejar una IP falsa en la auditoría.

**Lo que se configuró.** `FORWARDED_ALLOW_IPS` lista las redes configuradas como confiables:
solo direcciones locales y privadas (`127.0.0.1`, `::1`, `10.0.0.0/8`, `172.16.0.0/12`,
`192.168.0.0/16`, `fc00::/7`). Render no documenta oficialmente desde qué direcciones se conecta
su proxy: que esta lista sea compatible con su infraestructura se verifica en el primer despliegue
(ver más abajo). Con esa lista, uvicorn (0.56):

1. Solo lee las cabeceras si la conexión viene de una de esas redes. Una conexión desde cualquier
   otra dirección no puede inyectar nada: se registra la dirección de la conexión.
2. Recorre `X-Forwarded-For` **de derecha a izquierda** y se queda con la primera dirección que no
   es de esa lista, que es la que agregó el proxy. Lo que el visitante escriba a la izquierda se
   ignora.

Comprobado con el middleware real de uvicorn: una visita con la cabecera falsificada
`1.2.3.4, 203.0.113.7` queda registrada como `203.0.113.7`; con `*` habría quedado `1.2.3.4`.

**Lo que no se puede asegurar sin desplegar.** Render no documenta oficialmente cómo arma
`X-Forwarded-For` ni desde qué direcciones se conecta su proxy. Por eso hay que verificarlo en el
primer despliegue:

1. Ingresar al panel con una contraseña incorrecta, una vez.
2. En el panel, abrir la actividad y ver la IP del «Intento de ingreso fallido».
3. Compararla con la IP pública propia (la que muestra cualquier sitio de «cuál es mi IP»).

- **Coincide:** la lista es compatible; no hay que cambiar nada.
- **Aparece una dirección que no es la propia y que está fuera de las redes de la lista** (por
  ejemplo, una interna de otro rango como `100.64.…`, o una pública de Render o de Cloudflare):
  hay dos causas posibles, y en las dos el resultado no es inseguro (nadie puede falsificar su IP),
  pero el límite por IP queda compartido por todas las visitas.
  - **El proxy se conecta desde una dirección fuera de `FORWARDED_ALLOW_IPS`.** uvicorn no confía
    en esa conexión, ignora las cabeceras y registra la dirección del proxy. Para saberlo, repetir
    el intento varias veces: si la dirección registrada es siempre la misma o de un mismo rango,
    es la del proxy. Consultar a Render qué rangos usa su proxy y, solo si lo confirma, agregarlos
    a la lista (un commit revisado de `render.yaml`).
  - **Hay otro proxy público en el medio** (por ejemplo, el de Cloudflare delante del de Render).
    uvicorn confía en la conexión, pero la primera dirección no confiable desde la derecha es la de
    ese proxy. Consultar al soporte de Render antes de cambiar nada.

Una dirección local o privada de la lista (`127.…`, `10.…`, `172.16.…` a `172.31.…`, `192.168.…`)
no puede aparecer como IP de la visita mientras Render agregue la dirección pública de quien
visita: uvicorn nunca devuelve una dirección confiable si hay una que no lo es a su derecha.

En ningún caso se debe pasar a `*`. Mientras la IP no sea la real, el límite **por usuario**
(`LOGIN_INTENTOS_USUARIO`, 5 fallos en 15 minutos) sigue protegiendo cada cuenta. El riesgo que
queda es que alguien con muchos intentos fallidos agote el límite por IP compartido y bloquee el
ingreso al panel durante la ventana de 15 minutos.

## Limitaciones del plan gratuito

- **Disco efímero.** Todo lo que se escriba en el disco se pierde en cada despliegue o reinicio.
  Por eso en producción las fotos nunca se guardan en disco (solo en R2) y el correo nunca es
  «simulado». `static/` viaja con el código y no se pierde.
- **Servicio dormido.** Después de 15 minutos sin visitas, Render apaga el servicio; la primera
  visita siguiente espera a que arranque. Mientras duerme:
  - el vencimiento de reservas se pausa y se pone al día al despertar (una reserva puede vencer
    un poco más tarde, pero se procesa una sola vez);
  - si un correo quedó a medio enviar, queda «enviando» y se puede reintentar desde el panel a
    los 10 minutos. No hay reintento automático.
- **Sin consola ni comandos previos al despliegue.** Las herramientas de `herramientas/` se corren
  desde la computadora propia, apuntando a la base que corresponda. Antes de hacer nada muestran
  la base y el servidor de destino; si la base es `mi_tienda`, piden escribir `mi_tienda` para
  confirmar (cualquier otra respuesta cancela sin cambios). Los modos que solo muestran (por
  ejemplo `migrar_pedidos.py` sin `--aplicar`) informan el destino sin pedir confirmación.
- **Varios procesos o reinicios.** Los límites (ingresos, subidas, pedidos) se cuentan en MongoDB,
  no en la memoria del proceso: siguen valiendo después de un reinicio o de que el servicio
  duerma.
- **Memoria limitada.** Procesar fotos grandes consume mucha memoria. Al conectar R2 hay que probar
  subidas de fotos grandes y, si el servicio se reinicia, bajar `IMAGEN_MAX_MEGAPIXELES`.
- **Registros.** Render guarda los registros por un tiempo limitado. Los pedidos y la auditoría
  están en MongoDB y no se pierden.

## Gmail

Sin credenciales, los pedidos se guardan normalmente, el correo queda «sin configurar» y el panel
lo marca para responder a mano. Para conectarlo: `docs/correo.md` (permiso `gmail.send`, app de
Google publicada «En producción», `CORREO_REMITENTE` igual a la cuenta que autorizó el token).
Después de cargar las variables, Render reinicia el servicio y el nuevo modo se aplica.

## Fotos y R2

Sin R2, el panel muestra que el almacenamiento no está disponible y no deja subir fotos. La tienda
sigue mostrando las fotos de `static/fotos/` que están en el repositorio. Para conectar R2 (instalar
`boto3`, crear los buckets, el token y el dominio público): `docs/imagenes.md`. Recién con R2
conectado se puede hacer la etapa de importación de fotos (`static/fotos/` a la biblioteca).

Lo mismo vale para el contenido editable (`docs/contenido.md`): sin R2 se pueden editar todos los
textos, pero en las fotos solo se elige entre las que ya estén en la biblioteca; mientras tanto se
muestran las originales de `static/fotos/`.

Las fotos de `static/fotos/` que el `.gitignore` marca como «no usadas» no se suben: en Render no
existen. Antes de pasar a la base real hay que confirmar que ningún producto de esa base apunta a
una de ellas.

## Después del primer despliegue (staging)

1. El build usa la versión de `.python-version` y termina sin errores.
2. La tienda carga en el teléfono y en la computadora.
3. Una compra de prueba crea el pedido; sin Gmail, el correo queda «sin configurar».
   `POST /pedidos/` responde 410 (retirada en la etapa F).
4. Ingreso al panel con la cuenta de staging; verificación de la IP (ver «Proxy de Render»).
5. El panel no deja subir fotos y explica por qué.
6. Las direcciones `http://` redirigen o responden por `https://` y la cookie del panel funciona.
7. En producción, `/docs`, `/redoc` y `/openapi.json` responden 404 y `GET /pedidos/` sin token
   responde 401.
8. Las páginas de la tienda llegan con `Content-Security-Policy`, `X-Frame-Options: DENY`,
   `X-Content-Type-Options: nosniff`, `Referrer-Policy` y `Permissions-Policy`.
9. Un cambio publicado desde el panel (portada o Nosotros) aparece en la tienda en 30 segundos
   como máximo.

### Resultado del 31/12/2026 (versión `cb48864`)

Pruebas manuales en el panel y la tienda de staging, todas satisfactorias:

- Ingreso al panel con la cuenta de staging.
- Compras de prueba desde la tienda y gestión completa de esos pedidos desde el panel.
- Publicación de cambios en Nosotros: el cambio se ve en la tienda.
- Cierre de sesión, nuevo ingreso y cookie del panel que se mantiene al navegar.
- Los ingresos fallidos quedan registrados en la actividad del panel.
- La subida de fotos está bloqueada, con el aviso de que falta conectar R2.
- El correo de los pedidos figura como no conectado; no se envió ningún correo.

Comprobado desde afuera (sin sesión):

- Tienda, Nosotros, productos, contacto, carrito y el ingreso al panel responden 200; todos los
  archivos que pide la portada (estilos, scripts, fotos) responden 200.
- `http://` redirige a `https://` (301).
- `/docs`, `/redoc` y `/openapi.json` responden 404, `GET /pedidos/` 401 y `POST /pedidos/` 410.
- Las cinco cabeceras de seguridad están presentes.
- Las respuestas llegan con `Server: cloudflare`: hay un proxy de Cloudflare delante del de
  Render.

Pendientes:

- **IP de quien visita.** Que el ingreso fallido quede registrado no confirma que la IP anotada
  sea la real: con Cloudflare delante de Render puede ser la de un proxy. Falta compararla con la
  IP pública propia, como indica «Proxy de Render» (punto 4), y no cambiar `FORWARDED_ALLOW_IPS`
  sin confirmar con Render qué rangos usa.
- **Gmail y R2** siguen sin conectar (ver «Gmail» y «Fotos y R2»).

Staging sigue usando `arzu_staging`; la base real `mi_tienda` no se usa ni se modifica.

## Paso a la base real

Es la etapa 3 de «Dos servicios»: se hace en `tiendaarzu`, nunca en `tiendaarzu-staging`. Solo
cuando staging funcione, y como un cambio deliberado:

1. Confirmar que los productos de `mi_tienda` solo usan fotos que están en el repositorio.
2. Confirmar que existe la cuenta de la dueña en `mi_tienda` (o crearla con
   `herramientas/admin.py`, apuntando a esa base).
3. En la entrada de `tiendaarzu` de `render.yaml`, en un commit revisado: `MONGODB_DB` a
   `mi_tienda` y `R2_BUCKET` / `R2_BUCKET_PRIVADO` fijados con los buckets de producción. En el
   panel de `tiendaarzu`, reemplazar sus variables `sync: false` por las de producción: un usuario
   de Atlas con permiso solo sobre `mi_tienda`, el token de R2 de producción, su `MEDIA_BASE_URL`,
   una `SECRET_KEY` nueva y su refresh token de Gmail.
4. Al arrancar, el servidor crea en `mi_tienda` los índices que falten. No modifica ni borra
   documentos (ver `docs/pedidos.md` y `docs/productos.md`).
5. Revisar `RESERVA_MINUTOS` (48 horas por defecto: decisión pendiente antes de publicar).

## Dependencias

`pyproject.toml` declara las dependencias directas y `uv.lock` fija todas las versiones.
`requirements.txt`, el que usa Render, se genera desde el lock, sin cambiar versiones:

```bash
uv lock --offline
uv export --format requirements-txt --no-hashes --no-dev --no-emit-project --frozen --offline --output-file requirements.txt
```

Después de cambiar una dependencia, regenerar los dos y commitearlos juntos.

## Desarrollo local

Nada de esto cambia el trabajo en la computadora propia: sin la variable `RENDER`, la tienda está
en modo desarrollo, el correo es «simulado» y las fotos se guardan en `media_local/`.

# Imágenes: biblioteca de fotos del panel

Este documento explica cómo funciona la biblioteca de imágenes desde la etapa C. El código está en
`servicios/imagenes.py` (procesamiento), `servicios/almacenamiento.py` (dónde se guardan los archivos),
`servicios/medios.py` (la colección `medios` y sus reglas), `panel/api.py` (rutas `/admin/api/medios…`),
`panel/paginas.py` (pantallas) y `routers/medios.py` (archivos locales en `/media/`).

## Qué pasa al subir una foto

1. El panel manda el archivo tal cual (cuerpo `application/octet-stream`, nombre en el encabezado
   `X-Nombre-Archivo`). No se usa multipart.
2. El servidor revisa, en este orden: sesión, permiso `imagenes`, CSRF y origen; que el almacenamiento
   esté disponible; el límite de subidas por hora; y el tamaño (10 MB), mientras recibe el archivo.
3. `imagenes.procesar()`:
   - reconoce el formato por el contenido, no por la extensión: JPEG, PNG, WebP o HEIC/HEIF;
   - rechaza imágenes animadas, dañadas, vacías o de más de 40 megapíxeles;
   - endereza según la orientación EXIF y convierte a sRGB;
   - arma una copia limpia, **sin ningún metadato** (ubicación, celular, fecha);
   - genera WebP de 640, 1280 y 1920 px de ancho, solo los que no agrandan la foto, más el ancho
     original si es menor de 1920;
   - genera una **copia maestra** WebP de hasta 4000 px de lado, calidad 92, que no es pública.
4. Si la misma foto (mismo SHA-256 del archivo original) ya está en la biblioteca, no se duplica:
   se devuelve la existente (respuesta 200 en vez de 201).

Una foto de celular de 12 MP tarda unos 4 segundos en esta máquina. Se procesan como máximo 2 a la vez,
y el panel sube los lotes de a una foto por vez.

## Dónde se guardan los archivos

| `ALMACENAMIENTO` | Uso | Comportamiento |
|---|---|---|
| `local` | Desarrollo y pruebas | Carpeta `MEDIA_LOCAL_DIR` (por defecto `media_local/`, ignorada por Git), con `publico/` y `privado/`. Las públicas se sirven en `/media/…`; la maestra nunca. |
| `r2` | Producción | Cloudflare R2, con un bucket público (`R2_BUCKET`) y uno privado para las maestras (`R2_BUCKET_PRIVADO`). **Todavía no está conectado.** |
| otro valor | — | No disponible. |

Si no se define, `ALMACENAMIENTO` vale `r2` en producción y `local` en el resto. Se considera producción
si `ENTORNO=produccion` o si existe la variable `RENDER`.

**En producción, el almacenamiento local nunca se usa**: el disco de Render se borra en cada despliegue.
Mientras R2 no esté conectado, el panel muestra «Por ahora no se pueden subir fotos.» y la API responde
503. Todo lo demás (ver, buscar, editar descripciones) sigue funcionando.

### Claves de los archivos

```
{entorno}/{tienda}/{AAAA}/{MM}/{id del medio}/v{versión}-{ancho}.webp
{entorno}/{tienda}/{AAAA}/{MM}/{id del medio}/v{versión}-maestra.webp
```

Las claves no se reutilizan: al reemplazar una foto sube la versión. Por eso se pueden servir con caché
larga (`immutable`). `CLAVE_VALIDA` rechaza cualquier otra forma, y `Local` además comprueba que la ruta
quede dentro de su carpeta.

### Conectar R2 (pendiente)

El adaptador `R2` está escrito pero **no se probó contra R2 real**. Para conectarlo:

1. Activar R2 en Cloudflare y crear los dos buckets: uno público, con dominio propio, y uno privado.
2. Crear un token de API con permiso de lectura y escritura solo sobre esos dos buckets.
3. Instalar la biblioteca: `uv add boto3` y regenerar `requirements.txt`.
4. Completar en Render `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`,
   `R2_BUCKET_PRIVADO` y `MEDIA_BASE_URL` (con `https://`). La CSP del panel suma ese origen sola.
5. Probar subida, reemplazo y borrado en un bucket de prueba antes de usar el real.

Mientras falte algo, el panel explica qué falta («falta instalar su biblioteca» o «falta su
configuración»), sin mostrar valores.

## La colección `medios`

| Campo | Para qué sirve |
|---|---|
| `tienda_id` | Tienda a la que pertenece. Todas las búsquedas filtran por ella. |
| `nombre`, `alt` | Nombre visible (máximo 120) y texto alternativo (máximo 250). |
| `sha256` | Huella del archivo original. Índice único con `tienda_id`: evita duplicados. |
| `ancho`, `alto`, `formato_original`, `bytes_original` | Datos de la foto original. |
| `version` | Sube con cada reemplazo; el panel la manda para evitar pisar cambios ajenos. |
| `tamanos` | `[{ancho, alto, bytes, clave}]` de las versiones públicas. |
| `maestra` | `{clave, ancho, alto, bytes}` de la copia privada. |
| `versiones_anteriores` | Archivos de versiones reemplazadas; se borran a los 30 días. |
| `estado` | `activo`, `papelera` o `borrando` (borrado en curso). |
| `en_papelera_desde` | Cuándo entró a la papelera. |

La colección `intentos_subida` cuenta las subidas por usuario y por IP (máximo `SUBIDAS_POR_HORA`, 120 por
defecto) y se vacía sola a la hora gracias a un índice TTL.

## Cómo usan las fotos las demás secciones (D1, E, F, G)

Productos, Marca, Portada y Testimonios no copian direcciones: guardan una **referencia**.

```python
from servicios import medios

producto["foto"] = medios.referencia(medio)  # → {"medio_id": ObjectId(...)}
```

Para mostrarla, buscan el medio y usan:

- `medios.urls(medio)`: `[{ancho, alto, url}]` de menor a mayor;
- `medios.srcset(medio)`: listo para `<img srcset>`;
- `medios.url(medio, ancho=640)`: la versión más chica que mida al menos ese ancho.

Una foto que está en la papelera no debe mostrarse en la tienda.

### «Dónde se usa»

Cada sección registra, cuando llegue su etapa, una función que encuentra sus referencias:

```python
async def usos_en_productos(medio: dict) -> list[medios.Uso]:
    cursor = db.productos.find({"foto.medio_id": medio["_id"]}, {"nombre": 1})
    return [medios.Uso("Productos", p["nombre"], f"/admin/productos/{p['_id']}") async for p in cursor]

medios.registrar_fuente("productos", usos_en_productos)
```

Fuentes registradas hoy: `productos` (fotos de cada producto y de sus colores) y `contenido`
(`servicios/contenido.py`: fotos de Categorías, Portada, Nosotros y Contacto, también las que están
solo en el borrador de la portada, que se marcan «(borrador)»). Ver `docs/contenido.md`.

Las reglas son estrictas:

- una foto en uso no puede ir a la papelera ni borrarse;
- si una fuente falla, la operación **se cancela** (503, `uso_desconocido`); nunca se adivina que la foto
  está libre.

## Papelera y borrado

| Acción | Quién | Qué hace |
|---|---|---|
| Mandar a la papelera | permiso `imagenes` (dueña y editoras) | Solo si no se usa en ningún lado. |
| Restaurar | permiso `imagenes` | Vuelve a la biblioteca tal como estaba. |
| Borrar del todo | permiso `imagenes_eliminar` (solo dueña) | Solo desde la papelera; vuelve a comprobar el uso. |
| Vaciar la papelera | permiso `imagenes_eliminar` | Borra todas salvo las que estén en uso. |
| Limpieza automática | sistema, cada hora | Borra lo que lleva más de 30 días en la papelera y las versiones viejas de más de 30 días; retoma borrados interrumpidos. |

El borrado marca primero el documento como `borrando`, después borra los archivos y por último el
documento. Si algo se corta a la mitad, la limpieza lo termina a los 10 minutos.

Todas las acciones quedan en la auditoría (`medio_subido`, `medio_reemplazado`, `medio_alt`,
`medio_papelera`, `medio_restaurado`, `medio_eliminado`, `papelera_vaciada`) y se ven en Actividad.

## Límites (configurables)

| Variable | Por defecto |
|---|---|
| `IMAGEN_MAX_MB` | 10 |
| `IMAGEN_LOTE` | 10 fotos por vez (lo controla el panel) |
| `IMAGEN_MAX_MEGAPIXELES` | 40 |
| `SUBIDAS_POR_HORA` | 120 |
| `PAPELERA_DIAS` | 30 |

## Importar las fotos actuales (`herramientas/importar_fotos.py`)

Prepara el paso de `static/fotos/` a la biblioteca para la etapa F. **Todavía no se ejecutó.**

```
python herramientas/importar_fotos.py              # solo muestra qué importaría
python herramientas/importar_fotos.py --aplicar    # importa en la base de prueba configurada
python herramientas/importar_fotos.py --aplicar --base-real   # requerido para mi_tienda
```

De cada foto toma la variante más ancha. Nunca modifica ni borra los archivos de origen. Como la
biblioteca no duplica, se puede ejecutar más de una vez sin problema. En producción necesita R2 conectado.

## Pruebas

`pruebas/probar_panel_medios.py` usa una base descartable (`arzu_pruebas_…`) y una carpeta temporal, y
borra ambas al terminar. Comprueba además que `mi_tienda` y `static/fotos/` no cambien.

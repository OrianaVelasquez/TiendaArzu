# Contenido editable

Textos y fotos de la tienda que se cambian desde el panel, sin tocar código. Código:
`models/contenido.py` (validación), `servicios/contenido.py` y `servicios/testimonios.py` (reglas),
`panel/paginas.py` y `panel/api.py` (panel), `routers/paginas.py` (tienda).

## Qué se edita y quién

| Sección | Qué | Permiso | Al guardar |
|---|---|---|---|
| Categorías | nombre, bajada, foto, orden y si se ve en el menú (las 6 fijas) | `productos` | se publica |
| Marca | lema, Instagram, Facebook, TikTok, WhatsApp y correo de consultas | `marca` (solo la dueña) | se publica |
| Portada | bajada, 3 fotos, título y bajada de los elegidos, hasta 6 productos elegidos | `contenido` | queda en borrador |
| Nosotros | título, firma, párrafos (1 a 8), cierre y foto | `contenido` | se publica |
| Contacto | título, bajada, foto, leyenda y el texto de cada línea de envío y de pago | `contenido` | se publica |
| Testimonios | crear, editar, activar, desactivar y borrar | `contenido` | se publica |

Quedan fijos: el nombre, el logo y los colores de la marca; las categorías (no se crean ni se
borran: son las del modelo de productos); las líneas de envío y de pago (cambia el texto, no
cuántas son); los pasos de «Cómo comprar» (describen el checkout).

## Cómo se guarda

Colección `contenido`, un documento por sección: `_id` = `"<tienda>:<sección>"`, con `datos`
(lo publicado), `borrador` (solo la portada), `version` y quién y cuándo lo cambió. Si una sección
nunca se guardó, la tienda usa `DEFECTOS` (`servicios/contenido.py`): el mismo contenido que
tenían las plantillas antes del panel. Si MongoDB no responde, la tienda también usa `DEFECTOS`.

- **Versión**: cada guardado manda la versión que vio; si otra persona guardó antes, 409 y hay que
  recargar. Guardar sin cambios no escribe nada.
- **Fotos**: se guardan como `{"medio_id": ObjectId}` de la biblioteca (`docs/imagenes.md`). Sin
  foto elegida se muestra la original de `static/fotos/` (`FOTOS_ORIGINALES`). Si la foto elegida
  pasara a la papelera, la tienda vuelve a la original y el panel lo avisa. Una foto usada en el
  contenido (también en el borrador de la portada) no puede ir a la papelera.
- **Portada**: «Guardar borrador» no cambia la tienda. La vista previa (`/admin/portada/vista-previa`)
  muestra el borrador solo a quien tiene sesión, sin caché y con `noindex`. «Publicar» vuelve a
  revisar fotos y productos; «Descartar» vuelve a lo publicado.
- **Testimonios**: colección `testimonios`. Solo se muestran los activos que tienen marcado el
  permiso de la persona, los 12 más nuevos. Si no hay ninguno, la sección no aparece.

## Reglas

- Categorías: llegan las 6, una vez cada una; al menos una visible; una visible necesita foto
  (Gargantillas no tiene original, así que arranca oculta). Ocultar una categoría la saca de los
  menús, **no** de la tienda: sus productos siguen en el catálogo y se pueden comprar.
- Redes: `https://` y el dominio de la red (`instagram.com`, `facebook.com`/`fb.com`,
  `tiktok.com`). Vacía = no se muestra el ícono.
- WhatsApp: solo dígitos, con código de país (10 a 15). Vacío = no se ofrece «Consultar por
  WhatsApp».
- Portada: los elegidos tienen que existir y no estar archivados; sin elegidos, la tienda elige
  automáticamente como antes.
- Textos: se quitan caracteres de control y espacios repetidos; cada campo tiene un máximo.

## Auditoría

`contenido_editado`, `portada_borrador`, `portada_publicada`, `portada_descartada` (con la sección y
los campos que cambiaron, no los textos) y `testimonio_creado|editado|activado|desactivado|eliminado`
(solo el id y el puntaje: ni el nombre ni la opinión de la persona).

## Pruebas

`pruebas/probar_contenido.py`, sobre una base descartable.

# Guía de fotos de producto

Para que la tienda se vea pareja, todas las fotos de producto siguen las mismas reglas.
El sitio muestra las fotos en **4:5** con `object-fit: cover`: nunca se estiran ni se deforman,
pero lo que quede fuera del 4:5 se recorta.

## Formato

| Qué | Valor |
|---|---|
| Proporción | **4:5** (vertical) |
| Tamaño | **1080 × 1350 px** |
| Formato | WebP (calidad 80 a 85) o JPG si no se puede WebP |
| Peso | ideal menos de 200 KB por foto |
| Nombre de archivo | sin espacios ni tildes: `aros-shadow-1.webp`, `aros-shadow-detalle.webp` |

## Cómo sacarlas

- **Fondo crema** liso (cartulina o tela crema, cerca de `#F5F5DC`), sin objetos de más.
- **Luz natural difusa**: cerca de una ventana, sin sol directo ni flash. Nada de sombras duras.
- **Pieza centrada**, con aire alrededor: dejá al menos un 10 % de margen en cada lado,
  porque en algunas pantallas la foto se ve un poco más recortada.
- Cámara a la altura de la pieza o desde arriba, siempre igual para la misma categoría.
- Colores fieles: sin filtros. Si hace falta, corregí solo el balance de blancos.

## Qué fotos subir por producto

1. **Principal**: la pieza sola, centrada, sobre fondo crema. Es la que se usa en el catálogo
   y en "Elegidos por Arzú".
2. **Detalle**: primer plano de la textura (cuentas, tejido, cierre).
3. **En uso**: puesta (en la muñeca, la oreja o el cuello) para mostrar el tamaño real.
4. Opcional: una foto por color, si el producto tiene varios.

El orden importa: la primera foto de la lista `fotos` es la principal.

## Revisión antes de subir

- [ ] 1080 × 1350, proporción 4:5
- [ ] La pieza entra completa aunque se recorte un poco el borde
- [ ] Fondo crema, sin objetos que distraigan
- [ ] Menos de 200 KB
- [ ] Nombre de archivo sin espacios ni tildes

## Cómo las usa el sitio

- Catálogo, ficha y "Elegidos por Arzú": recuadro 4:5, `object-fit: cover`.
- Carga diferida (`loading="lazy"`) en todo lo que no está en la primera pantalla.
- Las fotos de marca (portada, categorías) se generan con `herramientas/optimizar_fotos_marca.py`
  en dos tamaños (640 y 1280 px). Las fotos de producto se cargan con la URL guardada en `fotos`.
- Los originales en alta resolución (`imagenes de accesorios/`) son respaldo:
  no se suben al sitio ni se borran.

## Estado actual

Los 4 productos cargados en la base no tienen fotos (`fotos: []`), por eso el catálogo muestra
la tarjeta "foto en camino" y "Elegidos por Arzú" no aparece en el inicio. Las fotos de
`imagenes de accesorios/` no se asociaron a ningún producto porque no hay forma segura de saber
qué foto corresponde a qué producto: esa asociación la tiene que hacer la tienda.

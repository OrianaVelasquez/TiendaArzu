# Tipografías de marca

El diseño está preparado para estas tres familias:

| Familia        | Rol en el diseño                                         | Alternativa temporal (Google Fonts, licencia OFL) |
|----------------|----------------------------------------------------------|---------------------------------------------------|
| Adlery Pro     | Títulos, logotipo, nombres de productos y categorías     | Fraunces                                          |
| Genty Sans     | Precios, contador del carrito, stickers de stock         | Bagel Fat One                                     |
| Another Shabby | Notas manuscritas (anotaciones, "hecho a mano")          | Caveat Brush                                      |

El texto corrido y la interfaz usan Bricolage Grotesque (ya estaba en el proyecto).

## Cómo activarlas

1. Conseguir los archivos con una licencia que permita **uso comercial en web**
   (webfont). Las versiones "free for personal use" no alcanzan para una tienda.
2. Copiar los archivos `.woff2` en esta carpeta, por ejemplo:
   `AdleryPro.woff2`, `GentySans.woff2`, `AnotherShabby.woff2`.
3. Pegar al principio de `static/css/base.css`:

```css
@font-face { font-family: "Adlery Pro"; src: url("/static/fonts/AdleryPro.woff2") format("woff2"); font-display: swap; }
@font-face { font-family: "Genty Sans"; src: url("/static/fonts/GentySans.woff2") format("woff2"); font-display: swap; }
@font-face { font-family: "Another Shabby"; src: url("/static/fonts/AnotherShabby.woff2") format("woff2"); font-display: swap; }
```

No hace falta tocar nada más: las variables `--f-titulo`, `--f-caracter` y `--f-mano`
ya las nombran primero. Revisar después tamaños e interlineado, porque cada
familia tiene proporciones distintas a su alternativa.

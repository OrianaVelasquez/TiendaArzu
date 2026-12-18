"""Genera las fotos editoriales de la tienda (portada, secciones de marca).

Lee las fotografías originales de "imagenes de accesorios" (no las modifica)
y escribe versiones WebP livianas en static/fotos/, en dos anchos:
  <nombre>-640.webp   para celulares y miniaturas
  <nombre>-1280.webp  para pantallas grandes

Uso (desde la raíz del proyecto):
    .venv/Scripts/python.exe herramientas/optimizar_fotos_marca.py

Estas fotos son contenido de MARCA (portada, editoriales). Las fotos de cada
producto NO salen de acá: vienen del campo `fotos` de cada producto en MongoDB.
"""
from pathlib import Path
from PIL import Image, ImageOps

ORIGEN = Path("imagenes de accesorios")
DESTINO = Path("static/fotos")
ANCHOS = (640, 1280)

# nombre web -> archivo original
FOTOS = {
    # Portada
    "aros-tejidos-celestes": "aros celestes.jpg",
    "aros-tejidos-fucsia": "Imagen de WhatsApp 2025-02-05 a las 12.03.47_c4d1a133.jpg",
    "pulsera-perlas-mano": "Imagen de WhatsApp 2025-01-19 a las 21.50.27_ce9d0c2f.jpg",
    "pulsera-flores-bandeja": "20261109_151519.jpg",
    "pulseras-bandeja": "20261109_150524.jpg",
    # Marca / nosotros
    "pulsera-flores-muneca": "Imagen de WhatsApp 2025-01-27 a las 19.05.12_23507f8b.jpg",
    "anillo-perla-mano": "Imagen de WhatsApp 2025-02-05 a las 12.03.46_53dd4853.jpg",
    # Categorías
    "cat-aros": "IMG-20250515-WA0010.jpg",
    "cat-pulseras": "Imagen de WhatsApp 2025-01-27 a las 19.05.08_19929a2b.jpg",
    "cat-collares": "collar rosa con perla blanca.jpg",
    "cat-anillos": "Imagen de WhatsApp 2025-01-27 a las 19.06.07_94a513b9.jpg",
    "cat-tobilleras": "pulsera 2.jpg",
    # Editorial: aros tejidos
    "tejido-rosa": "Imagen de WhatsApp 2025-02-05 a las 12.03.41_0d7c3d42.jpg",
    "tejido-verde": "Imagen de WhatsApp 2025-02-05 a las 12.03.44_02c811f6.jpg",
    "tejido-lila": "IMG-20250515-WA0012.jpg",
    "tejido-rojo": "IMG-20250515-WA0013.jpg",
    "tejido-beige": "aros beiges.jpg",
    # Editorial: gargantillas
    "encaje-gargantillas": "20261109_154412.jpg",
    "dijes-yin-yang": "20261109_155202.jpg",
    # Galería
    "galeria-pulsera-flores": "Imagen de WhatsApp 2025-01-27 a las 19.05.12_11ce0371.jpg",
    "galeria-pulsera-azul": "Imagen de WhatsApp 2025-01-27 a las 19.05.13_25f48374.jpg",
    "galeria-anillo-azul": "Imagen de WhatsApp 2025-01-27 a las 19.06.07_91b78bb9.jpg",
    "galeria-pulsera-fucsia": "Imagen de WhatsApp 2025-02-05 a las 12.03.45_ad5c81d3.jpg",
    "galeria-pulsera-perlas": "Imagen de WhatsApp 2025-02-05 a las 12.03.47_2cea6286.jpg",
    "galeria-cristales-azules": "IMG-20250515-WA0018.jpg",
    "galeria-balcon": "AhaConvert_20250802_145652.jpg",
    "galeria-cadena-rama": "AhaConvert_20250802_150135.jpg",
    "galeria-collar-beige": "collar beige.jpg",
    "galeria-aros-rojos": "Imagen de WhatsApp 2025-01-27 a las 19.05.25_dc474f3f.jpg",
    # Contacto / puestos
    "puesto-exhibidor": "20261109_152456.jpg",
}


def main() -> None:
    DESTINO.mkdir(parents=True, exist_ok=True)
    for nombre, archivo in FOTOS.items():
        ruta = ORIGEN / archivo
        if not ruta.exists():
            print("FALTA:", ruta)
            continue
        with Image.open(ruta) as original:
            im = ImageOps.exif_transpose(original).convert("RGB")
        for ancho in ANCHOS:
            copia = im.copy()
            copia.thumbnail((ancho, ancho * 2))
            salida = DESTINO / f"{nombre}-{ancho}.webp"
            copia.save(salida, "WEBP", quality=78, method=6)
        print(f"Listo: {nombre}  ({im.width}x{im.height})")


if __name__ == "__main__":
    main()

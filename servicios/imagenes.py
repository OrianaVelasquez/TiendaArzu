"""Procesamiento de fotos subidas desde el panel (etapa C).

Recibe los bytes tal como llegan y devuelve fotos WebP limpias:
- identifica el formato por el CONTENIDO (no por el nombre ni la extensión):
  JPEG, PNG, WebP y HEIC/HEIF; todo lo demás se rechaza (SVG, GIF, PDF...);
- rechaza imágenes animadas, truncadas o con demasiados megapíxeles (bombas);
- la endereza según la orientación del celular y la pasa a sRGB;
- descarta TODOS los metadatos (EXIF con GPS, modelo de cámara, XMP, perfil ICC);
- genera WebP de 640, 1280 y 1920 px de ancho sin agrandar fotos chicas, y
  una copia maestra de hasta 4000 px de lado mayor, también sin metadatos.

Es código síncrono y pesado: servicios.medios lo corre fuera del hilo
principal para que una foto grande no frene la tienda.
"""

import hashlib
import io
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

import config

register_heif_opener()

ANCHOS = (640, 1280, 1920)
MAESTRA_LADO = 4000
CALIDAD = 82
CALIDAD_MAESTRA = 92
FORMATOS = {"JPEG": "JPEG", "PNG": "PNG", "WEBP": "WebP", "HEIF": "HEIC"}

# Pillow avisa (y a partir del doble, corta) con imágenes enormes. El límite
# propio se controla antes de decodificar; esto es una segunda barrera.
Image.MAX_IMAGE_PIXELS = config.IMAGEN_MAX_MEGAPIXELES * 1_000_000


class ImagenInvalida(Exception):
    """La foto no se puede usar: el mensaje se muestra tal cual en el panel."""


@dataclass
class Tamano:
    ancho: int
    alto: int
    datos: bytes


@dataclass
class Procesada:
    ancho: int                      # medidas de la foto ya enderezada
    alto: int
    formato_original: str
    bytes_original: int
    sha256: str                     # huella del archivo original (para duplicados)
    tamanos: list[Tamano] = field(default_factory=list)
    maestra: Tamano | None = None


def huella(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _abrir(datos: bytes) -> Image.Image:
    if not datos:
        raise ImagenInvalida("El archivo está vacío.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            imagen = Image.open(io.BytesIO(datos))
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImagenInvalida(f"La imagen es demasiado grande. El máximo es {config.IMAGEN_MAX_MEGAPIXELES} megapíxeles.")
    except UnidentifiedImageError:
        raise ImagenInvalida("No es una imagen que podamos usar. Subí una foto JPG, PNG, WebP o HEIC.")
    except Exception:
        raise ImagenInvalida("No pudimos leer la imagen. Probá exportarla de nuevo como JPG.")
    if imagen.format not in FORMATOS:
        raise ImagenInvalida("Ese formato no se acepta. Subí una foto JPG, PNG, WebP o HEIC.")
    ancho, alto = imagen.size
    if ancho * alto > config.IMAGEN_MAX_MEGAPIXELES * 1_000_000:
        raise ImagenInvalida(f"La imagen es demasiado grande ({ancho} × {alto} px). "
                             f"El máximo es {config.IMAGEN_MAX_MEGAPIXELES} megapíxeles.")
    if ancho < 1 or alto < 1:
        raise ImagenInvalida("La imagen no tiene medidas válidas.")
    if getattr(imagen, "n_frames", 1) > 1 and imagen.format != "HEIF":
        # (un HEIC puede traer varias fotos; se usa la principal)
        raise ImagenInvalida("Las imágenes animadas no se aceptan. Subí una foto fija.")
    try:
        imagen.load()
    except Exception:
        raise ImagenInvalida("La imagen está dañada o incompleta. Probá subirla de nuevo.")
    return imagen


def _a_srgb(imagen: Image.Image) -> Image.Image:
    """Pasa la foto a sRGB (RGB o RGBA) usando su perfil de color si lo tiene."""
    perfil = imagen.info.get("icc_profile")
    tiene_alfa = imagen.mode in ("RGBA", "LA", "PA") or (imagen.mode == "P" and "transparency" in imagen.info)
    if imagen.mode not in ("RGB", "RGBA"):
        imagen = imagen.convert("RGBA" if tiene_alfa else "RGB")
    if perfil:
        try:
            origen = ImageCms.ImageCmsProfile(io.BytesIO(perfil))
            destino = ImageCms.createProfile("sRGB")
            imagen = ImageCms.profileToProfile(imagen, origen, destino, outputMode=imagen.mode)
        except Exception:
            pass   # perfil dañado o raro: se usa la foto tal cual
    return imagen


def _limpia(imagen: Image.Image) -> Image.Image:
    """Copia sin ningún metadato (info vacío)."""
    nueva = Image.new(imagen.mode, imagen.size)
    nueva.paste(imagen)
    return nueva


def _webp(imagen: Image.Image, calidad: int) -> bytes:
    salida = io.BytesIO()
    # Sin exif, xmp ni icc_profile: el WebP sale sin metadatos.
    imagen.save(salida, format="WEBP", quality=calidad, method=2)   # method 2: casi el mismo peso que 4-6, varias veces más rápido
    return salida.getvalue()


def _escalar(imagen: Image.Image, ancho: int) -> Image.Image:
    if ancho >= imagen.width:
        return imagen
    alto = max(1, round(imagen.height * ancho / imagen.width))
    return imagen.resize((ancho, alto), Image.Resampling.LANCZOS, reducing_gap=3.0)


def procesar(datos: bytes) -> Procesada:
    """Valida y procesa una foto. Lanza ImagenInvalida con un mensaje claro."""
    limite = config.IMAGEN_MAX_MB * 1024 * 1024
    if len(datos) > limite:
        raise ImagenInvalida(f"La foto pesa más de {config.IMAGEN_MAX_MB} MB.")
    original = _abrir(datos)
    formato = FORMATOS[original.format]
    try:
        imagen = ImageOps.exif_transpose(original)      # endereza según la cámara
    except Exception:
        imagen = original
    imagen = _limpia(_a_srgb(imagen))
    resultado = Procesada(ancho=imagen.width, alto=imagen.height, formato_original=formato,
                          bytes_original=len(datos), sha256=huella(datos))

    # Copia maestra privada: hasta 4000 px del lado mayor
    maestra = imagen
    lado = max(imagen.size)
    if lado > MAESTRA_LADO:
        factor = MAESTRA_LADO / lado
        maestra = imagen.resize((max(1, round(imagen.width * factor)), max(1, round(imagen.height * factor))),
                                Image.Resampling.LANCZOS, reducing_gap=3.0)

    # Tamaños públicos: los anchos fijos menores que la foto, y la foto entera
    # si es más angosta que el mayor (nunca se agranda). Cada uno se achica
    # desde el anterior, que es más rápido que partir siempre del original.
    anchos = [a for a in ANCHOS if a < imagen.width]
    if imagen.width <= ANCHOS[-1]:
        anchos.append(imagen.width)
    versiones, fuente = [], maestra
    for ancho in sorted(set(anchos), reverse=True):
        fuente = _escalar(fuente if fuente.width >= ancho else imagen, ancho)
        versiones.append(fuente)
    versiones.reverse()

    # Las codificaciones WebP liberan el GIL: se hacen a la vez.
    with ThreadPoolExecutor(max_workers=4) as hilos:
        tarea_maestra = hilos.submit(_webp, maestra, CALIDAD_MAESTRA)
        publicas = list(hilos.map(lambda v: _webp(v, CALIDAD), versiones))
        maestra_webp = tarea_maestra.result()
    resultado.tamanos = [Tamano(v.width, v.height, d) for v, d in zip(versiones, publicas)]
    resultado.maestra = Tamano(maestra.width, maestra.height, maestra_webp)
    return resultado

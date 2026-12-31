"""Contenido editable de la tienda: Categorías, Marca, Portada, Nosotros y Contacto.

Cada sección es un documento de la colección `contenido`:

    {_id: "<tienda>:<seccion>", tienda_id, seccion, datos, borrador, version,
     actualizado, actualizado_por, publicado, publicado_por}

- `datos` es lo que ve la tienda. Mientras una sección no se guardó nunca, no
  hay documento y la tienda usa DEFECTOS: el contenido que tenían las
  plantillas antes del panel. Así nada cambia hasta que alguien guarda, y no
  hace falta migrar datos.
- Solo la Portada tiene `borrador`: se guarda ahí, se ve con la vista previa
  y pasa a `datos` al publicarla. Las demás secciones se publican al guardar.
- `version` sube con cada cambio: si dos personas editan a la vez, la segunda
  recibe un aviso en lugar de pisar los cambios de la primera.
- Las fotos se guardan como referencia a la biblioteca ({"medio_id": ObjectId})
  o None (la foto original de static/fotos/). Una foto en la papelera no se
  muestra: vuelve la original. Mientras se usa, no se puede mandar a la
  papelera (fuente "contenido" de servicios.medios).

Permisos (los decide quien llama): Categorías → "productos", Marca → "marca",
Portada, Nosotros y Contacto → "contenido".
"""

import copy
import functools
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import config
from database import db
from models.contenido import ENVIOS, PAGOS, REDES
from models.producto import CATEGORIAS, singular
from servicios import auditoria, medios, productos

log = logging.getLogger("arzu.contenido")

SECCIONES = ("categorias", "marca", "portada", "nosotros", "contacto")
NOMBRES = {"categorias": "Categorías", "marca": "Marca", "portada": "Portada", "nosotros": "Nosotros",
           "contacto": "Contacto"}
PANEL = {s: f"/admin/{s}" for s in SECCIONES}


# ---------------------------------------------------------------------------
# Lo que mostraba la tienda antes del panel (copiado de las plantillas de templates/contenido/,
# que se retiraron: están en el historial de git, commit 9834c73)
# ---------------------------------------------------------------------------
# Fotos originales: nombre base en static/fotos/ (-640.webp y -1280.webp) y su texto alternativo.
FOTOS_ORIGINALES = {
    "categoria:aros": ("cat-aros", "Aros tejidos con cristales fucsia sobre un plato blanco"),
    "categoria:pulseras": ("cat-pulseras", "Pulsera de flores rosa en una muñeca"),
    "categoria:collares": ("cat-collares", "Collar de mostacillas rosa con perla blanca colgado de una rama"),
    "categoria:anillos": ("cat-anillos", "Anillo con flor de perlas en una mano"),
    "categoria:tobilleras": ("cat-tobilleras", "Tira de cristales celestes colgada de una rama"),
    "portada:0": ("puesto-exhibidor", "Exhibidor de madera de Arzú con aros de colores, al aire libre"),
    "portada:1": ("pulsera-flores-bandeja", "Pulsera de flores rosa sobre una bandeja blanca con forma de nube"),
    "portada:2": ("aros-tejidos-celestes", "Aros tejidos con cristales celestes"),
    "nosotros": ("pulsera-flores-muneca", "Pulsera tejida de flores fucsia y doradas en una muñeca"),
    "contacto": ("puesto-exhibidor", "Exhibidor de madera de Arzú lleno de aros, en una plaza"),
}

DEFECTOS = {
    "categorias": {"categorias": [
        {"clave": "aros", "nombre": "Aros", "bajada": "Tejidos, colgantes y con perlas", "foto": None, "visible": True},
        {"clave": "pulseras", "nombre": "Pulseras", "bajada": "De cristal, flores y perlas", "foto": None,
         "visible": True},
        {"clave": "collares", "nombre": "Collares", "bajada": "Gargantillas, dijes y mostacillas", "foto": None,
         "visible": True},
        {"clave": "anillos", "nombre": "Anillos", "bajada": "Flores de perlas y cristal", "foto": None,
         "visible": True},
        {"clave": "tobilleras", "nombre": "Tobilleras", "bajada": "Livianas, para el verano", "foto": None,
         "visible": True},
        # Estaba en el modelo de productos pero no en el menú: arranca oculta y sin foto.
        {"clave": "gargantillas", "nombre": "Gargantillas", "bajada": "", "foto": None, "visible": False},
    ]},
    "marca": {
        "lema": "Todo en exceso es malo, menos los accesorios.",
        "redes": {"instagram": "https://www.instagram.com/arzu_tuestilo/",
                  "facebook": "https://www.facebook.com/Arzu.tuestilo/",
                  "tiktok": "https://www.tiktok.com/@arztuestilo/"},
        "whatsapp": "",
        "correo_consultas": None,
    },
    "portada": {
        "bajada": ("Accesorios que le dan color, personalidad y un toque único a cada uno de tus looks. "
                   "Pulseras, collares, chokers y mucho más, con combinaciones de colores y texturas para salir "
                   "de lo convencional."),
        "fotos": [None, None, None],
        "elegidos_titulo": "Elegidos por Arzú",
        "elegidos_bajada": "Piezas que elegimos de la colección. Tocá una para ver sus colores y sumarla al carrito.",
        "destacados": [],
    },
    "nosotros": {
        "titulo": "Nosotros",
        "firma": "color, creatividad y personalidad",
        "parrafos": [
            "Arzú nace de la idea de ofrecer algo diferente a la joyería tradicional. Buscamos salir de lo "
            "convencional y apostar por accesorios juveniles, llenos de color, texturas, formas y combinaciones "
            "que permitan expresar la personalidad y el estilo de cada persona.",
            "Creemos que los accesorios son mucho más que un complemento: son una forma de expresión. Por eso, "
            "ofrecemos piezas para quienes se animan a experimentar, combinar y darle un toque diferente a lo "
            "cotidiano.",
            "Pero Arzú también tiene una historia muy especial detrás. Cada accesorio lleva el nombre de una de "
            "las 15 mascotas que formaron parte de mi vida. Ellas son una fuente de inspiración y una parte "
            "fundamental de la identidad de este emprendimiento.",
        ],
        "cierre": "Arzú es color, creatividad, personalidad y, sobre todo, una pequeña parte de una historia muy "
                  "grande. 💚",
        "foto": None,
    },
    "contacto": {
        "titulo": "Hablemos",
        "bajada": "¿Tenés en mente un modelo, una combinación de colores o un regalo especial? Contanos tu idea y lo "
                  "armamos para vos.",
        "foto": None,
        "leyenda": "nuestro exhibidor, al aire libre",
        "envios": {"moto": "Moto en Córdoba capital", "retiro": "Retiro en Nueva Córdoba",
                   "envio": "Envíos a todo el país"},
        "pagos": {"transferencia": "Transferencia bancaria"},
    },
}


class ContenidoError(Exception):
    def __init__(self, mensaje: str, estado: int = 409, codigo: str = "contenido", **extra):
        super().__init__(mensaje)
        self.mensaje, self.estado, self.codigo, self.extra = mensaje, estado, codigo, extra


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _id(seccion: str) -> str:
    return f"{config.TIENDA_ID}:{seccion}"


async def asegurar_indices() -> None:
    await db.contenido.create_index([("tienda_id", 1), ("seccion", 1)], name="seccion_unica", unique=True)


# ---------------------------------------------------------------------------
# Fotos: lo guardado es {"medio_id": ObjectId} o None; afuera viaja el id en texto
# ---------------------------------------------------------------------------
def _a_referencia(valor: str | None) -> dict | None:
    return {"medio_id": ObjectId(valor)} if valor else None


def _id_de(referencia) -> str | None:
    return str(referencia["medio_id"]) if isinstance(referencia, dict) and referencia.get("medio_id") else None


def _refs(valor):
    """Todas las referencias a fotos dentro de un valor guardado."""
    if isinstance(valor, dict):
        if isinstance(valor.get("medio_id"), ObjectId) and len(valor) == 1:
            yield valor["medio_id"]
        else:
            for v in valor.values():
                yield from _refs(v)
    elif isinstance(valor, list):
        for v in valor:
            yield from _refs(v)


def _guardado(seccion: str, datos: dict) -> dict:
    """De lo que validó el modelo (fotos en texto) a lo que se guarda (referencias)."""
    datos = copy.deepcopy(datos)
    datos.pop("version", None)
    if seccion == "categorias":
        for c in datos["categorias"]:
            c["foto"] = _a_referencia(c["foto"])
    elif seccion == "portada":
        datos["fotos"] = [_a_referencia(f) for f in datos["fotos"]]
    elif seccion in ("nosotros", "contacto"):
        datos["foto"] = _a_referencia(datos["foto"])
    return datos


def _para_editar(seccion: str, datos: dict) -> dict:
    """De lo guardado a lo que edita el panel (fotos en texto)."""
    datos = copy.deepcopy(datos)
    if seccion == "categorias":
        for c in datos["categorias"]:
            c["foto"] = _id_de(c.get("foto"))
    elif seccion == "portada":
        datos["fotos"] = [_id_de(f) for f in datos.get("fotos") or [None, None, None]]
    elif seccion in ("nosotros", "contacto"):
        datos["foto"] = _id_de(datos.get("foto"))
    return datos


def _completar(seccion: str, datos: dict | None) -> dict:
    """Lo guardado, con los valores por defecto en lo que falte (por si una versión
    nueva del panel suma un campo)."""
    base = copy.deepcopy(DEFECTOS[seccion])
    if not datos:
        return base
    for clave, valor in datos.items():
        if isinstance(valor, dict) and isinstance(base.get(clave), dict):
            base[clave] = {**base[clave], **valor}
        else:
            base[clave] = valor
    if seccion == "categorias":
        # Siempre las seis, en el orden guardado; si faltara alguna, al final con sus valores por defecto.
        guardadas = [c for c in base["categorias"] if c.get("clave") in CATEGORIAS]
        vistas = {c["clave"] for c in guardadas}
        base["categorias"] = guardadas + [copy.deepcopy(c) for c in DEFECTOS["categorias"]["categorias"]
                                          if c["clave"] not in vistas]
    return base


# ---------------------------------------------------------------------------
# Lectura
# ---------------------------------------------------------------------------
async def _documentos() -> dict[str, dict]:
    documentos = await db.contenido.find({"tienda_id": config.TIENDA_ID, "seccion": {"$in": list(SECCIONES)}}).to_list()
    return {d["seccion"]: d for d in documentos}


async def para_panel(seccion: str) -> dict:
    """La sección como la edita el panel: datos (o el borrador de la portada) y versión."""
    documento = await db.contenido.find_one({"_id": _id(seccion)}) or {}
    publicado = _completar(seccion, documento.get("datos"))
    borrador = documento.get("borrador")
    editando = _completar(seccion, borrador) if borrador is not None else publicado
    mapa = await _mapa_medios(editando)
    return {
        "seccion": seccion,
        "datos": _para_editar(seccion, editando),
        "publicado": _para_editar(seccion, publicado),
        "hay_borrador": borrador is not None,
        "version": documento.get("version", 0),
        "actualizado": documento.get("actualizado"),
        "actualizado_por": documento.get("actualizado_por"),
        "publicado_en": documento.get("publicado"),
        "publicado_por": documento.get("publicado_por"),
        "originales": {k: {"src": _src(n), "alt": alt} for k, (n, alt) in FOTOS_ORIGINALES.items()},
        # Miniaturas de las fotos de la biblioteca elegidas (una en la papelera se marca)
        "fotos": {str(i): {"vista": medios.url(m, 640), "nombre": m.get("nombre") or "Foto",
                           "activa": m.get("estado") == "activo"} for i, m in mapa.items()},
    }


def _src(nombre: str, ancho: int = 640) -> str:
    return f"/static/fotos/{nombre}-{ancho}.webp"


def _original(clave: str) -> dict | None:
    if clave not in FOTOS_ORIGINALES:
        return None
    nombre, alt = FOTOS_ORIGINALES[clave]
    return {"src": _src(nombre), "srcset": f"{_src(nombre)} 640w, {_src(nombre, 1280)} 1280w", "alt": alt,
            "biblioteca": False}


def _foto(referencia, clave: str, mapa: dict) -> dict | None:
    """{src, srcset, alt} de una foto: la de la biblioteca si está activa; si no, la original."""
    medio = mapa.get(referencia["medio_id"]) if isinstance(referencia, dict) else None
    if medio is not None and medio.get("estado") == "activo":
        src = medios.url(medio, 640)
        if src:
            original = _original(clave)
            return {"src": src, "srcset": medios.srcset(medio),
                    "alt": medio.get("alt") or (original["alt"] if original else ""), "biblioteca": True}
    return _original(clave)


async def _mapa_medios(*valores) -> dict:
    ids = {i for v in valores for i in _refs(v)}
    if not ids:
        return {}
    documentos = await db.medios.find({"_id": {"$in": list(ids)}, "tienda_id": config.TIENDA_ID}).to_list()
    return {m["_id"]: m for m in documentos}


async def _leer(borrador_portada: bool) -> tuple[dict, bool]:
    """Arma el contenido desde MongoDB. Devuelve (contenido, si se leyó todo bien)."""
    completo = True
    try:
        documentos = await _documentos()
    except Exception:
        log.exception("No se pudo leer el contenido editable; se muestra el contenido por defecto")
        documentos, completo = {}, False
    secciones = {s: _completar(s, (documentos.get(s) or {}).get("datos")) for s in SECCIONES}
    if borrador_portada and (documentos.get("portada") or {}).get("borrador") is not None:
        secciones["portada"] = _completar("portada", documentos["portada"]["borrador"])
    try:
        mapa = await _mapa_medios(*secciones.values())
    except Exception:
        log.exception("No se pudieron leer las fotos del contenido; se muestran las originales")
        mapa, completo = {}, False
    return armar(secciones, mapa), completo


# ---------------------------------------------------------------------------
# Caché del contenido público
# ---------------------------------------------------------------------------
# Cada página de la tienda necesita el contenido (menú, pie, textos): sin caché
# son dos consultas a MongoDB por visita. Se guarda en memoria, por tienda, y:
# - se descarta en cuanto el panel guarda, publica o descarta contenido, o cambia
#   una foto (servicios/medios.cambios): un cambio se ve en la visita siguiente;
# - vence sola a los CACHE_SEGUNDOS, por los cambios hechos fuera de este proceso
#   (herramientas de línea de comandos o la base editada a mano);
# - nunca guarda la vista previa (el borrador) ni una lectura que falló;
# - si MongoDB falla, se muestra el último contenido leído bien (no el de fábrica)
#   y se vuelve a probar a los CACHE_SEGUNDOS, no en cada visita.
# Render corre un solo proceso: la caché y su invalidación son de ese proceso.
CACHE_SEGUNDOS = 30


@dataclass
class _Guardado:
    momento: float          # time.monotonic() de la última lectura (o del último intento fallido)
    firma: tuple[int, int]  # (_generacion, medios.cambios) cuando se leyó
    sitio: dict


_cache: dict[str, _Guardado] = {}
_generacion = 0


def _firma() -> tuple[int, int]:
    return _generacion, medios.cambios


def invalidar_cache() -> None:
    """El contenido cambió: la próxima visita lo vuelve a leer de MongoDB."""
    global _generacion
    _generacion += 1
    _cache.clear()


def _invalida_cache(funcion):
    """Para las funciones que escriben contenido: invalida al terminar, salga bien o mal
    (también deshacen cambios al fallar). Una lectura que empezó antes no se guarda: su firma ya no coincide."""
    @functools.wraps(funcion)
    async def envoltura(*args, **kwargs):
        try:
            return await funcion(*args, **kwargs)
        finally:
            invalidar_cache()
    return envoltura


async def publico(*, borrador_portada: bool = False) -> dict:
    """Todo lo que usan las páginas de la tienda, ya armado.

    Si MongoDB no responde, la tienda igual se ve: con el último contenido leído
    bien o, si no hay ninguno, con el contenido por defecto.
    `borrador_portada`: para la vista previa del panel (muestra el borrador, sin caché).
    """
    if borrador_portada:
        return (await _leer(True))[0]
    clave, firma, momento = config.TIENDA_ID, _firma(), time.monotonic()
    guardado = _cache.get(clave)
    vigente = guardado is not None and guardado.firma == firma
    if vigente and momento - guardado.momento < CACHE_SEGUNDOS:
        return copy.deepcopy(guardado.sitio)
    sitio, completo = await _leer(False)
    if completo:
        if _firma() == firma:   # nadie escribió mientras se leía
            _cache[clave] = _Guardado(momento, firma, sitio)
        return copy.deepcopy(sitio)
    if vigente:
        log.warning("MongoDB no respondió: se muestra el último contenido leído bien")
        guardado.momento = momento   # se reintenta en CACHE_SEGUNDOS
        return copy.deepcopy(guardado.sitio)
    return sitio


def armar(secciones: dict, mapa: dict) -> dict:
    marca, contacto, portada, nosotros = (secciones["marca"], secciones["contacto"], secciones["portada"],
                                          secciones["nosotros"])
    categorias = []
    for c in secciones["categorias"]["categorias"]:
        categorias.append({"clave": c["clave"], "singular": singular(c["clave"]), "nombre": c["nombre"],
                           "bajada": c.get("bajada") or "", "visible": c.get("visible", False),
                           "foto": _foto(c.get("foto"), f"categoria:{c['clave']}", mapa)})
    lema = marca["lema"]
    principio, coma, resto = lema.partition(", ")
    return {
        "lema": lema,
        # Para la portada: «Todo en exceso es malo, <em>menos los accesorios.</em>»
        "lema_partes": (principio + ",", resto) if coma and resto else (lema, ""),
        "redes": [{"nombre": nombre, "icono": clave, "url": marca["redes"].get(clave) or ""}
                  for clave, (nombre, _dominios) in REDES.items()],
        "whatsapp": marca.get("whatsapp") or "",
        "correo_consultas": marca.get("correo_consultas") or "",
        # Visibles en los menús (las ocultas siguen en el catálogo con sus productos)
        "categorias": [c for c in categorias if c["visible"]],
        # Todas: nombres y bajadas para el catálogo (static/js/utilidades.js)
        "categorias_catalogo": {c["singular"]: {"nombre": c["nombre"], "bajada": c["bajada"]} for c in categorias},
        "envios": [contacto["envios"][k] for k in ENVIOS],
        "pagos": [contacto["pagos"][k] for k in PAGOS],
        "portada": {
            "bajada": portada["bajada"],
            "fotos": [_foto(f, f"portada:{i}", mapa) for i, f in enumerate((portada.get("fotos") or [])[:3])]
                     + [_original(f"portada:{i}") for i in range(len((portada.get("fotos") or [])[:3]), 3)],
            "elegidos_titulo": portada["elegidos_titulo"],
            "elegidos_bajada": portada.get("elegidos_bajada") or "",
            "destacados": list(portada.get("destacados") or []),
        },
        "nosotros": {**{k: nosotros[k] for k in ("titulo", "firma", "parrafos", "cierre")},
                     "foto": _foto(nosotros.get("foto"), "nosotros", mapa)},
        "contacto": {**{k: contacto[k] for k in ("titulo", "bajada", "leyenda")},
                     "foto": _foto(contacto.get("foto"), "contacto", mapa)},
    }


# ---------------------------------------------------------------------------
# Escritura
# ---------------------------------------------------------------------------
async def _validar_fotos(guardado: dict) -> None:
    ids = set(_refs(guardado))
    if not ids:
        return
    activas = {m["_id"] async for m in db.medios.find(
        {"_id": {"$in": list(ids)}, "tienda_id": config.TIENDA_ID, "estado": "activo"}, {"_id": 1})}
    if ids - activas:
        raise ContenidoError("Una de las fotos ya no está en la biblioteca (o está en la papelera). Elegila de nuevo.",
                             422, "foto_no_disponible")


async def _fotos_siguen_activas(guardado: dict | None) -> bool:
    """Después de escribir: ¿alguien mandó a la papelera una de esas fotos justo entretanto?

    Es la mitad que le toca a cada sección (igual que en productos): medios.a_papelera
    mueve la foto y DESPUÉS vuelve a mirar dónde se usa; acá se escribe y DESPUÉS se
    mira el estado de la foto. Así, de los dos, el que llega segundo siempre ve al otro.
    """
    ids = set(_refs(guardado))
    if not ids:
        return True
    activas = await db.medios.count_documents({"_id": {"$in": list(ids)}, "tienda_id": config.TIENDA_ID,
                                               "estado": "activo"})
    return activas == len(ids)


def _error_foto_en_papelera() -> ContenidoError:
    return ContenidoError("Una de las fotos se mandó a la papelera mientras guardabas. Elegí otra y volvé a "
                          "guardar.", 409, "foto_en_papelera")


async def _validar_categorias(datos: dict) -> None:
    for c in datos["categorias"]:
        if c["visible"] and not c["foto"] and f"categoria:{c['clave']}" not in FOTOS_ORIGINALES:
            raise ContenidoError(f"Para mostrar «{c['nombre']}» en el menú, elegile una foto.", 422, "falta_foto",
                                 campo=c["clave"])


async def _validar_destacados(datos: dict) -> None:
    ids = [ObjectId(i) for i in datos["destacados"]]
    if not ids:
        return
    existen = {p["_id"] async for p in db.productos.find(
        productos.de_la_tienda({"_id": {"$in": ids}, "estado": {"$ne": "archivado"}}), {"_id": 1})}
    if set(ids) - existen:
        raise ContenidoError("Uno de los productos elegidos ya no existe o está archivado. Revisá la lista.", 422,
                             "producto_no_disponible")


def _cambios(antes: dict, despues: dict) -> list[str]:
    return sorted(k for k in set(antes) | set(despues) if antes.get(k) != despues.get(k))


@_invalida_cache
async def guardar(seccion: str, datos: dict, version: int, *, usuario: dict, ip: str | None = None,
                  agente: str | None = None) -> dict:
    """Guarda la sección (en la portada: el borrador). `datos` ya validado por models.contenido."""
    if seccion not in SECCIONES:
        raise ContenidoError("Esa sección no existe.", 404, "no_existe")
    if seccion == "categorias":
        await _validar_categorias(datos)
    if seccion == "portada":
        await _validar_destacados(datos)
    nuevo = _guardado(seccion, datos)
    await _validar_fotos(nuevo)

    actual = await db.contenido.find_one({"_id": _id(seccion)}) or {}
    if actual.get("version", 0) != version:
        raise ContenidoError("Alguien cambió esta sección mientras la editabas. Recargá la página para ver los "
                             "cambios y volvé a hacer los tuyos.", 409, "version")
    campo = "borrador" if seccion == "portada" else "datos"
    base = actual.get(campo)
    if base is None:
        base = actual.get("datos") if campo == "borrador" else None
    anterior = _completar(seccion, base)
    cambios = _cambios(anterior, nuevo)
    if not cambios:
        return await para_panel(seccion)

    momento = ahora()
    valores = {campo: nuevo, "actualizado": momento, "actualizado_por": usuario.get("username")}
    if version == 0:
        try:
            await db.contenido.insert_one({"_id": _id(seccion), "tienda_id": config.TIENDA_ID, "seccion": seccion,
                                           "datos": None if campo == "borrador" else nuevo,
                                           "borrador": nuevo if campo == "borrador" else None,
                                           "version": 1, "actualizado": momento,
                                           "actualizado_por": usuario.get("username")})
        except DuplicateKeyError:
            raise ContenidoError("Alguien guardó esta sección justo antes que vos. Recargá la página y volvé a "
                                 "hacer tus cambios.", 409, "version")
        if not await _fotos_siguen_activas(nuevo):
            await db.contenido.delete_one({"_id": _id(seccion), "version": 1})
            raise _error_foto_en_papelera()
    else:
        hecho = await db.contenido.find_one_and_update(
            {"_id": _id(seccion), "version": version}, {"$set": valores, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER)
        if hecho is None:
            raise ContenidoError("Alguien cambió esta sección mientras la editabas. Recargá la página para ver los "
                                 "cambios y volvé a hacer los tuyos.", 409, "version")
        if not await _fotos_siguen_activas(nuevo):
            # Vuelve a como estaba, solo si nadie guardó después (igual que en productos)
            await db.contenido.update_one(
                {"_id": _id(seccion), "version": hecho["version"]},
                {"$set": {campo: actual.get(campo), "actualizado": actual.get("actualizado"),
                          "actualizado_por": actual.get("actualizado_por")}, "$inc": {"version": 1}})
            raise _error_foto_en_papelera()
    accion = "portada_borrador" if seccion == "portada" else "contenido_editado"
    await auditoria.registrar(accion, usuario=usuario, ip=ip, agente=agente,
                              detalle={"seccion": seccion, "nombre": NOMBRES[seccion], "cambios": cambios})
    return await para_panel(seccion)


async def _portada_con_borrador(version: int) -> dict:
    actual = await db.contenido.find_one({"_id": _id("portada")})
    if not actual or actual.get("version") != version:
        raise ContenidoError("La portada cambió mientras la mirabas. Recargá la página antes de seguir.", 409,
                             "version")
    if actual.get("borrador") is None:
        raise ContenidoError("No hay cambios sin publicar en la portada.", 409, "sin_borrador")
    return actual


@_invalida_cache
async def publicar_portada(version: int, *, usuario: dict, ip: str | None = None, agente: str | None = None) -> dict:
    actual = await _portada_con_borrador(version)
    borrador = actual["borrador"]
    # Lo elegido pudo cambiar desde que se guardó el borrador
    await _validar_fotos(borrador)
    await _validar_destacados(_completar("portada", borrador))
    momento = ahora()
    hecho = await db.contenido.find_one_and_update(
        {"_id": _id("portada"), "version": version},
        {"$set": {"datos": borrador, "borrador": None, "publicado": momento,
                  "publicado_por": usuario.get("username"), "actualizado": momento,
                  "actualizado_por": usuario.get("username")}, "$inc": {"version": 1}},
        return_document=ReturnDocument.AFTER)
    if hecho is None:
        raise ContenidoError("La portada cambió mientras la mirabas. Recargá la página antes de seguir.", 409,
                             "version")
    if not await _fotos_siguen_activas(borrador):
        # Vuelve a lo publicado antes y conserva el borrador, solo si nadie tocó la portada después
        await db.contenido.update_one(
            {"_id": _id("portada"), "version": hecho["version"]},
            {"$set": {"datos": actual.get("datos"), "borrador": borrador, "publicado": actual.get("publicado"),
                      "publicado_por": actual.get("publicado_por"), "actualizado": actual.get("actualizado"),
                      "actualizado_por": actual.get("actualizado_por")}, "$inc": {"version": 1}})
        raise _error_foto_en_papelera()
    await auditoria.registrar("portada_publicada", usuario=usuario, ip=ip, agente=agente,
                              detalle={"seccion": "portada", "nombre": "Portada",
                                       "cambios": _cambios(_completar("portada", actual.get("datos")),
                                                           _completar("portada", borrador))})
    return await para_panel("portada")


@_invalida_cache
async def descartar_borrador(version: int, *, usuario: dict, ip: str | None = None, agente: str | None = None) -> dict:
    await _portada_con_borrador(version)
    hecho = await db.contenido.find_one_and_update(
        {"_id": _id("portada"), "version": version},
        {"$set": {"borrador": None, "actualizado": ahora(), "actualizado_por": usuario.get("username")},
         "$inc": {"version": 1}}, return_document=ReturnDocument.AFTER)
    if hecho is None:
        raise ContenidoError("La portada cambió mientras la mirabas. Recargá la página antes de seguir.", 409,
                             "version")
    await auditoria.registrar("portada_descartada", usuario=usuario, ip=ip, agente=agente,
                              detalle={"seccion": "portada", "nombre": "Portada"})
    return await para_panel("portada")


# ---------------------------------------------------------------------------
# «Dónde se usa» una foto (para la biblioteca de imágenes)
# ---------------------------------------------------------------------------
def _lugares(seccion: str, datos: dict | None, medio_id: ObjectId, etapa: str) -> list[str]:
    if not datos:
        return []
    lugares = []
    if seccion == "categorias":
        for c in datos.get("categorias") or []:
            if medio_id in set(_refs(c.get("foto"))):
                lugares.append((c.get("nombre") or CATEGORIAS.get(c.get("clave"), "")) + etapa)
    elif medio_id in set(_refs(datos)):
        lugares.append(("Foto de la página" if seccion != "portada" else "Fotos de la portada") + etapa)
    return lugares


async def _usos_en_contenido(medio: dict) -> list[medios.Uso]:
    usos = []
    async for documento in db.contenido.find({"tienda_id": config.TIENDA_ID}):
        seccion = documento.get("seccion")
        if seccion not in SECCIONES:
            continue
        lugares = _lugares(seccion, documento.get("datos"), medio["_id"], "")
        lugares += _lugares(seccion, documento.get("borrador"), medio["_id"], " (borrador)")
        for lugar in dict.fromkeys(lugares):
            usos.append(medios.Uso(NOMBRES[seccion], lugar, PANEL[seccion]))
    return usos


medios.registrar_fuente("contenido", _usos_en_contenido)

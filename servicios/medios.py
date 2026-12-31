"""Biblioteca de imágenes del panel (etapa C): colección `medios`.

Cada documento es UNA foto, con sus archivos en el almacenamiento
(servicios.almacenamiento): varios tamaños WebP públicos y una copia maestra
privada. Las demás secciones (productos en D1, marca en E, portada en F)
guardan la referencia estándar {"medio_id": ObjectId} (ver referencia()) y
muestran la foto con urls()/srcset(): así, reemplazar una foto cambia lo que
ven todas sin tocar sus datos.

Ciclo de vida
  activo ──(papelera)──▶ papelera ──(30 días, o la dueña la vacía)──▶ borrada
     ▲                       │
     └──────(restaurar)──────┘
  Mientras se borran sus archivos el documento pasa por "borrando"; si algo
  falla a mitad de camino, la limpieza automática lo retoma.

Reemplazar una foto conserva su _id y genera archivos nuevos (versión
siguiente). Los archivos de la versión anterior se guardan en
`versiones_anteriores` y se borran a los PAPELERA_DIAS días.

"Dónde se usa": cada sección registra su propia fuente con
registrar_fuente() cuando se construye (D1, E, F). Desde D1 la usa
Productos (servicios.productos).
"""

import asyncio
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from starlette.concurrency import run_in_threadpool

import config
from database import db
from servicios import almacenamiento, imagenes
from servicios.almacenamiento import AlmacenamientoNoDisponible  # noqa: F401 (se reexporta)
from servicios.imagenes import ImagenInvalida  # noqa: F401 (se reexporta)

POR_PAGINA = 30
ALT_MAXIMO = 250
NOMBRE_MAXIMO = 120
BORRANDO_REINTENTO = timedelta(minutes=10)

# Como mucho dos fotos procesándose a la vez en este proceso: cada una usa
# bastante memoria y CPU.
_procesando = asyncio.Semaphore(2)


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(valor: datetime) -> datetime:
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


class MedioError(Exception):
    """Error con mensaje para el panel y código HTTP sugerido."""

    def __init__(self, mensaje: str, estado: int = 409, codigo: str = "medio", **extra):
        super().__init__(mensaje)
        self.mensaje, self.estado, self.codigo, self.extra = mensaje, estado, codigo, extra


# ---------------------------------------------------------------------------
# Dónde se usa (extensible)
# ---------------------------------------------------------------------------
@dataclass
class Uso:
    seccion: str              # "Productos", "Marca", "Portada"...
    texto: str                # qué lo usa: "Aros Celestes (foto principal)"
    url: str | None = None    # dónde editarlo en el panel


FuenteDeUso = Callable[[dict], Awaitable[list[Uso]]]
_fuentes: dict[str, FuenteDeUso] = {}


def registrar_fuente(nombre: str, funcion: FuenteDeUso) -> None:
    """Cada sección que use fotos registra cómo encontrar sus referencias.

    La función recibe el documento del medio y devuelve la lista de usos.
    Debe buscar la referencia estándar {"medio_id": medio["_id"]}.
    """
    _fuentes[nombre] = funcion


def quitar_fuente(nombre: str) -> None:
    _fuentes.pop(nombre, None)


class NoSePudoVerificar(MedioError):
    def __init__(self):
        super().__init__("No pudimos comprobar dónde se usa esta foto. Por seguridad no se borró: "
                         "probá de nuevo en unos minutos.", 503, "uso_desconocido")


async def usos(medio: dict) -> list[Uso]:
    """Todos los lugares donde se usa la foto. Si una fuente falla, no se adivina."""
    encontrados: list[Uso] = []
    for funcion in list(_fuentes.values()):
        try:
            encontrados.extend(await funcion(medio))
        except Exception:
            raise NoSePudoVerificar()
    return encontrados


def referencia(medio: dict) -> dict:
    """Cómo deben guardar las demás secciones una foto de la biblioteca."""
    return {"medio_id": medio["_id"]}


# ---------------------------------------------------------------------------
# Direcciones públicas (para las plantillas de la tienda y del panel)
# ---------------------------------------------------------------------------
def urls(medio: dict) -> list[dict]:
    """[{ancho, alto, url}] de menor a mayor."""
    destino = almacenamiento.actual()
    return [{"ancho": t["ancho"], "alto": t["alto"], "url": destino.url(t["clave"])}
            for t in sorted(medio.get("tamanos") or [], key=lambda t: t["ancho"])]


def srcset(medio: dict) -> str:
    return ", ".join(f"{u['url']} {u['ancho']}w" for u in urls(medio))


def url(medio: dict, ancho: int = 640) -> str | None:
    """La versión más chica que mida al menos `ancho` (o la mayor que haya)."""
    lista = urls(medio)
    if not lista:
        return None
    return next((u["url"] for u in lista if u["ancho"] >= ancho), lista[-1]["url"])


# ---------------------------------------------------------------------------
# Índices y límite de subidas
# ---------------------------------------------------------------------------
# Cuántas veces cambió en este proceso una foto ya subida (versión, texto
# alternativo o estado). servicios/contenido lo mira para saber que el contenido
# que tiene guardado en caché puede mostrar una foto vieja.
cambios = 0


def _hubo_cambio() -> None:
    global cambios
    cambios += 1


async def asegurar_indices() -> None:
    await db.medios.create_index([("tienda_id", 1), ("estado", 1), ("creado", -1)], name="biblioteca")
    # Una misma foto (mismo archivo) no se guarda dos veces en la tienda
    await db.medios.create_index([("tienda_id", 1), ("sha256", 1)], unique=True, name="huella_unica")
    await db.medios.create_index([("estado", 1), ("en_papelera_desde", 1)], name="papelera")
    await db.medios.create_index([("versiones_anteriores.reemplazada", 1)], name="versiones_viejas", sparse=True)
    await db.intentos_subida.create_index("fecha", expireAfterSeconds=3600, name="vence")
    await db.intentos_subida.create_index([("usuario", 1), ("fecha", -1)], name="por_usuario")
    await db.intentos_subida.create_index([("ip", 1), ("fecha", -1)], name="por_ip")


async def subidas_agotadas(usuario: str, ip: str) -> bool:
    """True si la cuenta o la IP ya subieron SUBIDAS_POR_HORA fotos en la última hora."""
    desde = ahora() - timedelta(hours=1)
    limite = config.SUBIDAS_POR_HORA
    return (await db.intentos_subida.count_documents({"usuario": usuario, "fecha": {"$gte": desde}}) >= limite
            or await db.intentos_subida.count_documents({"ip": ip, "fecha": {"$gte": desde}}) >= limite)


async def contar_subida(usuario: str, ip: str) -> None:
    await db.intentos_subida.insert_one({"usuario": usuario, "ip": ip, "fecha": ahora()})


def disponible() -> tuple[bool, str | None]:
    return almacenamiento.actual().disponible()


# ---------------------------------------------------------------------------
# Lectura
# ---------------------------------------------------------------------------
def _de_la_tienda(**filtro) -> dict:
    return {"tienda_id": config.TIENDA_ID, **filtro}


async def buscar(referencia_texto: str) -> dict | None:
    if not referencia_texto or not ObjectId.is_valid(referencia_texto):
        return None
    return await db.medios.find_one(_de_la_tienda(_id=ObjectId(referencia_texto),
                                                  estado={"$in": ["activo", "papelera"]}))


async def conteos() -> dict:
    filas = await (await db.medios.aggregate([
        {"$match": _de_la_tienda(estado={"$in": ["activo", "papelera"]})},
        {"$group": {"_id": "$estado", "n": {"$sum": 1}}}])).to_list()
    cuentas = {"activo": 0, "papelera": 0}
    cuentas.update({f["_id"]: f["n"] for f in filas})
    return cuentas


async def listar(estado: str = "activo", q: str | None = None, pagina: int = 1) -> dict:
    estado = estado if estado in ("activo", "papelera") else "activo"
    filtro = _de_la_tienda(estado=estado)
    q = (q or "").strip()[:60]
    if q:
        patron = {"$regex": re.escape(q), "$options": "i"}
        filtro["$or"] = [{"nombre": patron}, {"alt": patron}]
    total = await db.medios.count_documents(filtro)
    paginas = max(1, -(-total // POR_PAGINA))
    pagina = min(max(1, pagina), paginas)
    # En la papelera, primero las que se borran antes
    orden = [("en_papelera_desde", 1)] if estado == "papelera" else [("creado", -1)]
    documentos = await db.medios.find(filtro).sort(orden + [("_id", -1)]).skip(
        (pagina - 1) * POR_PAGINA).limit(POR_PAGINA).to_list()
    return {"estado": estado, "q": q, "total": total, "pagina": pagina, "paginas": paginas,
            "medios": [publico(m) for m in documentos]}


def publico(medio: dict) -> dict:
    """Lo que ven el panel y la API (sin claves privadas de la copia maestra)."""
    lista = urls(medio)
    desde = medio.get("en_papelera_desde")
    return {
        "id": str(medio["_id"]),
        "nombre": medio.get("nombre") or "Foto sin nombre",
        "alt": medio.get("alt") or "",
        "estado": medio.get("estado"),
        "version": medio.get("version", 1),
        "ancho": medio.get("ancho"),
        "alto": medio.get("alto"),
        "formato_original": medio.get("formato_original"),
        "bytes_original": medio.get("bytes_original"),
        "tamanos": lista,
        "srcset": srcset(medio),
        "vista": url(medio, 640),
        "grande": lista[-1]["url"] if lista else None,
        "creado": medio.get("creado"),
        "actualizado": medio.get("actualizado"),
        "subido_por": (medio.get("subido_por") or {}).get("usuario"),
        "en_papelera_desde": desde,
        "se_borra": _utc(desde) + timedelta(days=config.PAPELERA_DIAS) if desde else None,
        "reemplazos": len(medio.get("versiones_anteriores") or []),
    }


# ---------------------------------------------------------------------------
# Escritura
# ---------------------------------------------------------------------------
def nombre_limpio(nombre: str | None) -> str:
    """Nombre legible para buscar la foto. Nunca se usa como ruta de archivo."""
    texto = unicodedata.normalize("NFC", nombre or "")
    texto = re.split(r"[\\/]", texto)[-1]                       # sin carpetas
    texto = re.sub(r"\.(jpe?g|png|webp|heic|heif)$", "", texto, flags=re.I)
    texto = "".join(c for c in texto if unicodedata.category(c)[0] != "C")
    texto = re.sub(r"[\s_]+", " ", texto).strip(" .-")
    return texto[:NOMBRE_MAXIMO] or "Foto sin nombre"


def alt_limpio(alt: str | None) -> str:
    texto = unicodedata.normalize("NFC", alt or "")
    texto = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in texto)
    return re.sub(r"\s+", " ", texto).strip()[:ALT_MAXIMO]


def _segmento(texto: str, largo: int) -> str:
    return (re.sub(r"[^a-z0-9_-]", "", texto.lower()) or "x")[:largo]


def _base(medio_id: ObjectId, creado: datetime, version: int) -> str:
    entorno = {"produccion": "prod", "desarrollo": "dev"}.get(config.ENTORNO, _segmento(config.ENTORNO, 20))
    return (f"{entorno}/{_segmento(config.TIENDA_ID, 40)}/{creado:%Y}/{creado:%m}/{medio_id}/v{version}")


async def _procesar(datos: bytes) -> imagenes.Procesada:
    async with _procesando:
        return await run_in_threadpool(imagenes.procesar, datos)


def _archivos(medio_o_version: dict) -> list[tuple[str, bool]]:
    """[(clave, privado)] de una versión: sus tamaños públicos y su maestra."""
    lista = [(t["clave"], False) for t in medio_o_version.get("tamanos") or []]
    if medio_o_version.get("maestra"):
        lista.append((medio_o_version["maestra"]["clave"], True))
    return lista


async def _borrar_archivos(archivos: list[tuple[str, bool]]) -> None:
    destino = almacenamiento.actual()
    for clave, privado in archivos:
        await destino.borrar(clave, privado=privado)


async def _guardar(base: str, procesada: imagenes.Procesada) -> tuple[list[dict], dict]:
    """Sube los archivos de una versión. Si algo falla, borra lo que ya subió."""
    destino = almacenamiento.actual()
    guardados: list[tuple[str, bool]] = []
    tamanos = []
    try:
        for t in procesada.tamanos:
            clave = f"{base}-{t.ancho}.webp"
            await destino.guardar(clave, t.datos)
            guardados.append((clave, False))
            tamanos.append({"ancho": t.ancho, "alto": t.alto, "bytes": len(t.datos), "clave": clave})
        m = procesada.maestra
        clave = f"{base}-maestra.webp"
        await destino.guardar(clave, m.datos, privado=True)
        guardados.append((clave, True))
    except Exception:
        try:
            await _borrar_archivos(guardados)
        finally:
            raise
    return tamanos, {"ancho": m.ancho, "alto": m.alto, "bytes": len(m.datos), "clave": clave}


async def _auditar(accion: str, medio: dict, *, usuario: str | None, usuario_id=None, origen: str = "panel",
                   ip: str | None = None, agente: str | None = None, **extra) -> None:
    from servicios import auditoria
    quien = {"username": usuario, "_id": usuario_id} if usuario_id is not None else usuario
    await auditoria.registrar(accion, usuario=quien, ip=ip, agente=agente, origen=origen,
                              detalle={"medio": str(medio["_id"]), "nombre": medio.get("nombre"), **extra})


def _quien(usuario: str, usuario_id) -> dict:
    return {"usuario": usuario, "usuario_id": usuario_id}


async def subir(datos: bytes, nombre: str | None, *, usuario: str, usuario_id=None, ip: str | None = None,
                agente: str | None = None, origen: str = "panel") -> tuple[dict, bool]:
    """Procesa y guarda una foto nueva. Devuelve (medio, es_nueva).

    Si el mismo archivo ya está en la biblioteca (activo o en la papelera), no
    se guarda otra vez: devuelve el existente con es_nueva=False.
    """
    if not usuario:
        raise ValueError("Subir una foto necesita el usuario que lo hace.")
    ok, motivo = disponible()
    if not ok:
        raise AlmacenamientoNoDisponible(motivo)
    procesada = await _procesar(datos)
    existente = await db.medios.find_one(_de_la_tienda(sha256=procesada.sha256))
    if existente and existente.get("estado") in ("activo", "papelera"):
        return existente, False
    if existente:   # se está borrando justo ahora
        raise MedioError("Esa foto se está borrando de la biblioteca. Probá subirla de nuevo en unos minutos.")

    medio_id, momento = ObjectId(), ahora()
    tamanos, maestra = await _guardar(_base(medio_id, momento, 1), procesada)
    documento = {
        "_id": medio_id, "tienda_id": config.TIENDA_ID, "estado": "activo",
        "nombre": nombre_limpio(nombre), "alt": "", "version": 1,
        "ancho": procesada.ancho, "alto": procesada.alto, "formato_original": procesada.formato_original,
        "bytes_original": procesada.bytes_original, "sha256": procesada.sha256,
        "tamanos": tamanos, "maestra": maestra, "versiones_anteriores": [],
        "subido_por": _quien(usuario, usuario_id), "creado": momento, "actualizado": momento,
        "en_papelera_desde": None,
    }
    try:
        await db.medios.insert_one(documento)
    except DuplicateKeyError:
        # Otra subida del mismo archivo ganó por milisegundos: se usa esa
        await _borrar_archivos(_archivos({"tamanos": tamanos, "maestra": maestra}))
        return await db.medios.find_one(_de_la_tienda(sha256=procesada.sha256)), False
    except Exception:
        await _borrar_archivos(_archivos({"tamanos": tamanos, "maestra": maestra}))
        raise
    await _auditar("medio_subido", documento, usuario=usuario, usuario_id=usuario_id, origen=origen,
                   ip=ip, agente=agente)
    return documento, True


async def reemplazar(medio_id: ObjectId, datos: bytes, *, version_vista: int, usuario: str, usuario_id=None,
                     ip: str | None = None, agente: str | None = None) -> tuple[dict, bool]:
    """Cambia el archivo de una foto conservando su identificador (y sus usos)."""
    if not usuario:
        raise ValueError("Reemplazar una foto necesita el usuario que lo hace.")
    ok, motivo = disponible()
    if not ok:
        raise AlmacenamientoNoDisponible(motivo)
    medio = await db.medios.find_one(_de_la_tienda(_id=medio_id))
    if medio is None or medio.get("estado") != "activo":
        raise MedioError("Solo se puede reemplazar una foto activa (no en la papelera).")
    if medio.get("version", 1) != version_vista:
        raise MedioError("Esta foto cambió mientras la mirabas. Recargá la página.", codigo="medio_cambio")
    procesada = await _procesar(datos)
    if procesada.sha256 == medio.get("sha256"):
        return medio, False
    otro = await db.medios.find_one(_de_la_tienda(sha256=procesada.sha256))
    if otro:
        raise MedioError("Ese archivo ya está en la biblioteca como otra foto.", codigo="duplicada",
                         medio=str(otro["_id"]))

    momento, version = ahora(), medio.get("version", 1) + 1
    tamanos, maestra = await _guardar(_base(medio_id, medio["creado"], version), procesada)
    anterior = {"version": medio.get("version", 1), "sha256": medio.get("sha256"), "ancho": medio.get("ancho"),
                "alto": medio.get("alto"), "tamanos": medio.get("tamanos"), "maestra": medio.get("maestra"),
                "reemplazada": momento, "por": _quien(usuario, usuario_id)}
    try:
        actualizado = await db.medios.find_one_and_update(
            {"_id": medio_id, "estado": "activo", "version": version_vista},
            {"$set": {"version": version, "sha256": procesada.sha256, "ancho": procesada.ancho,
                      "alto": procesada.alto, "formato_original": procesada.formato_original,
                      "bytes_original": procesada.bytes_original, "tamanos": tamanos, "maestra": maestra,
                      "actualizado": momento},
             "$push": {"versiones_anteriores": anterior}},
            return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        actualizado = None
    if actualizado is None:
        await _borrar_archivos(_archivos({"tamanos": tamanos, "maestra": maestra}))
        raise MedioError("Esta foto cambió mientras la mirabas. Recargá la página.", codigo="medio_cambio")
    _hubo_cambio()
    await _auditar("medio_reemplazado", actualizado, usuario=usuario, usuario_id=usuario_id, ip=ip,
                   agente=agente, version=version)
    return actualizado, True


async def cambiar_alt(medio_id: ObjectId, alt: str, *, usuario: str, usuario_id=None, ip: str | None = None,
                      agente: str | None = None) -> dict:
    texto = alt_limpio(alt)
    medio = await db.medios.find_one(_de_la_tienda(_id=medio_id, estado={"$in": ["activo", "papelera"]}))
    if medio is None:
        raise MedioError("No encontramos esa foto.", 404)
    if medio.get("alt", "") == texto:
        return medio
    actualizado = await db.medios.find_one_and_update(
        {"_id": medio_id, "estado": {"$in": ["activo", "papelera"]}},
        {"$set": {"alt": texto, "actualizado": ahora()}}, return_document=ReturnDocument.AFTER)
    if actualizado is None:
        raise MedioError("No encontramos esa foto.", 404)
    _hubo_cambio()
    await _auditar("medio_alt", actualizado, usuario=usuario, usuario_id=usuario_id, ip=ip, agente=agente)
    return actualizado


class EnUso(MedioError):
    def __init__(self, lista: list[Uso]):
        super().__init__("Esta foto se está usando: primero cambiala en esos lugares.", 409, "en_uso",
                         usos=[asdict(u) for u in lista])


async def a_papelera(medio_id: ObjectId, *, usuario: str, usuario_id=None, ip: str | None = None,
                     agente: str | None = None) -> dict:
    medio = await db.medios.find_one(_de_la_tienda(_id=medio_id))
    if medio is None or medio.get("estado") not in ("activo", "papelera"):
        raise MedioError("No encontramos esa foto.", 404)
    if medio["estado"] == "papelera":
        return medio
    lista = await usos(medio)
    if lista:
        raise EnUso(lista)
    actualizado = await db.medios.find_one_and_update(
        {"_id": medio_id, "estado": "activo"},
        {"$set": {"estado": "papelera", "en_papelera_desde": ahora(), "actualizado": ahora()}},
        return_document=ReturnDocument.AFTER)
    if actualizado is None:
        raise MedioError("Esta foto cambió mientras la mirabas. Recargá la página.", codigo="medio_cambio")
    _hubo_cambio()
    # Segunda mirada: si justo entre el primer control y el cambio alguien la
    # eligió en otra sección, vuelve a la biblioteca. (Las secciones hacen el
    # control simétrico después de guardar: alguno de los dos lados lo ve.)
    try:
        lista = await usos(actualizado)
    except NoSePudoVerificar:
        lista = None
    if lista is None or lista:
        await db.medios.update_one({"_id": medio_id, "estado": "papelera",
                                    "en_papelera_desde": actualizado["en_papelera_desde"]},
                                   {"$set": {"estado": "activo", "en_papelera_desde": None}})
        _hubo_cambio()
        if lista is None:
            raise NoSePudoVerificar()
        raise EnUso(lista)
    await _auditar("medio_papelera", actualizado, usuario=usuario, usuario_id=usuario_id, ip=ip, agente=agente)
    return actualizado


async def restaurar(medio_id: ObjectId, *, usuario: str, usuario_id=None, ip: str | None = None,
                    agente: str | None = None) -> dict:
    medio = await db.medios.find_one(_de_la_tienda(_id=medio_id))
    if medio is None or medio.get("estado") not in ("activo", "papelera"):
        raise MedioError("No encontramos esa foto: puede que ya se haya borrado.", 404)
    if medio["estado"] == "activo":
        return medio
    actualizado = await db.medios.find_one_and_update(
        {"_id": medio_id, "estado": "papelera"},
        {"$set": {"estado": "activo", "en_papelera_desde": None, "actualizado": ahora()}},
        return_document=ReturnDocument.AFTER)
    if actualizado is None:
        raise MedioError("No encontramos esa foto: puede que ya se haya borrado.", 404)
    _hubo_cambio()
    await _auditar("medio_restaurado", actualizado, usuario=usuario, usuario_id=usuario_id, ip=ip, agente=agente)
    return actualizado


async def _terminar_borrado(medio: dict) -> None:
    """Borra todos los archivos de un medio en estado "borrando" y después el documento."""
    archivos = _archivos(medio)
    for anterior in medio.get("versiones_anteriores") or []:
        archivos += _archivos(anterior)
    await _borrar_archivos(archivos)
    await db.medios.delete_one({"_id": medio["_id"], "estado": "borrando"})


async def eliminar(medio_id: ObjectId, *, usuario: str | None, usuario_id=None, origen: str = "panel",
                   ip: str | None = None, agente: str | None = None) -> bool:
    """Borra del todo una foto que está en la papelera (archivos y documento).

    Devuelve True si la borró esta llamada. Antes vuelve a comprobar que no se
    use en ningún lado. Si dos borrados corren a la vez, solo uno la toma.
    """
    if origen != "sistema" and not usuario:
        raise ValueError("Borrar una foto necesita el usuario que lo hace.")
    medio = await db.medios.find_one(_de_la_tienda(_id=medio_id))
    if medio is None:
        raise MedioError("No encontramos esa foto: puede que ya se haya borrado.", 404)
    if medio.get("estado") != "papelera":
        raise MedioError("Solo se borran del todo las fotos que están en la papelera.")
    lista = await usos(medio)
    if lista:
        raise EnUso(lista)
    tomado = await db.medios.find_one_and_update(
        {"_id": medio_id, "estado": "papelera"},
        {"$set": {"estado": "borrando", "borrando_desde": ahora()}}, return_document=ReturnDocument.AFTER)
    if tomado is None:
        return False
    _hubo_cambio()
    await _terminar_borrado(tomado)
    await _auditar("medio_eliminado", tomado, usuario=usuario, usuario_id=usuario_id, origen=origen,
                   ip=ip, agente=agente)
    return True


async def vaciar_papelera(*, usuario: str, usuario_id=None, ip: str | None = None,
                          agente: str | None = None) -> dict:
    """Borra del todo lo que hay en la papelera, salvo lo que se esté usando."""
    borradas, en_uso = 0, 0
    for medio in await db.medios.find(_de_la_tienda(estado="papelera"), {"_id": 1}).to_list():
        try:
            if await eliminar(medio["_id"], usuario=usuario, usuario_id=usuario_id, ip=ip, agente=agente):
                borradas += 1
        except EnUso:
            en_uso += 1
        except MedioError as error:
            if error.estado != 404:
                raise
    from servicios import auditoria
    quien = {"username": usuario, "_id": usuario_id} if usuario_id is not None else usuario
    await auditoria.registrar("papelera_vaciada", usuario=quien, ip=ip, agente=agente,
                              detalle={"borradas": borradas, "en_uso": en_uso})
    return {"borradas": borradas, "en_uso": en_uso}


async def limpiar(momento: datetime | None = None) -> dict:
    """Tarea automática: borra lo que lleva PAPELERA_DIAS en la papelera, las
    versiones reemplazadas hace PAPELERA_DIAS y retoma borrados interrumpidos."""
    momento = momento or ahora()
    limite = momento - timedelta(days=config.PAPELERA_DIAS)
    resultado = {"fotos": 0, "versiones": 0, "retomadas": 0}

    for medio in await db.medios.find({"estado": "papelera", "en_papelera_desde": {"$lte": limite}},
                                      {"_id": 1}).to_list():
        try:
            if await eliminar(medio["_id"], usuario=None, origen="sistema"):
                resultado["fotos"] += 1
        except MedioError:
            continue   # en uso, ya borrada o no se pudo verificar: se reintenta en la próxima vuelta

    for medio in await db.medios.find({"estado": "borrando",
                                       "borrando_desde": {"$lte": momento - BORRANDO_REINTENTO}}).to_list():
        await _terminar_borrado(medio)
        resultado["retomadas"] += 1

    for medio in await db.medios.find({"versiones_anteriores.reemplazada": {"$lte": limite}}).to_list():
        for anterior in medio.get("versiones_anteriores") or []:
            if _utc(anterior["reemplazada"]) <= limite:
                await _borrar_archivos(_archivos(anterior))   # borrar dos veces no es un error
                await db.medios.update_one({"_id": medio["_id"]},
                                           {"$pull": {"versiones_anteriores": {"version": anterior["version"]}}})
                resultado["versiones"] += 1
    return resultado


async def hay_pendientes() -> bool:
    """¿Hay algo para limpiar aunque el almacenamiento no acepte subidas?"""
    return bool(await db.medios.find_one({"estado": {"$in": ["papelera", "borrando"]}}, {"_id": 1})
                or await db.medios.find_one({"versiones_anteriores.0": {"$exists": True}}, {"_id": 1}))

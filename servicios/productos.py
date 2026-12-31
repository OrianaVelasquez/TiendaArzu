"""Productos (etapa D1): lógica compartida por la tienda, la API con token y el panel.

Permisos: los decide quien llama (routers/productos.py con usuario_con_permiso,
panel/api.py con requiere_permiso). Validación de formato: models/producto.py.
Acá vive el resto: qué ve la tienda, cómo se guardan los cambios sin pisar
el stock ni el trabajo de otra persona, la relación con la biblioteca de
imágenes y la auditoría.

Estados
  publicado ◀──(publicar / ocultar)──▶ borrador
      │                                    │
      └────────(archivar)──▶ archivado ◀───┘
                               │  (restaurar: vuelve al estado que tenía)
                               └──(borrar del todo: solo la dueña, sin pedidos pendientes de pago)
  Los productos anteriores al panel no tienen `estado`: cuentan como publicados.
  Solo los publicados se ven en la tienda y se pueden comprar.

Fotos
  `imagenes`: [{"medio_id": ObjectId}] de la biblioteca (servicios.medios); la
  primera es la principal. `fotos` (en la base) guarda solo las direcciones
  anteriores a la biblioteca (/static/fotos/...): se siguen mostrando hasta que
  se quiten. Lo que recibe la tienda en `fotos` se arma al leer: primero las de
  la biblioteca (versión de 1280 px, solo las activas) y después las anteriores.

Colores (etapa D2)
  `variantes`: [{"id", "nombre", "hex", "stock", "activa", "orden"}]. El id no
  cambia nunca; el carrito y los pedidos lo usan. `stock` del producto es
  siempre la suma del stock de todos sus colores (habilitados o no): cada
  escritura que mueve el stock de un color mueve el total en la misma
  operación. La tienda solo ve y vende los colores habilitados.
  Modos: "simple" (sin colores), "variantes" (stock por color) y
  "compartido" (productos anteriores con `colores` y un solo stock, que se
  siguen vendiendo igual hasta que se separen desde el panel).
"""

import logging
import re
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument

import config
from database import client, db
from models.producto import CATEGORIAS, categoria_canonica, nuevo_id_variante, singular
from servicios import auditoria, medios

log = logging.getLogger("arzu.productos")

ESTADOS = ("publicado", "borrador", "archivado")
NOMBRES_ESTADO = {"publicado": "En la tienda", "borrador": "Borrador", "archivado": "Archivado"}
POR_PAGINA = 30
LIMITE_TIENDA = 500
ANCHO_TIENDA = 1280


def ahora() -> datetime:
    return datetime.now(timezone.utc)


class ProductoError(Exception):
    def __init__(self, mensaje: str, estado: int = 409, codigo: str = "producto", **extra):
        super().__init__(mensaje)
        self.mensaje, self.estado, self.codigo, self.extra = mensaje, estado, codigo, extra


def _no_existe() -> ProductoError:
    return ProductoError("No encontramos ese producto.", 404, "no_existe")


# ---------------------------------------------------------------------------
# Filtros
# ---------------------------------------------------------------------------
def de_la_tienda(*condiciones: dict) -> dict:
    """Productos de esta tienda. Los anteriores al panel no tienen tienda_id."""
    return {"$and": [{"$or": [{"tienda_id": config.TIENDA_ID}, {"tienda_id": {"$exists": False}}]},
                     *condiciones]}


VISIBLE = {"estado": {"$nin": ["borrador", "archivado"]}}


def _con_estado(estado: str) -> dict:
    """El campo puede faltar en los productos viejos: falta = publicado."""
    if estado == "publicado":
        return VISIBLE
    return {"estado": estado}


def _con_version(version: int) -> dict:
    return {"$or": [{"version": 0}, {"version": {"$exists": False}}]} if version == 0 else {"version": version}


def _con_stock(stock: int) -> dict:
    return {"$or": [{"stock": 0}, {"stock": {"$exists": False}}, {"stock": None}]} if stock == 0 else {"stock": stock}


def estado_de(producto: dict) -> str:
    estado = producto.get("estado")
    return estado if estado in ESTADOS else "publicado"


def como_id(referencia) -> ObjectId | None:
    if isinstance(referencia, ObjectId):
        return referencia
    return ObjectId(referencia) if isinstance(referencia, str) and ObjectId.is_valid(referencia) else None


async def asegurar_indices() -> None:
    await db.productos.create_index([("tienda_id", 1), ("estado", 1), ("categoria", 1)], name="catalogo")
    await db.productos.create_index("imagenes.medio_id", name="por_foto", sparse=True)


# ---------------------------------------------------------------------------
# Fotos
# ---------------------------------------------------------------------------
def _url_segura(valor) -> bool:
    """Direcciones de fotos anteriores a la biblioteca que se pueden mostrar."""
    if not isinstance(valor, str):
        return False
    valor = valor.strip()
    return bool(valor) and "\\" not in valor and not any(c.isspace() for c in valor) and (
        (valor.startswith("/") and not valor.startswith("//")) or valor.startswith("https://"))


def fotos_anteriores(producto: dict) -> list[str]:
    return [f.strip() for f in producto.get("fotos") or [] if _url_segura(f)]


def _ids_imagenes(producto: dict) -> list[ObjectId]:
    return [r["medio_id"] for r in producto.get("imagenes") or []
            if isinstance(r, dict) and isinstance(r.get("medio_id"), ObjectId)]


async def _medios(productos: list[dict], estados=("activo",)) -> dict[ObjectId, dict]:
    ids = {i for p in productos for i in _ids_imagenes(p)}
    if not ids:
        return {}
    encontrados = await db.medios.find({"_id": {"$in": list(ids)}, "tienda_id": config.TIENDA_ID,
                                        "estado": {"$in": list(estados)}}).to_list()
    return {m["_id"]: m for m in encontrados}


def _fotos(producto: dict, mapa: dict) -> list[str]:
    de_biblioteca = [medios.url(mapa[i], ANCHO_TIENDA) for i in _ids_imagenes(producto)
                     if i in mapa and mapa[i].get("estado") == "activo"]
    return [u for u in de_biblioteca if u] + fotos_anteriores(producto)


def tiene_fotos(producto: dict) -> bool:
    """Para el tablero: cuenta las de la biblioteca y las anteriores."""
    return bool(_ids_imagenes(producto)) or bool(fotos_anteriores(producto))


# ---------------------------------------------------------------------------
# Colores con stock propio (variantes)
# ---------------------------------------------------------------------------
# Pedidos que todavía pueden devolver stock si se cancelan o vencen
ABIERTOS = ("pendiente_pago", "pagado", "preparando")


def _unidades(valor) -> int:
    try:
        return max(0, int(valor or 0))
    except (TypeError, ValueError):
        return 0


def variantes_de(producto: dict) -> list[dict]:
    """Los colores del producto, en el orden elegido en el panel."""
    validas = [v for v in producto.get("variantes") or [] if isinstance(v, dict) and isinstance(v.get("id"), str)]
    return sorted(validas, key=lambda v: v.get("orden") if isinstance(v.get("orden"), int) else 0)


def tiene_variantes(producto: dict) -> bool:
    return bool(variantes_de(producto))


def modo(producto: dict) -> str:
    if tiene_variantes(producto):
        return "variantes"
    return "compartido" if [c for c in producto.get("colores") or [] if isinstance(c, str)] else "simple"


def activa(variante: dict) -> bool:
    return variante.get("activa", True) is not False


def stock_vendible(producto: dict) -> int:
    """Lo que se puede comprar: en productos con colores, la suma de los habilitados."""
    if tiene_variantes(producto):
        return sum(_unidades(v.get("stock")) for v in variantes_de(producto) if activa(v))
    return _unidades(producto.get("stock"))


def stock_consistente(producto: dict) -> bool:
    """El total guardado tiene que ser la suma de los colores. Si no, se avisa (nunca se corrige solo)."""
    if not tiene_variantes(producto):
        return True
    return sum(_unidades(v.get("stock")) for v in variantes_de(producto)) == _unidades(producto.get("stock"))


def buscar_variante(producto: dict, variante_id: str | None) -> dict | None:
    return next((v for v in variantes_de(producto) if v["id"] == variante_id), None) if variante_id else None


def copia_variante(variante: dict) -> dict:
    """Lo que guarda un pedido: queda igual aunque después se cambie o se quite el color."""
    return {"id": variante["id"], "nombre": variante.get("nombre"), "hex": variante.get("hex")}


def resolver_variante(producto: dict, variante_id: str | None, color: str | None) -> tuple[dict | None, str | None, str | None]:
    """Qué color se está comprando. Devuelve (variante, código de error, mensaje).

    Nunca elige otro color por su cuenta: un carrito anterior que solo guardó el
    código se acepta si ese código es exactamente el de un único color habilitado.
    """
    nombre = producto.get("nombre") or "un producto"
    if not tiene_variantes(producto):
        if variante_id:
            return None, "sin_colores", f"{nombre} no tiene colores para elegir. Actualizá tu carrito."
        return None, None, None
    if variante_id:
        v = buscar_variante(producto, variante_id)
        if v is None or not activa(v):
            cual = f"El color {v.get('nombre')} de {nombre}" if v else f"El color elegido de {nombre}"
            return None, "color", f"{cual} ya no está disponible. Elegí otro color o quitalo del carrito."
        return v, None, None
    if color:
        codigo = str(color).strip().lower()
        iguales = [v for v in variantes_de(producto) if v.get("hex") == codigo]
        habilitados = [v for v in iguales if activa(v)]
        if len(habilitados) == 1:
            return habilitados[0], None, None
        if iguales and not habilitados:
            return None, "color", f"El color elegido de {nombre} ya no está disponible. Elegí otro color o quitalo del carrito."
    return None, "elegir_color", f"Elegí un color para {nombre}."


# ---------------------------------------------------------------------------
# Lo que ve la tienda (catálogo, API pública, carrito y checkout)
# ---------------------------------------------------------------------------
def _para_tienda(producto: dict, mapa: dict) -> dict:
    if tiene_variantes(producto):
        habilitadas = [v for v in variantes_de(producto) if activa(v)]
        variantes = [{"id": v["id"], "nombre": v.get("nombre"), "hex": v.get("hex"), "stock": _unidades(v.get("stock"))}
                     for v in habilitadas]
        colores = [v["hex"] for v in variantes if isinstance(v.get("hex"), str)]
    else:
        variantes = []
        colores = [c for c in producto.get("colores") or [] if isinstance(c, str)]
    return {
        "_id": str(producto["_id"]),
        "nombre": producto.get("nombre"),
        "categoria": producto.get("categoria"),
        "tipo": producto.get("tipo"),
        "precio": producto.get("precio"),
        "colores": colores,
        "variantes": variantes,
        "fotos": _fotos(producto, mapa),
        "stock": stock_vendible(producto),
        "descripcion": producto.get("descripcion") or "",
    }


async def catalogo(categoria: str | None = None) -> list[dict]:
    condiciones = [VISIBLE]
    if categoria is not None:
        # La misma categoría escrita como la guarda el panel o como la guardaban antes
        opciones = {categoria}
        canonica = categoria_canonica(categoria)
        if canonica:
            opciones |= {canonica, singular(canonica)}
        condiciones.append({"categoria": {"$in": sorted(opciones)}})
    productos = await db.productos.find(de_la_tienda(*condiciones)).sort("_id", 1).limit(LIMITE_TIENDA).to_list()
    mapa = await _medios(productos)
    return [_para_tienda(p, mapa) for p in productos]


async def uno_para_tienda(referencia: str) -> dict | None:
    oid = como_id(referencia)
    if oid is None:
        return None
    producto = await db.productos.find_one(de_la_tienda({"_id": oid}, VISIBLE))
    if producto is None:
        return None
    return _para_tienda(producto, await _medios([producto]))


async def visibles_por_id(ids: list[str]) -> dict[str, dict]:
    """Para el checkout: documentos de los productos publicados, con `fotos` ya armadas."""
    oids = [ObjectId(i) for i in ids if ObjectId.is_valid(i)]
    if not oids:
        return {}
    productos = await db.productos.find(de_la_tienda({"_id": {"$in": oids}}, VISIBLE)).to_list()
    mapa = await _medios(productos)
    return {str(p["_id"]): {**p, "fotos": _fotos(p, mapa)} for p in productos}


# ---------------------------------------------------------------------------
# Lo que ve el panel
# ---------------------------------------------------------------------------
async def buscar(referencia) -> dict | None:
    oid = como_id(referencia)
    if oid is None:
        return None
    return await db.productos.find_one(de_la_tienda({"_id": oid}))


def _imagen_panel(medio_id: ObjectId, mapa: dict) -> dict:
    m = mapa.get(medio_id)
    if m is None:
        return {"id": str(medio_id), "estado": "falta", "nombre": "Foto que ya no está en la biblioteca",
                "vista": None, "alt": ""}
    return {"id": str(medio_id), "estado": m.get("estado"), "nombre": m.get("nombre") or "Foto sin nombre",
            "vista": medios.url(m, 640), "alt": m.get("alt") or ""}


def para_panel(producto: dict, mapa: dict) -> dict:
    estado = estado_de(producto)
    imagenes = [_imagen_panel(i, mapa) for i in _ids_imagenes(producto)]
    anteriores = fotos_anteriores(producto)
    principal = next((i["vista"] for i in imagenes if i["estado"] == "activo"), None) or (
        anteriores[0] if anteriores else None)
    stock = max(0, int(producto.get("stock") or 0))
    variantes = [{"id": v["id"], "nombre": v.get("nombre") or "", "hex": v.get("hex") or "",
                  "stock": _unidades(v.get("stock")), "activa": activa(v),
                  "agotada": activa(v) and _unidades(v.get("stock")) == 0,
                  "stock_bajo": activa(v) and 0 < _unidades(v.get("stock")) <= config.STOCK_BAJO}
                 for v in variantes_de(producto)]
    habilitadas = [v for v in variantes if v["activa"]]
    agotadas = [v["nombre"] for v in habilitadas if v["agotada"]]
    resumen = ""
    if variantes:
        resumen = f"{len(variantes)} {'color' if len(variantes) == 1 else 'colores'}"
        if agotadas:
            resumen += " · " + (f"{agotadas[0]} sin stock" if len(agotadas) == 1 else f"{len(agotadas)} sin stock")
    vendible = stock_vendible(producto)
    return {
        "id": str(producto["_id"]),
        "nombre": producto.get("nombre") or "Producto sin nombre",
        "categoria": categoria_canonica(producto.get("categoria")) or "",
        "categoria_original": producto.get("categoria") or "",
        "categoria_nombre": CATEGORIAS.get(categoria_canonica(producto.get("categoria")) or "",
                                           (producto.get("categoria") or "Sin categoría").capitalize()),
        "tipo": producto.get("tipo") or "",
        "precio": producto.get("precio"),
        "colores": [c for c in producto.get("colores") or [] if isinstance(c, str)],
        "descripcion": producto.get("descripcion") or "",
        "stock": stock,
        "stock_vendible": vendible,
        "stock_bajo": (0 < vendible <= config.STOCK_BAJO) or any(v["stock_bajo"] for v in variantes),
        "modo": modo(producto),
        "variantes": variantes,
        "colores_resumen": resumen,
        "hay_agotados": bool(agotadas),
        "stock_inconsistente": not stock_consistente(producto),
        "estado": estado,
        "estado_nombre": NOMBRES_ESTADO[estado],
        "estado_previo": producto.get("estado_previo"),
        "version": int(producto.get("version") or 0),
        "imagenes": imagenes,
        "fotos_anteriores": anteriores,
        "principal": principal,
        "creado": producto.get("creado"),
        "actualizado": producto.get("actualizado"),
        "actualizado_por": (producto.get("actualizado_por") or {}).get("usuario"),
        "archivado_en": producto.get("archivado_en"),
    }


async def detalle_panel(producto: dict) -> dict:
    datos = para_panel(producto, await _medios([producto], estados=("activo", "papelera")))
    if datos["variantes"]:
        # Para el panel: un color con pedidos abiertos no se puede quitar (se deshabilita)
        abiertos = await abiertos_por_color(producto["_id"])
        for v in datos["variantes"]:
            v["abiertos"] = abiertos.get(v["id"], 0)
    elif datos["modo"] != "variantes":
        datos["abiertos"] = await pedidos_abiertos(producto["_id"])
    if datos["stock_inconsistente"]:
        log.error("Stock por color desincronizado en el producto %s: total %s, colores %s", producto["_id"],
                  producto.get("stock"), [v.get("stock") for v in variantes_de(producto)])
    return datos


async def pedidos_abiertos(producto_id: ObjectId, variante_id: str | None = None, *, session=None) -> int:
    """Pedidos que todavía pueden devolver stock: pendientes de pago, pagados o en preparación."""
    item = {"producto_id": str(producto_id)}
    if variante_id:
        item["variante.id"] = variante_id
    return await db.pedidos.count_documents(
        {"estado": {"$in": list(ABIERTOS)}, "stock_estado": {"$in": ["reservado", "confirmado"]},
         "items": {"$elemMatch": item}}, session=session)


async def abiertos_por_color(producto_id: ObjectId) -> dict[str, int]:
    """Para el panel: cuántos pedidos abiertos tiene cada color (no se puede quitar mientras tenga)."""
    filas = await (await db.pedidos.aggregate([
        {"$match": {"estado": {"$in": list(ABIERTOS)}, "stock_estado": {"$in": ["reservado", "confirmado"]},
                    "items.producto_id": str(producto_id)}},
        {"$unwind": "$items"},
        {"$match": {"items.producto_id": str(producto_id), "items.variante.id": {"$type": "string"}}},
        {"$group": {"_id": {"pedido": "$_id", "color": "$items.variante.id"}}},
        {"$group": {"_id": "$_id.color", "n": {"$sum": 1}}},
    ])).to_list()
    return {f["_id"]: f["n"] for f in filas}


async def conteos() -> dict:
    filas = await (await db.productos.aggregate([
        {"$match": de_la_tienda()},
        {"$group": {"_id": {"$ifNull": ["$estado", "publicado"]}, "n": {"$sum": 1}}}])).to_list()
    cuentas = {e: 0 for e in ESTADOS}
    for f in filas:
        cuentas[f["_id"] if f["_id"] in ESTADOS else "publicado"] += f["n"]
    return cuentas


async def listar(estado: str = "publicado", q: str | None = None, categoria: str | None = None,
                 pagina: int = 1) -> dict:
    estado = estado if estado in ESTADOS else "publicado"
    condiciones = [_con_estado(estado)]
    q = (q or "").strip()[:60]
    if q:
        patron = {"$regex": re.escape(q), "$options": "i"}
        condiciones.append({"$or": [{"nombre": patron}, {"tipo": patron}, {"descripcion": patron}]})
    canonica = categoria_canonica(categoria) if categoria else None
    if canonica:
        uno = singular(canonica)
        condiciones.append({"categoria": {"$in": [canonica, uno, canonica.capitalize(), uno.capitalize()]}})
    filtro = de_la_tienda(*condiciones)
    total = await db.productos.count_documents(filtro)
    paginas = max(1, -(-total // POR_PAGINA))
    pagina = min(max(1, pagina), paginas)
    orden = [("archivado_en", -1)] if estado == "archivado" else [("nombre", 1)]
    documentos = await db.productos.find(filtro).collation({"locale": "es", "strength": 1}).sort(
        orden + [("_id", 1)]).skip((pagina - 1) * POR_PAGINA).limit(POR_PAGINA).to_list()
    mapa = await _medios(documentos, estados=("activo", "papelera"))
    return {"estado": estado, "q": q, "categoria": canonica or "", "total": total, "pagina": pagina,
            "paginas": paginas, "productos": [para_panel(p, mapa) for p in documentos]}


# ---------------------------------------------------------------------------
# Auditoría
# ---------------------------------------------------------------------------
def _quien(usuario: dict) -> dict:
    return {"usuario": usuario.get("username"), "usuario_id": usuario.get("_id")}


async def _auditar(accion: str, producto: dict, *, usuario: dict, origen: str, ip: str | None,
                   agente: str | None, **extra) -> None:
    await auditoria.registrar(accion, usuario=usuario, ip=ip, agente=agente, origen=origen,
                              detalle={"producto": str(producto["_id"]), "nombre": producto.get("nombre"), **extra})


# ---------------------------------------------------------------------------
# Fotos de la biblioteca: validar y vigilar
# ---------------------------------------------------------------------------
async def _referencias(ids: list[str]) -> list[dict]:
    """Cada id tiene que ser una foto activa de esta tienda. Devuelve las referencias estándar."""
    oids = [ObjectId(i) for i in ids]
    if not oids:
        return []
    encontrados = {m["_id"]: m for m in await db.medios.find(
        {"_id": {"$in": oids}, "tienda_id": config.TIENDA_ID}, {"estado": 1, "nombre": 1}).to_list()}
    for oid in oids:
        m = encontrados.get(oid)
        if m is None or m.get("estado") not in ("activo", "papelera"):
            raise ProductoError("Una de las fotos ya no está en la biblioteca. Elegila de nuevo.", 422,
                                "foto_no_disponible", medio=str(oid))
        if m["estado"] != "activo":
            raise ProductoError(f"La foto «{m.get('nombre') or 'sin nombre'}» está en la papelera. "
                                "Restaurala desde Imágenes o elegí otra.", 422, "foto_en_papelera", medio=str(oid))
    return [{"medio_id": oid} for oid in oids]


async def _fotos_siguen_activas(referencias: list[dict]) -> bool:
    """Después de guardar: ¿alguien mandó a la papelera una de esas fotos justo entretanto?

    servicios.medios.a_papelera hace el control simétrico (vuelve a mirar los usos
    después de mover la foto), así que alguno de los dos lados siempre lo ve.
    """
    oids = [r["medio_id"] for r in referencias]
    if not oids:
        return True
    activas = await db.medios.count_documents({"_id": {"$in": oids}, "tienda_id": config.TIENDA_ID,
                                               "estado": "activo"})
    return activas == len(set(oids))


async def _usos_en_productos(medio: dict) -> list[medios.Uso]:
    """Fuente de «Dónde se usa» de la biblioteca de imágenes."""
    encontrados = await db.productos.find(
        de_la_tienda({"imagenes.medio_id": medio["_id"]}), {"nombre": 1, "estado": 1, "imagenes": 1}
    ).sort("nombre", 1).limit(100).to_list()
    usos = []
    for p in encontrados:
        notas = []
        if _ids_imagenes(p)[:1] == [medio["_id"]]:
            notas.append("foto principal")
        if estado_de(p) != "publicado":
            notas.append(NOMBRES_ESTADO[estado_de(p)].lower())
        texto = (p.get("nombre") or "Producto sin nombre") + (f" ({', '.join(notas)})" if notas else "")
        usos.append(medios.Uso("Productos", texto, f"/admin/productos/{p['_id']}"))
    return usos


medios.registrar_fuente("productos", _usos_en_productos)


# ---------------------------------------------------------------------------
# Escrituras
# ---------------------------------------------------------------------------
async def crear(datos, *, usuario: dict, origen: str = "panel", ip: str | None = None,
                agente: str | None = None) -> dict:
    """datos: models.producto.ProductoNuevo (ya validado)."""
    referencias = await _referencias(datos.imagenes)
    momento = ahora()
    variantes = _variantes_nuevas(getattr(datos, "variantes", None) or [])
    # Con colores, el total es siempre la suma de los colores
    stock = sum(v["stock"] for v in variantes) if variantes else datos.stock
    documento = {
        "_id": ObjectId(), "tienda_id": config.TIENDA_ID,
        "nombre": datos.nombre, "categoria": datos.categoria, "tipo": datos.tipo,
        "precio": datos.precio, "colores": [], "descripcion": datos.descripcion,
        "imagenes": referencias, "fotos": [], "stock": stock, "estado": datos.estado,
        "version": 1, "creado": momento, "actualizado": momento,
        "creado_por": _quien(usuario), "actualizado_por": _quien(usuario),
    }
    if variantes:
        documento["variantes"] = variantes
    await db.productos.insert_one(documento)
    if not await _fotos_siguen_activas(referencias):
        await db.productos.delete_one({"_id": documento["_id"], "version": 1})
        raise ProductoError("Una de las fotos se mandó a la papelera mientras guardabas. Elegí otra.", 409,
                            "foto_en_papelera")
    extra = {"colores": [{"color": v["nombre"], "stock": v["stock"]} for v in variantes]} if variantes else {}
    await _auditar("producto_creado", documento, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   estado=datos.estado, precio=datos.precio, stock=stock, **extra)
    await _guardar_en_paleta(getattr(datos, "variantes", None) or [], usuario=usuario, origen=origen, ip=ip,
                             agente=agente)
    return documento


async def _guardar_en_paleta(pedidas: list, **contexto) -> None:
    """Colores creados desde la ficha con «Guardar también en la paleta». Si ya hay uno con ese nombre, no se toca."""
    from servicios import colores as paleta
    for v in pedidas:
        if getattr(v, "a_paleta", False):
            await paleta.crear_si_falta(v.nombre, v.hex, **contexto)


def _variantes_nuevas(pedidas: list, desde: int = 0, usados: set[str] | None = None) -> list[dict]:
    """Arma los colores a guardar, cada uno con un id nuevo que no se repite en el producto."""
    usados = set(usados or ())
    salida = []
    for i, v in enumerate(pedidas):
        vid = nuevo_id_variante()
        while vid in usados:
            vid = nuevo_id_variante()
        usados.add(vid)
        stock = getattr(v, "stock", None)
        if stock is None:
            stock = getattr(v, "stock_inicial", None) or 0
        salida.append({"id": vid, "nombre": v.nombre, "hex": v.hex, "stock": int(stock),
                       "activa": bool(v.activa), "orden": desde + i})
    return salida


CAMPOS_EDITABLES = ("nombre", "categoria", "tipo", "precio", "colores", "descripcion", "imagenes", "fotos")
NOMBRES_CAMPO = {"nombre": "nombre", "categoria": "categoría", "tipo": "tipo", "precio": "precio",
                 "colores": "colores", "descripcion": "descripción", "imagenes": "fotos", "fotos": "fotos"}


async def editar(producto_id: ObjectId, datos, *, usuario: dict, origen: str = "panel", ip: str | None = None,
                 agente: str | None = None) -> tuple[dict, list[str]]:
    """datos: models.producto.ProductoCambios. Nunca toca el stock ni el estado.

    Devuelve (producto, campos que cambiaron). Si `datos.version` no coincide
    con la actual, alguien guardó entretanto: 409 en vez de pisar su trabajo.
    """
    actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}))
    if actual is None:
        raise _no_existe()
    version = int(actual.get("version") or 0)
    if datos.version is not None and datos.version != version:
        raise ProductoError("Alguien guardó cambios en este producto mientras lo editabas. "
                            "Recargá la página para ver la versión actual.", 409, "producto_cambio")

    anteriores = fotos_anteriores(actual)
    if datos.fotos_anteriores is None:
        fotos = actual.get("fotos") or []          # la API no toca las fotos anteriores
    else:
        pedidas = [f.strip() for f in datos.fotos_anteriores if isinstance(f, str)]
        if any(f not in anteriores for f in pedidas):
            raise ProductoError("Las fotos anteriores solo se pueden quitar, no agregar.", 422, "fotos_anteriores")
        fotos = [f for f in anteriores if f in pedidas]

    previas = [r for r in actual.get("imagenes") or [] if isinstance(r, dict)]
    ids_previos = [str(r.get("medio_id")) for r in previas]
    # Las fotos que ya tenía se aceptan aunque ahora estén en la papelera (para poder quitarlas
    # o reordenar sin trabas); las nuevas tienen que estar activas.
    nuevas = [i for i in datos.imagenes if i not in ids_previos]
    await _referencias(nuevas)
    referencias = [{"medio_id": ObjectId(i)} for i in datos.imagenes]

    colores = _colores_editados(actual, datos.colores, datos.variantes)
    plan = _plan_colores(actual, datos.variantes) if tiene_variantes(actual) and datos.variantes is not None else None

    nuevos = {"nombre": datos.nombre, "categoria": datos.categoria, "tipo": datos.tipo, "precio": datos.precio,
              "colores": colores, "descripcion": datos.descripcion, "imagenes": referencias, "fotos": fotos}
    viejos = {c: actual.get(c) for c in CAMPOS_EDITABLES}
    viejos["imagenes"] = [{"medio_id": r.get("medio_id")} for r in previas]
    viejos["fotos"] = actual.get("fotos") or []
    viejos["colores"] = actual.get("colores") or []
    cambios = [c for c in CAMPOS_EDITABLES if nuevos[c] != viejos[c]
               and not (c in ("tipo", "descripcion") and not nuevos[c] and not viejos[c])]
    cambios_color = plan["cambios"] if plan else []
    if not cambios and not cambios_color:
        return actual, []

    momento = ahora()
    sets = {**{c: nuevos[c] for c in CAMPOS_EDITABLES}, "actualizado": momento,
            "actualizado_por": _quien(usuario), "tienda_id": actual.get("tienda_id", config.TIENDA_ID)}

    async def operacion(session):
        # 1. Datos y colores existentes, uno por uno por su id: el stock de cada color no se toca.
        resultado = await db.productos.find_one_and_update(
            {"_id": producto_id, **_con_version(version)},
            {"$set": {**sets, **(plan["sets"] if plan else {})}, "$inc": {"version": 1}},
            array_filters=(plan["filtros"] or None) if plan else None,
            return_document=ReturnDocument.AFTER, session=session)
        if resultado is None:
            raise ProductoError("Alguien guardó cambios en este producto mientras lo editabas. "
                                "Recargá la página para ver la versión actual.", 409, "producto_cambio")
        # 2. Colores nuevos, con su stock inicial sumado al total en la misma operación.
        if plan and plan["nuevas"]:
            resultado = await db.productos.find_one_and_update(
                {"_id": producto_id},
                {"$push": {"variantes": {"$each": plan["nuevas"]}},
                 "$inc": {"stock": sum(v["stock"] for v in plan["nuevas"])}},
                return_document=ReturnDocument.AFTER, session=session)
        return resultado

    async with client.start_session() as session:
        actualizado = await session.with_transaction(operacion)

    if nuevas and not await _fotos_siguen_activas([{"medio_id": ObjectId(i)} for i in nuevas]):
        # Se deshace solo lo de las fotos, y solo si nadie volvió a guardar
        await db.productos.update_one({"_id": producto_id, "version": actualizado["version"]},
                                      {"$set": {"imagenes": viejos["imagenes"]}, "$inc": {"version": 1}})
        raise ProductoError("Una de las fotos se mandó a la papelera mientras guardabas. Elegí otra.", 409,
                            "foto_en_papelera")

    if cambios:
        extra = {"cambios": [NOMBRES_CAMPO[c] for c in cambios if c != "fotos" or "imagenes" not in cambios]}
        if "precio" in cambios:
            extra.update(precio_antes=viejos["precio"], precio_despues=nuevos["precio"])
        await _auditar("producto_editado", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                       **extra)
    if cambios_color:
        await _auditar("producto_colores", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                       cambios=cambios_color)
        await _guardar_en_paleta([v for v in datos.variantes if v.id is None], usuario=usuario, origen=origen,
                                 ip=ip, agente=agente)
    return actualizado, cambios + (["colores"] if cambios_color and "colores" not in cambios else [])


def _colores_editados(actual: dict, pedidos: list[str] | None, variantes: list | None) -> list[str]:
    """`colores` (el campo anterior a D2): qué queda guardado después de editar."""
    guardados = [c for c in actual.get("colores") or [] if isinstance(c, str)]
    if tiene_variantes(actual):
        # En productos con stock por color, `colores` no se usa: la tienda lo arma con los colores habilitados.
        if pedidos is not None and pedidos not in ([], [v.get("hex") for v in variantes_de(actual) if activa(v)]):
            raise ProductoError("Este producto tiene stock por color: los colores se cambian en «variantes».", 422,
                                "colores")
        return guardados
    if variantes is not None:
        raise ProductoError("Para que este producto tenga stock por color, separá su stock con «Separar el stock "
                            "por color»: así el reparto suma exactamente las unidades que tiene.", 422, "sin_colores")
    if pedidos is None:
        return guardados
    # Productos anteriores con colores compartidos: solo se pueden quitar colores.
    if any(c not in [g.strip().lower() for g in guardados] for c in pedidos):
        raise ProductoError("Los colores compartidos solo se pueden quitar. Para agregar colores, separá el stock "
                            "por color.", 422, "colores")
    return pedidos


def _plan_colores(actual: dict, pedidas: list) -> dict:
    """Qué cambia en los colores. Nunca reescribe la lista entera, así una venta simultánea no se pisa."""
    existentes = {v["id"]: v for v in variantes_de(actual)}
    ids = [v.id for v in pedidas if v.id]
    if any(i not in existentes for i in ids):
        raise ProductoError("Uno de los colores ya no existe en este producto. Recargá la página.", 409,
                            "producto_cambio")
    if set(existentes) - set(ids):
        raise ProductoError("Para quitar un color usá «Quitar» en ese color: así se controla que no tenga stock "
                            "ni pedidos abiertos.", 422, "quitar_color")
    sets, filtros, cambios = {}, [], []
    for posicion, v in enumerate(pedidas):
        if not v.id:
            continue
        e = existentes[v.id]
        nuevo = {}
        if v.nombre != e.get("nombre"):
            nuevo["nombre"] = v.nombre
            cambios.append({"tipo": "nombre", "id": v.id, "antes": e.get("nombre"), "despues": v.nombre})
        if v.hex != e.get("hex"):
            nuevo["hex"] = v.hex
            cambios.append({"tipo": "codigo", "id": v.id, "color": v.nombre, "antes": e.get("hex"), "despues": v.hex})
        if v.activa != activa(e):
            nuevo["activa"] = v.activa
            cambios.append({"tipo": "habilitado" if v.activa else "deshabilitado", "id": v.id, "color": v.nombre})
        if e.get("orden") != posicion:
            nuevo["orden"] = posicion
        if nuevo:
            filtro = f"c{len(filtros)}"
            filtros.append({f"{filtro}.id": v.id})
            sets.update({f"variantes.$[{filtro}].{k}": valor for k, valor in nuevo.items()})
    if ids != [v["id"] for v in variantes_de(actual)]:
        cambios.append({"tipo": "orden"})
    nuevas = []
    for posicion, v in enumerate(pedidas):
        if not v.id:
            [armada] = _variantes_nuevas([v], desde=posicion, usados=set(existentes) | {n["id"] for n in nuevas})
            nuevas.append(armada)
            cambios.append({"tipo": "agregado", "id": armada["id"], "color": v.nombre, "stock": armada["stock"]})
    return {"sets": sets, "filtros": filtros, "nuevas": nuevas, "cambios": cambios}


async def cambiar_stock(producto_id: ObjectId, *, anterior: int, nuevo: int, usuario: dict, origen: str = "panel",
                        ip: str | None = None, agente: str | None = None) -> dict:
    """Solo cambia si el stock sigue siendo `anterior`: una venta que entró entretanto no se pisa."""
    actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}))
    if actual is None:
        raise _no_existe()
    if tiene_variantes(actual):
        raise ProductoError("Este producto tiene stock por color: cambiá el stock de cada color.", 409,
                            "stock_por_color")
    if anterior == nuevo:
        return actual
    actualizado = await db.productos.find_one_and_update(
        # Sin colores con stock propio: si se separó entretanto, no se toca el total solo
        {"_id": producto_id, "variantes.0": {"$exists": False}, **_con_stock(anterior)},
        {"$set": {"stock": nuevo, "actualizado": ahora(), "actualizado_por": _quien(usuario)}},
        return_document=ReturnDocument.AFTER)
    if actualizado is None:
        hoy = await db.productos.find_one({"_id": producto_id}, {"stock": 1})
        if hoy is None:
            raise _no_existe()
        quedan = max(0, int(hoy.get("stock") or 0))
        raise ProductoError(f"El stock cambió mientras lo mirabas (por ejemplo, por una venta): ahora hay {quedan}. "
                            "Revisalo y volvé a guardarlo.", 409, "stock_cambio", stock=quedan)
    await _auditar("producto_stock", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   antes=anterior, despues=nuevo)
    return actualizado


def _stock_por_color(producto: dict) -> dict[str, int]:
    return {v["id"]: _unidades(v.get("stock")) for v in variantes_de(producto)}


async def cambiar_stock_colores(producto_id: ObjectId, cambios: list, *, usuario: dict, origen: str = "panel",
                                ip: str | None = None, agente: str | None = None) -> dict:
    """Stock de varios colores a la vez, todo junto o nada.

    Cada color cambia solo si su stock sigue siendo el que se vio (`anterior`).
    El total del producto se ajusta con la diferencia en la misma operación.
    """
    actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}))
    if actual is None:
        raise _no_existe()
    if not tiene_variantes(actual):
        raise ProductoError("Este producto no tiene stock por color.", 409, "sin_colores")
    existentes = {v["id"]: v for v in variantes_de(actual)}
    if any(c.id not in existentes for c in cambios):
        raise ProductoError("Uno de los colores ya no existe en este producto. Recargá la página.", 409,
                            "producto_cambio")
    efectivos = [c for c in cambios if c.anterior != c.nuevo]
    if not efectivos:
        return actual
    diferencia = sum(c.nuevo - c.anterior for c in efectivos)
    actualizado = await db.productos.find_one_and_update(
        {"_id": producto_id,
         "variantes": {"$all": [{"$elemMatch": {"id": c.id, "stock": c.anterior}} for c in efectivos]}},
        {"$set": {**{f"variantes.$[s{i}].stock": c.nuevo for i, c in enumerate(efectivos)},
                  "actualizado": ahora(), "actualizado_por": _quien(usuario)},
         "$inc": {"stock": diferencia}},
        array_filters=[{f"s{i}.id": c.id} for i, c in enumerate(efectivos)],
        return_document=ReturnDocument.AFTER)
    if actualizado is None:
        hoy = await db.productos.find_one({"_id": producto_id})
        if hoy is None:
            raise _no_existe()
        raise ProductoError("El stock de algún color cambió mientras lo mirabas (por ejemplo, por una venta). "
                            "Revisalo y volvé a guardarlo.", 409, "stock_cambio", colores=_stock_por_color(hoy),
                            stock=_unidades(hoy.get("stock")))
    total_despues = _unidades(actualizado.get("stock"))
    await _auditar("producto_stock", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   antes=total_despues - diferencia, despues=total_despues,
                   colores=[{"id": c.id, "color": existentes[c.id].get("nombre"), "antes": c.anterior,
                             "despues": c.nuevo} for c in efectivos])
    return actualizado


async def separar_stock(producto_id: ObjectId, datos, *, usuario: dict, origen: str = "panel",
                        ip: str | None = None, agente: str | None = None) -> dict:
    """Pasa un producto con un solo stock a stock por color. datos: models.producto.SepararStock.

    - El reparto suma exactamente el stock que hay (lo valida el modelo y se vuelve a
      comprobar acá): no se crean ni se pierden unidades.
    - No se puede con pedidos abiertos del producto: reservaron stock compartido y,
      si se cancelaran, no sabríamos a qué color devolverlo.
    - Todo pasa en una transacción que escribe el producto, igual que la reserva de un
      pedido: MongoDB las ordena, así que un pedido no puede colarse entre el control
      y el cambio (si llega antes, el control lo ve; si llega después, ya pide color).
    """
    async def operacion(session):
        actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}), session=session)
        if actual is None:
            raise _no_existe()
        if tiene_variantes(actual):
            raise ProductoError("Este producto ya tiene stock por color.", 409, "ya_separado")
        stock = _unidades(actual.get("stock"))
        if stock != datos.anterior or sum(v.stock for v in datos.variantes) != stock:
            raise ProductoError(f"El stock cambió mientras lo repartías (por ejemplo, por una venta): ahora hay "
                                f"{stock}. Repartí de nuevo.", 409, "stock_cambio", stock=stock)
        abiertos = await pedidos_abiertos(producto_id, session=session)
        if abiertos:
            raise ProductoError(
                f"Hay {abiertos} {'pedido abierto' if abiertos == 1 else 'pedidos abiertos'} con este producto "
                "(pendientes de pago, pagados o en preparación). Podés separar el stock cuando se despachen, "
                "se entreguen, venzan o se cancelen.", 409, "pedidos_abiertos", pedidos=abiertos)
        variantes = _variantes_nuevas(datos.variantes)
        resultado = await db.productos.find_one_and_update(
            {"_id": producto_id, "variantes.0": {"$exists": False}, **_con_stock(stock)},
            {"$set": {"variantes": variantes, "stock": stock, "actualizado": ahora(),
                      "actualizado_por": _quien(usuario), "tienda_id": actual.get("tienda_id", config.TIENDA_ID)},
             "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER, session=session)
        if resultado is None:
            raise ProductoError("Este producto cambió mientras lo mirabas. Recargá la página.", 409, "producto_cambio")
        return resultado

    async with client.start_session() as session:
        actualizado = await session.with_transaction(operacion)
    await _auditar("producto_stock_separado", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   stock=datos.anterior, colores_anteriores=[c for c in actualizado.get("colores") or []],
                   reparto=[{"id": v["id"], "color": v["nombre"], "stock": v["stock"]}
                            for v in variantes_de(actualizado)])
    await _guardar_en_paleta(datos.variantes, usuario=usuario, origen=origen, ip=ip, agente=agente)
    return actualizado


async def quitar_color(producto_id: ObjectId, variante_id: str, *, usuario: dict, origen: str = "panel",
                       ip: str | None = None, agente: str | None = None) -> dict:
    """Quita un color sin stock y sin pedidos abiertos que lo incluyan (si no, se deshabilita).

    Los pedidos de otros colores del mismo producto no lo impiden. Igual que al
    separar, el control y el cambio van en una transacción que escribe el producto.
    """
    quitado = {}

    async def operacion(session):
        actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}), session=session)
        if actual is None:
            raise _no_existe()
        variante = buscar_variante(actual, variante_id)
        if variante is None:
            raise ProductoError("Ese color ya no está en este producto. Recargá la página.", 409, "producto_cambio")
        nombre = variante.get("nombre") or "Este color"
        if len(variantes_de(actual)) == 1:
            raise ProductoError("Un producto con stock por color necesita al menos un color. Si no querés venderlo, "
                                "deshabilitalo.", 409, "ultimo_color")
        unidades = _unidades(variante.get("stock"))
        if unidades:
            raise ProductoError(f"{nombre} todavía tiene {unidades} {'unidad' if unidades == 1 else 'unidades'}: "
                                "no se puede quitar. Deshabilitalo para que no se venda.", 409, "color_con_stock")
        abiertos = await pedidos_abiertos(producto_id, variante_id, session=session)
        if abiertos:
            raise ProductoError(
                f"Hay {abiertos} {'pedido abierto' if abiertos == 1 else 'pedidos abiertos'} con {nombre} "
                "(pendientes de pago, pagados o en preparación): no se puede quitar. Deshabilitalo para que no "
                "se venda.", 409, "pedidos_abiertos", pedidos=abiertos)
        resultado = await db.productos.find_one_and_update(
            {"_id": producto_id, "variantes": {"$elemMatch": {"id": variante_id, "stock": 0}}},
            {"$pull": {"variantes": {"id": variante_id}},
             "$set": {"actualizado": ahora(), "actualizado_por": _quien(usuario)}, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER, session=session)
        if resultado is None:
            raise ProductoError("Este color cambió mientras lo mirabas. Recargá la página.", 409, "producto_cambio")
        quitado.update(variante)
        return resultado

    async with client.start_session() as session:
        actualizado = await session.with_transaction(operacion)
    await _auditar("producto_color_quitado", actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   color=quitado.get("nombre"), variante=variante_id, hex=quitado.get("hex"))
    return actualizado


# Qué acción lleva a qué estado, desde cuáles se puede, y cómo se registra
ACCIONES_ESTADO = {
    "publicar": ("publicado", ("borrador",), "producto_publicado"),
    "ocultar": ("borrador", ("publicado",), "producto_oculto"),
    "archivar": ("archivado", ("publicado", "borrador"), "producto_archivado"),
    "restaurar": (None, ("archivado",), "producto_restaurado"),
}


async def cambiar_estado(producto_id: ObjectId, accion: str, *, usuario: dict, origen: str = "panel",
                         ip: str | None = None, agente: str | None = None) -> dict:
    """Publicar, ocultar (pasar a borrador), archivar o restaurar. Los datos y las fotos no cambian."""
    destino, desde, registro = ACCIONES_ESTADO[accion]
    actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}))
    if actual is None:
        raise _no_existe()
    estado = estado_de(actual)
    if accion == "restaurar":
        destino = actual.get("estado_previo") if actual.get("estado_previo") in ("publicado", "borrador") else "borrador"
    if estado == destino:
        return actual
    if estado not in desde:
        mensajes = {"publicar": "Para publicarlo, primero restauralo de Archivados.",
                    "ocultar": "Este producto no está en la tienda.",
                    "restaurar": "Este producto no está archivado."}
        raise ProductoError(mensajes.get(accion, "No se puede hacer eso con este producto."), 409, "estado")

    cambios = {"estado": destino, "actualizado": ahora(), "actualizado_por": _quien(usuario)}
    if accion == "archivar":
        cambios.update(estado_previo=estado, archivado_en=ahora())
    if accion == "restaurar":
        cambios.update(estado_previo=None, archivado_en=None)
    actualizado = await db.productos.find_one_and_update(
        {"_id": producto_id, **_con_estado(estado)}, {"$set": cambios}, return_document=ReturnDocument.AFTER)
    if actualizado is None:
        raise ProductoError("Este producto cambió mientras lo mirabas. Recargá la página.", 409, "producto_cambio")
    await _auditar(registro, actualizado, usuario=usuario, origen=origen, ip=ip, agente=agente,
                   desde=estado, hasta=destino)
    return actualizado


async def pedidos_pendientes(producto_id: ObjectId) -> int:
    return await db.pedidos.count_documents({"estado": "pendiente_pago", "items.producto_id": str(producto_id)})


async def eliminar(producto_id: ObjectId, *, usuario: dict, origen: str = "panel", ip: str | None = None,
                   agente: str | None = None) -> None:
    """Borrado definitivo: solo desde Archivados y sin pedidos pendientes de pago.

    Un producto archivado no se puede comprar, así que después del control no
    puede aparecer un pedido pendiente nuevo. Los pedidos ya hechos no se
    tocan: guardan el nombre y el precio del momento de la compra.
    """
    actual = await db.productos.find_one(de_la_tienda({"_id": producto_id}))
    if actual is None:
        raise _no_existe()
    if estado_de(actual) != "archivado":
        raise ProductoError("Solo se pueden borrar del todo los productos archivados. Archivalo primero.", 409,
                            "no_archivado")
    pendientes = await pedidos_pendientes(producto_id)
    if pendientes:
        raise ProductoError(f"Hay {pendientes} {'pedido' if pendientes == 1 else 'pedidos'} con este producto "
                            "esperando el pago. Podés borrarlo cuando se paguen, venzan o se cancelen.", 409,
                            "pedidos_pendientes", pedidos=pendientes)
    resultado = await db.productos.delete_one({"_id": producto_id, "estado": "archivado"})
    if resultado.deleted_count == 0:
        raise ProductoError("Este producto cambió mientras lo mirabas. Recargá la página.", 409, "producto_cambio")
    await _auditar("producto_eliminado", actual, usuario=usuario, origen=origen, ip=ip, agente=agente)

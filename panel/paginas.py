"""Páginas del panel (/admin). Sin sesión, todas llevan al ingreso."""

from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

import config

from panel.seguridad import destino_seguro, sesion_opcional
from models.producto import CATEGORIAS, DESCRIPCION_MAXIMA, MAX_COLORES, MAX_IMAGENES, NOMBRE_COLOR_MAXIMO
from servicios import acceso, auditoria, colores, medios, panel_pedidos, productos

router = APIRouter(prefix="/admin", include_in_schema=False)
plantillas = Jinja2Templates(directory="templates/admin")

# Hora de Argentina (UTC-3, sin horario de verano).
ARGENTINA = timezone(timedelta(hours=-3))
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def fecha(valor: datetime | None) -> str:
    """17 de diciembre de 2026 a las 21:45"""
    if not valor:
        return ""
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=timezone.utc)
    local = valor.astimezone(ARGENTINA)
    return f"{local.day} de {MESES[local.month - 1]} de {local.year} a las {local:%H:%M}"


plantillas.env.filters["fecha"] = fecha
plantillas.env.filters["pesos"] = panel_pedidos.pesos
plantillas.env.filters["fecha_corta"] = panel_pedidos.fecha_corta
plantillas.env.filters["relativo"] = panel_pedidos.relativo

# Navegación del panel. `etapa` = la sección todavía no está construida.
NAVEGACION = [
    {"clave": "inicio", "nombre": "Inicio", "url": "/admin", "permiso": "panel"},
    {"clave": "pedidos", "nombre": "Pedidos", "url": "/admin/pedidos", "permiso": "pedidos"},
    {"clave": "productos", "nombre": "Productos", "url": "/admin/productos", "permiso": "productos",
     "hijos": [
         {"clave": "categorias", "nombre": "Categorías", "permiso": "productos", "etapa": "D",
          "texto": "Vas a ordenar las categorías, cambiar su foto y su bajada, y ocultarlas sin borrarlas."},
         {"clave": "colores", "nombre": "Colores", "url": "/admin/colores", "permiso": "productos"},
     ]},
    {"clave": "contenido", "nombre": "Contenido", "grupo": True, "hijos": [
        {"clave": "portada", "nombre": "Portada", "permiso": "contenido", "etapa": "F",
         "texto": "Vas a editar la portada en borrador, verla antes de publicarla y elegir los destacados."},
        {"clave": "nosotros", "nombre": "Nosotros", "permiso": "contenido", "etapa": "F",
         "texto": "Vas a editar los textos y las fotos de la página Nosotros."},
        {"clave": "contacto", "nombre": "Contacto", "permiso": "contenido", "etapa": "F",
         "texto": "Vas a editar Contacto y los datos de envíos, pagos y beneficios."},
        {"clave": "testimonios", "nombre": "Testimonios", "permiso": "contenido", "etapa": "G",
         "texto": "Vas a cargar reseñas reales de clientas, con su permiso, y elegir cuáles se muestran."},
    ]},
    {"clave": "imagenes", "nombre": "Imágenes", "url": "/admin/imagenes", "permiso": "imagenes"},
    {"clave": "marca", "nombre": "Marca", "permiso": "marca", "etapa": "E",
     "texto": "Vas a cambiar el nombre, el lema, el logo, el color de acento, las redes y los datos de contacto."},
    {"clave": "actividad", "nombre": "Actividad", "url": "/admin/actividad", "permiso": "auditoria"},
]


def _secciones():
    for item in NAVEGACION:
        if not item.get("grupo"):
            yield item
        yield from item.get("hijos", [])


SECCIONES = {s["clave"]: s for s in _secciones()}


def _navegacion(permisos: set[str]) -> list[dict]:
    visible = []
    for item in NAVEGACION:
        hijos = [h for h in item.get("hijos", []) if h["permiso"] in permisos]
        if item.get("grupo"):
            if hijos:
                visible.append({**item, "hijos": hijos})
        elif item["permiso"] in permisos:
            visible.append({**item, "hijos": hijos})
    return visible


def _al_ingreso(request: Request) -> RedirectResponse:
    destino = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/admin/ingresar?siguiente={quote(destino_seguro(destino), safe='/')}", status_code=303)


def _pagina(request: Request, sesion: dict, nombre: str, activa: str, **contexto):
    usuario = sesion["usuario"]
    permisos = acceso.permisos_de(usuario)
    return plantillas.TemplateResponse(request=request, name=nombre, context={
        "usuario": usuario["username"],
        "rol": acceso.rol_de(usuario),
        "csrf": sesion["csrf"],
        "navegacion": _navegacion(permisos),
        "activa": activa,
        **contexto,
    })


@router.get("/ingresar")
async def ingresar(request: Request, siguiente: str | None = None):
    if await sesion_opcional(request):
        return RedirectResponse(destino_seguro(siguiente), status_code=303)
    return plantillas.TemplateResponse(request=request, name="ingresar.html",
                                       context={"siguiente": destino_seguro(siguiente)})


@router.get("")
async def inicio(request: Request):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    usuario = sesion["usuario"]["username"]
    ingresos = await auditoria.recientes(usuario=usuario, acciones=["ingreso"], limite=2)
    anterior = ingresos[1] if len(ingresos) > 1 else None
    actividad = await auditoria.recientes(usuario=usuario, limite=6)
    permisos = acceso.permisos_de(sesion["usuario"])
    pendientes = [s for s in SECCIONES.values() if s.get("etapa") and s["permiso"] in permisos]
    tablero = await panel_pedidos.tablero(con_pedidos="pedidos" in permisos,
                                          con_productos="productos" in permisos)
    return _pagina(request, sesion, "inicio.html", "inicio", anterior=anterior, actividad=actividad,
                   pendientes=pendientes, tablero=tablero, aviso_horas=config.RESERVA_AVISO_HORAS)


@router.get("/cuenta")
async def cuenta(request: Request):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    return _pagina(request, sesion, "cuenta.html", "cuenta", inactividad=config.SESION_INACTIVIDAD_MINUTOS)


@router.get("/actividad")
async def actividad(request: Request):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    if "auditoria" not in acceso.permisos_de(sesion["usuario"]):
        raise HTTPException(status_code=403)
    eventos = await auditoria.recientes(limite=100)
    return _pagina(request, sesion, "actividad.html", "actividad", eventos=eventos)


@router.get("/pedidos")
async def pedidos(request: Request, estado: str | None = None, q: str | None = None,
                  desde: str | None = None, hasta: str | None = None, pagina: str | None = None):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    if "pedidos" not in acceso.permisos_de(sesion["usuario"]):
        raise HTTPException(status_code=403)
    filtros = panel_pedidos.filtros_de(estado, q, desde, hasta)
    numero_pagina = int(pagina) if pagina and pagina.isdigit() else 1
    resultado = await panel_pedidos.listar(filtros, numero_pagina)
    conteos = await panel_pedidos.conteos(filtros)
    # Pestañas de estado: primero lo que pide atención, después el recorrido
    pestanas = [("atencion", "Para atender"), ("todos", "Todos")] + [
        (e, panel_pedidos.NOMBRES_ESTADO[e]) for e in (*panel_pedidos.CAMINO, "cancelado", "vencido")]
    return _pagina(request, sesion, "pedidos.html", "pedidos", filtros=filtros, resultado=resultado,
                   conteos=conteos, pestanas=pestanas, aviso_horas=config.RESERVA_AVISO_HORAS)


@router.get("/pedidos/{referencia}")
async def pedido(request: Request, referencia: str):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)        # antes de decir si el pedido existe
    if "pedidos" not in acceso.permisos_de(sesion["usuario"]):
        raise HTTPException(status_code=403)
    encontrado = await panel_pedidos.buscar(referencia)
    if encontrado is None:
        raise HTTPException(status_code=404)
    return _pagina(request, sesion, "pedido.html", "pedidos", p=panel_pedidos.detalle(encontrado))


def _peso(valor) -> str:
    """2377496 → 2,3 MB"""
    if not valor:
        return ""
    if valor < 1024 * 1024:
        return f"{max(1, round(valor / 1024))} KB"
    return f"{valor / 1024 / 1024:.1f} MB".replace(".", ",")


plantillas.env.filters["peso"] = _peso


@router.get("/imagenes")
async def imagenes(request: Request, estado: str | None = None, q: str | None = None, pagina: str | None = None):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    permisos = acceso.permisos_de(sesion["usuario"])
    if "imagenes" not in permisos:
        raise HTTPException(status_code=403)
    resultado = await medios.listar(estado or "activo", q, int(pagina) if pagina and pagina.isdigit() else 1)
    disponible, motivo = medios.disponible()
    return _pagina(request, sesion, "imagenes.html", "imagenes", r=resultado, conteos=await medios.conteos(),
                   disponible=disponible, motivo=motivo, puede_eliminar="imagenes_eliminar" in permisos,
                   lote=config.IMAGEN_LOTE, max_mb=config.IMAGEN_MAX_MB, dias=config.PAPELERA_DIAS)


@router.get("/imagenes/{referencia}")
async def imagen(request: Request, referencia: str):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)        # antes de decir si la foto existe
    permisos = acceso.permisos_de(sesion["usuario"])
    if "imagenes" not in permisos:
        raise HTTPException(status_code=403)
    medio = await medios.buscar(referencia)
    if medio is None:
        raise HTTPException(status_code=404)
    try:
        usos, usos_ok = await medios.usos(medio), True
    except medios.NoSePudoVerificar:
        usos, usos_ok = [], False
    disponible, motivo = medios.disponible()
    return _pagina(request, sesion, "imagen.html", "imagenes", m=medios.publico(medio), usos=usos, usos_ok=usos_ok,
                   disponible=disponible, motivo=motivo, puede_eliminar="imagenes_eliminar" in permisos,
                   max_mb=config.IMAGEN_MAX_MB, dias=config.PAPELERA_DIAS)


def _permisos(sesion: dict, permiso: str) -> set[str]:
    permisos = acceso.permisos_de(sesion["usuario"])
    if permiso not in permisos:
        raise HTTPException(status_code=403)
    return permisos


PESTANAS_PRODUCTOS = [("publicado", "En la tienda"), ("borrador", "Borradores"), ("archivado", "Archivados")]


@router.get("/productos")
async def lista_productos(request: Request, estado: str | None = None, q: str | None = None,
                          categoria: str | None = None, pagina: str | None = None):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    _permisos(sesion, "productos")
    resultado = await productos.listar(estado or "publicado", q, categoria,
                                       int(pagina) if pagina and pagina.isdigit() else 1)
    return _pagina(request, sesion, "productos.html", "productos", r=resultado, conteos=await productos.conteos(),
                   pestanas=PESTANAS_PRODUCTOS, categorias=CATEGORIAS)


async def _formulario(request: Request, sesion: dict, permisos: set[str], p: dict | None, **extra):
    disponible, motivo = medios.disponible()
    return _pagina(request, sesion, "producto.html", "productos", p=p, categorias=CATEGORIAS,
                   max_imagenes=MAX_IMAGENES, max_colores=MAX_COLORES, max_descripcion=DESCRIPCION_MAXIMA,
                   max_nombre_color=NOMBRE_COLOR_MAXIMO, paleta=await colores.listar(),
                   puede_eliminar="productos_eliminar" in permisos, puede_imagenes="imagenes" in permisos,
                   disponible=disponible, motivo=motivo, max_mb=config.IMAGEN_MAX_MB, **extra)


@router.get("/productos/nuevo")
async def producto_nuevo(request: Request):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    return await _formulario(request, sesion, _permisos(sesion, "productos"), None)


@router.get("/productos/{referencia}")
async def producto(request: Request, referencia: str):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)        # antes de decir si el producto existe
    permisos = _permisos(sesion, "productos")
    encontrado = await productos.buscar(referencia)
    if encontrado is None:
        raise HTTPException(status_code=404)
    pendientes = await productos.pedidos_pendientes(encontrado["_id"])
    return await _formulario(request, sesion, permisos, await productos.detalle_panel(encontrado),
                             pendientes=pendientes)


@router.get("/colores")
async def paleta(request: Request):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)
    _permisos(sesion, "productos")
    return _pagina(request, sesion, "colores.html", "colores", colores=await colores.listar(incluir_inactivos=True),
                   max_nombre_color=NOMBRE_COLOR_MAXIMO)


@router.get("/{clave}")
async def seccion(request: Request, clave: str):
    sesion = await sesion_opcional(request)
    if sesion is None:
        return _al_ingreso(request)        # antes de decir si la sección existe
    datos = SECCIONES.get(clave)
    if datos is None or not datos.get("etapa"):
        raise HTTPException(status_code=404)
    if datos["permiso"] not in acceso.permisos_de(sesion["usuario"]):
        raise HTTPException(status_code=403)
    return _pagina(request, sesion, "proximamente.html", clave, seccion=datos)

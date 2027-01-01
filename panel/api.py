"""API del panel (/admin/api). Todo, salvo ingresar, exige sesión; todo lo que
modifica algo exige además el token CSRF y el mismo origen."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from urllib.parse import unquote

import config
from models.medio import TextoAlternativo
from models.pedido import CambioEstadoPanel, CostoEnvio, EnvioAceptado, NotaInterna, ReenvioCorreo
from models.color import ColorPaleta
from models.contenido import (CategoriasDatos, ContactoDatos, MarcaDatos, NosotrosDatos, PortadaDatos,
                               Testimonio, TestimonioCambios, VersionPortada)
from models.producto import CambioStock, CambioStockColores, ProductoCambios, ProductoNuevo, SepararStock
from models.usuario import CambioPassword, Ingreso
from panel.seguridad import (agente, borrar_cookie, destino_seguro, ip_cliente, origen_permitido,
                             poner_cookie, requiere_csrf, requiere_permiso, requiere_sesion)
from servicios import acceso, auditoria, colores, contenido, correo, medios, panel_pedidos, productos, testimonios
from servicios import pedidos as servicio_pedidos

router = APIRouter(prefix="/admin/api", tags=["panel"])

MENSAJE_BLOQUEO = ("Hubo demasiados intentos. Por seguridad, esperá "
                   f"{config.LOGIN_VENTANA_MINUTOS} minutos y volvé a probar.")


def _bloqueo() -> JSONResponse:
    return JSONResponse({"detail": MENSAJE_BLOQUEO}, status_code=429,
                        headers={"Retry-After": str(config.LOGIN_VENTANA_MINUTOS * 60)})


@router.post("/ingresar")
async def ingresar(datos: Ingreso, request: Request, siguiente: str | None = None):
    if not origen_permitido(request):
        raise HTTPException(status_code=403, detail="No pudimos verificar el pedido. Recargá la página y probá de nuevo.")
    ip, navegador = ip_cliente(request), agente(request)
    try:
        usuario = await acceso.autenticar(datos.usuario, datos.password, ip)
    except acceso.Bloqueado:
        await auditoria.registrar("ingreso_bloqueado", usuario=datos.usuario, ip=ip, agente=navegador)
        return _bloqueo()
    if usuario is None:
        await auditoria.registrar("ingreso_fallido", usuario=datos.usuario, ip=ip, agente=navegador)
        raise HTTPException(status_code=401, detail="El usuario o la contraseña no son correctos.")

    # Si ya había una sesión en este navegador, se reemplaza (nunca se reutiliza un token).
    anterior = await acceso.sesion_valida(request.cookies.get(config.COOKIE_SESION))
    if anterior:
        await acceso.cerrar_sesion(anterior["_id"])
    token, _ = await acceso.crear_sesion(usuario, ip, navegador)
    await auditoria.registrar("ingreso", usuario=usuario, ip=ip, agente=navegador)
    respuesta = JSONResponse({"usuario": usuario["username"], "rol": acceso.rol_de(usuario),
                              "siguiente": destino_seguro(siguiente)})
    poner_cookie(respuesta, token)
    return respuesta


@router.post("/salir")
async def salir(request: Request, sesion: dict = Depends(requiere_csrf)):
    await acceso.cerrar_sesion(sesion["_id"])
    await auditoria.registrar("salida", usuario=sesion["usuario"], ip=ip_cliente(request), agente=agente(request))
    respuesta = JSONResponse({"ok": True})
    borrar_cookie(respuesta)
    return respuesta


@router.get("/sesion")
async def sesion_actual(sesion: dict = Depends(requiere_sesion)):
    usuario = sesion["usuario"]
    return {
        "usuario": usuario["username"],
        "rol": acceso.rol_de(usuario),
        "permisos": sorted(acceso.permisos_de(usuario)),
        "vence": sesion["expira"],
    }


@router.post("/cuenta/password")
async def cambiar_password(datos: CambioPassword, request: Request, sesion: dict = Depends(requiere_csrf)):
    ip, navegador = ip_cliente(request), agente(request)
    try:
        token, nueva_sesion, cerradas = await acceso.cambiar_password(sesion, datos.actual, datos.nueva, ip, navegador)
    except acceso.Bloqueado:
        return _bloqueo()
    except acceso.PasswordIncorrecta:
        await auditoria.registrar("password_fallida", usuario=sesion["usuario"], ip=ip, agente=navegador)
        raise HTTPException(status_code=400, detail={"campo": "actual", "mensaje": "La contraseña actual no es correcta."})
    except ValueError as error:
        raise HTTPException(status_code=422, detail={"campo": "nueva", "mensaje": str(error)})
    await auditoria.registrar("password_cambiada", usuario=sesion["usuario"], ip=ip, agente=navegador,
                              detalle={"sesiones_cerradas": cerradas})
    # La sesión se renovó: el navegador recibe la cookie nueva y su token CSRF.
    respuesta = JSONResponse({"ok": True, "sesiones_cerradas": cerradas, "csrf": nueva_sesion["csrf"]})
    poner_cookie(respuesta, token)
    return respuesta


@router.get("/cuenta/sesiones")
async def sesiones(sesion: dict = Depends(requiere_sesion)):
    return await acceso.listar_sesiones(sesion["usuario_id"], sesion["_id"])


@router.delete("/cuenta/sesiones/{sesion_id}")
async def cerrar_una(sesion_id: str, request: Request, sesion: dict = Depends(requiere_csrf)):
    if not await acceso.cerrar_sesion_ajena(sesion["usuario_id"], sesion_id, sesion["_id"]):
        raise HTTPException(status_code=404, detail="Esa sesión ya no está abierta.")
    await auditoria.registrar("sesion_cerrada", usuario=sesion["usuario"], ip=ip_cliente(request), agente=agente(request))
    return {"ok": True}


@router.post("/cuenta/sesiones/cerrar-otras")
async def cerrar_otras(request: Request, sesion: dict = Depends(requiere_csrf)):
    cerradas = await acceso.cerrar_otras(sesion["usuario_id"], sesion["_id"])
    if cerradas:
        await auditoria.registrar("sesiones_cerradas", usuario=sesion["usuario"], ip=ip_cliente(request),
                                  agente=agente(request), detalle={"cantidad": cerradas})
    return {"ok": True, "cerradas": cerradas}


@router.get("/cuenta/actividad")
async def mi_actividad(sesion: dict = Depends(requiere_sesion)):
    return await auditoria.recientes(usuario=sesion["usuario"]["username"], limite=20)


@router.get("/actividad")
async def actividad(sesion: dict = Depends(requiere_permiso("auditoria"))):
    """Actividad de todas las cuentas de la tienda (solo la dueña)."""
    return await auditoria.recientes(limite=50)


# ---------------------------------------------------------------------------
# Pedidos (etapa B). El panel solo puede cambiar el estado, sumar notas
# internas y cargar el costo de un envío "a cotizar": no hay ninguna ruta que
# edite items, precios de productos ni los datos de quien compra.
# ---------------------------------------------------------------------------
async def _pedido(referencia: str) -> dict:
    pedido = await panel_pedidos.buscar(referencia)
    if pedido is None:
        raise HTTPException(status_code=404, detail="No encontramos ese pedido.")
    return pedido


@router.post("/pedidos/{referencia}/estado")
async def cambiar_estado_pedido(referencia: str, datos: CambioEstadoPanel, request: Request,
                                sesion: dict = Depends(requiere_permiso("pedidos"))):
    pedido = await _pedido(referencia)
    nombres = panel_pedidos.NOMBRES_ESTADO
    if datos.estado == "vencido":
        raise HTTPException(status_code=422, detail={
            "campo": "estado", "mensaje": "Las reservas vencen solas: el panel no marca pedidos como vencidos."})
    if pedido.get("estado") != datos.desde:
        # Primero esto: si la pantalla está vieja, el mensaje útil es "recargá".
        raise HTTPException(status_code=409, detail={
            "codigo": "estado_cambio", "estado": pedido.get("estado"),
            "mensaje": "Este pedido cambió mientras lo mirabas. Recargá la página para ver cómo está ahora."})
    if datos.estado != datos.desde and datos.estado not in panel_pedidos.transiciones_panel(datos.desde):
        raise HTTPException(status_code=409, detail={
            "codigo": "transicion", "mensaje":
            f"Un pedido «{nombres[datos.desde]}» no puede pasar a «{nombres[datos.estado]}»."})
    if datos.estado == "cancelado" and len(datos.motivo or "") < 3:
        raise HTTPException(status_code=422, detail={
            "campo": "motivo", "mensaje": "Contá brevemente por qué se cancela: queda en el historial del pedido."})

    usuario = sesion["usuario"]
    # Valida la transición otra vez dentro de una transacción, mueve el stock
    # una sola vez y deja el historial. `esperado` evita actuar sobre una
    # pantalla vieja: si el pedido ya cambió, responde 409 sin tocar nada.
    # La auditoría la registra el propio servicio (cualquier ruta queda auditada).
    actualizado, hubo_cambio = await servicio_pedidos.cambiar_estado(
        pedido["_id"], datos.estado, motivo=datos.motivo, origen="panel",
        usuario=usuario["username"], usuario_id=usuario["_id"], esperado=datos.desde,
        ip=ip_cliente(request), agente=agente(request))
    return {"ok": True, "cambio": hubo_cambio, "estado": actualizado["estado"],
            "estado_nombre": nombres.get(actualizado["estado"]), "stock_estado": actualizado.get("stock_estado")}


@router.post("/pedidos/{referencia}/notas", status_code=201)
async def nota_interna(referencia: str, datos: NotaInterna, request: Request,
                       sesion: dict = Depends(requiere_permiso("pedidos"))):
    pedido = await _pedido(referencia)
    usuario = sesion["usuario"]
    nota = await panel_pedidos.agregar_nota(pedido["_id"], datos.texto, usuario["username"])
    if nota is None:
        raise HTTPException(status_code=409, detail="Este pedido llegó al máximo de notas internas.")
    await auditoria.registrar("pedido_nota", usuario=usuario, ip=ip_cliente(request), agente=agente(request),
                              detalle={"numero": pedido.get("numero") or str(pedido["_id"])})
    return {"ok": True, "nota": {"texto": nota["texto"], "fecha": nota["fecha"], "usuario": nota["usuario"]}}


def _respuesta_envio(pedido: dict) -> dict:
    entrega = pedido.get("entrega") or {}
    return {"ok": True, "costo_envio": pedido.get("costo_envio"), "total": pedido.get("total"),
            "costo_estado": entrega.get("costo_estado"), "costo_aceptado": bool(entrega.get("costo_aceptado"))}


@router.post("/pedidos/{referencia}/envio")
async def cotizar_envio(referencia: str, datos: CostoEnvio, request: Request,
                        sesion: dict = Depends(requiere_permiso("pedidos"))):
    """Carga o corrige el costo de un envío a cotizar. El servidor recalcula el
    total, guarda el cambio en el historial del envío y lo audita."""
    pedido = await _pedido(referencia)
    actualizado, _ = await servicio_pedidos.cotizar_envio(
        pedido["_id"], datos.costo, costo_visto=datos.costo_visto, usuario=sesion["usuario"]["username"],
        usuario_id=sesion["usuario"]["_id"], origen="panel", ip=ip_cliente(request), agente=agente(request))
    return _respuesta_envio(actualizado)


@router.post("/pedidos/{referencia}/envio/aceptado")
async def envio_aceptado(referencia: str, datos: EnvioAceptado, request: Request,
                         sesion: dict = Depends(requiere_permiso("pedidos"))):
    """Registra que quien compra aceptó el costo cotizado. Recién entonces se
    puede confirmar el pago."""
    pedido = await _pedido(referencia)
    actualizado = await servicio_pedidos.aceptar_envio(
        pedido["_id"], costo_visto=datos.costo_visto, usuario=sesion["usuario"]["username"],
        usuario_id=sesion["usuario"]["_id"], origen="panel", ip=ip_cliente(request), agente=agente(request))
    return _respuesta_envio(actualizado)


@router.post("/pedidos/{referencia}/correo")
async def reenviar_correo(referencia: str, datos: ReenvioCorreo, request: Request,
                          sesion: dict = Depends(requiere_permiso("pedidos"))):
    """Reenvía el correo de confirmación (o el aviso a la tienda) de un pedido.
    Queda en el historial del pedido y en la auditoría. Si falla, el pedido no cambia."""
    pedido = await _pedido(referencia)
    resultado = await correo.reenviar(
        pedido, datos.destino, intentos_visto=datos.intentos_visto, usuario=sesion["usuario"]["username"],
        usuario_id=sesion["usuario"]["_id"], ip=ip_cliente(request), agente=agente(request))
    return {"ok": resultado["estado"] == "enviado", "estado": resultado["estado"],
            "modo": resultado["modo"], "error": resultado["error"]}


# ---------------------------------------------------------------------------
# Imágenes (etapa C). Las fotos llegan como cuerpo crudo del pedido (no como
# formulario): así el tamaño se controla mientras llegan, y recién después de
# comprobar sesión, CSRF, permiso y límite de subidas.
# ---------------------------------------------------------------------------
def _error_medio(error: Exception) -> HTTPException:
    if isinstance(error, medios.ImagenInvalida):
        return HTTPException(status_code=422, detail={"codigo": "imagen_invalida", "mensaje": str(error)})
    if isinstance(error, medios.AlmacenamientoNoDisponible):
        return HTTPException(status_code=503, detail={"codigo": "sin_almacenamiento", "mensaje": str(error)})
    if isinstance(error, medios.MedioError):
        return HTTPException(status_code=error.estado, detail={"codigo": error.codigo, "mensaje": error.mensaje,
                                                                **error.extra})
    raise error


async def _medio(referencia: str) -> dict:
    medio = await medios.buscar(referencia)
    if medio is None:
        raise HTTPException(status_code=404, detail="No encontramos esa foto.")
    return medio


async def _archivo(request: Request, usuario: str) -> bytes:
    """Lee la foto con tope de tamaño, después de los controles de acceso."""
    ok, motivo = medios.disponible()
    if not ok:
        raise HTTPException(status_code=503, detail={"codigo": "sin_almacenamiento", "mensaje": motivo})
    ip = ip_cliente(request)
    if await medios.subidas_agotadas(usuario, ip):
        raise HTTPException(status_code=429, detail=(
            "Subiste muchas fotos en la última hora. Esperá un rato y seguí después."))
    await medios.contar_subida(usuario, ip)
    limite = config.IMAGEN_MAX_MB * 1024 * 1024
    demasiado = HTTPException(status_code=413, detail={
        "codigo": "imagen_grande", "mensaje": f"La foto pesa más de {config.IMAGEN_MAX_MB} MB."})
    largo = request.headers.get("content-length", "")
    if largo.isdigit() and int(largo) > limite:
        raise demasiado
    partes, total = [], 0
    async for trozo in request.stream():
        total += len(trozo)
        if total > limite:
            raise demasiado
        partes.append(trozo)
    return b"".join(partes)


def _nombre_archivo(request: Request) -> str | None:
    crudo = request.headers.get("x-nombre-archivo", "")[:600]
    try:
        return unquote(crudo, errors="strict") or None
    except UnicodeDecodeError:
        return None


@router.post("/medios", status_code=201)
async def subir_medio(request: Request, sesion: dict = Depends(requiere_permiso("imagenes"))):
    usuario = sesion["usuario"]
    datos = await _archivo(request, usuario["username"])
    try:
        medio, nuevo = await medios.subir(datos, _nombre_archivo(request), usuario=usuario["username"],
                                          usuario_id=usuario["_id"], ip=ip_cliente(request), agente=agente(request))
    except (medios.ImagenInvalida, medios.AlmacenamientoNoDisponible, medios.MedioError) as error:
        raise _error_medio(error)
    respuesta = {"ok": True, "nuevo": nuevo, "medio": medios.publico(medio)}
    return respuesta if nuevo else JSONResponse(jsonable_encoder(respuesta), status_code=200)


@router.post("/medios/papelera/vaciar")
async def vaciar_papelera(request: Request, sesion: dict = Depends(requiere_permiso("imagenes_eliminar"))):
    usuario = sesion["usuario"]
    try:
        resultado = await medios.vaciar_papelera(usuario=usuario["username"], usuario_id=usuario["_id"],
                                                 ip=ip_cliente(request), agente=agente(request))
    except (medios.AlmacenamientoNoDisponible, medios.MedioError) as error:
        raise _error_medio(error)
    return {"ok": True, **resultado}


@router.post("/medios/{referencia}/reemplazo")
async def reemplazar_medio(referencia: str, request: Request, version: int,
                           sesion: dict = Depends(requiere_permiso("imagenes"))):
    medio = await _medio(referencia)
    usuario = sesion["usuario"]
    datos = await _archivo(request, usuario["username"])
    try:
        actualizado, cambio = await medios.reemplazar(
            medio["_id"], datos, version_vista=version, usuario=usuario["username"], usuario_id=usuario["_id"],
            ip=ip_cliente(request), agente=agente(request))
    except (medios.ImagenInvalida, medios.AlmacenamientoNoDisponible, medios.MedioError) as error:
        raise _error_medio(error)
    return {"ok": True, "cambio": cambio, "medio": medios.publico(actualizado)}


@router.post("/medios/{referencia}/alt")
async def texto_alternativo(referencia: str, datos: TextoAlternativo, request: Request,
                            sesion: dict = Depends(requiere_permiso("imagenes"))):
    medio = await _medio(referencia)
    usuario = sesion["usuario"]
    try:
        actualizado = await medios.cambiar_alt(medio["_id"], datos.alt, usuario=usuario["username"],
                                               usuario_id=usuario["_id"], ip=ip_cliente(request),
                                               agente=agente(request))
    except medios.MedioError as error:
        raise _error_medio(error)
    return {"ok": True, "alt": actualizado.get("alt", "")}


@router.post("/medios/{referencia}/papelera")
async def medio_a_papelera(referencia: str, request: Request, sesion: dict = Depends(requiere_permiso("imagenes"))):
    medio = await _medio(referencia)
    usuario = sesion["usuario"]
    try:
        actualizado = await medios.a_papelera(medio["_id"], usuario=usuario["username"], usuario_id=usuario["_id"],
                                              ip=ip_cliente(request), agente=agente(request))
    except medios.MedioError as error:
        raise _error_medio(error)
    return {"ok": True, "medio": medios.publico(actualizado)}


@router.post("/medios/{referencia}/restaurar")
async def restaurar_medio(referencia: str, request: Request, sesion: dict = Depends(requiere_permiso("imagenes"))):
    medio = await _medio(referencia)
    usuario = sesion["usuario"]
    try:
        actualizado = await medios.restaurar(medio["_id"], usuario=usuario["username"], usuario_id=usuario["_id"],
                                             ip=ip_cliente(request), agente=agente(request))
    except medios.MedioError as error:
        raise _error_medio(error)
    return {"ok": True, "medio": medios.publico(actualizado)}


@router.post("/medios/{referencia}/eliminar")
async def eliminar_medio(referencia: str, request: Request,
                         sesion: dict = Depends(requiere_permiso("imagenes_eliminar"))):
    medio = await _medio(referencia)
    usuario = sesion["usuario"]
    try:
        borrada = await medios.eliminar(medio["_id"], usuario=usuario["username"], usuario_id=usuario["_id"],
                                        ip=ip_cliente(request), agente=agente(request))
    except (medios.AlmacenamientoNoDisponible, medios.MedioError) as error:
        # Si R2 falla a mitad del borrado, la foto queda "borrando" y la
        # limpieza automática lo termina más tarde
        raise _error_medio(error)
    return {"ok": True, "borrada": borrada}


@router.get("/medios")
async def elegir_medios(q: str | None = None, pagina: int = 1, sesion: dict = Depends(requiere_permiso("imagenes"))):
    """Fotos activas de la biblioteca, para el selector de fotos de los productos."""
    return await medios.listar("activo", q, max(1, min(pagina, 10_000)))


# ---------------------------------------------------------------------------
# Productos (etapa D1). Permisos acá; validación en models/producto.py;
# reglas (stock, versiones, fotos, estados, auditoría) en servicios/productos.py.
# ---------------------------------------------------------------------------
def _error_producto(error: productos.ProductoError) -> HTTPException:
    return HTTPException(status_code=error.estado, detail={"codigo": error.codigo, "mensaje": error.mensaje,
                                                           **error.extra})


async def _producto(referencia: str) -> dict:
    producto = await productos.buscar(referencia)
    if producto is None:
        raise HTTPException(status_code=404, detail="No encontramos ese producto.")
    return producto


def _contexto(request: Request, sesion: dict) -> dict:
    return {"usuario": sesion["usuario"], "origen": "panel", "ip": ip_cliente(request), "agente": agente(request)}


async def _respuesta_producto(producto: dict, **extra) -> dict:
    return {"ok": True, "producto": await productos.detalle_panel(producto), **extra}


@router.post("/productos", status_code=201)
async def crear_producto(datos: ProductoNuevo, request: Request, sesion: dict = Depends(requiere_permiso("productos"))):
    try:
        creado = await productos.crear(datos, **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return await _respuesta_producto(creado)


@router.post("/productos/{referencia}/stock")
async def stock_producto(referencia: str, datos: CambioStock | CambioStockColores, request: Request,
                         sesion: dict = Depends(requiere_permiso("productos"))):
    actual = await _producto(referencia)
    try:
        if isinstance(datos, CambioStockColores):
            actualizado = await productos.cambiar_stock_colores(actual["_id"], datos.colores,
                                                                **_contexto(request, sesion))
        else:
            actualizado = await productos.cambiar_stock(actual["_id"], anterior=datos.anterior, nuevo=datos.nuevo,
                                                        **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return await _respuesta_producto(actualizado)


@router.post("/productos/{referencia}/separar")
async def separar_stock(referencia: str, datos: SepararStock, request: Request,
                        sesion: dict = Depends(requiere_permiso("productos"))):
    """Pasar a stock por color: el reparto suma exactamente el stock que hay."""
    actual = await _producto(referencia)
    try:
        actualizado = await productos.separar_stock(actual["_id"], datos, **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return await _respuesta_producto(actualizado)


@router.post("/productos/{referencia}/colores/{variante}/quitar")
async def quitar_color(referencia: str, variante: str, request: Request,
                       sesion: dict = Depends(requiere_permiso("productos"))):
    actual = await _producto(referencia)
    if productos.buscar_variante(actual, variante) is None:
        raise HTTPException(status_code=404, detail="Ese color ya no está en este producto. Recargá la página.")
    try:
        actualizado = await productos.quitar_color(actual["_id"], variante, **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return await _respuesta_producto(actualizado)


@router.post("/productos/{referencia}/eliminar")
async def eliminar_producto(referencia: str, request: Request,
                            sesion: dict = Depends(requiere_permiso("productos_eliminar"))):
    actual = await _producto(referencia)
    try:
        await productos.eliminar(actual["_id"], **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return {"ok": True}


@router.post("/productos/{referencia}/{accion}")
async def estado_producto(referencia: str, accion: Literal["publicar", "ocultar", "archivar", "restaurar"],
                          request: Request, sesion: dict = Depends(requiere_permiso("productos"))):
    actual = await _producto(referencia)
    try:
        actualizado = await productos.cambiar_estado(actual["_id"], accion, **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return await _respuesta_producto(actualizado)


@router.post("/productos/{referencia}")
async def editar_producto(referencia: str, datos: ProductoCambios, request: Request,
                          sesion: dict = Depends(requiere_permiso("productos"))):
    if datos.version is None:   # el panel siempre manda la versión que se vio
        raise HTTPException(status_code=422, detail="Falta la versión del producto. Recargá la página.")
    actual = await _producto(referencia)
    try:
        actualizado, cambios = await productos.editar(actual["_id"], datos, **_contexto(request, sesion))
    except productos.ProductoError as error:
        raise _error_producto(error)
    return await _respuesta_producto(actualizado, cambios=len(cambios))


# ---------------------------------------------------------------------------
# Paleta de colores (etapa D2): solo una ayuda para elegir. Los productos
# copian nombre y código, así que cambiarla no cambia productos ni pedidos.
# ---------------------------------------------------------------------------
def _error_color(error: colores.ColorError) -> HTTPException:
    return HTTPException(status_code=error.estado, detail={"codigo": error.codigo, "mensaje": error.mensaje})


def _color_id(referencia: str):
    oid = productos.como_id(referencia)
    if oid is None:
        raise HTTPException(status_code=404, detail="Ese color ya no está en la paleta.")
    return oid


@router.get("/colores")
async def listar_colores(todos: bool = False, sesion: dict = Depends(requiere_permiso("productos"))):
    return {"colores": await colores.listar(incluir_inactivos=todos)}


@router.post("/colores", status_code=201)
async def crear_color(datos: ColorPaleta, request: Request, sesion: dict = Depends(requiere_permiso("productos"))):
    try:
        color = await colores.crear(datos.nombre, datos.hex, **_contexto(request, sesion))
    except colores.ColorError as error:
        raise _error_color(error)
    return {"ok": True, "color": colores.publico(color)}


@router.post("/colores/{referencia}/{accion}")
async def activar_color(referencia: str, accion: Literal["activar", "desactivar"], request: Request,
                        sesion: dict = Depends(requiere_permiso("productos"))):
    try:
        color = await colores.activar(_color_id(referencia), accion == "activar", **_contexto(request, sesion))
    except colores.ColorError as error:
        raise _error_color(error)
    return {"ok": True, "color": colores.publico(color)}


@router.post("/colores/{referencia}")
async def editar_color(referencia: str, datos: ColorPaleta, request: Request,
                       sesion: dict = Depends(requiere_permiso("productos"))):
    try:
        color = await colores.editar(_color_id(referencia), datos.nombre, datos.hex, **_contexto(request, sesion))
    except colores.ColorError as error:
        raise _error_color(error)
    return {"ok": True, "color": colores.publico(color)}


# ---------------------------------------------------------------------------
# Contenido editable. Cada sección con su permiso: Categorías → productos,
# Marca → marca (solo la dueña), Portada, Nosotros, Contacto y Testimonios →
# contenido. Validación en models/contenido.py; reglas en servicios/contenido.py.
# ---------------------------------------------------------------------------
def _quien(request: Request, sesion: dict) -> dict:
    return {"usuario": sesion["usuario"], "ip": ip_cliente(request), "agente": agente(request)}


def _error_contenido(error: contenido.ContenidoError | testimonios.TestimonioError) -> HTTPException:
    return HTTPException(status_code=error.estado, detail={"codigo": error.codigo, "mensaje": error.mensaje,
                                                           **getattr(error, "extra", {})})


async def _guardar_seccion(seccion: str, datos, request: Request, sesion: dict) -> dict:
    try:
        resultado = await contenido.guardar(seccion, datos.model_dump(), datos.version, **_quien(request, sesion))
    except contenido.ContenidoError as error:
        raise _error_contenido(error)
    return {"ok": True, "seccion": jsonable_encoder(resultado)}


@router.post("/contenido/categorias")
async def guardar_categorias(datos: CategoriasDatos, request: Request,
                             sesion: dict = Depends(requiere_permiso("productos"))):
    return await _guardar_seccion("categorias", datos, request, sesion)


@router.post("/contenido/marca")
async def guardar_marca(datos: MarcaDatos, request: Request, sesion: dict = Depends(requiere_permiso("marca"))):
    return await _guardar_seccion("marca", datos, request, sesion)


@router.post("/contenido/portada")
async def guardar_portada(datos: PortadaDatos, request: Request,
                          sesion: dict = Depends(requiere_permiso("contenido"))):
    """Guarda el borrador: la tienda no cambia hasta publicarlo."""
    return await _guardar_seccion("portada", datos, request, sesion)


@router.post("/contenido/portada/{accion}")
async def portada_borrador(accion: Literal["publicar", "descartar"], datos: VersionPortada, request: Request,
                           sesion: dict = Depends(requiere_permiso("contenido"))):
    hacer = contenido.publicar_portada if accion == "publicar" else contenido.descartar_borrador
    try:
        resultado = await hacer(datos.version, **_quien(request, sesion))
    except contenido.ContenidoError as error:
        raise _error_contenido(error)
    return {"ok": True, "seccion": jsonable_encoder(resultado)}


@router.post("/contenido/nosotros")
async def guardar_nosotros(datos: NosotrosDatos, request: Request,
                           sesion: dict = Depends(requiere_permiso("contenido"))):
    return await _guardar_seccion("nosotros", datos, request, sesion)


@router.post("/contenido/contacto")
async def guardar_contacto(datos: ContactoDatos, request: Request,
                           sesion: dict = Depends(requiere_permiso("contenido"))):
    return await _guardar_seccion("contacto", datos, request, sesion)


def _testimonio_id(referencia: str):
    oid = productos.como_id(referencia)
    if oid is None:
        raise HTTPException(status_code=404, detail="Ese testimonio ya no existe.")
    return oid


@router.post("/testimonios", status_code=201)
async def crear_testimonio(datos: Testimonio, request: Request, sesion: dict = Depends(requiere_permiso("contenido"))):
    creado = await testimonios.crear(datos.model_dump(), **_quien(request, sesion))
    return {"ok": True, "testimonio": jsonable_encoder(testimonios.para_panel(creado))}


@router.post("/testimonios/{referencia}/eliminar")
async def eliminar_testimonio(referencia: str, request: Request,
                              sesion: dict = Depends(requiere_permiso("contenido"))):
    try:
        await testimonios.eliminar(_testimonio_id(referencia), **_quien(request, sesion))
    except testimonios.TestimonioError as error:
        raise _error_contenido(error)
    return {"ok": True}


@router.post("/testimonios/{referencia}")
async def editar_testimonio(referencia: str, datos: TestimonioCambios, request: Request,
                            sesion: dict = Depends(requiere_permiso("contenido"))):
    cambios = datos.model_dump(exclude={"version"})
    try:
        hecho = await testimonios.editar(_testimonio_id(referencia), cambios, datos.version, **_quien(request, sesion))
    except testimonios.TestimonioError as error:
        raise _error_contenido(error)
    return {"ok": True, "testimonio": jsonable_encoder(testimonios.para_panel(hecho))}


@router.get("/{resto:path}", include_in_schema=False)
async def no_existe(resto: str, sesion: dict = Depends(requiere_sesion)):
    # Rutas desconocidas: primero se exige sesión, así no se revela qué existe.
    raise HTTPException(status_code=404, detail="No existe.")

"""Pruebas de seguridad del acceso al panel (etapa A).

Usan una base de datos DESCARTABLE en el mismo cluster (nunca "mi_tienda"):
se crea al empezar y se elimina al terminar.

    .venv/Scripts/python.exe pruebas/probar_panel_acceso.py
"""

import asyncio
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import jwt  # noqa: E402
from bson import ObjectId  # noqa: E402
from pydantic import ValidationError  # noqa: E402

import config  # noqa: E402
from database import db  # noqa: E402
from main import app  # noqa: E402
from models.usuario import CambioPassword, Usuario  # noqa: E402
from panel import api as panel_api, paginas as panel_paginas  # noqa: E402
from security import ALGORITHM, SECRET_KEY, crear_token, hashear  # noqa: E402
from servicios import acceso  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

ORIGEN = "https://prueba"
CLAVE_DUENA = "Collares de Perlas 2026"
CLAVE_EDITOR = "Pulseras Tejidas 2026"
resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


def cliente(ip="127.0.0.1", **extra):
    transporte = httpx.ASGITransport(app=app, client=(ip, 5000))
    return httpx.AsyncClient(transport=transporte, base_url=ORIGEN, headers={"Origin": ORIGEN}, **extra)


async def ingresar(c, usuario, password, siguiente=None):
    ruta = "/admin/api/ingresar" + (f"?siguiente={siguiente}" if siguiente else "")
    return await c.post(ruta, json={"usuario": usuario, "password": password})


async def csrf_de(c):
    r = await c.get("/admin")
    m = re.search(r'<meta name="csrf" content="([^"]+)"', r.text)
    return m.group(1) if m else None


async def crear_usuario(nombre, password, **extra):
    doc = {"username": nombre, "password": hashear(password), "tienda_id": config.TIENDA_ID, **extra}
    r = await db.usuarios.insert_one(doc)
    return r.inserted_id


async def main():
    await acceso.asegurar_indices()
    duena_id = await crear_usuario("duena_prueba", CLAVE_DUENA, rol="duena")
    await crear_usuario("editor_prueba", CLAVE_EDITOR, rol="editor")
    await crear_usuario("inactiva_prueba", CLAVE_DUENA, rol="duena", activo=False)
    # Cuenta "vieja", como las creadas antes del panel: sin rol ni tienda_id
    await db.usuarios.insert_one({"username": "vieja_prueba", "password": hashear(CLAVE_DUENA)})

    # ------------------------------------------------------------ modelo
    hash_ok = hashear("Una Clave Larga 99")
    comprobar("Usuario: se puede crear con un hash argon2",
              Usuario(username="duena", password=hash_ok, tienda_id="arzu").rol == "duena")
    for nombre, datos in [
        ("Usuario: rechaza contraseña en texto plano", {"username": "duena", "password": "texto-plano", "tienda_id": "arzu"}),
        ("Usuario: rechaza usuario con espacios", {"username": "la duena", "password": hash_ok, "tienda_id": "arzu"}),
        ("Usuario: rechaza usuario corto", {"username": "ab", "password": hash_ok, "tienda_id": "arzu"}),
        ("Usuario: rechaza rol inexistente", {"username": "duena", "password": hash_ok, "tienda_id": "arzu", "rol": "admin"}),
    ]:
        try:
            Usuario(**datos)
            comprobar(nombre, False)
        except ValidationError:
            comprobar(nombre, True)
    for nombre, datos in [
        ("CambioPassword: rechaza contraseña débil", {"actual": "x", "nueva": "cortita1A", "repetir": "cortita1A"}),
        ("CambioPassword: rechaza sin números", {"actual": "x", "nueva": "Sin Numeros Aca", "repetir": "Sin Numeros Aca"}),
        ("CambioPassword: rechaza si no coinciden", {"actual": "x", "nueva": "Buena Clave 2026", "repetir": "Buena Clave 2027"}),
        ("CambioPassword: rechaza igual a la actual", {"actual": "Buena Clave 2026", "nueva": "Buena Clave 2026", "repetir": "Buena Clave 2026"}),
    ]:
        try:
            CambioPassword(**datos)
            comprobar(nombre, False)
        except ValidationError:
            comprobar(nombre, True)

    # ------------------------------------------------------------ sin sesión
    async with cliente("10.0.0.1") as c:
        paginas_ok = []
        for ruta in panel_paginas.router.routes:
            if ruta.path == "/admin/ingresar":
                continue
            r = await c.get(ruta.path.replace("{clave}", "pedidos"))
            paginas_ok.append(r.status_code == 303 and r.headers["location"].startswith("/admin/ingresar?siguiente="))
        comprobar("sin sesión, todas las páginas del panel llevan al ingreso", all(paginas_ok) and len(paginas_ok) >= 4)
        r = await c.get("/admin/marca")
        comprobar("…y recuerdan adónde volver", "siguiente=/admin/marca" in r.headers["location"], r.headers.get("location"))

        api_ok = []
        for ruta in panel_api.router.routes:
            if ruta.path == "/admin/api/ingresar":
                continue
            ruta_real = ruta.path.replace("{sesion_id}", "0" * 24).replace("{resto:path}", "cualquier/cosa")
            for metodo in ruta.methods:
                r = await c.request(metodo, ruta_real)
                api_ok.append((ruta_real, metodo, r.status_code))
        comprobar("sin sesión, toda la API del panel responde 401", all(s == 401 for *_, s in api_ok) and len(api_ok) >= 9, api_ok)
        r = await c.get("/admin/api/no-existe")
        comprobar("una ruta inexistente de la API también pide sesión (no revela qué existe)", r.status_code == 401)
        r = await c.get("/admin/ingresar")
        comprobar("la página de ingreso se ve sin sesión", r.status_code == 200 and "data-ingreso" in r.text)

    # ------------------------------------------------------------ ingreso
    async with cliente("10.0.0.2") as c:
        r1 = await ingresar(c, "duena_prueba", "Contraseña Incorrecta 1")
        r2 = await ingresar(c, "no_existe_prueba", "Contraseña Incorrecta 1")
        comprobar("contraseña incorrecta → 401", r1.status_code == 401)
        comprobar("usuario inexistente → mismo 401 y mismo mensaje",
                  r2.status_code == 401 and r1.json() == r2.json(), (r1.json(), r2.json()))
        r = await ingresar(c, "inactiva_prueba", CLAVE_DUENA)
        comprobar("una cuenta desactivada no puede ingresar", r.status_code == 401)
        r = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        cookie = r.headers.get("set-cookie", "").lower()
        comprobar("ingreso correcto → 200", r.status_code == 200, r.text)
        comprobar("la cookie es HttpOnly, Secure, SameSite=Strict y solo para /admin",
                  all(x in cookie for x in ("httponly", "secure", "samesite=strict", "path=/admin")), cookie)
        token = c.cookies.get(config.COOKIE_SESION)
        comprobar("la respuesta no incluye el token de sesión", token and token not in r.text)
        sesion = await db.sesiones.find_one({"usuario_id": duena_id})
        comprobar("en la base se guarda el hash del token, nunca el token",
                  sesion and sesion["token_hash"] == acceso.hash_token(token) and token not in json.dumps(sesion, default=str))
        comprobar("la sesión lleva tienda_id", sesion and sesion.get("tienda_id") == config.TIENDA_ID)
        r = await c.get("/admin")
        comprobar("con sesión, el inicio del panel se ve", r.status_code == 200 and "Hola, duena_prueba" in r.text)
        comprobar("la página trae su token CSRF", await csrf_de(c))
        r = await c.get("/admin/ingresar")
        comprobar("con sesión, /admin/ingresar lleva al panel", r.status_code == 303 and r.headers["location"] == "/admin")

    async with cliente("10.0.0.3") as c:
        r = await ingresar(c, "duena_prueba", CLAVE_DUENA, siguiente="/admin/cuenta")
        comprobar("después de ingresar vuelve a la página pedida", r.json().get("siguiente") == "/admin/cuenta")
        for malo in ("https://otro-sitio.com", "//otro-sitio.com", "/admin\\..\\x", "/tienda"):
            r = await ingresar(c, "duena_prueba", CLAVE_DUENA, siguiente=malo)
            if r.json().get("siguiente") != "/admin":
                comprobar(f"no redirige afuera del panel ({malo})", False, r.json())
                break
        else:
            comprobar("no redirige a otros sitios ni fuera del panel", True)
        viejo = c.cookies.get(config.COOKIE_SESION)
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        comprobar("volver a ingresar reemplaza la sesión anterior del navegador",
                  await db.sesiones.find_one({"token_hash": acceso.hash_token(viejo)}) is None)

    async with cliente("10.0.0.4") as c:
        r = await c.post("/admin/api/ingresar", json={"usuario": "duena_prueba", "password": CLAVE_DUENA},
                         headers={"Origin": "https://otro-sitio.com"})
        comprobar("ingreso desde otro sitio → 403", r.status_code == 403)
        r = await ingresar(c, "vieja_prueba", CLAVE_DUENA)
        comprobar("una cuenta creada antes del panel ingresa como dueña",
                  r.status_code == 200 and r.json().get("rol") == "duena", r.text)

    # ------------------------------------------------------------ CSRF
    async with cliente("10.0.0.5") as c:
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        csrf = await csrf_de(c)
        r = await c.post("/admin/api/salir")
        comprobar("acción sin token CSRF → 403", r.status_code == 403)
        r = await c.post("/admin/api/salir", headers={"X-CSRF-Token": "inventado"})
        comprobar("acción con token CSRF falso → 403", r.status_code == 403)
        r = await c.post("/admin/api/salir", headers={"X-CSRF-Token": csrf, "Origin": "https://otro-sitio.com"})
        comprobar("acción con token correcto pero desde otro sitio → 403", r.status_code == 403)
        r = await c.delete(f"/admin/api/cuenta/sesiones/{'0' * 24}")
        comprobar("borrar sin token CSRF → 403", r.status_code == 403)
        r = await c.get("/admin/api/sesion")
        comprobar("los rechazos anteriores no cerraron la sesión", r.status_code == 200)

        # --- salir
        token = c.cookies.get(config.COOKIE_SESION)
        r = await c.post("/admin/api/salir", headers={"X-CSRF-Token": csrf})
        comprobar("cerrar sesión → 200 y borra la cookie",
                  r.status_code == 200 and config.COOKIE_SESION not in c.cookies, r.text)
        comprobar("…y borra la sesión de la base", await db.sesiones.find_one({"token_hash": acceso.hash_token(token)}) is None)
    async with cliente("10.0.0.5", cookies={config.COOKIE_SESION: token}) as c:
        r = await c.get("/admin/api/sesion")
        comprobar("el token de una sesión cerrada ya no sirve", r.status_code == 401)

    # ------------------------------------------------------------ límite de intentos
    await db.intentos_acceso.delete_many({})
    async with cliente("10.0.1.1") as c:
        for _ in range(config.LOGIN_INTENTOS_USUARIO):
            await ingresar(c, "editor_prueba", "Mal 123456789 X")
        r = await ingresar(c, "editor_prueba", CLAVE_EDITOR)
        comprobar(f"tras {config.LOGIN_INTENTOS_USUARIO} fallos, ni la contraseña correcta entra → 429",
                  r.status_code == 429 and r.headers.get("retry-after"), r.status_code)
        r = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        comprobar("el bloqueo es por cuenta: otra cuenta desde la misma IP entra", r.status_code == 200)
    async with cliente("10.0.1.2") as c:
        r = await ingresar(c, "editor_prueba", CLAVE_EDITOR)
        comprobar("…y la cuenta bloqueada tampoco entra desde otra IP", r.status_code == 429)
        r = await c.post("/auth/login", data={"username": "editor_prueba", "password": CLAVE_EDITOR})
        comprobar("/auth/login (el de /docs) respeta el mismo bloqueo → 429", r.status_code == 429)
    comprobar("el bloqueo queda en la actividad",
              await db.auditoria.find_one({"accion": "ingreso_bloqueado", "usuario": "editor_prueba"}))
    await db.intentos_acceso.update_many({}, {"$set": {"fecha": acceso.ahora() - timedelta(minutes=config.LOGIN_VENTANA_MINUTOS + 1)}})
    async with cliente("10.0.1.3") as c:
        r = await ingresar(c, "editor_prueba", CLAVE_EDITOR)
        comprobar("pasada la ventana de bloqueo, vuelve a entrar", r.status_code == 200)

    await db.intentos_acceso.delete_many({})
    async with cliente("10.0.1.4") as c:
        for _ in range(config.LOGIN_INTENTOS_USUARIO - 1):
            await ingresar(c, "duena_prueba", "Mal 123456789 X")
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        for _ in range(config.LOGIN_INTENTOS_USUARIO - 1):
            await ingresar(c, "duena_prueba", "Mal 123456789 X")
        r = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        comprobar("un ingreso correcto reinicia el contador de la cuenta", r.status_code == 200)

    await db.intentos_acceso.delete_many({})
    async with cliente("10.0.1.5") as c:
        for i in range(config.LOGIN_INTENTOS_IP):
            await ingresar(c, f"probando_{i}", "Mal 123456789 X")
        r = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        comprobar(f"tras {config.LOGIN_INTENTOS_IP} fallos desde una IP, esa IP queda bloqueada", r.status_code == 429)
    async with cliente("10.0.1.6") as c:
        r = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        comprobar("…pero la cuenta entra desde otra IP", r.status_code == 200)
    await db.intentos_acceso.delete_many({})

    # ------------------------------------------------------------ vencimiento
    async with cliente("10.0.2.1") as c:
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = acceso.hash_token(c.cookies.get(config.COOKIE_SESION))
        await db.sesiones.update_one({"token_hash": h}, {"$set": {
            "ultima_actividad": acceso.ahora() - timedelta(minutes=config.SESION_INACTIVIDAD_MINUTOS + 1)}})
        r = await c.get("/admin/api/sesion")
        comprobar("sesión sin uso por más del límite → 401", r.status_code == 401)
        comprobar("…y se borra", await db.sesiones.find_one({"token_hash": h}) is None)

        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = acceso.hash_token(c.cookies.get(config.COOKIE_SESION))
        await db.sesiones.update_one({"token_hash": h}, {"$set": {"expira": acceso.ahora() - timedelta(seconds=1)}})
        r = await c.get("/admin/api/sesion")
        comprobar("sesión vencida → 401", r.status_code == 401)

        await ingresar(c, "editor_prueba", CLAVE_EDITOR)
        await db.usuarios.update_one({"username": "editor_prueba"}, {"$set": {"activo": False}})
        r = await c.get("/admin/api/sesion")
        comprobar("al desactivar la cuenta, su sesión deja de servir", r.status_code == 401)
        await db.usuarios.update_one({"username": "editor_prueba"}, {"$set": {"activo": True}})

        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        await db.usuarios.update_one({"_id": duena_id}, {"$set": {"password_cambiada": acceso.ahora() + timedelta(seconds=1)}})
        r = await c.get("/admin/api/sesion")
        comprobar("cambiar la contraseña desde herramientas/admin.py cierra las sesiones del panel", r.status_code == 401)
        await db.usuarios.update_one({"_id": duena_id}, {"$unset": {"password_cambiada": ""}})

    # ------------------------------------------------------------ cambio de contraseña
    await db.sesiones.delete_many({})
    nueva = "Aros Celestes Nuevos 77"
    async with cliente("10.0.3.1") as c1, cliente("10.0.3.2") as c2:
        await ingresar(c1, "duena_prueba", CLAVE_DUENA)
        await ingresar(c2, "duena_prueba", CLAVE_DUENA)
        csrf = await csrf_de(c1)
        h = {"X-CSRF-Token": csrf}

        r = await c1.post("/admin/api/cuenta/password", headers=h, json={"actual": "No Es Esta 123", "nueva": nueva, "repetir": nueva})
        comprobar("contraseña actual incorrecta → 400 en el campo actual",
                  r.status_code == 400 and r.json()["detail"]["campo"] == "actual", r.text)
        comprobar("…y queda en la actividad", await db.auditoria.find_one({"accion": "password_fallida"}))
        r = await c1.post("/admin/api/cuenta/password", headers=h, json={"actual": CLAVE_DUENA, "nueva": "debil", "repetir": "debil"})
        comprobar("contraseña nueva débil → 422", r.status_code == 422)
        r = await c1.post("/admin/api/cuenta/password", headers=h, json={"actual": CLAVE_DUENA, "nueva": nueva, "repetir": nueva + "x"})
        comprobar("contraseñas que no coinciden → 422", r.status_code == 422)
        r = await c1.post("/admin/api/cuenta/password", headers=h,
                          json={"actual": CLAVE_DUENA, "nueva": "Soy duena_prueba 99", "repetir": "Soy duena_prueba 99"})
        comprobar("contraseña que incluye el usuario → 422", r.status_code == 422, r.text)
        r = await c1.post("/admin/api/cuenta/password", json={"actual": CLAVE_DUENA, "nueva": nueva, "repetir": nueva})
        comprobar("cambiar la contraseña sin token CSRF → 403", r.status_code == 403)

        r = await c1.post("/admin/api/cuenta/password", headers=h, json={"actual": CLAVE_DUENA, "nueva": nueva, "repetir": nueva})
        datos = r.json()
        comprobar("cambio de contraseña correcto → 200 y cierra la otra sesión",
                  r.status_code == 200 and datos.get("sesiones_cerradas") == 1, r.text)
        comprobar("el otro dispositivo queda afuera", (await c2.get("/admin/api/sesion")).status_code == 401)
        comprobar("este dispositivo sigue adentro con una sesión nueva", (await c1.get("/admin/api/sesion")).status_code == 200)
        r = await c1.post("/admin/api/salir", headers=h)
        comprobar("el token CSRF viejo deja de servir", r.status_code == 403)
        comprobar("la respuesta trae el token CSRF nuevo", datos.get("csrf") and datos["csrf"] != csrf)
        doc = await db.usuarios.find_one({"_id": duena_id})
        comprobar("en la base queda el hash, nunca la contraseña",
                  doc["password"].startswith("$argon2") and nueva not in json.dumps(doc, default=str))
    async with cliente("10.0.3.3") as c:
        comprobar("la contraseña vieja ya no entra", (await ingresar(c, "duena_prueba", CLAVE_DUENA)).status_code == 401)
        comprobar("la nueva sí", (await ingresar(c, "duena_prueba", nueva)).status_code == 200)

    # ------------------------------------------------------------ sesiones abiertas
    await db.intentos_acceso.delete_many({})
    async with cliente("10.0.4.1") as c1, cliente("10.0.4.2") as c2, cliente("10.0.4.3") as c3, cliente("10.0.4.4") as ce:
        for c in (c1, c2, c3):
            await ingresar(c, "duena_prueba", nueva)
        await ingresar(ce, "editor_prueba", CLAVE_EDITOR)
        h = {"X-CSRF-Token": await csrf_de(c1)}
        lista = (await c1.get("/admin/api/cuenta/sesiones")).json()
        comprobar("la lista muestra solo las sesiones propias, con la actual marcada",
                  len(lista) >= 3 and sum(s["actual"] for s in lista) == 1, lista)
        actual = next(s["id"] for s in lista if s["actual"])
        r = await c1.delete(f"/admin/api/cuenta/sesiones/{actual}", headers=h)
        comprobar("no se puede cerrar la sesión actual por esa vía", r.status_code == 404)
        sesion_editor = await db.sesiones.find_one({"username": "editor_prueba"})
        r = await c1.delete(f"/admin/api/cuenta/sesiones/{sesion_editor['_id']}", headers=h)
        comprobar("no se puede cerrar la sesión de otra cuenta",
                  r.status_code == 404 and await db.sesiones.find_one({"_id": sesion_editor["_id"]}))
        otra = next(s["id"] for s in lista if not s["actual"])
        r = await c1.delete(f"/admin/api/cuenta/sesiones/{otra}", headers=h)
        comprobar("cerrar otra sesión propia → 200", r.status_code == 200)
        r = await c1.post("/admin/api/cuenta/sesiones/cerrar-otras", headers=h)
        comprobar("cerrar las demás → cierra las que quedaban", r.status_code == 200 and r.json()["cerradas"] >= 1, r.text)
        comprobar("…la sesión actual sigue", (await c1.get("/admin/api/sesion")).status_code == 200)
        comprobar("…y la de otra cuenta también", (await ce.get("/admin/api/sesion")).status_code == 200)

        # ------------------------------------------------------------ roles
        comprobar("editor: no ve la actividad de la tienda (API) → 403", (await ce.get("/admin/api/actividad")).status_code == 403)
        comprobar("editor: no ve la página Actividad → 403", (await ce.get("/admin/actividad")).status_code == 403)
        comprobar("editor: no entra a Pedidos → 403", (await ce.get("/admin/pedidos")).status_code == 403)
        r = await ce.get("/admin/productos")
        comprobar("editor: sí entra a Productos", r.status_code == 200)
        comprobar("editor: el menú no muestra Pedidos, Marca ni Actividad",
                  all(f'href="/admin/{x}"' not in r.text for x in ("pedidos", "marca", "actividad")))
        r = await c1.get("/admin/actividad")
        comprobar("dueña: ve la actividad con ingresos e intentos fallidos",
                  r.status_code == 200 and "Intento de ingreso fallido" in r.text and "Ingresó al panel" in r.text)
        comprobar("dueña: la API de actividad responde", (await c1.get("/admin/api/actividad")).status_code == 200)
        comprobar("una sección inexistente → 404", (await c1.get("/admin/no-existe")).status_code == 404)
        r = await c1.get("/admin/cuenta")
        comprobar("Mi cuenta se ve", r.status_code == 200 and "data-password" in r.text)

        # ------------------------------------------------------------ cabeceras
        r = await c1.get("/admin")
        csp = r.headers.get("content-security-policy", "")
        comprobar("el panel envía CSP sin scripts en línea", "script-src 'self'" in csp and "unsafe-inline" not in csp, csp)
        comprobar("el panel no se puede mostrar dentro de otro sitio",
                  r.headers.get("x-frame-options") == "DENY" and "frame-ancestors 'none'" in csp)
        comprobar("el panel no se guarda en caché ni lo indexan buscadores",
                  r.headers.get("cache-control") == "no-store" and "noindex" in r.headers.get("x-robots-tag", ""))
        sin_inline = True
        for ruta in ("/admin", "/admin/cuenta", "/admin/actividad", "/admin/pedidos", "/admin/ingresar"):
            html = (await (c1 if ruta != "/admin/ingresar" else c3).get(ruta)).text
            if re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html) or re.search(r"\sstyle=\"", html):
                sin_inline = False
        comprobar("las páginas del panel no tienen scripts ni estilos en línea (cumplen la CSP)", sin_inline)
        r = await c1.get("/")
        comprobar("la tienda pública no recibe las cabeceras del panel",
                  r.headers.get("content-security-policy") != csp and r.headers.get("cache-control") != "no-store")

    # ------------------------------------------------------------ tokens de la API (auditoría B2)
    await probar_tokens_api(duena_id, nueva)

    # ------------------------------------------------------------ tienda intacta y registros
    async with cliente("10.0.5.1") as c:
        estados = {p: (await c.get(p)).status_code for p in
                   ("/", "/productos-tienda", "/carrito", "/checkout", "/contacto", "/nosotros")}
        comprobar("las páginas de la tienda siguen respondiendo", all(s == 200 for s in estados.values()), estados)
    eventos = await db.auditoria.find().to_list()
    texto = json.dumps(eventos, default=str)
    comprobar("la actividad nunca guarda contraseñas",
              all(clave not in texto for clave in (CLAVE_DUENA, CLAVE_EDITOR, nueva, "Mal 123456789 X")))
    comprobar("cada registro lleva tienda_id", eventos and all(e.get("tienda_id") == config.TIENDA_ID for e in eventos))
    indices_s = await db.sesiones.index_information()
    indices_u = await db.usuarios.index_information()
    comprobar("las sesiones vencidas las borra MongoDB solo (índice TTL)",
              indices_s.get("vence_sola", {}).get("expireAfterSeconds") == 0)
    comprobar("los usuarios no se pueden repetir (índice único)", indices_u.get("usuario_unico", {}).get("unique"))


def token_a_mano(usuario, emitido, **extra):
    """Un token firmado como los de la API, con la fecha de emisión elegida."""
    datos = {"sub": usuario, "iat": int(emitido.timestamp()),
             "exp": datetime.now(timezone.utc) + timedelta(minutes=30), **extra}
    return {"Authorization": f"Bearer {jwt.encode(datos, SECRET_KEY, algorithm=ALGORITHM)}"}


async def login_api(c, usuario, password):
    r = await c.post("/auth/login", data={"username": usuario, "password": password},
                     headers={"User-Agent": "cliente-api-prueba"})
    token = r.json().get("access_token") if r.status_code == 200 else None
    return r, ({"Authorization": f"Bearer {token}"} if token else {}), token


async def probar_tokens_api(duena_id, clave):
    await db.intentos_acceso.delete_many({})
    # Las secciones anteriores cambiaron la contraseña y cerraron sesiones recién:
    # se llevan esos cortes una hora atrás para poder probar tokens "de hace 5 minutos".
    await db.usuarios.update_one({"_id": duena_id}, {
        "$set": {"password_cambiada": datetime.now(timezone.utc) - timedelta(hours=1)},
        "$unset": {"tokens_desde": ""}})
    async with cliente("10.0.6.1") as panel, cliente("10.0.6.2") as api:
        await ingresar(panel, "duena_prueba", clave)
        h = {"X-CSRF-Token": await csrf_de(panel)}

        # --- el token queda registrado como sesión -------------------------------------
        r, auth1, token1 = await login_api(api, "duena_prueba", clave)
        datos = jwt.decode(token1, SECRET_KEY, algorithms=[ALGORITHM])
        sid = datos.get("sid")
        registro = await db.sesiones.find_one({"_id": ObjectId(sid)}) if sid and ObjectId.is_valid(sid) else None
        comprobar("API: el login devuelve un token con el id de su sesión (sid)",
                  r.status_code == 200 and registro is not None, r.text)
        comprobar("…la sesión es de tipo api, de la cuenta, sin CSRF y vence con el token",
                  registro and registro["tipo"] == "api" and registro["usuario_id"] == duena_id
                  and "csrf" not in registro and abs(registro["expira"].timestamp() - datos["exp"]) < 2, registro)
        comprobar("…el token funciona", (await api.get("/pedidos/", headers=auth1)).status_code == 200)
        comprobar("…el token no se guarda en la base (ni el token ni su sid como hash)",
                  token1 not in json.dumps(registro, default=str)
                  and registro["token_hash"] not in (acceso.hash_token(token1), acceso.hash_token(sid)))
        lista = (await panel.get("/admin/api/cuenta/sesiones")).json()
        de_api = [s for s in lista if s["id"] == sid]
        comprobar("Mi cuenta: el token aparece en Sesiones abiertas, marcado como api y no como el actual",
                  len(de_api) == 1 and de_api[0]["tipo"] == "api" and not de_api[0]["actual"]
                  and all(s["tipo"] == "panel" for s in lista if s["id"] != sid), lista)

        # --- una sesión de la API nunca sirve como cookie del panel ------------------------
        comprobar("ni el token ni su sid sirven como cookie del panel",
                  await acceso.sesion_valida(token1) is None and await acceso.sesion_valida(sid) is None)
        await db.sesiones.insert_one({**{k: v for k, v in registro.items() if k != "_id"},
                                      "token_hash": acceso.hash_token("valor-conocido-de-prueba")})
        comprobar("aunque alguien conociera el valor de su hash, una sesión api no abre el panel",
                  await acceso.sesion_valida("valor-conocido-de-prueba") is None)
        await db.sesiones.delete_one({"token_hash": acceso.hash_token("valor-conocido-de-prueba")})
        sesion_panel = await db.sesiones.find_one({"usuario_id": duena_id, "tipo": {"$exists": False}})
        comprobar("un token con el sid de una sesión del panel no sirve",
                  (await api.get("/pedidos/", headers=token_a_mano("duena_prueba", datetime.now(timezone.utc),
                                                                   sid=str(sesion_panel["_id"])))).status_code == 401)
        for nombre, valor in [("inventado", str(ObjectId())), ("que no es un id", "no-es-un-id"), ("numérico", 123)]:
            r = await api.get("/pedidos/", headers=token_a_mano("duena_prueba", datetime.now(timezone.utc), sid=valor))
            comprobar(f"un token con sid {nombre} → 401", r.status_code == 401, r.status_code)

        # --- el permiso sigue saliendo del rol, no del token ------------------------------
        r, auth_editor, token_editor = await login_api(api, "editor_prueba", CLAVE_EDITOR)
        comprobar("editor: también recibe un token registrado, pero sin permiso de pedidos → 403",
                  r.status_code == 200 and (await api.get("/pedidos/", headers=auth_editor)).status_code == 403)
        sid_editor = jwt.decode(token_editor, SECRET_KEY, algorithms=[ALGORITHM])["sid"]
        comprobar("un token de la dueña con el sid de la sesión del editor no sirve",
                  (await api.get("/pedidos/", headers=token_a_mano("duena_prueba", datetime.now(timezone.utc),
                                                                   sid=sid_editor))).status_code == 401)

        # --- revocación individual ---------------------------------------------------------
        r, auth2, _ = await login_api(api, "duena_prueba", clave)
        r = await panel.delete(f"/admin/api/cuenta/sesiones/{sid}", headers=h)
        comprobar("Mi cuenta: cerrar la sesión del token → 200", r.status_code == 200, r.text)
        comprobar("…ese token deja de funcionar al instante", (await api.get("/pedidos/", headers=auth1)).status_code == 401)
        comprobar("…los demás tokens siguen", (await api.get("/pedidos/", headers=auth2)).status_code == 200)

        # --- vencimiento del registro --------------------------------------------------------
        sid2 = jwt.decode(auth2["Authorization"][7:], SECRET_KEY, algorithms=[ALGORITHM])["sid"]
        await db.sesiones.update_one({"_id": ObjectId(sid2)},
                                     {"$set": {"expira": datetime.now(timezone.utc) - timedelta(seconds=1)}})
        comprobar("un token cuya sesión venció → 401 y la sesión se borra",
                  (await api.get("/pedidos/", headers=auth2)).status_code == 401
                  and await db.sesiones.find_one({"_id": ObjectId(sid2)}) is None)

        # --- revocación global: "Cerrar las demás sesiones" -------------------------------------
        _, auth3, _ = await login_api(api, "duena_prueba", clave)
        _, auth4, _ = await login_api(api, "duena_prueba", clave)
        anterior = token_a_mano("duena_prueba", datetime.now(timezone.utc) - timedelta(minutes=5))
        comprobar("compatibilidad: un token anterior al registro (sin sid) sigue funcionando",
                  (await api.get("/pedidos/", headers=anterior)).status_code == 200)
        r = await panel.post("/admin/api/cuenta/sesiones/cerrar-otras", headers=h)
        comprobar("cerrar las demás sesiones también cuenta los tokens", r.status_code == 200 and r.json()["cerradas"] >= 2, r.text)
        codigos = [(await api.get("/pedidos/", headers=a)).status_code for a in (auth3, auth4)]
        comprobar("…los tokens registrados dejan de funcionar", codigos == [401, 401], codigos)
        comprobar("…y también los anteriores al registro (sin sid)",
                  (await api.get("/pedidos/", headers=anterior)).status_code == 401)
        comprobar("…la sesión actual del panel sigue", (await panel.get("/admin/api/sesion")).status_code == 200)
        comprobar("…los tokens del editor no se tocan", (await api.get("/productos/", headers=auth_editor)).status_code == 200
                  and await db.sesiones.find_one({"_id": ObjectId(sid_editor)}) is not None)
        comprobar("un token sin sid emitido después del corte funciona (no se rompe ningún cliente)",
                  (await api.get("/pedidos/", headers={"Authorization": f"Bearer {crear_token('duena_prueba')}"})).status_code == 200)
        _, auth5, _ = await login_api(api, "duena_prueba", clave)
        comprobar("un login nuevo después del corte funciona", (await api.get("/pedidos/", headers=auth5)).status_code == 200)

        # --- cambiar la contraseña cierra los tokens --------------------------------------------
        nueva = "Aros de Plata Martillada 2027"
        r = await panel.post("/admin/api/cuenta/password", headers=h, json={"actual": clave, "nueva": nueva, "repetir": nueva})
        comprobar("cambio de contraseña → borra también las sesiones de la API",
                  r.status_code == 200 and await db.sesiones.count_documents({"usuario_id": duena_id, "tipo": "api"}) == 0, r.text)
        comprobar("…y el token deja de funcionar", (await api.get("/pedidos/", headers=auth5)).status_code == 401)
        eventos = json.dumps(await db.auditoria.find({"origen": "api"}).to_list(), default=str)
        comprobar("la actividad registra los ingresos por la API sin guardar tokens ni contraseñas",
                  "ingreso" in eventos and token1 not in eventos and clave not in eventos and nueva not in eventos)


async def limpiar():
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    await otro.drop_database(BASE)
    quedan = await otro.list_database_names()
    await otro.close()
    return BASE not in quedan, "mi_tienda" in quedan

try:
    asyncio.run(main())
finally:
    # Siempre se borra la base descartable, aunque una prueba falle
    borrada, real = asyncio.run(limpiar())
print(f"\nBase de prueba {BASE} eliminada: {borrada} | base real intacta: {real}")
fallas = [n for n, ok in resultados if not ok]
print(f"{len(resultados) - len(fallas)}/{len(resultados)} pruebas OK")
sys.exit(1 if fallas else 0)

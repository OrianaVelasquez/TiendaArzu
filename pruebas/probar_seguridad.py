"""Pruebas de la etapa F: endurecimiento de seguridad antes de publicar.

1. La base de datos se elige solo con MONGODB_DB: si falta, la aplicación no
   arranca (nunca usa "mi_tienda" por su cuenta).
2. Las herramientas que escriben en MongoDB muestran el destino y, si es la
   base real, piden confirmarlo. Se prueban con una base FALSA que falla ante
   cualquier uso: así se comprueba que cancelan antes de tocar nada.
3. Límite de pedidos nuevos por IP en POST /checkout/pedidos.
4. POST /pedidos/ retirada (410).
5. Auditoría B1 y B4: documentación de la API cerrada en producción y
   cabeceras de seguridad en toda la tienda pública.

Lo que usa MongoDB va a una base DESCARTABLE en el mismo cluster (nunca
"mi_tienda"): se crea al empezar y se elimina al terminar.

    .venv/Scripts/python.exe pruebas/probar_seguridad.py
"""

import asyncio
import base64
import builtins
import contextlib
import hashlib
import io
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límites chicos para poder alcanzarlos en las pruebas
os.environ["PEDIDOS_POR_IP_15_MIN"] = "3"
os.environ["PEDIDOS_POR_IP_DIA"] = "5"
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import httpx  # noqa: E402
from bson import ObjectId, json_util  # noqa: E402

import config  # noqa: E402
import database  # noqa: E402
from database import BaseNoConfigurada, db, nombre_base  # noqa: E402
from herramientas import admin, destino, importar_fotos, migrar_pedidos  # noqa: E402
from main import app  # noqa: E402
from servicios import limites  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


# =================================================================== 1. Base de datos
def probar_seleccion_de_base():
    comprobar("config: los límites de pedidos se leen del entorno",
              config.PEDIDOS_POR_IP_15_MIN == 3 and config.PEDIDOS_POR_IP_DIA == 5)
    for nombre, entorno in [("sin la variable", {}), ("vacía", {"MONGODB_DB": ""}),
                            ("solo espacios", {"MONGODB_DB": "   "})]:
        try:
            nombre_base(entorno)
            comprobar(f"nombre_base {nombre} → error", False)
        except BaseNoConfigurada as error:
            comprobar(f"nombre_base {nombre} → error claro que nombra MONGODB_DB", "MONGODB_DB" in str(error))
    comprobar("nombre_base con valor explícito lo devuelve (sin espacios)",
              nombre_base({"MONGODB_DB": " arzu_staging "}) == "arzu_staging")
    comprobar("la base en uso es la de MONGODB_DB", database.NOMBRE_BASE == BASE == db.name)

    # El módulo real, importado en otro proceso. En una carpeta sin .env
    # (load_dotenv no encuentra nada) y sin MONGODB_DB: no debe arrancar.
    # MONGODB_URL apunta a un servidor que no existe: si el código intentara
    # conectarse, no llegaría a ningún lado.
    url_falsa = "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=200"
    carpeta = Path(tempfile.mkdtemp(prefix="arzu_base_"))
    try:
        shutil.copy(RAIZ / "database.py", carpeta / "database.py")
        entorno = {k: v for k, v in os.environ.items() if k not in ("MONGODB_DB", "MONGODB_URL")}
        entorno["MONGODB_URL"] = url_falsa

        r = subprocess.run([sys.executable, "-c", "import database"], cwd=carpeta, env=entorno,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        comprobar("sin MONGODB_DB (ni .env) el módulo de base no carga", r.returncode != 0, r.stdout)
        comprobar("…con el error BaseNoConfigurada que nombra MONGODB_DB",
                  "BaseNoConfigurada" in r.stderr and "MONGODB_DB" in r.stderr, r.stderr[-300:])
        comprobar("…y no menciona ni usa mi_tienda", "mi_tienda" not in r.stderr and "mi_tienda" not in r.stdout)

        r = subprocess.run([sys.executable, "-c", "import database; print(database.db.name)"], cwd=carpeta,
                           env={**entorno, "MONGODB_DB": "arzu_local_explicita"},
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        comprobar("con MONGODB_DB explícita (desarrollo local) usa esa base",
                  r.returncode == 0 and r.stdout.strip() == "arzu_local_explicita", r.stderr[-300:])
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)

    # La aplicación completa, como en Render (RENDER definida), con MONGODB_DB
    # vacía: el valor del entorno gana sobre el .env, así que no puede caer en
    # el .env local ni en mi_tienda. Tiene que detenerse al importar main.
    entorno = {k: v for k, v in os.environ.items() if k != "MONGODB_URL"}
    entorno.update({"MONGODB_DB": "  ", "RENDER": "true", "MONGODB_URL": url_falsa})
    r = subprocess.run([sys.executable, "-c", "import main"], cwd=RAIZ, env=entorno,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    comprobar("producción con MONGODB_DB vacía: la aplicación no arranca",
              r.returncode != 0 and "MONGODB_DB" in r.stderr, r.stderr[-300:])


# =================================================================== 2. Herramientas
class BaseFalsa:
    """Una base que solo sabe su nombre: cualquier otro uso es un error de la prueba."""

    def __init__(self, nombre):
        self.name = nombre

    def __getattr__(self, atributo):
        raise AssertionError(f"la herramienta usó la base ({atributo}) antes de confirmar")

    def __getitem__(self, clave):
        raise AssertionError(f"la herramienta usó la base ([{clave!r}]) antes de confirmar")


def respuestas(*valores):
    """Simula el teclado. Sin valores, falla si se pregunta algo."""
    pendientes = list(valores)
    preguntas = []

    def entrada(pregunta=""):
        preguntas.append(pregunta)
        if not pendientes:
            raise AssertionError("no debía preguntar nada")
        valor = pendientes.pop(0)
        if isinstance(valor, BaseException):
            raise valor
        return valor
    entrada.preguntas = preguntas
    return entrada


def probar_herramientas():
    # --- confirmar_destino / mostrar_destino ------------------------------------
    lineas = []
    url = "mongodb+srv://usuario-secreto:clave-secreta@cluster0.ejemplo.mongodb.net/?retryWrites=true"
    destino.mostrar_destino("arzu_staging", "probar", salida=lineas.append, url=url)
    texto = "\n".join(lineas)
    comprobar("el destino muestra la base, el servidor y la operación",
              "arzu_staging" in texto and "cluster0.ejemplo.mongodb.net" in texto and "probar" in texto, texto)
    comprobar("…sin usuario, contraseña ni parámetros de la conexión",
              "usuario-secreto" not in texto and "clave-secreta" not in texto and "retryWrites" not in texto)
    comprobar("servidor con una dirección inválida → «desconocido»", destino.servidor("::no es url::") == "desconocido")

    entrada = respuestas()
    lineas = []
    comprobar("otra base: continúa sin preguntar",
              destino.confirmar_destino("arzu_staging", "x", entrada=entrada, salida=lineas.append)
              and not entrada.preguntas)
    for nombre, valor in [("una respuesta cualquiera", "si"), ("vacío", ""), ("en mayúsculas", "MI_TIENDA"),
                          ("fin de la entrada (EOF)", EOFError())]:
        lineas = []
        ok = destino.confirmar_destino("mi_tienda", "x", entrada=respuestas(valor), salida=lineas.append)
        comprobar(f"mi_tienda + {nombre} → cancela", ok is False and any("No se hizo ningún cambio" in x for x in lineas))
    lineas = []
    comprobar("mi_tienda + escribir «mi_tienda» → continúa",
              destino.confirmar_destino("mi_tienda", "x", entrada=respuestas("mi_tienda"), salida=lineas.append))
    comprobar("…después de avisar que es la base real", any("ATENCIÓN" in x and "REAL" in x for x in lineas))

    # --- admin.py ----------------------------------------------------------------
    llamadas = []

    async def espia():
        llamadas.append(admin.db.name)
    guardado = admin.db, admin.ACCIONES
    try:
        admin.ACCIONES = {k: (espia, d) for k, (_f, d) in guardado[1].items()}
        admin.db = BaseFalsa("mi_tienda")
        for accion in ("crear", "cambiar-password"):
            lineas = []
            codigo = admin.ejecutar(accion, entrada=respuestas("no"), salida=lineas.append)
            comprobar(f"admin.py {accion} en mi_tienda sin confirmar: sale con error y no hace nada",
                      codigo == 1 and not llamadas and any("mi_tienda" in x for x in lineas))
        codigo = admin.ejecutar("crear", entrada=respuestas("mi_tienda"), salida=[].append)
        comprobar("admin.py en mi_tienda confirmando: ejecuta la acción", codigo == 0 and llamadas == ["mi_tienda"])
        llamadas.clear()
        admin.db = BaseFalsa("arzu_staging")
        lineas = []
        codigo = admin.ejecutar("crear", entrada=respuestas(), salida=lineas.append)
        comprobar("admin.py en otra base: muestra el destino y ejecuta sin preguntar",
                  codigo == 0 and llamadas == ["arzu_staging"] and any("arzu_staging" in x for x in lineas))
    finally:
        admin.db, admin.ACCIONES = guardado

    # --- migrar_pedidos.py ---------------------------------------------------------
    pedidas = []

    async def migrar_espia(aplicar):
        pedidas.append(aplicar)
        return {"espia": True}
    guardado = migrar_pedidos.db, migrar_pedidos.migrar
    try:
        migrar_pedidos.migrar = migrar_espia
        migrar_pedidos.db = BaseFalsa("mi_tienda")
        lineas = []
        codigo = migrar_pedidos.principal(["--aplicar"], entrada=respuestas("dale"), salida=lineas.append)
        comprobar("migrar_pedidos --aplicar en mi_tienda sin confirmar: no migra", codigo == 1 and not pedidas)
        lineas = []
        codigo = migrar_pedidos.principal([], entrada=respuestas(), salida=lineas.append)
        comprobar("migrar_pedidos sin --aplicar: muestra el destino, no pregunta y solo lee",
                  codigo == 0 and pedidas == [False] and any("mi_tienda" in x for x in lineas))
        pedidas.clear()
        codigo = migrar_pedidos.principal(["--aplicar"], entrada=respuestas("mi_tienda"), salida=[].append)
        comprobar("migrar_pedidos --aplicar en mi_tienda confirmando: migra", codigo == 0 and pedidas == [True])
    finally:
        migrar_pedidos.db, migrar_pedidos.migrar = guardado

    # --- importar_fotos.py (por su main, con la línea de comandos) ------------------
    importadas = []

    async def importar_espia(carpeta, aplicar):
        importadas.append(aplicar)
        return {"detalle": [], "encontradas": 0, "nuevas": 0, "ya_estaban": 0, "con_problemas": 0}
    carpeta = tempfile.mkdtemp(prefix="arzu_fotos_")   # vacía: nunca la carpeta de fotos real
    guardado = importar_fotos.db, importar_fotos.importar, sys.argv, builtins.input

    def correr(*argumentos, teclado):
        sys.argv = ["importar_fotos.py", "--carpeta", carpeta, *argumentos]
        builtins.input = teclado
        salida = io.StringIO()
        try:
            with contextlib.redirect_stdout(salida):
                importar_fotos.main()
            return 0, salida.getvalue()
        except SystemExit as fin:
            return fin.code, salida.getvalue()
    try:
        importar_fotos.importar = importar_espia
        importar_fotos.db = BaseFalsa("mi_tienda")
        codigo, _ = correr("--aplicar", teclado=respuestas())
        comprobar("importar_fotos --aplicar en mi_tienda sin --base-real: se niega", codigo not in (0, None) and not importadas)
        codigo, texto = correr("--aplicar", "--base-real", teclado=respuestas("no"))
        comprobar("…con --base-real pero sin escribir «mi_tienda»: cancela", codigo == 1 and not importadas, texto)
        codigo, texto = correr("--aplicar", "--base-real", teclado=respuestas("mi_tienda"))
        comprobar("…con --base-real y la confirmación: importa", codigo == 0 and importadas == [True], texto)
        importadas.clear()
        codigo, texto = correr(teclado=respuestas())
        comprobar("importar_fotos sin --aplicar: muestra el destino y no pregunta",
                  codigo == 0 and importadas == [False] and "mi_tienda" in texto, texto)
    finally:
        importar_fotos.db, importar_fotos.importar, sys.argv, builtins.input = guardado
        shutil.rmtree(carpeta, ignore_errors=True)


# =================================================================== 3 y 4. Pedidos
async def producto(nombre, stock_inicial, precio=1000):
    r = await db.productos.insert_one({"nombre": nombre, "categoria": "aros", "tipo": None, "precio": precio,
                                       "colores": [], "fotos": [], "stock": stock_inicial})
    return str(r.inserted_id)


async def stock(pid):
    return (await db.productos.find_one({"_id": ObjectId(pid)}))["stock"]


def compra(pid, cantidad=1):
    return {"nombre": "Clienta Prueba", "telefono": "11 2345 6789", "email": "clienta@ejemplo.com",
            "entrega": {"metodo": "retiro"}, "items": [{"producto_id": pid, "cantidad": cantidad, "color": None}]}


def cliente(ip):
    """Cliente HTTP que llega a la aplicación desde la IP indicada."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 50000)), base_url="http://prueba")


async def probar_pedidos():
    # El arranque de la aplicación crea el índice que borra los contadores vencidos
    async with app.router.lifespan_context(app):
        pass
    indices = await db.limites.index_information()
    ttl = indices.get("vencimiento", {})
    comprobar("al arrancar se crea el índice TTL de los contadores",
              ttl.get("key") == [("vence", 1)] and ttl.get("expireAfterSeconds") == 0, indices)

    pid = await producto("Aros Límite", 1000)

    # --- POST /pedidos/ retirada ---------------------------------------------------
    async with cliente("203.0.113.1") as c:
        r = await c.post("/pedidos/", json={"nombre": "Viejo", "telefono": "11 2345 6789",
                                            "items": [{"producto_id": pid, "cantidad": 1}]})
    comprobar("POST /pedidos/ → 410 con la ruta nueva",
              r.status_code == 410 and r.json()["detail"]["usar"] == "/checkout/pedidos", r.text)
    comprobar("…no crea pedidos, no reserva stock ni cuenta para el límite",
              await db.pedidos.count_documents({}) == 0 and await stock(pid) == 1000
              and await db.limites.count_documents({}) == 0)
    async with cliente("203.0.113.1") as c:
        r = await c.patch(f"/pedidos/{ObjectId()}/estado", json={"estado": "pagado"})
        r2 = await c.get("/pedidos/")
    comprobar("GET y PATCH de /pedidos siguen existiendo y piden sesión", r.status_code == 401 and r2.status_code == 401)

    # --- Límite de 15 minutos (3 en las pruebas) ------------------------------------
    async with cliente("203.0.113.10") as c:
        creados = [await c.post("/checkout/pedidos", json=compra(pid)) for _ in range(3)]
        comprobar("los primeros pedidos dentro del límite se crean", all(x.status_code == 201 for x in creados),
                  [x.status_code for x in creados])
        antes = (await db.pedidos.count_documents({}), await stock(pid))
        r = await c.post("/checkout/pedidos", json=compra(pid))
    detalle = r.json().get("detail") or {}
    espera = r.headers.get("retry-after", "")
    comprobar("pasado el límite → 429", r.status_code == 429, r.text)
    comprobar("…con Retry-After en segundos (≤ 15 minutos)", espera.isdigit() and 1 <= int(espera) <= 900, espera)
    comprobar("…con código y un mensaje que el checkout puede mostrar",
              detalle.get("codigo") == "demasiados_pedidos" and "Esperá" in detalle.get("mensaje", ""), detalle)
    comprobar("…sin crear el pedido ni reservar stock",
              (await db.pedidos.count_documents({}), await stock(pid)) == antes)

    async with cliente("198.51.100.20") as c:
        r = await c.post("/checkout/pedidos", json=compra(pid))
    comprobar("otra IP no queda afectada", r.status_code == 201, r.text)

    # --- Idempotency-Key: un reintento no cuenta ---------------------------------------
    async with cliente("198.51.100.30") as c:
        clave = {"Idempotency-Key": "compra-repetida"}
        primero = await c.post("/checkout/pedidos", json=compra(pid), headers=clave)
        reintentos = [await c.post("/checkout/pedidos", json=compra(pid), headers=clave) for _ in range(5)]
        comprobar("5 reintentos de la misma compra devuelven el mismo pedido",
                  primero.status_code == 201 and all(x.status_code == 201 and x.json()["id"] == primero.json()["id"]
                                                     for x in reintentos), [x.status_code for x in reintentos])
        nuevos = [await c.post("/checkout/pedidos", json=compra(pid)) for _ in range(2)]
        comprobar("…y no gastaron el límite: entran 2 pedidos nuevos más",
                  all(x.status_code == 201 for x in nuevos), [x.status_code for x in nuevos])
        r = await c.post("/checkout/pedidos", json=compra(pid))
        comprobar("…el siguiente pedido nuevo ya no entra (429)", r.status_code == 429)
        r = await c.post("/checkout/pedidos", json=compra(pid), headers=clave)
        comprobar("con el límite alcanzado, el reintento de una compra ya hecha sigue respondiendo su pedido",
                  r.status_code == 201 and r.json()["id"] == primero.json()["id"], r.text)
        r = await c.post("/checkout/pedidos", json=compra(pid), headers={"Idempotency-Key": "compra-nueva"})
        comprobar("una clave nueva cuenta como pedido nuevo (429)", r.status_code == 429)

    # --- Pedidos inválidos (422) no gastan el límite ----------------------------------
    async with cliente("198.51.100.40") as c:
        malos = [await c.post("/checkout/pedidos", json={**compra(pid), "email": "no-es-mail"}) for _ in range(5)]
        r = await c.post("/checkout/pedidos", json=compra(pid))
    comprobar("5 envíos con datos inválidos (422) no cuentan: el pedido válido entra",
              all(x.status_code == 422 for x in malos) and r.status_code == 201, r.text)

    # --- Concurrencia: el contador es atómico -----------------------------------------
    async with cliente("198.51.100.50") as c:
        rs = await asyncio.gather(*[c.post("/checkout/pedidos", json=compra(pid)) for _ in range(10)])
    codigos = sorted(x.status_code for x in rs)
    comprobar("10 pedidos simultáneos con límite 3: entran exactamente 3",
              codigos.count(201) == 3 and codigos.count(429) == 7, codigos)

    # --- Privacidad y vencimiento de los contadores ------------------------------------
    documentos = await db.limites.find().to_list()
    texto = json_util.dumps(documentos)
    comprobar("los contadores no guardan la IP en claro",
              documentos and not any(ip in texto for ip in ("203.0.113.10", "198.51.100.20", "198.51.100.30")))
    ahora = datetime.now(timezone.utc)
    comprobar("cada contador tiene vencimiento futuro (lo borra el TTL)",
              all(d["vence"] > ahora for d in documentos) and all(d.get("tipo") == "pedidos" for d in documentos))
    comprobar("la huella depende de la IP y no la contiene",
              limites.huella("203.0.113.10") != limites.huella("203.0.113.11")
              and len(limites.huella("203.0.113.10")) == 32 and "203" not in limites.huella("203.0.113.10"))

    # --- Ventanas (con el reloj controlado) ---------------------------------------------
    base = datetime(2027, 3, 10, 12, 0, 30, tzinfo=timezone.utc)   # 30 s dentro de una ventana de 15 min
    ip = "192.0.2.77"
    for _ in range(3):
        await limites.contar_pedido(ip, base)
    try:
        await limites.contar_pedido(ip, base + timedelta(seconds=10))
        comprobar("4.º pedido en la misma ventana de 15 min → límite", False)
    except limites.LimiteSuperado as error:
        comprobar("4.º pedido en la misma ventana de 15 min → límite, con la espera hasta que termina",
                  error.espera == 15 * 60 - 40, error.espera)
    clave_ventana = f"pedidos:15min:{int(base.timestamp()) // 900 * 900}:{limites.huella(ip)}"
    comprobar("el intento rechazado no queda contado (la ventana sigue en 3)",
              (await db.limites.find_one({"_id": clave_ventana}))["n"] == 3)
    await limites.contar_pedido(ip, base + timedelta(minutes=15))
    await limites.contar_pedido(ip, base + timedelta(minutes=20))
    comprobar("en la ventana siguiente de 15 min vuelve a poder comprar (5 en el día)", True)
    try:
        await limites.contar_pedido(ip, base + timedelta(minutes=30))
        comprobar("pasado el máximo del día (5) → límite", False)
    except limites.LimiteSuperado as error:
        fin_del_dia = datetime(2027, 3, 11, tzinfo=timezone.utc)
        esperado = int((fin_del_dia - (base + timedelta(minutes=30))).total_seconds())
        comprobar("pasado el máximo del día (5) → límite hasta que empieza el día siguiente",
                  error.espera == esperado, (error.espera, esperado))
    await limites.contar_pedido(ip, base + timedelta(days=1))
    comprobar("al día siguiente vuelve a poder comprar", True)


# =================================================================== 5. Auditoría B1 y B4
RUTAS_DOCUMENTACION = ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"]

# Se ejecuta en otro proceso con ENTORNO=produccion (la configuración se lee al
# importar). MONGODB_URL apunta a un servidor que no existe y la base es
# descartable: estas rutas no usan MongoDB y nada se conecta.
SCRIPT_PRODUCCION = r"""
import asyncio, json, httpx
import main
async def revisar():
    salida = {"rutas_app": sorted(getattr(r, "path", "") for r in main.app.routes)}
    transporte = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transporte, base_url="http://prueba") as c:
        for ruta in %s:
            for metodo in ("GET", "HEAD", "POST"):
                r = await c.request(metodo, ruta)
                salida[metodo + " " + ruta] = [r.status_code, r.headers.get("x-content-type-options"),
                                               r.headers.get("x-frame-options")]
        r = await c.get("/docs/")
        salida["GET /docs/"] = [r.status_code]
        r = await c.get("/openapi.json?format=json")
        salida["GET /openapi.json?"] = [r.status_code]
        # La API de la tienda sigue ahí (respuestas que no necesitan la base)
        salida["api"] = [(await c.get("/pedidos/")).status_code, (await c.post("/auth/login")).status_code]
    print("RESULTADO" + json.dumps(salida))
asyncio.run(revisar())
"""


def probar_documentacion_produccion():
    entorno = {k: v for k, v in os.environ.items() if k not in ("RENDER",)}
    entorno.update({"ENTORNO": "produccion", "MONGODB_DB": f"{BASE}_prod",
                    "MONGODB_URL": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=200",
                    "PYTHONPATH": str(RAIZ)})
    r = subprocess.run([sys.executable, "-c", SCRIPT_PRODUCCION % json.dumps(RUTAS_DOCUMENTACION)], cwd=RAIZ,
                       env=entorno, capture_output=True, text=True, encoding="utf-8", timeout=120)
    linea = next((l for l in r.stdout.splitlines() if l.startswith("RESULTADO")), None)
    comprobar("producción: la aplicación arranca para revisar la documentación", linea is not None, r.stderr[-400:])
    if linea is None:
        return
    salida = json.loads(linea[len("RESULTADO"):])
    comprobar("producción: /docs, /redoc, /openapi.json y oauth2-redirect no están registradas",
              not set(RUTAS_DOCUMENTACION) & set(salida["rutas_app"]), salida["rutas_app"])
    for ruta in RUTAS_DOCUMENTACION:
        for metodo in ("GET", "HEAD", "POST"):
            codigo = salida[f"{metodo} {ruta}"][0]
            comprobar(f"producción: {metodo} {ruta} → 404", codigo == 404, codigo)
    comprobar("producción: tampoco con barra final ni parámetros",
              salida["GET /docs/"][0] == 404 and salida["GET /openapi.json?"][0] == 404, salida)
    comprobar("producción: la respuesta 404 lleva las cabeceras de la tienda",
              salida["GET /docs"][1:] == ["nosniff", "DENY"], salida["GET /docs"])
    comprobar("producción: la API sigue funcionando (GET /pedidos/ 401, login sin datos 422)",
              salida["api"] == [401, 422], salida["api"])


def directivas(csp):
    return {p.split()[0]: p.split()[1:] for p in (x.strip() for x in csp.split(";")) if p}


async def probar_cabeceras_tienda():
    from main import CABECERAS_PANEL, CSP_TIENDA, CSP_VISTA_PREVIA
    # --- B1 en desarrollo: la documentación sigue disponible -----------------------------
    comprobar("desarrollo: el entorno de las pruebas no es producción", not config.EN_PRODUCCION)
    async with cliente("203.0.113.50") as c:
        r = await c.get("/openapi.json")
        comprobar("desarrollo: /openapi.json responde y describe la API",
                  r.status_code == 200 and "/checkout/pedidos" in r.json()["paths"], r.status_code)
        for ruta in ("/docs", "/redoc"):
            r = await c.get(ruta)
            comprobar(f"desarrollo: {ruta} sigue disponible", r.status_code == 200 and "text/html" in r.headers["content-type"])
            comprobar(f"desarrollo: {ruta} no recibe la CSP de la tienda (carga su código de un CDN)",
                      "content-security-policy" not in r.headers and r.headers.get("x-content-type-options") == "nosniff")

        # --- B4: cabeceras en toda la tienda pública ------------------------------------------
        esperadas = {"x-frame-options": "DENY", "x-content-type-options": "nosniff",
                     "referrer-policy": "strict-origin-when-cross-origin", "content-security-policy": CSP_TIENDA}
        paginas = ["/", "/productos-tienda", "/carrito", "/checkout", "/contacto", "/nosotros"]
        otras = [("GET", "/productos/"), ("GET", "/static/js/app.js"), ("GET", "/static/css/base.css"),
                 ("GET", "/no-existe"), ("POST", "/checkout/pedidos"), ("GET", "/pedidos/"),
                 ("GET", "/static/admin/panel.css")]
        for ruta in paginas:
            r = await c.get(ruta)
            faltan = {k: r.headers.get(k) for k, v in esperadas.items() if r.headers.get(k) != v}
            comprobar(f"{ruta}: anti-clickjacking, nosniff, Referrer-Policy y CSP de la tienda",
                      r.status_code == 200 and not faltan, (r.status_code, faltan))
            comprobar(f"{ruta}: Permissions-Policy cierra cámara, micrófono, ubicación y pagos",
                      all(f"{x}=()" in r.headers.get("permissions-policy", "")
                          for x in ("camera", "microphone", "geolocation", "payment")))
            html = r.text
            # Lo que la CSP permitiría: scripts propios o con su hash; nada de manejadores en línea
            en_linea = [s for s in re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>(.*?)</script>", html, flags=re.S)
                        if "application/json" not in s[0]]
            hashes = {"'sha256-" + base64.b64encode(hashlib.sha256(s[1].encode()).digest()).decode() + "'"
                      for s in en_linea}
            permitidos = set(directivas(CSP_TIENDA)["script-src"])
            comprobar(f"{ruta}: cada script en línea tiene su hash en la CSP", hashes <= permitidos, hashes - permitidos)
            externos = [s for s in re.findall(r"<script[^>]*\bsrc=\"([^\"]+)\"", html) if not s.startswith("/")]
            comprobar(f"{ruta}: sin scripts de otros sitios ni manejadores en línea",
                      not externos and not re.search(r"\son[a-z]+=", html), externos)
            hojas = re.findall(r"<link[^>]*rel=\"stylesheet\"[^>]*href=\"([^\"]+)\"", html)
            comprobar(f"{ruta}: sus hojas de estilo están permitidas",
                      all(h.startswith("/") or h.startswith("https://fonts.googleapis.com/") for h in hojas), hojas)
        for metodo, ruta in otras:
            r = await c.request(metodo, ruta, json={} if metodo == "POST" else None)
            faltan = {k: r.headers.get(k) for k in ("x-frame-options", "x-content-type-options")
                      if r.headers.get(k) != esperadas[k]}
            comprobar(f"{metodo} {ruta} ({r.status_code}): también lleva nosniff y anti-clickjacking", not faltan, faltan)
        r = await c.get("/static/admin/panel.css")
        comprobar("los archivos del panel siguen revalidándose (no-cache)", r.headers.get("cache-control") == "no-cache")

        d = directivas(CSP_TIENDA)
        comprobar("CSP de la tienda: frame-ancestors 'none', object-src 'none', base-uri 'none'",
                  d["frame-ancestors"] == ["'none'"] and d["object-src"] == ["'none'"] and d["base-uri"] == ["'none'"])
        comprobar("CSP de la tienda: scripts sin 'unsafe-inline' ni 'unsafe-eval'",
                  not {"'unsafe-inline'", "'unsafe-eval'", "*"} & set(d["script-src"]))
        comprobar("CSP de la tienda: fetch y formularios solo al propio sitio",
                  d["connect-src"] == ["'self'"] and d["form-action"] == ["'self'"])

        # --- El panel y la vista previa conservan sus políticas -----------------------------
        for ruta in ("/admin", "/admin/ingresar", "/admin/api/cuenta"):
            r = await c.get(ruta)
            comprobar(f"{ruta}: conserva la CSP estricta del panel (no la de la tienda)",
                      r.headers.get("content-security-policy") == CABECERAS_PANEL["Content-Security-Policy"]
                      and r.headers.get("cache-control") == "no-store", r.headers.get("content-security-policy"))
        r = await c.get("/admin/portada/vista-previa")
        comprobar("la vista previa de la portada conserva su CSP (igual a la de la tienda)",
                  r.headers.get("content-security-policy") == CSP_VISTA_PREVIA == CSP_TIENDA
                  and r.headers.get("x-frame-options") == "DENY")


async def probar_asincronas():
    # Un solo bucle de eventos: el cliente de MongoDB queda atado al primero que lo usa
    await probar_pedidos()
    await probar_cabeceras_tienda()


async def limpiar():
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    await otro.drop_database(BASE)
    quedan = await otro.list_database_names()
    await otro.close()
    return BASE not in quedan, "mi_tienda" in quedan


try:
    probar_seleccion_de_base()
    probar_herramientas()
    probar_documentacion_produccion()
    asyncio.run(probar_asincronas())
finally:
    # Siempre se borra la base descartable, aunque una prueba falle
    borrada, real = asyncio.run(limpiar())
print(f"\nBase de prueba {BASE} eliminada: {borrada} | base real intacta: {real}")
fallas = [n for n, ok in resultados if not ok]
print(f"{len(resultados) - len(fallas)}/{len(resultados)} pruebas OK")
sys.exit(1 if fallas else 0)

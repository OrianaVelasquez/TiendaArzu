"""Pruebas de la etapa D1: productos (seguridad, biblioteca de imágenes y panel).

Usan una base DESCARTABLE (nunca "mi_tienda") y una carpeta temporal como
almacenamiento local de fotos; las dos se borran al terminar. Toman una
"huella" de la base real y de static/fotos/ antes y después, para comprobar
que no cambiaron. Las fotos de prueba se generan acá mismo.

    .venv/Scripts/python.exe pruebas/probar_panel_productos.py
"""

import asyncio
import hashlib
import io
import os
import re
import shutil
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
CARPETA = Path(tempfile.mkdtemp(prefix="arzu_productos_"))
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
# Límite de pedidos por IP muy alto: las pruebas crean muchos pedidos desde la misma IP
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
os.environ["MEDIA_LOCAL_DIR"] = str(CARPETA)
os.environ["ALMACENAMIENTO"] = "local"
os.environ["ENTORNO"] = "desarrollo"
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import httpx  # noqa: E402
import jwt  # noqa: E402
from bson import ObjectId, json_util  # noqa: E402
from PIL import Image  # noqa: E402
from pydantic import ValidationError  # noqa: E402

import config  # noqa: E402
from database import db  # noqa: E402
from main import app  # noqa: E402
from models.producto import CambioStock, ProductoCambios, ProductoNuevo  # noqa: E402
from security import ALGORITHM, SECRET_KEY, crear_token, hashear  # noqa: E402
from servicios import acceso, almacenamiento, medios, productos  # noqa: E402
from servicios import pedidos as servicio_pedidos  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"
assert isinstance(almacenamiento.actual(), almacenamiento.Local)

ORIGEN = "https://prueba"
CLAVE_DUENA = "Collares de Perlas 2026"
CLAVE_EDITOR = "Pulseras Tejidas 2026"
resultados = []


def comprobar(nombre, condicion, detalle=""):
    resultados.append((nombre, bool(condicion)))
    print(("OK   " if condicion else "FALLA"), nombre, detalle if not condicion else "")


def cliente(ip="127.0.0.1", origen=ORIGEN):
    transporte = httpx.ASGITransport(app=app, client=(ip, 5000))
    return httpx.AsyncClient(transport=transporte, base_url=ORIGEN, headers={"Origin": origen} if origen else {})


async def ingresar(c, usuario, password):
    r = await c.post("/admin/api/ingresar", json={"usuario": usuario, "password": password})
    assert r.status_code == 200, r.text
    pagina = await c.get("/admin")
    return re.search(r'<meta name="csrf" content="([^"]+)"', pagina.text).group(1)


def foto(color, ancho=1600, alto=1200):
    imagen = Image.new("RGB", (ancho, alto), color)
    salida = io.BytesIO()
    imagen.save(salida, format="JPEG", quality=85)
    return salida.getvalue()


def huella_carpeta(carpeta: Path) -> str:
    total = hashlib.sha256()
    for ruta in sorted(carpeta.rglob("*")):
        if ruta.is_file():
            total.update(str(ruta.relative_to(carpeta)).encode())
            total.update(ruta.read_bytes())
    return total.hexdigest()


async def huella_real():
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    real = otro["mi_tienda"]
    resumen = {}
    for nombre in sorted(await real.list_collection_names()):
        documentos = await real[nombre].find({}).sort("_id", 1).to_list()
        resumen[nombre] = hashlib.sha256(json_util.dumps(documentos, sort_keys=True).encode()).hexdigest()
    await otro.close()
    return resumen


def invalido(modelo, datos) -> str | None:
    """None si el modelo acepta los datos; si no, el primer mensaje de error."""
    try:
        modelo(**datos)
        return None
    except ValidationError as error:
        return error.errors()[0]["msg"]


BASICO = {"nombre": "Aros Prueba", "categoria": "aros", "precio": 1000}


def compra(*items, nombre="Clienta Prueba"):
    return {"nombre": nombre, "telefono": "351 234 5678", "email": "clienta@ejemplo.com", "dni": "30.123.456",
            "entrega": {"metodo": "retiro", "direccion": {"codigo_postal": "5000", "provincia": "Córdoba",
                                                          "localidad": "Córdoba", "calle": "x", "numero": "1"}},
            "items": [{"producto_id": p, "cantidad": c} for p, c in items]}


async def main():
    huella_antes = await huella_real()
    fotos_antes = huella_carpeta(RAIZ / "static" / "fotos")
    await acceso.asegurar_indices()
    await medios.asegurar_indices()
    await productos.asegurar_indices()
    await servicio_pedidos.asegurar_indices()
    id_duena = (await db.usuarios.insert_one({"username": "duena_prueba", "password": hashear(CLAVE_DUENA),
                                              "rol": "duena", "tienda_id": config.TIENDA_ID})).inserted_id
    id_editor = (await db.usuarios.insert_one({"username": "editor_prueba", "password": hashear(CLAVE_EDITOR),
                                               "rol": "editor", "tienda_id": config.TIENDA_ID})).inserted_id
    await db.usuarios.insert_many([
        {"username": "inactiva_prueba", "password": hashear(CLAVE_DUENA), "rol": "duena",
         "tienda_id": config.TIENDA_ID, "activo": False},
        {"username": "otra_tienda_prueba", "password": hashear(CLAVE_DUENA), "rol": "duena", "tienda_id": "otra"},
        {"username": "cambio_prueba", "password": hashear(CLAVE_DUENA), "rol": "duena", "tienda_id": config.TIENDA_ID},
    ])
    token_cambio = crear_token("cambio_prueba")
    await db.usuarios.update_one({"username": "cambio_prueba"}, {"$set": {
        "password_cambiada": datetime.now(timezone.utc) + timedelta(seconds=2)}})
    ahora = datetime.now(timezone.utc)
    sin_iat = jwt.encode({"sub": "duena_prueba", "exp": ahora + timedelta(minutes=5)}, SECRET_KEY, algorithm=ALGORITHM)
    vencido = jwt.encode({"sub": "duena_prueba", "iat": 1, "exp": ahora - timedelta(minutes=1)}, SECRET_KEY,
                         algorithm=ALGORITHM)
    falso = jwt.encode({"sub": "duena_prueba", "iat": int(ahora.timestamp()), "exp": ahora + timedelta(minutes=5)},
                       "otra-clave-cualquiera-de-32-bytes!", algorithm=ALGORITHM)
    DUENA = {"Authorization": f"Bearer {crear_token('duena_prueba')}", "User-Agent": "prueba-api"}
    EDITOR = {"Authorization": f"Bearer {crear_token('editor_prueba')}", "User-Agent": "prueba-api"}

    # Fotos de la biblioteca para las pruebas
    m1, _ = await medios.subir(foto((200, 30, 30)), "Aros rojos", usuario="duena_prueba")
    m2, _ = await medios.subir(foto((30, 200, 30)), "Aros verdes", usuario="duena_prueba")
    m3, _ = await medios.subir(foto((30, 30, 200)), "Collar azul", usuario="duena_prueba")
    m_papelera, _ = await medios.subir(foto((90, 90, 90)), "En la papelera", usuario="duena_prueba")
    await medios.a_papelera(m_papelera["_id"], usuario="duena_prueba")
    i1, i2, i3, ipap = (str(m["_id"]) for m in (m1, m2, m3, m_papelera))

    # Productos anteriores al panel: sin estado, sin tienda_id, con fotos de /static/fotos
    viejo = (await db.productos.insert_one({
        "nombre": "Collar Viejo", "categoria": "collar", "tipo": "string", "precio": 4000.0,
        "colores": ["#d4af37"], "fotos": ["/static/fotos/aros-tejidos-celestes-1280.webp", "/static/fotos/otra-640.webp",
                                         "javascript:alert(1)"], "stock": 5})).inserted_id

    # ================================================== 1. Validación (modelos)
    comprobar("modelo: un producto mínimo es válido", invalido(ProductoNuevo, BASICO) is None)
    for nombre, cambios in [
        ("un color con CSS inyectado", {"colores": ["red; background:url(//malo.com/x)"]}),
        ("un color con nombre (no código)", {"colores": ["red"]}),
        ("precio infinito", {"precio": float("inf")}),
        ("precio NaN", {"precio": float("nan")}),
        ("precio negativo", {"precio": -5}),
        ("precio cero", {"precio": 0}),
        ("precio absurdo", {"precio": 10_000_001}),
        ("stock negativo", {"stock": -1}),
        ("stock con decimales", {"stock": 1.5}),
        ("nombre vacío", {"nombre": "   "}),
        ("nombre de 81 caracteres", {"nombre": "a" * 81}),
        ("categoría inventada", {"categoria": "relojes"}),
        ("un campo que no existe", {"oculto": True}),
        ("`fotos` (es de solo lectura)", {"fotos": ["https://malo.com/x.jpg"]}),
        ("una foto que no es un id", {"imagenes": ["../../etc/passwd"]}),
        ("más de 8 fotos", {"imagenes": [str(ObjectId()) for _ in range(9)]}),
        ("más de 12 colores", {"colores": [f"#{i:06x}" for i in range(13)]}),
        ("descripción de 1001 caracteres", {"descripcion": "x" * 1001}),
        ("estado archivado al crear", {"estado": "archivado"}),
    ]:
        comprobar(f"modelo: rechaza {nombre}", invalido(ProductoNuevo, {**BASICO, **cambios}) is not None)
    datos = ProductoNuevo(**{**BASICO, "nombre": "  Aros \x00 Sol\t ", "categoria": "Collar", "tipo": "  ",
                             "precio": 1234.567, "descripcion": "Línea 1\r\n\r\n\r\n\r\nLínea\x07 2  "})
    comprobar("modelo: limpia el nombre y normaliza la categoría",
              datos.nombre == "Aros Sol" and datos.categoria == "collares" and datos.tipo is None
              and datos.precio == 1234.57, datos.model_dump())
    # D2: un producto nuevo no usa colores compartidos (van en «variantes», con su stock)
    comprobar("modelo: un producto nuevo con colores compartidos se rechaza",
              invalido(ProductoNuevo, {**BASICO, "colores": ["#d4af37"]}) is not None)
    cambios = ProductoCambios(**{**BASICO, "version": 1, "colores": ["#D4AF37", "#d4af37", "#FFF"]})
    comprobar("modelo: al editar un producto anterior, normaliza sus colores",
              cambios.colores == ["#d4af37", "#fff"], cambios.model_dump())
    comprobar("modelo: la descripción conserva saltos de línea, sin caracteres de control",
              datos.descripcion == "Línea 1\n\nLínea 2", repr(datos.descripcion))
    comprobar("modelo: editar no acepta stock", invalido(ProductoCambios, {**BASICO, "stock": 9}) is not None)
    comprobar("modelo: editar no acepta estado", invalido(ProductoCambios, {**BASICO, "estado": "publicado"}) is not None)
    comprobar("modelo: cambio de stock exige el anterior", invalido(CambioStock, {"nuevo": 3}) is not None)

    async with cliente(origen=None) as tienda:
        # ================================================== 2. API con token: autenticación
        async def escrituras(cabeceras):
            pid = str(viejo)
            return [
                await tienda.post("/productos/", json=BASICO, headers=cabeceras),
                await tienda.put(f"/productos/{pid}", json=BASICO, headers=cabeceras),
                await tienda.patch(f"/productos/{pid}/stock", json={"anterior": 5, "nuevo": 1}, headers=cabeceras),
                await tienda.delete(f"/productos/{pid}", headers=cabeceras),
            ]

        antes = await db.productos.find_one({"_id": viejo})
        cuenta_antes = await db.productos.count_documents({})
        for nombre, token in [
            ("sin token", None), ("con un token firmado con otra clave", falso), ("con un token vencido", vencido),
            ("con un token sin fecha de emisión", sin_iat), ("de una cuenta que no existe", crear_token("fantasma")),
            ("de una cuenta desactivada", crear_token("inactiva_prueba")),
            ("de una cuenta de otra tienda", crear_token("otra_tienda_prueba")),
            ("emitido antes del último cambio de contraseña", token_cambio),
        ]:
            respuestas = await escrituras({"Authorization": f"Bearer {token}"} if token else {})
            comprobar(f"API: crear, editar, stock y archivar {nombre} → 401",
                      all(r.status_code == 401 for r in respuestas), [r.status_code for r in respuestas])
        comprobar("…ninguno de esos intentos cambió nada",
                  await db.productos.find_one({"_id": viejo}) == antes
                  and await db.productos.count_documents({}) == cuenta_antes)
        comprobar("API: con un token válido pero datos inválidos → 422 (después de autenticar)",
                  (await tienda.post("/productos/", json={**BASICO, "colores": ["red"]}, headers=DUENA)).status_code == 422)
        comprobar("API: sin token y con datos inválidos → 401 (no revela validaciones)",
                  (await tienda.post("/productos/", json={"nombre": ""})).status_code == 401)

        # ================================================== 3. API: crear
        r = await tienda.post("/productos/", headers=DUENA, json={
            **BASICO, "nombre": "Aros API", "stock": 4, "imagenes": [i1, i2],
            "descripcion": "Tejidos a mano."})
        comprobar("API: la dueña crea un producto → 201 con su id", r.status_code == 201 and "id" in r.json(), r.text)
        id_api = r.json()["id"]
        # Como un producto anterior a D2: colores compartidos (no se pueden crear así)
        await db.productos.update_one({"_id": ObjectId(id_api)}, {"$set": {"colores": ["#c0c0c0"]}})
        doc = await db.productos.find_one({"_id": ObjectId(id_api)})
        comprobar("…se guarda publicado, con tienda, versión 1 y las fotos como referencias de la biblioteca",
                  doc["estado"] == "publicado" and doc["tienda_id"] == config.TIENDA_ID and doc["version"] == 1
                  and doc["imagenes"] == [{"medio_id": m1["_id"]}, {"medio_id": m2["_id"]}] and doc["fotos"] == [])
        evento = await db.auditoria.find_one({"accion": "producto_creado", "detalle.producto": id_api})
        comprobar("…y queda en Actividad con origen API, cuenta, id interno, IP y navegador",
                  evento and evento["origen"] == "api" and evento["usuario"] == "duena_prueba"
                  and evento["usuario_id"] == id_duena and evento["ip"] == "127.0.0.1"
                  and evento["agente"] == "prueba-api" and evento["detalle"]["nombre"] == "Aros API")
        r = await tienda.post("/productos/", headers=DUENA, json={**BASICO, "fotos": ["/static/fotos/x.webp"]})
        comprobar("API: mandar `fotos` → 422 con un mensaje que explica usar `imagenes`",
                  r.status_code == 422 and "imagenes" in r.text, r.text[:200])
        r = await tienda.post("/productos/", headers=DUENA, json={**BASICO, "imagenes": [ipap]})
        comprobar("API: una foto que está en la papelera → 422", r.status_code == 422
                  and r.json()["detail"]["codigo"] == "foto_en_papelera", r.text[:200])
        r = await tienda.post("/productos/", headers=DUENA, json={**BASICO, "imagenes": [str(ObjectId())]})
        comprobar("API: una foto que no existe → 422", r.status_code == 422
                  and r.json()["detail"]["codigo"] == "foto_no_disponible")
        otra = (await db.medios.insert_one({**{k: v for k, v in m3.items() if k != "_id"}, "tienda_id": "otra",
                                            "sha256": "x" * 64})).inserted_id
        r = await tienda.post("/productos/", headers=DUENA, json={**BASICO, "imagenes": [str(otra)]})
        comprobar("API: una foto de otra tienda → 422", r.status_code == 422)
        r = await tienda.post("/productos/", headers=EDITOR, json={**BASICO, "nombre": "Del Editor", "estado": "borrador"})
        comprobar("API: el editor también puede crear (permiso productos)", r.status_code == 201)
        id_borrador = r.json()["id"]

        # ================================================== 4. Lo que ve la tienda
        r = await tienda.get(f"/productos/{id_api}")
        publico = r.json()
        comprobar("tienda: GET /productos/{id} devuelve solo los campos públicos",
                  set(publico) == {"_id", "nombre", "categoria", "tipo", "precio", "colores", "variantes", "fotos", "stock", "descripcion"},
                  sorted(publico))
        comprobar("…con las fotos de la biblioteca en la versión de 1280 px, en orden",
                  len(publico["fotos"]) == 2 and all(f.startswith("/media/") and f.endswith("-1280.webp") for f in publico["fotos"])
                  and str(m1["_id"]) in publico["fotos"][0], publico["fotos"])
        comprobar("…y esas fotos se sirven", all([(await tienda.get(f)).status_code == 200 for f in publico["fotos"]]))
        lista = (await tienda.get("/productos/")).json()
        ids = {p["_id"] for p in lista}
        comprobar("tienda: el listado incluye los publicados y los anteriores al panel (sin estado)",
                  id_api in ids and str(viejo) in ids)
        comprobar("tienda: el listado NO incluye borradores", id_borrador not in ids)
        comprobar("tienda: un borrador no se ve por id (404)", (await tienda.get(f"/productos/{id_borrador}")).status_code == 404)
        comprobar("tienda: id inválido → 422", (await tienda.get("/productos/no-es-un-id")).status_code == 422)
        vp = next(p for p in lista if p["_id"] == str(viejo))
        comprobar("tienda: las fotos de /static/fotos de un producto viejo se siguen mostrando (sin las inseguras)",
                  vp["fotos"] == ["/static/fotos/aros-tejidos-celestes-1280.webp", "/static/fotos/otra-640.webp"], vp["fotos"])
        comprobar("tienda: ?categoria=collares encuentra el producto viejo guardado como «collar»",
                  str(viejo) in {p["_id"] for p in (await tienda.get("/productos/?categoria=collares")).json()})
        comprobar("tienda: ?categoria=collar (como antes) también", str(viejo) in {
            p["_id"] for p in (await tienda.get("/productos/?categoria=collar")).json()})
        pagina = (await tienda.get("/productos-tienda")).text
        comprobar("tienda: la página del catálogo muestra el publicado y no el borrador",
                  "Aros API" in pagina and "Del Editor" not in pagina)
        comprobar("tienda: la portada no muestra el borrador", "Del Editor" not in (await tienda.get("/")).text)
        r = await tienda.post("/checkout/resumen", json={"items": [{"producto_id": id_borrador, "cantidad": 1}],
                                                         "metodo": "retiro"})
        linea = r.json()["items"][0]
        comprobar("checkout: un borrador figura como «ya no está» y no se suma",
                  not linea["disponible"] and linea["motivo"] == "no_existe" and r.json()["subtotal"] == 0)
        r = await tienda.post("/checkout/resumen", json={"items": [{"producto_id": id_api, "cantidad": 1}], "metodo": "retiro"})
        comprobar("checkout: un publicado muestra su foto principal de la biblioteca",
                  r.json()["items"][0]["foto"] == publico["fotos"][0])
        await db.productos.update_one({"_id": ObjectId(id_borrador)}, {"$set": {"stock": 3}})
        r = await tienda.post("/checkout/pedidos", json=compra((id_borrador, 1)))
        comprobar("pedidos: no se puede comprar un borrador (409) y no se descuenta stock",
                  r.status_code == 409 and (await db.productos.find_one({"_id": ObjectId(id_borrador)}))["stock"] == 3,
                  (r.status_code, r.text[:150]))
        r = await tienda.post("/checkout/pedidos", json=compra((str(viejo), 1)))
        comprobar("pedidos: un producto viejo (sin estado) se sigue pudiendo comprar",
                  r.status_code == 201 and (await db.productos.find_one({"_id": viejo}))["stock"] == 4, r.text[:150])

        # ================================================== 5. API: editar sin pisar el stock
        r = await tienda.post("/checkout/pedidos", json=compra((id_api, 1), nombre="Compra Mientras Edita"))
        comprobar("pedidos: una venta del producto de la API (stock 4 → 3)", r.status_code == 201
                  and (await db.productos.find_one({"_id": ObjectId(id_api)}))["stock"] == 3)
        numero_pendiente = r.json()["numero"]
        r = await tienda.put(f"/productos/{id_api}", headers=DUENA, json={
            **BASICO, "nombre": "Aros API", "precio": 1500, "colores": ["#c0c0c0"], "imagenes": [i2, i1],
            "descripcion": "Tejidos a mano."})
        doc = await db.productos.find_one({"_id": ObjectId(id_api)})
        comprobar("API: PUT cambia precio y orden de fotos → 200", r.status_code == 200
                  and doc["precio"] == 1500 and doc["imagenes"][0]["medio_id"] == m2["_id"] and doc["version"] == 2, r.text)
        comprobar("…y NO toca el stock: la venta de recién se conserva", doc["stock"] == 3, doc["stock"])
        evento = await db.auditoria.find_one({"accion": "producto_editado", "detalle.producto": id_api})
        comprobar("…queda en Actividad el precio anterior y el nuevo, con origen API",
                  evento and evento["origen"] == "api" and evento["detalle"]["precio_antes"] == 1000
                  and evento["detalle"]["precio_despues"] == 1500 and "fotos" in evento["detalle"]["cambios"], evento and evento["detalle"])
        r = await tienda.put(f"/productos/{id_api}", headers=DUENA, json={**BASICO, "stock": 99})
        comprobar("API: PUT con stock → 422 (el stock tiene su propia operación)",
                  r.status_code == 422 and "stock" in r.text and (await db.productos.find_one({"_id": ObjectId(id_api)}))["stock"] == 3)
        r = await tienda.put(f"/productos/{id_api}", headers=DUENA, json={**BASICO, "fotos": []})
        comprobar("API: PUT con fotos → 422", r.status_code == 422)
        r = await tienda.put(f"/productos/{id_api}", headers=DUENA, json={
            **BASICO, "nombre": "Aros API", "precio": 1500, "colores": ["#c0c0c0"], "imagenes": [i2, i1],
            "descripcion": "Tejidos a mano.", "version": 1})
        comprobar("API: PUT con una versión vieja → 409 (no pisa el trabajo de otra persona)",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "producto_cambio")
        eventos_antes = await db.auditoria.count_documents({"accion": "producto_editado"})
        r = await tienda.put(f"/productos/{id_api}", headers=DUENA, json={
            **BASICO, "nombre": "Aros API", "precio": 1500, "colores": ["#c0c0c0"], "imagenes": [i2, i1],
            "descripcion": "Tejidos a mano."})
        comprobar("API: PUT sin cambios → «Sin cambios», sin nueva versión ni registro",
                  r.json().get("mensaje") == "Sin cambios" and r.json()["version"] == 2
                  and await db.auditoria.count_documents({"accion": "producto_editado"}) == eventos_antes)
        r = await tienda.put(f"/productos/{viejo}", headers=DUENA, json={
            "nombre": "Collar Viejo", "categoria": "collares", "tipo": "string", "precio": 4000, "colores": ["#d4af37"]})
        doc = await db.productos.find_one({"_id": viejo})
        comprobar("API: editar un producto viejo no toca sus fotos anteriores ni su stock",
                  r.status_code == 200 and len(doc["fotos"]) == 3 and doc["stock"] == 4 and doc["categoria"] == "collares")
        comprobar("API: PUT a un producto que no existe → 404",
                  (await tienda.put(f"/productos/{ObjectId()}", headers=DUENA, json=BASICO)).status_code == 404)

        # ================================================== 6. API: stock con control
        r = await tienda.patch(f"/productos/{id_api}/stock", headers=DUENA, json={"anterior": 3, "nuevo": 10})
        comprobar("API: cambiar el stock con el valor visto → 200", r.status_code == 200 and r.json()["stock"] == 10)
        r = await tienda.patch(f"/productos/{id_api}/stock", headers=DUENA, json={"anterior": 3, "nuevo": 7})
        comprobar("API: con un stock visto que ya cambió → 409 con el stock actual",
                  r.status_code == 409 and r.json()["detail"]["stock"] == 10
                  and (await db.productos.find_one({"_id": ObjectId(id_api)}))["stock"] == 10)
        evento = await db.auditoria.find_one({"accion": "producto_stock", "detalle.producto": id_api})
        comprobar("…el cambio de stock queda en Actividad (de 3 a 10, origen API)",
                  evento and evento["detalle"]["antes"] == 3 and evento["detalle"]["despues"] == 10 and evento["origen"] == "api")
        comprobar("API: stock negativo → 422", (await tienda.patch(f"/productos/{id_api}/stock", headers=DUENA,
                                                                   json={"anterior": 10, "nuevo": -1})).status_code == 422)

    # ================================================== 7. Panel
    async with cliente() as c, cliente(ip="127.0.0.2") as ce, cliente(origen=None) as anonimo:
        comprobar("panel: la lista sin sesión lleva al ingreso",
                  (await anonimo.get("/admin/productos", follow_redirects=False)).status_code == 303)
        comprobar("panel: la ficha sin sesión lleva al ingreso (sin revelar si existe)",
                  (await anonimo.get(f"/admin/productos/{ObjectId()}", follow_redirects=False)).status_code == 303)
        comprobar("panel: la API sin sesión → 401",
                  (await anonimo.post("/admin/api/productos", json=BASICO)).status_code == 401)
        comprobar("panel: el selector de fotos sin sesión → 401",
                  (await anonimo.get("/admin/api/medios")).status_code == 401)

        token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": token}
        token_e = await ingresar(ce, "editor_prueba", CLAVE_EDITOR)
        he = {"X-CSRF-Token": token_e}

        comprobar("panel: crear sin token CSRF → 403", (await c.post("/admin/api/productos", json=BASICO)).status_code == 403)
        comprobar("panel: crear con token CSRF falso → 403",
                  (await c.post("/admin/api/productos", json=BASICO, headers={"X-CSRF-Token": "x"})).status_code == 403)
        async with cliente(origen="https://otro-sitio.com") as ajeno:
            ajeno.cookies = c.cookies
            comprobar("panel: crear desde otro sitio, aun con el token → 403",
                      (await ajeno.post("/admin/api/productos", json=BASICO, headers=h)).status_code == 403)
        comprobar("panel: ningún intento sin CSRF creó productos",
                  await db.productos.count_documents({"nombre": "Aros Prueba"}) == 0)

        r = await ce.post("/admin/api/productos", headers=he, json={
            "nombre": "Pulsera <script>alert(1)</script>", "categoria": "pulseras", "precio": 2500, "stock": 2,
            "imagenes": [i3], "estado": "borrador", "descripcion": "Con cierre."})
        comprobar("panel: el editor crea un borrador → 201", r.status_code == 201, r.text[:200])
        pid = r.json()["producto"]["id"]
        version = r.json()["producto"]["version"]
        await db.productos.update_one({"_id": ObjectId(pid)}, {"$set": {"colores": ["#ffffff"]}})
        evento = await db.auditoria.find_one({"accion": "producto_creado", "detalle.producto": pid})
        comprobar("…queda en Actividad con origen panel y el id interno del editor",
                  evento and evento["origen"] == "panel" and evento["usuario_id"] == id_editor and evento["ip"] == "127.0.0.2")

        ficha = (await ce.get(f"/admin/productos/{pid}")).text
        comprobar("panel: la ficha escapa el nombre (sin <script> ejecutable)",
                  "<script>alert(1)" not in ficha and "&lt;script&gt;" in ficha)
        bloque = re.search(r'<script type="application/json" id="datos-producto">(.*?)</script>', ficha, re.S)
        comprobar("panel: los datos de la ficha van como JSON inerte y sin «</script>» posible",
                  bloque and "<" not in bloque.group(1))
        comprobar("panel: la ficha no tiene scripts en línea ejecutables",
                  not re.search(r"<script(?![^>]*(src=|type=\"application/json\"))", ficha))

        cuerpo = {"nombre": "Pulsera Nube", "categoria": "pulseras", "precio": 3100, "colores": ["#ffffff"],
                  "imagenes": [i3], "descripcion": "Con cierre.", "tipo": None}
        r = await ce.post(f"/admin/api/productos/{pid}", headers=he, json=cuerpo)
        comprobar("panel: editar sin versión → 422", r.status_code == 422)
        r = await ce.post(f"/admin/api/productos/{pid}", headers=he, json={**cuerpo, "version": version})
        comprobar("panel: el editor cambia nombre y precio → 200", r.status_code == 200 and r.json()["cambios"] >= 2, r.text[:200])
        evento = await db.auditoria.find_one({"accion": "producto_editado", "detalle.producto": pid})
        comprobar("…Actividad registra el precio anterior y el nuevo",
                  evento["detalle"]["precio_antes"] == 2500 and evento["detalle"]["precio_despues"] == 3100)
        actividad = (await c.get("/admin/actividad")).text
        comprobar("…y la página Actividad lo muestra con enlace al producto",
                  f'/admin/productos/{pid}' in actividad and "precio de $" in actividad)

        # Dos personas guardan a la vez la misma versión: gana una, la otra recibe 409
        v = (await db.productos.find_one({"_id": ObjectId(pid)}))["version"]
        r1, r2 = await asyncio.gather(
            c.post(f"/admin/api/productos/{pid}", headers=h, json={**cuerpo, "nombre": "Versión A", "version": v}),
            ce.post(f"/admin/api/productos/{pid}", headers=he, json={**cuerpo, "nombre": "Versión B", "version": v}))
        comprobar("panel: dos ediciones simultáneas → una se guarda y la otra recibe 409",
                  sorted([r1.status_code, r2.status_code]) == [200, 409], (r1.status_code, r2.status_code))

        r = await ce.post(f"/admin/api/productos/{pid}/stock", headers=he, json={"anterior": 2, "nuevo": 6})
        comprobar("panel: el editor ajusta el stock → 200", r.status_code == 200 and r.json()["producto"]["stock"] == 6)
        r = await ce.post(f"/admin/api/productos/{pid}/publicar", headers=he)
        comprobar("panel: el editor publica → aparece en la tienda", r.status_code == 200 and
                  pid in {p["_id"] for p in (await anonimo.get("/productos/")).json()})
        comprobar("…y queda registrado", await db.auditoria.count_documents({"accion": "producto_publicado", "detalle.producto": pid}) == 1)
        r = await ce.post(f"/admin/api/productos/{pid}/inventada", headers=he)
        comprobar("panel: una acción inventada → 422", r.status_code == 422)

        # ---------------------------------------------- archivar y restaurar
        antes = await db.productos.find_one({"_id": ObjectId(pid)})
        r = await ce.post(f"/admin/api/productos/{pid}/archivar", headers=he)
        despues = await db.productos.find_one({"_id": ObjectId(pid)})
        comprobar("panel: el editor archiva → deja de verse en la tienda",
                  r.status_code == 200 and despues["estado"] == "archivado"
                  and (await anonimo.get(f"/productos/{pid}")).status_code == 404)
        comprobar("…conserva todos sus datos, su stock y sus fotos",
                  all(despues[k] == antes[k] for k in ("nombre", "precio", "colores", "descripcion", "imagenes", "stock", "version")))
        r = await ce.post(f"/admin/api/productos/{pid}/publicar", headers=he)
        comprobar("panel: publicar un archivado → 409 (hay que restaurarlo)", r.status_code == 409)
        r = await ce.post(f"/admin/api/productos/{pid}/eliminar", headers=he)
        comprobar("panel: el editor NO puede borrar del todo (403)", r.status_code == 403
                  and await db.productos.count_documents({"_id": ObjectId(pid)}) == 1)
        r = await ce.post(f"/admin/api/productos/{pid}/restaurar", headers=he)
        restaurado = await db.productos.find_one({"_id": ObjectId(pid)})
        comprobar("panel: restaurar vuelve al estado que tenía (publicado) con los mismos datos y fotos",
                  r.status_code == 200 and restaurado["estado"] == "publicado"
                  and restaurado["imagenes"] == antes["imagenes"] and restaurado["stock"] == antes["stock"])
        await ce.post(f"/admin/api/productos/{id_borrador}/archivar", headers=he)
        await ce.post(f"/admin/api/productos/{id_borrador}/restaurar", headers=he)
        comprobar("panel: un borrador archivado y restaurado vuelve a borrador",
                  (await db.productos.find_one({"_id": ObjectId(id_borrador)}))["estado"] == "borrador")

        # ---------------------------------------------- borrar del todo (solo la dueña)
        r = await c.post(f"/admin/api/productos/{pid}/eliminar", headers=h)
        comprobar("panel: borrar del todo un producto no archivado → 409", r.status_code == 409
                  and r.json()["detail"]["codigo"] == "no_archivado")
        r = await anonimo.post("/checkout/pedidos", json=compra((pid, 1), nombre="Pendiente De Pago"))
        numero = r.json()["numero"]
        await c.post(f"/admin/api/productos/{pid}/archivar", headers=h)
        pagina = (await c.get(f"/admin/productos/{pid}")).text
        comprobar("panel: la ficha avisa que hay pedidos esperando el pago", "esperando el pago" in pagina)
        r = await c.post(f"/admin/api/productos/{pid}/eliminar", headers=h)
        comprobar("panel: con un pedido pendiente de pago → 409 y no se borra",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "pedidos_pendientes"
                  and await db.productos.count_documents({"_id": ObjectId(pid)}) == 1)
        usos = await medios.usos(m3)
        comprobar("biblioteca: un producto archivado sigue contando como uso de su foto",
                  any(u.url == f"/admin/productos/{pid}" and "archivado" in u.texto for u in usos), [u.texto for u in usos])
        r = await c.post(f"/admin/api/medios/{i3}/papelera", headers=h)
        comprobar("biblioteca: por eso la foto no se puede mandar a la papelera (409 en uso)",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "en_uso")
        await c.post(f"/admin/api/pedidos/{numero}/estado", headers=h, json={"estado": "cancelado", "desde": "pendiente_pago", "motivo": "prueba"})
        r = await c.post(f"/admin/api/productos/{pid}/eliminar", headers=h)
        comprobar("panel: cancelado el pedido, la dueña lo borra del todo", r.status_code == 200
                  and await db.productos.count_documents({"_id": ObjectId(pid)}) == 0)
        evento = await db.auditoria.find_one({"accion": "producto_eliminado", "detalle.producto": pid})
        from servicios import auditoria
        publicado = next((e for e in await auditoria.recientes(acciones=["producto_eliminado"], limite=5)), None)
        comprobar("…queda en Actividad con la cuenta, y sin enlace (porque ya no existe)",
                  evento and evento["usuario_id"] == id_duena and publicado and publicado["producto"] is None
                  and publicado["resumen"])
        comprobar("…los pedidos ya hechos conservan el nombre y el precio",
                  (await db.pedidos.find_one({"numero": numero}))["items"][0]["nombre"])
        comprobar("biblioteca: su foto quedó libre", await medios.usos(m3) == [])
        r = await c.post(f"/admin/api/medios/{i3}/papelera", headers=h)
        comprobar("…y ahora sí se puede mandar a la papelera", r.status_code == 200)
        await c.post(f"/admin/api/medios/{i3}/restaurar", headers=h)

        # ---------------------------------------------- «Dónde se usa» y cambios de fotos
        usos = await medios.usos(m2)
        comprobar("biblioteca: «Dónde se usa» muestra el producto que usa la foto, como foto principal",
                  any(u.seccion == "Productos" and u.texto == "Aros API (foto principal)"
                      and u.url == f"/admin/productos/{id_api}" for u in usos), [(u.texto, u.url) for u in usos])
        pagina = (await c.get(f"/admin/imagenes/{i2}")).text
        comprobar("…y la ficha de la foto enlaza al producto", f"/admin/productos/{id_api}" in pagina)
        api_doc = await db.productos.find_one({"_id": ObjectId(id_api)})
        r = await c.post(f"/admin/api/productos/{id_api}", headers=h, json={
            "nombre": "Aros API", "categoria": "aros", "precio": 1500, "colores": ["#c0c0c0"], "imagenes": [i1],
            "descripcion": "Tejidos a mano.", "version": api_doc["version"]})
        comprobar("panel: quitar una foto del producto → 200", r.status_code == 200)
        comprobar("biblioteca: la foto quitada ya no figura como usada", await medios.usos(m2) == [])
        comprobar("…y la que queda pasó a ser la principal", [u.texto for u in await medios.usos(m1)] == ["Aros API (foto principal)"])
        r = await c.post(f"/admin/api/productos/{id_api}", headers=h, json={
            "nombre": "Aros API", "categoria": "aros", "precio": 1500, "colores": ["#c0c0c0"], "imagenes": [i1, ipap],
            "descripcion": "Tejidos a mano.", "version": api_doc["version"] + 1})
        comprobar("panel: agregar una foto que está en la papelera → 422", r.status_code == 422
                  and r.json()["detail"]["codigo"] == "foto_en_papelera")

        # Reemplazar una foto de la biblioteca cambia lo que ve la tienda, sin tocar el producto
        antes_url = (await anonimo.get(f"/productos/{id_api}")).json()["fotos"][0]
        await medios.reemplazar(m1["_id"], foto((250, 120, 10)), version_vista=1, usuario="duena_prueba")
        despues_url = (await anonimo.get(f"/productos/{id_api}")).json()["fotos"][0]
        comprobar("biblioteca: al reemplazar la foto, la tienda muestra la nueva versión",
                  antes_url != despues_url and "/v2-1280.webp" in despues_url, (antes_url, despues_url))

        # Una foto en uso que igual terminó en la papelera (forzado): la tienda no la muestra
        await db.medios.update_one({"_id": m1["_id"]}, {"$set": {"estado": "papelera"}})
        comprobar("tienda: una foto que está en la papelera no se muestra",
                  (await anonimo.get(f"/productos/{id_api}")).json()["fotos"] == [])
        ficha = (await c.get(f"/admin/productos/{id_api}")).text
        comprobar("panel: la ficha del producto la marca como «en la papelera»", '"estado": "papelera"' in ficha)
        api_doc = await db.productos.find_one({"_id": ObjectId(id_api)})
        r = await c.post(f"/admin/api/productos/{id_api}", headers=h, json={
            "nombre": "Aros API, editado", "categoria": "aros", "precio": 1500, "colores": ["#c0c0c0"], "imagenes": [i1],
            "descripcion": "Tejidos a mano.", "version": api_doc["version"]})
        comprobar("panel: se puede seguir editando el producto que ya la tenía (no bloquea)", r.status_code == 200)
        await db.medios.update_one({"_id": m1["_id"]}, {"$set": {"estado": "activo"}})

        # ---------------------------------------------- carreras con la papelera de fotos
        original = productos._referencias

        async def papelera_justo_despues(ids):
            referencias = await original(ids)
            await db.medios.update_many({"_id": {"$in": [ObjectId(i) for i in ids]}}, {"$set": {"estado": "papelera"}})
            return referencias

        productos._referencias = papelera_justo_despues
        try:
            r = await c.post("/admin/api/productos", headers=h, json={**BASICO, "nombre": "Carrera", "imagenes": [i2],
                                                                      "estado": "borrador"})
            comprobar("carrera: si la foto va a la papelera mientras se crea el producto → 409 y no queda creado",
                      r.status_code == 409 and await db.productos.count_documents({"nombre": "Carrera"}) == 0, r.text[:150])
            await db.medios.update_one({"_id": m2["_id"]}, {"$set": {"estado": "activo"}})
            api_doc = await db.productos.find_one({"_id": ObjectId(id_api)})
            r = await c.post(f"/admin/api/productos/{id_api}", headers=h, json={
                "nombre": "Aros API, editado", "categoria": "aros", "precio": 1500, "colores": ["#c0c0c0"],
                "imagenes": [i1, i2], "descripcion": "Tejidos a mano.", "version": api_doc["version"]})
            comprobar("carrera: lo mismo al editar → 409 y la foto no queda asociada",
                      r.status_code == 409 and [x["medio_id"] for x in (await db.productos.find_one(
                          {"_id": ObjectId(id_api)}))["imagenes"]] == [m1["_id"]], r.text[:150])
        finally:
            productos._referencias = original
            await db.medios.update_one({"_id": m2["_id"]}, {"$set": {"estado": "activo", "en_papelera_desde": None}})

        llamadas = {"n": 0}

        async def aparece_justo_despues(medio):
            llamadas["n"] += 1
            return [] if llamadas["n"] == 1 else [medios.Uso("Productos", "Recién elegida", None)]

        medios.registrar_fuente("carrera", aparece_justo_despues)
        try:
            r = await c.post(f"/admin/api/medios/{i2}/papelera", headers=h)
            m2_hoy = await db.medios.find_one({"_id": m2["_id"]})
            comprobar("carrera: si un producto elige la foto mientras va a la papelera, vuelve a la biblioteca (409)",
                      r.status_code == 409 and m2_hoy["estado"] == "activo", (r.status_code, m2_hoy["estado"]))
        finally:
            medios.quitar_fuente("carrera")

        # ---------------------------------------------- fotos anteriores (static/fotos)
        vdoc = await db.productos.find_one({"_id": viejo})
        base_viejo = {"nombre": "Collar Viejo", "categoria": "collares", "tipo": "string", "precio": 4000,
                      "colores": ["#d4af37"], "imagenes": [], "version": vdoc["version"]}
        r = await c.post(f"/admin/api/productos/{viejo}", headers=h, json={
            **base_viejo, "fotos_anteriores": ["/static/fotos/aros-tejidos-celestes-1280.webp", "https://malo.com/x.jpg"]})
        comprobar("panel: no se pueden agregar fotos anteriores nuevas (422)", r.status_code == 422)
        r = await c.post(f"/admin/api/productos/{viejo}", headers=h, json={
            **base_viejo, "fotos_anteriores": ["/static/fotos/aros-tejidos-celestes-1280.webp"]})
        vdoc = await db.productos.find_one({"_id": viejo})
        comprobar("panel: quitar una foto anterior conserva la otra (y descarta la insegura)",
                  r.status_code == 200 and vdoc["fotos"] == ["/static/fotos/aros-tejidos-celestes-1280.webp"], vdoc["fotos"])

        # ---------------------------------------------- páginas del panel
        for ruta in ("/admin/productos", "/admin/productos?estado=borrador", "/admin/productos?estado=archivado",
                     "/admin/productos?q=aros&categoria=aros", "/admin/productos/nuevo", f"/admin/productos/{id_api}",
                     f"/admin/productos/{viejo}"):
            r = await c.get(ruta)
            comprobar(f"panel: {ruta} → 200", r.status_code == 200, r.status_code)
        comprobar("panel: el editor ve la lista y las fichas",
                  (await ce.get("/admin/productos")).status_code == 200 and (await ce.get(f"/admin/productos/{id_api}")).status_code == 200)
        comprobar("panel: la ficha del editor no ofrece «Borrar del todo»",
                  "data-eliminar" not in (await ce.get(f"/admin/productos/{id_borrador}")).text)
        comprobar("panel: un producto que no existe → 404", (await c.get(f"/admin/productos/{ObjectId()}")).status_code == 404)
        lista = (await c.get("/admin/productos")).text
        comprobar("panel: la lista muestra los productos publicados", "Aros API" in lista and "Collar Viejo" in lista)
        enlace = re.search(r'<a class="hilo__enlace" href="/admin/productos"[^>]*>(.*?)</a>', lista, re.S)
        comprobar("panel: el menú enlaza Productos y ya no lo marca como «etapa D»",
                  enlace is not None and "etapa" not in enlace.group(1), enlace and enlace.group(1))
        inicio = (await c.get("/admin")).text
        comprobar("panel: el inicio enlaza los productos del resumen de stock", "/admin/productos/" in inicio)
        r = await c.get("/admin/api/medios?q=aros")
        nombres = [m["nombre"] for m in r.json()["medios"]]
        comprobar("panel: el selector de fotos busca en la biblioteca y no ofrece las de la papelera",
                  r.status_code == 200 and "Aros rojos" in nombres and "En la papelera" not in
                  [m["nombre"] for m in (await c.get("/admin/api/medios")).json()["medios"]])

    # ================================================== 8. API: DELETE archiva
    async with cliente(origen=None) as tienda:
        r = await tienda.delete(f"/productos/{id_api}", headers=EDITOR)
        doc = await db.productos.find_one({"_id": ObjectId(id_api)})
        comprobar("API: DELETE archiva (204) y no borra: datos y fotos intactos",
                  r.status_code == 204 and doc and doc["estado"] == "archivado" and doc["imagenes"]
                  and doc["estado_previo"] == "publicado")
        comprobar("…deja de verse en la tienda", (await tienda.get(f"/productos/{id_api}")).status_code == 404)
        evento = await db.auditoria.find_one({"accion": "producto_archivado", "detalle.producto": id_api, "origen": "api"})
        comprobar("…y queda en Actividad con origen API", evento is not None and evento["usuario_id"] == id_editor)
        comprobar("API: DELETE de un producto que no existe → 404",
                  (await tienda.delete(f"/productos/{ObjectId()}", headers=DUENA)).status_code == 404)

    # ================================================== 9. La tienda y la base real
    async with cliente(origen=None) as tienda:
        for ruta in ("/", "/productos-tienda", "/carrito", "/checkout", "/contacto", "/nosotros", "/productos/"):
            comprobar(f"la tienda: {ruta} → 200", (await tienda.get(ruta)).status_code == 200)
    comprobar("static/fotos/ no cambió ni un byte", huella_carpeta(RAIZ / "static" / "fotos") == fotos_antes)
    huella_despues = await huella_real()
    comprobar("la base real (mi_tienda) no cambió ni un documento", huella_antes == huella_despues and huella_antes,
              [k for k in huella_antes if huella_antes.get(k) != huella_despues.get(k)])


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
    borrada, real = asyncio.run(limpiar())
    shutil.rmtree(CARPETA, ignore_errors=True)
print(f"\nBase de prueba {BASE} eliminada: {borrada} | carpeta temporal eliminada: {not CARPETA.exists()} | "
      f"base real intacta: {real}")
fallas = [n for n, ok in resultados if not ok]
print(f"{len(resultados) - len(fallas)}/{len(resultados)} pruebas OK")
if fallas:
    sys.exit(1)

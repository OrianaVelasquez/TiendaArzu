"""Pruebas del contenido editable: Categorías, Marca, Portada (con borrador),
Nosotros, Contacto y Testimonios.

Usan una base DESCARTABLE en el mismo cluster (nunca "mi_tienda") y una carpeta
temporal para las fotos: las dos se borran al terminar. Toman una "huella" de la
base real antes y después para comprobar que no cambió ni un documento.

    .venv/Scripts/python.exe pruebas/probar_contenido.py
"""

import asyncio
import base64
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
CARPETA = Path(tempfile.mkdtemp(prefix="arzu_contenido_"))
os.environ["MONGODB_DB"] = BASE
os.environ["CORREO_MODO"] = "prueba"   # correos en memoria: nunca sale nada
os.environ["PEDIDOS_POR_IP_15_MIN"] = os.environ["PEDIDOS_POR_IP_DIA"] = "100000"
os.environ["MEDIA_LOCAL_DIR"] = str(CARPETA)
os.environ["ALMACENAMIENTO"] = "local"
os.environ["ENTORNO"] = "desarrollo"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
RAIZ = Path(__file__).resolve().parent.parent

from pymongo import monitoring  # noqa: E402


class ContadorConsultas(monitoring.CommandListener):
    """Anota cada lectura a la base de prueba (colección): para medir la caché.
    Se registra antes de crear el cliente de la aplicación, que así la usa."""

    def __init__(self):
        self.lecturas = []

    def started(self, evento):
        if evento.database_name == BASE and evento.command_name in ("find", "aggregate", "count", "distinct"):
            self.lecturas.append(evento.command.get(evento.command_name))

    def succeeded(self, evento):
        pass

    def failed(self, evento):
        pass


CONSULTAS = ContadorConsultas()
monitoring.register(CONSULTAS)

import httpx  # noqa: E402
from bson import ObjectId, json_util  # noqa: E402
from PIL import Image  # noqa: E402

import config  # noqa: E402
import database  # noqa: E402
from database import db  # noqa: E402
from main import CABECERAS_PANEL, CSP_VISTA_PREVIA, app  # noqa: E402
from models.contenido import NosotrosDatos  # noqa: E402
from security import hashear  # noqa: E402
from servicios import acceso, contenido, medios, testimonios  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"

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


def foto(color):
    imagen = Image.new("RGB", (900, 700), color)
    for x in range(0, 900, 120):
        imagen.paste((x % 255, 40, 200), (x, 0, x + 4, 700))
    salida = io.BytesIO()
    imagen.save(salida, format="JPEG", quality=90)
    return salida.getvalue()


def defecto(seccion, **cambios):
    datos = contenido._para_editar(seccion, copy.deepcopy(contenido.DEFECTOS[seccion]))
    datos.update(cambios)
    return datos


def categorias(version, **por_clave):
    """Las seis categorías por defecto, con cambios por clave: aros={"nombre": ...}."""
    lista = defecto("categorias")["categorias"]
    for c in lista:
        c.update(por_clave.get(c["clave"], {}))
    return {"categorias": lista, "version": version}


def directivas(csp):
    """«a b; c d» → {"a": ["b"], "c": ["d"]}"""
    partes = [p.split() for p in csp.split(";") if p.strip()]
    return {p[0]: p[1:] for p in partes}


def hash_csp(script):
    return "'sha256-" + base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() + "'"


def detalle(r):
    try:
        d = r.json().get("detail")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {"lista": d}


async def huella_real():
    """SHA-256 de todos los documentos de la base real (solo lectura)."""
    from pymongo import AsyncMongoClient
    otro = AsyncMongoClient(os.environ["MONGODB_URL"])
    real = otro["mi_tienda"]
    resumen = {}
    for nombre in sorted(await real.list_collection_names()):
        documentos = await real[nombre].find({}).sort("_id", 1).to_list()
        resumen[nombre] = hashlib.sha256(json_util.dumps(documentos, sort_keys=True).encode()).hexdigest()
    await otro.close()
    return resumen


async def main():
    huella_antes = await huella_real()
    await acceso.asegurar_indices()
    await contenido.asegurar_indices()
    await testimonios.asegurar_indices()
    await medios.asegurar_indices()
    await db.usuarios.insert_one({"username": "duena_prueba", "password": hashear(CLAVE_DUENA),
                                  "rol": "duena", "tienda_id": config.TIENDA_ID})
    await db.usuarios.insert_one({"username": "editor_prueba", "password": hashear(CLAVE_EDITOR),
                                  "rol": "editor", "tienda_id": config.TIENDA_ID})
    base_producto = {"categoria": "aros", "tipo": None, "colores": [], "fotos": [], "stock": 5}
    p_activo = (await db.productos.insert_one({"nombre": "Aros Luna", "precio": 3000, **base_producto})).inserted_id
    p_otro = (await db.productos.insert_one({"nombre": "Pulsera Sol", "precio": 2500, **base_producto,
                                             "categoria": "pulseras"})).inserted_id
    p_archivado = (await db.productos.insert_one({"nombre": "Collar Viejo", "precio": 1000, **base_producto,
                                                  "estado": "archivado"})).inserted_id
    p_garg = (await db.productos.insert_one({"nombre": "Gargantilla Mar", "precio": 4000, **base_producto,
                                             "categoria": "gargantillas"})).inserted_id

    # ================================================== Sin nada guardado: igual que antes
    async with cliente(origen=None) as tienda:
        inicio = (await tienda.get("/")).text
        comprobar("sin contenido guardado: el inicio muestra el lema de siempre",
                  "Todo en exceso es malo," in inicio and "<em>menos los accesorios.</em>" in inicio)
        comprobar("…las fotos originales de la portada", "puesto-exhibidor-640.webp" in inicio
                  and "pulsera-flores-bandeja-640.webp" in inicio and "aros-tejidos-celestes-640.webp" in inicio)
        comprobar("…el menú con las 5 categorías y sin Gargantillas",
                  all(f"cat-{c}-640.webp" in inicio for c in ("aros", "pulseras", "collares", "anillos", "tobilleras"))
                  and "?categoria=gargantillas" not in inicio)
        comprobar("…las redes de siempre", "instagram.com/arzu_tuestilo" in inicio
                  and "facebook.com/Arzu.tuestilo" in inicio and "tiktok.com/@arztuestilo" in inicio)
        comprobar("…sin testimonios inventados", 'class="testimonios"' not in inicio)
        comprobar("…y sin botón de WhatsApp en el detalle (falta el número)", "data-consulta-whatsapp" not in inicio)
        datos_cat = json.loads(re.search(r'id="datos-categorias">(.*?)</script>', inicio).group(1))
        comprobar("…el catálogo recibe nombres y bajadas de las 6 categorías",
                  set(datos_cat) == {"aro", "pulsera", "collar", "anillo", "tobillera", "gargantilla"}
                  and datos_cat["aro"]["bajada"] == "Tejidos, colgantes y con perlas")
        nosotros = (await tienda.get("/nosotros")).text
        comprobar("…Nosotros con sus textos y su foto", "las 15 mascotas" in nosotros
                  and "pulsera-flores-muneca-640.webp" in nosotros)
        contacto_html = (await tienda.get("/contacto")).text
        comprobar("…Contacto con su título, envíos y pago", "Hablemos" in contacto_html
                  and "Retiro en Nueva Córdoba" in contacto_html and "Transferencia bancaria" in contacto_html)
        comprobar("la tienda no expone la vista previa", "vista-previa" not in inicio)

    async with cliente() as anonimo:
        r = await anonimo.post("/admin/api/contenido/marca", json={})
        comprobar("sin sesión: guardar contenido → 401", r.status_code == 401, r.status_code)
        r = await anonimo.get("/admin/portada/vista-previa", follow_redirects=False)
        comprobar("sin sesión: la vista previa lleva al ingreso", r.status_code in (302, 303)
                  and "/admin/ingresar" in r.headers.get("location", ""), r.status_code)
        r = await anonimo.post("/admin/api/testimonios", json={})
        comprobar("sin sesión: crear testimonio → 401", r.status_code == 401)

    # ================================================== Editor
    async with cliente() as ed:
        csrf_ed = await ingresar(ed, "editor_prueba", CLAVE_EDITOR)
        he = {"X-CSRF-Token": csrf_ed}
        panel = (await ed.get("/admin")).text
        comprobar("editor: el menú enlaza Categorías, Portada, Nosotros, Contacto y Testimonios",
                  all(f'href="/admin/{x}"' in panel for x in ("categorias", "portada", "nosotros", "contacto",
                                                               "testimonios")))
        comprobar("editor: no ve Marca en el menú", 'href="/admin/marca"' not in panel)
        comprobar("el inicio del panel ya no anuncia secciones «Lo que viene»", "Lo que viene" not in panel)
        r = await ed.get("/admin/marca")
        comprobar("editor: la página de Marca → 403", r.status_code == 403, r.status_code)
        r = await ed.post("/admin/api/contenido/marca", headers=he, json={**defecto("marca"), "version": 0})
        comprobar("editor: guardar Marca → 403", r.status_code == 403, r.status_code)
        for pagina in ("categorias", "portada", "nosotros", "contacto", "testimonios"):
            r = await ed.get(f"/admin/{pagina}")
            comprobar(f"editor: /admin/{pagina} → 200", r.status_code == 200, r.status_code)
        r = await ed.post("/admin/api/contenido/nosotros", json={**defecto("nosotros"), "version": 0})
        comprobar("sin la cabecera CSRF → 403", r.status_code == 403, r.status_code)
        r = await ed.post("/admin/api/contenido/nosotros", headers={"X-CSRF-Token": "otro"},
                          json={**defecto("nosotros"), "version": 0})
        comprobar("con un CSRF que no es el de la sesión → 403", r.status_code == 403)
        async with cliente(origen="https://otro-sitio.example") as ajeno:
            ajeno.cookies = ed.cookies
            r = await ajeno.post("/admin/api/contenido/nosotros", headers=he,
                                 json={**defecto("nosotros"), "version": 0})
            comprobar("desde otro origen → 403", r.status_code == 403, r.status_code)

        # ---------------- Nosotros (publica al guardar)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he, json=defecto(
            "nosotros", titulo="Quiénes somos", parrafos=["Primer párrafo de prueba.", "  ", "Segundo   párrafo."],
            version=0))
        comprobar("editor: guarda Nosotros", r.status_code == 200, r.text[:300])
        seccion = r.json()["seccion"]
        comprobar("…los párrafos vacíos se descartan y los espacios se ordenan",
                  seccion["datos"]["parrafos"] == ["Primer párrafo de prueba.", "Segundo párrafo."], seccion["datos"])
        comprobar("…versión 1", seccion["version"] == 1)
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/nosotros")).text
            comprobar("la tienda muestra Nosotros al instante", "Quiénes somos" in html
                      and "Primer párrafo de prueba." in html and "las 15 mascotas" not in html)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he, json=defecto("nosotros", version=0))
        comprobar("Nosotros con una versión vieja → 409", r.status_code == 409 and detalle(r)["codigo"] == "version")
        r = await ed.post("/admin/api/contenido/nosotros", headers=he, json=defecto(
            "nosotros", titulo="Quiénes somos", parrafos=["Primer párrafo de prueba.", "Segundo párrafo."], version=1))
        comprobar("guardar sin cambios no sube la versión", r.status_code == 200 and r.json()["seccion"]["version"] == 1)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he, json=defecto("nosotros", parrafos=[], version=1))
        comprobar("Nosotros sin párrafos → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he,
                          json=defecto("nosotros", parrafos=["x"] * 9, version=1))
        comprobar("Nosotros con más de 8 párrafos → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he,
                          json=defecto("nosotros", titulo="a" * 61, version=1))
        comprobar("título demasiado largo → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he,
                          json={**defecto("nosotros"), "version": 1, "extra": "no"})
        comprobar("un campo que no existe → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/nosotros", headers=he,
                          json=defecto("nosotros", foto=str(ObjectId()), version=1))
        comprobar("una foto que no está en la biblioteca → 422",
                  r.status_code == 422 and detalle(r).get("codigo") == "foto_no_disponible", r.text[:200])
        r = await ed.post("/admin/api/contenido/nosotros", headers=he,
                          json=defecto("nosotros", foto="no-es-un-id", version=1))
        comprobar("un id de foto inválido → 422", r.status_code == 422)

        # ---------------- Contacto
        envios = {"moto": "Moto en toda la ciudad", "retiro": "Retiro en Nueva Córdoba", "envio": "Envíos a todo el país"}
        r = await ed.post("/admin/api/contenido/contacto", headers=he, json=defecto(
            "contacto", titulo="Escribinos", envios=envios, version=0))
        comprobar("editor: guarda Contacto", r.status_code == 200, r.text[:300])
        r = await ed.post("/admin/api/contenido/contacto", headers=he, json=defecto(
            "contacto", envios={"moto": "a", "retiro": "b"}, version=1))
        comprobar("Contacto: no se puede quitar una línea de envío (422)", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/contacto", headers=he, json=defecto(
            "contacto", envios={**envios, "drone": "Por drone"}, version=1))
        comprobar("Contacto: no se puede agregar una línea de envío (422)", r.status_code == 422)
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/contacto")).text
            comprobar("la tienda muestra el nuevo título de Contacto", "Escribinos" in html and "Hablemos" not in html)
            for ruta in ("/", "/productos-tienda", "/carrito"):
                comprobar(f"el pie de {ruta} muestra la línea de envío editada",
                          "Moto en toda la ciudad" in (await tienda.get(ruta)).text)

        # ---------------- Categorías (editor tiene «productos»)
        r = await ed.post("/admin/api/contenido/categorias", headers=he, json=categorias(
            0, aros={"nombre": "Aritos", "bajada": "Livianos y con color"}))
        comprobar("editor: guarda Categorías", r.status_code == 200, r.text[:300])
        version_cat = r.json()["seccion"]["version"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/productos-tienda")).text
            comprobar("la tienda: el menú usa el nombre nuevo", ">Aritos<" in html, re.findall(r">Arit\w+<", html))
            datos_cat = json.loads(re.search(r'id="datos-categorias">(.*?)</script>', html).group(1))
            comprobar("…y el catálogo recibe el nombre y la bajada nuevos",
                      datos_cat["aro"] == {"nombre": "Aritos", "bajada": "Livianos y con color"})
        orden = categorias(version_cat)
        orden["categorias"].reverse()
        orden["categorias"] = [c for c in orden["categorias"]]
        for c in orden["categorias"]:
            if c["clave"] == "aros":
                c.update(nombre="Aritos", bajada="Livianos y con color")
        r = await ed.post("/admin/api/contenido/categorias", headers=he, json=orden)
        comprobar("Categorías: se puede cambiar el orden", r.status_code == 200
                  and [c["clave"] for c in r.json()["seccion"]["datos"]["categorias"]][0] == "gargantillas")
        version_cat = r.json()["seccion"]["version"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            posiciones = [html.find(f"cat-{c}-640.webp") for c in ("tobilleras", "anillos", "aros")]
            comprobar("…y el menú de la tienda respeta el orden", posiciones == sorted(posiciones) and -1 not in posiciones)
        sin_una = categorias(version_cat)
        sin_una["categorias"] = sin_una["categorias"][:5]
        r = await ed.post("/admin/api/contenido/categorias", headers=he, json=sin_una)
        comprobar("Categorías: faltando una → 422 (no se borran)", r.status_code == 422)
        repetida = categorias(version_cat)
        repetida["categorias"][5] = dict(repetida["categorias"][0])
        r = await ed.post("/admin/api/contenido/categorias", headers=he, json=repetida)
        comprobar("Categorías: una repetida → 422", r.status_code == 422)
        nueva = categorias(version_cat)
        nueva["categorias"].append({"clave": "relojes", "nombre": "Relojes", "bajada": "", "foto": None,
                                    "visible": True})
        r = await ed.post("/admin/api/contenido/categorias", headers=he, json=nueva)
        comprobar("Categorías: no se pueden crear nuevas (422)", r.status_code == 422)
        ninguna = categorias(version_cat, **{k: {"visible": False} for k in config_categorias()})
        r = await ed.post("/admin/api/contenido/categorias", headers=he, json=ninguna)
        comprobar("Categorías: todas ocultas → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/categorias", headers=he,
                          json=categorias(version_cat, gargantillas={"visible": True}))
        comprobar("Categorías: mostrar Gargantillas sin foto → 422 falta_foto",
                  r.status_code == 422 and detalle(r).get("codigo") == "falta_foto", r.text[:200])
        r = await ed.post("/admin/api/contenido/categorias", headers=he,
                          json=categorias(version_cat, aros={"nombre": "Aritos", "bajada": "Livianos y con color",
                                                              "visible": False}))
        comprobar("Categorías: ocultar Aros", r.status_code == 200, r.text[:200])
        version_cat = r.json()["seccion"]["version"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            comprobar("…sale del menú", "?categoria=aros" not in html and "cat-aros-640.webp" not in html)
            r = await tienda.get("/productos/")
            nombres = [p["nombre"] for p in r.json()] if r.status_code == 200 else []
            comprobar("…pero sus productos siguen en el catálogo", "Aros Luna" in nombres, r.status_code)

        # ---------------- Portada (borrador)
        r = await ed.post("/admin/api/contenido/portada", headers=he, json=defecto(
            "portada", bajada="Una bajada de borrador.", destacados=[str(p_activo), str(p_otro)], version=0))
        comprobar("editor: guarda un borrador de la Portada", r.status_code == 200
                  and r.json()["seccion"]["hay_borrador"], r.text[:300])
        version_portada = r.json()["seccion"]["version"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            comprobar("la tienda sigue mostrando la portada publicada", "Una bajada de borrador." not in html
                      and "data-ids='[]'" in html)
        r = await ed.get("/admin/portada/vista-previa")
        comprobar("la vista previa muestra el borrador", r.status_code == 200 and "Una bajada de borrador." in r.text
                  and f'"{p_activo}"' in r.text and "vista-previa" in r.text)
        comprobar("…sin caché y sin indexar", r.headers.get("cache-control") == "no-store"
                  and "noindex" in r.headers.get("x-robots-tag", "") and 'name="robots"' in r.text)
        r = await ed.get("/admin/portada")
        comprobar("el panel muestra que hay cambios sin publicar", r.status_code == 200 and "data-publicar" in r.text
                  and "Aros Luna" in r.text)
        r = await ed.post("/admin/api/contenido/portada", headers=he, json=defecto(
            "portada", destacados=[str(p_archivado)], version=version_portada))
        comprobar("Portada: un producto archivado → 422", r.status_code == 422
                  and detalle(r).get("codigo") == "producto_no_disponible", r.text[:200])
        r = await ed.post("/admin/api/contenido/portada", headers=he, json=defecto(
            "portada", destacados=[str(p_activo), str(p_activo)], version=version_portada))
        comprobar("Portada: un elegido repetido → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/portada", headers=he, json=defecto(
            "portada", destacados=[str(ObjectId()) for _ in range(7)], version=version_portada))
        comprobar("Portada: más de 6 elegidos → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/portada", headers=he, json=defecto(
            "portada", fotos=[None, None], version=version_portada))
        comprobar("Portada: con menos de 3 fotos → 422", r.status_code == 422)
        r = await ed.post("/admin/api/contenido/portada/publicar", headers=he, json={"version": version_portada + 5})
        comprobar("publicar con una versión vieja → 409", r.status_code == 409)
        r = await ed.post("/admin/api/contenido/portada/publicar", headers=he, json={"version": version_portada})
        comprobar("editor: publica la Portada", r.status_code == 200 and not r.json()["seccion"]["hay_borrador"],
                  r.text[:300])
        version_portada = r.json()["seccion"]["version"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            ids = json.loads(re.search(r"data-ids='([^']*)'", html).group(1))
            comprobar("la tienda muestra la portada publicada, con sus elegidos en orden",
                      "Una bajada de borrador." in html and ids == [str(p_activo), str(p_otro)], ids)
        r = await ed.post("/admin/api/contenido/portada/publicar", headers=he, json={"version": version_portada})
        comprobar("publicar sin borrador → 409 sin_borrador", r.status_code == 409
                  and detalle(r).get("codigo") == "sin_borrador")
        r = await ed.post("/admin/api/contenido/portada", headers=he, json=defecto(
            "portada", bajada="Otra idea que no va.", destacados=[str(p_activo), str(p_otro)],
            version=version_portada))
        version_portada = r.json()["seccion"]["version"]
        r = await ed.post("/admin/api/contenido/portada/descartar", headers=he, json={"version": version_portada})
        comprobar("descartar el borrador vuelve a lo publicado", r.status_code == 200
                  and r.json()["seccion"]["datos"]["bajada"] == "Una bajada de borrador."
                  and not r.json()["seccion"]["hay_borrador"])
        version_portada = r.json()["seccion"]["version"]
        r = await ed.get("/admin/portada/vista-previa")
        comprobar("…y la vista previa ya no lo muestra", "Otra idea que no va." not in r.text)
        # El producto se archiva después de quedar elegido: la tienda no se rompe
        await db.productos.update_one({"_id": p_otro}, {"$set": {"estado": "archivado"}})
        async with cliente(origen=None) as tienda:
            comprobar("un elegido que se archivó no rompe el inicio", (await tienda.get("/")).status_code == 200)
        r = await ed.get("/admin/portada")
        comprobar("…y el panel lo señala", r.status_code == 200 and "ya no existe" in r.text)
        await db.productos.update_one({"_id": p_otro}, {"$unset": {"estado": ""}})

        # ---------------- Testimonios
        r = await ed.post("/admin/api/testimonios", headers=he, json={
            "nombre": "Lucía", "opinion": "Me encantaron los aros.", "puntaje": 5, "fecha": "marzo 2026",
            "permiso": False, "activo": True})
        comprobar("testimonio activo sin permiso de la persona → 422", r.status_code == 422)
        r = await ed.post("/admin/api/testimonios", headers=he, json={
            "nombre": "Lucía", "opinion": "Me encantaron los aros.", "puntaje": 6, "fecha": "",
            "permiso": True, "activo": True})
        comprobar("puntaje fuera de 1 a 5 → 422", r.status_code == 422)
        r = await ed.post("/admin/api/testimonios", headers=he, json={
            "nombre": "Lucía", "opinion": "Me encantaron los aros.", "puntaje": 5, "fecha": "marzo 2026",
            "permiso": True, "activo": False})
        comprobar("crea un testimonio inactivo", r.status_code == 201, r.text[:200])
        t = r.json()["testimonio"]
        async with cliente(origen=None) as tienda:
            comprobar("…que no aparece en la tienda", "Me encantaron los aros." not in (await tienda.get("/")).text)
        r = await ed.post(f"/admin/api/testimonios/{t['id']}", headers=he, json={
            **{k: t[k] for k in ("nombre", "opinion", "puntaje", "fecha", "permiso")}, "activo": True,
            "version": t["version"]})
        comprobar("lo activa", r.status_code == 200 and r.json()["testimonio"]["activo"], r.text[:200])
        t = r.json()["testimonio"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            comprobar("…y aparece en el inicio con nombre, fecha y puntaje", "Me encantaron los aros." in html
                      and "Lucía" in html and "marzo 2026" in html and "Puntaje: 5 de 5" in html)
        r = await ed.post(f"/admin/api/testimonios/{t['id']}", headers=he, json={
            **{k: t[k] for k in ("nombre", "opinion", "puntaje", "fecha", "permiso", "activo")},
            "opinion": "Cambio viejo", "version": 1})
        comprobar("editar con versión vieja → 409", r.status_code == 409)
        r = await ed.post(f"/admin/api/testimonios/{t['id']}", headers=he, json={
            **{k: t[k] for k in ("nombre", "opinion", "puntaje", "fecha")}, "permiso": False, "activo": True,
            "version": t["version"]})
        comprobar("no se puede quitar el permiso y dejarlo activo (422)", r.status_code == 422)
        r = await ed.post(f"/admin/api/testimonios/{t['id']}", headers=he, json={
            **{k: t[k] for k in ("nombre", "opinion", "puntaje", "fecha", "permiso")}, "activo": False,
            "version": t["version"]})
        comprobar("lo desactiva", r.status_code == 200 and not r.json()["testimonio"]["activo"])
        async with cliente(origen=None) as tienda:
            comprobar("…y sale de la tienda", "Me encantaron los aros." not in (await tienda.get("/")).text)
        await db.testimonios.insert_many([
            {"tienda_id": config.TIENDA_ID, "nombre": f"Persona {i}", "opinion": f"Opinión número {i}.",
             "puntaje": 4, "fecha": "", "permiso": True, "activo": True, "version": 1,
             "creado": contenido.ahora()} for i in range(14)])
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            comprobar(f"la tienda muestra como mucho {testimonios.MAXIMO_EN_TIENDA}",
                      html.count('class="testimonio"') == testimonios.MAXIMO_EN_TIENDA, html.count('class="testimonio"'))
        await db.testimonios.insert_one({"tienda_id": config.TIENDA_ID, "nombre": "Sin permiso",
                                         "opinion": "No debería verse.", "puntaje": 5, "permiso": False,
                                         "activo": True, "version": 1, "creado": contenido.ahora()})
        async with cliente(origen=None) as tienda:
            comprobar("uno activo pero sin permiso (cargado a mano) no se muestra",
                      "No debería verse." not in (await tienda.get("/")).text)
        r = await ed.get("/admin/testimonios")
        comprobar("el panel lista los testimonios", r.status_code == 200 and "Lucía" in r.text)
        r = await ed.post(f"/admin/api/testimonios/{t['id']}/eliminar", headers=he)
        comprobar("borra un testimonio", r.status_code == 200 and await db.testimonios.count_documents(
            {"_id": ObjectId(t["id"])}) == 0)
        r = await ed.post(f"/admin/api/testimonios/{t['id']}/eliminar", headers=he)
        comprobar("borrar uno que ya no existe → 404", r.status_code == 404)
        r = await ed.post("/admin/api/testimonios/no-es-un-id/eliminar", headers=he)
        comprobar("un id inválido → 404", r.status_code == 404)

    # ================================================== Dueña: Marca y fotos
    async with cliente() as c:
        csrf = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": csrf}
        r = await c.get("/admin/marca")
        comprobar("dueña: la página de Marca → 200", r.status_code == 200)
        marca = defecto("marca", lema="Color en cada detalle, siempre", whatsapp="5493511234567",
                        correo_consultas="Consultas@Ejemplo.com",
                        redes={"instagram": "https://www.instagram.com/otra_cuenta/",
                               "facebook": "https://www.facebook.com/Arzu.tuestilo/", "tiktok": ""})
        for nombre, cambio in (
                ("Instagram con http → 422", {"redes": {**marca["redes"], "instagram": "http://instagram.com/x"}}),
                ("Instagram con otro dominio → 422", {"redes": {**marca["redes"], "instagram": "https://evil.com/instagram.com"}}),
                ("Facebook con un subdominio falso → 422", {"redes": {**marca["redes"],
                                                                     "facebook": "https://facebook.com.evil.com/x"}}),
                ("una red que no existe → 422", {"redes": {**marca["redes"], "youtube": "https://youtube.com/x"}}),
                ("WhatsApp con letras → 422", {"whatsapp": "351abc4567"}),
                ("WhatsApp demasiado corto → 422", {"whatsapp": "12345"}),
                ("correo inválido → 422", {"correo_consultas": "no-es-correo"}),
                ("lema vacío → 422", {"lema": "   "}),
                ("lema de más de 120 letras → 422", {"lema": "a" * 121})):
            r = await c.post("/admin/api/contenido/marca", headers=h, json={**marca, **cambio, "version": 0})
            comprobar(f"Marca: {nombre}", r.status_code == 422, r.status_code)
        r = await c.post("/admin/api/contenido/marca", headers=h, json={**marca, "version": 0})
        comprobar("dueña: guarda Marca", r.status_code == 200, r.text[:300])
        datos = r.json()["seccion"]["datos"]
        comprobar("…el correo queda en minúsculas", datos["correo_consultas"] == "consultas@ejemplo.com")
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            comprobar("la tienda: lema nuevo en el encabezado y en la portada", "Color en cada detalle," in html
                      and "<em>siempre</em>" in html and "Todo en exceso" not in html)
            comprobar("…Instagram nuevo y sin TikTok (quedó vacío)", "instagram.com/otra_cuenta" in html
                      and "tiktok.com" not in html)
            comprobar("…el detalle ofrece consultar por WhatsApp con el número",
                      'data-numero="5493511234567"' in html)
            html = (await tienda.get("/contacto")).text
            comprobar("…el formulario de Contacto usa el WhatsApp y el correo",
                      'data-whatsapp="5493511234567"' in html and 'data-correo="consultas@ejemplo.com"' in html)

        # ---------------- Fotos de la biblioteca
        r = await c.post("/admin/api/medios", headers=h, content=foto((30, 140, 90)))
        comprobar("sube una foto a la biblioteca", r.status_code == 201, r.text[:200])
        medio = r.json()["medio"]
        mid = medio["id"]
        r = await c.post("/admin/api/medios", headers=h, content=foto((200, 60, 120)))
        otra_id = r.json()["medio"]["id"]
        documento = await db.medios.find_one({"_id": ObjectId(mid)})
        url_foto = medios.url(documento, 640)
        r = await c.post("/admin/api/contenido/categorias", headers=h, json=categorias(
            version_cat, aros={"nombre": "Aritos", "bajada": "Livianos y con color", "visible": False},
            gargantillas={"foto": mid, "visible": True, "bajada": "Cortas y al cuello"}))
        comprobar("Gargantillas con foto de la biblioteca ya se puede mostrar", r.status_code == 200, r.text[:300])
        version_cat = r.json()["seccion"]["version"]
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            comprobar("…aparece en el menú con su foto", "?categoria=gargantillas" in html and url_foto in html)
        r = await c.post("/admin/api/contenido/nosotros", headers=h, json=defecto(
            "nosotros", titulo="Quiénes somos", parrafos=["Primer párrafo de prueba.", "Segundo párrafo."],
            foto=otra_id, version=1))
        comprobar("Nosotros con foto de la biblioteca", r.status_code == 200, r.text[:200])
        r = await c.post("/admin/api/contenido/portada", headers=h, json=defecto(
            "portada", bajada="Una bajada de borrador.", fotos=[None, otra_id, None],
            destacados=[str(p_activo), str(p_otro)], version=version_portada))
        comprobar("borrador de la portada con una foto de la biblioteca", r.status_code == 200, r.text[:200])
        version_portada = r.json()["seccion"]["version"]
        r = await c.get(f"/admin/api/medios/{mid}")
        usos = r.json().get("medio", {}).get("usos") if r.status_code == 200 else None
        if usos is None:
            r = await c.post(f"/admin/api/medios/{mid}/papelera", headers=h)
            usos = detalle(r).get("usos", [])
        else:
            r = await c.post(f"/admin/api/medios/{mid}/papelera", headers=h)
        comprobar("una foto usada en Categorías no va a la papelera (409 en_uso)",
                  r.status_code == 409 and detalle(r).get("codigo") == "en_uso", r.text[:200])
        lugares = {(u["seccion"], u["texto"]) for u in detalle(r).get("usos", [])}
        comprobar("…y dice dónde se usa", ("Categorías", "Gargantillas") in lugares, lugares)
        r = await c.post(f"/admin/api/medios/{otra_id}/papelera", headers=h)
        lugares = {(u["seccion"], u["texto"]) for u in detalle(r).get("usos", [])}
        comprobar("una foto en Nosotros y en el borrador de la portada tampoco",
                  r.status_code == 409 and ("Nosotros", "Foto de la página") in lugares
                  and ("Portada", "Fotos de la portada (borrador)") in lugares, lugares)
        # Si igual terminara en la papelera (p. ej. cargada a mano), la tienda vuelve a la original
        await db.medios.update_one({"_id": ObjectId(otra_id)}, {"$set": {"estado": "papelera",
                                                                          "en_papelera_desde": medios.ahora()}})
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/nosotros")).text
            comprobar("foto en la papelera: Nosotros vuelve a la foto original",
                      "pulsera-flores-muneca-640.webp" in html)
        r = await c.post("/admin/api/contenido/portada/publicar", headers=h, json={"version": version_portada})
        comprobar("no se publica una portada con una foto en la papelera (422)", r.status_code == 422
                  and detalle(r).get("codigo") == "foto_no_disponible", r.text[:200])
        r = await c.get("/admin/nosotros")
        comprobar("el panel avisa que la foto está en la papelera", r.status_code == 200 and "papelera" in r.text)
        await db.medios.update_one({"_id": ObjectId(otra_id)}, {"$set": {"estado": "activo",
                                                                          "en_papelera_desde": None}})
        r = await c.post("/admin/api/contenido/portada/publicar", headers=h, json={"version": version_portada})
        comprobar("restaurada la foto, la portada se publica", r.status_code == 200, r.text[:200])
        async with cliente(origen=None) as tienda:
            html = (await tienda.get("/")).text
            otra_url = medios.url(await db.medios.find_one({"_id": ObjectId(otra_id)}), 640)
            comprobar("…y la tienda muestra la foto de la biblioteca en la portada", otra_url in html
                      and "puesto-exhibidor-640.webp" in html)

        # ---------------- Actividad
        r = await c.get("/admin/actividad")
        comprobar("la actividad registra los cambios de contenido", r.status_code == 200 and all(
            x in r.text for x in ("Marca", "Portada", "Nosotros", "Categorías", "Testimonio")), r.status_code)
        registros = await db.auditoria.find({"accion": {"$regex": "^testimonio_"}}).to_list()
        comprobar("la auditoría de testimonios no guarda nombres ni opiniones",
                  registros and not any("Lucía" in json_util.dumps(x) or "aros" in json_util.dumps(x.get("detalle"))
                                        for x in registros), len(registros))
        acciones = {x["accion"] for x in await db.auditoria.find({}).to_list()}
        comprobar("acciones registradas", {"contenido_editado", "portada_borrador", "portada_publicada",
                                           "portada_descartada", "testimonio_creado", "testimonio_activado",
                                           "testimonio_desactivado", "testimonio_eliminado"} <= acciones, acciones)
        r = await c.get("/admin/no-existe")
        comprobar("una sección del panel que no existe → 404", r.status_code == 404)
        r = await c.get("/admin")
        comprobar("el inicio del panel ya no tiene el bloque de etapas", r.status_code == 200
                  and "titulo-viene" not in r.text and "es-pendiente" not in r.text and "hilo__etapa" not in r.text)

    async with cliente() as anonimo:
        r = await anonimo.get("/admin/no-existe", follow_redirects=False)
        comprobar("sin sesión, una dirección inexistente del panel lleva al ingreso (no revela qué existe)",
                  r.status_code in (302, 303) and "/admin/ingresar" in r.headers.get("location", ""), r.status_code)

    # ================================================== Vista previa: la política de la tienda, no la del panel
    async with cliente() as c:
        await ingresar(c, "duena_prueba", CLAVE_DUENA)
        r = await c.get("/admin/portada/vista-previa")
        csp = directivas(r.headers.get("content-security-policy", ""))
        html = r.text
        en_linea = [cuerpo for atributos, cuerpo in re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>(.*?)</script>", html, re.S)
                    if "application/json" not in atributos]
        permitidos = set(csp.get("script-src", []))
        comprobar("vista previa: tiene scripts en línea (los de la tienda)", len(en_linea) >= 1, len(en_linea))
        comprobar("…y cada uno está habilitado por su hash en la CSP (el navegador lo ejecuta)",
                  all(hash_csp(x) in permitidos for x in en_linea), [hash_csp(x) for x in en_linea])
        comprobar("…el script que marca la página con la clase «js» está entre ellos",
                  any("classList.add(\"js\")" in x for x in en_linea))
        externos = re.findall(r"<script[^>]*\bsrc=\"([^\"]+)\"", html)
        comprobar("…los scripts con archivo son del mismo sitio y la CSP los permite",
                  externos and all(s.startswith("/static/") for s in externos) and "'self'" in permitidos, externos)
        estilos = re.findall(r'\bstyle="([^"]*)"', html)
        comprobar("…tiene los atributos style de las animaciones (--i)", any("--i" in e for e in estilos), estilos[:3])
        comprobar("…y la CSP los permite (style-src con 'unsafe-inline')", "'unsafe-inline'" in csp.get("style-src", []))
        hojas = re.findall(r'<link rel="stylesheet"\s+href="([^"]+)"', html)
        comprobar("…las hojas de estilo (propias y de Google Fonts) están permitidas",
                  hojas and all(h.startswith("/static/") or h.startswith("https://fonts.googleapis.com/") for h in hojas)
                  and "https://fonts.googleapis.com" in csp.get("style-src", [])
                  and "https://fonts.gstatic.com" in csp.get("font-src", []), hojas)
        imagenes = re.findall(r'<img[^>]*\bsrc="([^"]+)"', html)
        comprobar("…las fotos son del mismo sitio o data: y la CSP las permite",
                  imagenes and all(i.startswith("/") or i.startswith("data:") for i in imagenes)
                  and {"'self'", "data:"} <= set(csp.get("img-src", [])), imagenes[:3])
        comprobar("…el JS puede pedir los productos (connect-src 'self')", "'self'" in csp.get("connect-src", []))
        comprobar("…sigue sin poder embeberse ni cargar plugins",
                  csp.get("frame-ancestors") == ["'none'"] and csp.get("object-src") == ["'none'"]
                  and csp.get("base-uri") == ["'none'"] and r.headers.get("x-frame-options") == "DENY")
        comprobar("…y sigue sin caché y sin indexar", r.headers.get("cache-control") == "no-store"
                  and "noindex" in r.headers.get("x-robots-tag", ""))
        csp_panel = CABECERAS_PANEL["Content-Security-Policy"]
        estricta = directivas(csp_panel)
        comprobar("la CSP del panel sigue estricta (solo scripts propios, sin estilos en línea)",
                  estricta["script-src"] == ["'self'"] and "'unsafe-inline'" not in estricta["style-src"])
        for ruta in ("/admin", "/admin/portada", "/admin/productos", "/admin/marca", "/admin/imagenes",
                     "/admin/portada/vista-previa/otra-cosa"):
            r = await c.get(ruta)
            comprobar(f"{ruta}: conserva la CSP estricta del panel",
                      r.headers.get("content-security-policy") == csp_panel, r.status_code)
    async with cliente(origen=None) as tienda:
        r = await tienda.get("/")
        comprobar("la tienda pública usa la misma CSP que la vista previa (y no la del panel)",
                  r.headers.get("content-security-policy") == CSP_VISTA_PREVIA
                  and r.headers.get("content-security-policy") != CABECERAS_PANEL["Content-Security-Policy"])

    # ================================================== Carrera: guardar contenido y mandar la foto a la papelera
    async with cliente() as c:
        csrf = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": csrf}
        duena = await db.usuarios.find_one({"username": "duena_prueba"})
        r = await c.post("/admin/api/medios", headers=h, content=foto((10, 200, 30)))
        carrera = ObjectId(r.json()["medio"]["id"])

        async def activar():
            await db.medios.update_one({"_id": carrera}, {"$set": {"estado": "activo", "en_papelera_desde": None}})

        async def en_papelera():
            return (await db.medios.find_one({"_id": carrera}))["estado"] == "papelera"

        def usa(documento, campo="datos"):
            return carrera in set(contenido._refs((documento or {}).get(campo)))

        validar_original = contenido._validar_fotos

        async def papelera_entre_medio(guardado):
            # Pasa el primer control y ENSEGUIDA la foto se va a la papelera (como si
            # medios.a_papelera hubiera mirado los usos justo antes de que se escribiera)
            await validar_original(guardado)
            await db.medios.update_one({"_id": carrera}, {"$set": {"estado": "papelera",
                                                                    "en_papelera_desde": medios.ahora()}})

        # 1) guardar (sección ya guardada antes): se deshace
        antes = await db.contenido.find_one({"_id": contenido._id("nosotros")})
        ediciones = await db.auditoria.count_documents({"accion": "contenido_editado", "detalle.seccion": "nosotros"})
        estado = await contenido.para_panel("nosotros")
        contenido._validar_fotos = papelera_entre_medio
        try:
            r = await c.post("/admin/api/contenido/nosotros", headers=h,
                             json={**estado["datos"], "foto": str(carrera), "version": estado["version"]})
        finally:
            contenido._validar_fotos = validar_original
        despues = await db.contenido.find_one({"_id": contenido._id("nosotros")})
        comprobar("guardar: si la foto se fue a la papelera entretanto → 409 foto_en_papelera",
                  r.status_code == 409 and detalle(r).get("codigo") == "foto_en_papelera", r.text[:200])
        comprobar("…la sección vuelve a como estaba y no apunta a esa foto",
                  not usa(despues) and despues["datos"] == antes["datos"]
                  and despues["actualizado_por"] == antes["actualizado_por"], despues.get("datos", {}).get("foto"))
        comprobar("…y no queda registrado como guardado en la actividad",
                  await db.auditoria.count_documents({"accion": "contenido_editado",
                                                      "detalle.seccion": "nosotros"}) == ediciones)
        await activar()

        # 2) guardar por primera vez (sin documento): no queda nada guardado
        await db.contenido.delete_one({"_id": contenido._id("contacto")})
        contenido._validar_fotos = papelera_entre_medio
        try:
            r = await c.post("/admin/api/contenido/contacto", headers=h,
                             json=defecto("contacto", foto=str(carrera), version=0))
        finally:
            contenido._validar_fotos = validar_original
        comprobar("primer guardado: con la foto en la papelera entretanto → 409 y no queda el documento",
                  r.status_code == 409 and await db.contenido.count_documents({"_id": contenido._id("contacto")}) == 0,
                  r.text[:200])
        await activar()

        # 3) guardar el borrador de la portada: el borrador vuelve a como estaba
        antes = await db.contenido.find_one({"_id": contenido._id("portada")})
        estado = await contenido.para_panel("portada")
        contenido._validar_fotos = papelera_entre_medio
        try:
            r = await c.post("/admin/api/contenido/portada", headers=h, json={
                **estado["datos"], "fotos": [str(carrera), None, None], "version": estado["version"]})
        finally:
            contenido._validar_fotos = validar_original
        despues = await db.contenido.find_one({"_id": contenido._id("portada")})
        comprobar("borrador de la portada: 409 y el borrador vuelve a como estaba",
                  r.status_code == 409 and not usa(despues, "borrador") and despues.get("borrador") == antes.get("borrador"),
                  r.text[:200])
        await activar()

        # 4) publicar: vuelve a lo publicado antes y conserva el borrador
        estado = await contenido.para_panel("portada")
        r = await c.post("/admin/api/contenido/portada", headers=h, json={
            **estado["datos"], "fotos": [str(carrera), None, None], "version": estado["version"]})
        version = r.json()["seccion"]["version"]
        antes = await db.contenido.find_one({"_id": contenido._id("portada")})
        contenido._validar_fotos = papelera_entre_medio
        try:
            r = await c.post("/admin/api/contenido/portada/publicar", headers=h, json={"version": version})
        finally:
            contenido._validar_fotos = validar_original
        despues = await db.contenido.find_one({"_id": contenido._id("portada")})
        comprobar("publicar: si la foto se fue a la papelera entretanto → 409 foto_en_papelera",
                  r.status_code == 409 and detalle(r).get("codigo") == "foto_en_papelera", r.text[:200])
        comprobar("…lo publicado no apunta a esa foto y es lo de antes", not usa(despues)
                  and despues["datos"] == antes["datos"] and despues.get("publicado") == antes.get("publicado"))
        comprobar("…y el borrador se conserva para elegir otra foto", despues.get("borrador") == antes.get("borrador"))
        await activar()
        # Se deja la portada sin esa foto en el borrador para lo que sigue
        r = await c.post("/admin/api/contenido/portada/descartar", headers=h, json={"version": despues["version"]})

        # 5) Concurrencia real: guardar y mandar a la papelera a la vez, muchas veces.
        #    Nunca pueden quedar las dos cosas: la sección usando la foto Y la foto en la papelera.
        resultados_carrera = {"guardó": 0, "papelera": 0}
        violaciones = 0
        for vuelta in range(12):
            await activar()
            await db.contenido.update_one({"_id": contenido._id("nosotros")}, {"$set": {"datos.foto": None}})
            estado = await contenido.para_panel("nosotros")
            datos = NosotrosDatos(**{**estado["datos"], "foto": str(carrera), "version": estado["version"]}).model_dump()
            guardado, tirada = await asyncio.gather(
                contenido.guardar("nosotros", datos, estado["version"], usuario=duena),
                medios.a_papelera(carrera, usuario="duena_prueba", usuario_id=duena["_id"]),
                return_exceptions=True)
            documento = await db.contenido.find_one({"_id": contenido._id("nosotros")})
            if usa(documento) and await en_papelera():
                violaciones += 1
            resultados_carrera["guardó"] += not isinstance(guardado, Exception)
            resultados_carrera["papelera"] += not isinstance(tirada, Exception)
        comprobar("guardar y papelera a la vez (12 veces): nunca queda la sección usando una foto en la papelera",
                  violaciones == 0, (violaciones, resultados_carrera))

        violaciones = 0
        for vuelta in range(8):
            await activar()
            estado = await contenido.para_panel("portada")
            r = await c.post("/admin/api/contenido/portada", headers=h, json={
                **estado["datos"], "fotos": [str(carrera), None, None], "version": estado["version"]})
            version = r.json()["seccion"]["version"]
            await asyncio.gather(contenido.publicar_portada(version, usuario=duena),
                                 medios.a_papelera(carrera, usuario="duena_prueba", usuario_id=duena["_id"]),
                                 return_exceptions=True)
            documento = await db.contenido.find_one({"_id": contenido._id("portada")})
            if (usa(documento) or usa(documento, "borrador")) and await en_papelera():
                violaciones += 1
        comprobar("publicar y papelera a la vez (8 veces): nunca queda la portada usando una foto en la papelera",
                  violaciones == 0, violaciones)
        await activar()

    # ================================================== La tienda sigue funcionando
    async with cliente(origen=None) as tienda:
        for ruta in ("/", "/productos-tienda", "/productos-tienda?categoria=gargantillas", "/carrito", "/checkout",
                     "/contacto", "/nosotros"):
            comprobar(f"la tienda: {ruta} → 200", (await tienda.get(ruta)).status_code == 200)
        r = await tienda.get(f"/productos/{p_garg}")
        comprobar("un producto de Gargantillas sigue disponible", r.status_code == 200)

    # Con MongoDB caído para el contenido y nada leído antes, la tienda se ve con lo de siempre
    original = contenido._documentos

    async def falla():
        raise RuntimeError("sin conexión")
    contenido._documentos = falla
    contenido.invalidar_cache()
    try:
        async with cliente(origen=None) as tienda:
            r = await tienda.get("/")
            comprobar("si no se puede leer el contenido, la tienda muestra el de siempre",
                      r.status_code == 200 and "Todo en exceso es malo," in r.text)
    finally:
        contenido._documentos = original

    await probar_cache_y_consultas()
    probar_espera_de_mongodb()

    huella_despues = await huella_real()
    comprobar("la base real (mi_tienda) no cambió ni un documento", huella_antes == huella_despues and huella_antes,
              [k for k in huella_antes if huella_antes.get(k) != huella_despues.get(k)])


# ============================================================ Rendimiento (A4, B5, B6)
async def lecturas(c, ruta, **extra):
    """Hace la visita y devuelve (respuesta, lecturas a MongoDB por colección)."""
    CONSULTAS.lecturas.clear()
    r = await c.get(ruta, **extra)
    return r, Counter(CONSULTAS.lecturas)


def vencer_cache():
    for guardado in contenido._cache.values():
        guardado.momento -= contenido.CACHE_SEGUNDOS + 1


async def probar_cache_y_consultas():
    paginas = ("/", "/productos-tienda", "/nosotros", "/contacto", "/carrito", "/checkout")
    async with cliente(origen=None) as tienda, cliente("10.9.0.1") as panel:
        h = {"X-CSRF-Token": await ingresar(panel, "duena_prueba", CLAVE_DUENA)}

        # --- A4: una lectura del contenido por proceso, no por visita ---------------------
        medidas = {}
        for ruta in paginas:
            contenido.invalidar_cache()
            _, fria = await lecturas(tienda, ruta)
            r, tibia = await lecturas(tienda, ruta)
            medidas[ruta] = (sum(fria.values()), sum(tibia.values()))
            comprobar(f"caché: {ruta} lee el contenido en la primera visita", fria["contenido"] == 1, fria)
            comprobar(f"caché: {ruta} no lo vuelve a leer en la siguiente (ni sus fotos)",
                      r.status_code == 200 and tibia["contenido"] == 0 and tibia["medios"] == 0, tibia)
        print("     lecturas a MongoDB por visita (primera → siguientes):", medidas)
        _, uno = await lecturas(tienda, "/carrito")
        _, otro = await lecturas(tienda, "/checkout")
        comprobar("caché: carrito y checkout no consultan MongoDB con la caché cargada",
                  sum(uno.values()) == 0 and sum(otro.values()) == 0, (uno, otro))

        # --- B5: el inicio no lee el catálogo -------------------------------------------------
        r, inicio = await lecturas(tienda, "/")
        comprobar("inicio: no lee el catálogo en el servidor", inicio["productos"] == 0, inicio)
        publicado = await db.contenido.find_one({"_id": contenido._id("portada")})
        ids = json.loads(re.search(r"data-ids='([^']*)'", r.text).group(1))
        comprobar("inicio: los Elegidos siguen recibiendo los ids publicados (los arma el navegador)",
                  ids == (publicado.get("datos") or {}).get("destacados", []) and ids
                  and '<script type="module" src="/static/js/portada.js">' in r.text, ids)
        _, catalogo_r = await lecturas(tienda, "/productos-tienda")
        comprobar("la página de productos sí lee el catálogo", catalogo_r["productos"] >= 1, catalogo_r)

        # --- Se invalida al guardar, publicar o cambiar una foto ----------------------------
        await tienda.get("/")
        marca = await contenido.para_panel("marca")
        lema = "Brillo propio, siempre."
        r = await panel.post("/admin/api/contenido/marca", headers=h,
                             json={**marca["datos"], "lema": lema, "version": marca["version"]})
        comprobar("caché: guardar Marca se ve en la visita siguiente",
                  r.status_code == 200 and lema in (await tienda.get("/contacto")).text, r.text[:200])

        await tienda.get("/")
        portada = await contenido.para_panel("portada")
        r = await panel.post("/admin/api/contenido/portada", headers=h,
                             json={**portada["datos"], "bajada": "Bajada solo en borrador.", "version": portada["version"]})
        version = r.json()["seccion"]["version"]
        previa1 = (await panel.get("/admin/portada/vista-previa")).text
        previa2 = (await panel.get("/admin/portada/vista-previa")).text
        comprobar("caché: el borrador no llega a la tienda, la vista previa sí (dos veces)",
                  "Bajada solo en borrador." not in (await tienda.get("/")).text
                  and "Bajada solo en borrador." in previa1 and "Bajada solo en borrador." in previa2)
        r = await panel.post("/admin/api/contenido/portada/publicar", headers=h, json={"version": version})
        comprobar("caché: publicar la portada se ve en la visita siguiente",
                  r.status_code == 200 and "Bajada solo en borrador." in (await tienda.get("/")).text)
        portada = await contenido.para_panel("portada")
        r = await panel.post("/admin/api/contenido/portada", headers=h,
                             json={**portada["datos"], "bajada": "Otro borrador.", "version": portada["version"]})
        r = await panel.post("/admin/api/contenido/portada/descartar", headers=h,
                             json={"version": r.json()["seccion"]["version"]})
        comprobar("caché: descartar el borrador no cambia la tienda",
                  "Bajada solo en borrador." in (await tienda.get("/")).text, r.status_code)

        # Estado propio: una foto nueva en Nosotros, guardada desde el panel. No se usa la
        # foto que dejó la carrera de arriba: según quién gane, queda o no queda en la sección.
        r = await panel.post("/admin/api/medios", headers=h, content=foto((10, 90, 210)))
        comprobar("caché: sube una foto nueva para Nosotros", r.status_code == 201, r.text[:200])
        fid = r.json()["medio"]["id"]
        await tienda.get("/nosotros")
        estado = await contenido.para_panel("nosotros")
        r = await panel.post("/admin/api/contenido/nosotros", headers=h,
                             json={**estado["datos"], "foto": fid, "version": estado["version"]})
        subida = await db.medios.find_one({"_id": ObjectId(fid)})
        comprobar("caché: guardar Nosotros con esa foto se ve enseguida en la tienda",
                  r.status_code == 200 and medios.url(subida, 640) in (await tienda.get("/nosotros")).text, r.text[:200])
        await tienda.get("/nosotros")
        r = await panel.post(f"/admin/api/medios/{fid}/alt", headers=h, json={"alt": "Taller con hilos de colores"})
        comprobar("caché: cambiar el texto alternativo de una foto en uso se ve enseguida",
                  r.status_code == 200 and "Taller con hilos de colores" in (await tienda.get("/nosotros")).text)
        antes = await db.medios.find_one({"_id": ObjectId(fid)})
        await tienda.get("/nosotros")
        r = await panel.post(f"/admin/api/medios/{fid}/reemplazo?version={antes['version']}", headers=h,
                             content=foto((120, 30, 160)))
        despues = await db.medios.find_one({"_id": ObjectId(fid)})
        html = (await tienda.get("/nosotros")).text
        comprobar("caché: reemplazar una foto en uso muestra la nueva enseguida",
                  r.status_code == 200 and medios.url(despues, 640) in html and medios.url(antes, 640) not in html,
                  r.text[:200])

        # --- Cambios hechos fuera del panel: a lo sumo CACHE_SEGUNDOS ---------------------
        await tienda.get("/")
        await db.contenido.update_one({"_id": contenido._id("marca")}, {"$set": {"datos.lema": "Editado a mano, en la base."}})
        comprobar("caché: un cambio hecho directo en la base espera a que venza la caché",
                  "Editado a mano" not in (await tienda.get("/")).text)
        vencer_cache()
        r, n = await lecturas(tienda, "/")
        comprobar(f"caché: vencidos los {contenido.CACHE_SEGUNDOS} s se vuelve a leer y se ve",
                  n["contenido"] == 1 and "Editado a mano" in r.text, n)
        await db.contenido.update_one({"_id": contenido._id("marca")}, {"$set": {"datos.lema": lema}})
        contenido.invalidar_cache()

        # --- Carrera: un guardado durante la lectura --------------------------------------
        original = contenido._documentos

        async def con_guardado_en_medio():
            documentos = await original()
            contenido.invalidar_cache()   # alguien guardó mientras se leía
            return documentos
        contenido._documentos = con_guardado_en_medio
        try:
            await tienda.get("/")
        finally:
            contenido._documentos = original
        comprobar("caché: una lectura que se cruzó con un guardado no queda guardada", not contenido._cache)

        # --- MongoDB caído: último contenido conocido -------------------------------------
        await tienda.get("/")
        vencer_cache()
        intentos = []

        async def falla():
            intentos.append(1)
            raise RuntimeError("sin conexión (prueba)")
        contenido._documentos = falla
        try:
            r1 = await tienda.get("/contacto")
            r2 = await tienda.get("/carrito")
            comprobar("caída: se muestra el último contenido leído bien, no el de fábrica",
                      r1.status_code == 200 and lema in r1.text and "Todo en exceso es malo," not in r1.text)
            comprobar("caída: no se reintenta en cada visita", len(intentos) == 1 and lema in r2.text, len(intentos))
            vencer_cache()
            await tienda.get("/")
            comprobar(f"caída: a los {contenido.CACHE_SEGUNDOS} s se vuelve a intentar", len(intentos) == 2)
            contenido.invalidar_cache()
            r = await tienda.get("/")
            comprobar("caída sin nada leído antes: contenido de fábrica, sin guardarlo en la caché",
                      "Todo en exceso es malo," in r.text and not contenido._cache)
        finally:
            contenido._documentos = original
        comprobar("cuando MongoDB vuelve, se ve el contenido real", lema in (await tienda.get("/")).text)

        # --- Copias, tiendas y usuarios ---------------------------------------------------
        sitio = await contenido.publico()
        sitio["lema"] = "modificado por quien lo usa"
        sitio["categorias"].clear()
        otra = await contenido.publico()
        comprobar("caché: cada visita recibe su propia copia", otra["lema"] == lema and otra["categorias"])
        await db.contenido.insert_one({"_id": "otra:marca", "tienda_id": "otra", "seccion": "marca",
                                       "datos": {"lema": "Lema de otra tienda"}, "version": 1})
        contenido.invalidar_cache()
        html = (await tienda.get("/")).text
        comprobar("caché: nunca mezcla contenido de otra tienda",
                  "Lema de otra tienda" not in html and set(contenido._cache) == {config.TIENDA_ID})
        await db.contenido.delete_one({"_id": "otra:marca"})
        con_sesion = (await panel.get("/contacto")).text
        sin_sesion = (await tienda.get("/contacto")).text
        comprobar("caché: la página es la misma con o sin sesión del panel (nada por usuario)",
                  con_sesion == sin_sesion)


# Se ejecuta en otro proceso, con MongoDB en una dirección que no responde.
SCRIPT_SIN_BASE = r"""
import asyncio, json, time, httpx
import database, main
async def revisar():
    o = database.client.options
    salida = {"espera": [o.server_selection_timeout, o.pool_options.connect_timeout]}
    transporte = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transporte, base_url="http://prueba", timeout=120) as c:
        for ruta in %s:
            inicio = time.perf_counter()
            r = await c.get(ruta)
            salida[ruta] = [r.status_code, round(time.perf_counter() - inicio, 1), "Todo en exceso es malo," in r.text]
    print("RESULTADO" + json.dumps(salida))
asyncio.run(revisar())
"""


def sin_base(rutas, url="mongodb://10.255.255.1:27017/?directConnection=true", **entorno_extra):
    entorno = {**os.environ, "MONGODB_URL": url, "MONGODB_DB": f"{BASE}_sin_base", "PYTHONPATH": str(RAIZ),
               **entorno_extra}
    r = subprocess.run([sys.executable, "-c", SCRIPT_SIN_BASE % json.dumps(rutas)], cwd=RAIZ, env=entorno,
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    linea = next((l for l in r.stdout.splitlines() if l.startswith("RESULTADO")), None)
    return json.loads(linea[len("RESULTADO"):]) if linea else {"error": r.stderr[-500:]}


def probar_espera_de_mongodb():
    # --- Opciones del cliente -------------------------------------------------------------
    url = "mongodb+srv://usuario:clave@ejemplo.mongodb.net/?retryWrites=true"
    comprobar("MongoDB: espera 5 s por defecto para encontrar el servidor y para conectarse",
              database.opciones_cliente(url, {}) == {"tz_aware": True, "serverSelectionTimeoutMS": 5000,
                                                       "connectTimeoutMS": 5000})
    comprobar("MongoDB: MONGODB_ESPERA_MS la cambia",
              database.opciones_cliente(url, {"MONGODB_ESPERA_MS": " 8000 "})["serverSelectionTimeoutMS"] == 8000)
    for valor in ("abc", "500", "70000"):
        try:
            database.opciones_cliente(url, {"MONGODB_ESPERA_MS": valor})
            comprobar(f"MongoDB: MONGODB_ESPERA_MS={valor} → error claro", False)
        except ValueError as error:
            comprobar(f"MongoDB: MONGODB_ESPERA_MS={valor} → error claro", "MONGODB_ESPERA_MS" in str(error))
    propia = database.opciones_cliente(url + "&serverselectiontimeoutms=1500", {})
    comprobar("MongoDB: si la URL trae su propia espera, manda la URL",
              "serverSelectionTimeoutMS" not in propia and propia["connectTimeoutMS"] == 5000, propia)
    o = database.client.options
    esperado = database.opciones_cliente(os.environ["MONGODB_URL"])
    comprobar("MongoDB: el cliente de la aplicación usa esas esperas, sin límite a las operaciones largas",
              o.server_selection_timeout == esperado.get("serverSelectionTimeoutMS", 30000) / 1000
              and o.pool_options.socket_timeout is None, (o.server_selection_timeout, o.pool_options.socket_timeout))

    # --- Con MongoDB inaccesible ----------------------------------------------------------
    rutas = ["/", "/contacto", "/carrito", "/checkout", "/nosotros", "/productos-tienda"]
    inicio = time.perf_counter()
    salida = sin_base(rutas)
    print("     MongoDB inaccesible, [estado, segundos, contenido de fábrica]:", salida,
          f"total {time.perf_counter() - inicio:.1f} s")
    comprobar("sin base: el proceso arranca", "error" not in salida, salida.get("error"))
    if "error" in salida:
        return
    comprobar("sin base: el cliente espera 5 s (no 30)", salida["espera"] == [5.0, 5.0], salida["espera"])
    for ruta in rutas[:-1]:
        estado, segundos, de_fabrica = salida[ruta]
        comprobar(f"sin base: {ruta} responde con el contenido de fábrica en menos de 8 s",
                  estado == 200 and de_fabrica and segundos < 8, salida[ruta])
    comprobar("sin base: el inicio espera una sola vez (contenido y testimonios a la vez)",
              salida["/"][1] < 8, salida["/"])
    comprobar("sin base: el catálogo falla en menos de 8 s en lugar de 30",
              salida["/productos-tienda"][1] < 8, salida["/productos-tienda"])
    salida = sin_base(["/contacto"], url="mongodb://10.255.255.1:27017/?directConnection=true&serverSelectionTimeoutMS=1500")
    comprobar("sin base: una espera escrita en la URL se respeta",
              salida.get("espera", [None])[0] == 1.5 and salida.get("/contacto", [0, 99])[1] < 4, salida)


def config_categorias():
    from models.producto import CATEGORIAS
    return list(CATEGORIAS)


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
    # Siempre se borran la base descartable y la carpeta temporal, aunque una prueba falle
    borrada, real = asyncio.run(limpiar())
    shutil.rmtree(CARPETA, ignore_errors=True)
print(f"\nBase de prueba {BASE} eliminada: {borrada} | carpeta temporal eliminada: {not CARPETA.exists()} | "
      f"base real intacta: {real}")
fallas = [n for n, ok in resultados if not ok]
print(f"{len(resultados) - len(fallas)}/{len(resultados)} pruebas OK")
if fallas:
    sys.exit(1)

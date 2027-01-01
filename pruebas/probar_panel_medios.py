"""Pruebas de la etapa C del panel: biblioteca de imágenes.

Usan una base DESCARTABLE (nunca "mi_tienda") y una carpeta temporal como
almacenamiento local; las dos se borran al terminar. Toman una "huella" de la
base real y de static/fotos/ antes y después, para comprobar que no cambiaron.
Las imágenes de prueba se generan acá mismo: no se usa ninguna foto real.

    .venv/Scripts/python.exe pruebas/probar_panel_medios.py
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
from datetime import timedelta
from pathlib import Path

BASE = f"arzu_pruebas_{uuid.uuid4().hex[:8]}"
CARPETA = Path(tempfile.mkdtemp(prefix="arzu_medios_"))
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
from bson import ObjectId, json_util  # noqa: E402
from PIL import Image, ImageCms  # noqa: E402

import config  # noqa: E402
from database import db  # noqa: E402
from main import app  # noqa: E402
from security import hashear  # noqa: E402
from servicios import acceso, almacenamiento, imagenes, medios  # noqa: E402

assert db.name == BASE and BASE != "mi_tienda"
assert isinstance(almacenamiento.actual(), almacenamiento.Local) and almacenamiento.actual().raiz == CARPETA.resolve()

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


# ------------------------------------------------------------------ imágenes de prueba
def foto(ancho=3000, alto=2000, formato="JPEG", modo="RGB", color=(180, 90, 60), **opciones):
    imagen = Image.new(modo, (ancho, alto), color)
    # Un poco de dibujo para que cada foto sea distinta y comprimible
    if modo in ("RGB", "RGBA"):
        for x in range(0, ancho, max(1, ancho // 7)):
            imagen.paste((x % 255, 40, 200, 255)[:len(modo)], (x, 0, min(ancho, x + 3), alto))
    salida = io.BytesIO()
    imagen.save(salida, format=formato, **opciones)
    return salida.getvalue()


def exif_privado(orientacion=1):
    exif = Image.Exif()
    exif[0x010F] = "MarcaDeCamaraSecreta"
    exif[0x0110] = "ModeloDeCelularSecreto"
    exif[0x0112] = orientacion
    exif[0x8825] = {1: "S", 2: (31.0, 25.0, 12.0), 3: "W", 4: (64.0, 11.0, 30.0)}   # GPS en Córdoba
    return exif.tobytes()


def sin_metadatos(datos: bytes) -> bool:
    imagen = Image.open(io.BytesIO(datos))
    return (imagen.format == "WEBP" and not dict(imagen.getexif()) and not imagen.info.get("exif")
            and not imagen.info.get("xmp") and not imagen.info.get("icc_profile")
            and b"Secreto" not in datos and b"GPS" not in datos)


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


def archivos_de(medio: dict) -> list[Path]:
    destino = almacenamiento.actual()
    return [destino.ruta(t["clave"]) for t in medio["tamanos"]] + [destino.ruta(medio["maestra"]["clave"], privado=True)]


# ------------------------------------------------------------------ R2 simulado
# Valores inventados: nunca son credenciales reales y nunca se abre una conexión.
R2_FALSO = {"R2_ACCOUNT_ID": "cuentadeprueba", "R2_ACCESS_KEY_ID": "clave-id-inventada",
            "R2_SECRET_ACCESS_KEY": "secreto-inventado-no-real", "R2_BUCKET": "tiendaarzu-media-staging",
            "R2_BUCKET_PRIVADO": "tiendaarzu-media-staging-privado",
            "MEDIA_BASE_URL": "https://fotos.ejemplo.invalid"}
PUBLICO, PRIVADO = R2_FALSO["R2_BUCKET"], R2_FALSO["R2_BUCKET_PRIVADO"]


class S3Simulado:
    """Imita los tres métodos del cliente S3 que usa el adaptador, en memoria.

    `fallar` es una excepción de botocore que se lanza desde la llamada número
    `fallar_desde` + 1; con `una_vez`, solo en esa llamada (una subida que se
    corta a la mitad y después R2 vuelve a responder)."""

    def __init__(self):
        self.buckets = {PUBLICO: {}, PRIVADO: {}}
        self.llamadas = []
        self.fallar = None
        self.fallar_desde = 0
        self.una_vez = False

    def _registrar(self, operacion, bucket, clave):
        self.llamadas.append((operacion, bucket, clave))
        if self.fallar and len(self.llamadas) > self.fallar_desde:
            error = self.fallar
            if self.una_vez:
                self.fallar = None
            raise error
        if bucket not in self.buckets:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "NoSuchBucket"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                              operacion)

    def put_object(self, *, Bucket, Key, Body, ContentType, CacheControl):
        self._registrar("put_object", Bucket, Key)
        self.buckets[Bucket][Key] = {"datos": Body, "tipo": ContentType, "cache": CacheControl}
        return {}

    def delete_object(self, *, Bucket, Key):
        self._registrar("delete_object", Bucket, Key)
        self.buckets[Bucket].pop(Key, None)
        return {}

    def head_object(self, *, Bucket, Key):
        self._registrar("head_object", Bucket, Key)
        if Key not in self.buckets[Bucket]:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}, "HeadObject")
        return {}


def error_s3(codigo, estado):
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": codigo, "Message": "detalle de Cloudflare que no se muestra"},
                        "ResponseMetadata": {"HTTPStatusCode": estado}}, "PutObject")


# El proceso hijo importa la app con R2 elegido y muestra las dos CSP. La base
# apunta a un puerto local cerrado: importar no se conecta a nada.
SCRIPT_CSP = ("import main; print(main.CABECERAS_TIENDA['Content-Security-Policy']); "
              "print(main.CABECERAS_PANEL['Content-Security-Policy'])")


def csp_con_r2() -> list[str]:
    import subprocess
    entorno = {**os.environ, **R2_FALSO, "ALMACENAMIENTO": "r2", "MONGODB_URL": "mongodb://127.0.0.1:9",
               "MONGODB_DB": BASE, "PYTHONIOENCODING": "utf-8"}
    salida = subprocess.run([sys.executable, "-c", SCRIPT_CSP], cwd=RAIZ, env=entorno, capture_output=True,
                            text=True, encoding="utf-8", timeout=120)
    return salida.stdout.strip().splitlines()


async def main():
    huella_antes = await huella_real()
    fotos_antes = huella_carpeta(RAIZ / "static" / "fotos")
    await acceso.asegurar_indices()
    await medios.asegurar_indices()
    id_duena = (await db.usuarios.insert_one({"username": "duena_prueba", "password": hashear(CLAVE_DUENA),
                                              "rol": "duena", "tienda_id": config.TIENDA_ID})).inserted_id
    id_editor = (await db.usuarios.insert_one({"username": "editor_prueba", "password": hashear(CLAVE_EDITOR),
                                               "rol": "editor", "tienda_id": config.TIENDA_ID})).inserted_id

    # ================================================== procesamiento (sin base)
    r = imagenes.procesar(foto(3000, 2000, exif=exif_privado(orientacion=6)))
    comprobar("JPEG del celular: se endereza según la orientación (3000×2000 girada → 2000×3000)",
              (r.ancho, r.alto) == (2000, 3000), (r.ancho, r.alto))
    comprobar("…genera 640, 1280 y 1920 px de ancho", [t.ancho for t in r.tamanos] == [640, 1280, 1920],
              [t.ancho for t in r.tamanos])
    comprobar("…con la proporción correcta", [t.alto for t in r.tamanos] == [960, 1920, 2880])
    comprobar("…NINGÚN tamaño conserva GPS, marca ni modelo del celular",
              all(sin_metadatos(t.datos) for t in r.tamanos))
    comprobar("…la copia maestra tampoco", sin_metadatos(r.maestra.datos) and r.maestra.ancho == 2000)
    comprobar("…y la huella es la del archivo original", r.sha256 == hashlib.sha256(
        foto(3000, 2000, exif=exif_privado(orientacion=6))).hexdigest())
    r = imagenes.procesar(foto(500, 400))
    comprobar("una foto chica no se agranda: un solo tamaño de 500 px", [t.ancho for t in r.tamanos] == [500])
    r = imagenes.procesar(foto(1000, 800))
    comprobar("una foto de 1000 px: 640 y 1000 (sin agrandar a 1280)", [t.ancho for t in r.tamanos] == [640, 1000])
    r = imagenes.procesar(foto(1920, 1080))
    comprobar("una foto de 1920 px exactos: 640, 1280 y 1920", [t.ancho for t in r.tamanos] == [640, 1280, 1920])
    r = imagenes.procesar(foto(6000, 4000))
    comprobar("la copia maestra se limita a 4000 px del lado mayor", (r.maestra.ancho, r.maestra.alto) == (4000, 2667),
              (r.maestra.ancho, r.maestra.alto))
    r = imagenes.procesar(foto(800, 600, formato="PNG", modo="RGBA", color=(10, 200, 30, 120)))
    comprobar("PNG con transparencia: se acepta y conserva la transparencia",
              r.formato_original == "PNG" and Image.open(io.BytesIO(r.tamanos[0].datos)).mode == "RGBA")
    r = imagenes.procesar(foto(900, 700, formato="WEBP"))
    comprobar("WebP: se acepta", r.formato_original == "WebP")
    r = imagenes.procesar(foto(1200, 900, formato="HEIF", exif=exif_privado()))
    comprobar("HEIC (iPhone): se acepta y sale sin metadatos",
              r.formato_original == "HEIC" and all(sin_metadatos(t.datos) for t in r.tamanos))
    perfil = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    r = imagenes.procesar(foto(700, 500, icc_profile=perfil))
    comprobar("una foto con perfil de color sale en sRGB sin el perfil incrustado",
              all(sin_metadatos(t.datos) for t in r.tamanos))
    r = imagenes.procesar(foto(800, 600, formato="JPEG", modo="CMYK", color=(0, 50, 100, 0)))
    comprobar("un JPEG en CMYK se convierte a RGB", Image.open(io.BytesIO(r.tamanos[0].datos)).mode == "RGB")

    animada = io.BytesIO()
    Image.new("RGB", (50, 50), "red").save(animada, "WEBP", save_all=True,
                                           append_images=[Image.new("RGB", (50, 50), "blue")], duration=100)
    gif = io.BytesIO()
    Image.new("RGB", (50, 50), "red").save(gif, "GIF")
    bomba = io.BytesIO()
    Image.new("1", (12000, 12000)).save(bomba, "PNG")       # 144 MP en pocos KB
    entera = foto(1200, 900)
    for nombre, datos, texto in [
        ("un texto renombrado como .jpg", b"hola, no soy una foto" * 10, "No es una imagen"),
        ("un SVG (puede llevar código)", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
         "No es una imagen"),
        ("un PDF", b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\n", "No es una imagen"),
        ("un GIF", gif.getvalue(), "formato no se acepta"),
        ("un WebP animado", animada.getvalue(), "animadas"),
        ("una foto truncada", entera[: len(entera) // 2], "dañada"),
        ("un archivo vacío", b"", "vacío"),
        (f"una imagen de más de {config.IMAGEN_MAX_MEGAPIXELES} megapíxeles (bomba)", bomba.getvalue(), "megapíxeles"),
        (f"un archivo de más de {config.IMAGEN_MAX_MB} MB", b"\xff\xd8" + b"0" * (config.IMAGEN_MAX_MB * 1024 * 1024),
         f"{config.IMAGEN_MAX_MB} MB"),
    ]:
        try:
            imagenes.procesar(datos)
            comprobar(f"se rechaza {nombre}", False)
        except imagenes.ImagenInvalida as error:
            comprobar(f"se rechaza {nombre}", texto in str(error), str(error))
    comprobar(f"la bomba pesaba poco ({len(bomba.getvalue()) // 1024} KB): el límite es por megapíxeles",
              len(bomba.getvalue()) < 1024 * 1024)

    comprobar("nombre: se quitan carpetas, extensión y caracteres de control",
              medios.nombre_limpio("C:\\fakepath\\IMG_2045\u202e gpj.HEIC") == "IMG 2045 gpj")
    comprobar("nombre: '../../etc/passwd' queda como un nombre inofensivo",
              medios.nombre_limpio("../../etc/passwd") == "passwd")
    comprobar("nombre: vacío → 'Foto sin nombre'", medios.nombre_limpio("  ") == "Foto sin nombre")
    comprobar("nombre: se corta en 120 caracteres", len(medios.nombre_limpio("a" * 500)) == 120)

    # ================================================== almacenamiento
    destino = almacenamiento.actual()
    for clave in ("../x.webp", "dev/arzu/2026/01/" + "a" * 24 + "/../../../x.webp", "dev/arzu/2026/01/abc/v1-640.webp",
                  "dev/arzu/2026/01/" + "a" * 24 + "/v1-640.png"):
        try:
            destino.ruta(clave)
            comprobar(f"almacenamiento: rechaza la clave {clave!r}", False)
        except ValueError:
            comprobar(f"almacenamiento: rechaza la clave {clave!r}", True)

    # ================================================== API: acceso y permisos
    async with cliente("10.2.0.1") as c:
        r = await c.post("/admin/api/medios", content=foto(800, 600))
        comprobar("sin sesión, subir → 401", r.status_code == 401)
        r = await c.get("/admin/imagenes")
        comprobar("sin sesión, la biblioteca lleva al ingreso",
                  r.status_code == 303 and r.headers["location"].startswith("/admin/ingresar"))
    comprobar("…y no se guardó nada", await db.medios.count_documents({}) == 0)

    async with cliente("10.2.0.2") as c:
        token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": token}

        async def subir(datos, nombre=None, cliente_=None, cabeceras=None):
            extra = {"X-Nombre-Archivo": nombre} if nombre else {}
            return await (cliente_ or c).post("/admin/api/medios", content=datos,
                                              headers={**(cabeceras or h), **extra,
                                                       "Content-Type": "application/octet-stream"})

        r = await c.post("/admin/api/medios", content=foto(800, 600))
        comprobar("sin token CSRF → 403", r.status_code == 403)
        r = await c.post("/admin/api/medios", content=foto(800, 600), headers={**h, "Origin": "https://otro.com"})
        comprobar("desde otro sitio, aun con el token → 403", r.status_code == 403)
        comprobar("…nada se guardó ni se contó como subida",
                  await db.medios.count_documents({}) == 0 and await db.intentos_subida.count_documents({}) == 0)

        # --- Subir
        original = foto(3000, 2000, exif=exif_privado(orientacion=6))
        r = await subir(original, "C%3A%5Cfakepath%5CAros%20celestes.HEIC")
        comprobar("subir una foto → 201", r.status_code == 201 and r.json()["nuevo"] is True, r.text[:200])
        m1 = await db.medios.find_one({})
        id1 = str(m1["_id"])
        comprobar("…guarda nombre limpio, medidas, formato y quién la subió",
                  m1["nombre"] == "Aros celestes" and (m1["ancho"], m1["alto"]) == (2000, 3000)
                  and m1["formato_original"] == "JPEG" and m1["subido_por"] == {"usuario": "duena_prueba",
                                                                                 "usuario_id": id_duena}
                  and m1["tienda_id"] == config.TIENDA_ID and m1["estado"] == "activo" and m1["version"] == 1)
        comprobar("…las claves no usan el nombre original",
                  all("Aros" not in t["clave"] and "fakepath" not in t["clave"] for t in m1["tamanos"]))
        comprobar("…los 3 tamaños públicos y la maestra privada están en disco",
                  all(p.is_file() for p in archivos_de(m1)) and "privado" in str(archivos_de(m1)[-1]))
        comprobar("…y ninguno guarda datos personales",
                  all(sin_metadatos(p.read_bytes()) for p in archivos_de(m1)))
        evento = await db.auditoria.find_one({"accion": "medio_subido"})
        comprobar("…queda en la auditoría con usuario, id y la foto",
                  evento and evento["usuario"] == "duena_prueba" and evento["usuario_id"] == id_duena
                  and evento["detalle"] == {"medio": id1, "nombre": "Aros celestes"})

        # --- Servir (almacenamiento local)
        publica = medios.urls(m1)[0]["url"]
        r = await c.get(publica)
        comprobar("la foto se sirve en /media/ como WebP con caché larga y nosniff",
                  r.status_code == 200 and r.headers["content-type"] == "image/webp"
                  and "immutable" in r.headers["cache-control"] and r.headers["x-content-type-options"] == "nosniff")
        r = await c.get("/media/" + m1["maestra"]["clave"])
        comprobar("la copia maestra NO se sirve → 404", r.status_code == 404)
        for ruta in ("/media/../.env", "/media/%2e%2e/%2e%2e/.env", "/media/" + m1["tamanos"][0]["clave"] + "/../../x",
                     "/media/dev/arzu/2026/01/" + "f" * 24 + "/v1-640.webp"):
            r = await c.get(ruta)
            comprobar(f"/media no sale de su carpeta ni inventa archivos: {ruta[:50]} → 404", r.status_code == 404)

        # --- Duplicados
        r = await subir(original, "otro nombre.jpg")
        comprobar("subir el mismo archivo otra vez → 200, no se duplica",
                  r.status_code == 200 and r.json()["nuevo"] is False and r.json()["medio"]["id"] == id1
                  and await db.medios.count_documents({}) == 1)
        respuestas = await asyncio.gather(*[subir(foto(1500, 1000, color=(1, 2, 3))) for _ in range(3)])
        comprobar("3 subidas simultáneas del mismo archivo → una sola foto",
                  sorted(x.status_code for x in respuestas) == [200, 200, 201]
                  and await db.medios.count_documents({}) == 2, [x.status_code for x in respuestas])
        m2 = await db.medios.find_one({"_id": {"$ne": m1["_id"]}})
        id2 = str(m2["_id"])
        carpeta_publica = CARPETA / "publico"
        comprobar("…y no quedan archivos sueltos de las que perdieron",
                  len(list(carpeta_publica.rglob("*.webp"))) == len(m1["tamanos"]) + len(m2["tamanos"]))

        # --- Rechazos por la API
        r = await subir(b"no soy una foto" * 20, "virus.jpg")
        comprobar("un archivo que no es imagen → 422 con mensaje claro",
                  r.status_code == 422 and "No es una imagen" in r.json()["detail"]["mensaje"])
        grande = b"\xff\xd8" + b"0" * (config.IMAGEN_MAX_MB * 1024 * 1024)
        r = await subir(grande)
        comprobar(f"más de {config.IMAGEN_MAX_MB} MB → 413 antes de procesar", r.status_code == 413)

        async def en_trozos():
            for _ in range(config.IMAGEN_MAX_MB + 2):
                yield b"0" * (1024 * 1024)
        r = await c.post("/admin/api/medios", content=en_trozos(),
                         headers={**h, "Content-Type": "application/octet-stream"})
        comprobar("…también si llega en partes y sin decir su tamaño → 413", r.status_code == 413)
        comprobar("…nada de eso se guardó", await db.medios.count_documents({}) == 2)

        # --- Descripción (texto alternativo)
        r = await c.post(f"/admin/api/medios/{id1}/alt", headers=h,
                         json={"alt": "  Aros tejidos\u200b celestes\n sobre lino  "})
        comprobar("guardar la descripción → 200 y se limpia",
                  r.status_code == 200 and r.json()["alt"] == "Aros tejidos celestes sobre lino", r.text)
        r = await c.post(f"/admin/api/medios/{id1}/alt", headers=h, json={"alt": "x" * 251})
        comprobar("una descripción de más de 250 caracteres → 422", r.status_code == 422)
        r = await c.post(f"/admin/api/medios/{id1}/alt", headers=h, json={"alt": "hola", "estado": "papelera"})
        comprobar("la descripción no acepta otros campos → 422",
                  r.status_code == 422 and (await db.medios.find_one({"_id": m1["_id"]}))["estado"] == "activo")
        comprobar("…queda en la auditoría", await db.auditoria.count_documents({"accion": "medio_alt"}) == 1)

        # --- Reemplazar
        r = await c.post(f"/admin/api/medios/{id1}/reemplazo?version=7", content=foto(1600, 1200), headers=h)
        comprobar("reemplazar con una versión vieja en pantalla → 409", r.status_code == 409)
        r = await c.post(f"/admin/api/medios/{id1}/reemplazo?version=1", content=original, headers=h)
        comprobar("reemplazar por el mismo archivo → 200 sin cambios", r.status_code == 200 and r.json()["cambio"] is False)
        r = await c.post(f"/admin/api/medios/{id1}/reemplazo?version=1", content=foto(1500, 1000, color=(1, 2, 3)),
                         headers=h)
        comprobar("reemplazar por un archivo que ya es otra foto → 409 con enlace a esa foto",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "duplicada"
                  and r.json()["detail"]["medio"] == id2)
        viejos = archivos_de(m1)
        r = await c.post(f"/admin/api/medios/{id1}/reemplazo?version=1", content=foto(1600, 1200, color=(9, 9, 9)),
                         headers=h)
        m1 = await db.medios.find_one({"_id": m1["_id"]})
        comprobar("reemplazar → 200: mismo id, versión 2, medidas nuevas",
                  r.status_code == 200 and r.json()["cambio"] is True and m1["version"] == 2
                  and (m1["ancho"], m1["alto"]) == (1600, 1200) and r.json()["medio"]["id"] == id1, r.text[:200])
        comprobar("…la descripción se conserva", m1["alt"] == "Aros tejidos celestes sobre lino")
        comprobar("…los archivos nuevos tienen claves nuevas (la caché nunca muestra la vieja)",
                  not set(p.name for p in archivos_de(m1)) & set(p.name for p in viejos)
                  and all(p.is_file() for p in archivos_de(m1)))
        comprobar("…los archivos anteriores se guardan hasta la limpieza",
                  all(p.is_file() for p in viejos) and len(m1["versiones_anteriores"]) == 1
                  and m1["versiones_anteriores"][0]["por"]["usuario"] == "duena_prueba")
        comprobar("…queda en la auditoría", await db.auditoria.count_documents({"accion": "medio_reemplazado"}) == 1)

        # --- Dónde se usa (extensible): una sección de prueba que usa la foto 1
        async def productos_de_prueba(medio):
            if medio["_id"] == m1["_id"]:
                return [medios.Uso("Productos", "Aros Celestes (foto principal)", "/admin/productos/1")]
            return []
        medios.registrar_fuente("prueba", productos_de_prueba)
        r = await c.post(f"/admin/api/medios/{id1}/papelera", headers=h)
        comprobar("una foto en uso no va a la papelera → 409 con la lista de usos",
                  r.status_code == 409 and r.json()["detail"]["codigo"] == "en_uso"
                  and r.json()["detail"]["usos"][0]["texto"] == "Aros Celestes (foto principal)", r.text[:200])
        pagina = (await c.get(f"/admin/imagenes/{id1}")).text
        comprobar("…el detalle muestra dónde se usa y deshabilita la papelera",
                  "Aros Celestes (foto principal)" in pagina and re.search(r"data-papelera[^>]*disabled", pagina))

        async def fuente_rota(medio):
            raise RuntimeError("se cortó la base")
        medios.registrar_fuente("rota", fuente_rota)
        r = await c.post(f"/admin/api/medios/{id2}/papelera", headers=h)
        comprobar("si no se puede comprobar dónde se usa, no se borra (503)",
                  r.status_code == 503 and (await db.medios.find_one({"_id": m2["_id"]}))["estado"] == "activo")
        pagina = (await c.get(f"/admin/imagenes/{id2}")).text
        comprobar("…y el detalle lo avisa", "No pudimos comprobar dónde se usa" in pagina)
        medios.quitar_fuente("rota")

        # --- Papelera y restaurar
        r = await c.post(f"/admin/api/medios/{id2}/papelera", headers=h)
        m2 = await db.medios.find_one({"_id": m2["_id"]})
        comprobar("mandar a la papelera → 200", r.status_code == 200 and m2["estado"] == "papelera"
                  and m2["en_papelera_desde"] is not None)
        comprobar("…los archivos siguen ahí (se puede restaurar)", all(p.is_file() for p in archivos_de(m2)))
        comprobar("…ya no se puede reemplazar", (await c.post(f"/admin/api/medios/{id2}/reemplazo?version=1",
                                                               content=foto(700, 700), headers=h)).status_code == 409)
        comprobar("…y aparece en la pestaña Papelera con su fecha de borrado",
                  id2 in (pagina := (await c.get("/admin/imagenes?estado=papelera")).text) and "Se borra el" in pagina
                  and id2 not in (await c.get("/admin/imagenes")).text)
        r = await c.post(f"/admin/api/medios/{id2}/restaurar", headers=h)
        comprobar("restaurar → vuelve a la biblioteca",
                  r.status_code == 200 and (await db.medios.find_one({"_id": m2["_id"]}) or {}).get("estado") == "activo")
        r = await c.post(f"/admin/api/medios/{id2}/eliminar", headers=h)
        comprobar("una foto activa no se puede borrar del todo (409)",
                  r.status_code == 409 and await db.medios.count_documents({"_id": m2["_id"]}) == 1)

    # ================================================== editor
    async with cliente("10.2.0.3") as ce:
        token_e = await ingresar(ce, "editor_prueba", CLAVE_EDITOR)
        he = {"X-CSRF-Token": token_e, "Content-Type": "application/octet-stream"}
        comprobar("editor: entra a la biblioteca", (await ce.get("/admin/imagenes")).status_code == 200)
        r = await ce.post("/admin/api/medios", content=foto(1300, 900, color=(5, 6, 7)), headers=he)
        comprobar("editor: puede subir fotos", r.status_code == 201)
        id3 = r.json()["medio"]["id"]
        comprobar("…con su usuario y su id en la foto",
                  (await db.medios.find_one({"_id": ObjectId(id3)}))["subido_por"]["usuario_id"] == id_editor)
        r = await ce.post(f"/admin/api/medios/{id3}/papelera", headers=he)
        comprobar("editor: puede mandar a la papelera", r.status_code == 200)
        r = await ce.post(f"/admin/api/medios/{id3}/eliminar", headers=he)
        comprobar("editor: NO puede borrar del todo → 403",
                  r.status_code == 403 and await db.medios.count_documents({"_id": ObjectId(id3)}) == 1)
        r = await ce.post("/admin/api/medios/papelera/vaciar", headers=he)
        comprobar("editor: NO puede vaciar la papelera → 403",
                  r.status_code == 403 and await db.medios.count_documents({"estado": "papelera"}) == 1)
        pagina = (await ce.get("/admin/imagenes?estado=papelera")).text
        comprobar("editor: la papelera no le ofrece vaciarla", "data-vaciar" not in pagina and id3 in pagina)
        pagina = (await ce.get(f"/admin/imagenes/{id3}")).text
        comprobar("editor: el detalle ofrece restaurar pero no borrar del todo",
                  "data-restaurar" in pagina and "data-eliminar" not in pagina)

    # ================================================== dueña: borrado definitivo
    async with cliente("10.2.0.4") as c:
        token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": token}
        m3 = await db.medios.find_one({"_id": ObjectId(id3)})
        archivos3 = archivos_de(m3)
        respuestas = await asyncio.gather(*[c.post(f"/admin/api/medios/{id3}/eliminar", headers=h) for _ in range(4)])
        borradas = [x for x in respuestas if x.status_code == 200 and x.json()["borrada"]]
        comprobar("4 borrados a la vez: solo uno lo hace, sin errores",
                  len(borradas) == 1 and all(x.status_code in (200, 404, 409) for x in respuestas),
                  [x.status_code for x in respuestas])
        comprobar("…se borran el documento y todos sus archivos (también la maestra)",
                  await db.medios.count_documents({"_id": ObjectId(id3)}) == 0 and not any(p.exists() for p in archivos3))
        evento = await db.auditoria.find_one({"accion": "medio_eliminado"})
        comprobar("…queda en la auditoría con quién lo hizo",
                  evento and evento["usuario"] == "duena_prueba" and evento["detalle"]["medio"] == id3)
        r = await c.get(f"/admin/imagenes/{id3}")
        comprobar("…y su página ya no existe (404)", r.status_code == 404)

        # Vaciar la papelera respeta lo que está en uso
        for color in ((11, 0, 0), (12, 0, 0)):
            await c.post("/admin/api/medios", content=foto(900, 900, color=color),
                         headers={**h, "Content-Type": "application/octet-stream"})
        sueltas = await db.medios.find({"_id": {"$nin": [m1["_id"], ObjectId(id2)]}}).to_list()
        for m in sueltas:
            await c.post(f"/admin/api/medios/{m['_id']}/papelera", headers=h)
        # la foto 1 entra a la papelera a mano (simula que se empezó a usar después)
        await db.medios.update_one({"_id": m1["_id"]}, {"$set": {"estado": "papelera", "en_papelera_desde": medios.ahora()}})
        r = await c.post("/admin/api/medios/papelera/vaciar", headers=h)
        comprobar("vaciar la papelera borra todo lo que no está en uso",
                  r.status_code == 200 and r.json() == {"ok": True, "borradas": 2, "en_uso": 1}, r.text)
        comprobar("…la que está en uso queda en la papelera",
                  (await db.medios.find_one({"_id": m1["_id"]}))["estado"] == "papelera")
        comprobar("…y queda en la auditoría", await db.auditoria.count_documents({"accion": "papelera_vaciada"}) == 1)
        await db.medios.update_one({"_id": m1["_id"]}, {"$set": {"estado": "activo", "en_papelera_desde": None}})
        medios.quitar_fuente("prueba")

        # --- Páginas
        r = await c.get("/admin/imagenes")
        comprobar("biblioteca → 200 con las fotos activas y la bandeja para subir",
                  r.status_code == 200 and id1 in r.text and id2 in r.text and "data-archivos" in r.text)
        comprobar("…las fotos se muestran desde /media", "/media/dev/" in r.text)
        comprobar("…la CSP del panel admite las vistas previas locales (blob:)",
                  "blob:" in r.headers["content-security-policy"])
        r = await c.get("/admin/imagenes", params={"q": "celestes"})
        comprobar("buscar por descripción encuentra la foto", id1 in r.text and id2 not in r.text)
        r = await c.get("/admin/imagenes", params={"q": ".*"})
        comprobar("buscar con caracteres especiales no rompe nada", r.status_code == 200 and id1 not in r.text)
        r = await c.get(f"/admin/imagenes/{id1}")
        comprobar("detalle → 200 con tamaños, descripción y formulario de reemplazo",
                  r.status_code == 200 and "Aros tejidos celestes sobre lino" in r.text and "data-reemplazo" in r.text
                  and "1600 × 1200 px" in r.text)
        comprobar("un id inválido o inexistente → 404",
                  (await c.get("/admin/imagenes/xyz")).status_code == 404
                  and (await c.get(f"/admin/imagenes/{ObjectId()}")).status_code == 404)
        ajena = await db.medios.insert_one({**{k: v for k, v in m1.items() if k != "_id"}, "tienda_id": "otra",
                                            "sha256": "otra-tienda"})
        comprobar("una foto de otra tienda → 404 (página y API)",
                  (await c.get(f"/admin/imagenes/{ajena.inserted_id}")).status_code == 404
                  and (await c.post(f"/admin/api/medios/{ajena.inserted_id}/papelera", headers=h)).status_code == 404)
        await db.medios.delete_one({"_id": ajena.inserted_id})
        r = await c.get("/admin/actividad")
        comprobar("la Actividad muestra las fotos con enlace", "Subió una foto" in r.text
                  and f'href="/admin/imagenes/{id1}"' in r.text and "Vació la papelera de fotos" in r.text)

        # --- Límite de subidas por hora
        anterior = config.SUBIDAS_POR_HORA
        config.SUBIDAS_POR_HORA = await db.intentos_subida.count_documents({"usuario": "duena_prueba"})
        r = await c.post("/admin/api/medios", content=foto(300, 300, color=(77, 7, 7)),
                         headers={**h, "Content-Type": "application/octet-stream"})
        comprobar("pasado el límite de subidas por hora → 429", r.status_code == 429)
        config.SUBIDAS_POR_HORA = anterior

    # ================================================== limpieza automática
    m2 = await db.medios.find_one({"_id": ObjectId(id2)})
    await db.medios.update_one({"_id": m2["_id"]}, {"$set": {"estado": "papelera", "en_papelera_desde": medios.ahora()}})
    m1 = await db.medios.find_one({"_id": m1["_id"]})
    viejos = [almacenamiento.actual().ruta(t["clave"]) for t in m1["versiones_anteriores"][0]["tamanos"]]
    resultado = await medios.limpiar(medios.ahora() + timedelta(days=config.PAPELERA_DIAS - 1))
    comprobar(f"antes de los {config.PAPELERA_DIAS} días la limpieza no borra nada",
              resultado == {"fotos": 0, "versiones": 0, "retomadas": 0}
              and await db.medios.count_documents({"_id": m2["_id"]}) == 1 and all(p.exists() for p in viejos))
    archivos2 = archivos_de(m2)
    resultados_limpieza = await asyncio.gather(*[medios.limpiar(medios.ahora() + timedelta(days=config.PAPELERA_DIAS + 1))
                                                 for _ in range(2)])
    comprobar(f"a los {config.PAPELERA_DIAS} días borra la foto de la papelera (una sola vez aunque corra dos veces)",
              sum(x["fotos"] for x in resultados_limpieza) == 1 and await db.medios.count_documents({"_id": m2["_id"]}) == 0
              and not any(p.exists() for p in archivos2), resultados_limpieza)
    m1 = await db.medios.find_one({"_id": m1["_id"]})
    comprobar("…y los archivos de la versión reemplazada, sin tocar la actual",
              not any(p.exists() for p in viejos) and not m1["versiones_anteriores"]
              and all(p.is_file() for p in archivos_de(m1)))
    evento = await db.auditoria.find_one({"accion": "medio_eliminado", "detalle.medio": id2})
    comprobar("…el borrado automático queda en la auditoría como del sistema", evento and evento["origen"] == "sistema")
    # Un borrado que se cortó a mitad de camino se retoma
    falsa = await db.medios.insert_one({"tienda_id": config.TIENDA_ID, "estado": "borrando", "sha256": "cortada",
                                        "borrando_desde": medios.ahora() - timedelta(minutes=30),
                                        "tamanos": [{"ancho": 640, "alto": 480, "clave": f"dev/arzu/2026/01/{'b' * 24}/v1-640.webp"}],
                                        "maestra": None})
    resultado = await medios.limpiar()
    comprobar("un borrado interrumpido se retoma en la limpieza",
              resultado["retomadas"] == 1 and await db.medios.count_documents({"_id": falsa.inserted_id}) == 0)

    # ================================================== sin almacenamiento disponible
    async with cliente("10.2.0.5") as c:
        token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
        h = {"X-CSRF-Token": token, "Content-Type": "application/octet-stream"}
        cuantas = await db.medios.count_documents({})
        config.EN_PRODUCCION = True     # como en Render, con el almacenamiento local
        r = await c.post("/admin/api/medios", content=foto(640, 480, color=(3, 3, 3)), headers=h)
        comprobar("en producción con almacenamiento local: subir → 503 con un aviso claro",
                  r.status_code == 503 and "Cloudflare R2" in r.json()["detail"]["mensaje"], r.text[:200])
        r = await c.get("/admin/imagenes")
        comprobar("…la biblioteca muestra el aviso y no ofrece subir",
                  "Por ahora no se pueden subir fotos" in r.text and "data-archivos" not in r.text)
        r = await c.post(f"/admin/api/medios/{id1}/reemplazo?version=2", content=foto(640, 480, color=(4, 4, 4)), headers=h)
        comprobar("…tampoco se puede reemplazar (503)", r.status_code == 503)
        comprobar("…y no se guardó nada", await db.medios.count_documents({}) == cuantas)
        config.EN_PRODUCCION = False
        r2 = almacenamiento.R2()
        ok, motivo = r2.disponible()
        comprobar("R2 sin conectar: no disponible, con aviso claro (sin pedir credenciales)",
                  not ok and "Cloudflare R2 todavía no está conectado" in motivo, motivo)
        url_local = medios.urls(m1)[0]["url"]
        almacenamiento.usar(r2)
        r = await c.post("/admin/api/medios", content=foto(640, 480, color=(5, 5, 5)), headers=h)
        comprobar("…con R2 elegido pero sin conectar: subir → 503", r.status_code == 503)
        comprobar("…y /media no sirve archivos locales", (await c.get(url_local)).status_code == 404)
        almacenamiento.usar(None)
        comprobar("un valor desconocido de ALMACENAMIENTO no guarda nada",
                  not almacenamiento.Ninguno(CARPETA).disponible()[0])

    # ================================================== R2 con un cliente S3 simulado (sin red)
    await probar_r2(id_duena)

    # ================================================== script de importación (solo con fotos generadas acá)
    import herramientas.importar_fotos as importador
    origen = Path(tempfile.mkdtemp(prefix="arzu_import_"))
    try:
        (origen / "cat-aros-640.webp").write_bytes(foto(640, 480, formato="WEBP", color=(20, 30, 40)))
        (origen / "cat-aros-1280.webp").write_bytes(foto(1280, 960, formato="WEBP", color=(20, 30, 41)))
        (origen / "portada.jpg").write_bytes(foto(1000, 700, color=(21, 31, 41)))
        (origen / "notas.txt").write_text("no es una foto")
        elegidas = [p.name for p in importador.elegir(origen)]
        comprobar("importación: de cada foto toma la versión más grande", elegidas == ["cat-aros-1280.webp", "portada.jpg"],
                  elegidas)
        antes = await db.medios.count_documents({})
        r = await importador.importar(origen, aplicar=False)
        comprobar("importación: sin --aplicar no cambia nada",
                  r["encontradas"] == 2 and await db.medios.count_documents({}) == antes)
        r = await importador.importar(origen, aplicar=True)
        comprobar("importación: con --aplicar las suma a la biblioteca", r["nuevas"] == 2
                  and await db.medios.count_documents({"subido_por.usuario": "importacion"}) == 2, r)
        r = await importador.importar(origen, aplicar=True)
        comprobar("importación: repetirla no duplica", r["nuevas"] == 0 and r["ya_estaban"] == 2)
    finally:
        shutil.rmtree(origen, ignore_errors=True)

    # ================================================== la tienda sigue igual
    async with cliente(origen=None) as tienda:
        for ruta in ("/", "/productos-tienda", "/carrito", "/checkout", "/contacto", "/nosotros", "/productos/"):
            r = await tienda.get(ruta)
            comprobar(f"la tienda: {ruta} → 200", r.status_code == 200)
    comprobar("static/fotos/ no cambió ni un byte", huella_carpeta(RAIZ / "static" / "fotos") == fotos_antes)
    huella_despues = await huella_real()
    comprobar("la base real (mi_tienda) no cambió ni un documento", huella_antes == huella_despues and huella_antes,
              [k for k in huella_antes if huella_antes.get(k) != huella_despues.get(k)])


async def probar_r2(id_duena):
    """El adaptador R2 con un cliente S3 simulado y con el cliente real de boto3
    interceptado (Stubber). Ninguna llamada sale a la red."""
    import logging

    import main as aplicacion
    from botocore.exceptions import EndpointConnectionError, NoCredentialsError, ReadTimeoutError
    from botocore.stub import Stubber

    originales = {k: getattr(config, k) for k in R2_FALSO}
    registros = []

    class Captura(logging.Handler):
        def emit(self, record):
            registros.append(record.getMessage())

    captura = Captura()
    logging.getLogger("arzu.almacenamiento").addHandler(captura)
    for k, v in R2_FALSO.items():
        setattr(config, k, v)
    endpoint = "https://cuentadeprueba.r2.cloudflarestorage.com"
    try:
        # ---------------------------------------------- configuración y cliente real
        r2 = almacenamiento.R2()
        comprobar("R2 con todas las variables: disponible, sin conectarse", r2.disponible() == (True, None),
                  r2.disponible())
        real = r2._cliente()
        cfg = real.meta.config
        comprobar("cliente real: endpoint armado con R2_ACCOUNT_ID y región auto",
                  real.meta.endpoint_url == endpoint and real.meta.region_name == "auto", real.meta.endpoint_url)
        comprobar("cliente real: espera de conexión 5 s, lectura 30 s y 3 intentos en total",
                  cfg.connect_timeout == 5 and cfg.read_timeout == 30 and cfg.retries.get("total_max_attempts") == 3,
                  (cfg.connect_timeout, cfg.read_timeout, cfg.retries))
        publica = f"dev/arzu/2026/01/{'c' * 24}/v1-640.webp"
        maestra = f"dev/arzu/2026/01/{'c' * 24}/v1-maestra.webp"
        cache = "public, max-age=31536000, immutable"
        with Stubber(real) as stub:
            # Stubber valida cada parámetro contra el modelo real de la API de S3
            stub.add_response("put_object", {}, {"Bucket": PUBLICO, "Key": publica, "Body": b"webp",
                                                 "ContentType": "image/webp", "CacheControl": cache})
            stub.add_response("put_object", {}, {"Bucket": PRIVADO, "Key": maestra, "Body": b"webp",
                                                 "ContentType": "image/webp", "CacheControl": cache})
            stub.add_response("head_object", {}, {"Bucket": PUBLICO, "Key": publica})
            stub.add_client_error("head_object", service_error_code="404", http_status_code=404,
                                  expected_params={"Bucket": PUBLICO, "Key": maestra})
            stub.add_response("delete_object", {}, {"Bucket": PUBLICO, "Key": publica})
            stub.add_response("delete_object", {}, {"Bucket": PRIVADO, "Key": maestra})
            await r2.guardar(publica, b"webp")
            await r2.guardar(maestra, b"webp", privado=True)
            esta = await r2.existe(publica)
            no_esta = await r2.existe(maestra)
            await r2.borrar(publica)
            await r2.borrar(maestra, privado=True)
            stub.assert_no_pending_responses()
        comprobar("cliente real: subir, consultar y borrar usan los parámetros válidos de S3 y el bucket correcto",
                  esta and not no_esta)
        comprobar("…la dirección pública es MEDIA_BASE_URL + la clave",
                  r2.url(publica) == f"{R2_FALSO['MEDIA_BASE_URL']}/{publica}" and r2.origen_publico() == R2_FALSO["MEDIA_BASE_URL"])

        config.MEDIA_BASE_URL = "http://fotos.ejemplo.invalid"
        ok, motivo = almacenamiento.R2().disponible()
        comprobar("MEDIA_BASE_URL sin https:// → no disponible, con aviso", not ok and "https://" in motivo, motivo)
        config.MEDIA_BASE_URL = R2_FALSO["MEDIA_BASE_URL"]
        config.R2_BUCKET_PRIVADO = ""
        ok, motivo = almacenamiento.R2().disponible()
        comprobar("sin el bucket privado → no disponible («falta su configuración»)",
                  not ok and "falta su configuración" in motivo, motivo)
        config.R2_BUCKET_PRIVADO = PRIVADO

        # ---------------------------------------------- el panel completo con R2 simulado
        s3 = S3Simulado()
        almacenamiento.usar(almacenamiento.R2(cliente=s3))
        async with cliente("10.3.0.7") as c:
            token = await ingresar(c, "duena_prueba", CLAVE_DUENA)
            h = {"X-CSRF-Token": token, "Content-Type": "application/octet-stream"}
            r = await c.post("/admin/api/medios", content=foto(2000, 1300, color=(61, 62, 63)), headers=h)
            mid = r.json()["medio"]["id"] if r.status_code == 201 else None
            doc = await db.medios.find_one({"_id": ObjectId(mid)}) if mid else None
            publicas = [t["clave"] for t in doc["tamanos"]] if doc else []
            comprobar("R2: subir una foto → 201 con los tres tamaños públicos (640, 1280, 1920)",
                      doc and [t["ancho"] for t in doc["tamanos"]] == [640, 1280, 1920], r.text[:200])
            comprobar("…los tres tamaños van al bucket público",
                      doc and sorted(s3.buckets[PUBLICO]) == sorted(publicas), sorted(s3.buckets[PUBLICO]))
            comprobar("…la copia maestra va solo al bucket privado",
                      doc and list(s3.buckets[PRIVADO]) == [doc["maestra"]["clave"]]
                      and not any("maestra" in k for k in s3.buckets[PUBLICO]), s3.buckets[PRIVADO].keys())
            comprobar("…como WebP con caché larga e inmutable",
                      all(o["tipo"] == "image/webp" and o["cache"] == cache
                          for b in s3.buckets.values() for o in b.values()))
            urls = [u["url"] for u in r.json()["medio"]["tamanos"]] if mid else []
            comprobar("…las direcciones públicas son MEDIA_BASE_URL + la clave de cada tamaño",
                      urls == [f"{R2_FALSO['MEDIA_BASE_URL']}/{k}" for k in publicas], urls)
            comprobar("…la respuesta del panel no menciona la copia maestra",
                      doc and doc["maestra"]["clave"] not in r.text and "maestra" not in r.text)

            r = await c.post(f"/admin/api/medios/{mid}/reemplazo?version=1", content=foto(2000, 1300, color=(64, 65, 66)),
                             headers=h)
            comprobar("R2: reemplazar → claves nuevas en los dos buckets; las anteriores se guardan hasta la limpieza",
                      r.status_code == 200 and len(s3.buckets[PUBLICO]) == 6 and len(s3.buckets[PRIVADO]) == 2,
                      (r.status_code, len(s3.buckets[PUBLICO]), len(s3.buckets[PRIVADO])))
            r1 = await c.post(f"/admin/api/medios/{mid}/papelera", headers=h)
            r2_ = await c.post(f"/admin/api/medios/{mid}/eliminar", headers=h)
            comprobar("R2: borrar del todo elimina los objetos de los dos buckets, también de la versión anterior",
                      r1.status_code == 200 and r2_.status_code == 200 and s3.buckets == {PUBLICO: {}, PRIVADO: {}},
                      (r1.status_code, r2_.status_code, s3.buckets))
            comprobar("…y el documento de la foto", await db.medios.count_documents({"_id": ObjectId(mid)}) == 0)

            # ------------------------------------------ errores al subir
            s3.fallar, s3.fallar_desde, s3.una_vez = error_s3("ServiceUnavailable", 503), 2, True
            antes = await db.medios.count_documents({})
            r = await c.post("/admin/api/medios", content=foto(2000, 1300, color=(67, 68, 69)), headers=h)
            comprobar("R2 falla a mitad de la subida → 503 y no se guarda la foto",
                      r.status_code == 503 and await db.medios.count_documents({}) == antes, r.text[:200])
            comprobar("…y se borran los archivos que alcanzaron a subir", s3.buckets == {PUBLICO: {}, PRIVADO: {}},
                      s3.buckets)
            casos = [
                ("sin conexión", EndpointConnectionError(endpoint_url=endpoint), "No se pudo conectar"),
                ("tiempo de espera agotado", ReadTimeoutError(endpoint_url=endpoint), "No se pudo conectar"),
                ("clave de acceso rechazada (403)", error_s3("InvalidAccessKeyId", 403), "rechazó las credenciales"),
                ("firma inválida (403)", error_s3("SignatureDoesNotMatch", 403), "rechazó las credenciales"),
                ("token sin permiso sobre el bucket (403)", error_s3("AccessDenied", 403), "rechazó las credenciales"),
                ("sin credenciales", NoCredentialsError(), "no tiene credenciales"),
                ("bucket inexistente", error_s3("NoSuchBucket", 404), "no existe"),
                ("R2 no responde (503)", error_s3("ServiceUnavailable", 503), "no pudo responder"),
            ]
            for i, (nombre, excepcion, texto) in enumerate(casos):
                s3.fallar, s3.fallar_desde, s3.una_vez = excepcion, 0, False
                antes = await db.medios.count_documents({})
                r = await c.post("/admin/api/medios", content=foto(700, 500, color=(80 + i, 20, 30)), headers=h)
                detalle = r.json().get("detail", {}) if r.status_code == 503 else {}
                comprobar(f"R2 {nombre}: subir → 503 con un aviso claro",
                          detalle.get("codigo") == "sin_almacenamiento" and texto in detalle.get("mensaje", ""),
                          r.text[:200])
                comprobar(f"…{nombre}: no se guarda nada y el aviso no repite claves ni la respuesta de Cloudflare",
                          await db.medios.count_documents({}) == antes
                          and not any(v in r.text for v in (R2_FALSO["R2_SECRET_ACCESS_KEY"],
                                                            R2_FALSO["R2_ACCESS_KEY_ID"],
                                                            "detalle de Cloudflare", "cuentadeprueba")))
            s3.fallar = None

            # ------------------------------------------ errores al consultar y al borrar
            s3.buckets[PUBLICO][publica] = {"datos": b"", "tipo": "image/webp", "cache": cache}
            sim = almacenamiento.actual()
            comprobar("R2 simulado: consultar un objeto que existe → True y uno que no → False",
                      await sim.existe(publica) and not await sim.existe(maestra, privado=True))
            s3.fallar = error_s3("AccessDenied", 403)
            try:
                await sim.existe(publica)
                consulta = "sin error"
            except almacenamiento.AlmacenamientoNoDisponible as error:
                consulta = str(error)
            comprobar("…con permisos rechazados, consultar informa el error (no dice «no existe»)",
                      "rechazó las credenciales" in consulta, consulta)
            s3.fallar = None
            s3.buckets[PUBLICO].clear()

            r = await c.post("/admin/api/medios", content=foto(2000, 1300, color=(71, 72, 73)), headers=h)
            mid = r.json()["medio"]["id"]
            await c.post(f"/admin/api/medios/{mid}/papelera", headers=h)
            s3.fallar, s3.fallar_desde, s3.una_vez = EndpointConnectionError(endpoint_url=endpoint), 0, False
            s3.llamadas.clear()
            r = await c.post(f"/admin/api/medios/{mid}/eliminar", headers=h)
            doc = await db.medios.find_one({"_id": ObjectId(mid)})
            comprobar("R2 sin conexión al borrar del todo → 503 con aviso (no un error 500)",
                      r.status_code == 503 and r.json()["detail"]["codigo"] == "sin_almacenamiento", r.text[:200])
            comprobar("…la foto queda «borrando» y sus archivos siguen en R2",
                      doc and doc["estado"] == "borrando" and len(s3.buckets[PUBLICO]) == 3 and len(s3.buckets[PRIVADO]) == 1)
            s3.fallar = None
            resultado = await medios.limpiar(medios.ahora() + medios.BORRANDO_REINTENTO + timedelta(minutes=1))
            comprobar("…cuando R2 vuelve, la limpieza automática termina el borrado en los dos buckets",
                      resultado["retomadas"] >= 1 and await db.medios.count_documents({"_id": ObjectId(mid)}) == 0
                      and s3.buckets == {PUBLICO: {}, PRIVADO: {}}, (resultado, s3.buckets))

        comprobar("los registros del servidor dicen qué operación falló y su código",
                  any("guardar falló (InvalidAccessKeyId)" in m for m in registros)
                  and any("borrar falló" in m for m in registros), registros[:3])
        comprobar("…sin claves, firmas, la respuesta de Cloudflare ni el ID de la cuenta",
                  registros and not any(v in m for m in registros for v in (
                      R2_FALSO["R2_SECRET_ACCESS_KEY"], R2_FALSO["R2_ACCESS_KEY_ID"], "detalle de Cloudflare",
                      "cuentadeprueba")))

        # ---------------------------------------------- CSP
        lineas = csp_con_r2()
        origen = re.escape(R2_FALSO["MEDIA_BASE_URL"])
        comprobar("CSP de la tienda con R2: img-src suma el origen de MEDIA_BASE_URL",
                  len(lineas) == 2 and re.search(rf"img-src [^;]*{origen}(;| )", lineas[0]), lineas)
        comprobar("CSP del panel con R2: img-src suma el mismo origen",
                  len(lineas) == 2 and re.search(rf"img-src [^;]*{origen}(;| )", lineas[1]), lineas)
        comprobar("…sin R2 (almacenamiento local), la CSP no suma ningún origen externo de fotos",
                  "ejemplo.invalid" not in aplicacion.CSP_TIENDA
                  and "ejemplo.invalid" not in aplicacion.CABECERAS_PANEL["Content-Security-Policy"])
    finally:
        for k, v in originales.items():
            setattr(config, k, v)
        almacenamiento.usar(None)
        logging.getLogger("arzu.almacenamiento").removeHandler(captura)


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

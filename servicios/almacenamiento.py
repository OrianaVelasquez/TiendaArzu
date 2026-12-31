"""Dónde se guardan los archivos de las fotos (etapa C).

Una sola interfaz con dos versiones intercambiables:

- Local: una carpeta en disco (MEDIA_LOCAL_DIR). Para desarrollo y pruebas.
  En producción NO se permite: el disco de Render se borra en cada
  despliegue y las fotos se perderían.
- R2: Cloudflare R2, con la API de S3 (boto3). Preparado pero sin conectar:
  boto3 todavía no está instalado ni hay buckets. Ver docs/imagenes.md.

Cada archivo es "público" (las fotos optimizadas que ve la tienda) o
"privado" (la copia maestra, que nunca se sirve). En local son dos
subcarpetas; en R2, dos buckets distintos, cada uno con su propio token.

Las claves las arma servicios.medios y nunca incluyen el nombre original del
archivo. Un archivo guardado no se sobrescribe: reemplazar una foto genera
claves nuevas, por eso el caché largo es seguro.
"""

import re
from pathlib import Path

from starlette.concurrency import run_in_threadpool

import config

# entorno/tienda/año/mes/id/versión-ancho.webp (o versión-maestra.webp)
CLAVE_VALIDA = re.compile(r"^[a-z0-9_-]{1,20}/[a-z0-9_-]{1,40}/\d{4}/\d{2}/[0-9a-f]{24}/v\d{1,4}-(?:\d{2,5}|maestra)\.webp$")


class AlmacenamientoNoDisponible(Exception):
    """No se puede guardar nada: el mensaje explica por qué."""


class Almacenamiento:
    nombre = "base"

    def disponible(self) -> tuple[bool, str | None]:
        """(True, None) o (False, mensaje para mostrar en el panel)."""
        raise NotImplementedError

    async def guardar(self, clave: str, datos: bytes, *, privado: bool = False) -> None:
        raise NotImplementedError

    async def borrar(self, clave: str, *, privado: bool = False) -> None:
        """Borrar algo que ya no existe no es un error (se puede reintentar)."""
        raise NotImplementedError

    async def existe(self, clave: str, *, privado: bool = False) -> bool:
        raise NotImplementedError

    def url(self, clave: str) -> str:
        """Dirección pública de un archivo público."""
        raise NotImplementedError

    def origen_publico(self) -> str | None:
        """Origen (esquema + dominio) de las fotos, para la CSP. None = el mismo sitio."""
        return None


def _validar(clave: str) -> None:
    if not CLAVE_VALIDA.match(clave):
        raise ValueError("Clave de archivo inválida")


class Local(Almacenamiento):
    """Carpeta en disco: <raiz>/publico/... se sirve en /media/...; <raiz>/privado/... nunca."""

    nombre = "local"

    def __init__(self, raiz: str | Path):
        self.raiz = Path(raiz).resolve()

    def disponible(self) -> tuple[bool, str | None]:
        if config.EN_PRODUCCION:
            return False, ("En el sitio publicado las fotos se guardan en Cloudflare R2, que todavía no está "
                           "conectado. Por ahora no se pueden subir imágenes.")
        return True, None

    def ruta(self, clave: str, *, privado: bool = False) -> Path:
        _validar(clave)
        base = self.raiz / ("privado" if privado else "publico")
        ruta = (base / clave).resolve()
        if not ruta.is_relative_to(base):      # defensa extra contra ../
            raise ValueError("Clave de archivo inválida")
        return ruta

    async def guardar(self, clave: str, datos: bytes, *, privado: bool = False) -> None:
        ok, motivo = self.disponible()
        if not ok:
            raise AlmacenamientoNoDisponible(motivo)
        ruta = self.ruta(clave, privado=privado)

        def escribir():
            ruta.parent.mkdir(parents=True, exist_ok=True)
            temporal = ruta.with_suffix(".parcial")
            temporal.write_bytes(datos)
            temporal.replace(ruta)             # nunca queda un archivo a medio escribir
        await run_in_threadpool(escribir)

    async def borrar(self, clave: str, *, privado: bool = False) -> None:
        ruta = self.ruta(clave, privado=privado)
        await run_in_threadpool(lambda: ruta.unlink(missing_ok=True))

    async def existe(self, clave: str, *, privado: bool = False) -> bool:
        ruta = self.ruta(clave, privado=privado)
        return await run_in_threadpool(ruta.is_file)

    def url(self, clave: str) -> str:
        _validar(clave)
        return f"/media/{clave}"


class R2(Almacenamiento):
    """Cloudflare R2 (API compatible con S3). PREPARADO, SIN CONECTAR.

    Para conectarlo (cuando exista R2): instalar boto3, crear los dos buckets
    y un token por bucket, y completar las variables R2_* y MEDIA_BASE_URL.
    Hasta entonces disponible() devuelve False con un aviso y nada se sube.
    Este código no se probó contra R2 real: hay que probarlo en el bucket de
    prueba antes de usarlo en producción.
    """

    nombre = "r2"

    def __init__(self):
        self._clientes = None

    def _falta(self) -> str | None:
        try:
            import boto3  # noqa: F401
        except ImportError:
            return "Cloudflare R2 todavía no está conectado (falta instalar su biblioteca)."
        variables = {"R2_ACCOUNT_ID": config.R2_ACCOUNT_ID, "R2_ACCESS_KEY_ID": config.R2_ACCESS_KEY_ID,
                     "R2_SECRET_ACCESS_KEY": config.R2_SECRET_ACCESS_KEY, "R2_BUCKET": config.R2_BUCKET,
                     "R2_BUCKET_PRIVADO": config.R2_BUCKET_PRIVADO, "MEDIA_BASE_URL": config.MEDIA_BASE_URL}
        faltan = [nombre for nombre, valor in variables.items() if not valor]
        if faltan:
            return "Cloudflare R2 todavía no está conectado (falta su configuración)."
        if not config.MEDIA_BASE_URL.startswith("https://"):
            return "La dirección pública de las fotos (MEDIA_BASE_URL) tiene que empezar con https://."
        return None

    def disponible(self) -> tuple[bool, str | None]:
        falta = self._falta()
        if falta:
            return False, f"{falta} Por ahora no se pueden subir imágenes."
        return True, None

    def _cliente(self):
        if self._clientes is None:
            import boto3
            self._clientes = boto3.client(
                "s3", endpoint_url=f"https://{config.R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
                aws_access_key_id=config.R2_ACCESS_KEY_ID, aws_secret_access_key=config.R2_SECRET_ACCESS_KEY,
                region_name="auto")
        return self._clientes

    @staticmethod
    def _bucket(privado: bool) -> str:
        return config.R2_BUCKET_PRIVADO if privado else config.R2_BUCKET

    async def guardar(self, clave: str, datos: bytes, *, privado: bool = False) -> None:
        ok, motivo = self.disponible()
        if not ok:
            raise AlmacenamientoNoDisponible(motivo)
        _validar(clave)
        cliente = self._cliente()
        await run_in_threadpool(lambda: cliente.put_object(
            Bucket=self._bucket(privado), Key=clave, Body=datos, ContentType="image/webp",
            CacheControl="public, max-age=31536000, immutable"))

    async def borrar(self, clave: str, *, privado: bool = False) -> None:
        _validar(clave)
        cliente = self._cliente()
        # S3/R2 responde bien aunque el objeto ya no exista
        await run_in_threadpool(lambda: cliente.delete_object(Bucket=self._bucket(privado), Key=clave))

    async def existe(self, clave: str, *, privado: bool = False) -> bool:
        _validar(clave)
        cliente = self._cliente()

        def consultar():
            try:
                cliente.head_object(Bucket=self._bucket(privado), Key=clave)
                return True
            except Exception:
                return False
        return await run_in_threadpool(consultar)

    def url(self, clave: str) -> str:
        _validar(clave)
        return f"{config.MEDIA_BASE_URL}/{clave}"

    def origen_publico(self) -> str | None:
        return config.MEDIA_BASE_URL or None


class Ninguno(Local):
    """ALMACENAMIENTO con un valor desconocido: no se guarda nada."""

    nombre = "ninguno"

    def disponible(self) -> tuple[bool, str | None]:
        return False, "El almacenamiento de imágenes no está bien configurado. Por ahora no se pueden subir imágenes."


_actual: Almacenamiento | None = None


def actual() -> Almacenamiento:
    """El almacenamiento configurado (ALMACENAMIENTO)."""
    global _actual
    if _actual is None:
        if config.ALMACENAMIENTO == "r2":
            _actual = R2()
        elif config.ALMACENAMIENTO == "local":
            _actual = Local(config.MEDIA_LOCAL_DIR)
        else:
            _actual = Ninguno(config.MEDIA_LOCAL_DIR)
    return _actual


def usar(almacenamiento: Almacenamiento | None) -> None:
    """Cambia el almacenamiento en uso (solo para pruebas)."""
    global _actual
    _actual = almacenamiento

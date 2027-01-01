"""Dónde se guardan los archivos de las fotos (etapa C).

Una sola interfaz con dos versiones intercambiables:

- Local: una carpeta en disco (MEDIA_LOCAL_DIR). Para desarrollo y pruebas.
  En producción NO se permite: el disco de Render se borra en cada
  despliegue y las fotos se perderían.
- R2: Cloudflare R2, con la API de S3 (boto3). Probado con un cliente S3
  simulado; falta probarlo contra R2 real en staging. Ver docs/imagenes.md.

Cada archivo es "público" (las fotos optimizadas que ve la tienda) o
"privado" (la copia maestra, que nunca se sirve). En local son dos
subcarpetas; en R2, dos buckets distintos a los que se accede con un solo
token (R2_ACCESS_KEY_ID y R2_SECRET_ACCESS_KEY), que necesita permiso de
lectura y escritura sobre los dos.

Las claves las arma servicios.medios y nunca incluyen el nombre original del
archivo. Un archivo guardado no se sobrescribe: reemplazar una foto genera
claves nuevas, por eso el caché largo es seguro.
"""

import logging
import re
from pathlib import Path

from starlette.concurrency import run_in_threadpool

import config

log = logging.getLogger("arzu.almacenamiento")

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
    """Cloudflare R2 (API compatible con S3).

    Necesita los dos buckets (público y privado), un token con lectura y
    escritura sobre ambos, y las variables R2_* y MEDIA_BASE_URL. Mientras
    falte algo, disponible() devuelve False con un aviso y nada se sube.
    disponible() no se conecta: los errores de conexión o de credenciales
    aparecen al guardar o borrar, como AlmacenamientoNoDisponible con un
    mensaje propio (nunca con claves ni la respuesta de Cloudflare).
    Probado con un cliente S3 simulado: falta probarlo contra R2 real en el
    bucket de staging antes de usarlo en producción.
    """

    nombre = "r2"
    # Tiempos cortos: la subida la espera el panel; reintentos del modo estándar
    CONECTAR_SEGUNDOS = 5
    LEER_SEGUNDOS = 30
    INTENTOS = 3          # en total, contando el primero

    def __init__(self, cliente=None):
        self._clientes = cliente   # cliente S3 ya armado (pruebas)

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
            from botocore.config import Config
            self._clientes = boto3.client(
                "s3", endpoint_url=f"https://{config.R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
                aws_access_key_id=config.R2_ACCESS_KEY_ID, aws_secret_access_key=config.R2_SECRET_ACCESS_KEY,
                region_name="auto",
                config=Config(connect_timeout=self.CONECTAR_SEGUNDOS, read_timeout=self.LEER_SEGUNDOS,
                              retries={"total_max_attempts": self.INTENTOS, "mode": "standard"},
                              # Sumas de verificación solo cuando la operación las exige:
                              # no depender de los valores por defecto de boto3 con un
                              # servicio compatible con S3 que no es AWS
                              request_checksum_calculation="when_required",
                              response_checksum_validation="when_required"))
        return self._clientes

    @staticmethod
    def _bucket(privado: bool) -> str:
        return config.R2_BUCKET_PRIVADO if privado else config.R2_BUCKET

    @staticmethod
    def _traducir(error: Exception, operacion: str) -> AlmacenamientoNoDisponible:
        """Error de boto3 → mensaje corto para el panel. En el registro queda
        solo la operación y el código: nunca claves, firmas ni la respuesta."""
        from botocore.exceptions import (ClientError, ConnectionClosedError, ConnectionError as ErrorDeConexion,
                                         NoCredentialsError, PartialCredentialsError, ReadTimeoutError)
        if isinstance(error, (NoCredentialsError, PartialCredentialsError)):
            codigo, mensaje = "sin_credenciales", "Cloudflare R2 no tiene credenciales configuradas."
        elif isinstance(error, (ErrorDeConexion, ReadTimeoutError, ConnectionClosedError)):
            codigo, mensaje = "conexion", "No se pudo conectar con Cloudflare R2. Probá de nuevo en unos minutos."
        elif isinstance(error, ClientError):
            codigo = str(error.response.get("Error", {}).get("Code") or "desconocido")[:40]
            estado = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if codigo in ("InvalidAccessKeyId", "SignatureDoesNotMatch", "AccessDenied", "Unauthorized") \
                    or estado in (401, 403):
                mensaje = "Cloudflare R2 rechazó las credenciales o el token no tiene permiso sobre el bucket."
            elif codigo == "NoSuchBucket":
                mensaje = "El bucket configurado no existe en Cloudflare R2."
            elif estado == 429 or (isinstance(estado, int) and estado >= 500):
                mensaje = "Cloudflare R2 no pudo responder ahora. Probá de nuevo en unos minutos."
            else:
                mensaje = f"Cloudflare R2 rechazó la operación (código {estado or codigo})."
        else:
            codigo, mensaje = type(error).__name__[:40], "Error inesperado al usar Cloudflare R2."
        log.warning("Cloudflare R2: %s falló (%s)", operacion, codigo)
        return AlmacenamientoNoDisponible(mensaje)

    async def _llamar(self, operacion: str, funcion):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            return await run_in_threadpool(funcion)
        except (BotoCoreError, ClientError) as error:
            raise self._traducir(error, operacion) from None

    async def guardar(self, clave: str, datos: bytes, *, privado: bool = False) -> None:
        ok, motivo = self.disponible()
        if not ok:
            raise AlmacenamientoNoDisponible(motivo)
        _validar(clave)
        cliente = self._cliente()
        await self._llamar("guardar", lambda: cliente.put_object(
            Bucket=self._bucket(privado), Key=clave, Body=datos, ContentType="image/webp",
            CacheControl="public, max-age=31536000, immutable"))

    async def borrar(self, clave: str, *, privado: bool = False) -> None:
        _validar(clave)
        cliente = self._cliente()
        # S3/R2 responde bien aunque el objeto ya no exista
        await self._llamar("borrar", lambda: cliente.delete_object(Bucket=self._bucket(privado), Key=clave))

    async def existe(self, clave: str, *, privado: bool = False) -> bool:
        """False solo si el objeto no existe; un error de conexión o de permisos se informa."""
        from botocore.exceptions import ClientError
        _validar(clave)
        cliente = self._cliente()

        def consultar():
            try:
                cliente.head_object(Bucket=self._bucket(privado), Key=clave)
                return True
            except ClientError as error:
                codigo = str(error.response.get("Error", {}).get("Code") or "")
                if codigo in ("404", "NoSuchKey", "NotFound"):
                    return False
                raise
        return await self._llamar("consultar", consultar)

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

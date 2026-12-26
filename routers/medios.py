"""Sirve las fotos del almacenamiento LOCAL en /media/... (solo desarrollo).

Con R2 las fotos se sirven desde su propio dominio (MEDIA_BASE_URL) y esta
ruta responde 404. Nunca entrega las copias maestras (carpeta privada) ni
nada fuera de la carpeta pública: la clave se valida con el mismo patrón con
el que se guardó.
"""

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from servicios import almacenamiento

router = APIRouter(prefix="/media", include_in_schema=False)


@router.get("/{clave:path}")
async def foto(clave: str):
    destino = almacenamiento.actual()
    if not isinstance(destino, almacenamiento.Local) or isinstance(destino, almacenamiento.Ninguno):
        raise HTTPException(status_code=404)
    if not almacenamiento.CLAVE_VALIDA.match(clave) or clave.endswith("-maestra.webp"):
        raise HTTPException(status_code=404)
    ruta = destino.ruta(clave)
    if not ruta.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(ruta, media_type="image/webp", headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })

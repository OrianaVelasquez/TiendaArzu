"""Importa las fotos de marca actuales a la biblioteca de imágenes (etapa C).

PREPARADO PARA LA ETAPA F: todavía no se ejecuta. Las fotos de static/fotos/
siguen usándose tal cual en la tienda; este script solo las COPIA a la
biblioteca (las lee, nunca las modifica, mueve ni borra).

Por defecto no cambia nada: muestra qué importaría. Para importar de verdad
hace falta --aplicar, y para tocar la base configurada como real (mi_tienda)
además --base-real. Necesita un almacenamiento disponible: en producción,
Cloudflare R2 conectado.

    .venv/Scripts/python.exe herramientas/importar_fotos.py                 # solo muestra
    .venv/Scripts/python.exe herramientas/importar_fotos.py --aplicar       # importa
    .venv/Scripts/python.exe herramientas/importar_fotos.py --carpeta "otra/carpeta"

De cada foto se toma la versión más grande que haya (por ejemplo
cat-aros-1280.webp antes que cat-aros-640.webp). Las que ya estén en la
biblioteca (mismo archivo) no se duplican. Cada importación queda en la
auditoría con el usuario "importacion".
"""

import argparse
import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import db  # noqa: E402
from herramientas.destino import confirmar_destino, mostrar_destino  # noqa: E402
from servicios import medios  # noqa: E402

EXTENSIONES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
SUFIJO_ANCHO = re.compile(r"^(?P<base>.+?)-(?P<ancho>\d{2,5})$")
USUARIO = "importacion"


def elegir(carpeta: Path) -> list[Path]:
    """Una foto por nombre base, la de mayor ancho según su sufijo (o la única)."""
    mejores: dict[str, tuple[int, Path]] = {}
    for ruta in sorted(carpeta.iterdir()):
        if not ruta.is_file() or ruta.suffix.lower() not in EXTENSIONES:
            continue
        coincide = SUFIJO_ANCHO.match(ruta.stem)
        base, ancho = (coincide["base"], int(coincide["ancho"])) if coincide else (ruta.stem, 0)
        if base not in mejores or ancho > mejores[base][0]:
            mejores[base] = (ancho, ruta)
    return [ruta for _, ruta in sorted(mejores.values(), key=lambda x: x[1].name)]


async def importar(carpeta: Path, aplicar: bool) -> dict:
    fotos = elegir(carpeta)
    resultado = {"encontradas": len(fotos), "nuevas": 0, "ya_estaban": 0, "con_problemas": 0, "detalle": []}
    if aplicar:
        ok, motivo = medios.disponible()
        if not ok:
            raise SystemExit(f"No se puede importar: {motivo}")
        await medios.asegurar_indices()
    for ruta in fotos:
        nombre = SUFIJO_ANCHO.sub(r"\g<base>", ruta.stem)
        if not aplicar:
            resultado["detalle"].append((ruta.name, "se importaría"))
            continue
        try:
            _, nueva = await medios.subir(ruta.read_bytes(), nombre, usuario=USUARIO, origen="sistema")
        except (medios.ImagenInvalida, medios.MedioError) as error:
            resultado["con_problemas"] += 1
            resultado["detalle"].append((ruta.name, f"no se importó: {error}"))
            continue
        resultado["nuevas" if nueva else "ya_estaban"] += 1
        resultado["detalle"].append((ruta.name, "importada" if nueva else "ya estaba"))
    return resultado


def main() -> None:
    parser = argparse.ArgumentParser(description="Importa fotos a la biblioteca de imágenes del panel.")
    parser.add_argument("--carpeta", default="static/fotos", help="carpeta de origen (por defecto static/fotos)")
    parser.add_argument("--aplicar", action="store_true", help="importar de verdad (sin esto solo muestra)")
    parser.add_argument("--base-real", action="store_true", help="permitir importar en la base mi_tienda")
    argumentos = parser.parse_args()

    carpeta = Path(argumentos.carpeta)
    if not carpeta.is_dir():
        raise SystemExit(f"No existe la carpeta {carpeta}")
    if argumentos.aplicar and db.name == "mi_tienda" and not argumentos.base_real:
        raise SystemExit("La base configurada es la real (mi_tienda). Para importar ahí agregá --base-real.")
    if argumentos.aplicar:
        if not confirmar_destino(db.name, f"importar las fotos de {carpeta} a la biblioteca (ESCRIBE)"):
            raise SystemExit(1)
    else:
        mostrar_destino(db.name, f"solo mostrar qué fotos de {carpeta} se importarían (no escribe nada)")

    resultado = asyncio.run(importar(carpeta, argumentos.aplicar))
    print(f"Base: {db.name} | carpeta: {carpeta} | {'IMPORTANDO' if argumentos.aplicar else 'solo muestra, no cambia nada'}")
    for nombre, estado in resultado["detalle"]:
        print(f"  {nombre}: {estado}")
    print(f"Fotos: {resultado['encontradas']}; nuevas: {resultado['nuevas']}; ya estaban: {resultado['ya_estaban']}; "
          f"con problemas: {resultado['con_problemas']}")


if __name__ == "__main__":
    main()

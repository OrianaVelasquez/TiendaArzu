"""Migra los pedidos anteriores al esquema nuevo (versión 2), sin perder datos.

Uso, desde la carpeta del proyecto:
    .venv/Scripts/python.exe herramientas/migrar_pedidos.py            # sólo muestra qué haría
    .venv/Scripts/python.exe herramientas/migrar_pedidos.py --aplicar  # respalda y migra

Qué hace con cada pedido que todavía no tiene `version_esquema`:
- Sólo AGREGA campos ($set). No borra ni reemplaza nombre, telefono, items,
  total ni estado originales (el estado original queda en `estado_anterior`).
- numero: ARZ-000001, ARZ-000002... en orden de creación.
- creado: la fecha de creación que guarda el propio _id de MongoDB.
- comprador: {nombre, telefono} copiados del pedido.
- estado "pendiente" → "pendiente_pago". Otros valores se informan y no se tocan.
- stock_estado "sin_reserva": estos pedidos nunca descontaron stock, así que
  cancelarlos o pagarlos NO mueve el stock, y no vencen solos.
- items: se agrega `nombre` si el producto todavía existe. `precio_unitario`
  queda vacío: el sistema anterior no guardaba el precio por ítem.
- historial: un primer registro que indica que el pedido fue migrado.

Antes de aplicar, guarda una copia completa de la colección en respaldos/
(carpeta ignorada por Git: contiene datos personales).
Se puede ejecutar más de una vez: los pedidos ya migrados se saltean.
"""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bson import ObjectId, json_util  # noqa: E402

from database import db  # noqa: E402
from herramientas.destino import confirmar_destino, mostrar_destino  # noqa: E402
from servicios.pedidos import VERSION_ESQUEMA, asegurar_indices, siguiente_numero  # noqa: E402

MAPA_ESTADOS = {"pendiente": "pendiente_pago"}
CARPETA_RESPALDOS = Path(__file__).resolve().parent.parent / "respaldos"


async def respaldar() -> Path:
    CARPETA_RESPALDOS.mkdir(exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    destino = CARPETA_RESPALDOS / f"pedidos-{db.name}-{marca}.json"
    documentos = await db.pedidos.find().to_list()
    destino.write_text(json_util.dumps(documentos, indent=1, ensure_ascii=False), encoding="utf-8")
    return destino


async def migrar(aplicar: bool) -> dict:
    pendientes = await db.pedidos.find({"version_esquema": {"$exists": False}}).sort("_id", 1).to_list()
    resumen = {"total_pedidos": await db.pedidos.count_documents({}),
               "a_migrar": len(pendientes), "migrados": 0, "estados_sin_mapa": {}}
    if not pendientes:
        return resumen
    if aplicar:
        await asegurar_indices()
        resumen["respaldo"] = str(await respaldar())

    ahora = datetime.now(timezone.utc)
    for p in pendientes:
        original = p.get("estado")
        nuevo = MAPA_ESTADOS.get(original)
        if nuevo is None:
            resumen["estados_sin_mapa"][str(original)] = resumen["estados_sin_mapa"].get(str(original), 0) + 1
            nuevo = original
        creado = p["_id"].generation_time
        items = []
        for it in p.get("items", []):
            item = dict(it)
            producto = (await db.productos.find_one({"_id": ObjectId(it["producto_id"])}, {"nombre": 1})
                        if ObjectId.is_valid(it.get("producto_id", "")) else None)
            item.setdefault("nombre", producto.get("nombre") if producto else None)
            item.setdefault("precio_unitario", None)
            items.append(item)
        if not aplicar:
            continue
        cambios = {
            "version_esquema": VERSION_ESQUEMA,
            "numero": await siguiente_numero(),
            "creado": creado,
            "actualizado": ahora,
            "comprador": {"nombre": p.get("nombre"), "telefono": p.get("telefono"), "email": None, "dni": None},
            "estado": nuevo,
            "estado_anterior": original,
            "stock_estado": "sin_reserva",
            "reserva_vence": None,
            "items": items,
            "historial": [{"estado": nuevo, "fecha": creado, "origen": "migracion",
                           "motivo": "Pedido anterior al sistema de estados (migrado). No reservó stock."}],
            "origen": "carrito",
        }
        r = await db.pedidos.update_one({"_id": p["_id"], "version_esquema": {"$exists": False}},
                                        {"$set": cambios})
        resumen["migrados"] += r.modified_count
    return resumen


def principal(argumentos: list[str], *, entrada=None, salida=None) -> int:
    """Muestra el destino; con --aplicar (escribe) exige confirmar si es la base real."""
    aplicar = "--aplicar" in argumentos
    accion = ("migrar los pedidos (respalda y ESCRIBE)" if aplicar
              else "solo mostrar qué se migraría (no escribe nada)")
    if aplicar:
        if not confirmar_destino(db.name, accion, entrada=entrada, salida=salida):
            return 1
    else:
        mostrar_destino(db.name, accion, salida=salida)   # solo lee: se muestra, sin pedir confirmación
    (salida or print)(str(asyncio.run(migrar(aplicar))))
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))

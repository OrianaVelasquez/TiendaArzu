# config.py: valores configurables por variables de entorno (ver .env.example).
import os
from dotenv import load_dotenv

load_dotenv()


def _entero(nombre: str, por_defecto: int) -> int:
    valor = os.environ.get(nombre, "").strip()
    return int(valor) if valor.isdigit() and int(valor) > 0 else por_defecto


# Minutos que se reserva el stock de un pedido sin pagar.
# 2880 = 48 horas: hoy el pago se coordina a mano por teléfono, así que una
# reserva corta liberaría stock de pedidos reales. Con el checkout y el pago
# automático (etapas 2 y 4) conviene bajarlo, por ejemplo a 30.
RESERVA_MINUTOS = _entero("RESERVA_MINUTOS", 2880)

# Cada cuántos segundos se buscan reservas vencidas para liberar su stock.
INTERVALO_LIMPIEZA_SEGUNDOS = _entero("INTERVALO_LIMPIEZA_SEGUNDOS", 60)

# Prefijo del número legible de pedido: ARZ-000001
PREFIJO_PEDIDO = "ARZ"

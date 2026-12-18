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

# ---------------------------------------------------------------- Panel
# Identificador de la tienda. Todo documento nuevo del panel lo lleva, para
# poder sumar más tiendas en el futuro sin migrar datos.
TIENDA_ID = os.environ.get("TIENDA_ID", "").strip() or "arzu"

# Sesión del panel: vence a las SESION_HORAS de iniciada, o antes si pasa
# SESION_INACTIVIDAD_MINUTOS sin usar el panel.
SESION_HORAS = _entero("SESION_HORAS", 12)
SESION_INACTIVIDAD_MINUTOS = _entero("SESION_INACTIVIDAD_MINUTOS", 120)

# Cookie de sesión. Secure (solo HTTPS) salvo que COOKIE_SEGURA=0; los
# navegadores aceptan cookies Secure en http://localhost, así que en desarrollo
# local no hace falta apagarla.
COOKIE_SESION = "arzu_panel"
COOKIE_SEGURA = os.environ.get("COOKIE_SEGURA", "1").strip() != "0"

# Límite de intentos de ingreso (panel y /auth/login comparten el contador).
LOGIN_INTENTOS_USUARIO = _entero("LOGIN_INTENTOS_USUARIO", 5)    # por usuario
LOGIN_INTENTOS_IP = _entero("LOGIN_INTENTOS_IP", 20)             # por dirección IP
LOGIN_VENTANA_MINUTOS = _entero("LOGIN_VENTANA_MINUTOS", 15)     # se cuentan los fallos de este período

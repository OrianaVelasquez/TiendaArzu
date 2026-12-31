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

# Límite de pedidos nuevos por dirección IP (checkout). Los contadores viven en
# MongoDB: valen para todos los procesos y sobreviven a los reinicios. Los
# reintentos de la misma compra (misma Idempotency-Key) no cuentan.
PEDIDOS_POR_IP_15_MIN = _entero("PEDIDOS_POR_IP_15_MIN", 10)
PEDIDOS_POR_IP_DIA = _entero("PEDIDOS_POR_IP_DIA", 30)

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

# ------------------------------------------------- Panel: pedidos (etapa B)
# Una reserva de stock aparece como "por vencer" cuando le quedan menos de
# estas horas. Con la reserva de 48 h, 12 h deja medio día para cobrar.
RESERVA_AVISO_HORAS = _entero("RESERVA_AVISO_HORAS", 12)

# Stock bajo: productos con esta cantidad o menos (y más de cero).
# Las piezas son hechas a mano y se hacen pocas de cada una.
STOCK_BAJO = _entero("STOCK_BAJO", 2)

# ------------------------------------------------------- Panel: imágenes (etapa C)
# Entorno: "produccion" en el sitio publicado. En Render se detecta solo
# (Render define la variable RENDER); ENTORNO lo fuerza en cualquier hosting.
ENTORNO = (os.environ.get("ENTORNO", "").strip().lower()
           or ("produccion" if os.environ.get("RENDER") else "desarrollo"))
EN_PRODUCCION = ENTORNO == "produccion"

# Dónde se guardan las fotos subidas desde el panel:
#   local → carpeta MEDIA_LOCAL_DIR (solo desarrollo y pruebas; en producción
#           se niega a funcionar, porque el disco de Render se borra en cada
#           despliegue y las fotos se perderían)
#   r2    → Cloudflare R2 (todavía no conectado: ver docs/imagenes.md)
# Sin valor: local en desarrollo, r2 en producción.
ALMACENAMIENTO = (os.environ.get("ALMACENAMIENTO", "").strip().lower()
                  or ("r2" if EN_PRODUCCION else "local"))
MEDIA_LOCAL_DIR = os.environ.get("MEDIA_LOCAL_DIR", "").strip() or "media_local"

# Cloudflare R2 (etapa futura). Dos buckets: el público con las fotos
# optimizadas y uno privado con las copias maestras. Nada de esto se usa
# mientras ALMACENAMIENTO no sea "r2".
R2_ACCOUNT_ID = os.environ.get("R2_ACCOUNT_ID", "").strip()
R2_ACCESS_KEY_ID = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
R2_BUCKET = os.environ.get("R2_BUCKET", "").strip()
R2_BUCKET_PRIVADO = os.environ.get("R2_BUCKET_PRIVADO", "").strip()
# Dirección pública de las fotos (por ejemplo https://media.tudominio.com.ar)
MEDIA_BASE_URL = os.environ.get("MEDIA_BASE_URL", "").strip().rstrip("/")

# Límites de las fotos
IMAGEN_MAX_MB = _entero("IMAGEN_MAX_MB", 10)              # por archivo
IMAGEN_LOTE = _entero("IMAGEN_LOTE", 10)                  # fotos por tanda
IMAGEN_MAX_MEGAPIXELES = _entero("IMAGEN_MAX_MEGAPIXELES", 40)
SUBIDAS_POR_HORA = _entero("SUBIDAS_POR_HORA", 120)       # por cuenta y por IP
PAPELERA_DIAS = _entero("PAPELERA_DIAS", 30)              # después se borran del todo

# ------------------------------------- Entregas y correo (etapa E)
# Costo fijo del envío en moto dentro de Circunvalación (Córdoba capital), en
# pesos enteros. Sin valor (o con un valor que no es un número entero mayor que
# cero), la moto queda "a cotizar": la tienda nunca inventa un precio.
COSTO_ENVIO_MOTO = _entero("COSTO_ENVIO_MOTO", 0) or None

# Dirección pública del sitio, para el enlace al pedido en el correo de la
# tienda (por ejemplo https://arzu.com.ar). Sin valor, el correo muestra solo
# la ruta del panel.
SITIO_URL = os.environ.get("SITIO_URL", "").strip().rstrip("/")

# Correos automáticos (ver docs/correo.md):
#   gmail      → Gmail API por HTTPS con OAuth2. Necesita las cuatro variables
#                GMAIL_* y CORREO_REMITENTE; si falta alguna, no se conecta.
#   simulado   → no sale nada: cada correo se guarda como archivo .eml en
#                CORREO_LOCAL_DIR para revisarlo (desarrollo y pruebas).
#   desactivado→ no se genera nada; el pedido queda con el correo "sin enviar".
# Sin valor: simulado en desarrollo; en producción, gmail si están las
# credenciales y desactivado si no.
CORREO_MODO = os.environ.get("CORREO_MODO", "").strip().lower()
CORREO_LOCAL_DIR = os.environ.get("CORREO_LOCAL_DIR", "").strip() or "correo_local"
# Cuenta de Gmail de la tienda: envía los correos y recibe las respuestas
CORREO_REMITENTE = os.environ.get("CORREO_REMITENTE", "").strip()
CORREO_NOMBRE = os.environ.get("CORREO_NOMBRE", "").strip() or "Arzú"
# A dónde llega el aviso de cada pedido nuevo (por defecto, la misma cuenta)
CORREO_TIENDA = os.environ.get("CORREO_TIENDA", "").strip() or CORREO_REMITENTE
# OAuth2 de Google (solo en el servidor, nunca en Git ni en el navegador)
GMAIL_CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID", "").strip()
GMAIL_CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET", "").strip()
GMAIL_REFRESH_TOKEN = os.environ.get("GMAIL_REFRESH_TOKEN", "").strip()

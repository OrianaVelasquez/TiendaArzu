# database.py
import os #permite interactuar con el so y acceder a las variables de entorno
from urllib.parse import parse_qs, urlsplit
from dotenv import load_dotenv #lee un archivo .env y carga las variables que encuentre allí para que python puede utilizarlas
#ej: podria tener la url de mongo en .env y no lo pongo directamente en este archivo
from pymongo import AsyncMongoClient
#pymongo: permite conectar python con MongoDB
#MongoClient: cliente que permite comunicarse con mongoDB
#AsyncMongoCliente: versión asíncrona del cliente

load_dotenv() #ejecuta la función que importamos anteriormente, busca el archivo .env y carga sus variables


class BaseNoConfigurada(RuntimeError):
    """Falta MONGODB_DB: la aplicación no arranca antes que elegir una base sola."""


def nombre_base(entorno=os.environ) -> str:
    """El nombre de la base de datos, que tiene que estar escrito en MONGODB_DB.

    No hay valor por defecto en ningún entorno: si falta (o está vacía), se
    detiene el arranque con un error claro. Así nunca se usa la base real
    (mi_tienda) por accidente, ni en Render ni en una computadora.
    """
    nombre = (entorno.get("MONGODB_DB") or "").strip()
    if not nombre:
        raise BaseNoConfigurada(
            "Falta la variable MONGODB_DB: la tienda no elige una base de datos por su cuenta. "
            "Definila en el archivo .env (en tu computadora) o en las variables de entorno del "
            "servicio (en Render), por ejemplo MONGODB_DB=arzu_staging.")
    return nombre


# Cuánto se espera a MongoDB antes de darse por vencido. El valor de fábrica de
# pymongo es 30 s: con Atlas caído, cada página tardaba eso en mostrar el
# contenido por defecto. Una conexión nueva a Atlas tarda alrededor de 1 s y los
# cambios de servidor por mantenimiento 1-2 s, así que 5 s alcanzan sin cortar
# antes de tiempo. Se puede cambiar con MONGODB_ESPERA_MS (opcional). Si la URL
# ya trae serverSelectionTimeoutMS o connectTimeoutMS, manda la URL.
ESPERA_POR_DEFECTO_MS = 5000


def opciones_cliente(url: str, entorno=os.environ) -> dict:
    texto = (entorno.get("MONGODB_ESPERA_MS") or "").strip()
    try:
        espera = int(texto) if texto else ESPERA_POR_DEFECTO_MS
    except ValueError:
        raise ValueError(f"MONGODB_ESPERA_MS tiene que ser un número de milisegundos (por ejemplo 5000), no {texto!r}.")
    if not 1000 <= espera <= 60000:
        raise ValueError("MONGODB_ESPERA_MS tiene que estar entre 1000 y 60000 milisegundos.")
    en_url = {clave.lower() for clave in parse_qs(urlsplit(url).query)}
    opciones = {"tz_aware": True}
    for nombre in ("serverSelectionTimeoutMS", "connectTimeoutMS"):
        if nombre.lower() not in en_url:
            opciones[nombre] = espera
    return opciones


NOMBRE_BASE = nombre_base()   # antes de conectarse: sin nombre, no se crea ni el cliente
client = AsyncMongoClient(os.environ["MONGODB_URL"], **opciones_cliente(os.environ["MONGODB_URL"]))  # el link que te da Atlas
# tz_aware=True: las fechas se leen con zona horaria (UTC), igual que se guardan
#client: nombre var donde estará cliente
#asyncMongoClient: crea al cliente q se comunicara con Mongo
#os.environ..: obtiene la direccion de conexion almacenada en la var entorno

#Basicamente creamos un cliente que sabe a que servidor de mongo tiene q conectarse
# Nombre de la base: siempre el de MONGODB_DB, sin valor por defecto
# (las pruebas usan una base aparte para no tocar los datos reales).
db = client[NOMBRE_BASE]
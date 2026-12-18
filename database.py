# database.py
import os #permite interactuar con el so y acceder a las variables de entorno
from dotenv import load_dotenv #lee un archivo .env y carga las variables que encuentre allí para que python puede utilizarlas
#ej: podria tener la url de mongo en .env y no lo pongo directamente en este archivo
from pymongo import AsyncMongoClient
#pymongo: permite conectar python con MongoDB
#MongoClient: cliente que permite comunicarse con mongoDB
#AsyncMongoCliente: versión asíncrona del cliente

load_dotenv() #ejecuta la función que importamos anteriormente, busca el archivo .env y carga sus variables
client = AsyncMongoClient(os.environ["MONGODB_URL"], tz_aware=True)  # el link que te da Atlas
# tz_aware=True: las fechas se leen con zona horaria (UTC), igual que se guardan
#client: nombre var donde estará cliente
#asyncMongoClient: crea al cliente q se comunicara con Mongo
#os.environ..: obtiene la direccion de conexion almacenada en la var entorno

#Basicamente creamos un cliente que sabe a que servidor de mongo tiene q conectarse
# Nombre de la base: "mi_tienda" salvo que MONGODB_DB diga otra cosa
# (las pruebas usan una base aparte para no tocar los datos reales).
db = client[os.environ.get("MONGODB_DB", "mi_tienda")]
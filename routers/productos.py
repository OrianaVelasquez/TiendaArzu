from fastapi import APIRouter, HTTPException, Depends
from bson import ObjectId
from database import db
from models.producto import Producto
from security import get_current_user

#------------------------------------------------------ ACÁ SE DESARROLLA CRUD ----------------------------------------------------------

router = APIRouter(prefix="/productos", tags=["productos"])
#prefix permite que no tengamos q poner siempre /productos
#tags organiza los endpoints

#-----------------------------------------------------------------------------------------------------------------------------------------

@router.post("/", status_code=201, dependencies=[Depends(get_current_user)])  #enviamos info a nuestro servidor, en este caso creamos producto - 201: creado correctamente
async def crear(producto: Producto):   # FastAPI valida los datos - en el parámetro producto guardo Producto
    resultado = await db.productos.insert_one(producto.model_dump()) # guardo el producto en la bd
    #insert_one: inserta un documento en una colección
    #model_dump() convierte el producto en un diccionario, que es lo que MongoDB sabe guardar
    return {"id": str(resultado.inserted_id)}

#-----------------------------------------------------------------------------------------------------------------------------------------

@router.get("/") #ve todos
async def listar(categoria: str | None = None):   # 1. el parámetro opcional
    filtro = {}                                 # 2. sin filtro = trae todo
    if categoria is not None:                                  # 3. si llegó una categoría...
        filtro["categoria"] = categoria          #    ...la agregamos al filtro
    productos = await db.productos.find(filtro).to_list()
    for p in productos:
            p["_id"] = str(p["_id"])
            # el primer id accede al identificador, el str convierte el valor a una cadena de texto
    return productos


@router.get("/{producto_id}") #ve uno solo
async def ver(producto_id: str):
    if not ObjectId.is_valid(producto_id):          # ¿el formato sirve?
        raise HTTPException(status_code=422, detail="Id inválido")
    producto = await db.productos.find_one({"_id": ObjectId(producto_id)})
    if producto is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    producto["_id"] = str(producto["_id"])
    return producto

#-----------------------------------------------------------------------------------------------------------------------------------------

@router.put("/{producto_id}", dependencies=[Depends(get_current_user)])
async def editar(producto_id: str, producto: Producto):
    if not ObjectId.is_valid(producto_id):
        raise HTTPException(status_code=422, detail="Id inválido")
    resultado = await db.productos.update_one(
        #update_one() es un método de MongoDB que actualiza un único documento.
        {"_id": ObjectId(producto_id)},      # 1. a cuál modifico
        {"$set": producto.model_dump()}          # 2. qué datos nuevos le pongo, con el model convierto a diccionario para q mongo interprete
    )
    if resultado.matched_count == 0:         # 3. ¿encontró alguno?
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    return {"mensaje": "Producto actualizado"}

#-----------------------------------------------------------------------------------------------------------------------------------------

@router.delete("/{producto_id}", status_code=204,dependencies=[Depends(get_current_user)])
async def borrar(producto_id: str):
    if not ObjectId.is_valid(producto_id):
        raise HTTPException(status_code=422, detail="Id inválido")
    resultado = await db.productos.delete_one({"_id": ObjectId(producto_id)})
    if resultado.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
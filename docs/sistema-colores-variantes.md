# Sistema de colores y variantes (propuesta, no implementada)

Estado: **solo documentación**. No hay cambios de modelo, API, base de datos ni stock.
Hoy cada producto tiene `colores: list[str]` (códigos HEX) y un único `stock` para todos los colores.
La ficha muestra esos colores como muestras seleccionables y el pedido guarda el color elegido (`ItemPedido.color`).

El objetivo es un esquema parecido al de Tiendanube: una biblioteca de colores reutilizable,
variantes por color con su propio stock y un selector visual en el panel y en la ficha.

---

## 1. Biblioteca de colores

Colección nueva `colores`. Cada color tiene un nombre, un código HEX y se muestra como muestra (swatch).

| nombre    | hex       |
|-----------|-----------|
| Negro     | `#1F1F1F` |
| Blanco    | `#FFFFFF` |
| Rojo      | `#C62828` |
| Rosa      | `#F4A6B8` |
| Verde     | `#49B976` |
| Azul      | `#1E5AA8` |
| Celeste   | `#8FC9EA` |
| Amarillo  | `#F2C94C` |
| Violeta   | `#8E5BB5` |
| Marrón    | `#7A4E2D` |
| Beige     | `#E8D8BC` |
| Gris      | `#9E9E9E` |

Los HEX son valores de partida y se pueden ajustar desde el panel.

```js
// MongoDB: colección `colores`
{
  _id: ObjectId,
  nombre: "Rosa",          // único, sin distinguir mayúsculas
  hex: "#F4A6B8",          // validado: ^#[0-9A-Fa-f]{6}$
  base: true,              // true = de la biblioteca inicial; false = personalizado
  activo: true,            // ocultar sin borrar (los productos viejos siguen funcionando)
  creado: ISODate
}
```

- El administrador **elige** colores existentes o **agrega uno personalizado** con nombre y código.
- Un color en uso no se borra: se desactiva (`activo: false`).

## 2. Variantes en el producto

```python
# models/producto.py (futuro)
class Variante(BaseModel):
    color_id: str                 # referencia a `colores._id`
    stock: int = Field(ge=0)
    fotos: list[str] = []         # opcional: fotos propias de ese color
    sku: str | None = None

class Producto(BaseModel):
    nombre: str
    categoria: str
    tipo: str | None = None
    precio: float = Field(gt=0)
    fotos: list[str] = []
    variantes: list[Variante] = []   # vacío = producto sin colores
    stock: int = 0                   # se usa solo si no hay variantes
```

- **Stock por variante**: el stock total del producto es la suma de sus variantes.
- Una variante con `stock == 0` **no se puede elegir como disponible**: se muestra tachada o
  atenuada con el texto "Sin stock", nunca como opción comprable.
- Los estados de disponibilidad son los mismos de hoy (`estadoStock` en `static/js/piezas.js`):
  "Disponible", "¡Quedan pocas unidades!" y "Sin stock", calculados por variante.

### Migración de datos existentes

Script único y reversible (con respaldo previo de la colección `productos`):

1. Por cada HEX de `colores` que no esté en la biblioteca, crear un color personalizado
   (nombre provisorio tomado de `NOMBRES_COLOR` en `static/js/utilidades.js`, o el HEX).
2. Crear una variante por color. El stock actual es **uno solo** para todos los colores, así que
   no se puede repartir automáticamente: el script deja el stock en la primera variante y marca el
   producto para revisión en el panel. **El reparto real lo tiene que cargar la tienda.**
3. Mantener `colores` en modo lectura durante la transición para no romper la ficha actual.

## 3. API

| Método | Ruta | Uso | Acceso |
|---|---|---|---|
| GET | `/colores/` | biblioteca activa | público |
| POST | `/colores/` | crear color personalizado | login |
| PUT | `/colores/{id}` | editar nombre o HEX | login |
| PATCH | `/colores/{id}/activo` | activar o desactivar | login |
| GET | `/productos/` y `/productos/{id}` | incluyen `variantes` con `color` expandido (`nombre`, `hex`) | público |
| POST, PUT | `/productos/` | aceptan `variantes` | login |

**Pedidos** (`POST /pedidos/`): `ItemPedido` pasa a tener `variante` (o `color_id`). Al crear el
pedido, el backend valida y descuenta el stock **de esa variante**, en una operación atómica
(`find_one_and_update` con `{"variantes.color_id": id, "variantes.stock": {"$gte": cantidad}}`).
Se puede mantener `color: str` por compatibilidad mientras haya carritos guardados con el formato actual.

## 4. Ficha del producto (cliente)

- Muestras redondas con el HEX real, el nombre del color como texto (accesible) y el estado de esa variante.
- Variante agotada: deshabilitada (`disabled`), con una línea diagonal y el texto "Sin stock". No depende solo del color.
- Al elegir un color: se actualizan el stock, el máximo de cantidad y (si existen) las fotos de esa variante.
- Si el producto tiene una sola variante, queda elegida automáticamente (como hoy).
- El carrito guarda `producto_id` + `color_id`. Agregar dos colores del mismo producto genera dos líneas.

## 5. Panel administrativo

- Al crear o editar un producto: una grilla de muestras de la biblioteca para tildar colores.
- "Agregar color personalizado": nombre + selector de color (`<input type="color">`) + campo HEX.
- Por cada color tildado: stock (obligatorio), fotos y SKU (opcionales).
- Vista previa de cómo se verá el selector en la ficha.
- Advertencia si una variante queda con stock 0.

## 6. Qué NO se hace ahora

- No se inventan colores ni variantes para los productos actuales.
- No se cambian `models/`, `routers/`, MongoDB ni el cálculo de stock.
- No se agregan selectores desconectados del backend.

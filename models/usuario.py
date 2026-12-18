from pydantic import BaseModel, Field

class Usuario(BaseModel):
    username = str
    password = str
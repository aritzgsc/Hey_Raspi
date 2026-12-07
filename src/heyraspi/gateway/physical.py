"""Contrato compartido para el alta de un nodo MQTT físico."""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PhysicalNode(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    node_id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=60)
    area: str = Field(min_length=1, max_length=60)
    light: bool = Field(default=False, strict=True)
    sensor: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_capabilities(self):
        if self.node_id in {"gateway", "desk"}:
            raise ValueError("Identificador de nodo reservado")
        if not (self.light or self.sensor):
            raise ValueError("Selecciona al menos una capacidad")
        return self

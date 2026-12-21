"""What a cartography worker says it can run (``seizu-cartography/1``).

Unknown fields are ignored and an unknown param ``type`` is kept, so a newer
worker can add either without an older plugin refusing its description.
"""

from typing import Any

from pydantic import BaseModel, Field

BOOLEAN = "boolean"
NUMBER = "number"
STRING = "string"
ENUM = "enum"
STRING_LIST = "string_list"


class ParamDescription(BaseModel):
    """One param a module run accepts."""

    name: str
    type: str = Field(description="One of boolean, number, string, enum or string_list.")
    description: str = ""
    default: Any | None = Field(default=None, description="Applied by the worker when the param is absent.")
    choices: list[str] = Field(default_factory=list, description="Allowed values of an enum or string_list.")
    pattern: str | None = Field(default=None, description="Python regular expression a string must match in full.")
    minimum: int | None = None
    maximum: int | None = None


class ModuleDescription(BaseModel):
    """One module the worker is allowed to run."""

    name: str
    description: str = ""
    params: list[ParamDescription] = Field(default_factory=list)


class WorkerDescription(BaseModel):
    """The result of ``describe_cartography_worker``."""

    protocol: str
    worker_version: str
    cartography_version: str
    value_pattern: str | None = Field(
        default=None,
        description="Python regular expression every string and list item must match in full.",
    )
    modules: list[ModuleDescription]

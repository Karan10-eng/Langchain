from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Type
from pydantic import BaseModel


@dataclass(slots=True)
class CapabilityContract:
    name: str
    description: str
    input_schema: Type[BaseModel]
    tags: list[str] = field(default_factory=list)
    tool: Any = None

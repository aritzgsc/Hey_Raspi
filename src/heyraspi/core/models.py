from dataclasses import dataclass
from typing import Any, Literal

Role = Literal["admin", "member", "guest", "voice_local"]
Channel = Literal["web", "voice", "telegram_direct", "telegram_group"]


class PolicyError(ValueError):
    """La solicitud no satisface la política o el contrato."""


@dataclass(frozen=True)
class Identity:
    person_id: str
    role: Role
    channel: Channel


@dataclass(frozen=True)
class Proposal:
    tool: str
    args: dict[str, Any]

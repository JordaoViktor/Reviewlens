import uuid
from dataclasses import dataclass

from reviewlens.domain.enums import Role


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    email: str
    display_name: str
    workspace_id: uuid.UUID
    role: Role
    auth_type: str = "session"  # "session" | "token"
    session_id: uuid.UUID | None = None
    csrf_token: str | None = None
    token_scope: str | None = None

    @property
    def is_read_only_token(self) -> bool:
        return self.auth_type == "token"

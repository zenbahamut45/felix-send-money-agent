import os
from dataclasses import dataclass, field


def _csv(name: str) -> list[str]:
    return [v for v in os.getenv(name, "").split(",") if v]


@dataclass(frozen=True)
class Settings:
    port: int = int(os.getenv("PORT", "8080"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    session_service_uri: str = os.getenv("SESSION_SERVICE_URI", "memory://")
    allow_origins: list[str] = field(default_factory=lambda: _csv("ALLOW_ORIGINS"))


settings = Settings()

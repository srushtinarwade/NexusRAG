from functools import lru_cache
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    environment: str = os.getenv("NEXUSRAG_ENVIRONMENT", "development")
    database_url: str = os.getenv(
        "NEXUSRAG_DATABASE_URL",
        "postgresql+psycopg://nexusrag:nexusrag_local_dev@localhost:5432/nexusrag",
    )
    log_level: str = os.getenv("NEXUSRAG_LOG_LEVEL", "INFO")


@lru_cache
def get_settings() -> Settings:
    return Settings()


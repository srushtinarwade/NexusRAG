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
    opensearch_url: str = os.getenv("NEXUSRAG_OPENSEARCH_URL", "http://localhost:9200")
    opensearch_username: str | None = os.getenv("NEXUSRAG_OPENSEARCH_USERNAME") or None
    opensearch_password: str | None = os.getenv("NEXUSRAG_OPENSEARCH_PASSWORD") or None
    opensearch_index: str = os.getenv("NEXUSRAG_OPENSEARCH_INDEX", "nexusrag-chunks-v1")


@lru_cache
def get_settings() -> Settings:
    return Settings()

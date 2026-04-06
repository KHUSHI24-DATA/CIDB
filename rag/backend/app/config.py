from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _env_files() -> tuple[Path, ...] | None:
    """Prefer repo-root .env (local clone); in Docker only OS env is used unless .env is mounted."""
    here = Path(__file__).resolve()
    seen: list[Path] = []
    for depth in (3, 2, 1):
        if depth >= len(here.parents):
            continue
        p = here.parents[depth] / ".env"
        if p.is_file():
            seen.append(p)
    return tuple(seen) if seen else None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://cidb:cidb@localhost:5433/cidb"
    openai_api_key: str = ""

    openai_chat_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536

    rag_top_k: int = 12
    static_dir: str | None = None
    # If true: every chat uses SQL-first only (no LangGraph agent / vector).
    rag_sql_first: bool = Field(
        default=False,
        validation_alias=AliasChoices("CIDB_RAG_SQL_FIRST", "RAG_SQL_FIRST"),
    )
    # If true (default): factual questions (total amount, rate, unit, how many, …) auto-use SQL-first even when rag_sql_first is false.
    rag_auto_sql_first: bool = Field(
        default=True,
        validation_alias=AliasChoices("CIDB_RAG_AUTO_SQL_FIRST",),
    )
    # If true (default): every chat runs structured SQL pipeline + pgvector search, then one combined answer.
    # Set CIDB_RAG_HYBRID=0 to use legacy routing (auto SQL-first OR LangGraph agent only).
    rag_hybrid: bool = Field(
        default=True,
        validation_alias=AliasChoices("CIDB_RAG_HYBRID",),
    )

    @field_validator("openai_api_key", mode="before")
    @classmethod
    def strip_openai_key(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()

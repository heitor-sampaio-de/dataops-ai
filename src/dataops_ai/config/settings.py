from typing import Annotated

from pydantic import Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAOPS_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    llm_provider: str = "ollama"
    ollama_url: HttpUrl = HttpUrl("http://localhost:11434")
    ollama_model: str = ""
    llm_timeout_seconds: Annotated[float, Field(gt=0, le=600)] = 60
    db_host: str = "localhost"
    db_port: Annotated[int, Field(ge=1, le=65535)] = 5432
    db_name: str = "dataops"
    db_user: str = "dataops"
    db_password: SecretStr = SecretStr("dataops-local")
    api_url: HttpUrl = HttpUrl("http://127.0.0.1:8000")
    store_agent_runs: bool = False

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

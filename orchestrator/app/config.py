from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    node_env: str = "development"
    orchestrator_port: int = Field(default=3000, gt=0)
    database_url: str = Field(min_length=1)
    amqp_url: str = Field(min_length=1)
    ollama_base_url: str = Field(pattern=r"^https?://\S+$")
    ollama_main_model: str = Field(min_length=1)
    ollama_repair_model: str = Field(min_length=1)
    ollama_embed_model: str = Field(min_length=1)
    embedding_dim: int = Field(gt=0)
    content_rpc_queue: str = Field(min_length=1)
    review_rpc_queue: str = Field(min_length=1)
    step_dlq_queue: str = Field(min_length=1)
    auth_realm: str = Field(min_length=1)
    auth_bootstrap_admin_email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    auth_bootstrap_admin_password: str = Field(min_length=1)

    @property
    def queue_names(self) -> list[str]:
        return [self.content_rpc_queue, self.review_rpc_queue, self.step_dlq_queue]

    @property
    def required_models(self) -> list[str]:
        return [self.ollama_main_model, self.ollama_repair_model, self.ollama_embed_model]


def load_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]

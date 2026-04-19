from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )

    PROJECT_NAME: str = "TaskManager API"

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://postgres:password@db:5432/taskmanager"

    # JWT
    SECRET_KEY: str = "dev-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # AWS — shared
    AWS_REGION: str = "eu-north-1"
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""

    # S3 — file attachments
    AWS_S3_BUCKET: str = ""

    # SQS — notification queue
    SQS_QUEUE_URL: str = ""
    SQS_REGION: str = "eu-west-1"          # SQS queue created in eu-west-1

    # SES — email sending
    SES_REGION: str = "eu-west-1"          # SES verified in eu-west-1
    SES_FROM_EMAIL: str = "noreply@expence-tracker.club"

    # CloudWatch — metrics and log shipping
    CLOUDWATCH_ENABLED: bool = False
    CLOUDWATCH_NAMESPACE: str = "TaskManager"
    CLOUDWATCH_LOG_GROUP: str = "/taskmanager/app"
    CLOUDWATCH_LOG_STREAM: str = "api"          # hostname is appended at runtime
    CLOUDWATCH_REGION: str = "eu-west-1"

    # Redis — token store and cache
    REDIS_URL: str = "redis://redis:6379/0"

    # First superuser seeded on startup
    FIRST_SUPERUSER_EMAIL: str = "admin@example.com"
    FIRST_SUPERUSER_PASSWORD: str = "changeme123"
    FIRST_SUPERUSER_USERNAME: str = "admin"


settings = Settings()

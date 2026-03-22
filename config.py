from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    # Twilio
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_phone_number: str
    my_phone_number: str

    # LLM
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    litellm_model: str = "anthropic/claude-sonnet-4-6"

    # Google Calendar
    google_credentials_path: str = "credentials.json"
    google_token_path: str = "token.json"
    google_timezone: str = "America/New_York"
    # OAuth loopback must match a URI registered on the OAuth client (not random port=0).
    google_oauth_local_port: int = 8765

    # Notion databases
    notion_api_key: str
    notion_todo_database_id: str
    notion_notes_database_id: str
    notion_automations_database_id: str


settings = Settings()

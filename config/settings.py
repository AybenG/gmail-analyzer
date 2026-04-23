from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    google_credentials_path: str = "credentials.json"
    token_path: str = "token.json"
    database_path: str = "data/inbox_analysis.db"
    days_to_analyze: int = 90
    top_senders_count: int = 50
    llm_provider: str = "anthropic"  # or "openai"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    llm_model: str = "claude-sonnet-4-6"
    llm_confidence_threshold: float = 0.80
    output_dir: str = "output"

    # V2 action settings
    v2_action_confidence_min: float = 0.70
    v2_auto_approve_low_risk: bool = False
    v2_max_archive_per_sender: int = 500
    v2_dry_run: bool = False

    # V3 automation settings
    v3_auto_execute_low_risk: bool = True       # execute LOW risk without asking
    v3_confidence_min_low: float = 0.85         # minimum confidence for LOW risk auto-action
    v3_confidence_min_medium: float = 0.70      # minimum confidence to queue as MEDIUM
    v3_min_classifications_for_auto: int = 2    # profile must have been classified N times
    v3_min_approvals_for_auto: int = 3          # user must have approved N times to enable auto
    v3_pending_expire_days: int = 7             # auto-expire pending decisions after N days
    v3_max_archive_per_run: int = 1000          # global cap on archives per V3 sync run
    v3_enable_default_rules: bool = True        # install system default rules on first run

    class Config:
        env_file = ".env"


settings = Settings()

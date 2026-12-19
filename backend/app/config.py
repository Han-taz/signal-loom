"""SignalLoom runtime configuration with paper-first and live dual-opt-in guards."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.errors import LiveTradingDisabledError
from app.domain.models import RiskConfig, TradingMode


class Settings(BaseSettings):
    """Application settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    trading_mode: TradingMode = TradingMode.PAPER
    live_trading_enabled: bool = False
    database_path: Path = Path("data/signalloom.db")
    cors_allow_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Separate KIS credentials per mode (never shared across paper and live)
    kis_paper_app_key: SecretStr = SecretStr("")
    kis_paper_app_secret: SecretStr = SecretStr("")
    kis_paper_account_no: str = ""
    kis_paper_account_product_code: str = "01"

    kis_live_app_key: SecretStr = SecretStr("")
    kis_live_app_secret: SecretStr = SecretStr("")
    kis_live_account_no: str = ""
    kis_live_account_product_code: str = "01"

    # Optional notification channels (Telegram / Mattermost)
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_chat_id: str = ""
    mattermost_webhook_url: SecretStr = SecretStr("")
    mattermost_channel: str = ""
    mattermost_username: str = "SignalLoom"

    # Optional operational hardening (Wave 4: P1-13, P1-16)
    heartbeat_ping_url: str = ""
    api_auth_token: SecretStr = SecretStr("")
    api_rate_limit_per_minute: int = Field(default=60, ge=0, le=10000)

    # Optional OpenAI/LiteLLM gateway for AI research nodes (ai_signal)
    llm_api_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = Field(default=15.0, gt=0.0, le=60.0)

    # Risk defaults
    risk_max_order_notional_krw: Decimal = Field(default=Decimal("1000000"), gt=Decimal("0"))
    risk_max_order_notional_usd: Decimal = Field(default=Decimal("1000"), gt=Decimal("0"))
    risk_max_symbol_weight: Decimal = Field(
        default=Decimal("0.20"), gt=Decimal("0"), le=Decimal("1")
    )
    risk_max_daily_loss_pct: Decimal = Field(
        default=Decimal("0.03"), gt=Decimal("0"), le=Decimal("1")
    )
    risk_max_drawdown_pct: Decimal = Field(
        default=Decimal("0.10"), gt=Decimal("0"), le=Decimal("1")
    )
    risk_enforce_market_hours: bool = True

    def assert_live_mode_allowed(self) -> None:
        """Fail closed if LIVE trading is requested without explicit opt-in and live keys."""
        if self.trading_mode != TradingMode.LIVE:
            return
        if not self.live_trading_enabled:
            raise LiveTradingDisabledError(
                "LIVE trading requires LIVE_TRADING_ENABLED=true alongside TRADING_MODE=live."
            )
        if (
            not self.kis_live_app_key.get_secret_value()
            or not self.kis_live_app_secret.get_secret_value()
            or not self.kis_live_account_no
        ):
            raise LiveTradingDisabledError(
                "LIVE trading requires non-empty KIS_LIVE_APP_KEY, KIS_LIVE_APP_SECRET, and KIS_LIVE_ACCOUNT_NO."
            )

    def build_risk_config(self) -> RiskConfig:
        """Build the immutable RiskConfig from settings."""
        return RiskConfig(
            max_order_notional_krw=self.risk_max_order_notional_krw,
            max_order_notional_usd=self.risk_max_order_notional_usd,
            max_symbol_weight=self.risk_max_symbol_weight,
            max_daily_loss_pct=self.risk_max_daily_loss_pct,
            max_drawdown_pct=self.risk_max_drawdown_pct,
            enforce_market_hours=self.risk_enforce_market_hours,
        )

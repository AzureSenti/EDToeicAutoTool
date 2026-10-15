"""Local configuration and credential-safe diagnostics (no browser imports)."""

import logging
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

from llm_config import ModelConfig, load_model_configs

ROOT = Path(__file__).resolve().parent
LOGIN_URL = (
    "https://edtoeic.engdis.com/login.aspx"
    "?dist=1&distDomain=https://ets.toeicolpc.com/"
)


@dataclass(frozen=True)
class Settings:
    username: str = field(repr=False)
    password: str = field(repr=False)
    api_key: str = field(repr=False)
    model: str = "gemini-3.5-flash-lite"
    fallback_model: str | None = None
    login_timeout: float = 45
    login_cooldown: float = 30
    max_logins: int = 3
    max_steps: int = 600
    max_minutes: float = 120
    drag_mode: str = "smooth"
    unit_selector: str = ""
    completion_selector: str = ""
    authenticated_selector: str = ""
    debug_artifacts: bool = False
    include_unit_test: bool = True
    transition_timeout: float = 90
    max_history_items: int = 12
    min_step_interval: float = 10
    tool_examples: bool = False
    browser_executable: str = ''
    audio_enabled: bool = True
    answer_data_enabled: bool = True
    audio_model: str = ''
    audio_api_key: str = field(default='', repr=False)
    primary_llm: ModelConfig | None = field(default=None, repr=False)
    fallback_llm: ModelConfig | None = field(default=None, repr=False)
    # This is a credential-release policy, NOT a browser navigation whitelist.
    credential_origins: tuple[str, ...] = ("https://edtoeic.engdis.com",)

    @classmethod
    def from_env(cls, *, require_llm=True):
        names = ("TOEIC_USERNAME", "TOEIC_PASSWORD")
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise ValueError("Missing environment variables: " + ", ".join(missing))
        origins = tuple(x.strip().rstrip("/") for x in os.getenv(
            "TOEIC_CREDENTIAL_ORIGINS", "https://edtoeic.engdis.com"
        ).split(",") if x.strip())
        for origin in origins:
            url = urlsplit(origin)
            if url.scheme != "https" or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
                raise ValueError("TOEIC_CREDENTIAL_ORIGINS must contain exact HTTPS origins")
        if not origins:
            raise ValueError("At least one credential origin is required")
        primary, fallback = load_model_configs() if require_llm else (None, None)
        settings = cls(
            username=os.environ[names[0]], password=os.environ[names[1]],
            api_key=primary.api_key if primary else "",
            model=primary.model if primary else "gemini-3.5-flash-lite",
            fallback_model=fallback.model if fallback else None,
            primary_llm=primary, fallback_llm=fallback,
            login_timeout=float(os.getenv("TOEIC_LOGIN_TIMEOUT", "45")),
            max_logins=int(os.getenv("TOEIC_MAX_LOGINS", "3")),
            max_steps=int(os.getenv("TOEIC_MAX_STEPS", "600")),
            max_minutes=float(os.getenv("TOEIC_MAX_MINUTES", "120")),
            drag_mode=os.getenv("TOEIC_DRAG_MODE", "smooth"),
            unit_selector=os.getenv("TOEIC_UNIT_SELECTOR", ""),
            completion_selector=os.getenv("TOEIC_COMPLETION_SELECTOR", ""),
            authenticated_selector=os.getenv("TOEIC_AUTHENTICATED_SELECTOR", ""),
            debug_artifacts=os.getenv("TOEIC_DEBUG_ARTIFACTS", "0") == "1",
            include_unit_test=os.getenv("TOEIC_INCLUDE_UNIT_TEST", "1") != "0",
            transition_timeout=float(os.getenv("TOEIC_TRANSITION_TIMEOUT", "90")),
            max_history_items=int(os.getenv("TOEIC_MAX_HISTORY_ITEMS", "12")),
            min_step_interval=float(os.getenv("TOEIC_MIN_STEP_INTERVAL", "10")),
            tool_examples=os.getenv("TOEIC_TOOL_EXAMPLES", "0") == "1",
            browser_executable=os.getenv('TOEIC_BROWSER_EXECUTABLE', '').strip(),
            audio_enabled=os.getenv('TOEIC_AUDIO_ENABLED', '1') != '0',
            answer_data_enabled=os.getenv('TOEIC_ANSWER_DATA_ENABLED', '1') != '0',
            audio_model=os.getenv('TOEIC_AUDIO_MODEL', '').strip(),
            audio_api_key=(os.getenv('TOEIC_AUDIO_API_KEY') or os.getenv('GOOGLE_API_KEY', '')).strip(),
            credential_origins=origins,
        )
        if min(settings.login_timeout, settings.transition_timeout, settings.max_logins, settings.max_steps, settings.max_minutes) <= 0:
            raise ValueError("Timeouts and run limits must be positive")
        if settings.drag_mode not in {"actor", "smooth"}:
            raise ValueError("TOEIC_DRAG_MODE must be actor or smooth")
        if settings.max_history_items < 6:
            raise ValueError("TOEIC_MAX_HISTORY_ITEMS must be at least 6")
        if not math.isfinite(settings.min_step_interval) or not 0 <= settings.min_step_interval <= 60:
            raise ValueError("TOEIC_MIN_STEP_INTERVAL must be between 0 and 60 seconds")
        if settings.browser_executable and not Path(settings.browser_executable).is_file():
            raise ValueError('TOEIC_BROWSER_EXECUTABLE must point to an installed browser executable')
        return settings

    def model_configs(self):
        # Retain compatibility with existing Settings(user, password, key, ...) callers.
        primary = self.primary_llm or ModelConfig("google", self.model, self.api_key)
        fallback = self.fallback_llm
        if fallback is None and self.primary_llm is None and self.fallback_model:
            fallback = ModelConfig("google", self.fallback_model, self.api_key)
        return primary, fallback

    def audio_config(self):
        primary, fallback = self.model_configs()
        google = next((config for config in (primary, fallback) if config and config.provider == 'google'), None)
        return (self.audio_model or (google.model if google else ''),
                self.audio_api_key or (google.api_key if google else ''))

    def secrets(self):
        primary, fallback = self.model_configs()
        return (self.username, self.password, self.api_key, primary.api_key,
                fallback.api_key if fallback else "", self.audio_api_key)

    def dom_options(self):
        return {"origins": list(self.credential_origins), "unitSelector": self.unit_selector,
                "completionSelector": self.completion_selector,
                "authenticatedSelector": self.authenticated_selector}


class Redactor:
    def __init__(self, secrets):
        self.secrets = sorted({v for s in secrets if s for v in (s, quote(s, safe=""), quote_plus(s))}, key=len, reverse=True)

    def __call__(self, text):
        text = str(text)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        text = re.sub(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[TOKEN]", text)
        return text

    def url(self, value):
        try:
            parts = urlsplit(value)
            # Drop query values, fragment parameters and URL userinfo from diagnostics.
            host = parts.hostname or ""
            if parts.port:
                host += f":{parts.port}"
            fragment = re.split(r"[?&=]", parts.fragment, maxsplit=1)[0]
            return self(urlunsplit((parts.scheme, host, parts.path, "", fragment)))
        except ValueError:
            return "[invalid URL]"


class SafeFormatter(logging.Formatter):
    def __init__(self, redactor):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.redactor = redactor

    def format(self, record):
        return self.redactor(super().format(record))


def configure_logging(run_dir, redactor):
    run_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("toeic")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in logger.handlers[:]:
        handler.close()
        logger.removeHandler(handler)
    for handler in (logging.StreamHandler(), logging.FileHandler(run_dir / "session.log", encoding="utf-8")):
        handler.setFormatter(SafeFormatter(redactor))
        logger.addHandler(handler)
    # CDP debug payloads can include credential arguments. Never enable wire logging.
    for name in ("cdp_use", "cdp_use.client", "websockets"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    return logger

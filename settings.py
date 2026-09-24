"""Local configuration and credential-safe diagnostics (no browser imports)."""

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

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
    # This is a credential-release policy, NOT a browser navigation whitelist.
    credential_origins: tuple[str, ...] = ("https://edtoeic.engdis.com",)

    @classmethod
    def from_env(cls):
        names = ("TOEIC_USERNAME", "TOEIC_PASSWORD", "GOOGLE_API_KEY")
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
        settings = cls(
            username=os.environ[names[0]], password=os.environ[names[1]], api_key=os.environ[names[2]],
            model=os.getenv("GOOGLE_MODEL", "gemini-3.5-flash-lite"),
            fallback_model=os.getenv("GOOGLE_FALLBACK_MODEL", "").strip() or None,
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
            credential_origins=origins,
        )
        if min(settings.login_timeout, settings.transition_timeout, settings.max_logins, settings.max_steps, settings.max_minutes) <= 0:
            raise ValueError("Timeouts and run limits must be positive")
        if settings.drag_mode not in {"actor", "smooth"}:
            raise ValueError("TOEIC_DRAG_MODE must be actor or smooth")
        return settings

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

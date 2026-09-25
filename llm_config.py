"""Provider configuration without SDK imports, network calls, or browser startup."""

import ipaddress
import json
import math
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Provider:
    adapter: str
    key_env: str
    base_url: str | None
    vision: bool | str = "auto"
    local: bool = False


PROVIDERS = {
    "google": Provider("ChatGoogle", "GOOGLE_API_KEY", "https://generativelanguage.googleapis.com"),
    "openai": Provider("ChatOpenAI", "OPENAI_API_KEY", "https://api.openai.com/v1"),
    "anthropic": Provider("ChatAnthropic", "ANTHROPIC_API_KEY", "https://api.anthropic.com"),
    "openrouter": Provider("ChatOpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
    "deepseek": Provider("ChatDeepSeek", "DEEPSEEK_API_KEY", "https://api.deepseek.com/v1", False),
    "groq": Provider("ChatGroq", "GROQ_API_KEY", "https://api.groq.com", False),
    "ollama": Provider("ChatOllama", "OLLAMA_API_KEY", "http://localhost:11434", False, True),
    "lmstudio": Provider("ChatOpenAI", "LMSTUDIO_API_KEY", "http://localhost:1234/v1", False, True),
    "openai_compatible": Provider("ChatOpenAI", "", None, False),
}
ALIASES = {"gemini": "google", "claude": "anthropic", "lm-studio": "lmstudio",
           "openai-compatible": "openai_compatible"}
COMMON_OPTIONS = {"temperature", "top_p", "seed"}
OPENAI_OPTIONS = COMMON_OPTIONS | {
    "frequency_penalty", "reasoning_effort", "max_completion_tokens", "max_retries",
    "service_tier", "remove_min_items_from_schema", "remove_defaults_from_schema",
}
OPTION_KEYS = {
    "google": COMMON_OPTIONS | {"thinking_budget", "thinking_level", "max_output_tokens", "max_retries"},
    "openai": OPENAI_OPTIONS,
    "anthropic": COMMON_OPTIONS | {"max_tokens", "thinking", "output_config", "max_retries"},
    "openrouter": COMMON_OPTIONS | {"extra_body", "max_retries"},
    "deepseek": COMMON_OPTIONS | {"max_tokens", "thinking"},
    "groq": COMMON_OPTIONS | {"service_tier", "max_retries"},
    "ollama": {"ollama_options"},
    "lmstudio": OPENAI_OPTIONS,
    "openai_compatible": OPENAI_OPTIONS,
}


@dataclass(frozen=True)
class ModelConfig:
    provider: str
    model: str
    api_key: str = field(default="", repr=False)
    base_url: str | None = None
    timeout: float = 120
    use_vision: bool | str = "auto"
    structured_output: str = "native"
    options: dict = field(default_factory=dict, repr=False)

    def summary(self):
        # Never include key values, arbitrary options or a user-supplied URL.
        return (f"{self.provider}/{self.model}; vision={self.use_vision}; "
                f"timeout={self.timeout:g}s; structured_output={self.structured_output}")


def _value(name):
    return os.getenv(name, "").strip()


def _number(value, name):
    try:
        result = float(value)
    except ValueError:
        raise ValueError(f"{name} must be a positive number") from None
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return result


def _vision(value, default, name):
    if not value:
        return default
    values = {"auto": "auto", "true": True, "1": True, "false": False, "0": False}
    if value.lower() not in values:
        raise ValueError(f"{name} must be auto, true or false")
    return values[value.lower()]


def _url(value, name, provider):
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError(f"{name} is not a valid HTTP(S) base URL") from None
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
            parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or
            any(c.isspace() for c in value) or (port is not None and port <= 0)):
        raise ValueError(f"{name} must be an HTTP(S) base URL without userinfo, query or fragment")
    if provider == "ollama" and parsed.path.rstrip("/"):
        raise ValueError(f"{name} for native Ollama must be the server root, without /v1 or /api")
    if parsed.path.rstrip("/").endswith(("/chat/completions", "/responses")):
        raise ValueError(f"{name} must be the API base, not an individual completion endpoint")
    return value.rstrip("/")


def _loopback(base_url):
    hostname = urlsplit(base_url).hostname
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _options(value, provider, name):
    if not value:
        return {}
    def reject_constant(_):
        raise ValueError("Non-finite JSON value")
    try:
        result = json.loads(value, parse_constant=reject_constant)
    except (ValueError, TypeError):
        raise ValueError(f"{name} must be a valid JSON object") from None
    if not isinstance(result, dict):
        raise ValueError(f"{name} must be a JSON object")
    if set(result) - OPTION_KEYS[provider]:
        raise ValueError(f"{name} contains unsupported options for {provider}. Allowed: " +
                         ", ".join(sorted(OPTION_KEYS[provider])))
    # Transport/authentication are separate fields, never arbitrary constructor kwargs.
    for key in ("ollama_options", "extra_body", "thinking", "output_config"):
        if key in result and not (key == "thinking" and provider == "deepseek"):
            if not isinstance(result[key], dict):
                raise ValueError(f"{name}: {key} must be a JSON object")
    if provider == "deepseek" and "thinking" in result and not isinstance(result["thinking"], bool):
        raise ValueError(f"{name}: thinking must be a JSON boolean")
    return result


def _load(prefix, *, provider_name, model, primary=None):
    provider_name = ALIASES.get(provider_name.lower(), provider_name.lower())
    if provider_name not in PROVIDERS:
        raise ValueError(f"{prefix}PROVIDER must be one of: " + ", ".join(PROVIDERS))
    spec = PROVIDERS[provider_name]
    if not model:
        raise ValueError(f"{prefix}MODEL is required for {provider_name}; use an exact available model ID")
    same_provider = primary is not None and primary.provider == provider_name
    base = _value(prefix + "BASE_URL")
    if not base:
        base = primary.base_url if same_provider else spec.base_url
    if not base:
        raise ValueError(f"{prefix}BASE_URL is required for {provider_name}")
    base = _url(base, prefix + "BASE_URL", provider_name)
    same_connection = same_provider and primary.base_url == base
    key = _value(prefix + "API_KEY")
    if not key and same_connection:
        key = primary.api_key
    if not key and spec.key_env:
        key = _value(spec.key_env)
    needs_key = not spec.local and not (provider_name == "openai_compatible" and _loopback(base))
    if needs_key and not key:
        hint = f" or {spec.key_env}" if spec.key_env else ""
        raise ValueError(f"Missing {prefix}API_KEY{hint} for {provider_name}")
    timeout = _number(_value(prefix + "TIMEOUT") or ("300" if spec.local else "120"), prefix + "TIMEOUT")
    vision = _vision(_value(prefix + "USE_VISION"), spec.vision, prefix + "USE_VISION")
    structured = _value(prefix + "STRUCTURED_OUTPUT").lower() or "native"
    if structured not in {"native", "prompt"}:
        raise ValueError(f"{prefix}STRUCTURED_OUTPUT must be native or prompt")
    if structured == "prompt" and provider_name not in {"google", "openai", "lmstudio", "openai_compatible"}:
        raise ValueError(f"{provider_name} only supports native structured output in this adapter")
    return ModelConfig(provider_name, model, key, base, timeout, vision, structured,
                       _options(_value(prefix + "OPTIONS"), provider_name, prefix + "OPTIONS"))


def load_model_configs():
    """New LLM_* names take precedence; old Google-only .env files still work."""
    provider = _value("LLM_PROVIDER") or "google"
    canonical = ALIASES.get(provider.lower(), provider.lower())
    model = _value("LLM_MODEL")
    if not model and canonical == "google":
        model = _value("GOOGLE_MODEL") or "gemini-3.5-flash-lite"
    primary = _load("LLM_", provider_name=provider, model=model)
    fallback_model = _value("LLM_FALLBACK_MODEL")
    # Setting LLM_FALLBACK_MODEL to an empty value explicitly disables the legacy fallback.
    new_fallback = any(name.startswith("LLM_FALLBACK_") for name in os.environ)
    if not new_fallback and primary.provider == "google":
        fallback_model = _value("GOOGLE_FALLBACK_MODEL")
    if not fallback_model:
        if any(value.strip() for name, value in os.environ.items()
               if name.startswith("LLM_FALLBACK_") and name != "LLM_FALLBACK_MODEL"):
            raise ValueError("LLM_FALLBACK_MODEL is required when configuring a fallback")
        return primary, None
    fallback = _load("LLM_FALLBACK_", provider_name=_value("LLM_FALLBACK_PROVIDER") or primary.provider,
                     model=fallback_model, primary=primary)
    return primary, fallback


def agent_model_options(primary, fallback=None):
    configs = [primary] + ([fallback] if fallback else [])
    # Browser Use retries the same decision on the fallback inside one outer
    # wait_for. Leave room for both calls instead of only the longer call.
    timeout = math.ceil(sum(config.timeout for config in configs) + (10 if fallback else 0))
    # Browser Use keeps one message history and vision setting after switching models.
    # Do not send images to a text-only fallback.
    vision = False if any(config.use_vision is False for config in configs) else primary.use_vision
    return {"use_vision": vision, "llm_timeout": timeout, "step_timeout": max(180, timeout + 60)}


def provider_help():
    lines = ["Supported LLM_PROVIDER values (set LLM_MODEL to your available model ID):"]
    for name, spec in PROVIDERS.items():
        key = (spec.key_env + " (optional)") if spec.local else spec.key_env or "LLM_API_KEY (optional on loopback)"
        lines.append(f"  {name:19} {key:39} {spec.base_url or 'LLM_BASE_URL required'}")
    return "\n".join(lines)

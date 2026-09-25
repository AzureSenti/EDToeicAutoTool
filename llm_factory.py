"""Build the pinned Browser Use adapters; never call a model during construction."""

from importlib import import_module

from llm_config import OPTION_KEYS, PROVIDERS, ModelConfig


def build_model(config: ModelConfig, *, fast_failover=False):
    spec = PROVIDERS[config.provider]
    try:
        adapter = getattr(import_module("browser_use"), spec.adapter)
    except ImportError:
        raise RuntimeError(f"Cannot load the {config.provider} adapter. Run uv sync --locked") from None
    kwargs = {"model": config.model, **config.options}
    if fast_failover and "max_retries" in OPTION_KEYS[config.provider]:
        # Surface quota/provider errors promptly to Browser Use's fallback.
        # Google counts attempts (minimum 1); other SDKs may count retries.
        # Preserve an explicitly configured provider retry policy.
        kwargs.setdefault("max_retries", 1)
    base_url = config.base_url or spec.base_url
    if config.provider == "ollama":
        kwargs.update(host=base_url, timeout=config.timeout)
        if config.api_key:
            kwargs["client_params"] = {"headers": {"Authorization": "Bearer " + config.api_key}}
    elif config.provider == "google":
        kwargs.update(api_key=config.api_key, supports_structured_output=config.structured_output == "native",
                      http_options={"timeout": round(config.timeout * 1000), "base_url": base_url})
    else:
        kwargs.update(api_key=config.api_key or "local-no-key", base_url=base_url, timeout=config.timeout)
        if spec.adapter == "ChatOpenAI":
            # Compatible endpoints need not implement OpenAI's sampling extensions.
            if config.provider in {"lmstudio", "openai_compatible"}:
                kwargs.setdefault("frequency_penalty", None)
                kwargs.setdefault("temperature", None)
            kwargs.update(dont_force_structured_output=config.structured_output == "prompt",
                          add_schema_to_system_prompt=config.structured_output == "prompt")
    try:
        return adapter(**kwargs)
    except Exception as exc:
        # SDK errors may embed a key or request URL; report only the exception type.
        raise ValueError(f"Cannot initialize {config.provider} ({type(exc).__name__}); check LLM configuration") from None

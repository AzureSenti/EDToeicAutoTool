# Model providers and local models

The harness uses the model adapters already included in **browser-use 0.13.10**. No additional dependency or automatic model download is introduced. Choose the provider and exact model ID in `.env`; changing models does not require editing Python.

Keep the existing `TOEIC_USERNAME` and `TOEIC_PASSWORD` settings. Add one of the configurations below. Existing process environment variables take precedence over `.env` because `load_dotenv()` does not override them.

## Supported providers

| `LLM_PROVIDER` | API-key environment variable | Default endpoint | Default vision |
| --- | --- | --- | --- |
| `google` (also `gemini`) | `GOOGLE_API_KEY` | Google Gemini API | `auto` |
| `openai` | `OPENAI_API_KEY` | OpenAI Chat Completions API | `auto` |
| `anthropic` (also `claude`) | `ANTHROPIC_API_KEY` | Anthropic API | `auto` |
| `openrouter` | `OPENROUTER_API_KEY` | OpenRouter API | `auto` |
| `deepseek` | `DEEPSEEK_API_KEY` | DeepSeek API | `false` |
| `groq` | `GROQ_API_KEY` | Groq API | `false` |
| `ollama` | `OLLAMA_API_KEY`, optional | `http://localhost:11434` | `false` |
| `lmstudio` (also `lm-studio`) | `LMSTUDIO_API_KEY`, optional | `http://localhost:1234/v1` | `false` |
| `openai_compatible` (also `openai-compatible`) | `LLM_API_KEY` | Explicit `LLM_BASE_URL` required | `false` |

`LLM_API_KEY` overrides the provider's named key for the primary model. Unselected providers do not require keys. Native Ollama and LM Studio accept an optional key for authenticated servers. A generic compatible endpoint requires a key except on `localhost` or a loopback IP; for an explicitly unauthenticated remote server, use a non-secret placeholder such as `LLM_API_KEY=local`.

Except for the existing Google default, `LLM_MODEL` is required. Use a model enabled on your account or installed on your server. This adapter support does not guarantee that every model can reliably produce browser actions. OpenAI and compatible adapters use **Chat Completions**, so models that only expose a Responses endpoint need a different adapter.

## Cloud examples

The `your-...` values below are placeholders. Use one block at a time.

### Existing Gemini configuration

```dotenv
GOOGLE_API_KEY=your-google-key
GOOGLE_MODEL=your-enabled-gemini-model
# GOOGLE_FALLBACK_MODEL=another-enabled-gemini-model
```

With no `LLM_PROVIDER`, Google remains the default. `LLM_MODEL` overrides `GOOGLE_MODEL`. `GOOGLE_FALLBACK_MODEL` is used only for a Google primary and only when no `LLM_FALLBACK_*` variables are present.

### OpenAI

```dotenv
LLM_PROVIDER=openai
LLM_MODEL=your-openai-chat-completions-model
OPENAI_API_KEY=your-openai-key
```

### Anthropic

```dotenv
LLM_PROVIDER=anthropic
LLM_MODEL=your-claude-model
ANTHROPIC_API_KEY=your-anthropic-key
```

### OpenRouter

```dotenv
LLM_PROVIDER=openrouter
LLM_MODEL=provider/model-id
OPENROUTER_API_KEY=your-openrouter-key
```

Choose a model and upstream provider that support structured responses. The native OpenRouter adapter uses JSON schema. For an endpoint that requires prompt-only JSON instead, use `openai_compatible` with `LLM_BASE_URL=https://openrouter.ai/api/v1`, an explicit `LLM_API_KEY`, and the prompt mode described below.

### DeepSeek or Groq

```dotenv
LLM_PROVIDER=deepseek
LLM_MODEL=your-deepseek-model
DEEPSEEK_API_KEY=your-deepseek-key
LLM_USE_VISION=false
```

For Groq, use `LLM_PROVIDER=groq`, its exact model ID, and `GROQ_API_KEY`. Set `LLM_USE_VISION=true` or `auto` only for a model that accepts images.

## Local models

### Ollama (native API)

1. Install/start Ollama and download the model you want using Ollama's normal tools.
2. Use `ollama list` to obtain its exact installed model tag.
3. Configure:

```dotenv
LLM_PROVIDER=ollama
LLM_MODEL=your-installed-model:tag
LLM_BASE_URL=http://localhost:11434
LLM_TIMEOUT=300
LLM_USE_VISION=false
LLM_OPTIONS='{"ollama_options":{"num_ctx":32768,"num_predict":4096}}'
```

The native endpoint is the server root: **do not append `/v1` or `/api`**. The adapter passes the action JSON schema through Ollama's `format` parameter. `ollama_options` can include supported model settings and `think`/`keep_alive`. The adapter controls `format` and `stream` itself.

Context size and model size must fit your RAM/VRAM. The context value above is an example, not a hardware guarantee. Browser instructions, page text and recent history can exceed small context windows; increase context or choose an appropriate model rather than relying on a truncated prompt.

### LM Studio

1. Load a model in LM Studio and start its local API server.
2. Copy the model identifier exposed by that server.
3. Configure:

```dotenv
LLM_PROVIDER=lmstudio
LLM_MODEL=your-loaded-model-id
LLM_BASE_URL=http://localhost:1234/v1
LLM_TIMEOUT=300
LLM_USE_VISION=false
LLM_STRUCTURED_OUTPUT=native
```

No Google/OpenAI cloud key is needed. If server authentication is enabled, set `LMSTUDIO_API_KEY` or `LLM_API_KEY`. The harness supplies a non-secret SDK placeholder when no local key is configured.

### vLLM, llama.cpp, or another compatible server

Start the server with its normal command, then configure its advertised Chat Completions base URL and model ID:

```dotenv
LLM_PROVIDER=openai_compatible
LLM_MODEL=your-served-model-id
LLM_BASE_URL=http://localhost:8000/v1
LLM_TIMEOUT=300
LLM_USE_VISION=false
LLM_STRUCTURED_OUTPUT=native
```

Ports and base paths depend on your server. Cloud gateways can use this same provider with their URL and `LLM_API_KEY`. Include `/v1` only when required by that service; do not supply the full `/chat/completions` path. A local URL selects a server, not necessarily local inference: use a locally installed model rather than a cloud-routed model if that is your intent.

## Structured output and model options

The agent needs valid structured actions, not just a chat response.

- `LLM_STRUCTURED_OUTPUT=native` is the default. The selected adapter uses its normal schema/tool format.
- `LLM_STRUCTURED_OUTPUT=prompt` is available for Google and the OpenAI/LM Studio/generic compatible adapters. It requests JSON via the prompt instead of forcing the endpoint's schema format. Returned content must still validate against Browser Use's action schema. This can help endpoints that reject `response_format`, but does not repair a model's invalid actions automatically.
- `LLM_OPTIONS` is a JSON object of model-specific constructor options. Unknown keys are rejected with an allowed-key list. Transport, API keys and base URLs have dedicated settings and cannot be overridden here.

Useful examples:

| Provider | `LLM_OPTIONS` example |
| --- | --- |
| Google | `{"temperature":0.2,"max_output_tokens":8192}` |
| OpenAI | `{"reasoning_effort":"low","max_completion_tokens":8192}` |
| Anthropic | `{"max_tokens":8192}` |
| OpenRouter | `{"extra_body":{"max_tokens":8192}}` |
| DeepSeek | `{"max_tokens":8192,"thinking":false}` |
| Groq | `{"temperature":0.2}` |
| Ollama | `{"ollama_options":{"num_ctx":32768,"num_predict":4096,"think":false}}` |
| LM Studio / compatible | `{"max_completion_tokens":4096,"remove_min_items_from_schema":true,"remove_defaults_from_schema":true}` |

Use options supported by the specific model/server. For a compatible server rejecting `max_completion_tokens`, set it to JSON `null` to omit it. The compatible adapters omit default frequency penalty and temperature unless supplied explicitly.

## Independent fallback

For example, a local primary can have an explicitly configured cloud fallback:

```dotenv
LLM_PROVIDER=ollama
LLM_MODEL=your-installed-model:tag
LLM_USE_VISION=false
LLM_TIMEOUT=300

LLM_FALLBACK_PROVIDER=google
LLM_FALLBACK_MODEL=your-enabled-gemini-model
GOOGLE_API_KEY=your-google-key
# Or use LLM_FALLBACK_API_KEY=your-fallback-key
```

Fallback is disabled unless configured. In the pinned Browser Use 0.13.10, a rate-limit error or provider status 401, 402, 429, 500, 502, 503 or 504 can switch the main agent to fallback and retry the decision with the same conversation. Output truncation is also eligible. The switch is permanent for that run; it does not restart the browser or unit. Not every timeout, invalid output or website failure switches providers. A cloud fallback receives the model conversation when selected. For local inference throughout, leave fallback disabled or point it to another local model.

When a fallback is configured, this harness defaults the primary adapter's `max_retries` to 1 if supported, so repeated SDK retries do not delay fallback unnecessarily. Google counts total attempts; other SDKs may count retries after the first call. Explicit `LLM_OPTIONS` wins. Once the main agent has switched, the next step also directs page extraction and default history compaction to that model. A failure occurring only in an auxiliary compaction/extraction call does not itself trigger the main-agent switch. If fallback also exhausts its quota, the normal bounded error handling applies; there is no automatic rotation back to primary.

The fallback has independent `LLM_FALLBACK_MODEL`, `API_KEY`, `BASE_URL`, `TIMEOUT`, `USE_VISION`, `STRUCTURED_OUTPUT` and `OPTIONS` settings (all prefixed `LLM_FALLBACK_`). If the fallback uses the same provider and leaves its endpoint unset, it inherits the primary endpoint. The primary key is inherited only for the same provider and endpoint. Otherwise, the fallback uses its explicit key or its own provider's named key. Model options are never inherited.

Set `LLM_FALLBACK_MODEL=` and remove other `LLM_FALLBACK_*` settings to explicitly disable an old `GOOGLE_FALLBACK_MODEL` configuration.

Browser Use retains one vision setting and conversation across a switch. If either configured model has `USE_VISION=false`, the harness disables vision for the whole run. Otherwise it uses the primary setting. `auto` is Browser Use's screenshot mode, not automatic detection of model image support. With fallback, the outer agent call budget is the sum of both configured timeouts plus 10 seconds; the step budget is at least another 60 seconds. This leaves room for the sequential switch, but SDK retries or unrelated timeouts can still exhaust the budget. Overall `TOEIC_MAX_MINUTES` still applies.

See [TOKEN_BUDGET.md](TOKEN_BUDGET.md) for smaller prompts, step pacing, usage logs and two-key configuration. Two Gemini keys in the same project share rate limits; an extra key alone does not add quota. See [Google's rate-limit documentation](https://ai.google.dev/gemini-api/docs/rate-limits).

## Commands and troubleshooting

```powershell
uv run python agent.py --list-providers
uv run python agent.py --check-env
uv run python agent.py
```

`--list-providers` needs no keys. `--check-env` checks configuration and constructs the installed adapters without opening the browser or calling an LLM. It does **not** verify connectivity, authorization, available models, image support or answer quality. `--login-only` requires only the TOEIC login credentials.

| Symptom | Configuration to inspect |
| --- | --- |
| Missing key for an unselected service | Remove stale `LLM_FALLBACK_*` settings; check process environment overrides |
| HTTP 401/403 | Key for the selected provider/endpoint and account access |
| HTTP 404 | Exact model ID, server port, API base path and Chat Completions support |
| Images unsupported | Set `LLM_USE_VISION=false` and the fallback equivalent |
| Schema/response format rejected | Try supported prompt mode or the compatible adapter's schema-removal options |
| Invalid action JSON | Use a model with stronger structured-output support; check context truncation |
| Local timeout | Increase `LLM_TIMEOUT`; check server load, context size and available memory |
| Valid clicks repeatedly rejected for unfinished work | Follow `[RESUME]` and `[RECOVERY]` diagnostics; finish the resumed activity before changing lessons |

The existing website workflow and action guards apply with every provider. API keys for both selected models are redacted from application logs. Your existing `.env`, browser profile and dependency lock are preserved by this change.

Confirm the selected provider/model from the startup `[LLM] primary=...` line or `--check-env`. `LLM_MODEL` takes precedence over the legacy `GOOGLE_MODEL`; changing only the latter has no effect while `LLM_MODEL` is set. Variables already exported in the launching process take precedence over `.env` because `load_dotenv` does not override them. A `status=blocked` result following `[GUARD]` messages should be diagnosed from that guard reason; it does not by itself establish an API or model-loading failure.

## References

- [Browser Use model adapters](https://docs.browser-use.com/open-source/supported-models)
- [Ollama API compatibility](https://docs.ollama.com/api/openai-compatibility)
- [LM Studio compatible endpoints](https://lmstudio.ai/docs/developer/openai-compat)
- [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

Implementation uses the installed 0.13.10 adapter source as the signature reference. This change has not been exercised against paid provider APIs or a running local model server.

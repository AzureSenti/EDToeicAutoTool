# Reducing token use and continuing with a second API

## What changed

- Detailed UI observations are passed to the next decision once. History keeps short action/outcome notes instead of repeated question, answer-bank and DOM copies.
- Resume guidance repeats the full observation only when the current activity changes; unchanged activities receive a short priority reminder.
- Full lesson source text stays in the runtime cache and is reattached to current lesson observations. Questions, answer choices and source text are not shortened to meet a token target.
- Recent history defaults to 12 items instead of 30. Browser Use history compaction remains enabled. Extra example tool calls are off by default; the action schemas and workflow rules remain available.
- Steps start at least 10 seconds apart by default. Existing browser/LLM work counts toward that interval; the program only waits for the remainder, before observing the page.
- `[TOKENS]` logs report provider-returned input, output and cached input, plus recent/run totals. No extra API request is made to obtain these numbers.

These changes should reduce duplicated input. The size of the reduction depends on the activity, model and provider. No percentage or hard TPM ceiling is guaranteed.

## Configure pacing in `.env`

```dotenv
TOEIC_MAX_HISTORY_ITEMS=12
TOEIC_MIN_STEP_INTERVAL=20
TOEIC_TOOL_EXAMPLES=0
```

`TOEIC_MAX_HISTORY_ITEMS` must be at least 6; 12 is the default. Increase to 20 or 30 if the model loses useful context. Set `TOEIC_TOOL_EXAMPLES=1` if it struggles to produce valid tool arguments. These settings trade prompt size against model reliability.

`TOEIC_MIN_STEP_INTERVAL` accepts 0 through 60 seconds; 10 is the default and 0 disables pacing. This spaces **steps**, not every provider call. An internal retry, fallback or history-compaction call can add requests within a step. It is not a hard rate limiter. The provider's quota can also include other applications using the same project/account.

As a rough starting point:

```text
minimum interval in seconds ≈ typical input tokens per step × 60 / target input TPM
```

For example, 10,000 input tokens per step with a 20-second interval is about 30,000 input tokens per minute for one model call per step. Leave headroom for larger pages, retries and compaction. Inspect your own provider limits and `[TOKENS]` logs instead of assuming this example matches your account.

Pacing reduces token throughput, not necessarily total token consumption. Smaller prompts reduce total usage. Daily request/token limits or a depleted monetary balance require separate handling; waiting a few seconds does not replenish them. The overall `TOEIC_MAX_MINUTES` limit and any website Test timer continue while waiting.

## Use a second API as fallback

Configure one primary and one fallback in `.env`. Keep keys local; never put them in source code, screenshots or shared logs. For example:

```dotenv
LLM_PROVIDER=google
LLM_MODEL=your-enabled-gemini-model
LLM_API_KEY=your-primary-key

LLM_FALLBACK_PROVIDER=openrouter
LLM_FALLBACK_MODEL=your-enabled-fallback-model
LLM_FALLBACK_API_KEY=your-second-key
```

The model IDs above are placeholders. Use exact IDs available to each account. `LLM_MODEL` takes precedence over the old `GOOGLE_MODEL` variable. Exported process variables take precedence over `.env`.

The fallback can use the same provider:

```dotenv
LLM_FALLBACK_PROVIDER=google
LLM_FALLBACK_MODEL=your-enabled-fallback-model
LLM_FALLBACK_API_KEY=your-second-key
```

Supply the fallback key explicitly if you want a different credential. Otherwise the same provider/endpoint can inherit the primary key. **Two Gemini keys in the same project share quota.** Choose an authorized fallback with available capacity, or use a suitable local model. The API's project/model limits still apply. See [Google's rate limits](https://ai.google.dev/gemini-api/docs/rate-limits).

Local fallback example (requires an already running Ollama server and an installed model capable of browser actions):

```dotenv
LLM_FALLBACK_PROVIDER=ollama
LLM_FALLBACK_MODEL=your-installed-model:tag
LLM_FALLBACK_BASE_URL=http://localhost:11434
LLM_FALLBACK_USE_VISION=false
LLM_FALLBACK_TIMEOUT=300
```

Remove stale fallback key/options when changing providers. A text-only fallback disables vision for the whole run. This can affect questions requiring images; the agent must still follow the source/answer rules. Native Ollama inference on a locally installed model does not consume cloud API quota, but depends on local hardware and model quality.

### What happens during a switch

1. The primary model handles decisions normally.
2. If its adapter returns a recognized rate-limit/provider failure, Browser Use retries that decision on the fallback. The browser, locked unit and history stay in place.
3. Subsequent decisions use the fallback for the rest of that run. Auxiliary extraction/compaction follows it from the next step.
4. If fallback also fails, normal failure bounds apply. The program does not rotate endlessly or run two browser controllers simultaneously.

The primary's supported `max_retries` defaults to 1 when fallback is configured; an explicit `LLM_OPTIONS` value takes precedence. Supported failures and timeout limits are described in [MODEL_PROVIDERS.md](MODEL_PROVIDERS.md). Pure website/action errors do not justify a provider switch. A timeout that expires before the adapter returns its error may also prevent a switch.

## Inspect the configuration and logs

```powershell
uv run python agent.py --check-env
uv run python agent.py
```

`--check-env` displays the selected models, timeouts, effective vision and token settings. It does not call either provider or verify quota. The startup `[LLM]` line shows whether fallback is configured. A fallback switch is logged by Browser Use and followed by `[LLM] fallback active`.

`[TOKENS] observed_last_60s` is a local window of usage received by the harness. It is not the provider's quota meter: failed calls, missing usage fields, internal retry charges and traffic from other programs can be absent. Cached input is reported separately and is already included in input tokens; do not add it twice. Provider dashboards remain authoritative.

The patch was reviewed against installed Browser Use 0.13.10 source. Python syntax was checked; automated tests and live API/browser runs were not performed. Existing `.env` secrets and dependency versions were preserved.

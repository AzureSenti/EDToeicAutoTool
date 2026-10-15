# TOEIC Browser Use harness

A local Python harness for the user's current TOEIC unit. Authentication runs deterministically; Browser Use reasons about exercises and calls guarded UI actions. The English rule file is loaded on every invocation.

## Run

Use the existing Python 3.12 environment and pinned Browser Use 0.13.10:

```powershell
uv sync --locked
uv run python agent.py --list-providers
uv run python agent.py --check-env
uv run python agent.py --login-only
uv run python agent.py
```

Configure TOEIC credentials and the selected model locally in `.env`, following `.env.example`. The harness supports Google, OpenAI, Anthropic, OpenRouter, DeepSeek, Groq, native Ollama, LM Studio, and other OpenAI-compatible servers. See [MODEL_PROVIDERS.md](MODEL_PROVIDERS.md) for configuration examples, local model setup, structured-output modes and independent fallback providers. Existing `GOOGLE_MODEL`, `GOOGLE_API_KEY` and `GOOGLE_FALLBACK_MODEL` configurations still work when the new settings are absent.

Do not paste credentials into prompts or rule files. `--list-providers` requires no credentials; `--check-env` validates configuration and constructs the selected adapters without making API requests. `--login-only` only requires TOEIC credentials. Close any browser left by an earlier harness process before reopening the same profile. The process lock prevents simultaneous harness runs; it does not replace Chromium's profile lock.

Exit codes: `0` for verified scope completion or a successful diagnostic command, `2` for incomplete/blocked work, and `130` for interruption. Reaching the step/time budget is not completion.

## Workflow confirmed through the real interface

### Passive answer data (2026-10-15)

The user permits reading answer data provided it does not activate Show/See Answer
and clear entered responses. `TOEIC_ANSWER_DATA_ENABLED=1` (default) enables
`answer_data.py`; set it to `0` in `.env` to disable it. Start normally with
`uv run python agent.py`. No new dependency or extension installation is required.

This is a separately implemented passive reader, informed by the response shape
in [EDAns](https://github.com/nvbangg/EDAns). It reads already-completed JSON
responses for the recognized `GetItem` endpoints on `*.engdis.com`. It does not
copy the extension's URL rewriting, request replay, token storage, Space shortcut
or automatic drag behavior. A separate loopback CDP connection avoids replacing
Browser Use's network/download callbacks; it observes existing and newly created
page tabs. It never sends a website request, reloads a page, changes an answer,
clicks reveal/grade controls, or submits work.

Only recognized radio/checkbox data is used: explicit correct/incorrect flags,
a question text, and the entire unique option set must match a rendered question
group. Cache entries are scoped to a tab/document and bound to the matched
unit/lesson/step/question; newer requests invalidate older answers, and unmatched
or expired data is discarded. Hints go to the agent automatically before its
next step. It must still enter and confirm answers through normal guarded UI
actions, then Next/final Submit. Matched hints can replace audio inference for
those questions; unmatched questions use normal reasoning/transcripts/audio.
One action per agent step, no Check Answer, no Show Answer, and unit boundaries
remain in force.

Limitations: normal responses may omit answer flags (EDAns requests a different
API mode). This reader deliberately does not reproduce that request. Missing
question text, ambiguous/duplicate choices, dropdowns, drag/drop, image-only
options, other response schemas/domains and inaccessible frames fall back to
the existing workflow. Requests completed before the observer attached are not
replayed; do not restart/reload a test merely to obtain hints. This is not full
EDAns parity or a guarantee of correctness/completion. Live TOEIC response
coverage still needs validation; local tests use synthetic response/DOM fixtures.

Validation also includes real Chrome/CDP transport with intercepted fixture
responses, two page tabs, preserved existing radio selection, and an assertion
that the observer sends no duplicate API requests. Run it with
`uv run python tests/answer_data_browser_smoke.py`; it creates and closes only
an isolated headless test profile, not the learning browser.

Look for `[ANSWERS] response inspected; recognized_groups=N`, then
`[ANSWERS] matched_groups=N`. Zero matches or an observer error should not stop
the run or cause repeated inspection. No headers, tokens, raw response bodies
or request URLs are written to diagnostics. Matched answer text is sent to the
configured agent model and can appear in optional conversation logging. The
in-memory cache is cleared on shutdown; only the observer connection is closed.

### Previously observed UI behavior

1. Member Login can redirect to a separate Notifications Center origin.
2. The profile reminder's **Hide message** control leads to the course page.
3. The current Continue carousel identifies the unit. The module heading and All Units cards are separate UI elements.
4. Lessons contain Explore, Practice and Test, with their own introduction screens.
5. Next can update the question number before replacing the question body.
6. Custom dropdown options must be scoped to the active blank; identical words can also appear in the source text.
7. A successful drag places the answer text inside the target; the bank can shift after each drop.
8. Check Answer displays feedback. See Answer is a separate, forbidden control.
9. Leaving incomplete Practice can open a Reminder listing missing activities. Dismissing it does not complete them.
10. A submitted lesson quiz can display a perfect score while the lesson remains In Progress because Practice is incomplete.

These observations informed the code changes. They are not a claim that the revised Python harness has completed a full live run.

## Changes based on that inspection

| Area | Behavior |
| --- | --- |
| Login | Detect the observed Notifications Center UI, close its verified dismiss control once per message, and continue waiting for a stable course page |
| Unit detection | Read the current carousel's unit label and the learning menu's unit identity; avoid treating the module heading as a unit title |
| Stable state | Wait for rendered content to settle; do not accept a new question number with the previous question body |
| UI inspection | `inspect_toeic` returns the current prompt, answer state, dropdown choices, target IDs, lesson indicators and reminders |
| Dropdowns | `answer_dropdown` opens the observed blank, returns its visible choices, scopes selection to that blank, and confirms the selected value |
| Drag/drop | Resolve exact bank text and an observed target ID without extra element-selection LLM calls; confirm target text after the physical drag |
| Completion | Recognize completed non-speaking lessons separately from a lesson test score; retain the configured Unit Test requirement |
| Prompt | Load the reusable English rules, distinguish Practice's Check from Test's Next/Submit, and handle Intro, media-only Practice and Reminder flows |

## Tools and files

- `agent.py`: one browser startup, login, model configuration, bounded run and diagnostics.
- `authentication.py`: trusted credential submission, bounded redirects, notification dismissal and tab recovery.
- `browser_dom.js`: rendered-UI inspection and the existing local credential form adapter.
- `ui_state.py`: stable-content waits, concise observations, and deterministic element helpers.
- `exercise_tools.py`: action guards, inspection, scoped dropdown selection and physical dragging.
- `quiz_navigation.py`: question-count decisions and visible Test answer checks before Next/Submit.
- `drag_state.py`: separates entered drag tiles from the site's current-task completion evidence.
- `run_state.py`: immutable unit identity, completion evidence and stalled-action detection.
- `workflow.py`: task prompt and adapter instructions, reading `TOEIC_BROWSER_AGENT.md`.
- `TOEIC_BROWSER_AGENT.md`: reusable English instructions, without current progress.
- `settings.py`: local configuration and redacted logs.
- `llm_config.py`: provider definitions, environment parsing, legacy compatibility and vision/timeout policy.
- `llm_factory.py`: construction of the selected Browser Use model adapters.
- `MODEL_PROVIDERS.md`: cloud API and local model configuration examples.

Example custom calls, using identifiers and choices actually returned by the current page:

```text
inspect_toeic(reason="Read the current question and selected answers")
advance_test(reason="Every visible Test question has an entered answer")
read_transcript(reason="Read and retain this lesson's source before answering")
lock_current_unit(unit_title="<observed current unit>")
answer_dropdown(blank_id="<observed blank ID>")
answer_dropdown(blank_id="<same blank ID>", option_text="<visible option>")
drag_and_drop(source_description="<exact bank text>", target_description="<observed target ID>")
```

Do not reuse IDs or coordinates across pages without reading the current UI. A dropdown or drag tool failure leaves its outcome unconfirmed; inspect the page before another attempt.

## Completion scope

Speaking remains excluded. The lesson menu must mark every required non-speaking lesson Completed. The harness does not equate a lesson score with unit completion.

`TOEIC_INCLUDE_UNIT_TEST=1` is the default. Set it to `0` only when the user explicitly excludes the unit test. The observed Unit Test menu exposes a Start state. Its submitted-result layout has not been inspected during this work. An unrecognized result therefore remains unverified; the harness must report it rather than fabricate success. A verified site-specific `TOEIC_COMPLETION_SELECTOR` can still identify genuine unit-level completion.

An optional selector is not a shortcut around evidence. Point `TOEIC_UNIT_SELECTOR`, `TOEIC_AUTHENTICATED_SELECTOR`, or `TOEIC_COMPLETION_SELECTOR` only at UI elements that have actually been inspected and whose meaning is established.

## Login and session handling

Credentials stay out of model prompts and action parameters. Submission is restricted to configured exact HTTPS credential origins. The notification origin is used only to close the observed message; credentials are never released there.

One credential submission stays pending until authentication is confirmed. Errors, active-session warnings and uncertain submission do not trigger blind re-entry. Existing learning tabs are preferred; unrelated restored tabs are preserved. Login success requires stable learning UI evidence and verified focus.

The notification adapter is deliberately specific to the observed profile reminder. If another kind of interstitial appears, inspect its visible controls before adding support. It is not treated as a generic permission or terms-acceptance handler.

## Diagnostics and limitations

Logs are written under `logs/<run>/`. `state.json` records diagnostics for that run; a new invocation reobserves the site. Credentials and common encodings are redacted. Conversation/GIF capture stays opt-in through `TOEIC_DEBUG_ARTIFACTS=1`.

Known boundaries:

- The deterministic dropdown/drag adapters support the observed TOEIC layout. Unknown layouts report a diagnostic instead of guessing a target.
- Browser screenshots do not supply audio comprehension. Use a visible transcript or report inaccessible listening material.
- Generic UI actions handle radio buttons, checkboxes, navigation, Play and transcript controls. These paths were not all re-exercised in this inspection.
- The deterministic DOM inspector traverses open shadow roots and same-origin frames. Cross-origin learning content may require a separate adapter.
- The worker cannot edit arbitrary files. It returns reusable knowledge proposals; a coordinator must review and merge them into the rule file. The next run loads that updated file.
- Only one agent/process may control the browser session at a time.

## Validation status

The real site was used to observe login, notification dismissal, unit/lesson navigation, Intro screens, dropdown answering, Check feedback, missing-work reminders, physical dragging, quiz submission and a result screen. No eye/See Answer control was used.

The popup/transcript/Test fixes have 60 passing Python tests and 19 passing offline Chromium DOM fixtures. These cover delayed/background popups, wrong-unit rejection, uncertain clicks, same-tab redirects, a closed popup, bounded hung DOM calls, timer-insensitive stability, transcript opening/caching, unanswered test groups, and premature test exits. The installed browser-use 0.13.10 API signatures are checked from its source. A full Python agent run remains a separate live acceptance test.

## Separate Unit Test tabs

`tab_flow.py` records the lesson target and open targets before Unit Test Start. It follows the UI-created popup through System Check and waits for the visible `#toeicTestWrapper h1` to identify the locked unit. It explicitly switches browser-use focus before returning an observation. The popup's document title can be simply `Test`; the verified unit heading supplies positive identity.

`TOEIC_TRANSITION_TIMEOUT=90` controls bounded recovery after transient observation failures. Each DOM probe also has a real timeout, so an unresponsive CDP call cannot defeat that budget. A clock changing every second does not count as unstable question content. There is no automatic reload, guessed URL, repeated Start, or credential submission during recovery.

After the actual result, call `return_to_lesson(reason="Inspect saved Unit Test progress")`, open the lesson menu, and verify completion. Returning does not mark the test complete or close it. The existing popup identity is retained to prevent duplicate launch.

Look for `[TABS] Unit Test launch armed`, the waiting diagnostics (target IDs, opener IDs, focused target, redacted URLs), and `Unit Test ready` in `logs/<run>/session.log`. A final timeout keeps the tabs available and reports a blocker instead of restarting authentication. Never infer success from Welcome, a click, or a blank test tab.

Run validation with `uv run python -m unittest discover -s tests -v`. Run the agent with `uv run python agent.py` after stopping any other controller of the same browser/profile. No dependency versions changed for this fix.

If you explicitly want guesses when Listening has neither accessible audio nor a transcript, run `uv run python agent.py --guess-unavailable-listening`. The flag is off by default and applies only to unavailable Listening, not Reading. The agent must describe those answers as guesses.

## Listening source and Test flow

The observed Unit 5 Listening paper icon is `#seeAll` (See Text), not `#SeeAnswer`. Its empty accessible name made the old generic guard reject it. `read_transcript(reason=...)` opens that exact control, reads the rendered `#textContainer`, and keeps the source under the current unit/lesson identity. It does not read hidden answers. Later observations for that lesson, including its Test, reattach the source so playback is not mistaken for comprehension. A Practice Next action is blocked while a recognized available source has not been read through the tool.

An active lesson Test or Unit Test uses answer → observe → Next, ending with Submit. It does not require Check or searching for a transcript. Leaving an active test through the lesson/step menu, its identified exit controls, or switching away is blocked; a genuine unrecoverable issue can still be reported with a failed `done` result. Unit Test Next/Submit also rejects unanswered visible radio groups. The source cache is local to one run; restarting reobserves the site.

Unit Test completion is recognized from its visible View Results link in the locked lesson menu, without opening the answer-review page. A lesson Test score alone remains insufficient for unit completion.

## Preventing premature Test submission

The supplied failure log showed the model inventing a three-question total and clicking `#learning__tasksNav_s`, a Submit control available before the end. It then tried to confirm the site's unanswered-questions warning; the unnamed input button was rejected repeatedly until stalled-action detection stopped the run.

Prefer clicking the visible Next or final Submit button. `advance_test(reason=...)` is an optional helper that reads the rendered current/total counter (including question ranges in a Unit Test), checks visible entered responses, and discovers a navigation button. Both paths validate answers and counts. A correctly identified indexed click retains its target; it does not require automatic discovery to find that same button again. An early Submit proposal uses Next when the current answers are entered. At the displayed end, explicit unanswered markers in the visible question picker block submission. A missing counter or unfamiliar answer layout produces a diagnostic, never a guessed submission.

If the site still reports unanswered questions, the adapter cancels using the uniquely identified Cancel/Stay control, including controls inside the same-origin warning iframe. It discards the pending model action before looking up a stale index or counting repeated clicks. The observation tells the worker to finish or revisit missing questions. Unknown or ambiguous cancellation controls remain blocked; OK/Submit is never a fallback. Input-button captions are now read from `value` as well as text/ARIA labels.

Look for `[TEST] model navigation proposal`, `current/end/total`, and `unanswered-questions warning` in the session log. This patch was reviewed against the supplied log and installed Browser Use API source. Its syntax was checked; automated tests and a live agent run were not performed for this change. Earlier validation results above predate this patch.

## Drag bank recognition and unfinished-task protection

The subsequent log showed two drag tool failures before any mouse operation, followed by the model clicking Next to bypass the activity. The custom tool's early rejection messages were not recorded in `session.log`. Read-only inspection of the matching exercise found a concrete selector mismatch: the bank is under `#bankContainer` / `.prMT_T2T__wordsBankWrapper`, and its inner `.dndZone` has an `undefined_N` ID. The old adapter searched only `.dndZone[id^="bank_"]`, so it found no source tiles and incorrectly included the bank among answer targets.

The DOM adapter now identifies both observed bank layouts, returns fresh source/target selectors, excludes bank zones from targets, and separates row prompts from actual placed `.dnditem` tiles. The drag tool resolves those current selectors, checks for covered/clipped endpoints, and confirms an actual tile inside the destination after the physical drag. Every preflight rejection is logged with its reason; successful mouse dispatch, confirmed placement, and the site's task progress are reported separately.

Next and lesson/step/question changes are blocked while a drag activity has empty targets or lacks the current task's Completed indicator. The guard retains positive completion evidence for the same activity and unchanged placements when the picker closes. A changed answer or an explicit incomplete indicator invalidates that evidence. Unknown layouts remain unresolved with a diagnostic; Check Answer alone cannot bypass this guard.

This change uses the supplied failure log and a read-only inspection of the live matching DOM. Python and JavaScript syntax were checked. No automated tests or full agent run were performed for this patch.

## Resuming with a different model

The supplied early-stop log contained valid model actions, followed by repeated attempts to open Lesson 1 while Continue had resumed an unfinished drag activity in Lesson 4. The guard correctly rejected leaving that activity. However, rejected clicks entered the same stall counter as dispatched actions, and the model kept following an obsolete lesson-order plan. The run stopped at step 8 with `status=blocked`.

Before each model step, the runtime now supplies the verified current unit/lesson/step and resume guidance. While an unfinished drag task or Test requires staying in place, it puts that current activity first in Browser Use's plan. The temporary priority is released once navigation is permitted. The assignment still covers the remaining non-speaking work; it does not require restarting at Lesson 1 or revisiting Completed lessons.

Rejected navigation away from unfinished drag work triggers a fresh observation and a clear recovery instruction: the requested click was not executed, and the worker must finish the active task. These rejections do not count as dispatched mouse actions or technical tool failures. An independent six-rejection limit for unchanged activity/placements prevents endless model retries; opening a menu or selecting another blocked index does not reset it. The unfinished-task guard remains enforced. Other tool/API failures retain their existing limits.

Look for `[RESUME] live activity`, `[RESUME] plan prioritizes`, and `[RECOVERY] unfinished-drag navigation rejected` in `session.log`. This change was reviewed against the failure log and installed Browser Use 0.13.10 planning/message-state code. Python syntax was checked; no automated tests, provider requests, or live agent run were performed for this patch.

## Token usage and a second API

See [TOKEN_BUDGET.md](TOKEN_BUDGET.md) for configuration examples. Current defaults keep 12 history items, omit extra example tool calls and space step starts by at least 10 seconds. Detailed current observations use Browser Use's one-time read-state channel instead of accumulating repeated full snapshots in history. Transcript/source caching and exercise guards remain active. Use `TOEIC_MIN_STEP_INTERVAL=20` for slower pacing, `0` to disable it, and inspect `[TOKENS]` / `[PACE]` logs. Pacing is not a hard TPM cap and does not restore exhausted daily quota.

The existing independent fallback handles recognized rate-limit/provider failures without restarting the browser or task. The harness now reduces default primary SDK retries when fallback is configured, allows time for both sequential calls, and moves auxiliary extraction/compaction to the active fallback on the next step. Configure `LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_MODEL` and `LLM_FALLBACK_API_KEY` in your local `.env`; no fallback credential was added by this patch. Two Gemini keys in one project share rate limits.

Python syntax was checked. No automated tests or live provider/browser runs were performed for this change.

## Dropdown references and leaving the browser open

The supplied step 66/67 log showed the model repeating `DDLOptions__selected_aid_` after an unknown/stale-blank rejection. The old adapter accepted only the outer `.prFITB__DDLOptionsW` ID and counted these rejected custom-tool arguments before dropdown resolution, so the run ended with the generic no-progress message. This demonstrates an interaction between the model's bad reference and brittle harness recovery; it does not establish that a different model is required.

Dropdown observations now expose a canonical `id`, 1-based `number`, fresh rendered selector, actual visible descendant `aliases`, selected value and open options. `answer_dropdown` accepts the canonical ID or number. It can resolve an observed nested ID to its owner; a repeated alias requires a unique open owning dropdown or an explicit number. A nonexistent ID is never guessed from text similarity or merely from a matching option elsewhere. Ambiguous/stale requests return current dropdown details without a mouse click and without entering the physical-action repetition counter. Browser Use's existing bounded error handling still applies. `[DROPDOWN]` logs show resolution, preflight rejection and verified selection separately. Site completion checks remain separate from selection.

The pinned Browser Use 0.13.10 local watchdog dispatches a browser-kill event for an owned local process on `BrowserStopEvent`, without checking the session's keep-alive flag. The old unconditional `browser.stop()` cleanup could therefore close the browser despite `keep_alive=True`. The relevant upstream code is [LocalBrowserWatchdog](https://github.com/browser-use/browser-use/blob/main/browser_use/browser/watchdogs/local_browser_watchdog.py); the installed pinned source was used for this diagnosis.

The harness now launches its dedicated visible browser via detached `subprocess.Popen` with no asyncio subprocess pipes, then attaches Browser Use over loopback CDP with external process ownership. Cleanup releases the CDP connection and does not terminate that browser. The same policy applies to successful completion, blocked/error results, time limits and normal interruption. No additional LLM calls run after the worker stops. You can inspect the exact page or finish manually, then close the browser yourself. Browser/OS crashes or an external process manager forcibly killing the browser cannot be prevented by this policy.

A new run can reconnect using the same dedicated profile's validated `DevToolsActivePort` endpoint. Only loopback and the matching browser endpoint are accepted. If that profile is still open but not attachable (including a browser launched by an older harness), the program reports a clear blocker and leaves it untouched; finish manual work and close that browser before restarting. It does not delete profile locks, kill other Chrome processes, or fall back to a temporary profile. Optional `TOEIC_BROWSER_EXECUTABLE` selects an installed Chrome/Chromium executable; otherwise the pinned package's existing executable discovery is reused.

This patch was reviewed against the supplied log and installed library code. Python/JavaScript syntax was checked; no automated tests or live agent/browser run were performed. The exact failing live dropdown DOM has not been inspected for this patch, so unknown layouts still require a fresh observation. Existing `.env` credentials and browser profile contents were preserved.

## Repeated advance_test / inspect_toeic recovery

The September 25 log shows Test navigation rejected because current/total question counts were unavailable. The outer action guard returned a terse error before the custom navigation tool could attach its observation. Alternating inspection and navigation also bypassed the physical-action repetition counter.

The rendered counter reader now handles numbers split across nested spans in the learning navigation, excludes fractions inside the question and hidden counters, and rejects conflicting counts. Both explicit `advance_test` and ordinary Next/Submit proposals use the same settled-state validation. Observations expose `testAdvance.ready`, `action` and `blocker`; an empty answer must be entered before advancing. Three answer/count rejections on unchanged question/answer state stop the run with a diagnostic instead of looping. Inspection, timer changes and changed reason strings do not reset this budget. Automatic button-discovery failures return a current-index recovery instruction without consuming that budget; Browser Use's normal consecutive-error limit still applies.

Look for `[TEST] advance rejected=.../3`, `count`, `counter evidence`, and `reason` in `logs/<run>/session.log`. `state.json` records `test_advance_rejections`. If the counter remains unavailable, report that diagnostic and inspect the rendered navigation layout; do not bypass the guard or assume Submit is correct because it is visible. Restart the worker with `uv run python agent.py --guess-unavailable-listening` to retain the authorized fallback for inaccessible Listening; the normal startup resumes the existing profile and locks the current unit.

Validation: 74 Python tests and 23 offline Chromium DOM fixtures pass, including split/ambiguous counters, unanswered dropdowns, grouped Unit Test questions, alternating rejected actions and one-click Next/Submit. Existing test doubles were updated for the current answer-entry guards, source retention, drag hit-testing and dynamic Agent keyword options. No dependency changes or live model calls were made. The failing live Chrome tab was not available through the connected browser tool, so a full live Unit 5 run has not been verified by this patch.

## Listening without a website transcript

`listen_to_audio(reason, media_number=0)` reads the current audio/video player's actual file and sends its bytes to a separate Google audio model. It returns a complete transcription for the browser agent to reason from alongside the question and choices. It does not select answers, click Play, advance the test, access hidden answer keys, or request microphone access. Speaking remains skipped. When no matched passive answer data is available, use the visible lesson transcript first when it is complete; in Tests without transcript controls, try real audio before an explicitly authorized guess.

Run normally with `uv run python agent.py`. Listening is enabled by default. When the primary/fallback is Google, its model/key are inherited; the chosen model must support audio input. To choose an independent audio model, including when browser reasoning uses another provider, configure these in the local `.env` (see `.env.example`):

```env
TOEIC_AUDIO_ENABLED=1
TOEIC_AUDIO_MODEL=your-google-model-with-audio-input
TOEIC_AUDIO_API_KEY=your-google-api-key
```

The key falls back to `GOOGLE_API_KEY` or the configured Google provider key. An OpenAI/local-provider key is never reused as a Google key. Set `TOEIC_AUDIO_ENABLED=0` to disable audio processing. The original optional `--guess-unavailable-listening` flag still controls whether guesses are permitted after audio genuinely fails. Audio has its own Google request/quota; it does not inherit the browser agent's provider failover.

The adapter uses only source URLs found on media elements in the active page, open shadow roots or visible same-origin frames. It first reads through the page, then attempts anonymous Chrome CDP retrieval for HTTP(S) media that cannot be fetched through the page. No source URLs, signed query strings, cookies, password or account identifiers are included in the audio-model request. Bytes and transcriptions remain in process memory; the tool result contains the transcription. Explicit conversation logging can therefore retain that text. Repeated identical clips reuse a content-hash cache; the current tab, question and media source are checked before sending and after receiving. A changed context discards the result. Two failures per question block further audio retries.

Limits: 12 MiB per file, five minutes when duration is known, 35 seconds retrieval and 65 seconds model timeout. Oversized, partial, silent, blocked or truncated results are not reported as successful listening. Standard audio files, MP4/WebM videos with audio, and fetchable Blob files are supported. DRM, MediaSource/live streams, URL-selected segments and players inside inaccessible cross-origin frames are not supported by this first implementation. It does not record system sound or provide a WASAPI/virtual-cable fallback. If the player has not loaded its source, the agent may use visible Play once and inspect again. No automatic replay loop or login recovery is triggered by a media failure.

Diagnostics: look for `[AUDIO]` in `logs/<run>/session.log`: configuration availability, media number, byte count, MIME type, cache hit, completion, or bounded failure. A provider failure requires checking the chosen audio model, key and quota; it is not evidence that the audio was heard. Do not enable CDP wire logging to troubleshoot signed media URLs.

Validation commands:

```powershell
uv run python -m unittest discover -s tests -q
# With Playwright available to Node:
node tests/dom_fixtures.cjs
node tests/audio_fixtures.cjs
```

The new audio fixture uses only a local synthetic WAV and headless Chrome, testing full-byte retrieval without Play, Blob media, stale sources, size limits and the installed CDP streaming API. Provider tests mock Google and verify inline bytes, cleanup, truncation/silence handling, caching, changed tabs/questions and retry limits. No live TOEIC exercise or paid Google audio request has been validated by this implementation. `google-genai==1.65.0` is now an explicit dependency; this is the same version already pinned transitively by Browser Use, not an SDK upgrade.

## October 3 live regression fixes

The September 26 failure discarded the model's concrete Submit index and sent it back through the same unsuccessful automatic button search. Normal indexed Next/Submit clicks now retain their target after unit, answer and counter validation. Automatic discovery recognizes labeled controls beyond fixed IDs, removes nested wrapper duplicates and excludes covered controls. A changed question invalidates the old click. An unanswered-submission warning is cancelled immediately after a dispatched action when observed.

Live testing also reproduced a separate unsupported legacy drag layout in Lesson 6 Test. It uses anonymous `.TTpanswerDiv.droptarget` blanks and `.wordBankTile` words. A placed word remains under the bank in DOM, changes to `.wordBankTilePlaced`, and is positioned over its blank. The adapter now identifies these blanks and confirms a placed word only when its rendered center belongs to exactly one target. Clicking a bank word, or merely seeing it disappear from the available bank, does not establish an answer. Test drag guidance no longer asks for Practice-only Check/Completed indicators.

Validation on October 3: 90 Python tests and 29 offline Chromium DOM fixtures passed. Coverage includes indexed Submit with missing/duplicate automatic candidates, premature submission, missing answers, changed questions, cancellation, legacy drag success/no-op, and browser endpoint validation/reuse. Four bounded runs of the actual configured Gemini agent exercised login, notification dismissal, resumption, modern and legacy drag layouts, Next and final Submit. The final run (`logs/20261003-124312-648679`) confirmed both legacy blanks, advanced from question 3/4, submitted at 4/4, and reached the Lesson 6 result page. Earlier runs intentionally exposed the legacy-layout errors fixed above. The browser survived each stopped worker and subsequent runs reattached to the same tab without logging in again.

These were bounded regression runs, not a full-unit completion audit or a test of every provider/fallback. Existing credentials, persistent profile and default run limits were retained; limits were overridden only in the test processes. Reusable UI rules are maintained in `TOEIC_BROWSER_AGENT.md`.

## October 7: stopping after repeated radio selection

**Current workflow override:** the user subsequently chose to skip Check Answer entirely. Radio recovery now directs the worker to remaining unanswered groups and then Next, without grading or correctness retries. The historical diagnosis below describes the earlier Check-based workflow.

The supplied steps 79–82 and `logs/20261007-104119-175722/state.json` identify a deliberate no-progress stop in Unit 7, Lesson 4 Practice, task 5/5. The model repeatedly requested input `question-1_answer-2`. Screenshot capture timed out at 10:55:48, but Browser Use recovered enough to run step 82; the terminal reason at 10:55:50 was the harness's repetition guard, not the screenshot exception. A timeout stack trace alone is therefore not a diagnosis of the final stop. Other saved runs show different causes, including repeated unit locking, interruption, or model termination after another-unit navigation was refused.

The harness now intercepts a click on an already-selected radio input (or its explicit label), confirms its live `checked` property on a settled page, and returns the current answer-group status without dispatching another click. `radioProgress` lists selected option IDs and unanswered groups. TOEIC's per-option names are grouped using its observed `question-N_answer-M` identity. Practice guidance points to the remaining groups and then Check Answer; Test guidance uses validated Next/Submit. Selected does not mean correct, and the tool never automatically checks, submits, reveals answers, or advances in this recovery branch. Different answers and checkbox toggles remain available.

Duplicate-radio recovery has a separate six-request budget tied to actual answer/question state. Inspection, changing the browser index or a timer cannot reset it; changed answers/questions can. Repeated failure still stops with a specific explanation. `[RECOVERY] selected radio=...` logs the skipped duplicate and missing groups. `state.json` now includes `radio_recovery_attempts` and `last_stall` (action/control, location and counters). Generic no-progress stops also record their trigger counts. Screenshots remain enabled for questions that need visual information; no library files or timeout settings were changed for this patch.

Validation uses the actual guarded-tool path with mocked browser/model operations, plus a local Chrome DOM fixture that confirms live radio properties without HTML `checked` attributes. Tests cover recovery, remaining-group guidance, bounded retries, changed questions, alternative answers and labels. The specific live Unit 7 page has not been re-run by this patch.

## Answer then Next, without Check Answer

The current user-selected Practice workflow is: enter every response, verify that the radio/text/dropdown/drag input actually took effect, then Next. Check Answer clicks are blocked by label or observed DOM metadata, including an icon nested inside `#CheckAnswer`. System Check, checkbox toggles and answer options containing the word "check" are not treated as grading buttons. See Answer remains forbidden.

All active prompts, radio recovery and drag guidance follow this policy. A Practice drag requires actual answer tiles in every target; it no longer waits for the per-task Completed marker as a navigation prerequisite. Failed or ambiguous input still requires fixing. The worker does not redo entered responses because a correctness indicator is wrong. Test Next/final Submit and all-answer validation remain in place.

Saved lesson/unit completion is still checked from the website. If a particular activity requires Check to record completion, the worker must report that limitation instead of overriding the user's choice or claiming completion. This change does not guarantee that every site activity can finish without grading. No new option or dependency is needed; restart the existing worker with `uv run python agent.py` to load the updated policy.

# TOEIC Browser Use harness

A local Python harness for the user's current TOEIC unit. Authentication runs deterministically; Browser Use reasons about exercises and calls guarded UI actions. The English rule file is loaded on every invocation.

## Run

Use the existing Python 3.12 environment and pinned Browser Use 0.13.10:

```powershell
uv sync --locked
uv run python agent.py --check-env
uv run python agent.py --login-only
uv run python agent.py
```

Configure credentials and the Google API key locally in `.env`, following `.env.example`. Do not paste them into prompts or rule files. `GOOGLE_MODEL` and optional `GOOGLE_FALLBACK_MODEL` retain their existing behavior. Close any browser left by an earlier harness process before reopening the same profile. The process lock prevents simultaneous harness runs; it does not replace Chromium's profile lock.

Exit codes: `0` for verified scope completion or a successful diagnostic command, `2` for incomplete/blocked work, and `130` for interruption. Reaching the step/time budget is not completion.

## Workflow confirmed through the real interface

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
- `run_state.py`: immutable unit identity, completion evidence and stalled-action detection.
- `workflow.py`: task prompt and adapter instructions, reading `TOEIC_BROWSER_AGENT.md`.
- `TOEIC_BROWSER_AGENT.md`: reusable English instructions, without current progress.
- `settings.py`: local configuration and redacted logs.

Example custom calls, using identifiers and choices actually returned by the current page:

```text
inspect_toeic(reason="Read the current question and selected answers")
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

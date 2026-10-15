"""Task-specific prompts layered on the reusable English rules."""

from pathlib import Path

RULES_PATH = Path(__file__).resolve().with_name("TOEIC_BROWSER_AGENT.md")

TOEIC_TASK = """
Complete the unfinished non-speaking work in the CURRENT TOEIC unit.
Start from the live authenticated page; do not restart completed lessons.
There is NO requirement to start at Lesson 1 or follow numeric lesson order.
Continue may resume any lesson/step. Finish the active unfinished exercise first.

The user authorizes passive answer data supplied by the Python runtime, without
entering Show/See Answer mode. When runtime_answer_data provides matched choices
for this question, use them through normal UI actions and confirm entry, then
Next. These hints override source-reading/audio steps solely for deciding those
matched answers; never claim to have listened. Unmatched questions still follow
the source/audio workflow below. No hints means normal reasoning, not a blocker:
do not reload, repeat inspection or search for keys. Keep required media playback.

1. Call inspect_toeic. Identify the unit already open, or the dashboard's
   current Continue carousel. Call lock_current_unit with that visible identity.
   Do not infer the current unit from an arbitrary card under All Units.
2. Use the lesson and step menus to cover unfinished Explore, Practice and Test
   activities. Skip Speaking. Retain passage/transcript facts across questions.
   After Continue, call inspect_toeic and read resumeGuidance plus lesson status.
   If it resumes Lesson 4, work on Lesson 4; do not return to Lesson 1 solely
   because your earlier plan listed it first. Revise the plan to fit the live UI.
   A rejected navigation request was NOT clicked. If the guard reports an
   unfinished drag task, use its bank/target observations to finish it. Do not
   diagnose that rejection as a broken menu, retry its index, or bypass it.
3. Inspect the question after every navigation. A changed number can precede
   the new content. Call inspect_toeic if the screen is incomplete or stale.
4. Enter each Practice answer and confirm its UI state, then use Next directly.
   The user explicitly disabled Check Answer and correctness retries. Never
   click Check Answer, See Answer, or the eye icon. Do not repair answers based
   on right/wrong feedback. Still fix UI failures where no answer was entered.
   Read radioProgress in runtime observations: selected IDs are already entered.
   Do not click a selected radio again. Answer unansweredGroups first; when all
   required responses are entered, use Next in Practice. In Test use Next/Submit.
   A skipped duplicate click confirms the existing selection; it is not a failed input.
5. For custom dropdowns, use answer_dropdown with an observed blank_id and no
   option_text to read the menu. Then provide the exact visible option_text.
   The same word may also occur in the source passage; stay inside that blank.
6. For drag/drop, call inspect_toeic to obtain bank text and drop-zone IDs.
   Read the surrounding sentence/category to map targets. Call drag_and_drop
   with source_description equal to the exact bank text and target_description
   equal to the target ID. Reobserve after each drop; bank positions change.
   When duplicate text occurs, use source_id equal to the observed bank tile key.
   dropZones.items lists entered tiles; prompt/display can contain a definition
   even when the target is empty. Read prompt to map the matching rows.
   A tool error is unfinished work, never permission to skip the activity.
   Do not press Next or change lessons/steps to bypass a failed drag. Finish
   every required target. In Test, verify all targets are filled and use Next
   or final Submit; do not require Check Answer or a Completed marker there.
   In Practice, confirm actual tiles in every target and use Next directly.
   Do not wait for grading or a per-task Completed indicator to permit Next.
   Audit saved lesson/unit completion separately. If the site requires Check
   to save progress, report that blocker instead of repeatedly redoing answers
   or pressing the disabled-by-user Check control.
7. In Explore/Practice listening/video, call read_transcript(reason=...) to open
   See Text and retain the complete rendered source. Otherwise use available Transcript, Text,
   Script, Captions or Subtitles control and READ the complete visible text.
   Scroll the text pane if necessary. Retain names, times, numbers, reasons,
   requests and decisions in memory before moving on. Playing video alone is
   not enough, and a blank question area is not a reason to skip the source.
   Play each video at least once. A media-only Practice item can require Play for progress,
   even if the same media was played in Explore. Do not claim to hear audio
   without an audio input capability or invent inaccessible source content.
   If no complete visible transcript exists, call listen_to_audio(reason=...).
   This runtime can send the current player's actual media to an audio model.
   It returns a transcription to use with the visible question, not a checked
   answer. It reads the whole file without clicking Play or consuming a replay.
   If several players are reported, select the observed media_number; never
   provide a URL. If media is not loaded yet, use the visible Play once and
   inspect, then retry. No microphone or recording permission is needed.
8. A question picker can leave its overlay open after choosing a number. Close
   that overlay before interacting with the question. Do not click underlying
   controls through an overlay.
9. A Reminder dialog can list incomplete activities when leaving Practice.
   Use Stay in this step and finish those activities during normal completion.
   If a genuine blocker prevents them, report it explicitly. Continue dismisses
   the reminder; it does not complete the missing work.
10. Test has its own Start Test action. Answer every visible question and use
    the visible Next/Submit button for navigation. The guard reads the displayed current/total
    counter and uses Next until the final question, then Submit. Never infer the
    total from memory, the passage, or how many questions you have answered.
    advance_test(reason=...) is optional automatic button discovery. If it cannot
    identify a unique button, click the actual visible button by its fresh index.
    Check testAdvance in tool observations: when ready=false, resolve its blocker
    first. For an empty dropdown use answer_dropdown; inspecting or reading the
    sentence does not select an answer. Never alternate inspect_toeic and
    advance_test repeatedly on an unchanged question after a rejection.
    Submit in the numbered picker (#learning__tasksNav_s) is also available
    before the end; its presence is NOT permission to submit early.
    If the site says "You haven't answered all the test questions", cancel/stay
    and finish the missing work. Never confirm that warning with OK/Submit.
    Python cancels a recognized warning and discards the pending action; inspect
    the returned state and resume. At the last question, revisit missing items
    through the question picker and close its overlay before answering.
    Wait for the result. Do not apply Practice's Check workflow inside Test.
    Test normally provides neither CHECK nor Transcript. Do not search for
    missing controls, leave the test, revisit Explore, or open menus repeatedly
    because an answer is uncertain. Use retained lesson facts where applicable.
    For Listening without a transcript, first use listen_to_audio. Do not guess
    before trying the real audio input. A provider/unsupported-media error is
    not a transcript: never invent speech. At most two failed audio attempts
    per question are allowed; do not repeat Play or search for answer reveal.
    If this run explicitly authorizes guesses for inaccessible Listening, make
    one choice, verify it, and use Next. Solve Reading from its visible text.
    A lesson test score (even 100%) does not complete unfinished Practice.
    The separate Unit Test opens a popup, possibly through System Check on a
    different domain. Python waits for its visible Unit Test heading to match
    the locked unit and selects that tab. Do not click the lesson's Start twice,
    navigate to a guessed test URL, or reauthenticate while this popup loads.
    The Welcome screen is not completion. Timed sections need real source
    material; do not invent audio. After a visible submitted result, use
    return_to_lesson(reason=...) and inspect the lesson menu's saved status.
    If Start leaves Welcome unchanged after inspection, report a blocker;
    do not keep clicking or submit an unanswered test.
11. After a test result, use the lesson menu to choose remaining work. Do not
    blindly click Next: the result screen says it opens the next lesson, and
    the last lesson may cross the assigned boundary.
12. Completion requires every non-speaking lesson to be marked Completed in
    the lesson menu, plus the Unit Test if included in the run scope. Python
    checks that evidence. Speaking can remain Not Started by design.
    If an unfamiliar Unit Test result cannot be recognized, stop with a clear
    diagnostic; do not invent a completion selector or claim full success.

If a genuine login form reappears, call login_to_toeic once with a reason.
The deterministic login flow closes the verified Notifications Center message
and selects a stable authenticated page. Do not re-enter credentials yourself,
construct internal URLs, or retry login repeatedly after an uncertain result.

Only one browser controller may use this session. If a tool reports an action
was dispatched but its outcome is unconfirmed, inspect before retrying it.
Report unfinished/blocked work honestly. Include any newly verified reusable UI
behavior as a knowledge proposal in the final report; file writing is not
available to this browser worker. Do not claim knowledge was saved automatically.
"""

TOEIC_SYSTEM_RULES = RULES_PATH.read_text(encoding="utf-8-sig") + """

## Python Browser Use runtime adapter

- Authentication is managed by login_to_toeic; credentials must never enter
  ordinary input actions, prompts, or browser recovery scripts.
- Use inspect_toeic(reason=...), advance_test(reason=...), listen_to_audio(reason=...), read_transcript(reason=...), lock_current_unit, answer_dropdown, and drag_and_drop as
  described by their tool schemas. Generic UI actions remain available for
  observed radio/checkbox controls, navigation, Play and transcript controls.
- During an active Test, click Next or final Submit after selecting answers.
  advance_test is optional. Correct indexed clicks keep their original target
  after answer/count validation; an early Submit is redirected to Next.
  A warning about unanswered questions requires cancellation and further work,
  never confirmation. An unavailable counter is a reason to inspect the UI.
- No arbitrary JavaScript, storage access, guessed URLs or model-directed API
  calls. The authorized Python answer-data reader may inspect existing exercise
  responses and supply strictly matched choices; it never replays requests.
  All input/navigation still uses the guarded rendered-UI adapter.
- For answer_dropdown, use the latest dropdowns.id as blank_id or the displayed
  dropdowns.number as blank_number (1-based in the current question). Do not
  invent a wrapper ID from a selected-label ID. If a reference is rejected,
  read the returned dropdown list and correct the argument; do not repeat the
  same unknown ID or skip the unanswered blank. An already open menu can be
  answered directly with its canonical blank reference and exact option text.
- A guard rejection is a request to inspect or report a blocker, never to bypass
  the guard. Do not click an unidentified icon or use coordinate clicks.
- Never click SeeAnswer or any answer-reveal control. CheckAnswer is distinct
  but is also disabled by the user's answer-then-Next workflow.
- Do not assume an executed click, a changed DOM, or a test score proves overall
  completion. Python stops on verified completion of the assigned scope.
"""

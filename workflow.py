"""Task-specific prompts layered on the reusable English rules."""

from pathlib import Path

RULES_PATH = Path(__file__).resolve().with_name("TOEIC_BROWSER_AGENT.md")

TOEIC_TASK = """
Complete the unfinished non-speaking work in the CURRENT TOEIC unit.
Start from the live authenticated page; do not restart completed lessons.

1. Call inspect_toeic. Identify the unit already open, or the dashboard's
   current Continue carousel. Call lock_current_unit with that visible identity.
   Do not infer the current unit from an arbitrary card under All Units.
2. Use the lesson and step menus to cover unfinished Explore, Practice and Test
   activities. Skip Speaking. Retain passage/transcript facts across questions.
3. Inspect the question after every navigation. A changed number can precede
   the new content. Call inspect_toeic if the screen is incomplete or stale.
4. Enter each Practice answer and confirm its UI state, then use Check Answer
   when available before Next. Never click See Answer / the eye icon.
5. For custom dropdowns, use answer_dropdown with an observed blank_id and no
   option_text to read the menu. Then provide the exact visible option_text.
   The same word may also occur in the source passage; stay inside that blank.
6. For drag/drop, call inspect_toeic to obtain bank text and drop-zone IDs.
   Read the surrounding sentence/category to map targets. Call drag_and_drop
   with source_description equal to the exact bank text and target_description
   equal to the target ID. Reobserve after each drop; bank positions change.
7. In Explore/Practice listening/video, call read_transcript(reason=...) to open
   See Text and retain the complete rendered source. Otherwise use available Transcript, Text,
   Script, Captions or Subtitles control and READ the complete visible text.
   Scroll the text pane if necessary. Retain names, times, numbers, reasons,
   requests and decisions in memory before moving on. Playing video alone is
   not enough, and a blank question area is not a reason to skip the source.
   Play each video at least once. A media-only Practice item can require Play for progress,
   even if the same media was played in Explore. Do not claim to hear audio
   without an audio input capability or invent inaccessible source content.
8. A question picker can leave its overlay open after choosing a number. Close
   that overlay before interacting with the question. Do not click underlying
   controls through an overlay.
9. A Reminder dialog can list incomplete activities when leaving Practice.
   Use Stay in this step and finish those activities during normal completion.
   If a genuine blocker prevents them, report it explicitly. Continue dismisses
   the reminder; it does not complete the missing work.
10. Test has its own Start Test action. Answer every question, then Submit.
    Wait for the result. Do not apply Practice's Check workflow inside Test.
    Test normally provides neither CHECK nor Transcript. Do not search for
    missing controls, leave the test, revisit Explore, or open menus repeatedly
    because an answer is uncertain. Use retained lesson facts where applicable.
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
- Use inspect_toeic(reason=...), read_transcript(reason=...), lock_current_unit, answer_dropdown, and drag_and_drop as
  described by their tool schemas. Generic UI actions remain available for
  observed radio/checkbox controls, navigation, Play and transcript controls.
- No arbitrary JavaScript, hidden answer extraction, storage access, or guessed
  URLs. The deterministic adapter inspects rendered UI only.
- A guard rejection is a request to inspect or report a blocker, never to bypass
  the guard. Do not click an unidentified icon or use coordinate clicks.
- Never click SeeAnswer or any answer-reveal control. CheckAnswer is distinct.
- Do not assume an executed click, a changed DOM, or a test score proves overall
  completion. Python stops on verified completion of the assigned scope.
"""

"""Small, rendered-UI observations and bounded waits for the TOEIC adapter."""

import asyncio
import json
import re
import time

from authentication import inspect_page
from quiz_navigation import advance_decision, radio_progress, select_navigation_control


def content_key(snapshot):
    site = snapshot.get("site", {})
    return json.dumps({
        "url": snapshot.get("url"), "lesson": site.get("lesson"),
        "step": site.get("step"), "question": site.get("question"),
        "questionText": site.get("questionText"), "dropdowns": site.get("dropdowns"),
        "dropZones": site.get("dropZones"), "bankTiles": site.get("bankTiles"),
        "dragActivity": site.get("dragActivity"), "inputs": site.get("inputs"),
        "score": site.get("testScore"), "reminder": site.get("reminder"),
        "testNavigation": site.get("testNavigation"), "incompleteSubmission": site.get("incompleteSubmission"),
        "transcript": site.get("transcript"),
        "unitTestPage": re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", "<clock>",
                               json.dumps(site.get("unitTestPage"), sort_keys=True)),
        # A running clock is not a question/content transition.
        "text": re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", "<clock>", snapshot.get("text", ""))
            if not site.get("learning") else None,
    }, sort_keys=True)


async def settled_snapshot(page, settings, *, timeout=8, previous_snapshot=None):
    """Wait for stable rendered content; never click Next again to handle loading."""
    deadline, previous, stable_since = time.monotonic() + timeout, None, None
    while time.monotonic() < deadline:
        async with asyncio.timeout(max(0.01, deadline - time.monotonic())):
            snapshot = await inspect_page(page, settings)
        site = snapshot.get("site", {})
        # An actionable warning must not be hidden by the underlying question's
        # loading/stale-content checks. Recovery cancels it before navigation.
        if site.get("incompleteSubmission"):
            return snapshot
        key = content_key(snapshot)
        # A Test question is not ready while only the reused media panel exists.
        waiting_for_test = (site.get("learning") and "test" in site.get("step", "").lower()
                            and site.get("question") and not site.get("questionText")
                            and not site.get("testScore"))
        waiting_for_test = waiting_for_test or (site.get("unitTestPage") or {}).get("questionReady") is False
        old_site = (previous_snapshot or {}).get("site", {})
        same_page = snapshot.get("target_id") == (previous_snapshot or {}).get("target_id")
        context_changed = same_page and any(site.get(k) != old_site.get(k) for k in ("lesson", "step", "question"))
        stale_question = (context_changed and old_site.get("questionText") and
                          site.get("questionText") == old_site["questionText"] and not site.get("testScore"))
        ready = (snapshot.get("ready_state") in {"interactive", "complete"} and not site.get("loading")
                 and snapshot.get("url", "").startswith(("https://", "http://"))
                 and bool(snapshot.get("text", "").strip()))
        if ready and not waiting_for_test and not stale_question and key == previous:
            if stable_since is not None and time.monotonic() - stable_since >= 0.8:
                return snapshot
        else:
            previous, stable_since = key, time.monotonic() if ready and not waiting_for_test and not stale_question else None
        await asyncio.sleep(0.2)
    raise TimeoutError("The TOEIC screen has not settled")


def resume_guidance(snapshot):
    """Choose the starting point from the live UI, never lesson-number order."""
    site = snapshot.get('site', {})
    popup = site.get('unitTestPage') or {}
    current = next((item for item in site.get('lessons', []) if item.get('current')), {})
    location = ' / '.join(str(value) for value in (
        site.get('unit') or popup.get('unit'), site.get('lesson') or popup.get('heading'),
        site.get('step'), site.get('question') or popup.get('question')) if value)
    if current.get('skill', '').casefold() == 'speaking':
        mode, instruction = 'speaking', 'Skip Speaking and choose unfinished non-speaking work in the locked unit.'
    elif site.get('incompleteSubmission'):
        mode, instruction = 'test', 'Cancel the unanswered-questions warning and finish the active Test; do not confirm submission.'
    elif site.get('testScore'):
        mode, instruction = 'result', 'Inspect remaining lesson statuses after this Test result; do not restart completed lessons.'
    elif ((site.get('dragActivity') or {}).get('active') and not popup.get('question')
          and 'test' not in site.get('step', '').casefold()):
        mode, instruction = 'drag', (
            'Resume this CURRENT drag activity. Read dropZones.prompt and bankTiles, then use drag_and_drop. '
            'Fill every required target, confirm actual placement, then use Next without Check. '
            'Do not switch to Lesson 1 just because it is first in an old plan.')
    elif popup.get('question') or (site.get('learning') and 'test' in site.get('step', '').casefold()):
        mode, instruction = 'test', (
            'Continue the active Test; if its introduction is shown, use the visible Start Test control. '
            'Answer each visible question, then click Next or final Submit. advance_test is optional. Do not restart the lesson order.')
        _, problem = advance_decision(snapshot)
        if problem:
            instruction += ' Before requesting navigation: ' + problem
    elif site.get('learning'):
        mode = 'lesson'
        instruction = ('This lesson is marked Completed. Choose unfinished non-speaking work in the locked unit.'
                       if current.get('status') == 'completed' else
                       'Resume the current lesson and step. After finishing, audit the menu for remaining work. '
                       'The assignment does not require starting again at Lesson 1.')
    else:
        mode, instruction = 'dashboard', 'After locking the current unit once, use its visible Continue/Resume control and inspect the activity it opens.'
    return {'mode': mode, 'currentActivity': location, 'instruction': instruction}


def observation(snapshot):
    """Do not pass full page text or account data to custom tool results."""
    site = snapshot.get("site", {})
    result = {k: site.get(k) for k in (
        "unit", "lesson", "step", "question", "questionText", "dropdowns",
        "dropZones", "bankTiles", "dragActivity", "inputs", "lessons", "unitTest", "unitTestPage", "testScore", "reminder", "transcript",
        "testNavigation", "incompleteSubmission",
    )}
    result['resumeGuidance'] = resume_guidance(snapshot)
    radios = radio_progress(snapshot)
    if radios['groups'] or radios['unknownControls']:
        result['radioProgress'] = radios
    is_test = bool(site.get('unitTestPage')) or 'test' in site.get('step', '').casefold()
    if is_test and not site.get('testScore'):
        kind, problem = advance_decision(snapshot)
        result['testAdvance'] = {'ready': not bool(problem), 'action': kind, 'blocker': problem}
        if kind and not problem:
            control, control_problem = select_navigation_control(snapshot, kind)
            result['testAdvance'].update(automaticControlReady=bool(control), controlBlocker=control_problem)
    result['interactionPolicy'] = (
        'TEST: Answer every visible question, verify selection, then click the visible Next or final Submit button. '
        'If testAdvance.ready is false, resolve its blocker first. Reading the question or calling inspect_toeic does not enter an answer. '
        'advance_test is optional. If automaticControlReady=false, use a current button index instead of repeating that tool. '
        'Both paths check the rendered current/total question count. '
        'A visible Submit button does not mean this is the final question. Never infer the total from memory. '
        'If the site warns that questions are unanswered, cancel the warning and finish them; never confirm Submit. '
        'No CHECK or transcript button is expected here. Use listen_to_audio for actual Listening input. '
        'For unavailable Listening use a guess only when the run authorizes it. '
        'Do not leave/restart the test because an answer is uncertain.' if is_test else
        'LESSON: For media, open the available Transcript/Text/Script control, read it fully and retain facts before Next. '
        'If no complete transcript exists, use listen_to_audio; it does not require a microphone. '
        'Playback alone does not provide source comprehension. In Practice enter every answer, confirm entry, then Next. '
        'Never click Check Answer or retry answers because of correctness feedback. '
        'For drag tasks, dropZones.items are entered tiles; display/prompt may be definitions in EMPTY targets. '
        'After all targets contain answer tiles, use Next without grading; audit lesson completion separately. '
        'A failed/ambiguous drag is unfinished work: never bypass it with Next or a lesson/step change.')
    return json.dumps(result, ensure_ascii=False, separators=(',', ':'))


async def visible_elements(page, selector):
    result = []
    for element in await page.get_elements_by_css_selector(selector):
        visible = await element.evaluate("""() => {
            const r = this.getBoundingClientRect();
            const s = getComputedStyle(this);
            return !!this.getClientRects().length && s.visibility !== 'hidden' &&
                s.display !== 'none' && r.width > 0 && r.height > 0;
        }""")
        # Actor Element.evaluate returns str(True), not JSON's lowercase true.
        if str(visible).casefold() == "true":
            result.append(element)
    return result


def id_selector(value):
    # JSON quoting escapes a string inside an attribute selector; no script interpolation.
    return "[id=" + json.dumps(value) + "]"

"""Small, rendered-UI observations and bounded waits for the TOEIC adapter."""

import asyncio
import json
import re
import time

from authentication import inspect_page


def content_key(snapshot):
    site = snapshot.get("site", {})
    return json.dumps({
        "url": snapshot.get("url"), "lesson": site.get("lesson"),
        "step": site.get("step"), "question": site.get("question"),
        "questionText": site.get("questionText"), "dropdowns": site.get("dropdowns"),
        "dropZones": site.get("dropZones"), "inputs": site.get("inputs"),
        "score": site.get("testScore"), "reminder": site.get("reminder"),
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


def observation(snapshot):
    """Do not pass full page text or account data to custom tool results."""
    site = snapshot.get("site", {})
    result = {k: site.get(k) for k in (
        "unit", "lesson", "step", "question", "questionText", "dropdowns",
        "dropZones", "bankTiles", "inputs", "lessons", "unitTest", "unitTestPage", "testScore", "reminder", "transcript",
    )}
    is_test = bool(site.get('unitTestPage')) or 'test' in site.get('step', '').casefold()
    result['interactionPolicy'] = (
        'TEST: Select an answer, verify selection, then Next. After the last question Submit and wait for results. '
        'No CHECK or transcript is expected here. For unavailable Listening use a guess only when the run authorizes it. '
        'Do not leave/restart the test because an answer is uncertain.' if is_test else
        'LESSON: For media, open the available Transcript/Text/Script control, read it fully and retain facts before Next. '
        'Playback alone does not provide source comprehension. In Practice answer, CHECK when available, then Next.')
    return json.dumps(result, ensure_ascii=False)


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

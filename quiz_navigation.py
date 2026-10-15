"""Decide Test navigation from rendered question counts and entered responses."""

import re


def navigation_intent(label, metadata=""):
    """Recognize a navigation control, not the word 'next' in an answer option."""
    if re.search(r"\blearning__tasksNav_s\b", metadata):
        return "submit"
    if re.search(r"\blearning__nextItem(?:Link)?\b", metadata):
        return "submit" if re.match(r"\s*(submit|finish)\b", label, re.I) else "next"
    match = re.fullmatch(r"\s*(next|submit|finish)(?:\s+(?:question|test))?(?:\s+Unit\s+\d+.*?)?\s*", label, re.I)
    return ("next" if match[1].lower() == "next" else "submit") if match else None


def question_range(snapshot):
    site = snapshot.get("site", {})
    nav = site.get("testNavigation") or {}
    current, end, total = nav.get("current"), nav.get("end"), nav.get("total")
    if current is None:
        popup = site.get("unitTestPage") or {}
        if popup.get("question"):
            current = popup["question"]
            end, total = popup.get("questionEnd", current), popup.get("questionTotal")
        else:
            match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", site.get("question", ""))
            if match:
                current, end, total = match[1], match[1], match[2]
    try:
        current, end, total = int(current), int(end or current), int(total)
    except (TypeError, ValueError):
        return None
    return (current, end, total) if 1 <= current <= end <= total else None


def answer_problem(snapshot):
    """Selection is entry evidence, not a claim of correctness or server saving."""
    site = snapshot.get("site", {})
    popup = site.get("unitTestPage") or {}
    if popup.get("question"):
        panels = popup.get("answers") or []
        if not panels or popup.get("questionReady") is False:
            return "Wait for all visible Test question panels and their answer controls."
        span = question_range(snapshot)
        if span and not set(range(span[0], span[1] + 1)).issubset(
                {int(p["id"][1:]) for p in panels if re.fullmatch(r"q\d+", p.get("id", ""))}):
            return "Some question panels in the displayed range are still missing. Inspect after loading."
        if any(not any(choice.get("checked") for choice in panel.get("selected", [])) for panel in panels):
            return "Select a response for every visible Test question before advancing."
        return None

    groups, known = {}, False
    for item in site.get("inputs", []):
        kind = item.get("type", "").lower()
        if kind in {"radio", "checkbox"}:
            known = True
            # TOEIC assigns a DIFFERENT HTML name to each radio option. Its
            # question-N_answer-M ID, rather than name, identifies the group.
            group = answer_group_id(item) or kind
            groups.setdefault(group, []).append(bool(item.get("checked")))
        elif kind in {"text", "textarea", "number", "search"}:
            known = True
            if not str(item.get("value", "")).strip():
                return "Fill every visible Test blank before advancing."
    if any(not any(choices) for choices in groups.values()):
        return "Select a response in every visible Test answer group before advancing."
    for blank in site.get("dropdowns", []):
        known = True
        if not blank.get("selected", "").strip():
            return "Choose an option in every visible Test dropdown before advancing."
    for zone in site.get("dropZones", []):
        known = True
        if not zone.get("text", "").strip():
            return "Fill every visible Test drop zone before advancing."
    if not known:
        return "No supported Test answer controls are visible. Inspect the loaded question before advancing."
    return None


def answer_group_id(item):
    match = re.fullmatch(r"(.+?)[_-]answer[-_]\d+", item.get('id', ''), re.I)
    return match[1] if match else item.get('name') or None


def radio_progress(snapshot):
    """Summarize entered selections, not correctness or server completion."""
    groups = {}
    unknown = 0
    for item in snapshot.get('site', {}).get('inputs', []):
        if item.get('type', '').lower() != 'radio':
            continue
        group = answer_group_id(item)
        if not group:
            unknown += 1
            continue
        groups.setdefault(group, []).append(item)
    result = [{'group': group, 'selected': [item.get('id') for item in items if item.get('checked')],
               'answered': any(item.get('checked') for item in items)} for group, items in groups.items()]
    missing = [item['group'] for item in result if not item['answered']]
    if missing:
        instruction = 'Keep the existing selections. Answer the remaining radio groups: ' + ', '.join(missing) + '.'
    elif unknown:
        instruction = 'Inspect remaining questions; some radio controls have no reliable group identity.'
    elif result:
        site = snapshot.get('site', {})
        is_test = bool(site.get('unitTestPage')) or 'test' in site.get('step', '').casefold()
        instruction = ('All visible radio groups have a selection. Complete any other blanks, then '
                       + ('use the validated Next/Submit workflow; Test has no Check.' if is_test else
                          'use Next directly, without Check Answer or correctness retries.')
                       + ' Selected does not mean correct. Do not reselect the same radio.')
    else:
        instruction = ''
    return {'groups': result, 'unansweredGroups': missing, 'unknownControls': unknown, 'instruction': instruction}


def advance_decision(snapshot):
    """Return (next/submit, problem). Never infer the final question from memory."""
    site = snapshot.get("site", {})
    if site.get("incompleteSubmission"):
        return None, "Cancel the unanswered-questions warning and finish the missing questions; never confirm Submit."
    problem = answer_problem(snapshot)
    if problem:
        return None, problem
    span = question_range(snapshot)
    if not span:
        return None, "The rendered current/total Test counter is missing or ambiguous. Do not repeat advance_test or guess Submit. Inspect the visible navigation counter/picker; a fresh observation is attached."
    if span[1] < span[2]:
        return "next", None
    missing = sorted({item["number"] for item in (site.get("testNavigation") or {}).get("pager", [])
                      if item.get("unanswered") and item.get("number")})
    if missing:
        return None, "The question picker still marks unanswered items: " + ", ".join(map(str, missing)) + ". Finish them before Submit."
    return "submit", None


def select_navigation_control(snapshot, kind):
    """Choose an observed button for automatic navigation, not a guessed ID."""
    controls = [item for item in (snapshot.get('site', {}).get('testNavigation') or {}).get('controls', [])
                if item.get('kind') == kind and item.get('reachable') is not False]
    main = [item for item in controls if item.get('region') == 'main' or
            item.get('id') in {'learning__nextItem', 'learning__nextItemLink'}]
    controls = main or controls
    if len(controls) == 1:
        return controls[0], None
    return None, (f'Automatic navigation found {len(controls)} reachable {kind.title()} candidates instead of one. '
                  f'Click the visible {kind.title()} button directly using its current browser index. '
                  'If covered, close the question picker first; do not repeat advance_test unchanged.')


def advance_progress(snapshot):
    """Semantic progress only: ignore clocks, tool reasons, focus and overlays."""
    site = snapshot.get('site', {})
    popup = site.get('unitTestPage') or {}
    return {
        'unit': site.get('unit') or popup.get('unit'),
        'lesson': site.get('lesson'), 'step': site.get('step'),
        'question': site.get('question') or popup.get('question'),
        'range': question_range(snapshot), 'questionText': site.get('questionText'),
        'inputs': [{k: item.get(k) for k in ('id', 'name', 'type', 'value', 'checked')}
                   for item in site.get('inputs', [])],
        'dropdowns': [{k: item.get(k) for k in ('id', 'selected')} for item in site.get('dropdowns', [])],
        'dropZones': [{k: item.get(k) for k in ('id', 'text')} for item in site.get('dropZones', [])],
        'answers': popup.get('answers'),
    }

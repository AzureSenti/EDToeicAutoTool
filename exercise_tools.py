"""Guarded agent actions and physical drag mechanics."""

import asyncio
import json
import re

from authentication import inspect_page
from run_state import forbidden_control, same_unit, source_key, test_in_progress
from ui_state import id_selector, observation, settled_snapshot, visible_elements


def control_description(node):
    attrs = node.attributes
    text = node.get_all_children_text(max_depth=4)
    semantic = " ".join([text] + [attrs.get(k, "") for k in ("aria-label", "title", "alt")]).strip()
    metadata_parts = []
    def collect_metadata(item, depth=0):
        metadata_parts.extend(item.attributes.get(k, "") for k in
                              ("id", "class", "name", "data-action", "data-testid", "src", "aria-label", "title", "alt"))
        if depth < 3:
            for child in getattr(item, "children_nodes", None) or []:
                collect_metadata(child, depth + 1)
    collect_metadata(node)
    metadata = " ".join(metadata_parts)
    if attrs.get('id') == 'seeAll':
        semantic = 'See Text (lesson transcript)'
    # Home cards display a bare number beside a title. Their observed title ID
    # carries the unit number even when innerText contains no word "Unit".
    card_numbers = set(re.findall(r"home__detailsTitle-(\d+)\b", metadata))
    if len(card_numbers) == 1:
        semantic += " Unit " + next(iter(card_numbers))
    parent = getattr(node, "parent_node", None)
    for _ in range(8):
        if parent is None:
            break
        context = parent.get_all_children_text(max_depth=6)
        if 'learning__dropDownList_unitTest' in parent.attributes.get('class', '').split():
            semantic += ' Unit Test'
        parent_id = parent.attributes.get("id", "")
        card_title = re.fullmatch(r"home__detailsTitle-(\d+)", parent_id)
        if card_title:
            semantic += " Unit " + card_title[1]
            break
        unit_labels = set(re.findall(r"\bunit\s+\d+\b", context, re.I))
        if len(context) < 1500 and len(unit_labels) == 1:
            semantic += " " + " ".join(unit_labels)
            break
        if len(unit_labels) > 1:
            break
        parent = getattr(parent, "parent_node", None)
    # Some icon buttons expose their identity only via a class or id.
    if not semantic and re.search(r"next|check|close|dismiss|transcript|caption|play|pause|DDLOptions|dndZone", metadata, re.I):
        semantic = metadata
    return semantic, metadata, attrs.get("type", "")


async def physical_drag(browser, page, source, target, mode="smooth"):
    if mode == "actor":
        await source.drag_to(target)
        return
    for element in (source, target):
        await element.evaluate("() => this.scrollIntoView({block: 'nearest', inline: 'nearest'})")
    source_box, target_box = await source.get_bounding_box(), await target.get_bounding_box()
    if not source_box or not target_box or min(source_box["width"], source_box["height"], target_box["width"], target_box["height"]) <= 0:
        raise ValueError("Drag source and target must both be visible")
    start = (source_box["x"] + source_box["width"] / 2, source_box["y"] + source_box["height"] / 2)
    end = (target_box["x"] + target_box["width"] / 2, target_box["y"] + target_box["height"] / 2)
    viewport = json.loads(await page.evaluate("() => ({width: innerWidth, height: innerHeight})"))
    if not all(0 <= x < viewport["width"] and 0 <= y < viewport["height"] for x, y in (start, end)):
        raise ValueError("Scroll so both drag endpoints are visible before dragging")
    session_id = await page.session_id
    dispatch = browser.cdp_client.send.Input.dispatchMouseEvent
    # 0.13.10 Mouse.down/up send (0,0), and Mouse.move ignores steps. Use explicit CDP coordinates.
    await dispatch({"type": "mouseMoved", "x": start[0], "y": start[1]}, session_id=session_id)
    last_x, last_y = start
    try:
        await dispatch({"type": "mousePressed", "x": start[0], "y": start[1],
                        "button": "left", "buttons": 1, "clickCount": 1}, session_id=session_id)
        for step in range(1, 21):
            fraction = step / 20
            last_x = start[0] + (end[0] - start[0]) * fraction
            last_y = start[1] + (end[1] - start[1]) * fraction
            await dispatch({"type": "mouseMoved", "x": last_x, "y": last_y,
                            "button": "left", "buttons": 1}, session_id=session_id)
            await asyncio.sleep(0.02)
    finally:
        # Release even if movement is cancelled or the DOM disappears.
        await dispatch({"type": "mouseReleased", "x": last_x, "y": last_y,
                        "button": "left", "buttons": 0, "clickCount": 1}, session_id=session_id)


def build_tools(settings, auth, state, llm, logger, tab_flow):
    from browser_use import ActionResult, BrowserSession, Tools

    def terminal():
        return ActionResult(is_done=True, success=state.status == "completed", extracted_content=state.reason)

    def describe(snapshot):
        result = observation(snapshot)
        source = state.source_text.get(source_key(snapshot))
        if source:
            result += '\nPreviously read source for this lesson:\n' + source
        return result

    class GuardedTools(Tools):
        async def act(self, action, browser_session, **kwargs):
            values = [(name, params) for name, params in action.model_dump(exclude_unset=True).items() if params is not None]
            if len(values) != 1:
                return ActionResult(error="Exactly one action is required")
            name, params = values[0]
            try:
                if tab_flow.pending:
                    # The previous click may have succeeded despite a tool timeout.
                    updated = await tab_flow.observe(browser_session)
                    state.observe(updated)
                    return ActionResult(extracted_content="Unit Test tab recovered. Inspect it before the next action.\n" + describe(updated))
                page = await browser_session.get_current_page()
                if page is None:
                    return ActionResult(error="No focused page; inspect the existing browser tabs")
                async with asyncio.timeout(10):
                    snapshot = await inspect_page(page, settings)
                state.observe(snapshot)
                if state.status != "running":
                    return terminal()
                label, metadata, control_type = "", "", ""
                if name in {"click", "input", "select_dropdown"}:
                    if params.get("index") is None:
                        return ActionResult(error="Coordinate clicks are disabled; identify the control from current DOM metadata")
                    node = await browser_session.get_element_by_index(params["index"])
                    if node is None:
                        return ActionResult(error="Element is stale. Observe the page again")
                    label, metadata, control_type = control_description(node)
                if state.track_action(name, params, snapshot, label or metadata):
                    return terminal()
                blocked = forbidden_control(metadata) or state.admit(name, params, snapshot, label, control_type)
                if not blocked and test_in_progress(snapshot) and name == 'click' and re.search(
                        r'learning__dropDown(?:Li|ListTitleW|List_item)|sitemenu__', metadata):
                    blocked = 'Finish the active Test using Next/Submit; do not exit through the lesson/step menu'
                if blocked:
                    logger.info("[GUARD] action=%s blocked: %s", name, blocked)
                    return ActionResult(error=blocked)
                if name == "switch":
                    target_id = await browser_session.get_target_id_from_tab_id(params["tab_id"])
                    candidates = await auth.scan(browser_session)
                    target = next((s for _, s in candidates if s["target_id"] == target_id), None)
                    if not target or not target["authenticated"]:
                        return ActionResult(error="Only a verified learning tab may be selected; use login_to_toeic for session recovery")
                    if state.unit and any(not same_unit(state.unit, unit) for unit in target.get("units", [])):
                        return ActionResult(error="Switching to a different unit is blocked")
                if name == "wait":
                    params["seconds"] = min(max(params.get("seconds", 1), 1), 5)
                    action = action.model_copy(update={name: type(getattr(action, name))(**params)})
                launches_test = (name == 'click' and 'Unit Test' in label
                                 and re.search(r'\b(start|continue|resume)\b', label, re.I)
                                 and not snapshot.get('site', {}).get('unitTestPage'))
                if launches_test:
                    if not state.include_unit_test:
                        return ActionResult(error="Unit Test is excluded from this run")
                    if tab_flow.test_target:
                        return ActionResult(error="The Unit Test is already open. Inspect or switch to its existing tab; do not launch it again")
                    await tab_flow.begin_test(browser_session, snapshot)
                result = await super().act(action=action, browser_session=browser_session, **kwargs)
                if name in {"click", "input", "select_dropdown"} and not result.error and not result.is_done:
                    try:
                        updated = await tab_flow.observe(browser_session, previous_snapshot=snapshot,
                            timeout=settings.transition_timeout if tab_flow.pending else 15)
                        state.observe(updated)
                        if state.status != "running":
                            return terminal()
                        result.extracted_content = ((result.extracted_content or "") +
                            "\nRendered TOEIC state after action:\n" + describe(updated))
                    except Exception as exc:
                        logger.info("[UI] action dispatched; observation not settled (%s)", type(exc).__name__)
                        result.extracted_content = ((result.extracted_content or "") +
                            "\nThe action was dispatched but the new screen is not confirmed. "
                            "Call inspect_toeic; do not repeat the action or click Next blindly.")
                if result.is_done and state.status == "running":
                    state.stop("blocked", "Agent stopped without verified unit completion")
                return result
            except Exception as exc:
                logger.warning("[GUARD] could not safely perform %s (%s)", name, type(exc).__name__)
                return ActionResult(error="Action could not be safely inspected or executed. Observe the page before retrying")

    # UI links/buttons still work across any domain. Removing navigate prevents invented URLs.
    tools = GuardedTools(exclude_actions=[
        "navigate", "search", "evaluate", "send_keys", "go_back", "close", "upload_file",
        "read_file", "write_file", "replace_file", "save_as_pdf", "find_elements",
    ])

    @tools.action(description="Authenticate with local credentials and recover the verified learning tab. Give a non-empty reason; never type credentials manually.")
    async def login_to_toeic(reason: str, browser_session: BrowserSession) -> ActionResult:
        if not reason.strip():
            return ActionResult(error="A non-empty authentication reason is required")
        result = await auth.perform_login(browser_session)
        if not result.ok:
            state.stop("blocked", result.message)
            return terminal()
        return ActionResult(extracted_content=result.message, long_term_memory=result.message)

    @tools.action(description="Lock the one current/in-progress unit before entering exercises. Copy its complete visible heading/title. This lock cannot be changed during the run.")
    async def lock_current_unit(unit_title: str, browser_session: BrowserSession) -> ActionResult:
        page = await browser_session.get_current_page()
        snapshot = await inspect_page(page, settings)
        problem = state.lock_unit(unit_title, snapshot)
        logger.info("[UNIT] requested=%s; headings=%s; units=%s; active_units=%s; cards=%s; result=%s",
                    unit_title, snapshot.get("headings", []), snapshot.get("units", []),
                    snapshot.get("activeUnits", []), snapshot.get("currentUnitCards", []), problem or state.unit)
        if problem:
            return ActionResult(error=problem)
        state.observe(snapshot)
        if state.status != "running":
            return terminal()
        return ActionResult(extracted_content=f"Current unit locked: {state.unit}",
                            long_term_memory=f"Only complete {state.unit}. Never open another unit.")

    @tools.action(description="Read stable TOEIC UI state: current question, entered answers, visible dropdown options, drop-zone IDs, lesson progress and reminders. No hidden answers are read.")
    async def inspect_toeic(reason: str, browser_session: BrowserSession) -> ActionResult:
        if not reason.strip():
            return ActionResult(error="Give a non-empty reason for inspection")
        try:
            snapshot = await tab_flow.observe(browser_session)
        except TimeoutError:
            return ActionResult(error="Content is still loading. Observe the screen; do not click Next again.")
        state.observe(snapshot)
        if state.status != "running":
            return terminal()
        return ActionResult(extracted_content=describe(snapshot))

    @tools.action(description="Open the observed See Text transcript control in Explore/Practice and read its rendered source text. Give a reason. This never opens See Answer and is not used inside Test. The source is retained for later questions in this lesson.")
    async def read_transcript(reason: str, browser_session: BrowserSession) -> ActionResult:
        if not reason.strip():
            return ActionResult(error="Give a non-empty reason for reading the source")
        page = await browser_session.get_current_page()
        snapshot = await settled_snapshot(page, settings)
        site = snapshot.get('site', {})
        if site.get('unitTestPage') or 'test' in site.get('step', '').casefold():
            return ActionResult(error="Test has no transcript tool. Use the retained lesson source or an authorized Listening guess, then Next/Submit")
        transcript = site.get('transcript', {})
        if not transcript.get('available'):
            return ActionResult(error="No recognized See Text control is visible. Inspect visible Transcript/Text/Script controls; never use See Answer")
        if not transcript.get('open'):
            controls = await visible_elements(page, '#seeAll')
            if len(controls) != 1:
                return ActionResult(error="The transcript control is not uniquely visible")
            await controls[0].click()
            snapshot = await settled_snapshot(page, settings)
            transcript = snapshot.get('site', {}).get('transcript', {})
        if not transcript.get('open') or not transcript.get('text', '').strip():
            return ActionResult(error="Transcript click dispatched, but no rendered text is confirmed. Inspect before retrying")
        text = transcript['text']
        state.source_text[source_key(snapshot)] = text
        logger.info('[SOURCE] lesson=%s; transcript read; characters=%s', site.get('lesson'), len(text))
        return ActionResult(extracted_content='Read and retain the complete source before answering:\n' + text,
                            long_term_memory='Source for ' + site.get('lesson', '') + ':\n' + text)

    @tools.action(description="Return to the original lesson tab after the Unit Test result. Give a reason. This does not close, submit, restart, or mark the test completed. Inspect the lesson menu for actual completion.")
    async def return_to_lesson(reason: str, browser_session: BrowserSession) -> ActionResult:
        if not reason.strip():
            return ActionResult(error="Give a non-empty reason for returning")
        try:
            snapshot = await tab_flow.return_to_lesson(browser_session)
        except (ValueError, TimeoutError) as exc:
            return ActionResult(error=str(exc))
        state.observe(snapshot)
        return terminal() if state.status != "running" else ActionResult(extracted_content=observation(snapshot))

    @tools.action(description="Open a TOEIC custom dropdown by its observed blank_id. Leave option_text empty to read choices. Then call again with the exact visible option_text; selection is scoped to that blank and verified.")
    async def answer_dropdown(blank_id: str, browser_session: BrowserSession, option_text: str = "") -> ActionResult:
        page = await browser_session.get_current_page()
        snapshot = await settled_snapshot(page, settings)
        blank = next((x for x in snapshot.get("site", {}).get("dropdowns", []) if x["id"] == blank_id), None)
        if not blank:
            return ActionResult(error="Unknown or stale blank_id. Call inspect_toeic for the current blanks.")
        if blank.get("correct"):
            return ActionResult(extracted_content="This blank already has correct feedback; leave it unchanged.")
        if option_text and blank.get("selected") == option_text:
            return ActionResult(extracted_content="The requested option is already selected; no click was made.")
        selector = id_selector(blank_id)
        if not blank.get("options"):
            controls = await visible_elements(page, selector)
            if len(controls) != 1:
                return ActionResult(error="Dropdown is not uniquely visible; inspect the page.")
            await controls[0].click()
            snapshot = await settled_snapshot(page, settings)
            blank = next((x for x in snapshot.get("site", {}).get("dropdowns", []) if x["id"] == blank_id), {})
        choices = blank.get("options", [])
        if not option_text:
            return ActionResult(extracted_content=json.dumps({"blank_id": blank_id, "options": choices}))
        if option_text not in choices:
            return ActionResult(error="The requested text is not a visible option in this blank: " + json.dumps(choices))
        matching = []
        for element in await visible_elements(page, selector + " .DDLOptions__listItem"):
            if " ".join((await element.evaluate("() => this.innerText.trim()")).split()) == option_text:
                matching.append(element)
        if len(matching) != 1:
            return ActionResult(error="The option is not unique inside the open dropdown.")
        await matching[0].click()
        updated = await settled_snapshot(page, settings)
        selected = next((x for x in updated.get("site", {}).get("dropdowns", []) if x["id"] == blank_id), {})
        if selected.get("selected") != option_text:
            return ActionResult(error="The click was dispatched but the chosen value is unconfirmed. Inspect before retrying.")
        return ActionResult(extracted_content=observation(updated))

    @tools.action(description="Drag one TOEIC answer. source_description must be the exact visible bank text; target_description must be a drop-zone ID returned by inspect_toeic. Placement is verified from the target text.")
    async def drag_and_drop(source_description: str, target_description: str, browser_session: BrowserSession) -> ActionResult:
        if not source_description.strip() or not target_description.strip():
            return ActionResult(error="Source and target descriptions must be non-empty")
        for description in (source_description, target_description):
            if forbidden_control(description):
                return ActionResult(error="Forbidden drag source or destination")
        page = await browser_session.get_current_page()
        try:
            current = await settled_snapshot(page, settings)
            state.observe(current)
            if state.status != "running":
                return terminal()
            problem = state.admit("drag_and_drop", {}, current)
            if problem:
                return ActionResult(error=problem)
            zone = next((x for x in current.get("site", {}).get("dropZones", [])
                         if x["id"] == target_description), None)
            if zone is None:
                return ActionResult(error="Unknown drop-zone ID. Call inspect_toeic and use an observed ID.")
            if zone["text"] == source_description:
                return ActionResult(extracted_content="The requested answer is already in the target; no drag was made.")
            if zone["text"]:
                return ActionResult(error="The target is occupied. Inspect or clear the current response before replacing it.")
            sources = []
            for element in await visible_elements(page, '#rightDiv .dndZone[id^="bank_"] .dnditem'):
                if " ".join((await element.evaluate("() => this.innerText.trim()")).split()) == source_description:
                    sources.append(element)
            targets = await visible_elements(page, '#rightDiv .dndZone' + id_selector(target_description))
            if len(sources) != 1 or len(targets) != 1:
                return ActionResult(error="Source text or target is ambiguous/unavailable. Inspect the fresh answer bank.")
            source, target = sources[0], targets[0]
            await physical_drag(browser_session, page, source, target, settings.drag_mode)
            logger.info("[DRAG] operation executed (mode=%s)", settings.drag_mode)
            updated = await settled_snapshot(page, settings)
            placed = next((x for x in updated.get("site", {}).get("dropZones", [])
                           if x["id"] == target_description), {})
            confirmed = placed.get("text") == source_description
            logger.info("[DRAG] target placement confirmed=%s", confirmed)
            if not confirmed:
                return ActionResult(error="Drag dispatched, but the target does not contain the requested text. Inspect before another attempt.")
            return ActionResult(extracted_content="Placement confirmed. Re-read positions before the next drag.\n" + observation(updated))
        except Exception as exc:
            logger.warning("[DRAG] interrupted (%s)", type(exc).__name__)
            return ActionResult(error="Drag was interrupted. Inspect placement before attempting another drag")

    return tools

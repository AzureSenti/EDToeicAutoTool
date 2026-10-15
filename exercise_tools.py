"""Guarded agent actions and physical drag mechanics."""

import asyncio
import json
import re

from authentication import inspect_page
from drag_state import clean_text, drag_context, leaves_drag_activity
from dropdown_state import dropdown_context, resolve_dropdown, same_dropdown
from listening import ListeningError, ListeningService, audio_context
from quiz_navigation import advance_decision, navigation_intent, question_range, radio_progress, select_navigation_control
from run_state import SKIP_CHECK_MESSAGE, check_answer_control, forbidden_control, same_unit, source_key, test_in_progress
from ui_state import content_key, id_selector, observation, settled_snapshot, visible_elements


def control_description(node):
    attrs = node.attributes
    text = node.get_all_children_text(max_depth=4)
    semantic = " ".join([text] + [attrs.get(k, "") for k in ("aria-label", "title", "alt")]).strip()
    # Input buttons put their visible caption in value, not a child text node.
    # Do not include values from answer or credential fields here.
    if attrs.get('type', '').lower() in {'button', 'submit', 'reset'}:
        semantic = semantic or attrs.get('value', '').strip()
    metadata_parts = []
    def collect_metadata(item, depth=0):
        metadata_parts.extend(item.attributes.get(k, "") for k in
                              ("id", "class", "name", "data-action", "data-testid", "src", "aria-label", "title", "alt"))
        if depth < 3:
            for child in getattr(item, "children_nodes", None) or []:
                collect_metadata(child, depth + 1)
    collect_metadata(node)
    metadata = " ".join(metadata_parts)
    # Clicking a nested arrow/span is still a click on this navigation control.
    ancestor = node
    for _ in range(5):
        if ancestor is None:
            break
        if ancestor.attributes.get('id') in {'learning__nextItem', 'learning__tasksNav_s'}:
            metadata += ' ' + ancestor.attributes['id']
            semantic = semantic or ancestor.get_all_children_text(max_depth=4).strip()
            break
        ancestor_id = ancestor.attributes.get('id', '')
        ancestor_classes = ancestor.attributes.get('class', '')
        if (ancestor_id == 'learning__prevItem' or
                re.search(r'\blearning__tasksNav_task\b|\blearning__dropDown(?:List_item|Li)\b', ancestor_classes)):
            metadata += ' ' + ancestor_id + ' ' + ancestor_classes
            semantic = semantic or ancestor.get_all_children_text(max_depth=4).strip()
            break
        ancestor = getattr(ancestor, 'parent_node', None)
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


def navigation_identity(node):
    """Use the clicked control/ancestors, never its unrelated menu descendants."""
    for _ in range(8):
        if node is None:
            break
        attrs = node.attributes
        identity = attrs.get('id', '')
        classes = attrs.get('class', '')
        if (identity in {'learning__nextItem', 'learning__prevItem', 'learning__tasksNav_s', 'learning__tasksNav_pager_intro'}
                or re.search(r'\blearning__tasksNav_task\b|\blearning__dropDown(?:List_item|Li)\b', classes)):
            return identity + ' ' + classes
        if identity in {'learning__tasksNav_pagerW', 'learning__tasksNav_pager', 'learning__tasksNav_tasksW'} or 'dropDownListTitleW' in identity:
            return ''  # Opening a picker/menu is allowed for inspection.
        node = getattr(node, 'parent_node', None)
    return ''


def selected_radio_id(node, snapshot):
    """Match a concrete input/label to live checked properties, never HTML attributes."""
    attrs = getattr(node, 'attributes', {})
    tag = getattr(node, 'tag_name', '').lower()
    identifier = (attrs.get('id') if tag == 'input' and attrs.get('type', '').lower() == 'radio'
                  else attrs.get('for') if tag == 'label' else None)
    if not identifier:
        return None
    matches = [item for item in snapshot.get('site', {}).get('inputs', []) if item.get('id') == identifier]
    if len(matches) == 1 and matches[0].get('type') == 'radio' and matches[0].get('checked') is True:
        return identifier
    return None


async def click_observed_control(browser, page, settings, snapshot, control):
    """Resolve a fresh DOM node, including iframe nodes, then use a real click."""
    from browser_use.browser.events import ClickElementEvent

    if control.get('selector'):
        fresh = await inspect_page(page, settings)
        if content_key(fresh) != content_key(snapshot) or fresh.get('target_id') != snapshot.get('target_id'):
            raise ValueError('The question changed before navigation. Inspect it again.')
        elements = await visible_elements(page, control['selector'])
        if len(elements) != 1:
            raise ValueError('The navigation button changed. Use its current browser index.')
        available = await elements[0].evaluate('''() => {
            const r = this.getBoundingClientRect();
            const hit = this.ownerDocument.elementFromPoint(r.left + r.width/2, r.top + r.height/2);
            return !this.disabled && this.getAttribute('aria-disabled') !== 'true' &&
                !!hit && (hit === this || this.contains(hit));
        }''')
        if str(available).casefold() != 'true':
            raise ValueError('The navigation button is covered or disabled. Close the overlay before clicking.')
        await elements[0].click()
        return

    summary = await browser.get_browser_state_summary(include_screenshot=False, cached=False)
    selector_map = summary.dom_state.selector_map if summary.dom_state else {}
    candidates = {}
    expected_label = ' '.join(control.get('label', '').casefold().split())
    for entry in selector_map.values():
        node = entry
        for _ in range(5):
            if node is None:
                break
            attrs = node.attributes
            tag = getattr(node, 'tag_name', '').lower()
            caption = (attrs.get('value', '') if attrs.get('type', '').lower() in {'button', 'submit', 'reset'}
                       else node.get_all_children_text(max_depth=4))
            caption = caption or attrs.get('aria-label', '') or attrs.get('title', '')
            same_id = not control.get('id') or attrs.get('id') == control['id']
            # A known unique ID is checked again against rendered DOM below.
            # Browser Use's children-text helper also includes hidden spans,
            # unlike innerText, so do not require those two strings to agree.
            same_caption = bool(control.get('id')) or ' '.join(caption.casefold().split()) == expected_label
            if (same_id and tag == control.get('tag') and getattr(node, 'is_visible', None) is not False
                    and same_caption
                    and 'disabled' not in attrs and attrs.get('aria-disabled') != 'true'):
                candidates[(str(node.session_id), node.backend_node_id)] = node
            node = getattr(node, 'parent_node', None)
    if len(candidates) != 1:
        raise ValueError('The observed control is not uniquely available in the fresh DOM. Call inspect_toeic before retrying.')
    fresh = await inspect_page(page, settings)
    if content_key(fresh) != content_key(snapshot) or fresh.get('target_id') != snapshot.get('target_id'):
        raise ValueError('The question or dialog changed before the click. Call inspect_toeic to read it again.')
    node = next(iter(candidates.values()))
    event = browser.event_bus.dispatch(ClickElementEvent(node=node))
    await event
    result = await event.event_result(raise_if_any=True, raise_if_none=False)
    if isinstance(result, dict) and result.get('validation_error'):
        raise ValueError('The browser rejected this navigation click. Inspect the current screen.')


async def physical_drag(browser, page, source, target, mode="smooth"):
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
    for element, point in ((source, start), (target, end)):
        hit = await element.evaluate("""(point) => {
            const hit = this.ownerDocument.elementFromPoint(point[0], point[1]);
            return !!hit && (hit === this || this.contains(hit));
        }""", list(point))
        if str(hit).casefold() != 'true':
            raise ValueError('A drag endpoint is covered or clipped. Close the overlay or scroll the exercise before retrying')
    if mode == "actor":
        await source.drag_to(target)
        return
    session_id = await page.session_id
    dispatch = browser.cdp_client.send.Input.dispatchMouseEvent
    # 0.13.10 Mouse.down/up send (0,0), and Mouse.move ignores steps. Use explicit CDP coordinates.
    await dispatch({"type": "mouseMoved", "x": start[0], "y": start[1]}, session_id=session_id)
    last_x, last_y = start
    try:
        await dispatch({"type": "mousePressed", "x": start[0], "y": start[1],
                        "button": "left", "buttons": 1, "clickCount": 1}, session_id=session_id)
        await asyncio.sleep(0.12)
        for step in range(1, 21):
            fraction = step / 20
            last_x = start[0] + (end[0] - start[0]) * fraction
            last_y = start[1] + (end[1] - start[1]) * fraction
            await dispatch({"type": "mouseMoved", "x": last_x, "y": last_y,
                            "button": "left", "buttons": 1}, session_id=session_id)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.12)
    finally:
        # Release even if movement is cancelled or the DOM disappears.
        await dispatch({"type": "mouseReleased", "x": last_x, "y": last_y,
                        "button": "left", "buttons": 0, "clickCount": 1}, session_id=session_id)


def build_tools(settings, auth, state, llm, logger, tab_flow):
    from browser_use import ActionResult, BrowserSession, Tools

    listening = ListeningService(settings, state, logger)

    def terminal():
        return ActionResult(is_done=True, success=state.status == "completed", extracted_content=state.reason)

    def describe(snapshot):
        result = observation(snapshot)
        if drag_context(snapshot):
            problem = state.drag_progress_problem(snapshot)
            result += '\nDrag task: ' + (problem or 'Every target contains an answer tile; use Next without Check. Unit completion still requires site evidence.')
        source = state.source_text.get(source_key(snapshot))
        if source:
            result += '\nPreviously read source for this lesson:\n' + source
        audio = state.audio_text.get(audio_context(snapshot))
        if audio:
            result += '\nAudio-model transcription for this question (may contain recognition errors):\n' + audio
        return result

    def observed_result(snapshot, note='Inspected the current rendered TOEIC state.', *, memory=None):
        # Keep the complete current question/source available for the next
        # decision, but do not accumulate old DOM/answer-bank copies in history.
        site = snapshot.get('site', {})
        location = ' / '.join(str(site.get(k) or '') for k in ('lesson', 'step', 'question'))
        return ActionResult(extracted_content=note + '\n' + describe(snapshot),
                            include_extracted_content_only_once=True,
                            long_term_memory=(memory or note) + ' Current location: ' + location)

    async def recover_incomplete_submission(browser, page, snapshot):
        dialog = snapshot.get('site', {}).get('incompleteSubmission') or {}
        cancel = dialog.get('cancel')
        if not cancel:
            return ActionResult(error='The site reports unanswered Test questions. Do not confirm Submit. '
                'No unique Cancel/Stay control is identified; inspect the visible dialog.\n' + describe(snapshot))
        logger.info('[TEST] unanswered-questions warning: cancelling through %s', cancel.get('id') or cancel['label'])
        try:
            async with asyncio.timeout(25):
                await click_observed_control(browser, page, settings, snapshot, cancel)
            updated = await tab_flow.observe(browser, previous_snapshot=snapshot, timeout=15)
        except ValueError as exc:
            return ActionResult(error=str(exc))
        except Exception as exc:
            logger.info('[TEST] cancellation outcome unconfirmed (%s)', type(exc).__name__)
            return ActionResult(error='Cancellation was attempted but is not confirmed. Call inspect_toeic; never confirm the incomplete submission.')
        state.observe(updated)
        if updated.get('site', {}).get('incompleteSubmission'):
            return ActionResult(error='The unanswered-questions warning is still visible. Inspect its Cancel/Stay control; do not click OK/Submit.')
        return observed_result(updated, 'Cancelled premature submission. The requested action was discarded. '
            'Resume answering: use Next while current < total. If already at the last question, open the question picker '
            'and revisit missing questions. Close its overlay before answering. An entered selection does not prove it was saved.',
            memory='An incomplete-Test submission was cancelled. Finish missing questions; never confirm that warning.')

    def rejected_test_advance(snapshot, problem):
        attempts = state.reject_test_advance(snapshot, problem)
        nav = snapshot.get('site', {}).get('testNavigation') or {}
        logger.info('[TEST] advance rejected=%s/3; count=%s; counter evidence=%s; reason=%s',
                    attempts, question_range(snapshot), nav.get('counterEvidence', []), problem)
        if state.status != 'running':
            return terminal()
        return ActionResult(error=problem,
            extracted_content='Navigation was NOT executed. Resolve testAdvance.blocker before another advance_test. '
                'Do not alternate advance_test and inspect_toeic without changing the answer or resolving the counter.\n' + describe(snapshot),
            include_extracted_content_only_once=True)

    async def advance_current_test(browser):
        page = await browser.get_current_page()
        snapshot = await settled_snapshot(page, settings)
        state.observe(snapshot)
        if state.status != 'running':
            return terminal()
        if snapshot.get('site', {}).get('incompleteSubmission'):
            return await recover_incomplete_submission(browser, page, snapshot)
        if not test_in_progress(snapshot):
            return ActionResult(error='No active Test question is confirmed. Inspect the screen; a result page must not advance to another lesson automatically.')
        kind, problem = advance_decision(snapshot)
        problem = state.admit('advance_test', {}, snapshot) or problem
        if problem:
            return rejected_test_advance(snapshot, problem)
        control, control_problem = select_navigation_control(snapshot, kind)
        if control_problem:
            logger.warning('[TEST] automatic control unresolved; kind=%s; candidates=%s',
                           kind, (snapshot['site'].get('testNavigation') or {}).get('controls', []))
            return ActionResult(error=control_problem, extracted_content=describe(snapshot),
                                include_extracted_content_only_once=True)
        if state.track_action('advance_test', {'kind': kind}, snapshot, kind):
            return terminal()
        logger.info('[TEST] current/end/total=%s; navigation=%s; control=%s', question_range(snapshot), kind, control.get('id') or control['label'])
        try:
            async with asyncio.timeout(25):
                await click_observed_control(browser, page, settings, snapshot, control)
            updated = await tab_flow.observe(browser, previous_snapshot=snapshot, timeout=15)
        except ValueError as exc:
            return rejected_test_advance(snapshot, str(exc))
        except Exception as exc:
            logger.info('[TEST] navigation outcome unconfirmed (%s)', type(exc).__name__)
            return ActionResult(extracted_content='The navigation outcome is unconfirmed. Call inspect_toeic before another Next/Submit; never repeat the click blindly.')
        if updated.get('site', {}).get('incompleteSubmission'):
            return await recover_incomplete_submission(browser, await browser.get_current_page(), updated)
        state.observe(updated)
        return terminal() if state.status != 'running' else observed_result(
            updated, f'Used {kind.title()} based on the rendered question count.')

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
                    return observed_result(updated, 'Unit Test tab recovered. Inspect it before the next action.')
                page = await browser_session.get_current_page()
                if page is None:
                    return ActionResult(error="No focused page; inspect the existing browser tabs")
                async with asyncio.timeout(10):
                    snapshot = await inspect_page(page, settings)
                state.observe(snapshot)
                if state.status != "running":
                    return terminal()
                # Recover before reading a stale model index or counting retries.
                # In particular, discard a requested btnOk/Submit click here.
                if snapshot.get('site', {}).get('incompleteSubmission') and not snapshot.get('login') and not snapshot.get('conflict'):
                    return await recover_incomplete_submission(browser_session, page, snapshot)
                label, metadata, control_type, nav_identity = "", "", "", ""
                if name in {"click", "input", "select_dropdown"}:
                    if params.get("index") is None:
                        return ActionResult(error="Coordinate clicks are disabled; identify the control from current DOM metadata")
                    node = await browser_session.get_element_by_index(params["index"])
                    if node is None:
                        return ActionResult(error="Element is stale. Observe the page again")
                    label, metadata, control_type = control_description(node)
                    nav_identity = navigation_identity(node)
                if name == 'advance_test':
                    if not str(params.get('reason', '')).strip():
                        return ActionResult(error='Explain why Test navigation is needed in reason')
                    # Use the same settled observation and bounded recovery as
                    # generic Next/Submit, instead of a terse preflight rejection.
                    return await advance_current_test(browser_session)
                if (name == 'click' and test_in_progress(snapshot)
                        and navigation_intent(label, metadata) and not forbidden_control(metadata)):
                    settled = await settled_snapshot(page, settings)
                    if (settled.get('target_id') != snapshot.get('target_id') or
                            content_key(settled) != content_key(snapshot)):
                        return ActionResult(error='The Test screen changed before the click. Inspect the current question and use a fresh button index.',
                                            extracted_content=describe(settled), include_extracted_content_only_once=True)
                    snapshot = settled
                    state.observe(snapshot)
                    if state.status != 'running':
                        return terminal()
                    if snapshot.get('site', {}).get('incompleteSubmission'):
                        return await recover_incomplete_submission(browser_session, page, snapshot)
                    kind, problem = advance_decision(snapshot)
                    problem = state.admit('advance_test', {}, snapshot) or problem
                    if problem:
                        return rejected_test_advance(snapshot, problem)
                    proposed = navigation_intent(label, metadata)
                    if proposed != kind:
                        logger.info('[TEST] requested=%s but count=%s requires=%s; choosing correct navigation',
                                    proposed, question_range(snapshot), kind)
                        return await advance_current_test(browser_session)
                    # Preserve a concrete, correctly identified button. Auto
                    # discovery need not identify that same button a second time.
                    logger.info('[TEST] direct %s accepted; count=%s; index=%s', kind, question_range(snapshot), params['index'])
                blocked = forbidden_control(metadata) or (
                    SKIP_CHECK_MESSAGE if name == 'click' and control_type not in {'radio', 'checkbox', 'text'}
                    and check_answer_control(label, metadata) else None
                ) or state.admit(name, params, snapshot, label, control_type, nav_identity)
                if not blocked and test_in_progress(snapshot) and name == 'click' and re.search(
                        r'learning__dropDown(?:Li|ListTitleW|List_item)|sitemenu__', metadata):
                    blocked = 'Finish the active Test using Next/Submit; do not exit through the lesson/step menu'
                if blocked:
                    logger.info("[GUARD] action=%s blocked: %s", name, blocked)
                    if (snapshot.get('authenticated') and state.unit and not test_in_progress(snapshot)
                            and not forbidden_control(metadata) and not forbidden_control(label)
                            and leaves_drag_activity(name, label, nav_identity) and state.drag_progress_problem(snapshot)):
                        # The guard did its job; this is not a failed UI click.
                        # Give the model an actual recovery observation and a
                        # corrected immediate goal instead of repeating a terse error.
                        updated = await tab_flow.observe(browser_session, timeout=15)
                        state.observe(updated)
                        if state.status != 'running':
                            return terminal()
                        if drag_context(updated) == drag_context(snapshot) and state.drag_progress_problem(updated):
                            attempts = state.recover_drag_navigation(updated)
                            logger.info('[RECOVERY] unfinished-drag navigation rejected=%s/6; current=%s / %s',
                                        attempts, updated['site'].get('lesson'), updated['site'].get('step'))
                            if state.status != 'running':
                                return terminal()
                        note = ('The requested navigation was NOT executed. This is an unfinished-task guard, '
                                'not a broken menu or click. Discard the plan to restart at Lesson 1. '
                                'Resume the CURRENT activity shown below, complete it, then audit remaining lessons. '
                                'Keep completed lessons and Speaking excluded.\n' + describe(updated))
                        return ActionResult(extracted_content=note, include_extracted_content_only_once=True,
                            long_term_memory='Navigation was rejected because the current drag activity is unfinished. '
                                'Resume ' + updated.get('site', {}).get('lesson', '') + ' / '
                                + updated.get('site', {}).get('step', '') + '; do not restart at Lesson 1.',
                            metadata={'guard_rejected': True, 'recovery': 'resume_current_activity'})
                    return ActionResult(error=blocked)
                if name == 'click' and state.unit and snapshot.get('authenticated'):
                    already_selected = selected_radio_id(node, snapshot)
                    if already_selected:
                        updated = await settled_snapshot(page, settings)
                        state.observe(updated)
                        if state.status != 'running':
                            return terminal()
                        if (updated.get('target_id') != snapshot.get('target_id') or
                                content_key(updated) != content_key(snapshot)):
                            return observed_result(updated, 'The answer/question state changed. The old click was discarded; inspect current selections.')
                        if selected_radio_id(node, updated):
                            attempts = state.recover_selected_radio(updated, already_selected)
                            progress = radio_progress(updated)
                            logger.info('[RECOVERY] selected radio=%s; duplicate click skipped; attempts=%s/6; unanswered_groups=%s',
                                        already_selected, attempts, progress['unansweredGroups'])
                            if state.status != 'running':
                                return terminal()
                            guidance = (f'Radio {already_selected} is already selected (live checked=true). '
                                        'No click was dispatched; the previous selection succeeded. ' + progress['instruction'])
                            result = observed_result(updated, guidance, memory=guidance)
                            result.metadata = {'recovery': 'already_selected_radio', 'attempt': attempts}
                            return result
                # Only admitted actions enter the physical-action stall counter.
                # Rejected navigation has the independent bounded recovery above.
                if name not in {'advance_test', 'answer_dropdown'} and state.track_action(name, params, snapshot, label or metadata):
                    return terminal()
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
                        if updated.get('site', {}).get('incompleteSubmission'):
                            return await recover_incomplete_submission(
                                browser_session, await browser_session.get_current_page(), updated)
                        state.observe(updated)
                        if state.status != "running":
                            return terminal()
                        result.include_extracted_content_only_once = True
                        if not result.long_term_memory:
                            result.long_term_memory = 'Executed ' + name + '; observed the resulting TOEIC state. Completion still requires UI evidence.'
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
        return observed_result(snapshot)

    @tools.action(description="Optional automatic Test navigation after entering every visible answer. Reads current/total and clicks Next or final Submit. Prefer a normal click on the visible button; if automatic discovery fails, use its fresh browser index instead of repeating this tool. Cancels unanswered-questions warnings. Give a non-empty reason.")
    async def advance_test(reason: str, browser_session: BrowserSession) -> ActionResult:
        if not reason.strip():
            return ActionResult(error='Give a non-empty reason for advancing the Test')
        return await advance_current_test(browser_session)

    @tools.action(description="Listen to the actual audio/video file of the current question, including Tests without transcripts. Returns an audio-model transcription, not an answer key. Use reason and optional observed media_number (0 chooses the unique/playing player). Does not click Play, Record, Next or Submit; no microphone. Prefer the visible lesson transcript when available.")
    async def listen_to_audio(reason: str, browser_session: BrowserSession, media_number: int = 0) -> ActionResult:
        if not reason.strip() or media_number < 0:
            return ActionResult(error='Give a reason and a non-negative observed media_number')
        page = await browser_session.get_current_page()
        snapshot = await settled_snapshot(page, settings)
        state.observe(snapshot)
        if state.status != 'running':
            return terminal()
        if not state.unit or not snapshot.get('authenticated') or snapshot.get('login') or snapshot.get('conflict'):
            return ActionResult(error='Lock the authenticated current unit before listening')
        current = next((row for row in snapshot.get('site', {}).get('lessons', []) if row.get('current')), {})
        if current.get('skill', '').casefold() == 'speaking':
            return ActionResult(error='Speaking is still excluded. This tool supplies Listening input only.')
        try:
            async with asyncio.timeout(115):
                text = await listening.listen(browser_session, snapshot, media_number)
        except (ListeningError, TimeoutError) as exc:
            message = str(exc) if isinstance(exc, ListeningError) else 'Listening timed out; no complete audio is confirmed.'
            return ActionResult(error=message)
        return ActionResult(extracted_content='Audio-model transcription from the current media (recognition errors are possible):\n'
            + text + '\nReason from this source and the visible question/choices. Select an answer separately. '
            'In Test use Next/Submit after selection; no CHECK or transcript button is needed. '
            'Reading the file does not mark playback complete; use the visible Play if the lesson requires it.',
            include_extracted_content_only_once=True,
            long_term_memory='Real audio input was transcribed for the current question. inspect_toeic restores its cached text; do not guess merely because the website has no transcript.')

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
                            include_extracted_content_only_once=True,
                            long_term_memory='Read the complete source for ' + site.get('lesson', '') +
                                '. The runtime retains it and reattaches it to lesson observations; inspect_toeic retrieves it again.')

    @tools.action(description="Return to the original lesson tab after the Unit Test result. Give a reason. This does not close, submit, restart, or mark the test completed. Inspect the lesson menu for actual completion.")
    async def return_to_lesson(reason: str, browser_session: BrowserSession) -> ActionResult:
        if not reason.strip():
            return ActionResult(error="Give a non-empty reason for returning")
        try:
            snapshot = await tab_flow.return_to_lesson(browser_session)
        except (ValueError, TimeoutError) as exc:
            return ActionResult(error=str(exc))
        state.observe(snapshot)
        return terminal() if state.status != "running" else observed_result(snapshot, 'Returned to the lesson tab; inspect actual saved completion.')

    @tools.action(description="Answer one TOEIC dropdown. Use blank_id from the latest dropdowns.id, or blank_number from dropdowns.number (1-based in the CURRENT question). Leave option_text empty to open/read choices; otherwise supply the exact visible option. Known nested IDs are resolved only when unambiguous. Never repeat an unknown ID; use the returned current blank identifiers.")
    async def answer_dropdown(browser_session: BrowserSession, blank_id: str = "", option_text: str = "",
                              blank_number: int = 0) -> ActionResult:
        page = await browser_session.get_current_page()
        snapshot = await settled_snapshot(page, settings)
        state.observe(snapshot)
        if state.status != 'running':
            return terminal()

        def failure(message, current):
            logger.warning('[DROPDOWN] rejected id=%s number=%s: %s; current_ids=%s',
                           blank_id, blank_number, message,
                           [(item.get('number'), item.get('id')) for item in current.get('site', {}).get('dropdowns', [])])
            return ActionResult(error=message, extracted_content=describe(current),
                                include_extracted_content_only_once=True)

        problem = state.admit('answer_dropdown', {}, snapshot)
        blank, reference_problem = resolve_dropdown(snapshot, blank_id, blank_number, option_text)
        if problem or reference_problem:
            return failure(problem or reference_problem, snapshot)
        if blank.get('frame'):
            return failure('The dropdown is inside an unsupported iframe. No click was made.', snapshot)
        context = dropdown_context(snapshot)
        logger.info('[DROPDOWN] requested=%s/%s resolved=%s number=%s open=%s',
                    blank_id, blank_number, blank['id'], blank.get('number'), blank.get('open'))
        if blank.get("correct"):
            return observed_result(snapshot, 'This blank already has correct feedback; leave it unchanged.')
        if option_text and blank.get("selected") == option_text:
            return observed_result(snapshot, 'The requested option is already selected; no click was made. Inspect task completion separately.')
        selector = blank.get('selector')
        if not selector:
            return failure('A fresh selector for this blank is unavailable. No click was made.', snapshot)
        tracked = False

        def track_attempt(current):
            # Invalid aliases are recoverable argument errors, not failed mouse
            # actions. Only resolved, dispatchable requests enter this counter.
            return state.track_action('answer_dropdown',
                {'blank_id': blank['id'], 'option_text': option_text}, current, 'dropdown ' + blank['id'])

        if not blank.get("options"):
            controls = await visible_elements(page, selector + ' .DDLOptions__selected')
            if not controls:
                controls = await visible_elements(page, selector)
            if len(controls) != 1:
                return failure('Dropdown is not uniquely visible; no click was made.', snapshot)
            if track_attempt(snapshot):
                return terminal()
            tracked = True
            await controls[0].click()
            snapshot = await settled_snapshot(page, settings)
            refreshed = same_dropdown(snapshot, blank, context)
            if not refreshed:
                return failure('The question or dropdown changed while opening. Inspect the current blanks before selecting.', snapshot)
            blank = refreshed
        choices = blank.get("options", [])
        if not option_text:
            if not choices:
                return failure('The dropdown click was dispatched but no choices are visible. Inspect overlays before retrying.', snapshot)
            return observed_result(snapshot, 'Opened dropdown ' + blank['id'] + '; choose an exact visible option.',
                                   memory='Opened dropdown ' + blank['id'] + ' (number ' + str(blank.get('number')) + ').')
        if option_text not in choices:
            return failure('The requested text is not a visible option in this blank: ' + json.dumps(choices), snapshot)
        matching = []
        for element in await visible_elements(page, selector + " .DDLOptions__listItem"):
            if " ".join((await element.evaluate("() => this.innerText.trim()")).split()) == option_text:
                matching.append(element)
        if len(matching) != 1:
            return failure('The option is not unique inside the open dropdown. No option click was made.', snapshot)
        if not tracked and track_attempt(snapshot):
            return terminal()
        await matching[0].click()
        updated = await settled_snapshot(page, settings)
        selected = same_dropdown(updated, blank, context)
        if not selected or selected.get('selected') != option_text:
            return failure('The click was dispatched but the chosen value is unconfirmed. Inspect before retrying.', updated)
        state.observe(updated)
        logger.info('[DROPDOWN] selection confirmed number=%s id=%s value=%s', blank.get('number'), blank['id'], option_text)
        return terminal() if state.status != 'running' else observed_result(updated,
            'Dropdown selection confirmed. Inspect task completion separately.',
            memory='Selected ' + option_text + ' in dropdown ' + blank['id'] + '; rendered selection confirmed.')

    @tools.action(description="Drag one TOEIC answer using fresh bankTiles/dropZones from inspect_toeic. source_description is visible bank text; target_description is its target ID (or observed selector if IDs repeat). For duplicate bank text, also give source_id equal to the observed bank tile key. Verifies an actual tile inside the target; task completion is checked separately. Never skip a failed drag.")
    async def drag_and_drop(source_description: str, target_description: str, browser_session: BrowserSession,
                            source_id: str = '') -> ActionResult:
        def failure(message, snapshot=None):
            logger.warning('[DRAG] failed: %s', message)
            return ActionResult(error=message + ' This task remains unfinished; do not click Next to bypass it.',
                extracted_content=describe(snapshot) if snapshot else None, include_extracted_content_only_once=True)

        if not source_description.strip() or not target_description.strip():
            return failure('Source and target descriptions must be non-empty')
        for description in (source_description, target_description):
            if forbidden_control(description):
                return failure('Forbidden drag source or destination')
        page = await browser_session.get_current_page()
        try:
            current = await settled_snapshot(page, settings)
            state.observe(current)
            if state.status != "running":
                return terminal()
            problem = state.admit("drag_and_drop", {}, current)
            if problem:
                return failure(problem, current)
            site = current.get('site', {})
            zones, bank = site.get('dropZones', []), site.get('bankTiles', [])
            requested = clean_text(source_description).casefold()
            selected_zones = [zone for zone in zones if target_description in {zone.get('id'), zone.get('selector')}]
            matching_tiles = [tile for tile in bank if clean_text(tile.get('text', '')).casefold() == requested
                              and (not source_id or source_id == tile.get('key'))]
            logger.info('[DRAG] preflight target=%s; targets=%s; bank_tiles=%s; target_matches=%s; source_matches=%s',
                        target_description, len(zones), len(bank), len(selected_zones), len(matching_tiles))
            if len(selected_zones) != 1:
                return failure('The target ID is missing or repeated. Use a unique target ID or its freshly observed selector.', current)
            zone = selected_zones[0]
            if any(clean_text(item.get('text', '')).casefold() == requested for item in zone.get('items', [])):
                return observed_result(current, 'The requested tile is already in this target. No drag was made. '
                    'Placement alone does not establish task completion.')
            if zone.get('items'):
                return failure('The target already contains an answer tile. Inspect or return to editing before replacing it.', current)
            if len(matching_tiles) != 1:
                return failure('The source text is missing or duplicated in the visible bank. Read bankTiles; for duplicate text supply its source_id/key.', current)
            if (site.get('dragActivity') or {}).get('frame'):
                return failure('This drag exercise is inside an iframe unsupported by the physical-drag adapter.', current)
            tile = matching_tiles[0]
            if not tile.get('selector') or not zone.get('selector'):
                return failure('Fresh rendered source/target selectors are unavailable. Call inspect_toeic.', current)
            sources = await visible_elements(page, tile['selector'])
            targets = await visible_elements(page, zone['selector'])
            if len(sources) != 1 or len(targets) != 1:
                return failure('The source or target changed after inspection. Read the fresh answer bank.', current)
            source, target = sources[0], targets[0]
            # Selectors are derived from the current DOM and can change when the
            # bank reorders. Recheck both identity and occupancy before pressing.
            source_text = clean_text(await source.evaluate('() => this.innerText.trim()')).casefold()
            target_id = await target.evaluate('() => this.id')
            occupied = await target.evaluate("""() => !!this.querySelector('.dnditem,.wordBankTile') ||
                (this.matches('.TTpanswerDiv.droptarget') && !!this.innerText.trim())""")
            if source_text != requested or target_id != zone.get('domId', zone['id']) or str(occupied).casefold() == 'true':
                return failure('Source text or target contents changed before the drag. Inspect again.', current)
            await physical_drag(browser_session, page, source, target, settings.drag_mode)
            logger.info("[DRAG] operation executed (mode=%s)", settings.drag_mode)
            updated = await settled_snapshot(page, settings)
            if drag_context(updated) != drag_context(current):
                return failure('The active question changed during the drag; placement is unconfirmed.', updated)
            placed_zones = [item for item in updated.get('site', {}).get('dropZones', [])
                            if item.get('selector') == zone['selector'] and item.get('id') == zone['id']]
            confirmed = len(placed_zones) == 1 and any(
                clean_text(item.get('text', '')).casefold() == requested for item in placed_zones[0].get('items', []))
            state.observe(updated)
            activity = updated.get('site', {}).get('dragActivity') or {}
            logger.info('[DRAG] tile_placement=%s; filled_targets=%s/%s; bank_remaining=%s; task_progress=%s',
                        confirmed, activity.get('filledTargets'), activity.get('totalTargets'),
                        len(updated.get('site', {}).get('bankTiles', [])), activity.get('taskProgress'))
            if not confirmed:
                return failure('The drag was dispatched, but no matching answer tile is confirmed inside the requested target. Inspect overlays/editing state before retrying.', updated)
            completion_instruction = ('Fill every remaining Test target, then use Next or final Submit. No Check/Completed indicator is required in Test.'
                                      if test_in_progress(updated) else
                                      'Fill every remaining target, confirm placement, then use Next without Check Answer.')
            return observed_result(updated, 'Answer tile placement confirmed. Re-read the bank before the next drag. '
                + completion_instruction,
                memory='Placed ' + source_description + ' in ' + target_description +
                    '; target tile confirmed. ' + completion_instruction)
        except ValueError as exc:
            return failure(str(exc))
        except Exception as exc:
            logger.warning("[DRAG] interrupted (%s)", type(exc).__name__)
            return failure('Drag was interrupted (' + type(exc).__name__ + '). Inspect placement before another attempt')

    return tools

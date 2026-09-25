import asyncio
import io
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import patch

from authentication import Authenticator, focus_page, submit_credentials
from exercise_tools import physical_drag, control_description
from run_state import RunState, forbidden_control
from settings import Redactor, SafeFormatter, Settings


def snapshot(target="A", kind="login", **changes):
    result = dict(target_id=target, url="https://edtoeic.engdis.com/EdToeic1#/login",
                  title="TOEIC", text="", units=[], activeUnits=[], completion=[],
                  login=kind == "login", authenticated=kind == "lesson", conflict=kind == "conflict",
                  error=kind == "error", controls=dict(username=True, password=True, submit=True))
    if kind == "lesson":
        result.update(url="https://learning.example.test/#/unit/1", text="Unit 1\nCHECK", units=["Unit 1"])
    result.update(changes)
    return result


class Page:
    def __init__(self, state):
        self.state = state
        self.gotos = []

    async def get_target_info(self):
        return {"targetId": self.state["target_id"]}

    async def get_url(self):
        return self.state["url"]

    async def goto(self, url):
        self.gotos.append(url)
        self.state["url"] = url

    async def evaluate(self, *args):
        return "{}"


class Browser:
    def __init__(self, pages):
        self.pages = pages
        self.current = pages[0] if pages else None
        self.created = 0

    async def get_pages(self):
        return self.pages[:]

    async def get_current_page(self):
        return self.current

    async def new_page(self, url):
        self.created += 1
        page = Page(snapshot("new", url=url))
        self.pages.append(page)
        return page


class LoginTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings("fixture-user", "fixture-password", "fixture-key", login_timeout=8)
        self.clock = 100.0
        self.submits = 0
        self.log_stream = io.StringIO()
        self.log = logging.Logger("test")
        handler = logging.StreamHandler(self.log_stream)
        handler.setFormatter(SafeFormatter(Redactor((self.settings.username, self.settings.password))))
        self.log.addHandler(handler)
        self.auth = Authenticator(self.settings, self.log, Redactor((self.settings.username, self.settings.password)),
                                  inspect=self.inspect, focus=self.focus, submit=self.submit,
                                  clock=lambda: self.clock, sleep=self.sleep)
        self.on_submit = lambda browser: setattr(browser.pages[0], "state", snapshot("A", "lesson"))

    async def inspect(self, page, settings):
        return page.state.copy()

    async def focus(self, browser, target):
        browser.current = next(page for page in browser.pages if page.state["target_id"] == target)

    async def submit(self, browser, page, settings):
        self.submits += 1
        self.on_submit(browser)
        return True

    async def sleep(self, seconds):
        self.clock += seconds
        await asyncio.sleep(0)

    async def test_clean_login_fills_once(self):
        browser = Browser([Page(snapshot())])
        result = await self.auth.perform_login(browser)
        self.assertTrue(result.ok)
        self.assertEqual(self.submits, 1)
        self.assertNotIn(self.settings.password, self.log_stream.getvalue())

    async def test_delayed_login_controls_are_observed_and_submitted_once(self):
        browser = Browser([Page(snapshot(controls=dict(username=False, password=False, submit=False)))])
        sleep = self.sleep
        async def load_controls(seconds):
            await sleep(seconds)
            if self.clock >= 105 and self.submits == 0:
                browser.pages[0].state = snapshot()
        self.auth.sleep = load_controls
        # Allow both slow initial loading and the required post-submission settling period.
        self.settings = Settings('fixture-user', 'fixture-password', 'fixture-key', login_timeout=15)
        self.auth.settings = self.settings
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 1)
        self.assertIn('waiting for login controls', self.log_stream.getvalue())
        self.assertIn('page state changed', self.log_stream.getvalue())

    async def test_missing_controls_have_progress_logs_and_specific_result(self):
        browser = Browser([Page(snapshot(controls=dict(username=True, password=False, submit=True)))])
        result = await self.auth.perform_login(browser)
        self.assertEqual(result.code, 'login_controls_not_ready')
        self.assertEqual(self.submits, 0)
        self.assertIn('waiting for login controls', self.log_stream.getvalue())

    async def test_inspection_failures_are_logged_without_raw_error_contents(self):
        self.auth.inspect = AsyncMock(side_effect=RuntimeError('fixture-password'))
        await self.auth.scan(Browser([Page(snapshot())]))
        output = self.log_stream.getvalue()
        self.assertIn("inspection_errors=['RuntimeError']", output)
        self.assertNotIn('fixture-password', output)

    async def test_new_tab_cross_domain_focuses_learning_page(self):
        browser = Browser([Page(snapshot()), Page(snapshot("unrelated", "unknown", url="https://example.org"))])
        self.on_submit = lambda b: b.pages.append(Page(snapshot("B", "lesson")))
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertEqual(browser.current.state["target_id"], "B")
        self.assertEqual(self.submits, 1)

    async def test_replaced_login_tab(self):
        browser = Browser([Page(snapshot())])
        self.on_submit = lambda b: setattr(b, "pages", [Page(snapshot("B", "lesson"))])
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertEqual(browser.current.state["target_id"], "B")

    async def test_existing_session_and_conflicting_login_tab(self):
        browser = Browser([Page(snapshot("A", "conflict")), Page(snapshot("B", "lesson"))])
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 0)
        self.assertEqual(browser.current.state["target_id"], "B")

    async def test_active_session_without_learning_tab_never_submits(self):
        browser = Browser([Page(snapshot("A", "conflict"))])
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.clock += 50
        browser.pages[0].state = snapshot()
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 0)

    async def test_uncertain_submission_never_retries_even_after_cooldown(self):
        browser = Browser([Page(snapshot())])
        self.on_submit = lambda b: None
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.clock += 60
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 1)

    async def test_late_authenticated_tab_recovers_without_resubmission(self):
        browser = Browser([Page(snapshot())])
        self.on_submit = lambda b: None
        await self.auth.perform_login(browser)
        browser.pages.append(Page(snapshot("B", "lesson")))
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 1)

    async def test_exception_after_click_cannot_reopen_retry_gate(self):
        async def interrupted(browser, page, settings):
            self.submits += 1
            raise RuntimeError("fixture-password should never appear in logs")
        self.auth.submit = interrupted
        browser = Browser([Page(snapshot())])
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.clock += 60
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 1)
        self.assertNotIn("fixture-password", self.log_stream.getvalue())

    async def test_transient_authenticated_page_is_not_success(self):
        browser = Browser([Page(snapshot())])
        original_sleep = self.sleep
        async def transient(seconds):
            await original_sleep(seconds)
            if self.clock >= 101:
                browser.pages[0].state = snapshot()
        self.auth.sleep = transient
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 1)

    async def test_reauthentication_has_cooldown_then_succeeds(self):
        browser = Browser([Page(snapshot())])
        await self.auth.perform_login(browser)
        browser.pages[0].state = snapshot()
        self.assertEqual((await self.auth.perform_login(browser)).code, "cooldown")
        self.clock += 31
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertEqual(self.submits, 2)

    async def test_untrusted_origin_never_receives_credentials(self):
        for url in ("https://evil.example/login", "https://edtoeic.engdis.com.evil.example/login", "http://edtoeic.engdis.com/login"):
            result = await self.auth.perform_login(Browser([Page(snapshot(url=url))]))
            self.assertEqual(result.code, "untrusted_origin")
        self.assertEqual(self.submits, 0)

    async def test_simultaneous_requests_serialize(self):
        browser = Browser([Page(snapshot())])
        results = await asyncio.gather(self.auth.perform_login(browser), self.auth.perform_login(browser))
        self.assertTrue(all(r.ok for r in results))
        self.assertEqual(self.submits, 1)

    async def test_startup_reuses_blank_tab(self):
        blank = Page(snapshot("A", "unknown", url="about:blank"))
        browser = Browser([blank])
        await self.auth.open_site(browser)
        self.assertEqual(browser.created, 0)
        self.assertEqual(len(blank.gotos), 1)

    async def test_startup_preserves_existing_learning_tab(self):
        blank, lesson = Page(snapshot("A", "unknown", url="about:blank")), Page(snapshot("B", "lesson"))
        browser = Browser([blank, lesson])
        await self.auth.open_site(browser)
        self.assertIs(browser.current, lesson)
        self.assertEqual(blank.gotos, [])

    async def test_recovery_rejects_another_unit_tab(self):
        self.auth.current_unit = lambda: "Unit 1"
        browser = Browser([Page(snapshot("A", "conflict")), Page(snapshot("B", "lesson", units=["Unit 2"]))])
        self.assertFalse((await self.auth.perform_login(browser)).ok)
        self.assertEqual(browser.current.state["target_id"], "A")
        self.assertEqual(self.submits, 0)

    async def test_attempt_limit_is_enforced(self):
        browser = Browser([Page(snapshot())])
        self.auth.attempts = self.settings.max_logins
        self.assertEqual((await self.auth.perform_login(browser)).code, "attempt_limit")
        self.assertEqual(self.submits, 0)

    async def test_unrelated_tabs_cannot_signal_success(self):
        browser = Browser([Page(snapshot()), Page(snapshot("other", "unknown", url="https://example.com"))])
        self.on_submit = lambda b: None
        self.assertFalse((await self.auth.perform_login(browser)).ok)

    async def test_current_lesson_wins_over_old_restored_lesson(self):
        old = Page(snapshot("old", "lesson", units=["Unit 2"]))
        active = Page(snapshot("active", "lesson", units=["Unit 1"]))
        browser = Browser([old, active])
        browser.current = active
        self.assertTrue((await self.auth.perform_login(browser)).ok)
        self.assertIs(browser.current, active)
        self.assertEqual(self.submits, 0)

    async def test_ambiguous_restored_lessons_never_trigger_login(self):
        browser = Browser([Page(snapshot()), Page(snapshot("B", "lesson")),
                           Page(snapshot("C", "lesson", units=["Unit 2"]))])
        self.assertEqual((await self.auth.perform_login(browser)).code, "ambiguous_tabs")
        self.assertEqual(self.submits, 0)


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_focus_waits_for_event_result_and_verifies_target(self):
        calls = []
        class Event:
            def __init__(self, target_id):
                self.target_id = target_id
            def __await__(self):
                async def wait():
                    calls.append("event awaited")
                return wait().__await__()
            async def event_result(self, **kwargs):
                calls.append("result awaited")
                browser.current = browser.pages[1]
        browser = Browser([Page(snapshot()), Page(snapshot("B", "lesson"))])
        browser.event_bus = SimpleNamespace(dispatch=lambda event: event)
        with patch.dict("sys.modules", {"browser_use.browser.events": SimpleNamespace(SwitchTabEvent=Event)}):
            await focus_page(browser, "B")
        self.assertEqual(calls, ["event awaited", "result awaited"])

    async def test_credentials_are_cdp_arguments_not_evaluated_source(self):
        settings = Settings("fixture-user", "fixture-secret", "fixture-key")
        runtime = SimpleNamespace(
            evaluate=AsyncMock(return_value={"result": {"objectId": "global"}}),
            callFunctionOn=AsyncMock(return_value={"result": {"value": {"submitted": True}}}),
            releaseObject=AsyncMock(),
        )
        browser = SimpleNamespace(cdp_client=SimpleNamespace(send=SimpleNamespace(Runtime=runtime)))
        class SessionPage:
            @property
            async def session_id(self):
                return "s"
        self.assertTrue(await submit_credentials(browser, SessionPage(), settings))
        params = runtime.callFunctionOn.call_args.args[0]
        self.assertNotIn(settings.password, params["functionDeclaration"])
        self.assertNotIn(settings.password, runtime.evaluate.call_args.args[0]["expression"])
        self.assertEqual(params["arguments"][2]["value"]["password"], settings.password)
        runtime.releaseObject.assert_awaited_once()


class GuardTests(unittest.TestCase):
    def dining_dashboard(self):
        return snapshot(kind="lesson", units=[], headings=['Dining Out'], activeUnits=['Unit 4: Dining Out'],
                        currentUnitCards=[dict(number='4', title='Dining Out', label='Unit 4: Dining Out', source='continue-card')])

    def test_title_only_lock_keeps_number_and_allows_continue(self):
        state = RunState()
        dashboard = self.dining_dashboard()
        self.assertIsNone(state.lock_unit('Dining Out', dashboard))
        self.assertEqual(state.unit, 'Unit 4: Dining Out')
        self.assertIsNone(state.admit('click', {}, dashboard, 'Continue Unit 4'))
        self.assertIsNotNone(state.admit('click', {}, dashboard, 'Continue Unit 5'))
        state.observe(snapshot(kind='lesson', units=['Unit 4']))
        self.assertEqual(state.status, 'running')
        state.observe(snapshot(kind='lesson', units=['Dining Out']))
        self.assertEqual(state.status, 'running')

    def test_relocking_alias_never_drops_number(self):
        state = RunState()
        self.assertIsNone(state.lock_unit('Unit 4', self.dining_dashboard()))
        self.assertIsNone(state.lock_unit('Dining Out', self.dining_dashboard()))
        self.assertEqual(state.unit, 'Unit 4: Dining Out')

    def test_wrong_title_and_ambiguous_resume_cards_are_rejected(self):
        state = RunState()
        dashboard = self.dining_dashboard()
        self.assertIsNotNone(state.lock_unit('Travel', dashboard))
        dashboard['currentUnitCards'].append(dict(number='5',title='Travel',label='Unit 5: Travel'))
        self.assertIsNotNone(state.lock_unit('Dining Out', dashboard))
        self.assertIsNone(state.unit)

    def test_plain_unrelated_heading_cannot_lock_unit(self):
        state = RunState()
        self.assertIsNotNone(state.lock_unit('Dining Out', snapshot(kind='lesson', units=[], headings=['Dining Out'])))

    def test_generic_continue_is_bound_to_its_parent_unit(self):
        card = SimpleNamespace(attributes={'class':'home__details'}, parent_node=None,
                               get_all_children_text=lambda **kwargs: 'Unit 5 Travel Continue')
        button = SimpleNamespace(attributes={}, parent_node=card, children_nodes=[],
                                 get_all_children_text=lambda **kwargs: 'Continue')
        label, _, control_type = control_description(button)
        self.assertIn('Unit 5', label)
        state = RunState(unit='Unit 4: Dining Out')
        self.assertIsNotNone(state.admit('click', {}, self.dining_dashboard(), label, control_type))

    def test_forbidden_controls(self):
        for label in ("Show Answer", "btnShowAnswer", "fa-eye", "view_correct_answer", "Start recording", "Next Unit"):
            self.assertIsNotNone(forbidden_control(label), label)
        for label in ("CHECK", "NEXT", "Show Transcript", "Captions", "Play"):
            self.assertIsNone(forbidden_control(label), label)

    def test_no_exercises_before_lock(self):
        state = RunState()
        self.assertIsNotNone(state.admit("input", {}, snapshot(kind="lesson"), "answer"))
        self.assertIsNone(state.lock_unit("Unit 1", snapshot(kind="lesson")))
        self.assertIsNone(state.admit("input", {}, snapshot(kind="lesson"), "answer"))

    def test_lock_cannot_change_or_match_unit_10_as_unit_1(self):
        state = RunState()
        self.assertIsNotNone(state.lock_unit("Unit 1", snapshot(kind="lesson", units=["Unit 10"])))
        self.assertIsNone(state.lock_unit("Unit 1", snapshot(kind="lesson")))
        self.assertIsNotNone(state.lock_unit("Unit 2", snapshot(kind="lesson", units=["Unit 2"])))

    def test_completed_unit_blocks_next_before_execution(self):
        state = RunState(unit="Unit 1")
        result = state.admit("click", {}, snapshot(kind="lesson", text="Unit 1 complete"), "NEXT")
        self.assertIsNotNone(result)
        self.assertEqual(state.status, "completed")

    def test_exercise_scores_and_other_units_are_not_completion(self):
        for text in ("Exercise complete\n100%", "Unit 2 complete", "Unit 1 not complete", "In this unit complete each exercise", "Unit 1 complete 50%"):
            state = RunState(unit="Unit 1")
            state.observe(snapshot(kind="lesson", text=text))
            self.assertEqual(state.status, "running", text)

    def test_unit_changes_and_other_unit_links_are_blocked(self):
        state = RunState(unit="Unit 1")
        self.assertIsNotNone(state.admit("click", {}, snapshot(kind="lesson"), "Unit 2: Travel"))
        state.observe(snapshot(kind="lesson", units=["Unit 2"]))
        self.assertEqual(state.status, "blocked")

    def test_password_input_and_premature_success_are_blocked(self):
        state = RunState(unit="Unit 1")
        self.assertIsNotNone(state.admit("input", {}, snapshot(kind="lesson"), "password", "password"))
        self.assertIsNotNone(state.admit("done", {"success": True}, snapshot(kind="lesson")))
        self.assertIsNone(state.admit("done", {"success": False}, snapshot(kind="lesson")))

    def test_wait_loop_and_changed_state(self):
        state = RunState(unit="Unit 1")
        page = snapshot(kind="lesson")
        self.assertIsNone(state.track_action("wait", {"seconds": 3}, page))
        self.assertIsNone(state.track_action("wait", {"seconds": 5}, page))
        self.assertIsNotNone(state.track_action("wait", {"seconds": 2}, page))
        state = RunState(unit="Unit 1")
        for n in range(20):
            self.assertIsNone(state.track_action("click", {"index": n}, snapshot(kind="lesson", text=str(n)), "NEXT"))

    def test_saved_state_and_redacted_urls(self):
        redact = Redactor(("secret username", "secret-password"))
        self.assertNotIn("token=", redact.url("https://example.test/home?token=secret-password#/unit?auth=bad"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            RunState(unit="secret username").save(path, redact)
            self.assertEqual(json.loads(path.read_text())["unit"], "[REDACTED]")


class DragTests(unittest.IsolatedAsyncioTestCase):
    async def test_smooth_drag_holds_button_and_releases_on_failure(self):
        events = []
        async def dispatch(params, **kwargs):
            events.append(params)
            if params["type"] == "mouseMoved" and params.get("buttons") == 1:
                raise RuntimeError("DOM gone")
        browser = SimpleNamespace(cdp_client=SimpleNamespace(send=SimpleNamespace(Input=SimpleNamespace(dispatchMouseEvent=dispatch))))
        class SessionPage:
            @property
            async def session_id(self):
                return "session"
            async def evaluate(self, script):
                return '{"width": 1000, "height": 800}'
        element = SimpleNamespace(evaluate=AsyncMock(return_value='True'), get_bounding_box=AsyncMock(return_value={"x": 10, "y": 20, "width": 30, "height": 40}))
        with self.assertRaises(RuntimeError):
            await physical_drag(browser, SessionPage(), element, element)
        self.assertEqual(events[1]["x"], 25)
        self.assertEqual(events[1]["y"], 40)
        self.assertEqual(events[1]["buttons"], 1)
        self.assertEqual(events[-1]["type"], "mouseReleased")
        self.assertEqual(events[-1]["buttons"], 0)


if __name__ == "__main__":
    unittest.main()

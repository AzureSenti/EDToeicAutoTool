"""Deterministic authentication; neither credentials nor login DOM go to an LLM."""

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from settings import LOGIN_URL, ROOT
from run_state import same_unit

DOM_FUNCTION = (ROOT / "browser_dom.js").read_text(encoding="utf-8")


class AmbiguousLearningTabs(RuntimeError):
    pass


async def inspect_page(page, settings):
    raw = await page.evaluate(
        '(options) => (' + DOM_FUNCTION + ')("inspect", options, null)', settings.dom_options()
    )
    result = json.loads(raw)
    # Actor Page has no public target_id property in browser-use 0.13.10.
    result["target_id"] = (await page.get_target_info())["targetId"]
    return result


async def focus_page(browser, target_id):
    from browser_use.browser.events import SwitchTabEvent

    event = browser.event_bus.dispatch(SwitchTabEvent(target_id=target_id))
    await event
    await event.event_result(raise_if_any=True, raise_if_none=False)
    current = await browser.get_current_page()
    if current is None or (await current.get_target_info())["targetId"] != target_id:
        raise RuntimeError("Browser focus did not move to the requested learning tab")


async def submit_credentials(browser, page, settings):
    """Use CDP arguments, not interpolated JS/page.evaluate (which logs its arguments)."""
    session_id = await page.session_id
    runtime = browser.cdp_client.send.Runtime
    result = await runtime.evaluate({"expression": "globalThis", "returnByValue": False}, session_id=session_id)
    object_id = result["result"]["objectId"]
    try:
        result = await runtime.callFunctionOn({
            "objectId": object_id, "functionDeclaration": DOM_FUNCTION,
            "arguments": [{"value": "submit"}, {"value": settings.dom_options()},
                          {"value": {"username": settings.username, "password": settings.password}}],
            "returnByValue": True, "awaitPromise": True,
        }, session_id=session_id)
        if result.get("exceptionDetails"):
            # Never propagate CDP error payloads: they can contain function arguments.
            return False
        return result.get("result", {}).get("value", {}).get("submitted") is True
    finally:
        try:
            await runtime.releaseObject({"objectId": object_id}, session_id=session_id)
        except Exception:
            pass  # Redirects may already have destroyed the execution context.


@dataclass(frozen=True)
class LoginResult:
    ok: bool
    code: str
    message: str


class Authenticator:
    def __init__(self, settings, logger, redactor, *, inspect=inspect_page,
                 focus=focus_page, submit=submit_credentials, clock=time.monotonic, sleep=asyncio.sleep):
        self.settings, self.log, self.redact = settings, logger, redactor
        self.inspect, self.focus, self.submit = inspect, focus, submit
        self.clock, self.sleep = clock, sleep
        self.lock = asyncio.Lock()
        self.attempts = 0
        self.last_attempt = None
        self.pending = False
        self.authenticated_target = None
        self.current_unit = lambda: None
        self._last_scan_signature = None
        self._dismissed_notifications = set()

    async def scan(self, browser, label=None):
        pages = await browser.get_pages()
        failures = []
        async def one(page):
            try:
                async with asyncio.timeout(5):
                    snapshot = await self.inspect(page, self.settings)
                return page, snapshot
            except Exception as exc:
                failures.append(type(exc).__name__)
                return None  # A tab can disappear in the middle of a redirect.
        entries = [entry for entry in await asyncio.gather(*(one(page) for page in pages)) if entry]
        summaries = [
            {"id": s["target_id"], "title": self.redact(s.get("title", ""))[:120],
             "url": self.redact.url(s["url"]), "login": s["login"],
             "session_warning": s["conflict"], "error": s["error"],
             "authenticated": s["authenticated"], "controls": s.get("controls", {}),
             "notification": bool(s.get("site", {}).get("notificationDismiss")),
             "control_counts": s.get("control_counts", {}),
             "ready_state": s.get("ready_state", "unknown"),
             "visible_elements": s.get("visible_elements", 0)} for _, s in entries
        ]
        signature = json.dumps([summaries, sorted(failures)], sort_keys=True)
        if label or signature != self._last_scan_signature:
            self._last_scan_signature = signature
            current_id = None
            try:
                current = await browser.get_current_page()
                if current:
                    current_id = (await current.get_target_info())["targetId"]
            except Exception:
                pass
            self.log.info("[LOGIN] %s; focused=%s; tabs=%s; inspection_errors=%s",
                          label or "page state changed", current_id, summaries, sorted(failures))
        return entries

    async def choose_authenticated(self, browser, entries, before_ids=()):
        candidates = [(p, s) for p, s in entries if s["authenticated"]]
        locked_unit = self.current_unit()
        if locked_unit:
            candidates = [(p, s) for p, s in candidates if not s.get("units") or
                          all(same_unit(locked_unit, unit) for unit in s["units"])]
        try:
            current = await browser.get_current_page()
            current_id = (await current.get_target_info())["targetId"] if current else None
        except Exception:
            current_id = None  # The original login target may have just been replaced.
        lesson_states = [s for _, s in candidates if s.get("units")]
        if not locked_unit and lesson_states and not any(s["target_id"] == current_id for s in lesson_states):
            first_unit = lesson_states[0]["units"][0]
            if any(not same_unit(first_unit, unit) for s in lesson_states for unit in s["units"]):
                self.log.warning("[LOGIN] multiple different learning units are open; select the intended tab")
                raise AmbiguousLearningTabs("Select the intended existing learning tab before running")
        candidates.sort(key=lambda item: (
            bool(item[1].get("units")), item[1]["target_id"] == current_id,
            item[1]["target_id"] == self.authenticated_target,
            item[1]["target_id"] not in before_ids,
        ), reverse=True)
        for _, state in candidates:
            try:
                await self.focus(browser, state["target_id"])
                self.authenticated_target = state["target_id"]
                return state["target_id"]
            except Exception:
                continue
        return None

    async def open_site(self, browser):
        """Reuse an authenticated session or existing login tab before touching a blank tab."""
        entries = await self.scan(browser, "startup tabs")
        if await self.choose_authenticated(browser, entries):
            return
        for _, state in entries:
            if ((state["login"] and self._trusted(state["url"])) or state["conflict"] or
                    state.get("site", {}).get("notificationDismiss")):
                await self.focus(browser, state["target_id"])
                return
        pages = await browser.get_pages()
        page = await browser.get_current_page()
        # Preserve unrelated restored tabs. Reuse a blank/browser-internal tab if present.
        for candidate in ([page] if page else []) + pages:
            url = await candidate.get_url()
            if not url or url == "about:blank" or url.startswith(("chrome://", "edge://")):
                page = candidate
                break
        else:
            page = await browser.new_page(LOGIN_URL)
            await self.focus(browser, (await page.get_target_info())["targetId"])
            return
        await page.goto(LOGIN_URL)
        await self.focus(browser, (await page.get_target_info())["targetId"])

    async def perform_login(self, browser):
        async with self.lock:
            try:
                async with asyncio.timeout(self.settings.login_timeout + 15):
                    return await self._perform_login(browser)
            except TimeoutError:
                return LoginResult(False, "timeout", "Authentication timed out. No automatic resubmission is permitted.")
            except AmbiguousLearningTabs:
                return LoginResult(False, "ambiguous_tabs", "Multiple learning units are open. Select the intended existing tab before running.")
            except Exception as exc:
                self.log.warning("[LOGIN] operation interrupted (%s)", type(exc).__name__)
                return LoginResult(False, "interrupted", "Authentication was interrupted; inspect the browser and session log.")
            finally:
                # Do not leave filled credentials for a later screenshot/model observation.
                try:
                    async with asyncio.timeout(5):
                        for page in await browser.get_pages():
                            await page.evaluate('(options) => (' + DOM_FUNCTION + ')("clear", options, null)', self.settings.dom_options())
                except Exception:
                    pass

    async def _perform_login(self, browser):
        deadline = self.clock() + self.settings.login_timeout
        next_progress = self.clock() + 5
        entries = await self.scan(browser, "tabs before login")
        before_ids = {s["target_id"] for _, s in entries}
        # Redirects must remain authenticated across two observations before reporting success.
        stable_target, stable_since = None, None
        diagnostics = set()
        warning_logged = False
        while self.clock() < deadline:
            # The real login flow has an intermediate Notifications Center on a
            # separate origin. Dismiss its verified UI control once per message;
            # never classify the notification as successful authentication.
            for page, snapshot in entries:
                selector = snapshot.get("site", {}).get("notificationDismiss")
                if not selector:
                    continue
                message_id = (snapshot["target_id"], hashlib.sha256(
                    snapshot.get("text", "").encode()).hexdigest())
                self.pending = True
                if message_id in self._dismissed_notifications:
                    continue
                if len(self._dismissed_notifications) >= 5:
                    return LoginResult(False, "notification_limit", "Too many post-login messages; inspect the notification page.")
                controls = await page.get_elements_by_css_selector(selector)
                if len(controls) != 1:
                    return LoginResult(False, "notification_ambiguous", "The post-login dismiss control is ambiguous.")
                await self.focus(browser, snapshot["target_id"])
                self._dismissed_notifications.add(message_id)
                await controls[0].click()
                self.log.info("[LOGIN] dismissed verified post-login profile notification")
            target = await self.choose_authenticated(browser, entries, before_ids)
            if target:
                settled = self.last_attempt is None or self.clock() - self.last_attempt >= 5
                if target == stable_target and self.clock() - stable_since >= 2 and settled:
                    self.pending = False
                    self.log.info("[LOGIN] authenticated tab selected: %s", target)
                    return LoginResult(True, "authenticated", "Authenticated learning tab selected. Continue from the focused tab.")
                if target != stable_target:
                    stable_target, stable_since = target, self.clock()
            else:
                stable_target, stable_since = None, None
                if any(s["conflict"] for _, s in entries):
                    if not warning_logged:
                        self.log.warning("[LOGIN] active-session warning; scanning for existing learning tabs")
                        warning_logged = True
                    # Never submit when another login is reported; still allow a late tab to arrive.
                    if not self.pending:
                        self.pending = True
                elif not self.pending:
                    logins = [(p, s) for p, s in entries if s["login"] and not s["error"]]
                    if logins:
                        if self.last_attempt is not None and self.clock() - self.last_attempt < self.settings.login_cooldown:
                            self.log.warning("[LOGIN] login retry blocked by cooldown")
                            return LoginResult(False, "cooldown", "Login cooldown is active; inspect existing tabs. No credentials were submitted.")
                        if self.attempts >= self.settings.max_logins:
                            return LoginResult(False, "attempt_limit", "Authentication attempt limit reached. Manual session recovery is required.")
                        trusted = [(p, s) for p, s in logins if self._trusted(s["url"])]
                        if not trusted:
                            return LoginResult(False, "untrusted_origin", "Login origin is not approved for credential submission.")
                        page, state = trusted[0]
                        controls = state.get("controls", {})
                        if all(controls.get(name) for name in ("username", "password", "submit")):
                            self.log.info("[LOGIN] username field, password field and submit button found")
                            self.last_attempt = self.clock()
                            self.attempts += 1
                            # Set BEFORE submission. Exceptions/timeouts may occur after the click committed.
                            self.pending = True
                            await self.focus(browser, state["target_id"])
                            submitted = await self.submit(browser, page, self.settings)
                            self.log.info("[LOGIN] submission dispatched=%s; attempt=%s", submitted, self.attempts)
                            if not submitted:
                                return LoginResult(False, "submission_uncertain", "Login controls changed or submission failed. Automatic resubmission is blocked.")
                elif any(s["error"] for _, s in entries):
                    return LoginResult(False, "login_error", "The site reports a login/session error. Automatic resubmission is blocked.")
            await self.sleep(0.5)
            elapsed = self.clock() - self.last_attempt if self.last_attempt is not None else 0
            due = next((n for n in (1, 3, 5) if elapsed >= n and n not in diagnostics), None)
            if due is not None:
                diagnostics.add(due)
            label = f"tabs after {due}s" if due else None
            if self.clock() >= next_progress:
                remaining = max(0, round(deadline - self.clock()))
                label = label or f"waiting for {'authenticated tab' if self.pending else 'login controls or learning page'} ({remaining}s remaining)"
                next_progress = self.clock() + 5
            entries = await self.scan(browser, label)
        await self.scan(browser, "final tabs (authentication not confirmed)")
        if not self.pending and any(s["login"] for _, s in entries):
            return LoginResult(False, "login_controls_not_ready", "The login page was detected, but its controls were missing or ambiguous. Check control_counts and inspection_errors in session.log. No credentials were submitted.")
        return LoginResult(False, "not_confirmed", "No stable authenticated learning tab found. Stop; do not guess URLs or repeat login.")

    def _trusted(self, url):
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}" in self.settings.credential_origins

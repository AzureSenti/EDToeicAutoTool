"""Bounded observation and ownership of the Unit Test popup opened by the UI."""

import asyncio
import time

from authentication import focus_page
from run_state import same_unit
from ui_state import settled_snapshot


class TabFlow:
    def __init__(self, settings, state, logger, redactor, *, settle=settled_snapshot,
                 focus=focus_page, clock=time.monotonic, sleep=asyncio.sleep):
        self.settings, self.state, self.log, self.redact = settings, state, logger, redactor
        self.settle, self.focus, self.clock, self.sleep = settle, focus, clock, sleep
        self.parent = None
        self.test_target = None
        self.prefer_test = True
        self.before_targets = None

    @property
    def pending(self):
        return self.before_targets is not None

    async def pages(self, browser):
        async with asyncio.timeout(5):
            pages = await browser.get_pages()
            infos = await asyncio.gather(*(page.get_target_info() for page in pages))
        return list(zip(pages, infos))

    async def begin_test(self, browser, snapshot):
        if not self.state.include_unit_test:
            raise ValueError("Unit Test is excluded from this run")
        if not self.state.unit or not any(same_unit(self.state.unit, u) for u in snapshot.get("units", [])):
            raise ValueError("Unit Test launch requires the locked unit's lesson page")
        entries = await self.pages(browser)
        self.parent = snapshot["target_id"]
        self.before_targets = {info["targetId"] for _, info in entries}
        self.log.info("[TABS] Unit Test launch armed; parent=%s; before=%s", self.parent, sorted(self.before_targets))

    def matches_test(self, snapshot):
        test = snapshot.get("site", {}).get("unitTestPage")
        return bool(test and self.state.unit and same_unit(self.state.unit, test["unit"])
                    and snapshot.get("authenticated") and not snapshot.get("login")
                    and not snapshot.get("error") and not snapshot.get("conflict"))

    async def observe(self, browser, *, previous_snapshot=None, timeout=None):
        timeout = timeout or self.settings.transition_timeout
        deadline, last_log, last_failure = self.clock() + timeout, float("-inf"), "not_ready"
        while self.clock() < deadline:
            try:
                entries = await self.pages(browser)
                async with asyncio.timeout(5):
                    current = await browser.get_current_page()
                    current_id = (await current.get_target_info())["targetId"] if current else None
                if self.clock() - last_log >= 5:
                    self.log.info("[TABS] waiting=%s; focused=%s; parent=%s; test=%s; pages=%s; last=%s",
                        self.pending, current_id, self.parent, self.test_target,
                        [{"id": i["targetId"], "opener": i.get("openerId"),
                          "title": self.redact(i.get("title", ""))[:100],
                          "url": self.redact.url(i.get("url", ""))} for _, i in entries], last_failure)
                    last_log = self.clock()
                if self.pending:
                    # Same-tab redirects are possible too. Existing unrelated tabs are not candidates.
                    candidates = [(p, i) for p, i in entries if i["targetId"] not in self.before_targets
                                  or i["targetId"] == self.parent]
                    candidates.sort(key=lambda entry: entry[1]["targetId"] == self.parent)
                elif self.test_target and self.prefer_test:
                    candidates = [(p, i) for p, i in entries if i["targetId"] == self.test_target]
                    if not candidates:
                        # Closing the test returns to its known parent, never an arbitrary restored tab.
                        candidates = [(p, i) for p, i in entries if i["targetId"] == self.parent]
                        self.test_target = None
                else:
                    candidates = [(p, i) for p, i in entries if i["targetId"] == current_id]
                for page, info in candidates:
                    remaining = deadline - self.clock()
                    if remaining <= 0:
                        break
                    try:
                        async with asyncio.timeout(min(8, remaining)):
                            snapshot = await self.settle(page, self.settings, timeout=min(7, remaining),
                                                         previous_snapshot=previous_snapshot)
                    except Exception as exc:
                        last_failure = type(exc).__name__
                        continue
                    if self.pending:
                        if not self.matches_test(snapshot):
                            last_failure = "awaiting_matching_unit_test"
                            continue
                        self.test_target = snapshot["target_id"]
                        self.prefer_test = True
                    if snapshot["target_id"] != current_id:
                        async with asyncio.timeout(min(10, max(.01, deadline - self.clock()))):
                            await self.focus(browser, snapshot["target_id"])
                    if self.pending:
                        self.before_targets = None
                        self.log.info("[TABS] Unit Test ready; unit=%s; selected=%s; parent=%s",
                                      self.state.unit, self.test_target, self.parent)
                    return snapshot
            except Exception as exc:
                last_failure = type(exc).__name__
            await self.sleep(min(.5, max(0, deadline - self.clock())))
        raise TimeoutError(f"Browser transition did not settle within {timeout:g}s ({last_failure}); "
                           "keep the existing tabs open; do not relaunch the test or submit login again")

    async def return_to_lesson(self, browser):
        if self.pending or not self.parent:
            raise ValueError("No verified Unit Test parent is available")
        entries = await self.pages(browser)
        parent = next((p for p, i in entries if i["targetId"] == self.parent), None)
        if parent is None:
            raise ValueError("The original lesson tab has closed")
        snapshot = await self.settle(parent, self.settings)
        if not snapshot.get("authenticated") or not any(same_unit(self.state.unit, u) for u in snapshot.get("units", [])):
            raise ValueError("The parent no longer displays the locked unit")
        await self.focus(browser, self.parent)
        self.prefer_test = False
        return snapshot

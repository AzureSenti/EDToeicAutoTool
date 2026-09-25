"""Step pacing and reported usage diagnostics, without extra provider calls."""

import asyncio
import time
from collections import deque


class StepTraffic:
    def __init__(self, interval, logger):
        self.interval = interval
        self.logger = logger
        self.last_started = None
        self.usage_cursor = 0
        self.recent = deque()
        self.prompt_total = 0
        self.completion_total = 0

    async def before_step(self, agent):
        """Wait before observing the page, so no stale DOM index survives a wait.

        This spaces agent steps, not every SDK retry/compaction call. It is
        deliberately not described as a hard provider TPM limiter.
        """
        if self.last_started is not None:
            remaining = self.interval - (time.monotonic() - self.last_started)
            if remaining > 0:
                self.logger.info('[PACE] waiting %.1fs before the next step', remaining)
            while remaining > 0:
                if agent.state.stopped:
                    return
                await asyncio.sleep(min(remaining, 5))
                remaining = self.interval - (time.monotonic() - self.last_started)
        self.last_started = time.monotonic()

    def record(self, agent):
        """Use the pinned Browser Use token ledger; never estimate missing usage."""
        entries = agent.token_cost_service.usage_history
        now = time.monotonic()
        while self.recent and now - self.recent[0][0] >= 60:
            self.recent.popleft()
        for entry in entries[self.usage_cursor:]:
            usage = entry.usage
            prompt, completion = usage.prompt_tokens, usage.completion_tokens
            self.prompt_total += prompt
            self.completion_total += completion
            # Observation-time window: no provider-side quota accounting claim.
            self.recent.append((now, prompt, completion))
            self.logger.info('[TOKENS] model=%s input=%s output=%s cached_input=%s',
                             entry.model, prompt, completion, usage.prompt_cached_tokens or 0)
        new_calls = len(entries) - self.usage_cursor
        self.usage_cursor = len(entries)
        if new_calls:
            self.logger.info('[TOKENS] observed_last_60s input=%s output=%s; run_input=%s run_output=%s',
                             sum(item[1] for item in self.recent), sum(item[2] for item in self.recent),
                             self.prompt_total, self.completion_total)
        else:
            self.logger.info('[TOKENS] no new usage reported; failed calls or missing usage are not counted')

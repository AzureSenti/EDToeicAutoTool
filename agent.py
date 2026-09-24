"""Visible TOEIC browser harness. Run `uv run python agent.py --check-env` first."""

import argparse
import asyncio
import logging
import os
import sys
from contextlib import contextmanager
from datetime import datetime
from importlib.metadata import version

from authentication import Authenticator
from exercise_tools import build_tools
from run_state import RunState
from settings import ROOT, Redactor, SafeFormatter, Settings, configure_logging
from workflow import TOEIC_SYSTEM_RULES, TOEIC_TASK
from tab_flow import TabFlow


@contextmanager
def profile_lock():
    """An OS lock avoids simultaneous runs and releases automatically after a crash."""
    with (ROOT / ".toeic.lock").open("a+b") as handle:
        handle.seek(0)
        if not handle.read(1):
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Another TOEIC automation owns this profile. Stop that run first") from None
        try:
            yield
        finally:
            handle.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


async def run(settings, *, login_only=False, guess_unavailable_listening=False):
    # Set before browser-use is imported; login/session data should not be cloud-synced.
    os.environ["ANONYMIZED_TELEMETRY"] = "false"
    os.environ["BROWSER_USE_CLOUD_SYNC"] = "false"
    os.environ["BROWSER_USE_LOGGING_LEVEL"] = "warning"
    from browser_use import Agent, BrowserSession, ChatGoogle

    run_dir = ROOT / "logs" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    redact = Redactor((settings.username, settings.password, settings.api_key))
    logger = configure_logging(run_dir, redact)
    for item in [logging.getLogger()] + list(logging.root.manager.loggerDict.values()):
        if isinstance(item, logging.Logger):
            for handler in item.handlers:
                handler.setFormatter(SafeFormatter(redact))
    state = RunState(include_unit_test=settings.include_unit_test)
    auth = Authenticator(settings, logger, redact)
    auth.current_unit = lambda: state.unit
    tab_flow = TabFlow(settings, state, logger, redact)
    browser = BrowserSession(
        headless=False, user_data_dir=ROOT / "browser_profile", keep_alive=True,
        minimum_wait_page_load_time=1.0, wait_for_network_idle_page_load_time=1.0,
        wait_between_actions=0.5, cross_origin_iframes=True, highlight_elements=True,
        permissions=[], enable_default_extensions=False,
    )
    logger.info("Run diagnostics: %s", run_dir)
    try:
        async with asyncio.timeout(60):
            await browser.start()
        # Deny microphone even if the persistent profile previously granted permission.
        await browser.cdp_client.send.Browser.setPermission({
            "permission": {"name": "microphone"}, "setting": "denied",
        })
        async with asyncio.timeout(20):
            await auth.open_site(browser)
        login_result = await auth.perform_login(browser)
        logger.info("[LOGIN] result=%s: %s", login_result.code, login_result.message)
        if not login_result.ok:
            state.stop("blocked", login_result.message)
            return 2
        if login_only:
            state.stop("login_verified", "Stable authenticated tab selected; no exercise agent was started")
            return 0

        llm = ChatGoogle(model=settings.model, api_key=settings.api_key)
        fallback = ChatGoogle(model=settings.fallback_model, api_key=settings.api_key) if settings.fallback_model else None
        tools = build_tools(settings, auth, state, llm, logger, tab_flow)
        agent = Agent(
            task=TOEIC_TASK + ("\nInclude the Unit Test." if settings.include_unit_test else
                "\nThe Unit Test is excluded from this run; complete the non-speaking lessons only.") +
                ("\nThe user explicitly authorizes guessing Listening answers when neither audio input nor a transcript is accessible. "
                 "Choose an available option, verify selection, and continue. Report these as guesses, never as heard audio. "
                 "Solve Reading from its visible content normally." if guess_unavailable_listening else ""),
            llm=llm, fallback_llm=fallback, browser=browser, tools=tools,
            use_vision="auto", use_thinking=False, max_actions_per_step=1,
            include_tool_call_examples=True, enable_planning=True,
            planning_replan_on_stall=2, planning_exploration_limit=4,
            loop_detection_enabled=True, loop_detection_window=12,
            max_history_items=30, message_compaction=True, max_failures=6,
            llm_timeout=120, step_timeout=180, use_judge=False,
            directly_open_url=False, final_response_after_failure=False,
            file_system_path=str(run_dir / "agent_files"),
            save_conversation_path=str(run_dir / "conversation") if settings.debug_artifacts else None,
            generate_gif=str(run_dir / "run.gif") if settings.debug_artifacts else False,
            extend_system_message=TOEIC_SYSTEM_RULES,
        )

        async def before_step(current_agent):
            if state.status != "running":
                current_agent.stop()
                return
            try:
                snapshot = await tab_flow.observe(browser)
                if snapshot["login"] or snapshot["conflict"]:
                    result = await auth.perform_login(browser)
                    if not result.ok:
                        state.stop("blocked", result.message)
                        current_agent.stop()
                        return
                    snapshot = await tab_flow.observe(browser)
                    logger.info("[LOGIN] recovered learning tab; locked unit retained")
                state.observe(snapshot)
                if state.status != "running":
                    current_agent.stop()
            except TimeoutError as exc:
                logger.warning("[STATE] %s", exc)
                state.stop("blocked", str(exc))
                current_agent.stop()
            except Exception as exc:
                logger.warning("[STATE] observation failed (%s)", type(exc).__name__)
                state.stop("blocked", "Could not inspect the active browser state safely")
                current_agent.stop()
            finally:
                state.save(run_dir / "state.json", redact)

        async def after_step(current_agent):
            state.steps = current_agent.history.number_of_steps()
            state.save(run_dir / "state.json", redact)

        try:
            async with asyncio.timeout(settings.max_minutes * 60):
                history = await agent.run(max_steps=settings.max_steps, on_step_start=before_step, on_step_end=after_step)
            state.steps = history.number_of_steps()
            if history.final_result():
                (run_dir / "result.txt").write_text(redact(history.final_result()), encoding="utf-8")
            state.stop("blocked", "Agent ended or reached its step limit without verified unit completion")
        except TimeoutError:
            state.stop("blocked", "Run time limit reached without verified unit completion")
        return 0 if state.status == "completed" else 2
    except asyncio.CancelledError:
        state.stop("interrupted", "Run interrupted; inspect the saved browser state before restarting")
        raise
    except Exception as exc:
        # Provider/CDP exception strings may carry secrets.
        logger.error("Run failed (%s)", type(exc).__name__)
        state.stop("blocked", "Run failed: " + type(exc).__name__)
        return 2
    finally:
        state.save(run_dir / "state.json", redact)
        logger.info("Finished: status=%s steps=%s unit=%s reason=%s", state.status, state.steps, state.unit, state.reason)
        try:
            async with asyncio.timeout(10):
                await browser.stop()
        except Exception as exc:
            logger.warning("Browser cleanup incomplete (%s)", type(exc).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-env", action="store_true", help="Validate configuration without launching the browser or calling the LLM")
    parser.add_argument("--login-only", action="store_true", help="Verify deterministic login and focus; leave the browser open without answering exercises")
    parser.add_argument("--guess-unavailable-listening", action="store_true",
                        help="Explicitly authorize guesses only for Listening without accessible audio/transcript")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    try:
        settings = Settings.from_env()
        installed = version("browser-use")
        if installed != "0.13.10":
            raise ValueError("This project is validated against browser-use 0.13.10. Run uv sync --locked")
        if args.check_env:
            print(f"Configuration valid; Python {sys.version.split()[0]}; browser-use {installed}; model={settings.model}; fallback={'configured' if settings.fallback_model else 'disabled'}")
            return 0
        with profile_lock():
            return asyncio.run(run(settings, login_only=args.login_only,
                                   guess_unavailable_listening=args.guess_unavailable_listening))
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

"""Own a dedicated browser independently of the agent's asyncio lifetime.

Browser Use attaches over loopback CDP and owns only that connection. No close,
terminate or kill operation is used here, including launch/connection failures.
"""

import asyncio
import http.client
import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit


class BrowserLaunchProblem(RuntimeError):
    """Actionable local lifecycle message safe to show without SDK error text."""


def _probe(profile_dir):
    """Accept only the endpoint advertised by this dedicated Chrome profile."""
    try:
        lines = (profile_dir / 'DevToolsActivePort').read_text(encoding='utf-8').splitlines()
        port, path = int(lines[0]), lines[1].strip()
        if not 0 < port < 65536 or not re.fullmatch(r'/devtools/browser/[A-Za-z0-9-]+', path):
            return None
    except (OSError, ValueError, IndexError):
        return None
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
    try:
        connection.request('GET', '/json/version')
        response = connection.getresponse()
        if response.status != 200:
            return None
        payload = json.loads(response.read(65536))
        if not isinstance(payload, dict) or not isinstance(payload.get('webSocketDebuggerUrl'), str):
            return None
        address = urlsplit(payload.get('webSocketDebuggerUrl', ''))
        if (address.scheme == 'ws' and address.hostname in {'localhost', '127.0.0.1'}
                and address.port == port and address.path == path and not address.username
                and not address.password and not address.query and not address.fragment):
            return f'ws://127.0.0.1:{port}{path}'
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()
    return None


def _profile_in_use(profile_dir):
    """Do not launch a second controller/browser onto a locked profile."""
    import psutil

    expected = os.path.normcase(str(profile_dir.resolve()))
    for process in psutil.process_iter(['name', 'cmdline']):
        try:
            if not any(name in (process.info.get('name') or '').lower() for name in ('chrome', 'chromium', 'msedge')):
                continue
            args = process.info.get('cmdline') or []
            for index, arg in enumerate(args):
                value = None
                if arg.startswith('--user-data-dir='):
                    value = arg.split('=', 1)[1]
                elif arg == '--user-data-dir' and index + 1 < len(args):
                    value = args[index + 1]
                if value and os.path.normcase(str(Path(value.strip('"')).resolve())) == expected:
                    return True
        except (psutil.Error, OSError, ValueError):
            continue
    return False


async def ensure_detached_browser(profile, logger, *, timeout=40):
    """Reuse this profile's live browser or launch a detached visible process."""
    profile_dir = Path(profile.user_data_dir).resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    endpoint = await asyncio.to_thread(_probe, profile_dir)
    if endpoint:
        logger.info('[BROWSER] reusing the dedicated browser; existing tabs retained')
        return endpoint
    if await asyncio.to_thread(_profile_in_use, profile_dir):
        raise BrowserLaunchProblem('The dedicated browser profile is already open but its debugging endpoint is unavailable. '
                           'Finish manual work and close that browser window before restarting; it was left untouched.')

    # Read-only executable discovery from the pinned 0.13.10 installation.
    from browser_use.browser.watchdogs.local_browser_watchdog import LocalBrowserWatchdog

    executable = profile.executable_path or LocalBrowserWatchdog._find_installed_browser_path(channel=profile.channel)
    if not executable or not Path(executable).is_file():
        raise BrowserLaunchProblem('No installed Chrome/Chromium executable was found. Set TOEIC_BROWSER_EXECUTABLE to its full path.')
    args = [arg for arg in profile.get_args() if not arg.startswith('--remote-debugging-')]
    args += ['--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', 'about:blank']
    launch_options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, close_fds=True)
    if os.name == 'nt':
        launch_options['creationflags'] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        launch_options['start_new_session'] = True
    # A synchronous Popen with no pipes avoids asyncio subprocess transports
    # killing a still-running browser when the event loop is torn down.
    process = subprocess.Popen([str(executable), *args], **launch_options)
    logger.info('[BROWSER] launched detached browser pid=%s; agent exit will release its connection only', process.pid)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        endpoint = await asyncio.to_thread(_probe, profile_dir)
        if endpoint:
            return endpoint
        if process.poll() is not None:
            raise BrowserLaunchProblem('The browser launcher exited before its debugging endpoint became ready. '
                               'Any existing browser window was left open; check the dedicated profile before retrying.')
        await asyncio.sleep(0.25)
    raise BrowserLaunchProblem('The browser debugging endpoint did not become ready. '
                       'The launched browser was left open for manual inspection.')

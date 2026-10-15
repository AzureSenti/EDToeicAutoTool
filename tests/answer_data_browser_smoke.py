"""Real Chrome/CDP transport against intercepted fixture responses; no TOEIC account."""

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cdp_use import CDPClient
from answer_data import AnswerData


async def main():
    logging.disable(logging.CRITICAL)
    chrome = os.environ.get('TOEIC_TEST_CHROME', r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    log_root = ROOT / 'logs'
    log_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='answer-smoke-', dir=log_root) as profile:
        assert Path(profile).resolve().is_relative_to(log_root.resolve())
        process = subprocess.Popen([chrome, '--headless=new', '--disable-gpu', '--no-first-run',
                                    '--disable-background-networking', '--remote-debugging-port=0',
                                    '--user-data-dir=' + profile, 'about:blank'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        client = None
        reader = AnswerData(logging.getLogger('fixture'))
        handlers = set()
        try:
            port_file = Path(profile) / 'DevToolsActivePort'
            async with asyncio.timeout(20):
                while not port_file.exists():
                    await asyncio.sleep(.1)
            port, path = port_file.read_text().splitlines()[:2]
            endpoint = f'ws://127.0.0.1:{port}{path}'
            client = CDPClient(endpoint)
            await client.start()
            requests = []
            data = {'i': {'q': [{'txt': 'Where is the meeting?', 'al': [{'a': [
                {'txt': 'Office', 'c': 0}, {'txt': 'Restaurant', 'c': 1}, {'txt': 'Park', 'c': 0}]}]}]}}
            html = '<title>Fixture</title><input id="kept" type="radio" checked><button id="SeeAnswer" onclick="document.querySelector(\'input\').checked=false">Show Answer</button>'

            async def fulfill(event, session):
                is_api = '/api/' in event['request']['url']
                requests.append('api' if is_api else 'document')
                body = json.dumps(data) if is_api else html
                await client.send.Fetch.fulfillRequest({'requestId': event['requestId'], 'responseCode': 200,
                    'responseHeaders': [{'name': 'Content-Type', 'value': 'application/json' if is_api else 'text/html'}],
                    'body': base64.b64encode(body.encode()).decode()}, session_id=session)

            def paused(event, session_id=None):
                task = asyncio.create_task(fulfill(event, session_id))
                handlers.add(task)
                task.add_done_callback(handlers.discard)

            client.register.Fetch.requestPaused(paused)
            await reader.start(endpoint)
            assert not reader.closed
            for index in range(2):
                target = (await client.send.Target.createTarget({'url': 'about:blank'}))['targetId']
                session = (await client.send.Target.attachToTarget({'targetId': target, 'flatten': True}))['sessionId']
                await client.send.Fetch.enable({'patterns': [{'urlPattern': '*'}]}, session_id=session)
                async with asyncio.timeout(5):
                    while target not in reader.sessions.values() or reader.tasks:
                        await asyncio.sleep(.05)
                await client.send.Page.navigate({'url': 'https://fixture.engdis.com/lesson'}, session_id=session)
                async with asyncio.timeout(5):
                    while True:
                        result = await client.send.Runtime.evaluate({'expression': "!!document.getElementById('kept')", 'returnByValue': True}, session_id=session)
                        if result['result'].get('value'):
                            break
                        await asyncio.sleep(.05)
                await client.send.Runtime.evaluate({'expression': "fetch('/api/practiceManager/GetItem/123').then(r=>r.json())",
                                                     'awaitPromise': True, 'returnByValue': True}, session_id=session)
                async with asyncio.timeout(5):
                    while not reader.latest.get(target, {}).get('records'):
                        await asyncio.sleep(.05)
                assert len(reader.latest[target]['records']) == 1
                selected = await client.send.Runtime.evaluate({'expression': "document.getElementById('kept').checked", 'returnByValue': True}, session_id=session)
                assert selected['result']['value'] is True
                print(f'PASS tab {index + 1}: real response captured; existing selection retained')
            assert requests.count('api') == 2, requests  # No replay by the observer.
            assert len(reader.latest) == 2
            print('PASS independent tab caches; exactly two fixture API requests; no replay')
        finally:
            await reader.close()
            if client:
                try:
                    await client.send.Browser.close()
                except Exception:
                    pass
                await client.stop()
            for task in list(handlers):
                task.cancel()
            if handlers:
                await asyncio.gather(*handlers, return_exceptions=True)
            try:
                await asyncio.to_thread(process.wait, 5)
            except subprocess.TimeoutExpired:
                process.terminate()  # Only the isolated test process created above.
                await asyncio.to_thread(process.wait, 5)


if __name__ == '__main__':
    asyncio.run(main())

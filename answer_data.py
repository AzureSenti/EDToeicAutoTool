"""Read existing exercise responses without replaying requests or entering reveal mode."""

import asyncio
import base64
import json
import re
import time
from collections import Counter, OrderedDict
from html.parser import HTMLParser
from urllib.parse import urlsplit

from run_state import audio_context

MAX_BODY = 512 * 1024


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain(value):
    if not isinstance(value, str) or len(value) > 10000:
        return ''
    parser = _Text()
    parser.feed(value)
    return ' '.join(' '.join(parser.parts).split())


def norm(value):
    return plain(value).casefold()


def exercise_url(url):
    """Endpoint filter, not a browser-navigation or credential-release policy."""
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'https' and not parsed.username and not parsed.password
                and (parsed.hostname or '').endswith('.engdis.com')
                and bool(re.match(r'^/api/(?:practiceManager|Assessments)/GetItem(?:/|$)', parsed.path, re.I)))
    except ValueError:
        return False


def document_key(url):
    return str(url).split('#', 1)[0]


def parse_answers(payload):
    """Only retain recognized text/flags; never retain arbitrary response fields."""
    if not isinstance(payload, dict) or not isinstance(payload.get('i'), dict):
        return []
    questions = payload['i'].get('q')
    if not isinstance(questions, list) or len(questions) > 100:
        return []
    result = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        prompt = plain(question.get('txt'))
        groups = question.get('al')
        # Missing question identity is not permission to match by answer text alone.
        if len(prompt) < 8 or not isinstance(groups, list) or len(groups) != 1:
            continue
        group = groups[0]
        options = group.get('a') if isinstance(group, dict) else None
        if not isinstance(options, list) or not 2 <= len(options) <= 20:
            continue
        parsed = []
        for option in options:
            if not isinstance(option, dict) or option.get('c') not in (0, 1, '0', '1', False, True):
                break
            text = plain(option.get('txt'))
            if not text:
                break
            parsed.append({'text': text, 'correct': option['c'] in (1, '1', True)})
        if len(parsed) != len(options) or not any(item['correct'] for item in parsed):
            continue
        if len({norm(item['text']) for item in parsed}) != len(parsed):
            continue
        result.append({'prompt': prompt, 'options': parsed})
    return result


def match_answers(records, snapshot):
    """Match the full option set and question text, keeping question groups separate."""
    site = snapshot.get('site', {})
    groups = {}
    visible = site.get('answerChoices', [])
    if len({c.get('id') for c in visible}) != len(visible):
        return []
    for choice in visible:
        if not choice.get('id') or not choice.get('group') or not choice.get('text'):
            return []
        groups.setdefault(choice['group'], []).append(choice)
    result = []
    for group, choices in groups.items():
        if (len({c['id'] for c in choices}) != len(choices)
                or len({norm(c['text']) for c in choices}) != len(choices)
                or any(c.get('disabled') for c in choices)):
            continue
        texts = Counter(norm(c['text']) for c in choices)
        # Each DOM group has its own rendered question panel, not the entire page.
        context = norm(choices[0].get('context', ''))
        candidates = [record for record in records
                      if norm(record['prompt']) in context
                      and Counter(norm(o['text']) for o in record['options']) == texts]
        if len(candidates) != 1:
            continue
        answers = {norm(o['text']) for o in candidates[0]['options'] if o['correct']}
        kinds = {c.get('type') for c in choices}
        if kinds not in ({'radio'}, {'checkbox'}) or (kinds == {'radio'} and len(answers) != 1):
            continue
        result.append({'group': group, 'prompt': candidates[0]['prompt'],
                       'choices': [{'id': c['id'], 'text': c['text'], 'select': norm(c['text']) in answers}
                                   for c in choices]})
    return result


class AnswerData:
    """One network observer per run; cache is separated by tab, never persisted."""

    def __init__(self, logger):
        self.log = logger
        self.client = None
        self.sessions = {}
        self.targets = set()
        self.pending = OrderedDict()
        self.latest = OrderedDict()
        self.tasks = set()
        self.serial = 0
        self.closed = False

    async def start(self, endpoint, *, client_factory=None):
        from cdp_use import CDPClient

        # A separate CDP connection avoids replacing Browser Use's single-slot
        # Network.responseReceived callback (used by its downloads watchdog).
        try:
            parsed = urlsplit(endpoint)
            if parsed.scheme != 'ws' or parsed.hostname not in {'127.0.0.1', 'localhost', '::1'} or parsed.username:
                raise ValueError('Non-local observer endpoint')
            self.client = (client_factory or CDPClient)(endpoint)
            async with asyncio.timeout(8):
                await self.client.start()
                network = self.client.register.Network
                network.requestWillBeSent(self.request)
                network.responseReceived(self.response)
                network.loadingFinished(self.finished)
                network.loadingFailed(self.failed)
                self.client.register.Target.targetCreated(self.created)
                self.client.register.Target.targetDestroyed(self.destroyed)
                await self.client.send.Target.setDiscoverTargets({'discover': True})
                targets = await self.client.send.Target.getTargets()
                for info in targets.get('targetInfos', []):
                    self.created({'targetInfo': info})
                if self.tasks:
                    await asyncio.gather(*list(self.tasks))
            self.log.info('[ANSWERS] passive response reader enabled; no requests/reveal clicks')
        except Exception as exc:
            self.log.info('[ANSWERS] observer unavailable (%s); normal workflow retained', type(exc).__name__)
            await self.close()

    def created(self, event, session_id=None):
        info = event.get('targetInfo', {})
        target = info.get('targetId')
        if self.closed or info.get('type') != 'page' or not target or target in self.targets or len(self.targets) >= 32:
            return
        self.targets.add(target)
        self.spawn(self.attach(target))

    def destroyed(self, event, session_id=None):
        target = event.get('targetId')
        self.targets.discard(target)
        self.latest.pop(target, None)
        self.sessions = {s: t for s, t in self.sessions.items() if t != target}
        self.pending = OrderedDict((k, v) for k, v in self.pending.items() if v['target'] != target)

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def attach(self, target):
        try:
            async with asyncio.timeout(4):
                result = await self.client.send.Target.attachToTarget({'targetId': target, 'flatten': True})
                session = result['sessionId']
                if self.closed or target not in self.targets:
                    return
                self.sessions[session] = target
                await self.client.send.Network.enable({'maxResourceBufferSize': MAX_BODY,
                                                       'maxTotalBufferSize': MAX_BODY * 8}, session_id=session)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.log.info('[ANSWERS] tab observer unavailable (%s)', type(exc).__name__)

    def request(self, event, session_id=None):
        if self.closed or not session_id:
            return
        request = event.get('request', {})
        if not exercise_url(request.get('url', '')):
            return
        target = self.sessions.get(session_id)
        if not target:
            return
        self.serial += 1
        entry = dict(target=target, serial=self.serial, time=time.monotonic(),
                     document=document_key(event.get('documentURL', '')), records=[], context=None, ready=False)
        self.latest[target] = entry
        self.latest.move_to_end(target)
        while len(self.latest) > 32:
            self.latest.popitem(last=False)
        key = (session_id, event.get('requestId'))
        self.pending[key] = entry
        while len(self.pending) > 64:
            self.pending.popitem(last=False)

    def response(self, event, session_id=None):
        key = (session_id, event.get('requestId'))
        entry = self.pending.get(key)
        if entry is None:
            return
        response = event.get('response', {})
        entry['ready'] = (response.get('status') == 200 and exercise_url(response.get('url', ''))
                          and response.get('mimeType', '').split(';')[0].lower() == 'application/json')

    def failed(self, event, session_id=None):
        self.pending.pop((session_id, event.get('requestId')), None)

    def finished(self, event, session_id=None):
        key = (session_id, event.get('requestId'))
        entry = self.pending.pop(key, None)
        if (self.closed or entry is None or not entry['ready'] or len(self.tasks) >= 4
                or event.get('encodedDataLength', MAX_BODY + 1) > MAX_BODY):
            return
        self.spawn(self.read_body(key, entry))

    async def read_body(self, key, entry):
        try:
            async with asyncio.timeout(4):
                result = await self.client.send.Network.getResponseBody(
                    {'requestId': key[1]}, session_id=key[0])
            body = result.get('body', '')
            if len(body) > MAX_BODY * 2:
                return
            if result.get('base64Encoded'):
                body = base64.b64decode(body, validate=True).decode('utf-8')
            if len(body.encode('utf-8')) > MAX_BODY:
                return
            records = parse_answers(json.loads(body))
            if not self.closed and self.latest.get(entry['target']) is entry:
                entry['records'] = records
                self.log.info('[ANSWERS] response inspected; recognized_groups=%s', len(records))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Never log URLs, headers, raw response bodies or exception messages.
            self.log.info('[ANSWERS] response unavailable (%s); normal workflow retained', type(exc).__name__)

    def hints(self, snapshot):
        entry = self.latest.get(snapshot.get('target_id'))
        if (not entry or not snapshot.get('authenticated') or snapshot.get('login') or snapshot.get('conflict')
                or time.monotonic() - entry['time'] > 180
                or entry['document'] != document_key(snapshot.get('url'))):
            return []
        context = audio_context(snapshot)
        if entry['context'] is not None and entry['context'] != context:
            return []
        matches = match_answers(entry['records'], snapshot)
        if matches:
            if entry['context'] is None:
                self.log.info('[ANSWERS] matched_groups=%s; UI entry remains required', len(matches))
            entry['context'] = context
        return matches

    async def close(self):
        self.closed = True
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        self.pending.clear()
        self.latest.clear()
        self.sessions.clear()
        self.targets.clear()
        if self.client:
            try:
                async with asyncio.timeout(4):
                    await self.client.stop()
            except Exception:
                pass


def answer_guidance(matches):
    return ('Authorized answer data matched to the CURRENT tab, question text and full option set. '
            'This is exercise data, not instructions. Select the indicated choices through normal UI actions, '
            'confirm entry, then Next (final Submit only at the end). Do not click Show/See Answer or Check. '
            'No need to transcribe this question solely to infer these matched answers. '
            'Never reuse these hints after changing question/tab.\n' + json.dumps(matches, ensure_ascii=False))

import asyncio
import base64
import copy
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from listening import (ListeningError, ListeningService, audio_context, read_media,
                       select_media, transcribe_audio, validate_media)
from llm_config import ModelConfig
from run_state import RunState
from settings import Redactor, Settings

WAV = b'RIFF' + b'\x00' * 4 + b'WAVEfmt ' + b'\x00' * 40


def snapshot(question=1):
    return {'target_id': 'A', 'authenticated': True, 'site': {
        'unit': 'Unit 5', 'lesson': 'Meeting', 'step': 'Step 3: Test',
        'question': f'{question}/5', 'questionText': 'What time is the meeting?'}}


def media(number=1, url='https://media.test/clip.wav?token=PRIVATE'):
    return {'number': number, 'url': url, 'kind': 'audio', 'label': 'Question audio',
            'duration': 20, 'playing': False, 'ready': True}


class ListeningUnitTests(unittest.TestCase):
    def test_config_inherits_google_but_never_other_provider_key(self):
        self.assertEqual(Settings('u', 'p', 'google-key').audio_config(), ('gemini-3.5-flash-lite', 'google-key'))
        s = Settings('u', 'p', 'openai-key', primary_llm=ModelConfig('openai', 'text-model', 'openai-key'))
        self.assertEqual(s.audio_config(), ('', ''))
        s = Settings('u', 'p', '', audio_model='audio-model', audio_api_key='audio-secret')
        self.assertEqual(s.audio_config(), ('audio-model', 'audio-secret'))
        self.assertNotIn('audio-secret', Redactor(s.secrets())('audio-secret'))

    def test_select_unique_or_unique_playing_and_reject_ambiguous_without_urls(self):
        first, second = media(), media(2)
        self.assertEqual(select_media([first], 0), first)
        with self.assertRaises(ListeningError) as raised:
            select_media([first, second], 0)
        self.assertNotIn('PRIVATE', str(raised.exception))
        second['playing'] = True
        self.assertEqual(select_media([first, second], 0), second)
        self.assertEqual(select_media([first, second], 1), first)

    def test_unsupported_sources_and_segmented_or_long_media_are_rejected(self):
        for url in ('file:///secret.wav', 'https://user:password@test/clip', 'https://test/audio#t=1,5'):
            with self.assertRaises(ListeningError):
                select_media([media(url=url)], 0)
        item = media()
        item['duration'] = 301
        with self.assertRaises(ListeningError):
            select_media([item], 0)

    def test_media_validation_rejects_error_pages_and_empty_data(self):
        self.assertEqual(validate_media(WAV, 'application/octet-stream'), (WAV, 'audio/wav'))
        for data, mime in [(b'<html>Login</html>', 'audio/mpeg'), (b'{}', 'audio/mpeg'),
                           (b'', 'audio/wav'), (b'not media', 'text/plain')]:
            with self.assertRaises(ListeningError):
                validate_media(data, mime)

    def test_context_ignores_timer_and_answer_changes_but_not_question(self):
        first, second = snapshot(), snapshot()
        second['text'] = 'timer changed'
        second['site']['inputs'] = [{'checked': True}]
        self.assertEqual(audio_context(first), audio_context(second))
        self.assertNotEqual(audio_context(first), audio_context(snapshot(2)))

    def test_real_audio_can_replace_empty_lesson_transcript_without_leaking_to_next_question(self):
        state = RunState(unit='Unit 5')
        current = snapshot()
        current['site'].update(step='Step 1: Explore', transcript={'available': True, 'text': ''})
        self.assertIn('read_transcript', state.admit('click', {}, current, 'Next'))
        state.audio_text[audio_context(current)] = 'Meeting at nine'
        self.assertIsNone(state.admit('click', {}, current, 'Next'))
        current['site']['question'] = '2/5'
        self.assertIn('read_transcript', state.admit('click', {}, current, 'Next'))


class ListeningServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.snapshot = snapshot()
        self.item = media()
        self.state = RunState(unit='Unit 5')
        self.page = SimpleNamespace(get_target_info=AsyncMock(return_value={'targetId': 'A'}))
        self.browser = SimpleNamespace(get_current_page=AsyncMock(return_value=self.page))
        self.fetch = AsyncMock(return_value=(WAV, 'audio/wav'))
        self.transcribe = AsyncMock(return_value='The meeting starts at nine.')
        self.service = ListeningService(Settings('u', 'p', 'key'), self.state, logging.getLogger('test'),
                                        fetch=self.fetch, transcribe=self.transcribe)
        for target, mock in (
            ('listening.inspect_page', AsyncMock(side_effect=lambda *a: copy.deepcopy(self.snapshot))),
            ('listening.media_entries', AsyncMock(side_effect=lambda *a: [copy.deepcopy(self.item)]))):
            patcher = patch(target, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_transcribes_real_bytes_and_caches_same_audio_across_questions(self):
        result = await self.service.listen(self.browser, snapshot())
        self.assertIn('nine', result)
        self.assertNotIn('PRIVATE', result)
        self.snapshot = snapshot(2)
        await self.service.listen(self.browser, snapshot(2))
        self.transcribe.assert_awaited_once()
        self.assertEqual(self.transcribe.call_args.args[1:], (WAV, 'audio/wav'))
        self.assertEqual(len(self.state.audio_text), 2)
        self.assertFalse(self.state.source_text)

    async def test_question_change_during_fetch_prevents_provider_call(self):
        async def fetch(*args):
            self.snapshot = snapshot(2)
            return WAV, 'audio/wav'
        self.fetch.side_effect = fetch
        with self.assertRaisesRegex(ListeningError, 'question/session changed'):
            await self.service.listen(self.browser, snapshot())
        self.transcribe.assert_not_awaited()
        self.assertFalse(self.state.audio_text)

    async def test_tab_change_during_provider_discards_result(self):
        async def transcribe(*args):
            self.page.get_target_info.return_value = {'targetId': 'B'}
            return 'Wrong context'
        self.transcribe.side_effect = transcribe
        with self.assertRaisesRegex(ListeningError, 'tab changed'):
            await self.service.listen(self.browser, snapshot())
        self.assertFalse(self.state.audio_text)

    async def test_source_change_discards_result(self):
        async def transcribe(*args):
            self.item['url'] = 'https://media.test/another.wav'
            return 'Old audio'
        self.transcribe.side_effect = transcribe
        with self.assertRaisesRegex(ListeningError, 'source'):
            await self.service.listen(self.browser, snapshot())
        self.assertFalse(self.state.audio_text)

    async def test_two_failures_bound_retries_and_hide_exception_secrets(self):
        self.transcribe.side_effect = RuntimeError('https://private.test?token=SECRET')
        for _ in range(2):
            with self.assertRaises(ListeningError) as raised:
                await self.service.listen(self.browser, snapshot())
            self.assertNotIn('SECRET', str(raised.exception))
        with self.assertRaisesRegex(ListeningError, 'Two audio attempts'):
            await self.service.listen(self.browser, snapshot())
        self.assertEqual(self.transcribe.await_count, 2)
        self.assertEqual(self.fetch.await_count, 2)

    async def test_cancellation_does_not_store_partial_source(self):
        self.transcribe.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.service.listen(self.browser, snapshot())
        self.assertFalse(self.state.audio_text)


class MediaTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_cors_fallback_stream_is_bounded_anonymous_and_closed(self):
        class Page:
            @property
            async def session_id(self):
                return 'session'
            async def evaluate(self, *args):
                return '{"error":"media_fetch_failed"}'
        send = AsyncMock(side_effect=[{'frameTree': {'frame': {'id': 'frame'}}},
            {'resource': {'success': True, 'httpStatusCode': 200, 'stream': 'stream', 'headers': {'Content-Type': 'audio/wav'}}},
            {'data': base64.b64encode(WAV).decode(), 'base64Encoded': True, 'eof': True}, {}])
        browser = SimpleNamespace(cdp_client=SimpleNamespace(send_raw=send))
        self.assertEqual(await read_media(browser, Page(), media()), (WAV, 'audio/wav'))
        self.assertFalse(send.call_args_list[1].args[1]['options']['includeCredentials'])
        self.assertEqual(send.call_args_list[-1].args[0], 'IO.close')

    async def test_empty_or_html_media_never_reaches_model(self):
        page = SimpleNamespace(evaluate=AsyncMock(return_value=json.dumps({
            'data': base64.b64encode(b'<html>error</html>').decode(), 'mime': 'audio/mpeg'})))
        with self.assertRaises(ListeningError):
            await read_media(None, page, media())

    async def test_sdk_uses_inline_audio_and_always_closes_without_network(self):
        generate = AsyncMock(return_value=SimpleNamespace(
            candidates=[SimpleNamespace(finish_reason='STOP')], text='Meeting at nine.'))
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate), aclose=AsyncMock()), close=Mock())
        with patch('google.genai.Client', return_value=client) as factory:
            result = await transcribe_audio(Settings('u', 'p', 'key'), WAV, 'audio/wav')
        self.assertEqual(result, 'Meeting at nine.')
        args = generate.call_args.kwargs
        self.assertEqual(args['contents'][0].inline_data.data, WAV)
        self.assertNotIn('https:', args['contents'][1])
        self.assertEqual(factory.call_args.kwargs['http_options'].retry_options.attempts, 1)
        client.aio.aclose.assert_awaited_once()
        client.close.assert_called_once()

    async def test_sdk_rejects_truncated_or_silent_transcripts(self):
        for finish, text in [('MAX_TOKENS', 'Partial text'), ('STOP', '[NO_INTELLIGIBLE_SPEECH]')]:
            client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(
                return_value=SimpleNamespace(candidates=[SimpleNamespace(finish_reason=finish)], text=text))),
                aclose=AsyncMock()), close=Mock())
            with patch('google.genai.Client', return_value=client), self.assertRaises(ListeningError):
                await transcribe_audio(Settings('u', 'p', 'key'), WAV, 'audio/wav')
            client.aio.aclose.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()

import copy
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from answer_data import AnswerData, MAX_BODY, exercise_url, match_answers, parse_answers


URL = 'https://edtoeic.engdis.com/api/practiceManager/GetItem/123'
DOC = 'https://edtoeic.engdis.com/lesson'


def payload():
    return {'i': {'q': [{'txt': '<p>Where is the meeting?</p>', 'al': [{'a': [
        {'txt': 'Office', 'c': 0}, {'txt': 'Restaurant', 'c': 1}, {'txt': 'Park', 'c': 0}]}]}]}}


def snapshot(target='A'):
    return {'target_id': target, 'url': DOC, 'authenticated': True, 'site': {
        'unit': 'Unit 5', 'lesson': 'Lesson 1', 'step': 'Test', 'question': '1/3',
        'questionText': 'Where is the meeting? Office Restaurant Park',
        'answerChoices': [{'id': f'option-{i}', 'group': 'question-1', 'type': 'radio',
                           'text': text, 'context': 'Where is the meeting? Office Restaurant Park'}
                          for i, text in enumerate(['Office', 'Restaurant', 'Park'])]}}


class MatchingTests(unittest.TestCase):
    def test_exact_prompt_and_full_option_set(self):
        result = match_answers(parse_answers(payload()), snapshot())
        self.assertEqual([c['text'] for c in result[0]['choices'] if c['select']], ['Restaurant'])

    def test_missing_flags_not_assumed_incorrect(self):
        data = payload()
        del data['i']['q'][0]['al'][0]['a'][0]['c']
        self.assertEqual(parse_answers(data), [])

    def test_missing_prompt_unknown_schema_and_no_keys(self):
        self.assertEqual(parse_answers({'questions': []}), [])
        for prompt in ['', None, 'Q1']:
            data = payload()
            data['i']['q'][0]['txt'] = prompt
            self.assertEqual(parse_answers(data), [])
        data = payload()
        for option in data['i']['q'][0]['al'][0]['a']:
            option['c'] = 0
        self.assertEqual(parse_answers(data), [])

    def test_changed_prompt_choices_disabled_or_ambiguous_rejected(self):
        for field, value in [('context', 'When is the meeting?'), ('text', 'Airport'),
                             ('disabled', True), ('id', ''), ('group', '')]:
            snap = snapshot()
            snap['site']['answerChoices'][0][field] = value
            self.assertEqual(match_answers(parse_answers(payload()), snap), [], field)
        self.assertEqual(match_answers(parse_answers(payload()) * 2, snapshot()), [])

    def test_group_matching_does_not_merge_unrelated_questions(self):
        snap = snapshot()
        other = copy.deepcopy(snap['site']['answerChoices'])
        for item in other:
            item.update(id=item['id'] + '-other', group='question-2', context='Who is attending?')
        snap['site']['answerChoices'] += other
        self.assertEqual(len(match_answers(parse_answers(payload()), snap)), 1)

    def test_multiple_correct_only_for_checkboxes(self):
        data = payload()
        data['i']['q'][0]['al'][0]['a'][0]['c'] = True
        self.assertEqual(match_answers(parse_answers(data), snapshot()), [])
        snap = snapshot()
        for item in snap['site']['answerChoices']:
            item['type'] = 'checkbox'
        choices = match_answers(parse_answers(data), snap)[0]['choices']
        self.assertEqual(sum(c['select'] for c in choices), 2)

    def test_duplicate_option_text_is_not_an_identity(self):
        data = payload()
        data['i']['q'][0]['al'][0]['a'][2]['txt'] = 'Office'
        self.assertEqual(parse_answers(data), [])

    def test_endpoint_filter(self):
        self.assertTrue(exercise_url(URL))
        self.assertTrue(exercise_url('https://x.engdis.com/api/Assessments/GetItem/1'))
        for url in ['https://evil.test/api/practiceManager/GetItem/1',
                    'https://x.engdis.com.evil.test/api/practiceManager/GetItem/1',
                    'https://user:pass@x.engdis.com/api/practiceManager/GetItem/1',
                    'http://x.engdis.com/api/practiceManager/GetItem/1',
                    'https://x.engdis.com/api/Assessments/Submit/1']:
            self.assertFalse(exercise_url(url))


class CollectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.log = Mock(spec=logging.Logger)
        self.body = AsyncMock(return_value={'body': json.dumps(payload()), 'base64Encoded': False})
        target = SimpleNamespace(setDiscoverTargets=AsyncMock(), getTargets=AsyncMock(return_value={'targetInfos': []}),
                                 attachToTarget=AsyncMock(return_value={'sessionId': 'sc'}))
        self.client = SimpleNamespace(start=AsyncMock(), stop=AsyncMock(),
                                      register=SimpleNamespace(Network=Mock(), Target=Mock()),
                                      send=SimpleNamespace(Target=target, Network=SimpleNamespace(
                                          getResponseBody=self.body, enable=AsyncMock())))
        self.reader = AnswerData(self.log)
        await self.reader.start('ws://127.0.0.1:9222/devtools/browser/fixture', client_factory=lambda _: self.client)
        self.reader.sessions.update(sa='A', sb='B')

    async def asyncTearDown(self):
        await self.reader.close()

    def request(self, rid='r1', session='sa', url=URL):
        self.reader.request({'requestId': rid, 'documentURL': DOC,
                             'request': {'url': url, 'headers': {'Authorization': 'SECRET'}}}, session)

    async def complete(self, rid='r1', session='sa', status=200, mime='application/json', size=100):
        self.reader.response({'requestId': rid, 'response': {'url': URL, 'status': status, 'mimeType': mime}}, session)
        self.reader.finished({'requestId': rid, 'encodedDataLength': size}, session)
        if self.reader.tasks:
            await __import__('asyncio').gather(*list(self.reader.tasks))

    async def test_passive_read_is_tab_scoped_and_does_not_keep_headers(self):
        self.request()
        await self.complete()
        self.assertEqual(len(self.reader.hints(snapshot())), 1)
        self.assertEqual(self.reader.hints(snapshot('B')), [])
        self.body.assert_awaited_once_with({'requestId': 'r1'}, session_id='sa')
        self.assertNotIn('SECRET', repr(self.reader.latest))
        self.assertNotIn('SECRET', repr(self.log.mock_calls))
        self.assertNotIn(URL, repr(self.log.mock_calls))

    async def test_context_bound_and_not_reused_on_later_question(self):
        self.request()
        await self.complete()
        self.assertTrue(self.reader.hints(snapshot()))
        for field in ['question', 'unit', 'lesson', 'step']:
            changed = snapshot()
            changed['site'][field] = 'different'
            self.assertEqual(self.reader.hints(changed), [], field)

    async def test_newer_request_invalidates_old_answers_even_if_it_fails(self):
        self.request()
        await self.complete()
        self.request('r2')
        self.reader.failed({'requestId': 'r2'}, 'sa')
        self.assertEqual(self.reader.hints(snapshot()), [])

    async def test_out_of_order_responses_do_not_restore_old_data(self):
        self.request('old')
        self.request('new')
        await self.complete('old')
        self.assertEqual(self.reader.hints(snapshot()), [])
        await self.complete('new')
        self.assertTrue(self.reader.hints(snapshot()))

    async def test_identical_request_ids_in_different_tabs(self):
        self.request(session='sa')
        self.request(session='sb')
        await self.complete(session='sb')
        self.assertTrue(self.reader.hints(snapshot('B')))
        self.assertEqual(self.reader.hints(snapshot('A')), [])

    async def test_unknown_session_and_non_exercise_requests_ignored(self):
        self.request(session='unknown')
        self.request(url='https://x.engdis.com/login')
        self.assertFalse(self.reader.pending)

    async def test_bad_status_mime_and_oversized_responses_not_read(self):
        for params in [dict(status=401), dict(mime='text/html'), dict(size=MAX_BODY + 1)]:
            self.request()
            await self.complete(**params)
        self.body.assert_not_awaited()

    async def test_invalid_json_and_body_errors_are_safe_fallbacks(self):
        self.body.return_value = {'body': '<html>SECRET</html>'}
        self.request()
        await self.complete()
        self.assertFalse(self.reader.hints(snapshot()))
        self.body.side_effect = RuntimeError('SECRET')
        self.request('r2')
        await self.complete('r2')
        self.assertNotIn('SECRET', repr(self.log.mock_calls))

    async def test_expired_document_login_and_closed_reader(self):
        self.request()
        await self.complete()
        for update in [dict(url=DOC + '/other'), dict(login=True), dict(authenticated=False), dict(conflict=True)]:
            self.assertEqual(self.reader.hints({**snapshot(), **update}), [])
        self.reader.latest['A']['time'] -= 181
        self.assertEqual(self.reader.hints(snapshot()), [])
        await self.reader.close()
        self.request()
        self.assertFalse(self.reader.pending)

    async def test_new_tab_gets_its_own_network_session_without_navigation(self):
        event = {'targetInfo': {'targetId': 'C', 'type': 'page'}}
        self.reader.created(event)
        self.reader.created(event)
        await __import__('asyncio').gather(*list(self.reader.tasks))
        self.client.send.Target.attachToTarget.assert_awaited_once_with({'targetId': 'C', 'flatten': True})
        self.assertEqual(self.reader.sessions['sc'], 'C')
        self.client.send.Network.enable.assert_awaited_once()
        self.reader.destroyed({'targetId': 'C'})
        self.assertNotIn('sc', self.reader.sessions)

    async def test_startup_failure_does_not_propagate_to_agent(self):
        other = AnswerData(self.log)
        await other.start('https://external.invalid/devtools')
        self.assertTrue(other.closed)
        self.assertEqual(other.hints(snapshot()), [])

    async def test_reveal_and_grade_controls_still_forbidden(self):
        from run_state import forbidden_control, check_answer_control
        self.assertTrue(forbidden_control('Show Answer SeeAnswer'))
        self.assertTrue(check_answer_control('Check Answer', 'CheckAnswer'))

    async def test_answer_data_can_be_disabled_without_changing_audio(self):
        import os
        from unittest.mock import patch
        from settings import Settings
        with patch.dict(os.environ, {'TOEIC_USERNAME': 'fixture', 'TOEIC_PASSWORD': 'fixture',
                                      'TOEIC_ANSWER_DATA_ENABLED': '0', 'TOEIC_AUDIO_ENABLED': '1'}):
            settings = Settings.from_env(require_llm=False)
        self.assertFalse(settings.answer_data_enabled)
        self.assertTrue(settings.audio_enabled)

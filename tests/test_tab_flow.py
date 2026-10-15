import asyncio
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from exercise_tools import build_tools, control_description
from run_state import RunState, source_key
from settings import Redactor, Settings
from tab_flow import TabFlow
from ui_state import content_key, settled_snapshot


def screen(target, *, test=False, unit='Unit 4', text='Welcome to the Unit Test'):
    return dict(target_id=target, url='https://fixture.test/page', ready_state='complete',
                text=text, authenticated=True, login=False, conflict=False, error=False,
                units=[unit], site={'unitTestPage': {'unit': unit, 'text': text} if test else None})


class Page:
    def __init__(self, target, state):
        self.target, self.state = target, state

    async def get_target_info(self):
        return {'targetId': self.target, 'title': 'Test', 'url': 'https://fixture.test/page?UId=private'}


class Browser:
    def __init__(self, page):
        self.pages, self.current = [page], page

    async def get_pages(self):
        return self.pages[:]

    async def get_current_page(self):
        return self.current


class TabFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now, self.calls, self.focused = 0, 0, []
        self.settings = Settings('fixture-user', 'fixture-password', 'fixture-key', transition_timeout=30)
        self.parent = Page('A', screen('A'))
        self.browser = Browser(self.parent)
        self.state = RunState(unit='Unit 4: Dining Out')
        self.flow = TabFlow(self.settings, self.state, logging.getLogger('test'), Redactor(()),
                            settle=self.settle, focus=self.focus, clock=lambda: self.now, sleep=self.sleep)

    async def settle(self, page, settings, **kwargs):
        self.calls += 1
        self.now += 1
        if isinstance(page.state, Exception):
            raise page.state
        return page.state

    async def focus(self, browser, target):
        self.focused.append(target)
        browser.current = next(p for p in browser.pages if p.target == target)

    async def sleep(self, seconds):
        self.now += seconds
        await asyncio.sleep(0)

    async def test_background_popup_waits_past_eight_seconds_and_selects_matching_unit(self):
        await self.flow.begin_test(self.browser, self.parent.state)
        popup = Page('B', TimeoutError())
        self.browser.pages.append(popup)
        original = self.flow.settle
        async def loading(page, settings, **kwargs):
            if page is popup and self.now > 10:
                popup.state = screen('B', test=True)
            return await original(page, settings, **kwargs)
        self.flow.settle = loading
        result = await self.flow.observe(self.browser)
        self.assertEqual(result['target_id'], 'B')
        self.assertEqual(self.focused, ['B'])
        self.assertGreater(self.now, 8)
        self.assertFalse(self.flow.pending)
        self.assertEqual(self.state.status, 'running')

    async def test_wrong_unit_and_existing_restored_test_are_not_adopted(self):
        self.browser.pages.append(Page('old', screen('old', test=True)))
        await self.flow.begin_test(self.browser, self.parent.state)
        self.browser.pages.append(Page('wrong', screen('wrong', test=True, unit='Unit 5')))
        with self.assertRaises(TimeoutError):
            await self.flow.observe(self.browser, timeout=8)
        self.assertEqual(self.focused, [])
        self.assertTrue(self.flow.pending)

    async def test_same_tab_test_redirect(self):
        await self.flow.begin_test(self.browser, self.parent.state)
        self.parent.state = screen('A', test=True)
        self.assertEqual((await self.flow.observe(self.browser))['target_id'], 'A')
        self.assertFalse(self.flow.pending)

    async def test_uncertain_launch_recovers_without_new_click_or_login(self):
        await self.flow.begin_test(self.browser, self.parent.state)
        with self.assertRaises(TimeoutError):
            await self.flow.observe(self.browser, timeout=2)
        self.browser.pages.append(Page('B', screen('B', test=True)))
        self.assertEqual((await self.flow.observe(self.browser))['target_id'], 'B')

    async def test_closed_test_returns_to_known_parent(self):
        self.flow.parent, self.flow.test_target = 'A', 'B'
        self.assertEqual((await self.flow.observe(self.browser))['target_id'], 'A')
        self.assertIsNone(self.flow.test_target)

    async def test_return_keeps_test_identity_to_prevent_duplicate_launch(self):
        self.flow.parent, self.flow.test_target = 'A', 'B'
        popup = Page('B', screen('B', test=True))
        self.browser.pages.append(popup)
        self.browser.current = popup
        await self.flow.return_to_lesson(self.browser)
        self.assertEqual(self.flow.test_target, 'B')
        self.assertEqual((await self.flow.observe(self.browser))['target_id'], 'A')

    async def test_excluded_test_cannot_be_armed(self):
        self.state.include_unit_test = False
        with self.assertRaises(ValueError):
            await self.flow.begin_test(self.browser, self.parent.state)
        self.assertFalse(self.flow.pending)

    async def test_hung_dom_probe_is_actually_bounded(self):
        async def hung(*args):
            await asyncio.Event().wait()
        with patch('ui_state.inspect_page', hung):
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(settled_snapshot(self.parent, self.settings, timeout=.03), timeout=.5)

    def test_clock_changes_do_not_make_test_unstable(self):
        a = screen('B', test=True, text='Question 1\nTime 09:58\nWhich food?')
        b = screen('B', test=True, text='Question 1\nTime 09:57\nWhich food?')
        self.assertEqual(content_key(a), content_key(b))
        b['site']['unitTestPage']['text'] += '\nNew question'
        self.assertNotEqual(content_key(a), content_key(b))

    def test_test_start_is_identified_by_row_context(self):
        parent = SimpleNamespace(attributes={'class': 'learning__dropDownList_unitTest'}, parent_node=None,
                                 get_all_children_text=lambda **kwargs: 'Unit Test Start')
        button = SimpleNamespace(attributes={}, parent_node=parent, children_nodes=[],
                                 get_all_children_text=lambda **kwargs: 'Start')
        self.assertIn('Unit Test', control_description(button)[0])

    def test_see_text_metadata_is_distinct_from_forbidden_answer(self):
        button = SimpleNamespace(attributes={'id': 'seeAll'}, parent_node=None, children_nodes=[],
                                 get_all_children_text=lambda **kwargs: '')
        self.assertEqual(control_description(button)[0], 'See Text (lesson transcript)')

    def test_lesson_requires_source_before_next_and_remembers_same_lesson(self):
        snap = screen('A')
        snap['site'].update(unit='Unit 5', lesson='Meeting', step='Step 2: Practice',
                            transcript={'available': True, 'open': False})
        self.state = RunState(unit='Unit 4')
        self.assertIn('read_transcript', self.state.admit('click', {}, snap, 'Next'))
        self.state.source_text[source_key(snap)] = 'Visible transcript'
        self.assertIsNone(self.state.admit('click', {}, snap, 'Next'))
        snap['site']['lesson'] = 'Another lesson'
        self.assertIn('read_transcript', self.state.admit('click', {}, snap, 'Next'))

    def test_unanswered_popup_cannot_exit_or_skip_and_next_needs_no_check(self):
        snap = screen('B', test=True)
        snap['site']['unitTestPage'].update(question='7', questionEnd=7, questionTotal=30,
                                          answers=[{'id': 'q7', 'selected': [{'checked': False}]}])
        for action, label in [('switch', ''), ('return_to_lesson', ''), ('click', 'X'), ('click', 'Next')]:
            self.assertIsNotNone(self.state.admit(action, {}, snap, label))
        snap['site']['unitTestPage']['answers'][0]['selected'][0]['checked'] = True
        self.assertIsNone(self.state.admit('click', {}, snap, 'Next'))

    def test_lesson_test_blocks_exit_but_result_releases_it(self):
        snap = screen('A')
        snap['site'].update(learning=True, step='Step 3: Test', question='1 / 5',
                            inputs=[{'id': 'question-1_answer-1', 'type': 'radio', 'checked': True}])
        self.assertIsNotNone(self.state.admit('click', {}, snap, 'Lesson 1: Meeting'))
        self.assertIsNotNone(self.state.admit('click', {}, snap, 'Check Answer'))
        self.assertIsNone(self.state.admit('click', {}, snap, 'Close'))  # An unrelated blocking dialog can still close.
        self.assertIsNone(self.state.admit('click', {}, snap, 'Next'))
        snap['site']['testScore'] = '100%'
        self.assertIsNone(self.state.admit('click', {}, snap, 'Lesson 1: Meeting'))


class TranscriptToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        class FakeTools:
            def __init__(self, **kwargs):
                self.actions = {}
            def action(self, **kwargs):
                def register(function):
                    self.actions[function.__name__] = function
                    return function
                return register
        self.state = RunState(unit='Unit 5')
        self.page = SimpleNamespace()
        self.browser = SimpleNamespace(get_current_page=AsyncMock(return_value=self.page))
        self.control = SimpleNamespace(click=AsyncMock())
        self.snap = screen('A', unit='Unit 5')
        self.snap['site'].update(unit='Unit 5', lesson='Meeting', step='Step 2: Practice',
                                 transcript={'available': True, 'open': False, 'text': ''})
        self.opened = {**self.snap, 'site': {**self.snap['site'],
            'transcript': {'available': True, 'open': True, 'text': 'Tony installs the software next week.'}}}
        module = SimpleNamespace(Tools=FakeTools, BrowserSession=object, ActionResult=SimpleNamespace)
        with patch.dict('sys.modules', {'browser_use': module}):
            self.tools = build_tools(Settings('u', 'p', 'k'), None, self.state, None, logging.getLogger('test'), None)

    async def test_opens_once_and_retains_visible_source(self):
        with patch('exercise_tools.settled_snapshot', AsyncMock(side_effect=[self.snap, self.opened])), \
                patch('exercise_tools.visible_elements', AsyncMock(return_value=[self.control])) as controls:
            result = await self.tools.actions['read_transcript']('Read source', self.browser)
        controls.assert_awaited_once_with(self.page, '#seeAll')
        self.control.click.assert_awaited_once()
        self.assertIn('Tony', result.extracted_content)
        self.assertEqual(self.state.source_text[source_key(self.snap)], self.opened['site']['transcript']['text'])

    async def test_already_open_transcript_is_not_toggled_closed(self):
        with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=self.opened)):
            result = await self.tools.actions['read_transcript']('Read source', self.browser)
        self.control.click.assert_not_awaited()
        self.assertIn('Tony', result.extracted_content)

    async def test_test_does_not_search_for_transcript_or_click(self):
        self.snap['site']['step'] = 'Step 3: Test'
        with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=self.snap)):
            result = await self.tools.actions['read_transcript']('Uncertain answer', self.browser)
        self.assertIn('Next/Submit', result.error)
        self.control.click.assert_not_awaited()
        self.assertFalse(self.state.source_text)

    async def test_empty_text_after_click_is_not_recorded_as_read(self):
        with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=self.snap)), \
                patch('exercise_tools.visible_elements', AsyncMock(return_value=[self.control])):
            result = await self.tools.actions['read_transcript']('Read source', self.browser)
        self.assertIn('no rendered text', result.error)
        self.assertFalse(self.state.source_text)

    async def test_listening_tool_allowed_in_test_and_returns_transcription_without_click(self):
        self.snap['site']['step'] = 'Step 3: Test'
        with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=self.snap)), \
                patch('exercise_tools.ListeningService.listen', AsyncMock(return_value='Meeting at nine.')) as listen:
            result = await self.tools.actions['listen_to_audio']('No transcript in Test', self.browser)
        listen.assert_awaited_once()
        self.assertIn('Meeting at nine', result.extracted_content)
        self.assertIn('Select an answer separately', result.extracted_content)
        self.control.click.assert_not_awaited()

    async def test_listening_tool_does_not_read_login_page_or_unlocked_unit(self):
        for locked, authenticated in [(False, True), (True, False)]:
            self.state.unit = 'Unit 5' if locked else None
            self.snap['authenticated'] = authenticated
            with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=self.snap)), \
                    patch('exercise_tools.ListeningService.listen', AsyncMock()) as listen:
                result = await self.tools.actions['listen_to_audio']('Listen', self.browser)
            self.assertIn('Lock the authenticated', result.error)
            listen.assert_not_awaited()

    async def test_speaking_still_excluded_from_listening_tool(self):
        self.snap['site']['lessons'] = [{'current': True, 'skill': 'Speaking'}]
        with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=self.snap)), \
                patch('exercise_tools.ListeningService.listen', AsyncMock()) as listen:
            result = await self.tools.actions['listen_to_audio']('Listen', self.browser)
        self.assertIn('Speaking is still excluded', result.error)
        listen.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()

import copy
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from exercise_tools import build_tools
from quiz_navigation import advance_decision
from run_state import RunState
from settings import Settings
from ui_state import observation


def question(current=1, total=5, selected='orders'):
    return dict(target_id='A', url='https://fixture.test/lesson', authenticated=True,
                text='Delivery time for postal orders', units=['Unit 5'], site={
        'unit': 'Unit 5', 'lesson': 'Lesson 4', 'step': 'Step 3: Test', 'learning': True,
        'question': f'{current}/{total}' if total else '', 'questionText': 'Delivery time for postal ...',
        'dropdowns': [{'id': 'blank1', 'selected': selected}],
        'testNavigation': {'current': current, 'end': current, 'total': total, 'pager': [],
            'controls': [{'id': 'learning__nextItem', 'kind': 'next', 'label': 'Next', 'tag': 'a'},
                         {'id': 'learning__tasksNav_s', 'kind': 'submit', 'label': 'Submit', 'tag': 'a'}]}})


class NavigationTests(unittest.TestCase):
    def test_next_despite_early_submit_button(self):
        self.assertEqual(advance_decision(question()), ('next', None))

    def test_submit_only_on_final_answered_question(self):
        self.assertEqual(advance_decision(question(5)), ('submit', None))
        snapshot = question(5, selected='')
        self.assertIn('dropdown', advance_decision(snapshot)[1])

    def test_empty_answer_is_actionable_before_missing_counter(self):
        snapshot = question(total=None, selected='')
        self.assertIn('dropdown', advance_decision(snapshot)[1])
        snapshot['site']['dropdowns'][0]['selected'] = 'orders'
        self.assertIn('counter', advance_decision(snapshot)[1])
        self.assertIsNone(advance_decision(snapshot)[0])

    def test_missing_or_invalid_counter_never_guesses_submit(self):
        for current, total in [(1, None), (0, 5), (6, 5)]:
            self.assertIsNone(advance_decision(question(current, total))[0])

    def test_final_picker_marks_missing_answer(self):
        snapshot = question(5)
        snapshot['site']['testNavigation']['pager'] = [{'number': 2, 'unanswered': True}]
        self.assertIn('unanswered items: 2', advance_decision(snapshot)[1])

    def test_grouped_popup_requires_every_answer(self):
        snapshot = question()
        snapshot['site']['testNavigation'].update(current=7, end=9, total=30)
        snapshot['site']['unitTestPage'] = {'question': '7', 'questionReady': True,
            'answers': [{'id': f'q{n}', 'selected': [{'checked': n != 9}]} for n in range(7, 10)]}
        self.assertIn('every visible', advance_decision(snapshot)[1])
        snapshot['site']['unitTestPage']['answers'][-1]['selected'][0]['checked'] = True
        self.assertEqual(advance_decision(snapshot), ('next', None))

    def test_observation_and_resume_plan_explain_unanswered_dropdown(self):
        result = json.loads(observation(question(selected='')))
        self.assertFalse(result['testAdvance']['ready'])
        self.assertIn('dropdown', result['testAdvance']['blocker'])
        self.assertIn('dropdown', result['resumeGuidance']['instruction'])

    def test_rejections_ignore_clock_inspection_and_dropdown_open_state(self):
        state = RunState(unit='Unit 5')
        snapshot = question(total=None)
        for n in range(3):
            snapshot['text'] = f'Clock 00:0{n}'
            snapshot['site']['dropdowns'][0]['open'] = bool(n % 2)
            state.observe(snapshot)
            self.assertEqual(state.reject_test_advance(snapshot, 'Missing counter'), n + 1)
        self.assertEqual(state.status, 'blocked')

    def test_answer_or_question_progress_resets_budget(self):
        state = RunState(unit='Unit 5')
        snapshot = question(selected='')
        state.reject_test_advance(snapshot, 'Missing answer')
        state.reject_test_advance(snapshot, 'Missing answer')
        snapshot['site']['dropdowns'][0]['selected'] = 'orders'
        self.assertEqual(state.reject_test_advance(snapshot, 'Other issue'), 1)
        self.assertEqual(state.reject_test_advance(question(2), 'Other issue'), 1)
        self.assertEqual(state.status, 'running')


class NavigationToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        class FakeTools:
            def __init__(self, **kwargs):
                self.actions = {}

            def action(self, **kwargs):
                def register(fn):
                    self.actions[fn.__name__] = fn
                    return fn
                return register

            async def act(self, action, browser_session, **kwargs):
                name, params = next(iter(action.model_dump().items()))
                return await self.actions[name](**params, browser_session=browser_session)

        class Result(SimpleNamespace):
            is_done = False
            error = None
            extracted_content = None
            long_term_memory = None

        self.state = RunState(unit='Unit 5')
        self.snapshot = question()
        self.browser = SimpleNamespace(get_current_page=AsyncMock(return_value=object()))
        self.flow = SimpleNamespace(pending=False, observe=AsyncMock(side_effect=lambda *a, **kw: copy.deepcopy(self.snapshot)))
        module = SimpleNamespace(Tools=FakeTools, BrowserSession=object, ActionResult=Result)
        with patch.dict('sys.modules', {'browser_use': module}):
            self.tools = build_tools(Settings('u', 'p', 'k'), None, self.state, None,
                                     logging.getLogger('test'), self.flow)
        for name in ('inspect_page', 'settled_snapshot'):
            patcher = patch('exercise_tools.' + name, AsyncMock(side_effect=lambda *a, **kw: copy.deepcopy(self.snapshot)))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('exercise_tools.click_observed_control', AsyncMock())
        self.click = patcher.start()
        self.addCleanup(patcher.stop)

    async def act(self, name, **params):
        action = SimpleNamespace(model_dump=lambda **kw: {name: params})
        return await self.tools.act(action, self.browser)

    async def test_actual_guard_path_returns_full_blocker_and_bounds_alternation(self):
        self.snapshot = question(total=None)
        first = await self.act('advance_test', reason='Go next')
        self.assertIn('counter', first.error)
        self.assertIn('testAdvance', first.extracted_content)
        for n in range(2):
            await self.act('inspect_toeic', reason=f'Check again {n}')
            result = await self.act('advance_test', reason=f'Different reason {n}')
        self.assertTrue(result.is_done)
        self.assertFalse(result.success)
        self.assertEqual(self.state.test_advance_rejections, 3)
        self.click.assert_not_awaited()

    async def test_answer_then_next_uses_only_one_navigation_click(self):
        self.snapshot = question(selected='')
        result = await self.act('advance_test', reason='Read question')
        self.assertIn('dropdown', result.error)
        self.click.assert_not_awaited()
        self.snapshot['site']['dropdowns'][0]['selected'] = 'orders'
        self.flow.observe.side_effect = None
        self.flow.observe.return_value = question(2)
        result = await self.act('advance_test', reason='Answer entered')
        self.assertIn('Used Next', result.extracted_content)
        self.click.assert_awaited_once()
        self.assertEqual(self.click.call_args.args[-1]['kind'], 'next')

    async def test_missing_navigation_control_uses_same_bounded_recovery(self):
        self.snapshot['site']['testNavigation']['controls'] = []
        for _ in range(3):
            result = await self.act('advance_test', reason='Go next')
        self.assertTrue(result.is_done)
        self.click.assert_not_awaited()

    async def test_unit_lock_still_required(self):
        self.state.unit = None
        result = await self.act('advance_test', reason='Go next')
        self.assertIn('Lock', result.error)
        self.click.assert_not_awaited()

    async def test_final_question_selects_submit(self):
        self.snapshot = question(5)
        self.flow.observe.side_effect = None
        result_page = question(5)
        result_page['site']['testScore'] = '100%'
        self.flow.observe.return_value = result_page
        result = await self.act('advance_test', reason='Final response entered')
        self.assertIn('Used Submit', result.extracted_content)
        self.click.assert_awaited_once()
        self.assertEqual(self.click.call_args.args[-1]['kind'], 'submit')


if __name__ == '__main__':
    unittest.main()

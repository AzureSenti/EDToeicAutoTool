import copy
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from exercise_tools import build_tools
from quiz_navigation import advance_decision, select_navigation_control
from run_state import RunState
from settings import Settings
from ui_state import observation, resume_guidance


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
    def test_drag_test_uses_test_guidance_not_practice_completion(self):
        snapshot = question()
        snapshot['site']['dragActivity'] = {'active': True}
        guidance = resume_guidance(snapshot)
        self.assertEqual(guidance['mode'], 'test')
        self.assertNotIn('confirm Completed', guidance['instruction'])

    def test_control_selection_prefers_main_and_ignores_covered(self):
        snapshot = question(5)
        controls = snapshot['site']['testNavigation']['controls']
        controls.extend([
            dict(kind='submit', label='Submit', region='main', reachable=False),
            dict(kind='submit', label='Submit', region='main', reachable=True, id='final'),
        ])
        self.assertEqual(select_navigation_control(snapshot, 'submit')[0]['id'], 'final')
        controls.append(dict(kind='submit', label='Submit', region='main', reachable=True))
        self.assertIsNone(select_navigation_control(snapshot, 'submit')[0])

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
        self.browser.get_element_by_index = AsyncMock(return_value=object())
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
        self.direct_click = AsyncMock(return_value=Result())
        self.tools.actions['click'] = self.direct_click
        for name, value in [('control_description', ('Submit', 'button Submit', 'button')),
                            ('navigation_identity', '')]:
            patcher = patch('exercise_tools.' + name, return_value=value)
            patcher.start()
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

    async def test_missing_auto_control_allows_direct_click_recovery(self):
        self.snapshot = question(5)
        self.snapshot['site']['testNavigation']['controls'] = []
        for _ in range(3):
            result = await self.act('advance_test', reason='Go next')
        self.assertFalse(result.is_done)
        self.assertIn('directly', result.error)
        self.assertEqual(self.state.test_advance_rejections, 0)
        result = await self.act('click', index=6268)
        self.assertIsNone(result.error)
        self.direct_click.assert_awaited_once()
        self.click.assert_not_awaited()

    async def test_direct_submit_ignores_duplicate_auto_candidates(self):
        self.snapshot = question(5)
        controls = self.snapshot['site']['testNavigation']['controls']
        controls.append(copy.deepcopy(controls[-1]))
        result = await self.act('click', index=6268)
        self.assertIsNone(result.error)
        self.direct_click.assert_awaited_once()
        self.click.assert_not_awaited()

    async def test_direct_submit_still_requires_answers_and_counter(self):
        for snapshot in [question(5, selected=''), question(total=None)]:
            self.snapshot = snapshot
            result = await self.act('click', index=6268)
            self.assertIsNotNone(result.error)
        self.direct_click.assert_not_awaited()
        self.click.assert_not_awaited()

    async def test_early_direct_submit_chooses_next(self):
        result = await self.act('click', index=6268)
        self.assertIn('Used Next', result.extracted_content)
        self.direct_click.assert_not_awaited()
        self.click.assert_awaited_once()
        self.assertEqual(self.click.call_args.args[-1]['kind'], 'next')

    async def test_changed_question_discards_old_button_index(self):
        self.snapshot = question(5)
        with patch('exercise_tools.settled_snapshot', AsyncMock(return_value=question(4))):
            result = await self.act('click', index=6268)
        self.assertIn('changed before', result.error)
        self.direct_click.assert_not_awaited()

    async def test_direct_submit_does_not_bypass_unanswered_picker(self):
        self.snapshot = question(5)
        self.snapshot['site']['testNavigation']['pager'] = [{'number': 2, 'unanswered': True}]
        result = await self.act('click', index=6268)
        self.assertIn('unanswered items: 2', result.error)
        self.direct_click.assert_not_awaited()

    async def test_unit_lock_still_required(self):
        self.state.unit = None
        result = await self.act('advance_test', reason='Go next')
        self.assertIn('Lock', result.error)
        self.click.assert_not_awaited()

    async def test_direct_submit_requires_unit_lock(self):
        self.snapshot = question(5)
        self.state.unit = None
        result = await self.act('click', index=6268)
        self.assertIn('Lock', result.error)
        self.direct_click.assert_not_awaited()

    async def test_legacy_drag_uses_dom_id_and_confirms_rendered_placement(self):
        await self.legacy_drag_case(placed=True)

    async def test_legacy_no_op_drag_remains_unanswered(self):
        await self.legacy_drag_case(placed=False)

    async def legacy_drag_case(self, placed):
        self.snapshot = question(3)
        site = self.snapshot['site']
        site['dropdowns'] = []
        site['dropZones'] = [{'id': 'dropzone:1', 'domId': '', 'selector': '#target', 'items': [], 'text': ''}]
        site['bankTiles'] = [{'id': '', 'key': '#bank', 'selector': '#bank', 'text': 'would go'}]
        site['dragActivity'] = {'active': True, 'frame': False, 'totalTargets': 1, 'filledTargets': 0}
        source = SimpleNamespace(evaluate=AsyncMock(return_value='would go'))
        target = SimpleNamespace(evaluate=AsyncMock(side_effect=lambda script: '' if script == '() => this.id' else 'False'))

        async def drag(*args):
            if placed:
                site['dropZones'][0].update(items=[{'text': 'would go'}], text='would go')
                site['bankTiles'] = []
                site['dragActivity']['filledTargets'] = 1

        with patch('exercise_tools.visible_elements', AsyncMock(side_effect=lambda page, selector: [source if selector == '#bank' else target])), \
             patch('exercise_tools.physical_drag', AsyncMock(side_effect=drag)) as physical:
            result = await self.act('drag_and_drop', source_description='would go', target_description='dropzone:1')
        physical.assert_awaited_once()
        if placed:
            self.assertIsNone(result.error)
            self.assertIn('No Check/Completed indicator is required in Test', result.extracted_content)
            self.assertEqual(advance_decision(self.snapshot), ('next', None))
        else:
            self.assertIn('no matching answer tile', result.error)
            self.assertIn('drop zone', advance_decision(self.snapshot)[1])

    async def test_direct_submit_cancels_incomplete_warning_immediately(self):
        self.snapshot = question(5)
        warning = copy.deepcopy(self.snapshot)
        warning['site']['incompleteSubmission'] = {
            'text': 'You have not answered all questions',
            'cancel': {'id': 'btnCancel', 'label': 'Cancel', 'tag': 'button'}}
        self.flow.observe.side_effect = [warning, copy.deepcopy(self.snapshot)]
        result = await self.act('click', index=6268)
        self.assertIn('Cancelled premature submission', result.extracted_content)
        self.direct_click.assert_awaited_once()
        self.click.assert_awaited_once()
        self.assertEqual(self.click.call_args.args[-1]['id'], 'btnCancel')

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

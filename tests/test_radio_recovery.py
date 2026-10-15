import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from exercise_tools import selected_radio_id
from quiz_navigation import radio_progress
from run_state import RunState, check_answer_control
from ui_state import observation
import test_quiz_navigation as navigation_tests


def practice():
    snapshot = navigation_tests.question()
    snapshot['site'].update(step='Step 2: Practice', question='5/5', dropdowns=[], testNavigation=None,
                            inputs=[{'id': f'question-{group}_answer-{answer}',
                                     'name': f'question-{group}_answer-{answer}', 'type': 'radio',
                                     'checked': group == 1 and answer == 2}
                                    for group in range(1, 5) for answer in range(1, 4)])
    return snapshot


class RadioStateTests(unittest.TestCase):
    def test_check_controls_blocked_but_system_check_and_answer_words_are_not(self):
        state = RunState(unit='Unit 5')
        for label, metadata in [('CHECK', ''), ('Check Answer', ''), ('', 'CheckAnswer'),
                                ('', 'btnCheckAnswer'), ('', 'check_answer')]:
            self.assertTrue(check_answer_control(label, metadata))
            self.assertIn('disabled by the user', state.admit('click', {}, practice(), label, '', metadata))
        self.assertFalse(check_answer_control('System Check'))
        self.assertFalse(check_answer_control('Check the delivery date'))
        self.assertIsNone(state.admit('click', {}, practice(), 'Check', 'radio'))

    def test_filled_practice_drag_can_advance_without_grading_but_empty_cannot(self):
        snap = practice()
        snap['site'].update(dragActivity={'active': True, 'taskProgress': 'incomplete'},
                            dropZones=[{'id': 'target', 'items': [{'text': 'delivery'}]}])
        state = RunState(unit='Unit 5')
        state.observe(snap)
        self.assertIsNone(state.admit('click', {}, snap, 'Next'))
        self.assertEqual(state.status, 'running')  # Entry is not a fabricated completion.
        snap['site']['dropZones'][0]['items'] = []
        self.assertIn('Empty targets', state.admit('click', {}, snap, 'Next'))

    def test_site_option_names_do_not_split_one_question_into_three_groups(self):
        progress = radio_progress(practice())
        self.assertEqual(len(progress['groups']), 4)
        self.assertEqual(progress['groups'][0]['selected'], ['question-1_answer-2'])
        self.assertEqual(progress['unansweredGroups'], ['question-2', 'question-3', 'question-4'])

    def test_full_selection_advises_next_without_grading(self):
        snap = practice()
        for item in snap['site']['inputs']:
            item['checked'] = item['id'].endswith('answer-2')
        self.assertIn('Next directly, without Check Answer', radio_progress(snap)['instruction'])
        snap['site']['step'] = 'Step 3: Test'
        self.assertIn('Next/Submit', radio_progress(snap)['instruction'])

    def test_unknown_groups_do_not_claim_all_answers_entered(self):
        snap = practice()
        snap['site']['inputs'] = [{'id': '', 'name': '', 'type': 'radio', 'checked': True}]
        self.assertEqual(radio_progress(snap)['unknownControls'], 1)
        self.assertNotIn('All visible', radio_progress(snap)['instruction'])

    def test_live_checked_property_wins_over_html_attribute(self):
        snap = practice()
        node = SimpleNamespace(tag_name='input', attributes={
            'id': 'question-1_answer-2', 'type': 'radio', 'checked': ''})
        self.assertEqual(selected_radio_id(node, snap), 'question-1_answer-2')
        snap['site']['inputs'][1]['checked'] = False
        self.assertIsNone(selected_radio_id(node, snap))

    def test_checkbox_and_ambiguous_ids_are_never_suppressed(self):
        snap = practice()
        node = SimpleNamespace(tag_name='input', attributes={'id': 'question-1_answer-2', 'type': 'checkbox'})
        self.assertIsNone(selected_radio_id(node, snap))
        node.attributes['type'] = 'radio'
        snap['site']['inputs'].append(copy.deepcopy(snap['site']['inputs'][1]))
        self.assertIsNone(selected_radio_id(node, snap))

    def test_observations_expose_remaining_groups(self):
        result = json.loads(observation(practice()))
        self.assertEqual(result['radioProgress']['unansweredGroups'], ['question-2', 'question-3', 'question-4'])

    def test_recovery_budget_resets_on_answer_progress_but_not_inspection_or_clock(self):
        snap = practice()
        state = RunState(unit='Unit 5')
        for n in range(3):
            snap['text'] = f'Timer {n}'
            state.observe(snap)
            self.assertEqual(state.recover_selected_radio(snap, 'question-1_answer-2'), n + 1)
        snap['site']['inputs'][4]['checked'] = True
        self.assertEqual(state.recover_selected_radio(snap, 'question-1_answer-2'), 1)
        self.assertEqual(state.status, 'running')


class RadioToolTests(unittest.IsolatedAsyncioTestCase):
    setUp = navigation_tests.NavigationToolTests.setUp
    act = navigation_tests.NavigationToolTests.act

    def radio_node(self, identifier='question-1_answer-2', kind='radio'):
        node = SimpleNamespace(tag_name='input', attributes={'id': identifier, 'type': kind})
        self.browser.get_element_by_index.return_value = node
        return patch('exercise_tools.control_description', return_value=('', identifier, kind))

    async def test_check_label_or_icon_metadata_never_dispatches_click(self):
        self.snapshot = practice()
        for label, metadata, kind in [('Check Answer', '', 'button'), ('', 'CheckAnswer icon', '')]:
            with patch('exercise_tools.control_description', return_value=(label, metadata, kind)):
                result = await self.act('click', index=99)
            self.assertIn('disabled by the user', result.error)
        self.direct_click.assert_not_awaited()

    async def test_logged_repeated_click_recovers_instead_of_stopping_at_third_attempt(self):
        self.snapshot = practice()
        with self.radio_node():
            for n in range(3):
                result = await self.act('click', index=9568 + n)
                self.assertFalse(result.is_done)
                self.assertIn('already selected', result.extracted_content)
                self.assertIn('question-2', result.extracted_content)
        self.assertEqual(self.state.status, 'running')
        self.direct_click.assert_not_awaited()
        self.assertEqual(self.state._repeats, 0)

    async def test_six_recovery_requests_still_stop_even_with_inspection_between_them(self):
        self.snapshot = practice()
        with self.radio_node():
            for n in range(6):
                await self.act('inspect_toeic', reason=f'Look {n}')
                result = await self.act('click', index=9568 + n)
        self.assertTrue(result.is_done)
        self.assertFalse(result.success)
        self.assertIn('already-selected radio', self.state.reason)
        self.assertEqual(self.state.last_stall['control_id'], 'question-1_answer-2')
        self.direct_click.assert_not_awaited()

    async def test_different_answer_still_gets_clicked_once(self):
        self.snapshot = practice()
        with self.radio_node('question-1_answer-3'):
            result = await self.act('click', index=9569)
        self.assertFalse(result.is_done)
        self.direct_click.assert_awaited_once()
        self.assertEqual(self.state.radio_recovery_attempts, 0)

    async def test_changed_question_discards_stale_repeat_without_counting_it(self):
        self.snapshot = practice()
        newer = copy.deepcopy(self.snapshot)
        newer['site']['question'] = '1/5'
        with self.radio_node(), patch('exercise_tools.settled_snapshot', AsyncMock(return_value=newer)):
            result = await self.act('click', index=9568)
        self.assertIn('old click was discarded', result.extracted_content)
        self.assertEqual(self.state.radio_recovery_attempts, 0)
        self.direct_click.assert_not_awaited()

    async def test_label_for_checked_radio_uses_live_selection(self):
        self.snapshot = practice()
        self.browser.get_element_by_index.return_value = SimpleNamespace(
            tag_name='label', attributes={'for': 'question-1_answer-2'})
        with patch('exercise_tools.control_description', return_value=('Answer B', '', '')):
            result = await self.act('click', index=9568)
        self.assertIn('already selected', result.extracted_content)
        self.direct_click.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()

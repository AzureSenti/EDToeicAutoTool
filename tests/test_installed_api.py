"""Check the pinned source API without importing browser-use or launching its services."""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from llm_config import agent_model_options

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / ".venv" / "Lib" / "site-packages" / "browser_use"


@unittest.skipUnless(PACKAGE.is_dir(), "Installed source check requires the project's Windows .venv")
class InstalledAPI(unittest.TestCase):
    def test_agent_keywords_exist_in_installed_signature(self):
        installed = ast.parse((PACKAGE / "agent" / "service.py").read_text(encoding="utf-8"))
        cls = next(node for node in installed.body if isinstance(node, ast.ClassDef) and node.name == "Agent")
        init = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
        parameters = {arg.arg for arg in init.args.args + init.args.kwonlyargs}
        code = ast.parse((ROOT / "agent.py").read_text(encoding="utf-8"))
        call = next(node for node in ast.walk(code) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Agent")
        keywords = {keyword.arg for keyword in call.keywords if keyword.arg is not None}
        expansions = [keyword.value for keyword in call.keywords if keyword.arg is None]
        self.assertTrue(all(isinstance(value, ast.Name) and value.id == 'model_options' for value in expansions))
        config = SimpleNamespace(timeout=120, use_vision='auto')
        for fallback in (None, config):
            self.assertFalse((keywords | agent_model_options(config, fallback).keys()) - parameters)

    def test_actor_and_browser_methods_exist(self):
        expected = {
            "actor/page.py": {"get_target_info", "evaluate", "get_url", "goto", "must_get_element_by_prompt", "session_id"},
            "actor/element.py": {"drag_to", "evaluate", "get_bounding_box"},
            "browser/session.py": {"start", "stop", "get_current_page", "get_pages", "new_page", "get_element_by_index", "get_target_id_from_tab_id"},
        }
        for path, names in expected.items():
            tree = ast.parse((PACKAGE / path).read_text(encoding="utf-8"))
            found = {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            self.assertFalse(names - found, path)

    def test_custom_actions_have_visible_required_parameters(self):
        tree = ast.parse((ROOT / "exercise_tools.py").read_text(encoding="utf-8"))
        wanted = {"login_to_toeic": "reason", "lock_current_unit": "unit_title", "drag_and_drop": "source_description",
                  "inspect_toeic": "reason", "return_to_lesson": "reason", "read_transcript": "reason", "listen_to_audio": "reason"}
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted:
                self.assertIn(wanted[node.name], [arg.arg for arg in node.args.args])
                self.assertEqual(len(node.decorator_list), 1)

    def test_passive_reader_network_methods_and_separate_client(self):
        source = (ROOT / 'answer_data.py').read_text(encoding='utf-8')
        self.assertNotIn('browser.cdp_client', source)
        self.assertIn('client_factory or CDPClient', source)
        network = PACKAGE.parent / 'cdp_use/cdp/network'
        source = '\n'.join(path.read_text(encoding='utf-8') for path in network.glob('*.py'))
        self.assertIn('getResponseBody', source)


if __name__ == "__main__":
    unittest.main()

import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from browser_lifecycle import BrowserLaunchProblem, _probe, ensure_detached_browser


class EndpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.profile = Path(temporary.name)
        (self.profile / 'DevToolsActivePort').write_text('9222\n/devtools/browser/fixture-123\n')

    def test_matching_loopback_endpoint_only(self):
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200
        with patch('browser_lifecycle.http.client.HTTPConnection', return_value=connection):
            for endpoint in (
                'ws://127.0.0.1:9222/devtools/browser/fixture-123',
                'ws://localhost:9222/devtools/browser/fixture-123',
            ):
                response.read.return_value = json.dumps({'webSocketDebuggerUrl': endpoint}).encode()
                self.assertEqual(_probe(self.profile), 'ws://127.0.0.1:9222/devtools/browser/fixture-123')
            for endpoint in (
                'ws://example.com:9222/devtools/browser/fixture-123',
                'ws://127.0.0.1:9223/devtools/browser/fixture-123',
                'ws://127.0.0.1:9222/devtools/browser/other',
                'ws://user:secret@127.0.0.1:9222/devtools/browser/fixture-123',
                'ws://127.0.0.1:9222/devtools/browser/fixture-123?token=x',
            ):
                response.read.return_value = json.dumps({'webSocketDebuggerUrl': endpoint}).encode()
                self.assertIsNone(_probe(self.profile))
        self.assertEqual(connection.close.call_count, 7)

    def test_malformed_profile_file_never_contacts_endpoint(self):
        with patch('browser_lifecycle.http.client.HTTPConnection') as connection:
            for data in ('', 'no-port', '0\n/devtools/browser/abc', '99999\n/devtools/browser/abc',
                         '9222\nhttps://example.com'):
                (self.profile / 'DevToolsActivePort').write_text(data)
                self.assertIsNone(_probe(self.profile))
            connection.assert_not_called()

    def test_malformed_server_response_is_closed(self):
        connection = Mock()
        connection.getresponse.return_value.status = 200
        with patch('browser_lifecycle.http.client.HTTPConnection', return_value=connection):
            for payload in (b'not json', b'null', b'[]', b'{"webSocketDebuggerUrl": 1}'):
                connection.getresponse.return_value.read.return_value = payload
                self.assertIsNone(_probe(self.profile))
        self.assertEqual(connection.close.call_count, 4)


class LaunchTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_endpoint_is_reused_without_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = SimpleNamespace(user_data_dir=directory)
            with patch('browser_lifecycle._probe', return_value='ws://127.0.0.1:9222/devtools/browser/abc'), \
                 patch('browser_lifecycle.subprocess.Popen') as launch:
                endpoint = await ensure_detached_browser(profile, logging.getLogger('test'))
            self.assertIn('/devtools/browser/abc', endpoint)
            launch.assert_not_called()

    async def test_unattachable_existing_profile_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = SimpleNamespace(user_data_dir=directory)
            with patch('browser_lifecycle._probe', return_value=None), \
                 patch('browser_lifecycle._profile_in_use', return_value=True), \
                 patch('browser_lifecycle.subprocess.Popen') as launch:
                with self.assertRaisesRegex(BrowserLaunchProblem, 'left untouched'):
                    await ensure_detached_browser(profile, logging.getLogger('test'))
            launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()

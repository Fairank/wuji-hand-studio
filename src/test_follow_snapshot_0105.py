"""Follow readiness is a read-only snapshot of the current SDK session."""
from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import test_sdk_follow_gate as gate
from sdk_release import MAX_AGE, SDKCatalogError, requirement, resolve_release
from test_sdk_lifecycle import catalog_fixture, release_fixture


class FollowSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.bridge = gate.FollowSDKGateTests().bridge()
        self.bridge.state['feedback']['connection'] = 'connected'
        self.bridge._sdk_release = requirement(release_fixture())

    def test_expiry_matches_host_boundary_without_polling_or_altering_approval(self):
        bridge = self.bridge
        stamp = bridge._sdk_release['checked_at']
        for offset, expired in ((MAX_AGE, False), (MAX_AGE + 1, True), (-31, True), (0, False)):
            with self.subTest(offset=offset), patch('glove_bridge.time.time', return_value=stamp + offset):
                self.assertIs(bridge.snapshot()['sdk_release']['expired'], expired)
        self.assertNotIn('expired', bridge._sdk_release)
        self.assertIsNone(bridge._follow_sdk_requirement)
        bridge.release_resolver.assert_not_called()
        bridge.factory.assert_not_called()

    def test_expired_offline_cache_then_explicit_retry_never_starts_hardware(self):
        bridge = self.bridge
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'stable.json'
            expired = release_fixture(time.time() - MAX_AGE - 1)
            bridge._sdk_release = {key: expired[key] for key in ('checked_at', 'version', 'catalog_sha256')}
            cache.write_text(json.dumps(expired), encoding='utf-8')
            fetch = Mock(side_effect=[TimeoutError('test network'), catalog_fixture()])
            bridge.release_resolver = lambda: resolve_release(cache, fetch=fetch)
            with self.assertRaises(SDKCatalogError):
                bridge.verify_follow_sdk()
            self.assertEqual(json.loads(cache.read_text(encoding='utf-8')), expired)
            self.assertIsNone(bridge._follow_sdk_requirement)
            self.assertTrue(bridge.snapshot()['sdk_release']['expired'])
            fetch.assert_called_once_with()
            result = bridge.verify_follow_sdk()
            current = bridge.snapshot()['sdk_release']
            self.assertEqual(current['checked_at'], result['checked_at'])
            self.assertFalse(current['expired'])
            self.assertNotIn('files', current)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(bridge.stdin.getvalue(), '')

    def test_stop_while_refreshing_invalidates_check_for_that_attempt(self):
        bridge = self.bridge
        original = bridge._sdk_release.copy()

        def refresh():
            bridge.action(dict(name='glove_stop'))
            return release_fixture()

        bridge.release_resolver = refresh
        with self.assertRaisesRegex(ValueError, 'session changed'):
            bridge.verify_follow_sdk()
        self.assertEqual(bridge._sdk_release, original)
        self.assertIsNone(bridge._follow_sdk_requirement)
        self.assertEqual(json.loads(bridge.stdin.getvalue())['name'], 'glove_stop')

    def test_explicit_hand_disconnect_beats_a_recent_sample_and_ready_probe(self):
        bridge = self.bridge
        for connection in ('disconnected', 'error', 'connecting'):
            with self.subTest(connection=connection):
                bridge.state['feedback']['connection'] = 'connected'
                bridge.verify_follow_sdk()
                bridge.last_update = time.monotonic()
                bridge.state['feedback']['connection'] = connection
                self.assertTrue(bridge.snapshot()['feedback']['stale'])
                with self.assertRaisesRegex(ValueError, 'ready hand feedback'):
                    bridge.action(dict(name='glove_follow', workspace_clear=True))
                self.assertIsNone(bridge.lease)
                self.assertEqual(bridge.stdin.getvalue(), '')

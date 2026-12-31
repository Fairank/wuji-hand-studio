"""Renderer handoff with synthetic sockets, jobs and owner records only."""
import os
from contextlib import nullcontext
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import official_visualization as viz
import loopback_stream_relay as relay


SESSION = 'a' * 32
SERIAL = 'WG1_TEST'
PORT = 51722


def viewer_url(proxy='rerun+http://127.0.0.1:17202/proxy'):
    return 'http://127.0.0.1:17201/?' + urlencode({'url': proxy})


class RendererRelayTests(TestCase):
    def setUp(self):
        self.slot = Mock(family=socket.AF_INET)
        self.slot.getsockname.return_value = ('127.0.0.1', PORT)
        self.slot.fileno.return_value = -1
        self.thread = Mock()
        self.thread.is_alive.return_value = False
        self.allocate = self.enterContext(patch.object(viz.socket, 'socket', return_value=self.slot))
        self.spawn = self.enterContext(patch.object(relay.threading, 'Thread', return_value=self.thread))
        self.marker = dict(backend='windows_native', kind='viz', token=SESSION,
                           job_name='Local\\HandWorkbench-OfficialViz-' + SESSION,
                           serial=SERIAL, pid=os.getpid(), start='synthetic')
        self.enterContext(patch.object(viz, 'reservation', return_value=self.marker))
        self.enterContext(patch.object(viz, 'identity', return_value='synthetic'))
        with patch.object(viz, 'sys', SimpleNamespace(platform='win32')):
            self.v = viz.OfficialVisualization(folder=Path('synthetic-viewer'))
        self.v.token = SESSION
        self.device = dict(sn=SERIAL, device_type='wuji_glove', handedness='right')
        self.v.state.update(phase='starting', backend='windows_native', busy=True,
                            device=self.device, cli_version='2026.12.21')
        self.v.native_job = Mock()
        self.v.process = self.v.native_job.process
        self.v.process.poll.return_value = None

    def reserve(self):
        return self.v.reserve_renderer(SESSION, SERIAL)

    def running(self):
        self.v.state.update(phase='running', busy=False, active=True, reported_device=self.device.copy(),
                            viewer_url=self.v._browser_url(viewer_url()))

    def activate(self):
        return self.v.activate_renderer(SESSION, SERIAL, 'right')

    def test_reserved_port_is_exclusive_non_listening_and_closes_even_without_transport(self):
        self.assertEqual(self.reserve(), PORT)
        self.assertEqual(self.reserve(), PORT)
        self.allocate.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
        self.slot.set_inheritable.assert_called_once_with(False)
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.slot.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.slot.bind.assert_called_once_with(('127.0.0.1', 0))
        self.slot.listen.assert_not_called()
        self.spawn.assert_not_called()
        self.v.native_stop.set()
        with self.assertRaises(ValueError):
            self.reserve()
        self.assertTrue(self.v._close_transport())
        self.assertTrue(self.v._close_transport())
        self.slot.close.assert_called_once()

    def test_old_ticket_cannot_reserve_or_consume_replacement(self):
        for fields in [dict(phase='stopping'), dict(backend='macos_native'), dict(device=dict(sn='OTHER'))]:
            with self.subTest(fields=fields), patch.dict(self.v.state, fields), self.assertRaises(ValueError):
                self.reserve()
        self.v.token = 'b' * 32
        with self.assertRaises(ValueError):
            self.reserve()
        self.allocate.assert_not_called()
        self.v.reserve_renderer(self.v.token, SERIAL)
        self.running()
        with self.assertRaises(ValueError):
            self.activate()
        self.slot.listen.assert_not_called()
        self.slot.close.assert_not_called()
        self.assertTrue(self.v._close_transport())

    def test_no_late_reservation_between_failed_start_and_token_release(self):
        # A slow /prepare can finish reading the page after cleanup, while
        # the original token and starting phase must still be present.
        self.v.process = self.v.native_job = None
        self.assertEqual(self.reserve(), PORT)
        self.assertTrue(self.v._close_transport())
        self.assertEqual((self.v.token, self.v.state['phase']), (SESSION, 'starting'))
        self.assertFalse(self.v.native_stop.is_set())
        with self.assertRaises(ValueError):
            self.reserve()
        self.allocate.assert_called_once()
        self.slot.close.assert_called_once()

    def test_new_start_resets_cleanup_guard_and_failed_spawn_releases_its_own_slot(self):
        self.assertTrue(self.v._close_transport())
        new = 'b' * 32
        self.v.process = self.v.native_job = self.v.token = None
        self.v.state.update(phase='idle', busy=False, devices=[self.device], scanned_at=viz.time.time())
        def fail_start():
            with self.assertRaises(ValueError):
                self.reserve()
            self.assertEqual(self.v.reserve_renderer(new, SERIAL), PORT)
            raise RuntimeError('synthetic spawn failed')
        self.thread.start.side_effect = fail_start
        with patch('bridge_config.load_config', return_value=dict(mode='wsl')), \
                patch.object(viz, 'use_mac_native', return_value=False), \
                patch.object(viz, 'native_network', return_value=True), \
                patch.object(viz, 'gate', return_value=nullcontext()), \
                patch.object(viz, 'reserve', return_value=new), patch.object(viz, 'atomic'), \
                patch.object(viz, 'release') as release:
            with self.assertRaisesRegex(RuntimeError, 'synthetic spawn failed'):
                self.v.start(SERIAL)
        release.assert_called_once_with(new, self.v.folder)
        self.slot.close.assert_called_once()
        self.slot.listen.assert_not_called()
        self.assertIsNone(self.v.token)
        self.assertIsNone(self.v._renderer_slot)

    def test_only_current_live_windows_glove_can_activate_the_exact_stream_once(self):
        self.reserve()
        with self.assertRaises(ValueError):
            self.activate()
        self.running()
        self.assertEqual(self.activate(), PORT)
        self.slot.bind.assert_called_once()
        self.slot.listen.assert_called_once_with(relay.CONNECTION_LIMIT)
        self.thread.start.assert_called_once()
        self.assertTrue(self.v.state['loopback_forwarding'])
        self.assertEqual(self.v.transport.relays[0]._upstream, ('127.0.0.1', 17202))
        with self.assertRaises(ValueError):
            self.activate()
        self.spawn.assert_called_once()
        self.assertTrue(self.v._close_transport())
        self.assertIsNone(self.v.transport)
        self.assertFalse(self.v.state['loopback_forwarding'])
        self.v.native_job.close.assert_not_called()
        self.v.process.terminate.assert_not_called()

    def test_changed_owner_side_transport_or_cancellation_never_opens_a_listener(self):
        self.reserve()
        self.running()
        for target, fields in [
            (self.marker, dict(token='b' * 32)), (self.marker, dict(start='other')),
            (self.marker, dict(job_name='different')), (self.marker, dict(serial='other')),
            (self.v.state, dict(reported_device=dict(self.device, sn='other'))),
            (self.v.state, dict(reported_device=dict(self.device, handedness='left'))),
            (self.v.state, dict(reported_device=dict(self.device, device_type='wuji_hand_2'))),
            (self.v.state, dict(phase='stopping')), (self.v.state, dict(active=False)),
            (self.v.state, dict(error='failure')), (self.v.state, dict(cli_version='older')),
            (self.v.state, dict(viewer_url=viewer_url('rerun+http://127.0.0.1:17203/proxy'))),
        ]:
            with self.subTest(fields=fields), patch.dict(target, fields), self.assertRaises(ValueError):
                self.activate()
        self.v.process.poll.return_value = 0
        with self.assertRaises(ValueError):
            self.activate()
        self.v.process.poll.return_value = None
        self.v.native_stop.set()
        with self.assertRaises(ValueError):
            self.activate()
        self.slot.listen.assert_not_called()
        self.spawn.assert_not_called()
        self.assertTrue(self.v._close_transport())
        self.slot.close.assert_called_once()

    def test_malformed_or_remote_proxy_is_rejected_even_when_both_urls_match(self):
        self.reserve()
        self.running()
        for stream in ['rerun+http://example.invalid:17202/proxy', 'rerun+http://127.0.0.1:17202/api',
                       'rerun+http://localhost:80/proxy', 'http://127.0.0.1:17202/proxy']:
            url = viewer_url(stream)
            with self.subTest(stream=stream), patch.dict(self.v.state, viewer_url=url), \
                    patch.object(self.v.transport, 'url', url), self.assertRaises(ValueError):
                self.activate()
        self.slot.listen.assert_not_called()
        self.assertTrue(self.v._close_transport())

    def test_blocked_port_and_bind_failure_close_only_the_reservation(self):
        self.slot.getsockname.return_value = ('127.0.0.1', 5061)
        with self.assertRaises(ValueError):
            self.reserve()
        other = Mock()
        other.bind.side_effect = OSError('busy')
        self.allocate.return_value = other
        with self.assertRaises(OSError):
            self.reserve()
        for sock in (self.slot, other):
            sock.close.assert_called_once()
            sock.listen.assert_not_called()
        self.running()
        self.assertEqual(self.v.transport.url, viewer_url())
        self.assertTrue(self.v._close_transport())

    def test_listener_failure_keeps_the_verified_direct_viewer_available(self):
        self.reserve()
        self.running()
        self.slot.listen.side_effect = OSError('listen failed')
        with self.assertRaises(OSError):
            self.activate()
        self.spawn.assert_not_called()
        self.assert_direct_fallback()

    def test_thread_failure_keeps_the_verified_direct_viewer_available(self):
        self.reserve()
        self.running()
        self.thread.start.side_effect = RuntimeError('thread failed')
        with self.assertRaises(RuntimeError):
            self.activate()
        self.assert_direct_fallback()

    def assert_direct_fallback(self):
        self.slot.close.assert_called_once()
        self.assertEqual(self.v._browser_url(viewer_url()), viewer_url())
        self.assertEqual(self.v.transport.relays, [])
        self.assertTrue(self.v.state['active'])
        self.assertFalse(self.v.state['loopback_forwarding'])
        self.v.native_job.close.assert_not_called()
        self.assertTrue(self.v._close_transport())

    def test_slot_close_failure_must_be_retried_before_release(self):
        self.reserve()
        self.slot.close.side_effect = [OSError('busy'), None]
        self.assertFalse(self.v._close_transport())
        with self.assertRaises(ValueError):
            self.reserve()
        self.running()
        with self.assertRaises(ValueError):
            self.activate()
        self.slot.listen.assert_not_called()
        self.assertTrue(self.v._close_transport())
        self.assertEqual(self.slot.close.call_count, 2)

    def test_live_relay_cleanup_waits_for_the_same_worker_and_retries(self):
        self.reserve()
        self.running()
        self.activate()
        self.thread.is_alive.return_value = True
        original = self.v.transport
        self.assertFalse(self.v._close_transport())
        self.assertIs(self.v.transport, original)
        self.assertTrue(self.v.state['loopback_forwarding'])
        self.thread.is_alive.return_value = False
        self.assertTrue(self.v._close_transport())
        self.assertIsNone(self.v.transport)
        self.slot.close.assert_called_once()
        self.spawn.assert_called_once()

    def test_only_bound_ipv4_loopback_slots_may_be_adopted(self):
        for family, address in [(socket.AF_INET6, ('::1', PORT)), (socket.AF_INET, ('0.0.0.0', PORT)),
                                (socket.AF_INET, ('127.0.0.1', 0))]:
            with self.subTest(address=address):
                sock = Mock(family=family)
                sock.getsockname.return_value = address
                with self.assertRaises(ValueError):
                    relay.StreamRelay(17202, reserved=sock)
                sock.listen.assert_not_called()
                sock.close.assert_called_once()
        self.allocate.assert_not_called()

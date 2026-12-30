"""Synthetic saved-profile warm-up. Never launch a guest or open a device."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import subprocess
import threading
import unittest
from unittest.mock import Mock,patch

import managed_runtime as runtime
from console_server import Controller,vm_client
from glove_bridge import GloveBridge


class SdkPrefetchTests(unittest.TestCase):
    def test_saved_profile_passes_the_same_lookup_across_required_fresh_scan(self):
        from test_saved_profile_controller_0264 import SavedControllerTests
        fixture=SavedControllerTests()
        with fixture.environment() as env:
            self.enterContext(patch.object(runtime.sys,'platform','win32'))
            self.enterContext(patch.object(runtime.sys,'frozen',True,create=True))
            self.enterContext(patch('bridge_config.load_config',return_value={'mode':'wsl'}))
            self.enterContext(patch('official_device_discovery.use_native',return_value=True))
            pending=object()
            events=[]
            env.c.factory=vm_client
            env.bridge.prefetch_release=Mock(side_effect=lambda:events.append('lookup') or pending)
            env.c.calibration_devices=Mock(side_effect=lambda **k:events.append(('scan',k)) or [])
            env.bridge.start_calibrated=Mock(return_value=11)
            fixture.start(env)
            self.assertEqual(events,['lookup',('scan',{'fresh':True})])
            self.assertIs(env.bridge.start_calibrated.call_args.kwargs['pending_release'],pending)

    def test_cache_expiring_during_scan_is_refreshed_before_verification(self):
        resolver=Mock(side_effect=[{'checked_at':1},{'version':'fresh'}])
        bridge=GloveBridge(Mock(),release_resolver=resolver)
        with patch('sdk_release.requirement',side_effect=ValueError('mocked catalog')) as verify:
            bridge.run(bridge.prefetch_release())
            verify.assert_called_once_with({'version':'fresh'})
        self.assertEqual(resolver.call_count,2)
        bridge.factory.assert_not_called()

    def test_read_overlaps_discovery_and_version_is_checked_again_before_controller(self):
        started=threading.Event()
        release=threading.Event()
        catalog={'version':'synthetic'}
        def read():
            started.set()
            if not release.wait(3):raise RuntimeError('overlap failed')
            return catalog
        resolver=Mock(side_effect=read)
        factory=Mock(side_effect=AssertionError('No device transport'))
        bridge=GloveBridge(factory,release_resolver=resolver)
        try:
            pending=bridge.prefetch_release()
            self.assertTrue(started.wait(1))
            self.assertIs(pending,bridge.prefetch_release())
            factory.assert_not_called()
        finally:
            release.set()
        with patch('sdk_release.requirement',side_effect=ValueError('stale catalog')) as verify:
            bridge._begin_session(pending_release=pending)
            bridge.thread.join(3)
            self.assertFalse(bridge.thread.is_alive())
            verify.assert_called_once_with(catalog)
        factory.assert_not_called()
        resolver.assert_called_once()

    def test_failed_lookup_is_not_retried_or_used_to_open_sdk(self):
        resolver=Mock(side_effect=ValueError('directory offline'))
        factory=Mock(side_effect=AssertionError('No device transport'))
        bridge=GloveBridge(factory,release_resolver=resolver)
        bridge.run(bridge.prefetch_release())
        resolver.assert_called_once()
        factory.assert_not_called()

    def test_thread_failure_keeps_normal_lookup_path(self):
        resolver=Mock(side_effect=ValueError('directory offline'))
        bridge=GloveBridge(Mock(),release_resolver=resolver)
        with patch('glove_bridge.threading.Thread.start',side_effect=RuntimeError('unavailable')):
            self.assertIsNone(bridge.prefetch_release())
        bridge.run()
        resolver.assert_called_once()
        bridge.factory.assert_not_called()


class SavedProfileWakeTests(unittest.TestCase):
    def test_explicit_sdk_wearer_wakes_before_viewer_exit_only_for_valid_identity(self):
        import time
        from test_connection_switch import SwitchTests,USER
        fixture=SwitchTests()
        with fixture.environment('official') as env:
            env.c._warm_teleoperation_runtime=Mock(side_effect=lambda route:env.c.official_viz.stop_owned.assert_not_called())
            env.service.catalog.update(status='ready',checked_at=time.time(),users=[dict(user_id=USER)])
            env.service.catalog_config=env.service._config()
            with self.assertRaises(ValueError):
                env.service.start(fixture.command(env,'teleoperation',user_id='wrong'))
            env.c._warm_teleoperation_runtime.assert_not_called()
            command=fixture.command(env,'teleoperation',user_id=USER)
            command['request_id']='f'*32
            env.service.start(command)
            env.c._warm_teleoperation_runtime.assert_called_once_with({'mode':'wsl'})
            env.c.official_viz.stop_owned.assert_called_once()

    def setUp(self):
        self.enterContext(patch.object(runtime.sys,'platform','win32'))
        self.enterContext(patch.object(runtime.sys,'frozen',True,create=True))
        self.status=self.enterContext(patch.object(runtime,'status',return_value={'ready':True,'busy':False}))
        self.run=self.enterContext(patch.object(runtime.subprocess,'run'))

    def finished(self):
        self.assertTrue(runtime._warm_lock.acquire(timeout=2))
        runtime._warm_lock.release()

    def test_wake_is_nonblocking_single_and_only_runs_true(self):
        started=threading.Event()
        release=threading.Event()
        def pause(*args,**kwargs):
            started.set()
            release.wait(timeout=3)
        self.run.side_effect=pause
        try:
            runtime.warm_for_teleoperation()
            self.assertTrue(started.wait(timeout=1))
            runtime.warm_for_teleoperation()
        finally:
            release.set()
            self.finished()
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0],runtime.args(['/usr/bin/true']))
        self.assertEqual(self.run.call_args.kwargs['timeout'],5)

    def test_missing_busy_and_failed_starts_do_not_block_next_attempt(self):
        for state in ({'ready':False},{'ready':True,'busy':True}):
            self.status.return_value=state
            runtime.warm_for_teleoperation()
            self.finished()
        self.run.assert_not_called()
        self.status.return_value={'ready':True}
        self.run.side_effect=[subprocess.TimeoutExpired('synthetic',5),OSError(),None]
        for _ in range(3):
            runtime.warm_for_teleoperation()
            self.finished()
        self.assertEqual(self.run.call_count,3)

    def test_only_after_owner_verified_and_before_export(self):
        c=Controller.__new__(Controller)
        c.factory=vm_client
        c.reports=Path('synthetic/reports')
        c._saved_profile_scope=Mock(return_value={'attempt_id':'synthetic','source':None})
        c.connection_switch=SimpleNamespace(_config=Mock(return_value='synthetic'))
        c.official_viz=SimpleNamespace(folder=None)
        c.snapshot=Mock(return_value={})
        events=[]
        self.enterContext(patch('connection_switch.owner',return_value=None))
        self.enterContext(patch('official_device_discovery.use_native',return_value=True))
        self.enterContext(patch('bridge_config.load_config',return_value={'mode':'wsl'}))
        self.enterContext(patch('cli_coordination.gate',return_value=nullcontext()))
        marker=self.enterContext(patch('cli_coordination.reservation',return_value={'kind':'firmware'}))
        self.enterContext(patch('managed_runtime.warm_for_teleoperation',side_effect=lambda:events.append('wake')))
        self.enterContext(patch('saved_calibration.preflight_saved_profile',side_effect=lambda *a,**k:events.append('export')))
        with self.assertRaisesRegex(ValueError,'Another device task'):
            c._saved_profile_preflight('synthetic','right')
        self.assertEqual(events,[])
        marker.return_value=None
        c._saved_profile_preflight('synthetic','right')
        self.assertEqual(events,['wake','export'])
        c.factory=Mock()
        c._saved_profile_preflight('synthetic','right')
        self.assertEqual(events,['wake','export','export'])

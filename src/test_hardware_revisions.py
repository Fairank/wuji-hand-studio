"""Offline revision labels must never become evidence for a connection or motion."""
import os
import queue
import sys
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch

from device_inventory import build_inventory, merge_inventories, normalize_devices
import glove_discovery
import sdk_runtime


GLOVE = 'WG1KA03000000003'


class HardwareRevisionTests(unittest.TestCase):
    def row(self, serial, **fields):
        return normalize_devices([dict(serial=serial, **fields)], source='official_cli',
                                 observed_at=100, now=101)['devices'][0]

    def test_hand_revision_hints_do_not_verify_identity_or_override_reported_type(self):
        for code, version in [('E16', '2.3'), ('A01', '2.2'), ('A00', '2.1')]:
            for side in 'JK':
                sn = 'WH2' + side + code + '000000001'
                row = self.row(sn)
                self.assertEqual((row['hardware_revision'], row['hardware_revision_source']),
                                 (version, 'serial_hint'))
                self.assertEqual(row['generation'], 'hand2')
                self.assertFalse(row['identity_verified'])
                self.assertNotIn('hardware_revision', self.row(sn, device_type='wuji_hand'))
                self.assertNotIn('hardware_revision', self.row(sn, device_type='wuji_glove'))
        for sn in ('WH2JE1600000000', 'WH2JA99000000001', 'XH2JE16000000001', GLOVE):
            self.assertNotIn('hardware_revision', self.row(sn, hardware_revision='2.3',
                             hardware_revision_source='sdk_hw_version', firmware_version='3.2.0'))

    def read_glove(self, *, serial=GLOVE, firmware='1.1.4', version=(1, 3, 0), error=None):
        read = Mock(return_value=N(major=version[0], minor=version[1], patch=version[2]),
                    side_effect=error)
        handle = N(info=N(serial_number=serial, firmware_version=firmware),
                   hw_version=lambda: N(get=read))
        result = glove_discovery.read_glove_version(handle, GLOVE)
        return result, read

    def test_revision_read_once_only_on_matching_supported_glove(self):
        result, read = self.read_glove()
        read.assert_called_once_with()
        self.assertEqual(result['hardware_revision'], '1.3')
        self.assertEqual(result['hardware_revision_source'], 'sdk_hw_version')
        self.assertEqual(result['firmware_version'], '1.1.4')
        for options in (dict(serial='other'), dict(firmware='v1-unknown'), dict(firmware='1.0.3')):
            result, read = self.read_glove(**options)
            read.assert_not_called()
            self.assertNotIn('hardware_revision', result or {})

    def test_unknown_revision_neither_guessed_nor_breaks_firmware_readout(self):
        for version in ((0, 0, 0), (1, 2, 9), (True, 3, 0), (1, 3, -1), (1, '3', 0)):
            result, _ = self.read_glove(version=version)
            self.assertNotIn('hardware_revision', result)
        result, _ = self.read_glove(error=TimeoutError())
        self.assertEqual(result, dict(serial=GLOVE, firmware_version='1.1.4', source='sdk_handle_info'))

    def test_glove_worker_uses_one_existing_preview_handle_and_releases_it(self):
        from glove_agent import worker_glove
        from test_glove_transport_lifecycle import GloveWorkerLifecycleTests
        sdk, calls = GloveWorkerLifecycleTests().sdk()
        manager = sdk.SdkManager.instance()
        original = manager.connect
        read = Mock(return_value=N(major=1, minor=3, patch=0))
        def connect(**kwargs):
            handle = original(**kwargs)
            handle.info = N(serial_number=handle.serial_number, firmware_version='1.1.4')
            handle.hw_version = lambda: N(get=read)
            return handle
        manager.connect = Mock(side_effect=connect)
        requests = queue.Queue()
        requests.put(dict(name='glove_open', serial='SYNTHETIC-GLOVE', user_id='owner', timeout_ms=250))
        class Events(queue.Queue):
            def put(self, event):
                super().put(event)
                if event['type'] == 'glove_notice' or (event['type'] == 'glove_state'
                        and event['state']['connection'] == 'receiving'):
                    requests.put(dict(name='glove_disconnect'))
        events = Events()
        with patch.dict(sys.modules, wuji_sdk=sdk), patch.dict(os.environ, WUJI_HAND_PROFILE='hand2_right'), \
                patch('glove_agent.sys.platform', 'win32'):
            worker_glove(requests, events)
        versions = [e['state']['device_version'] for e in events.queue if e['type'] == 'glove_state'
                    and e['state']['connection'] == 'receiving']
        self.assertTrue(versions)
        self.assertTrue(all(version['hardware_revision'] == '1.3' for version in versions))
        manager.connect.assert_called_once()
        read.assert_called_once_with()
        self.assertEqual(calls.count(('disconnect-glove',)), 1)

    def test_glove_revision_bound_to_fresh_session_including_workspace_union(self):
        version, _ = self.read_glove(version=(1, 3, 1))
        glove = dict(busy=True, connection='receiving', profile='hand2_right', glove_serial=GLOVE,
                     device_version=version, stream=dict(fresh=True))
        inventory = build_inventory({}, {}, glove, now=100)
        merged = merge_inventories([inventory], now=101)
        self.assertEqual(merged['devices'][0]['hardware_revision'], '1.3')
        self.assertEqual(merged['devices'][0]['hardware_revision_source'], 'sdk_hw_version')
        self.assertNotIn('hardware_revision', merge_inventories([merged], now=131)['devices'][0])
        for changed in (dict(stream=dict(fresh=False)), dict(device_version=dict(version, serial='other')),
                        dict(device_version=dict(version, hardware_revision_source='serial_hint'))):
            observed = build_inventory({}, {}, dict(glove, **changed), now=100)
            self.assertNotIn('hardware_revision', observed['devices'][0])

    def test_modern_runtime_contract_probes_hardware_api_without_connecting(self):
        sdk = N(**{owner: N(**{name: Mock() for name in names})
                   for owner, names in sdk_runtime._APIS.items()})
        sdk.WujiException = RuntimeError
        self.assertEqual(sdk_runtime._missing_api(sdk, '2026.10.12'), [])
        self.assertIn('WujiGlove.hw_version', sdk_runtime._missing_api(sdk, '2026.12.7'))
        sdk.WujiGlove.hw_version = Mock()
        sdk.HwVersionResource = N(get=Mock())
        self.assertEqual(sdk_runtime._missing_api(sdk, '2026.12.7'), [])
        sdk.HwVersionResource.get = None
        self.assertIn('HwVersionResource.get', sdk_runtime._missing_api(sdk, '2026.12.7'))
        sdk.SdkManager.instance.assert_not_called()
        sdk.WujiGlove.hw_version.assert_not_called()

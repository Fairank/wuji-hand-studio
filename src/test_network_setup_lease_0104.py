"""Manual network setup with synthetic Windows APIs and private shared markers."""
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch,Mock
import cli_coordination as leases
import device_network as network
from test_device_network_host_route_0292 import interfaces,HAND_NIC

class SetupTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.folder=self.root/'cli'
        self.launch=Mock()
        for item in (patch.dict('sys.modules',runtime_paths=SimpleNamespace(DATA=self.root,RESOURCE=Path(network.__file__).parent),
                    windows_ethernet=SimpleNamespace(TOPOLOGY=SimpleNamespace(read=lambda:1))),
                patch.dict(os.environ,WUJI_OFFICIAL_CLI_DATA=str(self.folder)),
                patch.object(network,'_setup',None),patch.object(network,'_cache',None),
                patch.object(network,'read_windows',return_value=interfaces()),
                patch.object(network.sys,'platform','win32'),
                patch('cli_coordination.identity',return_value='123456789012345678'),
                patch('ctypes.WinDLL',return_value=SimpleNamespace(ShellExecuteW=Mock(return_value=33)),create=True),
                patch.object(network,'_run_elevated_route_script',self.launch)):
            item.start()
            self.addCleanup(item.stop)

    def test_shared_firmware_owner_prevents_launch(self):
        token=leases.reserve('firmware',self.folder)
        with self.assertRaises(ValueError):network.configure(HAND_NIC)
        self.assertEqual(leases.reservation(self.folder)['token'],token)
        self.launch.assert_not_called()

    def test_waiting_helper_excludes_writer_and_duplicate_until_exact_release(self):
        entered,proceed=threading.Event(),threading.Event()
        errors=[]
        def waiting(script,args):
            self.assertEqual(args[args.index('-SetupToken')+1],leases.reservation(self.folder)['token'])
            entered.set()
            self.assertTrue(proceed.wait(4))
        self.launch.side_effect=waiting
        def run():
            try:network.configure(HAND_NIC)
            except Exception as error:errors.append(error)
        worker=threading.Thread(target=run)
        worker.start()
        try:
            self.assertTrue(entered.wait(1),errors)
            with leases.gate(self.folder):
                with self.assertRaises(ValueError):leases.reserve('firmware',self.folder)
            with self.assertRaises(ValueError):network.configure(HAND_NIC)
            self.assertEqual(network.setup_status()['state'],'pending')
        finally:
            proceed.set()
            worker.join(4)
        self.assertFalse(errors)
        self.assertFalse(leases.reservation(self.folder))
        self.launch.assert_called_once()

    def test_recheck_denial_and_replaced_owner_are_distinct(self):
        with self.assertRaises(ValueError):
            network.configure(HAND_NIC,check_idle=Mock(side_effect=ValueError('busy sibling')))
        self.launch.assert_not_called()
        self.assertFalse(leases.reservation(self.folder))
        self.launch.side_effect=OSError('declined')
        with self.assertRaises(OSError):network.configure(HAND_NIC)
        self.assertFalse(leases.reservation(self.folder))
        def replace(*args):
            leases.atomic(self.folder/'session.json',dict(kind='firmware',token='other'))
        self.launch.side_effect=replace
        with self.assertRaises(ValueError):network.configure(HAND_NIC)
        self.assertEqual(leases.reservation(self.folder)['token'],'other')

    def test_cleanup_retry_only_releases_original_task(self):
        def complete(script,arguments):
            Path(arguments[arguments.index('-ResultFile')+1]).write_text('{"ok":true}',encoding='utf8')
        self.launch.side_effect=complete
        with patch.object(leases,'release',side_effect=PermissionError('locked')):
            with self.assertRaises(PermissionError):network.configure(HAND_NIC)
            self.assertEqual(leases.reservation(self.folder)['kind'],'network')
            self.assertNotEqual(network.setup_status()['state'],'completed')
        self.assertEqual(network.setup_status()['state'],'completed')
        self.assertFalse(leases.reservation(self.folder))
        self.launch.assert_called_once()

    def test_late_helper_exit_retains_lease_despite_ready_receipt_and_then_reaps(self):
        from official_device_discovery import DiscoveryCleanupUnconfirmed
        waiting,finish=threading.Event(),threading.Event()
        def close(timeout):
            waiting.set()
            return finish.wait(timeout)
        def launched(script,args):
            Path(args[args.index('-ResultFile')+1]).write_text('{"ok":true}',encoding='utf8')
            raise DiscoveryCleanupUnconfirmed('still owned',owned=SimpleNamespace(close=close))
        self.launch.side_effect=launched
        with self.assertRaises(DiscoveryCleanupUnconfirmed):network.configure(HAND_NIC)
        try:
            self.assertTrue(waiting.wait(1))
            self.assertEqual(network.setup_status()['state'],'pending')
            with self.assertRaises(ValueError):leases.reserve('firmware',self.folder)
        finally:
            finish.set()
            if network._setup.get('watcher'):network._setup['watcher'].join(3)
        self.assertFalse(leases.reservation(self.folder))
        self.assertEqual(network.setup_status()['state'],'completed')
        self.launch.assert_called_once()

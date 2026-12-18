"""A loaded, partially rendered document is not an upgrade receipt."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from native_desktop import NativeDesktop


class Signal:
    def __init__(self):
        self.callback=None
    def __iadd__(self,callback):
        self.callback=callback
        return self
    def is_set(self):return True


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.host=NativeDesktop()
        self.host.secure_window=Mock()
        self.events=SimpleNamespace(loaded=Signal(),before_load=Signal())
        self.view=self.host.window=SimpleNamespace(events=self.events,evaluate_js=Mock())
        self.host.watch_main_window()

    def test_missing_controls_and_evaluation_errors_cannot_complete_restart(self):
        for result in (False,None,1,RuntimeError('unavailable')):
            with self.subTest(result=result):
                self.events.before_load.callback()
                self.view.evaluate_js.side_effect=[result]
                with self.assertLogs(level='ERROR'):self.events.loaded.callback()
                self.assertFalse(self.host.info()['ready'])
                self.assertTrue(self.host.info()['ui_failed'])

    def test_reload_retires_old_success_and_supports_recovery(self):
        self.view.evaluate_js.return_value=True
        self.assertFalse(self.host.info()['ready'])
        self.events.loaded.callback()
        self.assertTrue(self.host.info()['ready'])
        self.events.before_load.callback()
        self.assertFalse(self.host.info()['ready'])
        self.assertFalse(self.host.info()['ui_failed'])
        self.events.loaded.callback()
        self.assertTrue(self.host.info()['ready'])

    def test_delayed_verification_cannot_mark_new_page_ready(self):
        def reload_before_return(_script):
            self.events.before_load.callback()
            return True
        self.view.evaluate_js.side_effect=reload_before_return
        self.events.loaded.callback()
        self.assertFalse(self.host.info()['ready'])
        self.assertFalse(self.host.info()['ui_failed'])


class RollbackRequestTests(unittest.TestCase):
    def test_desktop_rollback_binds_displayed_pair(self):
        from console_server import Controller
        host=Controller.__new__(Controller)
        host.official_cli=Mock()
        key='official_cli_rollback'
        versions=dict(expected_current='2026.10.12',expected_previous='2026.11.23')
        for invalid in ({},dict(expected_previous='2026.11.23'),dict(versions,expected_current=True),
                        dict(versions,expected_previous=''),dict(versions,silent=True)):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                host._workflow_action(dict(name=key,**invalid))
        host.official_cli.rollback.assert_not_called()
        host._workflow_action(dict(name=key,**versions))
        host.official_cli.rollback.assert_called_once_with(**versions)

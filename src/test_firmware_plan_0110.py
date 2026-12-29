"""Exercise the real HTTP dispatch boundary with isolated host and CLI doubles."""
import threading
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock,patch
from console_server import ConsoleHTTPServer

SN='WH2KA00000000001'
SESSION='a'*32
REQUEST='b'*32


class PlanDispatch(TestCase):
    def test_official_tactile_flag_survives_normalization_and_duplicate_routes(self):
        from device_inventory import normalize_devices
        positive=dict(sn=SN,device_type='wuji_hand_2',has_tactile=True)
        negative=dict(positive,has_tactile=False)
        for observations in ([positive],[positive,negative],[negative,positive],[negative]):
            rows=normalize_devices(observations,source='official_cli',observed_at=100,now=100)['devices']
            self.assertEqual(len(rows),1)
            self.assertIs(rows[0].get('has_tactile'),positive in observations)

    def setUp(self):
        self.api=api=ConsoleHTTPServer.__new__(ConsoleHTTPServer)
        self.rows=[dict(serial=SN,kind='hand',generation='hand2',kind_source='device',selectable=True)]
        self.status=dict(firmware_session=SESSION,operation_generation=7,supported=True,online_firmware_only=True,
                         device=self.rows[0],busy=False,locked=False,phase='available',request_id=REQUEST,
                         can_guided_upgrade=True,can_rollback=True,preview=dict(token='preview',sn=SN))
        self.workflow=threading.RLock()
        api.controller=NS(lock=threading.RLock(),calibration_handover=NS(workflow_lock=self.workflow),
            official_viz=NS(discovery_priority=Mock(side_effect=nullcontext)),
            official_cli=NS(idle_check=Mock()),calibration_devices=Mock(side_effect=lambda **kw:self.rows))
        api._firmware=self.service=Mock()
        api.maintenance_snapshot=lambda:self.status.copy()
        self.base=dict(firmware_session=SESSION,expected_generation=7,serial=SN,device_type='wuji_hand_2')
        self.read=dict(self.base,name='firmware_plan_check',request_id=REQUEST)
        self.open=dict(self.base,name='firmware_guided_upgrade',request_id=REQUEST,preview_token='preview')
        self.back=dict(self.base,name='firmware_rollback')

    def test_only_the_selected_device_is_checked(self):
        self.api.maintenance_action(self.read)
        self.service.start_check.assert_called_once_with(SN,request_id=REQUEST)
        self.service.start_guided_upgrade.assert_not_called()
        self.api.controller.official_viz.discovery_priority.assert_called_once()

    def test_explicit_prompt_is_single_target_and_cannot_include_answers(self):
        for command in (self.open,self.back):
            for change in (dict(serial='OTHER'),dict(expected_generation=True),dict(expected_generation=6),
                           dict(firmware_session='e'*32),dict(confirmed=True),dict(device_type='wuji_glove')):
                with self.assertRaises(ValueError):self.api.maintenance_action(dict(command,**change))
        for value in (dict(request_id='f'*32),dict(preview_token='wrong')):
            with self.assertRaises(ValueError):self.api.maintenance_action(dict(self.open,**value))
        self.assertFalse(self.service.mock_calls)
        self.api.maintenance_action(self.open)
        self.service.start_guided_upgrade.assert_called_once_with('preview',serial=SN)
        self.status.update(operation_generation=8)
        with self.assertRaises(ValueError):self.api.maintenance_action(self.open)
        self.api.maintenance_action(dict(self.back,expected_generation=8))
        self.service.start_rollback.assert_called_once_with(SN,expected_generation=8)

    def test_never_dispatch_from_uncertain_or_occupied_state(self):
        for change in (dict(busy=True),dict(locked=True),dict(recovery_required=True),dict(supported=False),
                       dict(online_firmware_only=False),dict(viewer=dict(active=True)),dict(official_catalog=dict(busy=True))):
            with patch.dict(self.status,change):
                for command in (self.read,self.open,self.back):
                    with self.assertRaises(ValueError):self.api.maintenance_action(command)
        self.assertFalse(self.service.mock_calls)

    def test_unknown_identity_conflict_and_generation_fail_closed(self):
        for change in (dict(kind_source='serial_hint'),dict(kind='glove'),dict(generation='hand1'),
                       dict(selectable=False),dict(conflict=True),dict(address_conflicts=['duplicate'])):
            with patch.dict(self.rows[0],change):
                with self.assertRaises(ValueError):self.api.maintenance_action(self.read)
        self.rows.append(self.rows[0].copy())
        with self.assertRaises(ValueError):self.api.maintenance_action(self.read)
        self.assertFalse(self.service.mock_calls)

    def test_replacement_during_rescan_cannot_launch_old_request(self):
        def swapped(fresh=False):
            if not fresh:return []
            self.status['operation_generation']+=1
            return self.rows
        self.api.controller.calibration_devices.side_effect=swapped
        with self.assertRaises(ValueError):self.api.maintenance_action(self.read)
        self.service.start_check.assert_not_called()
        self.api.controller.desktop_closing=True
        with self.assertRaises(ValueError):self.api.maintenance_action(self.open)
        self.assertFalse(self.service.mock_calls)

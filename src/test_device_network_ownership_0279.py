"""Device adapter setup respects USB transport and unresolved hand ownership."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from macos_desktop import MacDesktop
from native_desktop import DesktopAPI, NativeDesktop


class NetworkOwnershipTests(unittest.TestCase):
    def test_windows_adapter_setup_refuses_maintenance_and_unknown_owners(self):
        for kind in ('firmware','firmware_check','sdk_update','unknown'):
            host=self.host(NativeDesktop,maintenance=dict(busy=True,kind=kind))
            with self.subTest(kind=kind),patch('device_network.configure') as start:
                with self.assertRaises(ValueError):
                    DesktopAPI(host).configure_device_network('adapter-1','','hand',7,'route','192.168.1.110:50001')
                start.assert_not_called()

    def host(self, cls, **state):
        host=object.__new__(cls)
        value=dict(connection='disconnected',hardware=dict(active=False),
            device_profile=dict(generation='hand2',side='left'))
        value.update(state)
        host.server=SimpleNamespace(controller=SimpleNamespace(snapshot=lambda:value,glove=SimpleNamespace(busy=False)))
        return host

    def test_mac_hand1_status_does_not_probe_ethernet(self):
        host=self.host(MacDesktop,device_profile=dict(generation='hand1',side='right'))
        with patch('macos_network.snapshot') as probe:
            self.assertEqual(host.network_status(),dict(code='usb_device',can_configure=False))
        probe.assert_not_called()

    def test_hand1_never_configures_an_ethernet_adapter(self):
        for cls,module in ((NativeDesktop,'device_network'),(MacDesktop,'macos_network')):
            with self.subTest(platform=cls.__name__):
                host=self.host(cls,device_profile=dict(generation='hand1',side='right'))
                with patch(module+'.configure') as configure,self.assertRaisesRegex(ValueError,'USB'):
                    host.configure_device_network('synthetic-adapter')
                configure.assert_not_called()

    def test_unknown_stop_pending_start_and_retained_uncertainty_block_configuration(self):
        for cls,module in ((NativeDesktop,'device_network'),(MacDesktop,'macos_network')):
            for state in (dict(hardware=dict(active=None)),
                          dict(hardware_control_id='a'*64),
                          dict(unconfirmed_devices=[dict(source='hand',device_id='SYNTHETIC')])):
                with self.subTest(platform=cls.__name__,state=state):
                    host=self.host(cls,connection='error',**state)
                    with patch(module+'.configure') as configure,self.assertRaises(ValueError):
                        host.configure_device_network('synthetic-adapter')
                    configure.assert_not_called()

    def test_explicit_idle_hand2_configuration_still_uses_existing_adapter(self):
        for cls,module in ((NativeDesktop,'device_network'),(MacDesktop,'macos_network')):
            with self.subTest(platform=cls.__name__):
                host=self.host(cls)
                with patch(module+'.configure',return_value={'synthetic':True}) as configure:
                    self.assertEqual(host.configure_device_network('adapter-1','192.0.2.1'),{'synthetic':True})
                configure.assert_called_once()
                self.assertEqual(configure.call_args.args,('adapter-1','192.0.2.1','left'))
                self.assertTrue(callable(configure.call_args.kwargs['check_idle']))
                if cls is MacDesktop:
                    self.assertEqual(configure.call_args.kwargs['target'],'hand')
                    self.assertIsNone(configure.call_args.kwargs['expected_index'])

    def test_official_view_calibration_and_switch_owners_block_configuration(self):
        states=[dict(official_viz={key:True}) for key in ('active','busy','reserved','session_id')]
        states.extend(dict(official_studio={key:True}) for key in ('active','busy','reserved'))
        states.extend((dict(calibration=dict(running=True)),dict(calibration=dict(cleanup_required=True)),
            dict(connection_switch=dict(busy=True)),dict(connection_switch=dict(cleanup_error='synthetic'))))
        for cls,module in ((NativeDesktop,'device_network'),(MacDesktop,'macos_network')):
            for state in states:
                with self.subTest(platform=cls.__name__,state=state):
                    host=self.host(cls,**state)
                    with patch(module+'.configure') as configure,self.assertRaises(ValueError):
                        host.configure_device_network('synthetic-adapter')
                    configure.assert_not_called()

    def test_windows_bridge_preserves_adapter_index_setup_kind_and_target(self):
        bridge=DesktopAPI(self.host(NativeDesktop))
        for target,endpoint,kind in [('hand','192.168.1.110:50001','address'),('glove_right','192.168.1.101:50001','route')]:
            with self.subTest(target=target),patch('device_network.configure') as configure:
                bridge.configure_device_network('adapter-1','',target,7,kind,endpoint)
                self.assertEqual(configure.call_args.args,('adapter-1','','left'))
                self.assertEqual(configure.call_args.kwargs.get('target','hand'),target)
                self.assertEqual(configure.call_args.kwargs['expected_index'],7)
                self.assertEqual(configure.call_args.kwargs['expected_setup_kind'],kind)

    def test_default_hand_bridge_carries_mac_adapter_and_exact_endpoint(self):
        bridge=DesktopAPI(self.host(MacDesktop))
        with patch('macos_network.snapshot',return_value={'platform':'macos'}) as status, \
                patch('macos_network.configure') as configure:
            self.assertEqual(bridge.network_status(''),{'platform':'macos'})
            bridge.configure_device_network('en1','','hand',1,'address','192.168.1.110:50001')
            status.assert_called_once_with('','left',target='hand')
            configure.assert_called_once()
            self.assertEqual(configure.call_args.args,('en1','','left'))
            options=configure.call_args.kwargs.copy()
            self.assertTrue(callable(options.pop('check_idle')))
            self.assertEqual(options,dict(target='hand',expected_index=1,expected_setup_kind='address',
                                          expected_target='192.168.1.110:50001'))

    def test_changed_default_hand_side_does_not_retarget_the_configured_route(self):
        bridge=DesktopAPI(self.host(NativeDesktop))
        with patch('device_network.configure') as configure,self.assertRaises(ValueError):
            bridge.configure_device_network('adapter-1','','hand',7,'route','192.168.1.111:50001')
        configure.assert_not_called()


if __name__=='__main__':unittest.main()

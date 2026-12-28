"""Only synthetic SDK advertisements, hand handles and protocol routes."""
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch

import device_discovery as discovery
from device_network import target_address
from zenoh_route import endpoint


SN = 'WH2JE16000000001'
OLD = 'WH2JA00000000002'
MID = 'WH2JA01000000003'
IP = '192.168.1.110'


def ad(port=50001, sn=SN):
    return N(sn=sn, device_type='DeviceType.WujiHand2', address='udp://' + IP + ':' + str(port))


def manager(*ads, sn=SN):
    m = Mock()
    m.scan.return_value = list(ads)
    m.connect.return_value.serial_number = sn
    m.connect.return_value.handedness.return_value.get.return_value = 'left'
    return m


class HandPorts(unittest.TestCase):
    def test_bare_ipv4_resolves_the_fresh_sdk_advertisement(self):
        for routed in (True, False):
            for port in (50001, 7447, 51003):
                m = manager(ad(port))
                with self.subTest(routed=routed, port=port), patch.object(discovery, 'DeviceRoute') as factory, \
                        patch.object(discovery.time, 'monotonic', side_effect=[0, 4]):
                    hand, routes, profile = discovery.connect_discovered(m, IP, SN, use_routes=routed)
                    self.assertEqual(profile['id'], 'hand2_left')
                    m.connect.assert_called_once_with(sn=SN, device_name='wuji_hand_2')
                    hand.enable.assert_not_called()
                    self.assertTrue(all(call.args[0] == IP + ':' + str(port) for call in factory.call_args_list))
                    routes.close()

    def test_factory_hints_never_replace_an_explicit_port(self):
        for sn, ports in [(OLD, [7447]), (SN, [50001]), (MID, [50001, 7447])]:
            for explicit in ('', IP + ':53700'):
                m = manager(N(sn=sn, address='zenoh://' + sn, device_type='DeviceType.WujiHand2'), sn=sn)
                with self.subTest(sn=sn, address=explicit), patch.object(discovery, 'DeviceRoute') as factory:
                    _, routes, _ = discovery.connect_discovered(m, explicit, sn, use_routes=True)
                    self.assertEqual([c.args[0] for c in factory.call_args_list],
                                     [explicit] if explicit else [IP + ':' + str(port) for port in ports])
                    routes.close()

    def test_same_host_conflicts_do_not_depend_on_advertisement_order(self):
        for other in (ad(51012), ad(50001, MID)):
            for ads in ([ad(), other], [other, ad()]):
                m = manager(*ads)
                with self.subTest(ads=ads), patch.object(discovery, 'DeviceRoute'), \
                        patch.object(discovery.time, 'monotonic', side_effect=[0, 4]):
                    with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                        discovery.connect_discovered(m, IP, SN, use_routes=True)
                    m.connect.assert_not_called()

    def test_exact_endpoint_rejects_moved_peer_and_old_session(self):
        for address in (IP + ':7447', IP + ':51300'):
            m = manager(ad())
            with self.subTest(address=address), patch.object(discovery, 'DeviceRoute') as factory, \
                    patch.object(discovery.time, 'monotonic', side_effect=[0, 4]):
                with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                    discovery.connect_discovered(m, address, SN, use_routes=True)
                factory.assert_called_once_with(address, 'left')
                factory.return_value.close.assert_called_once()
                m.connect.assert_not_called()

    def test_failed_explicit_protocol_route_never_scans_or_opens_alternatives(self):
        opaque = N(sn=SN, address='zenoh://' + SN, device_type='DeviceType.WujiHand2')
        for peer in (ad(), ad(7447), opaque, ad(50001, MID)):
            m = manager(peer)
            with self.subTest(peer=peer), patch.object(discovery, 'DeviceRoute') as factory:
                factory.return_value.open.side_effect = RuntimeError('no protocol route')
                with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                    discovery.connect_discovered(m, IP + ':50001', SN, use_routes=True)
                m.scan.assert_not_called()
                m.connect.assert_not_called()
                factory.return_value.close.assert_called_once()

    def test_contradictory_port_then_opaque_advertisement_requires_explicit_retry(self):
        opaque = N(sn=SN, address='zenoh://' + SN, device_type='DeviceType.WujiHand2')
        m = manager()
        m.scan.side_effect = [[ad(7447)], [opaque]]
        with patch.object(discovery, 'DeviceRoute'), patch.object(discovery.time, 'sleep'):
            with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                discovery.connect_discovered(m, IP + ':50001', SN, use_routes=True)
            m.connect.assert_not_called()
            m.scan.side_effect = [[ad()]]
            _, routes, _ = discovery.connect_discovered(m, IP + ':50001', SN, use_routes=True)
            m.connect.assert_called_once_with(sn=SN, device_name='wuji_hand_2')
            routes.close()

    def test_opaque_uri_cannot_hide_a_moved_or_conflicting_endpoint(self):
        moved = ad()
        moved.address = 'udp/192.168.1.111:50001'
        opaque = N(sn=SN, address='zenoh://' + SN, device_type='DeviceType.WujiHand2')
        for ads in ([moved, opaque], [opaque, moved], [ad(50001, MID), opaque], [opaque, ad(50001, MID)]):
            m = manager(*ads)
            with self.subTest(ads=ads), patch.object(discovery, 'DeviceRoute'), \
                    patch.object(discovery.time, 'monotonic', side_effect=[0, 4]):
                with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                    discovery.connect_discovered(m, IP + ':50001', SN, use_routes=True)
                m.connect.assert_not_called()

    def test_bare_ip_does_not_connect_opaque_peers_without_a_serial(self):
        m = manager(N(sn=SN, address='zenoh://' + SN, device_type='DeviceType.WujiHand2'))
        with patch.object(discovery, 'DeviceRoute'), patch.object(discovery.time, 'monotonic', side_effect=[0, 4]):
            with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                discovery.connect_discovered(m, IP, use_routes=True)
        m.connect.assert_not_called()

    def test_parallel_factory_candidates_still_need_selection_without_serial(self):
        left = ad()
        right = ad(7447, 'WH2KA00000000002')
        right.address = 'udp/192.168.1.111:7447'
        for ads in ([left, right], [right, left]):
            m = manager(*ads)
            with self.subTest(ads=ads), patch.object(discovery, 'DeviceRoute') as factory:
                with self.assertRaises(discovery.SelectionRequired) as result:
                    discovery.connect_discovered(m, use_routes=True)
                self.assertEqual({r['serial'] for r in result.exception.devices}, {left.sn, right.sn})
                self.assertEqual(factory.call_count, 4)
                self.assertEqual(factory.return_value.close.call_count, 4)
                m.connect.assert_not_called()

    def test_legacy_side_only_route_falls_back_only_if_open_failed(self):
        import zenoh_route
        for fail in ('open', 'identity'):
            primary, legacy = Mock(), Mock()
            legacy.find_serial.return_value = OLD
            m = manager(ad(7447, OLD), sn=OLD)
            with self.subTest(fail=fail), patch.object(zenoh_route, 'DeviceRoute', side_effect=[primary, legacy]) as factory:
                if fail == 'open':
                    primary.open.side_effect = RuntimeError('port unreachable')
                    _, route = zenoh_route.connect_managed_hand(m, IP, 'left')
                    self.assertIs(route, legacy)
                    self.assertEqual([c.args[0] for c in factory.call_args_list], [IP + ':50001', IP + ':7447'])
                    m.connect.assert_called_once_with(sn=OLD, device_name='wuji_hand_2')
                else:
                    primary.find_serial.side_effect = RuntimeError('multiple hand identities')
                    with self.assertRaisesRegex(RuntimeError, 'multiple'):
                        zenoh_route.connect_managed_hand(m, IP, 'left')
                    factory.assert_called_once()
                    m.connect.assert_not_called()
                primary.close.assert_called_once()

    def test_discovery_port_never_reaches_a_data_route(self):
        from console_agent import validate_command
        from calibration_address import network_address
        from calibration_transport import validate_glove_route
        from doctor import doctor_args
        for address in (IP + ':50000', IP + ':050000'):
            for check in (lambda: endpoint(address, 'left'), lambda: target_address(address),
                          lambda: validate_command(dict(name='connect', address=address)),
                          lambda: validate_command(dict(name='discover', address=address)),
                          lambda: network_address(address),
                          lambda: validate_glove_route(dict(source='official_discovery', serial='G', address=address), 'G'),
                          lambda: doctor_args(dict(mode='local', cli='custom'), 'diagnose', address=address)):
                with self.subTest(address=address, line=check.__code__.co_firstlineno), self.assertRaises(ValueError):
                    check()
        m = manager(ad(50000))
        with patch.object(discovery.time, 'monotonic', side_effect=[0, 4]):
            with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                discovery.connect_discovered(m, serial=SN, use_routes=False)
        m.connect.assert_not_called()

    def test_glove_pair_bare_ipv4_uses_only_current_matching_locator(self):
        from test_paired_hand_route_0292 import directory_row, CUSTOM
        import test_target_mapping_switch as fixture
        ip = CUSTOM.split(':')[0]
        for seen, requested, expected in ((100, ip, CUSTOM), (50, ip, ip), (100, IP, IP)):
            with self.subTest(seen=seen, requested=requested), fixture.TargetMappingSwitchTests().environment(False) as e:
                e.rows[-1] = directory_row(CUSTOM, seen=seen)
                e.service.start(e.command(address=requested))
                self.assertEqual(e.calls[-1]['address'], expected)


if __name__ == '__main__':
    unittest.main()

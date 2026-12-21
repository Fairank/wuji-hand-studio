"""Synthetic SDK advertisements through the shared inventory, without devices."""
from types import SimpleNamespace as N
from unittest.mock import Mock, patch
import sys
import unittest

import device_discovery as discovery
from device_inventory import build_inventory
from official_device_discovery import _sdk_rows

SN = 'WH2JE16000000001'
H1, H2, GLOVE = 'DeviceType.WujiHand', 'DeviceType.WujiHand2', 'DeviceType.WujiGlove'


def ad(kind, sn=SN, address='usb://fixture'):
    return N(sn=sn, address=address, device_type=kind)


class ConflictingAdvertisements(unittest.TestCase):
    def scan(self, *batches, include_gloves=True):
        manager = N(scan=Mock(side_effect=batches), connect=Mock())
        clock = N(monotonic=Mock(side_effect=[0.] + [.1] * len(batches) + [4.]), sleep=Mock())
        sdk = N(DeviceType=N(WujiGlove=GLOVE))
        with patch.dict(sys.modules, wuji_sdk=sdk), patch.object(discovery, 'time', clock), \
                patch.object(discovery, 'managed_wsl', return_value=False):
            rows = discovery.scan_only(manager, include_gloves=include_gloves)
        manager.connect.assert_not_called()
        return rows

    def check_conflict(self, *batches):
        rows = _sdk_rows(self.scan(*batches, [ad(H2, 'OTHER')]))
        for native in ([], [dict(sn=SN, device_type='wuji_hand_2', side='left')]):
            directory = build_inventory(viz=dict(devices=native, scanned_at=10,
                sdk_devices=rows, sdk_scanned_at=10), now=11)
            self.assertEqual([row['serial'] for row in directory['devices']], ['OTHER'])
            self.assertEqual([row['serial'] for row in directory['conflicts']], [SN])
            self.assertTrue(directory['devices'][0]['selectable'])
            self.assertFalse(directory['devices'][0]['identity_verified'])

    def test_conflict_survives_order_duplicate_and_late_repeat(self):
        for first, second in ((H1, H2), (H2, H1), (H2, GLOVE), (GLOVE, H2)):
            with self.subTest(first=first, second=second):
                self.check_conflict([ad(first), ad(second), ad(first)])
                self.check_conflict([ad(first)], [ad(second)], [ad(first)])
        self.check_conflict([ad(GLOVE), ad(H1), ad(H2)])
        self.assertEqual(self.scan([ad(H2)])[0]['generation'], 'hand2')

    def test_hand_only_lookup_and_legacy_scan_exclude_ambiguous_serial(self):
        for other in (H1, GLOVE):
            with self.subTest(other=other):
                rows = [ad(H2), ad(other), ad(H1, 'FIRST')]
                self.assertEqual([r['serial'] for r in discovery.candidates(rows)], ['FIRST'])
                self.assertEqual(self.scan([ad(H2)], [ad(other)], include_gloves=False), [])
                manager = N(scan=Mock(return_value=rows), connect=Mock())
                with patch.object(discovery, 'time', N(monotonic=Mock(side_effect=[0, 4]))):
                    with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                        discovery.connect_discovered(manager, serial=SN, use_routes=False)
                manager.connect.assert_not_called()

    def test_addresses_coalesce_without_promoting_missing_or_unknown_metadata(self):
        unknown = ad('DeviceType.Unknown', address='zenoh://' + SN)
        ads = [ad(H2), ad(H2, address='zenoh://' + SN), ad(GLOVE, 'G'),
               ad(GLOVE, 'G', address='udp/192.0.2.5:50001'), unknown,
               ad(H2, None), N(device_type=H2, address='usb://no-sn'),
               N(sn='NO-TYPE', address='usb://no-type')]
        rows = _sdk_rows(self.scan(ads))
        self.assertEqual([r['serial'] for r in rows], ['G', SN])
        self.assertEqual(self.scan([unknown]), [])
        self.assertEqual(discovery.candidates([unknown])[0]['generation'], 'hand2')
        self.assertEqual(discovery.candidates([ad(H2 + 'Extra')]), [])

    def test_one_connection_read_never_revives_conflicts_or_missing_targets(self):
        for routed in (False, True):
            sn = 'TARGET'
            conflict = [ad(H1, sn), ad(GLOVE, sn)]
            manager = N(scan=Mock(side_effect=[conflict, [ad(H1, sn)]]), connect=Mock())
            clock = N(monotonic=Mock(side_effect=[0, 4] if routed else [0, .1, 4]), sleep=Mock())
            with self.subTest(routed=routed), patch.object(discovery, 'time', clock), \
                    patch.object(discovery, 'DeviceRoute'):
                with self.assertRaises(discovery.HandUnavailableBeforeConnect):
                    discovery.connect_discovered(manager, serial=sn, use_routes=routed)
                manager.connect.assert_not_called()
                self.assertEqual(discovery.candidates([ad(H1, sn)])[0]['serial'], sn)

    def test_omitting_a_conflict_cannot_auto_connect_the_remaining_hand(self):
        manager = N(scan=Mock(return_value=[ad(H2), ad(GLOVE), ad(H1, 'OTHER')]), connect=Mock())
        with self.assertRaises(discovery.SelectionRequired) as result:
            discovery.connect_discovered(manager, use_routes=False)
        self.assertEqual([row['serial'] for row in result.exception.devices], ['OTHER'])
        manager.connect.assert_not_called()

    def test_connection_read_keeps_only_current_routes_and_serials(self):
        seen = {}
        discovery.candidates([ad(H2), ad(H1, 'OTHER')], seen=seen)
        rows = discovery.candidates([ad(H2, address='zenoh://' + SN)], seen=seen)
        self.assertEqual([(r['serial'], r['address']) for r in rows], [(SN, 'zenoh://' + SN)])

    def test_observations_are_frozen_before_the_next_sample(self):
        entry = ad(H1)
        def sample():
            yield [entry]
            entry.device_type = H2
            yield [entry]
        manager = N(scan=Mock(side_effect=sample()), connect=Mock())
        clock = N(monotonic=Mock(side_effect=[0, .1, .2, 4]), sleep=Mock())
        sdk = N(DeviceType=N(WujiGlove=GLOVE))
        with patch.dict(sys.modules, wuji_sdk=sdk), patch.object(discovery, 'time', clock), \
                patch.object(discovery, 'managed_wsl', return_value=False):
            rows = _sdk_rows(discovery.scan_only(manager, include_gloves=True))
        self.assertEqual({r['generation'] for r in rows}, {'hand1', 'hand2'})

    def test_only_unambiguous_typed_evidence_may_report_a_conflict(self):
        raw = self.scan([ad(H2), ad(GLOVE)])
        self.assertEqual(len(raw), 2)
        for bad in ([raw[0]], raw + [raw[1]], [dict(raw[0], serial='OTHER'), raw[1]],
                    [dict(raw[0], device_type='invalid', generation='unknown'), raw[1]],
                    [dict(raw[0], side='right', handedness='left'), raw[1]],
                    raw + [dict(serial='UNVERIFIED')]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _sdk_rows(bad)


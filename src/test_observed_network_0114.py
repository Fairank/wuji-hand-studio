"""Synthetic CLI results and Windows networking. No device, DNS or OS writes."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import device_network as net
from official_device_discovery import DiscoveryDeferred, DiscoveryCleanupUnconfirmed
from test_dock_route_recovery_0294 import NEW, STABLE, MAC, nic, entry

HOST = '192.168.2.101'


def advert(host=HOST, sn='WG1KTEST', kind='wuji_glove', age=0, **fields):
    now=datetime.fromtimestamp(int(time.time()-age),timezone.utc)
    return dict(dict(address='udp://'+host+':50001',sn=sn,device_type=kind,handedness='right',
                     transport='udp',status='unroutable',last_seen=now.isoformat()),**fields)


class DockTraffic(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.table=dict(ethernet=False,addresses=['192.168.1.52/24','192.168.2.50/24'],
                        interface_ids=[dict(index=2,id=STABLE),dict(index=3,id=NEW)],
                        interface_indices=[2,3],routes=[],persistent_routes=[])
        self.rows=[nic(STABLE,2),self.table]
        self.stopped=False
        self.idle=Mock()
        self.patch(patch.object(net.sys,'platform','win32'))
        self.patch(patch.object(net,'_setup',None))
        self.patch(patch.object(net,'_cache',None))
        self.patch(patch.dict('sys.modules',runtime_paths=SimpleNamespace(RESOURCE=self.root,DATA=self.root)))
        self.reader=self.patch(patch.object(net,'read_windows',side_effect=lambda:copy.deepcopy(self.rows)))
        self.apply=self.patch(patch.object(net,'_run_elevated_route_script',side_effect=self.success))
        self.probe=self.patch(patch('windows_ethernet.probe_observed',create=True,
                                    side_effect=lambda idx,src,dest:MAC if idx==self.winner else None))
        self.winner=2

    def patch(self,p):
        self.addCleanup(p.stop)
        return p.start()

    def recover(self, *rows, retry=False, revision=7):
        return net.recover_observed_routes(self.root,'a'*32,revision,lambda:self.stopped,
                                            self.idle,list(rows),retry=retry,link_scope=(4,5))

    def success(self,script,arguments):
        self.assertEqual(script.name,'network_observed.ps1')
        args=dict(zip(arguments[::2],arguments[1::2]))
        self.assertEqual(args['-ScanToken'],'a'*32)
        self.assertIn(int(args['-ValidUntil'])-int(time.time()),range(24,31))
        self.assertEqual(Path(args['-ScanMarker']),self.root/'session.json')
        dest=args['-DeviceAddress']
        choices=[x.split(',') for x in args['-Adapters'].split(';')]
        self.assertEqual(len({x[2] for x in choices}),len(choices))
        guid,index,source=next(option for option in choices if int(option[1])==self.winner)
        row=next(r for r in self.rows if r.get('index')==int(index))
        address=source+'/24'
        temporary=address not in row['addresses']
        if temporary:
            self.assertTrue(source.startswith(dest.rsplit('.',1)[0]+'.'))
            self.assertNotIn(address,self.table['addresses'])
            self.assertNotEqual(source,dest)
            self.assertIn(int(source.split('.')[-1]),range(50,100))
            row['addresses'].append(address)
            self.table['addresses'].append(address)
        prefix=None
        if len(choices)>1:
            prefix=dest+'/32'
            self.table['routes']=[entry(dest,int(index),'now-'+index)]
        result=dict(kind='observed-device-v1',boot='130945000000000000',gateway_changed=False,motors_started=False,
                    ok=True,device=dest,adapter=guid,interface_index=int(index),address=address,
                    mac=MAC,route=prefix,route_metric=5,route_instance='now-'+index if prefix else None,
                    persistent=False,temporary_address=address if temporary else None)
        Path(args['-ResultFile']).write_text(json.dumps(result))
        return result

    def two(self):
        self.rows.insert(1,nic(NEW,3))
        for i,actual in enumerate(self.rows[:-1],2):
            address=f'192.168.2.5{i}/24'
            actual['addresses'].append(address)
            self.table['addresses'].append(address)

    def test_real_case_add_secondary_only_then_rediscover(self):
        with self.assertRaises(DiscoveryDeferred):self.recover(advert())
        self.assertEqual(self.rows[0]['addresses'][0],'192.168.1.52/24')
        self.assertEqual(len(self.rows[0]['addresses']),2)
        self.assertIsNone(self.recover(advert(status=None),revision=8))
        self.apply.assert_called_once()

    def test_usb_hub_replacement_and_custom_hand_address(self):
        self.rows[0]=nic(NEW,3)
        self.winner=3
        with self.assertRaises(DiscoveryDeferred):
            self.recover(advert('192.168.8.73','WH2KTEST','wuji_hand_2',status=None))
        self.assertTrue(self.rows[0]['addresses'][-1].startswith('192.168.8.'))

    def test_conflicts_unknown_stale_bad_ip_and_discovery_ports_never_request_admin(self):
        for row in (advert(age=45),advert(age=-8),advert('192.168.2.0'),advert('192.168.1.255'),
                    advert('127.0.0.1'),advert('8.8.8.8'),advert(status='conflict'),
                    advert(transport='zenoh'),advert(serial='other'),advert(kind='switch'),
                    advert(generation='hand1'),advert('192.168.1.68','WH2KTEST','wuji_hand_2',generation='hand1'),
                    advert(address='udp://192.168.2.101:50000'),advert(sn='WH2KTEST'),
                    advert(address='udp://192.168.2.101:50001;bad'),advert(last_seen=None)):
            self.recover(row,retry=True)
        for other in (advert(sn='WG1KOTHER'),advert('192.168.2.104'),advert(kind='invalid',sn='WH9')):
            self.assertTrue(self.recover(advert(),other,retry=True))
        self.apply.assert_not_called()

    def test_no_unrelated_network_or_address_conflict(self):
        for field,value in [('gateway',True),('addresses',['10.1.2.5/24']),('addresses',['192.168.1.52/16']),
                            ('addresses',[HOST+'/24']),('up',False),('ethernet',False)]:
            row=nic(STABLE,2)
            row[field]=value
            self.rows[0]=row
            self.recover(advert(),retry=True)
        self.rows[0]=nic(STABLE,2)
        self.table['addresses'].append(HOST+'/24')
        self.recover(advert(),retry=True)
        self.apply.assert_not_called()

    def test_two_docks_same_subnet_unique_route_then_swap_on_same_links(self):
        self.two()
        with self.assertRaises(DiscoveryDeferred):self.recover(advert(status=None))
        self.assertEqual(self.table['routes'][0]['index'],2)
        self.assertIsNone(self.recover(advert(status=None)))
        self.winner=3
        with self.assertRaises(DiscoveryDeferred):self.recover(advert(status=None),retry=True)
        self.assertIn('-PreviousReceiptPath',self.apply.call_args.args[1])
        self.assertEqual(self.table['routes'][0]['index'],3)

    def test_equal_responses_and_unowned_routes_preserved(self):
        self.two()
        self.probe.side_effect=None
        self.probe.return_value=MAC
        self.assertTrue(self.recover(advert()))
        self.probe.side_effect=lambda i,s,h:MAC if i==2 else None
        for store in ('routes','persistent_routes'):
            self.table[store]=[entry(HOST,3,'operator')]
            self.assertTrue(self.recover(advert(),retry=True))
            self.table[store]=[]
        self.apply.assert_not_called()

    def test_other_protocol_or_prior_decline_cannot_block_new_device(self):
        self.apply.side_effect=OSError('declined')
        self.assertTrue(self.recover(advert()))
        self.apply.side_effect=self.success
        other=advert('192.168.4.101','WG1KNEW')
        with self.assertRaises(DiscoveryDeferred):
            self.recover(advert(),advert('192.168.1.110','WH2JTEST','wuji_hand_2',transport='zenoh'),other)
        self.assertEqual(self.apply.call_count,2)
        self.assertIn('192.168.4.101',self.apply.call_args.args[1])

    def test_invalid_receipt_does_not_confirm_change(self):
        def tamper(script,args):
            result=self.success(script,args)
            result['gateway_changed']=True
            Path(args[args.index('-ResultFile')+1]).write_text(json.dumps(result))
        self.apply.side_effect=tamper
        self.assertTrue(self.recover(advert()))

    def test_unreachable_same_subnet_device_does_not_prompt_for_more_addresses(self):
        self.rows[0]['addresses'].append('192.168.2.52/24')
        self.probe.side_effect=lambda *a:None
        self.assertTrue(self.recover(advert()))
        self.apply.assert_not_called()

    def test_target_address_never_taken_from_another_observation(self):
        with patch('observed_network.secrets.choice',side_effect=lambda pool:pool[0]):
            with self.assertRaises(DiscoveryDeferred):
                self.recover(advert(),advert('192.168.2.51','WH2KTEST','wuji_hand_2',transport='zenoh'))
        self.assertNotIn('192.168.2.51/24',self.rows[0]['addresses'])

    def test_one_rejection_not_reprompted_until_retry_or_different_device(self):
        self.apply.side_effect=OSError('declined')
        for _ in range(2):self.assertTrue(self.recover(advert()))
        self.assertEqual(self.apply.call_count,1)
        self.recover(advert(),retry=True)
        self.recover(advert(sn='WG1KSECOND'))
        self.assertEqual(self.apply.call_count,3)

    def test_cancellation_unknown_exit_and_invalid_receipt(self):
        self.stopped=True
        self.assertIsNone(self.recover(advert()))
        self.apply.assert_not_called()
        self.stopped=False
        self.apply.side_effect=lambda *a:None
        self.assertTrue(self.recover(advert()))
        self.apply.side_effect=DiscoveryCleanupUnconfirmed('unconfirmed',owned=object())
        with self.assertRaises(DiscoveryCleanupUnconfirmed):self.recover(advert(),retry=True)

    def test_fresh_host_bound_to_wrong_port_is_never_accepted(self):
        def changed(*args):
            self.success(*args)
            self.table['interface_ids'][0]['id']=NEW
        self.apply.side_effect=changed
        self.assertTrue(self.recover(advert()))
        self.assertGreaterEqual(self.idle.call_count,2)

if __name__=='__main__':unittest.main()

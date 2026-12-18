"""Windows discovery through isolated Ethernet, scan and route substitutes."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import device_network as network
from test_dock_route_recovery_0294 import HAND, GLOVE, MAC, NEW, STABLE, entry, nic


class MultipleDocks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.blank=nic(STABLE,2)
        self.hand=nic(NEW,3)
        self.table=dict(ethernet=False,addresses=['192.168.1.52/24','192.168.1.53/24'],
                        interface_ids=[dict(index=2,id=STABLE),dict(index=3,id=NEW)],
                        interface_indices=[2,3],routes=[entry(GLOVE,2,'glove-active')],
                        persistent_routes=[entry(GLOVE,2,'glove-saved')])
        self.rows=[self.blank,self.hand,self.table]
        self.cancelled=False
        self.probe=Mock(side_effect=lambda index,source,host:MAC if index==3 and host==HAND else None)
        self.apply=Mock(side_effect=self.commit)
        self.reader=Mock(side_effect=lambda:copy.deepcopy(self.rows))
        for p in (patch.dict('sys.modules',runtime_paths=SimpleNamespace(DATA=self.root)),
                  patch.object(network.sys,'platform','win32'),patch.object(network,'_dock_recovery',None),
                  patch.object(network,'_setup',None),patch.object(network,'_cache',None),
                  patch.object(network,'read_windows',self.reader),patch('windows_ethernet.probe_ipv4',self.probe),
                  patch.object(network,'_apply_dock_route',self.apply)):
            p.start()
            self.addCleanup(p.stop)

    def scan(self,retry=True,revision=1):
        return network.recover_dock_routes(self.root,'a'*32,revision,lambda:self.cancelled,Mock(),
                                           retry=retry,link_scope=((STABLE,2,1),(NEW,3,1)))

    def commit(self,plan,folder,token):
        self.assertEqual((folder,token),(self.root,'a'*32))
        self.assertEqual((plan['new_guid'],plan['new_index'],plan['prefix']),(NEW,3,HAND+'/32'))
        for store in ['routes','persistent_routes']:
            if not any(r['prefix']==HAND+'/32' for r in self.table[store]):
                self.table[store].append(entry(HAND,3,'hand-'+store))
        result=dict(ok=True,adapter=NEW,interface_index=3,route=HAND+'/32')
        if plan.get('host_address'):
            result['temporary_address']=plan['host_address']+'/24'
            self.hand['addresses']=[result['temporary_address']]
        return result

    def test_explicit_find_distinguishes_matching_subnets_and_preserves_glove(self):
        self.scan(False)
        self.apply.assert_not_called()
        self.probe.assert_not_called()
        self.assertIsNone(self.scan())
        self.apply.assert_called_once()
        self.assertEqual(self.apply.call_args.args[0]['mac'],MAC)
        self.assertEqual({(c.args[0],c.args[1]) for c in self.probe.call_args_list if c.args[2]==HAND},
                         {(2,'192.168.1.52'),(3,'192.168.1.53')})
        self.rows.reverse()
        self.scan()
        self.apply.assert_called_once()
        self.assertEqual(network.analyse(self.rows,side='right')['adapter']['id'],NEW)
        self.assertEqual(network.analyse(self.rows,target='glove_right')['adapter']['id'],STABLE)

    def test_ambiguous_responders_never_choose_a_port_even_when_order_changes(self):
        self.probe.side_effect=lambda index,source,host:MAC if host==HAND else None
        for _ in range(2):
            self.assertTrue(self.scan())
            self.rows.reverse()
        self.apply.assert_not_called()

    def test_live_docks_with_swapped_cables_report_actual_ports_without_writing(self):
        for store in ('routes','persistent_routes'):
            self.table[store].append(entry(HAND,3,'hand-'+store))
        self.probe.side_effect=lambda index,source,host:MAC if (host,index) in ((HAND,2),(GLOVE,3)) else None
        original=copy.deepcopy(self.rows)
        self.assertIsNone(self.scan(False))
        self.probe.assert_not_called()
        for _ in range(2):
            notice=self.scan()
            self.assertIn(HAND,notice or '')
            self.assertIn('3',notice)
            self.assertIn('2',notice)
            self.assertIn(GLOVE,notice)
            self.rows.reverse()
        self.assertEqual(self.rows,original)
        self.apply.assert_not_called()
        self.probe.side_effect=lambda index,source,host:MAC if (host,index) in ((HAND,3),(GLOVE,2)) else None
        self.assertIsNone(self.scan())

    def test_later_success_cannot_hide_earlier_route_failure(self):
        left='192.168.1.110'
        self.probe.side_effect=lambda index,source,host:(
            '02-AA-BB-CC-DD-FF' if (host,index)==(left,2) else MAC if (host,index)==(HAND,3) else None)
        self.apply.side_effect=lambda plan,*args:dict(ok=False) if plan['new_index']==2 else self.commit(plan,*args)
        notice=self.scan()
        self.assertEqual(self.apply.call_count,2)
        self.assertEqual(network.analyse(self.rows,side='right')['adapter']['id'],NEW)
        self.assertIn('retry',notice or '')
        self.assertIn(left,notice)
        self.assertEqual(self.scan(False),notice)
        self.apply.side_effect=self.commit
        self.probe.side_effect=lambda index,source,host:MAC if (host,index)==(HAND,3) else None
        self.assertIsNone(self.scan())

    def test_freshly_planned_hand_is_not_also_assigned_to_an_extra_blank_port(self):
        self.rows.insert(0,dict(nic('dddddddd-4444-4444-8444-444444444444',4),addresses=[]))
        plans=network.dock_recovery_plans(self.rows,self.root,explicit=True)
        self.assertEqual(plans[0]['prefix'],HAND+'/32')
        self.assertFalse(any(HAND in plan.get('candidate_addresses',[]) for plan in plans))

    def test_manual_request_rechecks_index_and_kind_before_elevation(self):
        import os
        launch=Mock()
        runtime=SimpleNamespace(DATA=self.root,RESOURCE=Path(network.__file__).parent)
        fake=SimpleNamespace(TOPOLOGY=SimpleNamespace(read=lambda:7))
        with patch.dict('sys.modules',windows_ethernet=fake,runtime_paths=runtime), \
                patch.dict(os.environ,WUJI_OFFICIAL_CLI_DATA=str(self.root/'cli')), \
                patch('cli_coordination.identity',return_value='123456789012345678'), \
                patch.object(network,'_run_elevated_route_script',launch):
            for index,kind in ((2,'route'),(3,'address'),(None,'route'),(3,None),(True,'route'),(3.0,'route'),(3,[])):
                with self.subTest(index=index,kind=kind),self.assertRaises(ValueError):
                    network.configure(NEW,side='right',expected_index=index,expected_setup_kind=kind)
            self.hand['addresses']=['169.254.1.3/16']
            with self.assertRaises(ValueError):
                network.configure(NEW,side='right',expected_index=3,expected_setup_kind='route')
            launch.assert_not_called()
            self.assertFalse((self.root/'network').exists())
            network.configure(NEW,side='right',expected_index=3,expected_setup_kind='address')
            launch.assert_called_once()
            args=' '.join(launch.call_args.args[1])
            self.assertIn('-ExpectedInterfaceIndex 3',args)
            self.assertIn('-HostAddress',args)
            self.assertNotIn('-DeviceAddress',args)

    def test_failed_probe_gateway_local_ownership_and_reused_index_never_write(self):
        for case in ('error','gateway','local','reused','cancel'):
            with self.subTest(case=case):
                self.hand['gateway']=case=='gateway'
                self.table['addresses']=[HAND+'/24'] if case=='local' else []
                self.table['interface_ids'][1]['id']=STABLE if case=='reused' else NEW
                def detect(index,source,host):
                    if case=='error' and index==2:raise OSError('interrupted')
                    if case=='cancel':self.cancelled=True
                    return MAC if index==3 and host==HAND else None
                self.probe.side_effect=detect
                self.scan()
                self.apply.assert_not_called()

    def test_address_change_with_same_link_indices_invalidates_negative_cache(self):
        self.scan(False)
        self.scan(False)
        self.assertEqual(self.reader.call_count,1)
        self.hand['addresses']=['192.168.1.68/24']
        self.scan(False,2)
        self.assertEqual(self.reader.call_count,2)

    def test_declined_find_cannot_retry_on_its_own_or_claim_success_on_reused_index(self):
        self.apply.side_effect=lambda *_:dict(ok=False)
        self.assertTrue(self.scan())
        self.scan(False)
        self.apply.assert_called_once()
        def replaced(*args):
            result=self.commit(*args)
            self.hand['id']=STABLE
            self.table['interface_ids'][1]['id']=STABLE
            return result
        self.apply.side_effect=replaced
        self.assertTrue(self.scan())
        self.assertEqual(self.apply.call_count,2)

    def test_a_second_network_on_the_answering_port_is_never_configured(self):
        self.hand['addresses'].append('10.11.12.13/24')
        self.scan()
        self.apply.assert_not_called()

    def test_matching_both_hand_addresses_with_one_mac_is_not_unique(self):
        self.probe.side_effect=lambda index,*args:MAC if index==3 else None
        self.assertTrue(self.scan())
        self.apply.assert_not_called()

    def test_multiple_blank_ports_need_selection_unless_receipt_matches_exactly(self):
        for nic_row in (self.blank,self.hand):
            nic_row['addresses']=['169.254.1.5/16']
        self.assertTrue(self.scan())
        self.apply.assert_not_called()
        records=self.root/'network'
        records.mkdir()
        receipt=records/('setup-'+'a'*32+'.json')
        receipt.write_text(json.dumps(dict(ok=True,persistent=True,adapter=NEW,interface_index=3,
            route=HAND+'/32',route_metric=5,route_instance='hand-saved',temporary_address='192.168.1.53/24')))
        self.table['persistent_routes'].append(entry(HAND,3,'different'))
        self.scan()
        self.apply.assert_not_called()
        self.table['persistent_routes'][-1]['instance_id']='hand-saved'
        self.rows.reverse()
        self.scan()
        self.apply.assert_called_once()
        self.assertTrue(self.apply.call_args.args[0]['restore_address'])
        self.assertEqual(self.blank['addresses'],['169.254.1.5/16'])


if __name__=='__main__':unittest.main()

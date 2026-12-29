"""Synthetic settings and real owner paths. No SDK, sockets or actuators."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import agent_bootstrap
import controller_launch
from mit_control import configure_control, motion_settings
import motion_parameters
from parameter_file import parse_parameters, render_parameters
from parameter_store import ParameterStore, digest
import test_glove_motion_0106 as gloves
import test_hardware_torque_0106 as torque
import test_mit_control_0106 as mit
import test_parameter_sync_transaction_0280 as sync

KEYS=('MIT_V2_KP','MIT_V2_KD')
DEFAULTS=dict(zip(KEYS,(1.,.02)))
CUSTOM=dict(zip(KEYS,(.531234,.01345)))
SOURCE=Path(__file__).with_name('motion_parameters.py').read_text(encoding='utf-8')
LEGACY='\n'.join(line for line in SOURCE.splitlines() if not line.startswith(KEYS))+'\n# keep annotation\n'


class GainStorage(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'motion_parameters.py'
        self.path.write_text(LEGACY,encoding='utf-8')
        self.store=ParameterStore(self.path)

    def test_legacy_read_does_not_modify_disk_and_first_save_migrates_fully(self):
        raw=self.path.read_bytes()
        before=self.store.snapshot()
        self.assertEqual({k:before['values'][k] for k in KEYS},DEFAULTS)
        self.assertEqual(raw,self.path.read_bytes())
        self.assertEqual(digest(LEGACY),before['revision'])
        values=dict(before['values'],**CUSTOM)
        plan=self.store.prepare(values,before['revision'])
        self.assertEqual(raw,self.path.read_bytes())
        after=self.store.save(values,before['revision'])
        self.assertEqual(after['values'],values)
        self.assertEqual(after['revision'],digest(plan))
        self.assertNotEqual(after['revision'],before['revision'])
        self.assertIn('# keep annotation',plan)
        self.assertEqual(self.store.source(),plan)
        self.assertEqual(parse_parameters(plan),values)
        with self.assertRaises(ValueError):self.store.save(before['values'],before['revision'])
        with self.assertRaises(ValueError):self.store.save(parse_parameters(LEGACY),after['revision'])
        self.assertEqual(self.store.source(),plan)

    def test_individual_bounds_are_physical_and_fine_grained(self):
        data=self.store.snapshot()
        fields={row['key']:row for row in data['fields']}
        for key,lo,hi,step,unit in (('MIT_V2_KP',.01,1.,.01,'N·m/rad'),('MIT_V2_KD',.001,.02,.001,'N·m·s/rad')):
            self.assertEqual(tuple(fields[key][k] for k in ('min','max','step','unit','initial')),(lo,hi,step,unit,hi))
            for value in (lo,hi,CUSTOM[key]):
                settings=dict(data['values'],**{key:value})
                self.assertEqual(parse_parameters(render_parameters(LEGACY,settings)),settings)
            for value in (lo-.000001,hi+.000001,True,False,0,-.1,float('inf'),float('nan'),None,{},'0.02',10**500):
                with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                    self.store.save(dict(data['values'],**{key:value}),data['revision'])
            with self.assertRaises(ValueError):parse_parameters(LEGACY+key+' = 0.01\n')
        self.assertEqual(self.store.source(),LEGACY)
        self.assertFalse(self.store.history.exists())

    def test_per_worker_json_cannot_inject_fields_or_override_a_duplicate(self):
        data=self.store.snapshot()
        with patch.object(controller_launch,'DATA',self.path.parent),patch.object(controller_launch,'initialize'),patch.dict(sys.modules):
            agent_bootstrap.install_parameters(json.dumps(parse_parameters(LEGACY)))
            self.assertEqual(tuple(getattr(sys.modules['motion_parameters'],k) for k in KEYS),(1.,.02))
            for invalid in ('{"KP": 0,'+json.dumps(data['values'])[1:],
                            json.dumps(dict(data['values'],**{'#':1})),
                            json.dumps(dict(data['values'],MIT_V2_KP=True))):
                with self.assertRaises(ValueError):agent_bootstrap.install_parameters(invalid)
            self.store.save(dict(data['values'],**CUSTOM),data['revision'])
            raw=controller_launch.parameter_environment().split('=',1)[1]
            agent_bootstrap.install_parameters(raw)
            snapshot=motion_settings('MitV2')
            self.assertEqual((snapshot['kp'],snapshot['kd']),tuple(CUSTOM.values()))
            saved=self.store.snapshot()
            self.store.save(dict(saved['values'],**DEFAULTS),saved['revision'])
            self.assertEqual(motion_settings('MitV2'),snapshot)
            agent_bootstrap.install_parameters(controller_launch.parameter_environment().split('=',1)[1])
            self.assertEqual(motion_settings('MitV2')['kp'],1.)

    def test_transaction_reconnects_same_read_only_identity_and_rejects_stale_receipt(self):
        fixture=sync.ParameterSyncTransactionTests()
        with fixture.environment() as env:
            env.draft.update(CUSTOM)
            command=fixture.command(env)
            before=env.c.generation
            env.c.action(command)
            self.assertGreater(env.c.generation,before)
            self.assertEqual(env.new.loaded,env.draft)
            self.assertEqual(env.c.parameters.sync_status['revision'],env.c.parameters.snapshot()['revision'])
            with self.assertRaises(ValueError):env.c.action(command)
            self.assertEqual(len(env.transfers),1)

    def test_invalid_receipt_is_not_equal_to_numeric_default(self):
        fixture=sync.ParameterSyncTransactionTests()
        with fixture.environment() as env:
            emit=env.new.emit
            def malformed(event):
                if event['type']=='state':
                    event['hardware']['commissioning_policy']['editable_parameters']['MIT_V2_KP']=True
                emit(event)
            with patch.object(env.new,'emit',side_effect=malformed):
                with self.assertRaises(ValueError):env.c.action(fixture.command(env))
            self.assertEqual(env.c.parameters.sync_status['reconnect_state'],'failed')
            self.assertIs(env.c.state['hardware'].get('active'),False)


class GuidedGains(unittest.TestCase):
    def setUp(self):
        clock=patch('hardware_showcase.time',wraps=time)
        clock.start().monotonic.return_value=1.
        self.addCleanup(clock.stop)

    def test_trial_probe_group_and_status_use_only_session_gains(self):
        with patch.multiple(motion_parameters,create=True,**CUSTOM),patch('group_hardware.clock_id',return_value='synthetic'):
            for action in ('trial','probe','pair_wave_left','pair_wave_right'):
                owner=torque.TorqueControlTests()
                owner.setUp()
                self.addCleanup(owner.doCleanups)
                cmd=dict(owner.probe if action=='probe' else owner.command)
                if action.startswith('pair_wave_'):
                    cmd.update(action=action,group_sync={'token':'b'*32})
                side='right' if action.endswith('_right') else 'left'
                with patch('device_profiles.controller_profile',return_value=dict(side=side,generation='hand2',id='hand2_'+side)):
                    owner.begin(cmd)
                try:
                    self.assertEqual(owner.hand.params,tuple(CUSTOM.values()))
                    self.assertEqual(owner.hand.cap,.08)
                    policy=owner.d.status()['commissioning_policy']
                    self.assertEqual((policy['kp'],policy['kd']),owner.hand.params)
                    self.assertNotIn('current_limit_A',policy)
                    self.assertEqual(policy['editable_parameters']['MIT_V2_KD'],CUSTOM['MIT_V2_KD'])
                    self.assertEqual(policy['gains_basis'],'user_configuration')
                finally:owner.d.stop('synthetic')

    def test_follow_keeps_independent_gains_and_does_not_change_mit(self):
        fixture=gloves.GloveMotionModes()
        with patch.multiple(motion_parameters,create=True,**CUSTOM):
            for code,mode,expected in ((5,'mit_v2',tuple(CUSTOM.values())),(1,'mit',(motion_parameters.KP,motion_parameters.KD))):
                hand,source,driver=fixture.driver(code)
                fixture.start(driver,mode)
                try:
                    self.assertEqual(hand.params,expected)
                    if code==5:self.assertEqual(hand.cap,.08)
                    self.assertEqual(driver.status()['commissioning_policy']['kp'],expected[0])
                finally:driver.stop('synthetic')

    def test_reject_tampered_or_stale_values_and_read_back_all_twenty_before_enable(self):
        prior=motion_settings('MitV2')
        hand=mit.fixture()
        with patch.multiple(motion_parameters,create=True,**CUSTOM):
            with self.assertRaises(ValueError):configure_control(hand,prior)
            self.assertFalse(hand.events)
            settings=motion_settings('MitV2')
            for changed in (dict(current_limit_A=.08),dict(kd=.01),dict(kp=True),dict(torque_limit_Nm=.081),
                            dict(MIT_V2_KP=1.),dict(KP=.01),dict(mit_v2_kd=.02)):
                with self.assertRaises(ValueError):configure_control(hand,dict(settings,**changed))
            self.assertFalse(hand.events)
            configure_control(hand,settings)
            self.assertIn(('gains',tuple(CUSTOM.values())),hand.events)
            self.assertEqual(len(hand.mit_params().get()),20)
            hand.mit_params().get.side_effect=lambda:[mit.N(kp=settings['kp'],kd=settings['kd'])]*19+[mit.N(kp=settings['kp'],kd=.02)]
            with self.assertRaises(ValueError):configure_control(hand,settings)

    def test_corrupt_loaded_pair_rejected_without_changing_mit(self):
        for key in KEYS:
            for value in (0,True,None,float('inf'),float('nan'),2,'1.0'):
                with patch.object(motion_parameters,key,value,create=True):
                    with self.assertRaises(ValueError):motion_settings('MitV2')
                    self.assertEqual(motion_settings('Mit')['kp'],motion_parameters.KP)

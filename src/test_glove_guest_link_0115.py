"""Session-bound glove transport checks. No hardware, sockets or subprocesses."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
import glove_guest_link as guest
import glove_discovery
from managed_runtime import WslController


class GloveGuestTests(unittest.TestCase):
    serial='WG_FIXTURE'
    address='192.168.9.106:50001'
    key='a'*32

    def route(self):
        return dict(serial=self.serial,address=self.address,source='official_discovery')

    def setting(self):
        return '|'.join([self.serial,self.address,self.key])

    def test_route_is_session_specific_and_does_not_replace_identity(self):
        manager=Mock()
        manager.connect.return_value.serial_number=self.serial
        row=dict(self.route(),source='official_address')
        with patch.dict(os.environ,WUJI_GLOVE_LINK=self.setting()),patch.object(guest,'local_endpoint',return_value='127.0.0.1:43812') as destination:
            self.assertIs(glove_discovery.connect_glove(manager,row),manager.connect.return_value)
            destination.assert_called_once_with(self.setting(),self.serial,self.address)
            manager.connect.assert_called_once_with(address='127.0.0.1:43812',device_name='studio_glove')
            manager.connect.return_value.serial_number='WG_WRONG'
            with self.assertRaisesRegex(ValueError,'identity changed'):glove_discovery.connect_glove(manager,row)
            manager.connect.return_value.disconnect.assert_called_once()
            destination.reset_mock()
            with self.assertRaises(ValueError):glove_discovery.connect_glove(manager,dict(row,address='127.0.0.1:44444'))
            destination.assert_not_called()

    def test_invalid_route_does_not_create_local_socket(self):
        with patch.object(guest.sys,'platform','linux'),patch.object(guest.socket,'socket') as socket:
            for bad in (self.setting()+'|other',self.setting().replace(self.serial,'OTHER'),
                        self.setting().replace(':50001',':55555'),self.setting()[:-1],self.setting()+'x'):
                with self.subTest(value=bad),self.assertRaises(ValueError):
                    guest.local_endpoint(bad,self.serial,self.address)
            self.assertEqual(guest.local_endpoint('',self.serial,self.address),self.address)
            socket.assert_not_called()

    def test_owner_check_rejects_different_or_ambiguous_sockets(self):
        from unittest.mock import mock_open
        row=' 31: 0100007F:ABCD 00000000:0000 07 0:0 0:0 0 1000 0 42\n'
        with patch.object(guest.os,'listdir',return_value=['7']),patch.object(guest.os,'readlink',return_value='socket:[42]'):
            with patch('builtins.open',mock_open(read_data='header\n'+row)):
                self.assertTrue(guest._owned_port(23,0xabcd))
                self.assertFalse(guest._owned_port(23,0xabce))
            with patch('builtins.open',mock_open(read_data='header\n'+row*2)):
                self.assertFalse(guest._owned_port(23,0xabcd))
            with patch('builtins.open',mock_open(read_data='header\n'+row.replace('42','41'))):
                self.assertFalse(guest._owned_port(23,0xabcd))

    def test_controller_tears_down_link_after_transport_even_on_error(self):
        for fail in (False,True):
            client=object.__new__(WslController)
            client._glove_link=None;client.agent_command=['env','WUJI_GLOVE_LINK=','python']
            client.agent_directory='/fixture';client.process=None
            link=SimpleNamespace(setting=self.setting(),close=Mock(return_value=not fail))
            with patch('glove_windows_link.WindowsGloveLink',return_value=link),patch('local_controller.LocalController.close'):
                client.prepare_glove_link(self.route())
                self.assertEqual(client.agent_command[1],'WUJI_GLOVE_LINK='+self.setting())
                with self.assertRaises(ValueError):client.prepare_glove_link(self.route())
                if fail:
                    with self.assertRaisesRegex(ValueError,'cleanup'):client.close()
                else:client.close()
                link.close.assert_called_once()

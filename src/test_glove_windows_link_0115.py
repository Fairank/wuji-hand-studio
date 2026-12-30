"""Isolated Windows link tests: no actual sockets, pipes, processes or devices."""
from collections import deque
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

import glove_windows_link as link

DIRECTORY = '/opt/hand-workbench/code/0123456789abcdef'
ROUTE = dict(source='official_discovery', serial='WG1KTEST', address='udp://192.168.8.201:53321')
NIC = ('port', 7, 1, (('192.168.8.51', 24, 4),))


class Input:
    def __init__(self):
        self.data = bytearray()
        self.closed = threading.Event()
        self.sent = threading.Event()

    def write(self, data):
        if self.closed.is_set():
            raise BrokenPipeError
        n = min(len(data), 3)
        self.data.extend(data[:n])
        if len(self.data) >= 40:
            self.sent.set()
        return n

    def close(self):
        self.closed.set()


class Output:
    def __init__(self, data, end):
        self.data = deque(data)
        self.end = end

    def read(self, size):
        while not self.data:
            if self.end.wait(.005):
                return b''
        return bytes([self.data.popleft()])

    def close(self):
        self.end.set()


class Process:
    def __init__(self, data=b'READY\n', stubborn=False):
        self.stdin = Input()
        self.stdout = Output(data, self.stdin.closed)
        self.stubborn = stubborn
        self.forced = False

    def poll(self):
        if self.forced or (self.stdin.closed.is_set() and not self.stubborn):
            return 0
        return None

    def wait(self, timeout=None):
        if self.poll() is None and not self.stubborn:
            self.stdin.closed.wait(timeout)
        if self.poll() is None:
            raise subprocess.TimeoutExpired('fake',timeout)
        return 0

    def terminate(self):
        self.forced = True
        self.stdin.closed.set()

    kill = terminate


class WindowsGloveLinkTests(unittest.TestCase):
    def setUp(self):
        self.sock = Mock()
        self.sent = threading.Event()
        self.closed = threading.Event()
        self.sock.getsockname.return_value = ('192.168.8.51', 41234)
        self.sock.send.side_effect = lambda payload: (self.sent.set(),len(payload))[1]
        self.sock.close.side_effect = self.closed.set

        def recv(_):
            if self.closed.wait(.03):
                raise OSError
            raise TimeoutError
        self.recv = recv
        self.sock.recv.side_effect = recv
        self.socket = self.enterContext(patch.object(link.socket,'socket',return_value=self.sock))
        self.process = Process()
        self.spawn = self.enterContext(patch.object(link.subprocess,'Popen',return_value=self.process))
        self.args = self.enterContext(patch.object(link.managed_runtime,'args',return_value=['controlled']))
        self.topology = self.enterContext(patch.object(link.windows_ethernet,'read_topology',return_value=(NIC,)))

    def start(self, route=ROUTE, directory=DIRECTORY):
        tunnel = link.WindowsGloveLink(route, directory)
        self.addCleanup(tunnel.close)
        return tunnel

    def test_both_directions_fragmented_pipes_and_repeated_close(self):
        self.process.stdout.data.extend(b'\x00\x04open')
        done = iter((b'hello',))
        self.sock.recv.side_effect = lambda n: next(done,None) or self.recv(n)
        tunnel = self.start()
        self.assertTrue(self.sent.wait(1))
        self.assertTrue(self.process.stdin.sent.wait(1))
        self.sock.connect.assert_called_once_with(('192.168.8.201',53321))
        self.sock.send.assert_called_once_with(b'open')
        self.args.assert_called_once_with(['/usr/bin/python3','-I','-B','-u',DIRECTORY+'/glove_guest_link.py'])
        setting = tunnel.setting
        self.assertRegex(setting, r'^WG1KTEST\|192\.168\.8\.201:53321\|[a-f0-9]{32}$')
        token = setting.split('|')[-1]
        self.assertEqual(self.process.stdin.data,token.encode()+b'\n\x00\x05hello')
        self.assertNotIn(token, str(self.spawn.call_args))
        self.assertTrue(tunnel.close())
        self.assertTrue(tunnel.close())
        self.assertTrue(self.closed.is_set())
        self.assertEqual(self.process.poll(),0)

    def test_unrelated_route_or_missing_local_cable_keeps_direct_mode(self):
        for nic in ((),(('p',7,0,NIC[3]),),(('p',7,1,(('192.168.8.51',16,4),)),),
                    (('p',7,1,(('192.168.8.51',24,2),)),)):
            self.topology.return_value = nic
            tunnel = self.start()
            self.assertIsNone(tunnel.setting)
            self.assertTrue(tunnel.close())
        self.assertIsNone(self.start(dict(ROUTE,address='10.1.1.201:50001')).setting)
        self.socket.assert_not_called()
        self.spawn.assert_not_called()

    def test_reject_non_glove_or_unverified_endpoints(self):
        for fields in (dict(source='manual'),dict(serial='WH2KTEST'),dict(serial='WG1|x'),
                       dict(address='192.168.8.201:50000'),dict(address='192.168.8.255:7447'),
                       dict(address='192.168.8.51:53321')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.start(dict(ROUTE,**fields))
        with self.assertRaises(ValueError):
            self.start(directory=DIRECTORY+'/../other')
        self.spawn.assert_not_called()

    def test_wrong_interface_never_gets_packets(self):
        self.sock.getsockname.return_value=('10.0.0.1',41100)
        with self.assertRaises((ValueError,OSError,RuntimeError)):
            self.start()
        self.assertTrue(self.closed.is_set())
        self.sock.send.assert_not_called()
        self.spawn.assert_not_called()

    def test_no_ready_or_broken_transport_aborts_both_sides(self):
        for data in (b'',b'NOPE!\n'):
            proc = Process(data,stubborn=True)
            self.spawn.return_value=proc
            with patch.object(link,'_READY_SECONDS',.05), self.assertRaises((RuntimeError,TimeoutError)):
                self.start()
            self.assertIsNotNone(proc.poll())
            self.assertTrue(proc.stdin.closed.is_set())
            self.assertTrue(self.closed.is_set())
        self.sock.send.assert_not_called()

    def test_oversize_and_terminal_input_are_rejected(self):
        for prefix in (b'\0\0',b'\xff\xff'):
            self.closed.clear()
            proc=Process()
            self.spawn.return_value=proc
            tunnel=self.start()
            proc.stdout.data.extend(prefix)
            self.assertTrue(self.closed.wait(1))
            self.assertTrue(tunnel.close())
            self.sock.send.assert_not_called()

    def test_blocked_writer_is_reaped_on_shutdown(self):
        proc=Process(stubborn=True)
        self.spawn.return_value=proc
        blocked=threading.Event()
        def write(data):
            if not proc.stdin.sent.is_set():
                proc.stdin.sent.set()
                return len(data)
            blocked.set()
            proc.stdin.closed.wait(2)
            raise BrokenPipeError
        proc.stdin.write=write
        self.sock.recv.side_effect=lambda _:b'pending'
        tunnel=self.start()
        self.assertTrue(blocked.wait(1))
        self.assertTrue(tunnel.close())
        self.assertTrue(proc.forced)
        self.assertTrue(all(not worker.is_alive() for worker in tunnel._threads))

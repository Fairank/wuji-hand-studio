"""A per-glove native UDP socket for the app's WSL SDK.

The SDK owns the device protocol. Only a connected socket to the exact
discovered endpoint and anonymous pipes to this link's helper are used.
"""
from ipaddress import IPv4Address
import re
import secrets
import socket
import subprocess
import threading

from calibration_transport import validate_glove_route
import managed_runtime
import windows_ethernet

_MAX_PACKET = 65507
_READY_SECONDS = 5


def _read(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size-len(data))
        if not chunk:
            raise EOFError
        data.extend(chunk)
    return bytes(data)


def _write(stream, data):
    remaining = memoryview(data)
    while remaining:
        n = stream.write(remaining)
        if not n:
            raise BrokenPipeError
        remaining = remaining[n:]


def _sources(host):
    target = IPv4Address(host).packed
    if target[:2] != b'\xc0\xa8':
        return set()
    if target[-1] in (0,255):
        raise ValueError('Invalid glove subnet endpoint')
    sources = set()
    for _, _, status, addresses in windows_ethernet.read_topology():
        for local, prefix, state in addresses:
            if local == host:
                raise ValueError('The glove address belongs to this computer')
            ip = IPv4Address(local).packed
            if (status == 1 and state == 4 and prefix == 24 and ip[:3] == target[:3]
                    and ip[-1] not in (0,255)):
                if local in sources:
                    raise ValueError('Ambiguous glove Ethernet address')
                sources.add(local)
    return sources


class WindowsGloveLink:
    def __init__(self, route, agent_directory):
        self.setting = None
        self._socket = self._process = None
        self._done = threading.Event()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._threads = []
        serial = route.get('serial') if isinstance(route,dict) else None
        address = validate_glove_route(route, serial)['address']
        if not serial.startswith('WG'):
            raise ValueError('Expected an official glove serial')
        host, port = address.split(':')
        sources = _sources(host)
        if not sources:
            return  # No native on-link socket. Keep the existing direct SDK path.
        if (not isinstance(agent_directory,str) or
                not re.fullmatch(r'/opt/hand-workbench/code/[a-f0-9]{16}',agent_directory)):
            raise ValueError('Invalid managed glove controller bundle')
        command = managed_runtime.args(['/usr/bin/python3','-I','-B','-u',
                                        agent_directory+'/glove_guest_link.py'])
        token = secrets.token_hex(16)
        try:
            sock = self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(.15)
            sock.connect((host, int(port)))
            if sock.getsockname()[0] not in sources:
                raise ValueError('Windows did not select a direct glove Ethernet path')
            proc = self._process = subprocess.Popen(
                command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                bufsize=0,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            for target, stream, args in ((self._to_guest,proc.stdin,(token,)),(self._to_glove,proc.stdout,())):
                worker = threading.Thread(target=self._run,args=(target,stream,*args),
                                          name='Wuji glove UDP link',daemon=True)
                worker.start()
                self._threads.append(worker)
            if not self._ready.wait(_READY_SECONDS) or self._done.is_set() or proc.poll() is not None:
                raise RuntimeError('手套数据通道未就绪 / Glove transport did not become ready')
            self.setting = serial+'|'+address+'|'+token
        except BaseException:
            if not self.close():
                raise RuntimeError('Glove transport cleanup is unconfirmed')
            raise

    def _to_guest(self, stream, token):
        _write(stream, token.encode('ascii')+b'\n')
        self._ready.wait()
        while not self._done.is_set():
            try:
                data = self._socket.recv(65535)
            except socket.timeout:
                continue
            if not 0 < len(data) <= _MAX_PACKET or self._done.is_set():
                return
            _write(stream, len(data).to_bytes(2,'big')+data)

    def _to_glove(self, stream):
        if _read(stream,6) != b'READY\n':
            return
        self._ready.set()
        while not self._done.is_set():
            size = int.from_bytes(_read(stream,2),'big')
            if not 0 < size <= _MAX_PACKET:
                return
            data = _read(stream,size)
            if self._done.is_set() or self._socket.send(data) != size:
                return

    def _run(self, target, stream, *args):
        try:
            target(stream,*args)
        except (OSError,EOFError,ValueError):
            pass  # A transport failure ends this exact link. Never redirect traffic.
        finally:
            self._stop()
            try:
                stream.close()
            finally:
                self._reap()

    def _stop(self):
        self._done.set()
        self._ready.set()
        if self._socket is not None:
            self._socket.close()

    def _reap(self):
        proc = self._process
        if proc is None:
            return True
        with self._lock:
            try:
                proc.wait(timeout=.6)
            except subprocess.TimeoutExpired:
                # A blocked pipe must not keep a helper or a reader alive.
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.5)
                except (OSError,subprocess.TimeoutExpired):
                    return False
            except OSError:
                return False
            return proc.poll() is not None

    def close(self):
        """Stop only this instance. Each worker closes its own unbuffered pipe."""
        self._stop()
        closed = self._reap()
        for worker in self._threads:
            worker.join(timeout=.5)
            if worker.is_alive():
                closed = False
        if self._process is not None:
            for stream in (self._process.stdin,self._process.stdout)[len(self._threads):]:
                stream.close()  # A thread failed to start.
        return closed

"""Private loopback hop for one Windows-selected glove in the managed guest.

The WSL NAT can replace the source with the first IP on a multi-address
adapter. The desktop owns the only network-facing socket. This helper has
no device address argument and never listens on an external interface.
"""
import os
import re
import selectors
import socket
import struct
import sys
import time


def _name(key):
    if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{32}',key):
        raise ValueError('Invalid private glove session')
    return '\0hand-workbench-glove-'+key


def local_endpoint(setting,serial,address):
    """Only the already-validated route for this session may use its link."""
    if not setting:return address
    fields=setting.split('|')
    if len(fields)!=3 or fields[:2]!=[serial,address] or not sys.platform.startswith('linux'):
        raise ValueError('手套连接已变化，请重新接入 / Glove connection changed, please reconnect')
    name=_name(fields[2])
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(4)
        client.connect(name)
        with client.makefile('rb') as reply:
            data=reply.readline(8)
        if not re.fullmatch(rb'[1-9][0-9]{3,4}\n',data) or not 7400<=int(data)<=65535:
            raise ValueError('Invalid local glove port')
        return '127.0.0.1:'+str(int(data))


def _owned_port(pid,port):
    # The first datagram has to originate in the SDK process that requested
    # this link, not another process guessing the local port. Then connect()
    # pins both directions to that exact pair for the lifetime of the link.
    sockets=set()
    try:
        folder=f'/proc/{pid}/fd'
        for entry in os.listdir(folder):
            try:sockets.add(os.readlink(folder+'/'+entry))
            except FileNotFoundError:continue
        with open('/proc/net/udp','r',encoding='ascii') as table:
            next(table,None)
            matches=[row[9] for row in map(str.split,table)
                     if len(row)>9 and row[1] in (f'0100007F:{port:04X}',f'00000000:{port:04X}')]
        return len(matches)==1 and 'socket:['+matches[0]+']' in sockets
    except OSError:return False


def _write(data):
    while data:
        written=os.write(1,data)
        if not written:raise EOFError
        data=data[written:]


def serve():
    key=sys.stdin.buffer.readline(34)
    if len(key)!=33 or key[-1:]!=b'\n':raise ValueError('Invalid startup')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener, \
            socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as link,selectors.DefaultSelector() as ready:
        listener.bind(_name(key[:-1].decode('ascii')))
        listener.listen(1)
        link.bind(('127.0.0.1',0))
        ready.register(listener,selectors.EVENT_READ)
        ready.register(0,selectors.EVENT_READ)
        _write(b'READY\n')
        pid=None;paired=False;pending=bytearray()
        deadline=time.monotonic()+180
        while True:
            events=ready.select(None if paired else max(0,deadline-time.monotonic()))
            if not events:return
            for item,_ in events:
                if item.fileobj is listener:
                    client,_=listener.accept()
                    with client:
                        pid,uid,_=struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                        if uid!=os.getuid() or pid<=0:raise ValueError('Unexpected glove owner')
                        ready.unregister(listener);listener.close()
                        ready.register(link,selectors.EVENT_READ)
                        client.sendall(str(link.getsockname()[1]).encode('ascii')+b'\n')
                elif item.fileobj is link:
                    data,peer=link.recvfrom(65535)
                    if not data:continue
                    if not paired:
                        if peer[0]!='127.0.0.1' or not _owned_port(pid,peer[1]):continue
                        link.connect(peer);paired=True
                    _write(struct.pack('!H',len(data))+data)
                else:
                    chunk=os.read(0,65536)
                    if not chunk:return
                    if not paired:return
                    pending.extend(chunk)
                    while len(pending)>=2:
                        size=struct.unpack_from('!H',pending)[0]
                        if not 0<size<=65507:return
                        if len(pending)<size+2:break
                        link.send(pending[2:2+size])
                        del pending[:2+size]


if __name__=='__main__':
    serve()

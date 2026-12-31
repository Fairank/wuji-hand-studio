"""Embed the original CLI viewer, without fabricating feedback or device state."""
import copy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from time import monotonic
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode

from cli_coordination import root_folder,gate,reserve,release,reservation,atomic,identity
from official_cli import cli_path
from official_device_discovery import use_native as native_network, use_mac_native


def _backend(config):
    if use_mac_native(config):return 'macos_native'
    return 'windows_native' if native_network(config) else 'linux_controller'


def _one_endpoint(device):
    """The Windows SDK omits the CLI udp:// prefix. Preserve the port."""
    addresses=device['addresses']
    if len(addresses)==1:return True
    if not addresses or device['kind']!='glove':return False
    from zenoh_route import strip_udp_prefix
    endpoints={strip_udp_prefix(address) for address in addresses}
    return len(endpoints)==1 and next(iter(endpoints)).endswith(':50001')


def _unique_fields(pairs):
    fields={}
    for key,value in pairs:
        if key in fields:raise ValueError('Duplicate Viewer record field')
        fields[key]=value
    return fields


def _connect_timeout(text,serial):
    """Match the single Windows 12.21 diagnostic, never a command suggestion alone."""
    if not text or len(text)>2048:return False
    try:report=json.loads(text,object_pairs_hook=_unique_fields)
    except (ValueError,RecursionError):return False
    return (report==dict(error=dict(code=4,kind='unavailable',reason='no_response',
        hint='wuji device check --sn '+serial,message='Connection timeout - please check: '
        '1) Device IP is reachable (same subnet) 2) Device static IP configuration 3) Firewall settings'))
        and type(report['error']['code']) is int)


def viewer_url(value,theme=None):
    if not isinstance(value,str) or len(value)>4096:raise ValueError('Invalid official viewer URL')
    parsed=urlsplit(value)
    if parsed.scheme!='http' or parsed.hostname not in {'localhost','127.0.0.1'} or parsed.username or parsed.password or parsed.fragment or not parsed.port or parsed.path not in {'','/'}:
        raise ValueError('Official viewer must use a loopback HTTP endpoint')
    pairs=parse_qsl(parsed.query,keep_blank_values=True);streams=[v for k,v in pairs if k=='url']
    if len(streams)!=1:raise ValueError('Official data endpoint missing')
    stream=urlsplit(streams[0])
    if stream.scheme!='rerun+http' or stream.hostname not in {'localhost','127.0.0.1'} or not stream.port or stream.username or stream.password or stream.path!='/proxy' or stream.query or stream.fragment:
        raise ValueError('Invalid official viewer data endpoint')
    if theme is not None:
        if theme not in {'light','dark'}:raise ValueError('Unsupported viewer theme')
        pairs=[(k,v) for k,v in pairs if k!='theme']+[('theme',theme)]
    return urlunsplit((parsed.scheme,parsed.netloc,parsed.path,urlencode(pairs),''))


def _viewer_selector(serial,version,route):
    """Recheck the same wired link in the worker immediately before CLI launch."""
    fallback=['--sn',serial]
    if (version!='2026.12.21' or not serial.startswith('WG1') or not isinstance(route,dict)
            or route.get('serial')!=serial or route.get('side') not in ('right','left')):
        return fallback
    from calibration_transport import validate_glove_route
    from glove_windows_link import _sources
    try:
        if not (0<=time.time()-route['seen']<8 and 0<=monotonic()-route['tick']<8):return fallback
        address=validate_glove_route(dict(source='official_discovery',serial=serial,address=route['address']),serial)['address']
        host,port=address.split(':')
        if (port=='50001' and route['address']=='udp://'+address and
                _sources(host)=={route['local']}):return ['--address',address]
    except (ValueError,TypeError,KeyError,OSError,AttributeError):pass
    return fallback


def native_worker_main(arguments):
    """Run the existing Ctrl+C transport only inside this exact Viewer job."""
    from native_calibration import _attach_pipes
    _attach_pipes()
    try:
        if len(arguments)!=2:raise ValueError('Invalid internal Viewer request')
        token,serial=arguments
        if not re.fullmatch('[0-9a-f]{32}',token) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial):
            raise ValueError('Invalid internal Viewer identity')
        from windows_process_job import current_in_named_job
        name='Local\\HandWorkbench-OfficialViz-'+token
        if not current_in_named_job(name):raise ValueError('Viewer worker is outside its private job')
        with gate():
            marker=reservation()
            if (marker.get('kind')!='viz' or marker.get('backend')!='windows_native'
                    or marker.get('token')!=token or marker.get('job_name')!=name or marker.get('serial')!=serial
                    or marker.get('start') is None or identity(marker.get('pid'))!=marker.get('start')):
                raise ValueError('Viewer ownership changed before launch')
            from native_cli import prepare
            component=prepare(strict=True)
            if component['version']!=marker.get('cli_version'):raise ValueError('Official CLI changed before Viewer launch')
        from native_jsonl_worker import run
        selector=_viewer_selector(serial,component['version'],marker.get('viewer_route'))
        if selector[0]=='--address':
            # This private pipe is distinct from the CLI's redirected stdout.
            # The parent's candidate alone cannot prove which selector ran.
            print(json.dumps(dict(type='direct',address=selector[1])),flush=True)
        return run([component['binary'],'viz',*selector,'--no-zero','--no-open','--jsonl'])
    except Exception as error:
        print(json.dumps(dict(type='error',message=str(error)[:700])),flush=True)
        return 1


class OfficialVisualization:
    def __init__(self,folder=None,idle_check=None,scan_check=None):
        self.folder=Path(folder or root_folder());self.idle_check=idle_check or (lambda:None)
        self.scan_check=scan_check
        self.before_discovery=None
        self.after_discovery=None
        self.supplement_scan=None
        self.host_supplement_scan=None
        self._controller_due=None
        self.lock=threading.RLock();self.process=None;self.thread=None;self.token=None;self.config=None
        self.native_job=None;self.native_stop=threading.Event();self.native_cancel_sent=False
        self.transport=None
        self._renderer_slot=None
        self._renderer_closing=False
        self.scan_cancel=threading.Event();self.scan_done=threading.Event();self.scan_done.set()
        self.scan_finished=threading.Event();self.scan_finished.set()
        self.scan_token=None;self.scan_job=None;self.scan_needs_close=False
        self.observation_config=None
        self._entry_observation=None
        self.observation_network=self.scan_network=None
        self._viewer_observation=None
        self._direct_session=self._released_glove=None
        self._release_for_calibration=False
        self._return_scope=threading.local()
        self._return_route=None
        self.scan_pauses=0
        self.state=dict(supported=sys.platform=='win32' or sys.platform.startswith('linux'),busy=False,active=False,phase='idle',device=None,devices=[],scanning=False,scan_cleanup_required=False,scanned_at=None,scan_completed_at=None,network_revision=None,sdk_devices=[],sdk_scanned_at=None,sdk_error=None,viewer_url=None,cli_version=None,error=None,logs=[],started_at=None,stream_freshness='not_reported',zero_on_start=False)
        self.state['network_notice']=None
        if sys.platform=='darwin':
            from bridge_config import load_config
            self.state['supported']=use_mac_native(load_config())

    def _network_revision(self,config,*,refresh=False):
        if not config or not native_network(config):return None
        from windows_ethernet import TOPOLOGY
        return TOPOLOGY.read(refresh=refresh)

    def _retire_directory(self,*,network_changed=False):
        self._entry_observation=None
        self._viewer_observation=None
        self._direct_session=self._released_glove=None
        self._controller_due=None
        if network_changed:
            # Passive controller observations can outlive a dock's interface.
            # Invalidate them once, without expiring a live device session.
            self.state['network_changed_at']=time.time()
        self.state.update(devices=[],scanned_at=None,sdk_devices=[],sdk_scanned_at=None,sdk_backend=None,
                          host_devices=[],host_scanned_at=None,
                          sdk_error=None,sdk_optional_unavailable=False,scan_completed_at=None,network_notice=None)
        self.observation_config=self.observation_network=None

    def _recheck_observations(self,*,refresh=False):
        if self.observation_network is not None:
            network=self._network_revision(self.observation_config,refresh=refresh)
            if network!=self.observation_network:
                self._retire_directory(network_changed=True)
                self.state['network_revision']=network

    def snapshot(self,theme=None):
        with self.lock:
            self._recheck_observations()
            row=copy.deepcopy(self.state)
        lease=reservation(self.folder)
        blocked=bool(lease) and lease.get('token')!=self.token
        scanned=row.get('scanned_at')
        row['devices_fresh']=type(scanned) in (int,float) and 0<=time.time()-scanned<=30 and not row.get('error')
        row['can_start']=row['supported'] and not row['busy'] and not row['active'] and not lease and row['devices_fresh']
        row['reserved']=bool(lease) and lease.get('kind')=='viz'
        # A session identifier is an exact ownership selector, not a CSRF or
        # permission token. Every handover rechecks its process/marker identity.
        row['session_id']=self.token
        row['blocked_reason']='另一个官方 CLI 会话尚未结束 / Another official CLI session is active' if blocked else None
        if row.get('viewer_url'):row['viewer_url']=viewer_url(row['viewer_url'],theme)
        return row

    def _set(self,**values):
        with self.lock:self.state.update(**values)

    def _log(self,message):
        with self.lock:self.state['logs']=(self.state['logs']+[str(message)[:1200]])[-60:]

    def _browser_url(self,value):
        from viewer_transport import ViewerTransport
        with self.lock:
            if self.transport is not None:
                if self.transport.source==value and self.transport.url:return self.transport.url
                if not self.transport.close():raise ValueError('Previous Viewer relay cleanup unconfirmed')
            self.transport=ViewerTransport(value)
            self.transport.open()
            self.state['loopback_forwarding']=self.transport.forwarded
            return self.transport.url

    def reserve_renderer(self,session,serial):
        """Pin one non-listening loopback port for the renderer's restrictive CSP."""
        from viewer_transport import BLOCKED
        with self.lock:
            if (self._renderer_closing or self.token!=session or self.state.get('phase')!='starting' or self.native_stop.is_set()
                    or self.state.get('backend')!='windows_native'
                    or (self.state.get('device') or {}).get('sn')!=serial):
                raise ValueError('Viewer no longer starting')
            if self._renderer_slot is None:
                slot=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
                try:
                    slot.set_inheritable(False)
                    if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                        slot.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                    slot.bind(('127.0.0.1',0))
                    if slot.getsockname()[1] in BLOCKED:raise ValueError('Unsupported browser port')
                    self._renderer_slot=slot
                except BaseException:
                    slot.close()
                    raise
            return self._renderer_slot.getsockname()[1]

    def activate_renderer(self,session,serial,side):
        """Only a verified running glove can supply the opaque local data stream."""
        from loopback_stream_relay import StreamRelay
        with self.lock:
            record=self.connection_record(serial,session)
            if (self._renderer_closing or record['cli_version']!='2026.12.21' or record['side']!=side
                    or self.native_stop.is_set() or self.state.get('backend')!='windows_native'
                    or self.state.get('error') or self._renderer_slot is None
                    or self.transport is None or self.transport.url!=self.state.get('viewer_url')):
                raise ValueError('Viewer identity changed')
            url=viewer_url(self.transport.url)
            stream=urlsplit(dict(parse_qsl(urlsplit(url).query))['url'])
            if not 1024<=stream.port<=65535:raise ValueError('Unexpected Viewer port')
            slot,self._renderer_slot=self._renderer_slot,None
            relay=StreamRelay(stream.port,reserved=slot)
            self.transport.relays.append(relay)
            self.state['loopback_forwarding']=True
            return relay.port

    def _close_transport(self):
        with self.lock:
            self._renderer_closing=True
            if self._renderer_slot is not None:
                try:self._renderer_slot.close()
                except OSError:return False
                self._renderer_slot=None
            if self.transport is None:return True
            try:closed=self.transport.close()
            except Exception as error:
                self._log('Viewer relay cleanup: '+str(error)[:400]);closed=False
            if closed:self.transport=None;self.state['loopback_forwarding']=False
            return closed

    def scan(self,*,supplement=False,retry_network=False):
        token=self._begin_scan()
        try:
            args=(token,True,True,retry_network) if retry_network else (token,True,True) if supplement else (token,True)
            threading.Thread(target=self._collect_scan,args=args,name='Official CLI device discovery',daemon=True).start()
        except Exception as error:
            self._set(devices=[],scanned_at=None,sdk_devices=[],sdk_scanned_at=None,sdk_backend=None,
                      host_devices=[],host_scanned_at=None,sdk_error=None,sdk_optional_unavailable=False,error=str(error)[:700])
            self._finish_scan(token)
            raise
        return self.snapshot()

    def check_scan(self):
        with self.lock:
            if self.scan_pauses:raise ValueError('设备更新中，查找已暂停 / Device update in progress; discovery is paused')
        (self.scan_check or self.idle_check)()

    @contextmanager
    def discovery_priority(self,timeout=50):
        """Yield only our finite discovery read to an explicit maintenance task."""
        deadline=time.monotonic()+timeout
        with gate(self.folder),self.lock:
            token=(self.scan_token if self.state.get('scanning') and not self.state.get('scan_cleanup_required')
                   and not self.state.get('error') else None)
            finished=self.scan_finished
            self.scan_pauses+=1
            self.scan_cancel.set()
        try:
            if token is not None:
                if not finished.wait(max(0.,deadline-time.monotonic())):
                    raise ValueError('设备查找尚未结束，请稍后重试 / Device discovery has not finished; retry shortly')
                self._stop_scan(expected_scan=token,cleanup_timeout=max(0.,deadline-time.monotonic()))
            if not self.scan_done.wait(max(0.,deadline-time.monotonic())):
                raise ValueError('设备查找尚未结束，请稍后重试 / Device discovery has not finished; retry shortly')
            yield
        finally:
            with self.lock:self.scan_pauses-=1

    def _begin_scan(self,inline=False):
        with gate(self.folder):
            with self.lock:
                if self.scan_pauses and not inline:raise ValueError('设备更新中，查找已暂停 / Device update in progress; discovery is paused')
                if self.state['busy'] or self.state['active'] or self.scan_token:raise ValueError('Official CLI session is busy')
            (self.scan_check or self.idle_check)()
            from bridge_config import load_config
            config=load_config()
            network=self._network_revision(config,refresh=True)
            token=reserve('scan',self.folder)
            with self.lock:
                last_network=self.state.get('network_revision')
                changed=last_network is not None and last_network!=network
                if changed or self.observation_config!=config or self.observation_network!=network:
                    self._retire_directory(network_changed=changed)
                self.scan_token=token;self.scan_job=None;self.scan_needs_close=False
                self.scan_network=network
                # Keep the last complete observations while refreshing. Their
                # original timestamps still expire; a refresh never renews them.
                self.state.update(busy=True,scanning=True,scan_cleanup_required=False,error=None,viewer_error=None,phase='idle',
                                  network_revision=network)
                self.scan_cancel.clear();self.scan_done.clear();self.scan_finished=threading.Event()
        return token

    def _finish_scan(self,token,*,observations=None,config=None,network_changed=False,entry_observed=None,yielded_entry=None):
        """Publish idle only after the exact discovery marker was released."""
        try:
            with gate(self.folder):
                with self.lock:
                    if self.scan_token!=token:raise ValueError('Device discovery owner changed')
                marker=reservation(self.folder)
                if marker and (marker.get('kind')!='scan' or marker.get('token')!=token):
                    raise ValueError('Device discovery owner changed')
                release(token,self.folder)
                if reservation(self.folder):raise ValueError('Device discovery ownership release is unconfirmed')
                with self.lock:
                    if (observations is not None or yielded_entry is not None) and self._network_revision(config,refresh=True)!=self.scan_network:
                        observations=None;network_changed=True
                    if network_changed:
                        self._retire_directory(network_changed=True)
                        self.state['network_revision']=self._network_revision(config)
                    if observations is not None:
                        self.state.update(copy.deepcopy(observations))
                        # Schedule from a committed observation only. Never extend
                        # the freshness timestamp of any device during a refresh.
                        if observations.get('sdk_backend')=='controller' or (
                                observations.get('sdk_backend')=='windows' and self._controller_due is None):
                            self._controller_due=monotonic()+30
                        elif observations.get('sdk_error'):
                            self._controller_due=0
                        self.observation_config=copy.deepcopy(config)
                        self.observation_network=self.scan_network
                        self._entry_observation=(observations['scanned_at'],entry_observed) if entry_observed is not None else None
                    elif (yielded_entry is not None and not network_changed and marker and marker.get('pid')==os.getpid()
                            and marker.get('start') and identity(os.getpid())==marker['start']
                            and self.scan_pauses and self.scan_cancel.is_set() and not self.scan_needs_close
                            and self.observation_network==self.scan_network and self.observation_config==config
                            and self.state.get('scanned_at')==yielded_entry[0] and self.state['devices']==yielded_entry[2]):
                        # Only the completed native read is reusable. Never
                        # renew either clock or claim a completed SDK scan.
                        self._entry_observation=self._viewer_observation=yielded_entry[:2]
                    self.scan_finished.set()
                    self.scan_token=None;self.scan_job=None;self.scan_needs_close=False
                    self.scan_network=None
                    self.state.update(busy=False,scanning=False,scan_cleanup_required=False,
                                      scan_completed_at=None if network_changed else time.time())
                self.scan_done.set()
            return True
        except Exception as error:
            with self.lock:
                if self.scan_token==token:
                    self.scan_finished.set()
                    self.state.update(busy=True,scanning=True,scan_cleanup_required=True,phase='error',
                        error='设备查找退出未确认，请重试结束查找 / Device discovery cleanup unconfirmed; retry Stop: '+str(error)[:400])
            return False

    def _prefer_host(self,devices,now):
        """Under lock. Keep using the controller while it supplies unique identities."""
        if self._controller_due is not None and monotonic()>=self._controller_due:return False
        if self.state.get('sdk_backend')!='controller' or not self.state.get('sdk_devices'):return True
        from device_inventory import normalize_devices
        try:
            def identities(rows,source):
                result=normalize_devices(rows,source=source,observed_at=now,now=now)
                if result['conflicts'] or result['rejected']:raise ValueError('Ambiguous observation')
                return {(r['serial'],r['kind'],r['generation']) for r in result['devices']
                        if r['kind_source']=='device'}
            return identities(self.state['sdk_devices'],'controller_discovery')<=identities(devices,'official_cli')
        except ValueError:
            return False

    def _collect_scan(self,token,cancellable=False,supplement=False,retry_network=False):
        clean=True;devices=None;finished=False;publication=None;config=None;yielded_entry=None
        sdk_backend=None;host_rows=[];host_seen=None
        network_changed=False
        sdk_rows=[];sdk_seen=None;sdk_error=None;network_notice=None;sdk_optional_unavailable=False
        try:
            from bridge_config import load_config
            from calibration_cli import cli_json
            from official_device_discovery import DiscoveryDeferred,DiscoveryNetworkChanged,DiscoveryCleanupUnconfirmed,_sdk_rows
            config=load_config()
            with self.lock:network=self.scan_network
            def check_network():
                nonlocal network_changed
                if self._network_revision(config,refresh=True)!=network:
                    network_changed=True
                    raise DiscoveryDeferred('Ethernet interfaces changed during discovery')
            def cancelled():
                nonlocal network_changed
                if self.scan_cancel.is_set():
                    return True
                network_changed=self._network_revision(config)!=network
                return network_changed
            check_network()
            if supplement and callable(self.before_discovery):
                network_notice=self.before_discovery(config,cancelled,token,network,retry_network)
                if cancelled():raise DiscoveryDeferred('Discovery changed during device network recovery')
            value=cli_json(config,'devices',cancelled=cancelled) if cancellable else cli_json(config,'devices')
            devices=value.get('devices')
            if not isinstance(devices,list):raise ValueError('Invalid official device list')
            native_seen=time.time()
            observed=monotonic() if native_network(config) else None
            entry_observed=observed if supplement else None
            # Only this completed Windows inventory read can suggest a route.
            # Never use a cached directory or an inline calibration/firmware read.
            if (supplement and native_network(config) and callable(self.after_discovery)
                    and 0<len(devices)<=512 and all(isinstance(row,dict) for row in devices)):
                with self.lock:
                    if self.scan_token!=token or self.scan_cancel.is_set() or config!=load_config():
                        raise DiscoveryDeferred('Device discovery scope changed')
                    check_network()
                try:
                    notice=self.after_discovery(config,cancelled,token,network,retry_network,copy.deepcopy(devices))
                except DiscoveryNetworkChanged:
                    network_changed=True
                    raise
                except DiscoveryDeferred:
                    # A physical link change must invalidate prior observations
                    # even when the repair worker noticed it before we did.
                    check_network()
                    raise
                if notice and network_notice and notice!=network_notice:
                    parts=[message.split(' / ',1) for message in (network_notice,notice)]
                    network_notice=' / '.join(' '.join(pair) for pair in zip(*parts))
                elif notice:
                    network_notice=notice
            native_complete=0<len(devices)<=512 and all(isinstance(x,dict) for x in devices)
            devices=[copy.deepcopy(x) for x in devices if isinstance(x,dict)]
            with self.lock:
                check_network()
                if self.scan_token!=token or self.scan_cancel.is_set() or config!=load_config():
                    raise DiscoveryDeferred('Device discovery scope changed')
                supplement_reader=self.supplement_scan
                if (supplement and not retry_network and callable(self.host_supplement_scan)
                        and self._prefer_host(devices,native_seen)):
                    supplement_reader=self.host_supplement_scan
                # Each source is an independent completed observation. Publish
                # the fresh native result before slow SDK preparation can age it.
                self._entry_observation=self._viewer_observation=None
                self.state.update(devices=copy.deepcopy(devices),scanned_at=native_seen,
                                  network_notice=network_notice,
                                  backend=_backend(config))
                self.observation_config=copy.deepcopy(config)
                self.observation_network=network
            if supplement and callable(self.supplement_scan):
                yielded=False
                def supplement_cancelled():
                    nonlocal yielded
                    stop=cancelled()
                    if stop and self.scan_cancel.is_set():yielded=True
                    return stop
                try:
                    result=supplement_reader(config,supplement_cancelled,token)
                    yielded=False  # A returned SDK result must pass the normal publication path.
                    with self.lock:
                        if self.scan_token!=token or self.scan_cancel.is_set() or config!=load_config():
                            raise DiscoveryDeferred('SDK discovery scope changed')
                        def observation(value):
                            rows=_sdk_rows(value.get('devices'))
                            observed=value.get('observed_at')
                            if type(observed) not in (int,float) or not 0<=time.time()-observed<=30:
                                raise ValueError('SDK discovery observation time is unconfirmed')
                            return rows,observed
                        if result is not None:
                            primary=observation(result)
                            if 'host_observation' in result:
                                host_rows,host_seen=observation(result['host_observation'])
                            sdk_rows,sdk_seen=primary
                            sdk_backend='windows' if result.get('backend')=='windows' else 'controller'
                except DiscoveryCleanupUnconfirmed:raise
                except DiscoveryDeferred as error:
                    # A deep multi-reader scan might already have observed a
                    # conflict in its first reader. Never reuse that partial read.
                    if (type(error) is DiscoveryDeferred and yielded and native_complete and entry_observed is not None
                            and not retry_network and not network_changed and not network_notice
                            and (not callable(self.host_supplement_scan) or supplement_reader is self.host_supplement_scan)):
                        from device_inventory import normalize_devices
                        with self.lock:
                            retained=self.state['sdk_devices']+self.state['host_devices']
                            if (self.scan_token==token and not self.state.get('sdk_error') and len(devices)+len(retained)<=512
                                    and not any(row.get('sdk_identity_conflict') for row in retained)):
                                info=normalize_devices(devices+retained,source='official_cli',observed_at=native_seen)
                                if (not info['conflicts'] and not info['rejected'] and len(info['devices'])==len(devices)
                                        and all(not r.get('address_conflicts') and _one_endpoint(r) for r in info['devices'])):
                                    yielded_entry=(native_seen,entry_observed,devices)
                    raise
                except Exception as error:
                    from teleoperation_handover import ControllerNotPrepared
                    with self.lock:
                        if self.scan_token==token:
                            sdk_error=str(error)[:700]
                            sdk_optional_unavailable=isinstance(error,ControllerNotPrepared)
            devices=copy.deepcopy(devices)
            with self.lock:
                if self.scan_token!=token or self.scan_cancel.is_set() or config!=load_config():
                    raise DiscoveryDeferred('Device discovery scope changed')
                check_network()
                self._viewer_observation=(native_seen,observed) if observed is not None else None
                publication=dict(devices=devices,scanned_at=native_seen,sdk_devices=sdk_rows,
                                 host_devices=host_rows,host_scanned_at=host_seen,
                                 sdk_scanned_at=sdk_seen,sdk_error=sdk_error,sdk_backend=sdk_backend,network_notice=network_notice,
                                 sdk_optional_unavailable=sdk_optional_unavailable,
                                 backend=_backend(config))
        except Exception as error:
            from official_device_discovery import DiscoveryDeferred,DiscoveryCleanupUnconfirmed
            clean=not isinstance(error,DiscoveryCleanupUnconfirmed)
            if not clean:
                with self.lock:
                    self.scan_job=error.owned;self.scan_needs_close=True
                self._set(busy=True,scanning=True,phase='error',scan_cleanup_required=True)
            with self.lock:
                if self.scan_token==token:
                    cancelled=(isinstance(error,DiscoveryDeferred) or isinstance(error,DiscoveryCleanupUnconfirmed)
                               and self.scan_cancel.is_set())
                    preserve=(cancelled and not network_changed and self.scan_pauses>0
                              and config is not None and self.observation_config==config)
                    if preserve:
                        try:preserve=config==load_config()
                        except Exception:preserve=False
                    if not preserve:
                        yielded_entry=None
                        self.state.update(devices=[],scanned_at=None,sdk_devices=[],sdk_scanned_at=None,sdk_backend=None,
                                          host_devices=[],host_scanned_at=None,sdk_error=None,sdk_optional_unavailable=False,
                                          network_notice=None)
                        self.observation_config=self.observation_network=None
                    self.state['error']=None if isinstance(error,DiscoveryDeferred) else str(error)[:700]
            devices=None
        finally:
            if clean:finished=self._finish_scan(token,observations=publication,config=config,network_changed=network_changed,
                                               entry_observed=entry_observed if publication is not None else None,yielded_entry=yielded_entry)
            else:
                with self.lock:
                    if self.scan_token==token:self.scan_finished.set()
        if finished and publication is not None:
            with self.lock:
                if self.state.get('scanned_at')==publication['scanned_at']:return devices
        return None

    def _stop_scan(self,*,expected_scan=None,cleanup_timeout=2):
        """Retry only this instance's original finite discovery read."""
        with gate(self.folder),self.lock:
            token=self.scan_token;finished=self.scan_finished
            if expected_scan is not None:
                if token is None and not reservation(self.folder):return self.snapshot()
                if token!=expected_scan:raise ValueError('Device discovery owner changed')
            if token is None:return self.snapshot()
            self.scan_cancel.set()
        if not finished.wait(35):raise ValueError('设备查找仍在退出，请稍后重试 / Device discovery is still closing; retry shortly')
        with gate(self.folder):
            with self.lock:
                current_token=self.scan_token;job=self.scan_job;needs_close=self.scan_needs_close
            marker=reservation(self.folder)
            if current_token is None and not marker:
                return self.snapshot()
            if current_token!=token:raise ValueError('Device discovery owner changed')
            if marker and (marker.get('kind')!='scan' or marker.get('token')!=token):
                raise ValueError('Device discovery owner changed')
            if needs_close:
                if job is None:raise ValueError('Discovery startup exit remains unconfirmed; close and reopen the application before retrying')
                try:closed=job.close(timeout=max(0.,cleanup_timeout))
                except Exception as error:
                    self._set(error='Device discovery cleanup unconfirmed: '+str(error)[:400])
                    raise ValueError(self.snapshot()['error']) from error
                if not closed:raise ValueError('Device discovery cleanup remains unconfirmed; retry Stop')
                with self.lock:self.scan_needs_close=False
            if not self._finish_scan(token):raise ValueError(self.snapshot()['error'])
            self._set(phase='idle',error=None)
            return self.snapshot()

    def take_entry_device(self,serial,*,glove_side=None):
        """Consume one recent Windows inventory result for a new preview.

        Never use this after releasing an owner or for firmware. Calibration
        additionally requires the direct route and the worker's identity reads.
        """
        from bridge_config import load_config
        from device_inventory import normalize_devices
        with self.lock:
            stamp,self._entry_observation=self._entry_observation,None
            s=self.state
            if (stamp is None or s['phase']!='idle' or s['busy'] or s['active'] or s['scanning']
                    or self.scan_token or self.token or s.get('scan_cleanup_required')
                    or s.get('error') or s.get('viewer_error') or s.get('sdk_error')
                    or s.get('backend')!='windows_native' or s.get('scanned_at')!=stamp[0]
                    or not 0<=monotonic()-stamp[1]<8 or not 0<=time.time()-stamp[0]<8):
                return None
            config=load_config()
            if not native_network(config) or self.observation_config!=config:return None
            from windows_ethernet import TOPOLOGY
            revision=self._network_revision(config,refresh=True)
            if not revision or self.observation_network!=revision or not TOPOLOGY.links():return None
            rows=s['devices']
            if len(rows)>512:return None
            info=normalize_devices(rows,source='official_cli',observed_at=stamp[0],ttl=8)
            if info['conflicts'] or info['rejected'] or len(rows)!=len(info['devices']):return None
            device=next((r for r in info['devices'] if r['sn']==serial),None)
            if (not device or not device['selectable'] or device.get('address_conflicts')
                    or device.get('kind_source')!='device' or device.get('side_source')!='device'
                    or len(device.get('addresses',[]))!=1):return None
            if glove_side is not None and (device['kind']!='glove' or device['side']!=glove_side):return None
            return device

    def _viewer_route(self,serial,version,config,*,live=None):
        """Require fresh discovery or a current SDK stream on that exact socket."""
        stamp=self._viewer_observation
        s=self.state
        if (version!='2026.12.21' or not serial.startswith('WG1') or not stamp
                or s.get('backend')!='windows_native' or s.get('scanned_at')!=stamp[0]
                or s.get('error') or s.get('scanning') or s.get('scan_cleanup_required')
                or (live is None and (not 0<=time.time()-stamp[0]<8 or not 0<=monotonic()-stamp[1]<8))
                or self.observation_config!=config or not self.observation_network
                or self.observation_network!=self._network_revision(config,refresh=True)):
            return None
        from device_inventory import normalize_devices
        from calibration_transport import route_from_discovery
        from glove_windows_link import _sources
        rows=s['devices']
        if len(rows)>512:return None
        info=normalize_devices(rows,source='official_cli',observed_at=stamp[0],
                               now=stamp[0] if live is not None else None,ttl=8)
        if info['conflicts'] or info['rejected'] or len(rows)!=len(info['devices']):return None
        device=next((row for row in info['devices'] if row['sn']==serial),None)
        raw=next((row for row in rows if row.get('sn')==serial),None)
        if (not device or not raw or not device['selectable'] or device.get('address_conflicts')
                or device['kind']!='glove' or raw.get('device_type')!='wuji_glove'
                or raw.get('handedness') not in ('right','left') or device['side']!=raw['handedness']
                or device['transport']!='udp' or raw.get('status') not in (None,'online','available','reachable')
                or len(device['addresses'])!=1):return None
        try:
            route=route_from_discovery(rows,serial)
            if not route or raw.get('address')!='udp://'+route['address']:return None
            host,port=route['address'].split(':')
            if port!='50001':return None
            local,=_sources(host)
        except (OSError,ValueError,AttributeError):return None
        if live is not None and live!=(route['address'],local):return None
        return dict(serial=serial,side=device['side'],address=raw['address'],local=local,seen=stamp[0],tick=stamp[1])

    def capture_sdk_return(self,source,bridge):
        """Capture a private endpoint, never an SDK handle or a new scan timestamp."""
        from bridge_config import load_config
        config=load_config()
        if not native_network(config) or not source['serial'].startswith('WG1'):return None
        read=getattr(bridge,'viewer_endpoint',None)
        if not callable(read):return None
        wall,tick=time.time(),monotonic()
        live=read(source)
        if not live:return None
        from native_cli import current_info
        try:
            if current_info().get('version')!='2026.12.21':return None
        except (OSError,ValueError,RuntimeError):return None
        with self.lock:
            if self.state.get('sdk_error') or self.state.get('viewer_error'):return None
            route=self._viewer_route(source['serial'],'2026.12.21',config,live=live)
            if not route or source['profile'].rsplit('_',1)[-1]!=route['side']:return None
            return dict(source=dict(source),config=config,network=self.observation_network,
                        route=dict(route,directory_seen=route['seen'],seen=wall,tick=tick))

    @contextmanager
    def sdk_return(self,proof,source):
        """Scope a verified SDK-to-Viewer handoff to one synchronous Start."""
        from bridge_config import load_config
        route=None
        if proof and proof['source']==source and proof['config']==load_config():
            with self.lock:
                r=proof['route']
                endpoint=(r['address'].removeprefix('udp://'),r['local'])
                current=self._viewer_route(source['serial'],'2026.12.21',proof['config'],live=endpoint)
                if (current and current['side']==r['side'] and current['seen']==r['directory_seen']
                        and self.observation_network==proof['network'] and not self.token and not self.scan_token
                        and self.state['phase']=='idle' and not self.state['busy'] and not self.state['active']
                        and not self.state.get('sdk_error') and not self.state.get('viewer_error')
                        and _viewer_selector(source['serial'],'2026.12.21',r)[0]=='--address'):
                    route=r
        self._return_scope.route=route
        try:yield route is not None
        finally:self._return_scope.route=None

    def take_calibration_device(self,serial,side):
        """A completed, single-use inventory read can replace the inline scan."""
        from bridge_config import load_config
        from device_inventory import normalize_devices
        with self.lock:
            if side not in ('left','right'):return None
            device=self.take_entry_device(serial,glove_side=side)
            if not device:return None
            # Secondary sources must not disagree with the selected glove.
            s=self.state
            rows=s['devices']+s.get('sdk_devices',[])+s.get('host_devices',[])
            if len(rows)>512 or any(not isinstance(r,dict) or r.get('sdk_identity_conflict') for r in rows):
                return None
            info=normalize_devices(rows,source='official_cli',observed_at=s['scanned_at'],ttl=8)
            candidate=next((d for d in info['devices'] if d['sn']==serial),None)
            if (info['conflicts'] or info['rejected'] or not candidate or not candidate['selectable']
                    or candidate.get('address_conflicts') or not _one_endpoint(candidate)
                    or candidate['side']!=side or candidate['kind']!='glove'):return None
            route=self._viewer_route(serial,'2026.12.21',load_config())
            if route and route['side']==side and route['address']==device['address']:
                return {**device,'calibration_route':route}

    def calibration_route(self,serial,side,scan_started):
        """Only the inline scan committed by this explicit calibration request."""
        from bridge_config import load_config
        from windows_ethernet import TOPOLOGY
        with self.lock:
            s=self.state
            if (not self._viewer_observation or self._viewer_observation[1]<scan_started or self._entry_observation
                    or s.get('phase')!='idle' or s.get('busy') or s.get('active')
                    or self.scan_token or self.token or not TOPOLOGY.links()):return None
            route=self._viewer_route(serial,'2026.12.21',load_config())
            if route and route['side']==side and route['seen']==s.get('scanned_at'):return route

    def take_calibration_release(self,serial,side,token):
        from bridge_config import load_config
        source=dict(mode='official',kind='glove',serial=serial,session=token)
        return self._released_route(source,serial,side,load_config(),calibration=True)

    def take_released_glove(self,source,serial,side,config):
        return self._released_route(source,serial,side,config,calibration=False)

    def _released_route(self,source,serial,side,config,*,calibration):
        """Transfer a confirmed live Viewer endpoint once, never a directory guess.

        A preview and a calibration may never consume each other's receipt.
        Both consumers still verify identity and side before accepting data.
        """
        with self.lock:
            proof,self._released_glove=self._released_glove,None
            if not proof or self._release_for_calibration!=calibration or not isinstance(source,dict):return None
            token,route,network,stopped=proof
            directory_stamp=route.get('directory_seen',route['seen'])
            s=self.state
            age=time.time()-route['seen']
            elapsed=monotonic()-route['tick']
            if (source.get('mode')!='official' or source.get('kind')!='glove'
                    or source.get('session')!=token or source.get('serial')!=serial
                    or route['serial']!=serial or route['side']!=side
                    or not 0<=monotonic()-stopped<4
                    or not (0<=age and 0<=elapsed and abs(age-elapsed)<2)
                    or s.get('phase')!='idle' or s.get('native_release')!='graceful'
                    or s.get('backend')!='windows_native' or s.get('cli_version')!='2026.12.21'
                    or any(s.get(k) for k in ('busy','active','scanning','error','sdk_error','viewer_error','scan_cleanup_required'))
                    or self.token or self.scan_token or self.process or self.native_job or self.transport
                    or s.get('scanned_at')!=directory_stamp or not network or self.observation_network!=network
                    or self.observation_config!=config or not native_network(config)
                    or self._network_revision(config,refresh=True)!=network):return None
            reported=s.get('reported_device') or {}
            if (reported.get('sn')!=serial or reported.get('handedness')!=side
                    or reported.get('address',route['address']) not in (route['address'],route['address'].removeprefix('udp://'))
                    or reported.get('device_type','wuji_glove')!='wuji_glove'):return None
            from glove_windows_link import _sources
            from calibration_transport import validate_glove_route
            try:
                value=validate_glove_route(dict(source='official_discovery',serial=serial,address=route['address']),serial)
                host,port=value['address'].split(':')
                if port!='50001' or _sources(host)!={route['local']}:return None
                def guard_link():
                    # Model preparation can take longer than a dock change. Check
                    # again before glove_open, outside all controller locks.
                    if (self._network_revision(config,refresh=True)!=network or
                            _sources(host)!={route['local']}):
                        raise ValueError('接入时网口已改变，请重新查找 / Glove link changed during handover')
            except (OSError,ValueError,AttributeError):return None
            if calibration and max(age,elapsed)<8:return dict(route)
            if not calibration and max(age,elapsed)<30:return value,guard_link
            reported=copy.deepcopy(reported)
        # A long preview has outlived discovery. Use its just-released socket
        # endpoint only for a fresh read, under the switch's CLI gate and
        # without holding the Viewer lock. Never renew the directory entry.
        from native_cli import json_command
        try:
            identity=json_command('get','serial_number','--address',value['address'])
            if identity!={'path':'serial_number','value':serial}:return None
            guard_link()
        except (OSError,ValueError,RuntimeError,AttributeError):return None
        with self.lock:
            if (not 0<=monotonic()-stopped<4 or self.token or self.scan_token or self.process
                    or self.native_job or self.transport or self._released_glove or self._direct_session
                    or self.state is not s or s.get('phase')!='idle' or s.get('native_release')!='graceful'
                    or s.get('scanned_at')!=directory_stamp or self.observation_network!=network
                    or self.observation_config!=config or s.get('reported_device')!=reported
                    or any(s.get(k) for k in ('busy','active','scanning','error','sdk_error','viewer_error','scan_cleanup_required'))):
                return None
        if calibration:
            # Only this confirmed direct read gets a new clock. The public
            # inventory retains its original age and is never republished.
            return dict(route,seen=time.time(),tick=monotonic())
        return value,guard_link

    def discover_inline(self):
        """Explicit synchronous scan for calibration, with identical ownership."""
        token=self._begin_scan(inline=True)
        devices=self._collect_scan(token)
        if devices is None:raise ValueError(self.snapshot().get('error') or 'Official discovery failed')
        return devices

    def _command(self,config,*extra):
        from calibration_cli import controller_args
        if config['mode']=='wsl':
            from managed_runtime import WslController,PYTHON
            directory=WslController(config,'hand2_left').agent_directory;python=PYTHON
        elif config['mode']=='local':directory=config.get('agent_directory') or str(Path(__file__).parent);python=config.get('python') or 'python3'
        else:raise ValueError('原版可视化需要内置或本机 Linux；远程 SSH 需先配置独立隧道 / Use the built-in or local Linux controller for the original viewer')
        return controller_args(config,[python,'-u',directory+'/official_viz_runner.py',*extra])

    def start(self,serial,theme='light'):
        if not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial):raise ValueError('Select an official device serial number')
        if theme not in {'light','dark'}:raise ValueError('Unsupported viewer theme')
        from bridge_config import load_config
        config=load_config()
        mac=use_mac_native(config)
        if config['mode'] not in {'wsl','local'} and not mac:raise ValueError('Use a supported native CLI or local Linux controller for the original viewer')
        with gate(self.folder):
            token=reserve('viz',self.folder)
            try:
                self.idle_check()
                with self.lock:
                    if self.process or self.state['busy'] or self.state['active'] or self.thread and self.thread.is_alive():raise ValueError('Official visualization already active')
                    self._recheck_observations(refresh=True)
                    if mac and self.observation_config!=config:
                        raise ValueError('Mac CLI configuration changed; find devices again')
                    scanned=self.state.get('scanned_at')
                    returning=getattr(self._return_scope,'route',None)
                    self._return_scope.route=None
                    if returning and (returning['directory_seen']!=scanned or self.observation_config!=config
                            or _viewer_selector(serial,'2026.12.21',returning)[0]!='--address'):
                        raise ValueError('接入时网口已改变，请重新查找 / Glove link changed during handover')
                    if (type(scanned) not in (int,float) or not returning and not 0<=time.time()-scanned<=30 or self.state.get('error')):
                        raise ValueError('请重新查找设备后再打开画面 / Find devices again before starting the Viewer')
                    found=next((x for x in self.state['devices'] if (x.get('sn') or x.get('serial'))==serial),None)
                    if not found:raise ValueError('请先扫描并选择实际设备 / Scan and select a discovered device first')
                    from device_inventory import normalize_devices
                    normalized=normalize_devices(self.state['devices'],source='official_cli',observed_at=scanned,
                                                 now=scanned if returning else None)
                    selected=next((row for row in normalized['devices'] if row['sn']==serial and row['selectable']),None)
                    if selected is None:raise ValueError('设备类型未知或身份冲突，请重新发现 / Device type is unknown or conflicting; rescan')
                    kind=' '.join(str(found.get(k,'')) for k in ('model','type','device_type','device_name')).lower()
                    if serial.startswith('WH1') or ('hand' in kind and '2' not in kind and not serial.startswith('WH2')):raise ValueError('官方 viz 当前支持 Hand 2 和 Glove / Official viz supports Hand 2 and Glove')
                    if self._renderer_slot is not None:raise ValueError('Previous Viewer socket cleanup unconfirmed')
                    self._renderer_closing=False
                    self.token=token;self.config=config
                    self._return_route=(token,returning) if returning else None
                    self._entry_observation=None
                    self._direct_session=self._released_glove=None
                    self.native_stop.clear()
                    self.native_cancel_sent=False
                    self.state['native_release']=None
                    self.state.update(busy=True,active=False,phase='starting',viewer_url=None,error=None,viewer_error=None,logs=[],device=found,reported_device=None,started_at=time.time())
                    if native_network(config):
                        marker=reservation(self.folder)
                        marker.update(backend='windows_native',job_name='Local\\HandWorkbench-OfficialViz-'+token,serial=serial)
                        atomic(self.folder/'session.json',marker)
                    elif mac:
                        marker=reservation(self.folder)
                        marker.update(backend='macos_native',serial=serial)
                        atomic(self.folder/'session.json',marker)
                    self.thread=threading.Thread(target=self._run,args=(config,serial,theme),name='Official CLI visualization',daemon=True)
                    self.thread.start()
            except Exception as error:
                if self.token==token:
                    self._set(busy=False,active=False,phase='error',viewer_url=None,error=str(error)[:700])
                    self._close_transport()
                    self.token=None;self.thread=None;self.config=None
                release(token,self.folder);raise
        return self.snapshot(theme)

    def _run(self,config,serial,theme):
        if native_network(config):return self._run_native(serial,theme)
        if use_mac_native(config):return self._run_native(serial,theme,mac=True)
        p=None;cleanup_confirmed=False
        try:
            from doctor import local_run
            from calibration_cli import controller_args
            code,out,err=local_run(controller_args(config,[cli_path(config),'--version']),timeout=20)
            version=re.search(r'\b(20\d{2}\.\d{1,2}\.\d{1,2})\b',out)
            if code or not version:raise ValueError('Official CLI version check failed')
            self._set(cli_version=version[1])
            command=self._command(config,'--cli',cli_path(config),'--sn',serial,'--session-dir','/tmp/hand-workbench-official-viz')
            p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',bufsize=1,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            with self.lock:self.process=p;stopping=self.state['phase']=='stopping'
            if stopping:p.stdin.write('stop\n');p.stdin.flush()
            def stderr():
                for line in p.stderr:self._log(line.rstrip())
            reader=threading.Thread(target=stderr,daemon=True);reader.start()
            ready=threading.Event()
            def timeout():
                if not ready.wait(60) and p.poll() is None:
                    self._set(error='官方可视化在60秒内未返回启动信息 / Official viewer startup timed out',phase='error')
                    try:p.stdin.write('stop\n');p.stdin.flush()
                    except (OSError,ValueError):pass
            threading.Thread(target=timeout,daemon=True).start()
            for line in p.stdout:
                if len(line)>32768:raise ValueError('Official viewer startup record too large')
                try:event=json.loads(line)
                except ValueError:self._log(line.rstrip());continue
                if not isinstance(event,dict):continue
                if event.get('workbench_event'):
                    if event['workbench_event']=='stderr':self._log(event.get('message',''))
                    if event['workbench_event']=='exited' and event.get('sn')==serial and event.get('cleanup_confirmed') is True:cleanup_confirmed=True
                    if event['workbench_event']=='error':self._set(error=str(event.get('message','Official CLI runner failed'))[:700])
                    continue
                if event.get('status')=='running':
                    reported=event.get('device') or {}
                    if reported.get('sn')!=serial:raise ValueError('Official viewer returned a different device serial')
                    url=viewer_url((event.get('viewer') or {}).get('url'),theme)
                    for endpoint in (url,urlsplit(url).query and dict(parse_qsl(urlsplit(url).query))['url']):
                        port=urlsplit(endpoint).port
                        with socket.create_connection(('127.0.0.1',port),timeout=5):pass
                    url=self._browser_url(url)
                    with self.lock:
                        if self.state['phase']!='stopping':self.state.update(active=True,busy=False,phase='running',device={**self.state['device'],**reported},viewer_url=url)
                    ready.set()
            code=p.wait(timeout=10);ready.set();reader.join(timeout=2)
            with self.lock:
                requested=self.state['phase']=='stopping'
                self.state.update(active=False,busy=False,phase='idle' if requested else 'exited',viewer_url=None)
                if code and not requested:self.state.update(phase='error',error='官方可视化进程退出 / Official visualization exited ('+str(code)+')')
        except Exception as error:
            self._set(active=False,busy=False,phase='error',viewer_url=None,error=str(error)[:700])
        finally:
            transport_cleanup=self._close_transport()
            if p and p.poll() is None:
                try:p.stdin.write('stop\n');p.stdin.flush();p.wait(timeout=12)
                except (OSError,ValueError,subprocess.TimeoutExpired):
                    # Do not release a device reservation merely because the
                    # Windows launcher disappeared. Explicit runner recovery is required.
                    self._set(error='CLI 会话退出尚未确认，请重试停止 / CLI cleanup not confirmed; retry Stop',phase='error')
                    return
            with self.lock:self.process=None
            if (p is None or cleanup_confirmed) and transport_cleanup:
                with gate(self.folder):release(self.token,self.folder);self.token=None
            else:self._set(phase='error',busy=False,error='CLI 会话退出尚未确认，请点击停止以核对 / CLI cleanup not confirmed; use Stop to recover')

    def _run_native(self,serial,theme,*,mac=False):
        """Read original JSONL directly on macOS or via the Windows Ctrl+C worker."""
        job=None;p=None;reader=None;timer_done=threading.Event();finished=threading.Event();cleanup=False
        child_exit=None;exit_seen=False;transport_error=None;pending='';token=self.token
        diagnostic=None;startup_failed=False;interrupt_seen=None;controlled_stop=False
        direct=False
        try:
            if mac:
                from native_cli_macos import prepare, prepare_viewer, OwnedProcess
            else:
                from native_cli import prepare
                from windows_process_job import OwnedProcess
            from native_environment import official_cli_environment
            component=prepare(strict=True)
            if mac:prepare_viewer()
            self._set(cli_version=component['version'],backend='macos_native' if mac else 'windows_native')
            with self.lock:
                if self.native_stop.is_set():return
                marker=reservation(self.folder)
                if marker.get('token')!=token:raise ValueError('Official Viewer ownership changed')
                if mac and (marker.get('kind')!='viz' or marker.get('backend')!='macos_native'
                        or marker.get('serial')!=serial or marker.get('pid')!=os.getpid()
                        or not marker.get('start') or marker['start']!=identity(os.getpid())):
                    raise ValueError('Mac Viewer ownership changed')
                route=None if mac else self._viewer_route(serial,component['version'],self.config)
                prior,self._return_route=self._return_route,None
                if prior and prior[0]==token:
                    if (self.observation_network!=self._network_revision(self.config,refresh=True)
                            or _viewer_selector(serial,component['version'],prior[1])[0]!='--address'):
                        raise ValueError('手套连接已变化，请重新查找 / Glove route changed')
                    route=prior[1]
                marker.pop('viewer_route',None)
                if route:marker['viewer_route']=route
                marker['cli_version']=component['version'];atomic(self.folder/'session.json',marker)
                if mac:
                    command=[component['binary'],'viz','--sn',serial,'--no-zero','--no-open','--jsonl']
                    options=dict(stdin=subprocess.DEVNULL)
                else:
                    command=[sys.executable]
                    if not getattr(sys,'frozen',False):command.append(str(Path(__file__).with_name('desktop.py')))
                    command.extend(['--native-viz-worker',token,serial])
                    options=dict(job_name=marker['job_name'],stdin=subprocess.PIPE)
                job=OwnedProcess(command,**options,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    text=True,encoding='utf-8',errors='replace',bufsize=1,
                    env=official_cli_environment())
                p=job.process;self.native_job=job;self.process=p
                if mac:
                    child_start=identity(p.pid)
                    if child_start is None:raise ValueError('Cannot confirm Mac Viewer process identity')
                    marker.update(child_pid=p.pid,child_start=child_start)
                    atomic(self.folder/'session.json',marker)
            def stderr():
                for line in p.stderr:self._log(line.rstrip())
            reader=threading.Thread(target=stderr,daemon=True);reader.start()
            def timeout():
                if not timer_done.wait(60):
                    with self.lock:
                        if self.token!=token or self.process is not p:return
                        self._set(error='官方可视化启动超时 / Official Viewer startup timed out',phase='error')
                        self.native_stop.set()
                    try:self._cancel_native(p,token)
                    except (OSError,ValueError):pass
                    if not finished.wait(7):job.terminate_and_wait(5)
            threading.Thread(target=timeout,daemon=True).start()
            def accept(line):
                try:event=json.loads(line,object_pairs_hook=_unique_fields)
                except ValueError:self._log(line.rstrip());return
                if not isinstance(event,dict) or event.get('status')!='running':return
                reported=event.get('device') or {}
                if reported.get('sn')!=serial:raise ValueError('Official Viewer returned a different device serial')
                if route and (reported.get('handedness')!=route['side'] or reported.get('device_type','wuji_glove')!='wuji_glove'):
                    raise ValueError('手套左右手与查找结果不一致，请重新查找 / Official Viewer glove side mismatch')
                url=viewer_url((event.get('viewer') or {}).get('url'),theme)
                for endpoint in (url,dict(parse_qsl(urlsplit(url).query))['url']):
                    with socket.create_connection(('127.0.0.1',urlsplit(endpoint).port),timeout=5):pass
                url=self._browser_url(url)
                with self.lock:
                    if self.token==token and not self.native_stop.is_set():
                        if direct:self._direct_session=(token,route,self.observation_network)
                        self.state.update(active=True,busy=False,phase='running',device={**self.state['device'],**reported},reported_device=copy.deepcopy(reported),viewer_url=url)
                timer_done.set()
            for line in p.stdout:
                with self.lock:
                    if self.token!=token or self.process is not p:raise ValueError('Viewer worker ownership changed')
                if mac:
                    if len(line)>32768:raise ValueError('Official Viewer startup record too large')
                    accept(line)
                    continue
                if len(line)>128*1024:raise ValueError('Viewer worker transport record too large')
                event=json.loads(line,object_pairs_hook=_unique_fields)
                if not isinstance(event,dict) or exit_seen:raise ValueError('Invalid or late Viewer worker event')
                kind=event.get('type')
                if kind=='direct':
                    if (direct or not route or diagnostic is not None or pending or interrupt_seen is not None
                            or event!=dict(type='direct',address=route['address'].removeprefix('udp://'))):
                        raise ValueError('Invalid Viewer endpoint receipt')
                    direct=True
                elif kind in ('output','diagnostic'):
                    text=event.get('text')
                    if not isinstance(text,str) or len(text)>65536:raise ValueError('Invalid Viewer worker output')
                    if interrupt_seen is not None:
                        interrupt_seen=False  # Only the final, unique disconnect report counts.
                    elif kind=='diagnostic' and text.rstrip('\r\n')=='interrupted, disconnecting...':
                        with self.lock:
                            interrupt_seen=(set(event)=={'type','text'} and self.native_cancel_sent
                                and self.native_stop.is_set() and self.state['phase']=='stopping')
                    if kind=='diagnostic':
                        diagnostic=text if diagnostic is None and set(event)=={'type','text'} else ''
                        self._log(text.rstrip());continue
                    diagnostic=''  # No stdout, including a previous running report, is eligible.
                    pending+=text
                    while '\n' in pending:
                        row,pending=pending.split('\n',1)
                        if len(row)>32768:raise ValueError('Official Viewer startup record too large')
                        accept(row)
                    if len(pending)>32768:raise ValueError('Official Viewer startup record too large')
                elif kind=='exit':
                    child_exit=event.get('exitstatus');exit_seen=True
                    if type(child_exit) is not int:raise ValueError('Invalid Viewer CLI exit status')
                    if set(event)!={'type','exitstatus'}:diagnostic='';interrupt_seen=False
                elif kind=='error':transport_error=str(event.get('message') or 'Viewer worker failed')[:700]
                else:raise ValueError('Unsupported Viewer worker event')
            if pending:accept(pending)
            code=p.wait(timeout=10);reader.join(timeout=2)
            if mac:
                # 12.21 documents 130 for Ctrl+C. An unsolicited exit is not
                # proof of a successful handover.
                if code==130 and self.native_cancel_sent and self.state['phase']=='stopping':code=0
                child_exit=code
            windows_1221=(not mac and type(code) is int and code==0 and exit_seen and component['version']=='2026.12.21')
            no_response=windows_1221 and child_exit==4 and _connect_timeout(diagnostic,serial)
            # The CLI can log 130 while Windows reports STATUS_CONTROL_C_EXIT
            # to its parent. Neither result alone is a handover receipt.
            interrupted=(windows_1221 and child_exit in (130,0xC000013A,-1073741510)
                         and interrupt_seen and not pending)
            if code or transport_error or (child_exit!=0 and not no_response and not interrupted):
                raise ValueError(transport_error or 'Official Viewer CLI exit is unconfirmed')
            deadline=time.monotonic()+2
            while job.active_processes() and time.monotonic()<deadline:time.sleep(.02)
            remaining=job.active_processes()
            if remaining or ((no_response or interrupted) and type(remaining) is not int):
                raise ValueError('Official Viewer descendants did not exit after Ctrl+C')
            with self.lock:
                if self.token!=token or self.process is not p:raise ValueError('Viewer worker ownership changed before release')
                requested=self.state['phase']=='stopping'
                if interrupted:
                    if self.native_job is not job or job.process is not p:
                        raise ValueError('Viewer worker ownership changed before release')
                    controlled_stop=True
                elif no_response:
                    if (self.state['phase']!='starting' or self.state['active'] or self.state.get('reported_device')
                            or self.native_stop.is_set() or self.native_cancel_sent or self.native_job is not job):
                        raise ValueError('Official Viewer CLI exit is unconfirmed')
                    # Publish nothing until the worker, relay and exact session have all closed.
                    startup_failed=True
                else:
                    self.state.update(active=False,busy=False,phase='idle' if requested else 'exited',viewer_url=None,native_release='graceful')
        except Exception as error:
            with self.lock:
                if self.token==token:self._set(active=False,busy=False,phase='error',viewer_url=None,error=str(error)[:700],native_release='unconfirmed')
        finally:
            timer_done.set()
            if p is not None and p.poll() is None:
                try:self._cancel_native(p,token);p.wait(timeout=7)
                except (OSError,ValueError,subprocess.TimeoutExpired):pass
            try:cleanup=job is None or job.close(timeout=7)
            except Exception as error:
                cleanup=False;self._log('Native CLI cleanup: '+str(error)[:500])
            with self.lock:
                current=self.token==token
            if current:cleanup=self._close_transport() and cleanup
            with self.lock:
                if self.process is p:self.process=None
                if cleanup and self.native_job is job:self.native_job=None
            finished.set()
            if cleanup and p is not None:
                if reader is not None:reader.join(timeout=1)
                for stream in (p.stdin,p.stdout,p.stderr):
                    if stream is not None and (stream is not p.stderr or reader is None or not reader.is_alive()):
                        try:stream.close()
                        except (OSError,AttributeError):
                            if startup_failed or controlled_stop:cleanup=False
            if cleanup:
                with gate(self.folder),self.lock:
                    if (startup_failed or controlled_stop) and self.token==token:
                        self._finish_windows_exit(marker,serial,reader,controlled_stop)
                    else:
                        release(token,self.folder)
                        if self.token==token:self.token=None
            else:
                with self.lock:
                    if self.token==token:self._set(phase='error',busy=False,active=False,viewer_url=None,
                        native_release='unconfirmed',error='原生 CLI 退出未确认，请重试停止 / Native CLI cleanup unconfirmed; retry Stop')

    def _finish_windows_exit(self,marker,serial,reader,controlled_stop):
        """Publish an exceptional Windows exit only after exact session cleanup under gate and lock."""
        if controlled_stop:
            confirmed=(self.state['phase']=='stopping' and self.native_stop.is_set() and self.native_cancel_sent
                       and self.state.get('native_release') is None and not self.state.get('error')
                       and self.state['active'] is True and (self.state.get('reported_device') or {}).get('sn')==serial)
        else:
            confirmed=(self.state['phase']=='starting' and not self.native_stop.is_set() and not self.native_cancel_sent)
        confirmed=(confirmed and not reader.is_alive() and self.process is None
                   and self.native_job is None and self.transport is None and self._renderer_slot is None)
        self.state.update(phase='error',busy=False,active=False,viewer_url=None,
            native_release='unconfirmed',error='原生 CLI 退出未确认，请重试停止 / Native CLI cleanup unconfirmed; retry Stop')
        if (reservation(self.folder)!=marker or marker.get('kind')!='viz'
                or marker.get('token')!=self.token or marker.get('job_name')!='Local\\HandWorkbench-OfficialViz-'+self.token
                or marker.get('backend')!='windows_native' or marker.get('serial')!=serial
                or marker.get('pid')!=os.getpid() or not marker.get('start')
                or marker['start']!=identity(os.getpid())):return
        try:release(marker['token'],self.folder)
        except OSError:return
        if reservation(self.folder):return
        self.token=None
        if confirmed and controlled_stop:
            self.state.update(phase='idle',native_release='graceful',error=None,viewer_error=None)
        elif confirmed:
            self.state.update(native_release='startup_failed',error=None,viewer_error=(
                '设备接入超时。请重新查找设备，再检查固件。未确认前请勿刷写。 / '
                'Device connection timed out. Find devices again and check firmware. '
                'Do not flash without confirmation.'))

    def _cancel_native(self,process,token):
        """One cancel on the exact owned private worker, never another console."""
        with self.lock:
            if self.token!=token or self.process is not process:raise ValueError('Viewer worker ownership changed before cancel')
            if self.native_cancel_sent or process.poll() is not None:return
            if self.state.get('backend')=='macos_native':
                if self.native_job is None or self.native_job.process is not process:raise ValueError('Mac Viewer owner changed')
                self.native_job.interrupt()
            else:
                process.stdin.write(json.dumps(dict(type='cancel'))+'\n');process.stdin.flush()
            self.native_cancel_sent=True

    def connection_record(self,serial,session_id,*,require_glove=True):
        """Verify an actual local native Viewer, independently of scan TTL.

        Only the CLI's exact startup report establishes the current task's
        identity. This does not claim sensor freshness or SDK preview state.
        Callers performing a transition must also hold the shared CLI gate.
        """
        if (not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial)
                or not isinstance(session_id,str) or not re.fullmatch(r'[0-9a-f]{32}',session_id)):
            raise ValueError('请选择本工作区已接入的手套 / Select the glove connected in this workspace')
        with self.lock:
            marker=reservation(self.folder);reported=self.state.get('reported_device') or {}
            backend=marker.get('backend')
            if backend=='macos_native':
                match=(self.process is not None and self.native_job is not None
                       and self.native_job.process is self.process and marker.get('child_pid')==self.process.pid
                       and marker.get('child_start') is not None and identity(self.process.pid)==marker['child_start'])
            else:
                match=backend=='windows_native' and marker.get('job_name')=='Local\\HandWorkbench-OfficialViz-'+session_id
            if (self.token!=session_id or marker.get('token')!=session_id or marker.get('kind')!='viz'
                    or not match or marker.get('serial')!=serial
                    or marker.get('pid')!=os.getpid() or marker.get('start') is None
                    or identity(marker.get('pid'))!=marker.get('start')
                    or self.state.get('backend')!=backend or self.state.get('active') is not True
                    or self.state.get('phase')!='running' or self.state.get('busy') is not False
                    or not isinstance(reported,dict) or reported.get('sn')!=serial
                    or self.process is None or self.process.poll() is not None or self.native_job is None):
                raise ValueError('设备画面会话已变化或尚未接入，请先接入所选设备 / The Viewer session changed or is not connected; connect the selected device first')
            from calibration_cli import is_glove_device
            if require_glove and not is_glove_device(reported):raise ValueError('标定需要本次接入的手套 / Calibration requires the connected glove')
            side=reported.get('handedness',reported.get('side'))
            side=side.lower().removeprefix('handedness.') if isinstance(side,str) else None
            return dict(serial=serial,side=side if side in ('left','right') else None,
                source='native_viewer',viewer_token=session_id,cli_version=self.state.get('cli_version'),
                checked_at=time.time(),owner_pid=marker['pid'],owner_start=marker['start'])

    def stop_owned(self,serial,session_id,*,require_glove=True):
        """Stop only the explicitly selected local Viewer, then verify release."""
        result=self._stop(expected_token=session_id,expected_serial=serial,require_glove=require_glove)
        with self.lock:
            if (self.token is not None or self.process is not None or self.native_job is not None
                    or self.transport is not None or self.thread and self.thread.is_alive()
                    or self.state.get('active') or self.state.get('busy') or self.state.get('phase')!='idle'):
                raise ValueError('画面会话释放尚未确认，未开始标定 / Viewer release is unconfirmed; calibration has not started')
            proof,self._direct_session=self._direct_session,None
            self._released_glove=None
            if (proof and proof[0]==session_id and proof[1]['serial']==serial
                    and self.state.get('native_release')=='graceful' and self.native_cancel_sent):
                self._release_for_calibration=require_glove
                self._released_glove=(*proof,monotonic())
        return result

    def stop(self):
        with self.lock:scan_owned=self.scan_token is not None
        if scan_owned:return self._stop_scan()
        native=reservation(self.folder).get('backend') in ('windows_native','macos_native')
        try:return self._stop()
        except Exception as error:
            if native:
                with self.lock:
                    if self.state['phase']=='stopping':
                        self.state.update(phase='error',busy=False,active=False,viewer_url=None,
                            error='原生 CLI 退出未确认，请重试停止 / Native CLI cleanup unconfirmed: '+str(error)[:400])
            raise

    def _stop(self,*,expected_token=None,expected_serial=None,require_glove=True):
        if expected_token is not None:
            with gate(self.folder):self.connection_record(expected_serial,expected_token,require_glove=require_glove)
        stale=reservation(self.folder)
        if expected_token is not None and stale.get('token')!=expected_token:
            raise ValueError('Viewer ownership changed before handover')
        expected_token=stale.get('token')
        if stale and stale.get('kind')!='viz':raise ValueError('另一个 CLI 操作正在进行 / Another CLI operation is in progress')
        if stale and stale.get('token')!=self.token:
            if identity(stale.get('pid'))==stale.get('start'):raise ValueError('请回到拥有该可视化的工作区停止 / Stop the visualization in its owning workspace')
        native=stale.get('backend') in ('windows_native','macos_native')
        if stale.get('backend')=='macos_native':
            if not stale.get('start') or not stale.get('token'):
                raise ValueError('Mac Viewer owner is unconfirmed')
            if stale['token']!=self.token:
                from native_cli_macos import process_exited
                if not process_exited(stale.get('pid')):
                    raise ValueError('Mac Viewer owner exit is unconfirmed')
            elif stale.get('pid')!=os.getpid() or identity(os.getpid())!=stale['start']:
                raise ValueError('Mac Viewer owner changed')
        with self.lock:
            p=self.process;thread=self.thread;self.state.update(phase='stopping',busy=True)
            job=self.native_job
            if native:self.native_stop.set()
            if not native and p and p.poll() is None:
                try:p.stdin.write('stop\n');p.stdin.flush()
                except (OSError,ValueError):pass
        if native and p is not None:
            try:self._cancel_native(p,expected_token)
            except (OSError,ValueError,AttributeError):pass
        if thread and thread.is_alive():thread.join(timeout=8 if native else 15)
        if native and job is not None and (thread and thread.is_alive()):
            self._set(native_release='unconfirmed')
            job.terminate_and_wait(timeout=7)
            thread.join(timeout=7)
        if thread and thread.is_alive():raise ValueError('官方可视化仍在退出 / Official visualization is still closing')
        if native and p is not None and self.state.get('native_release')!='graceful':
            raise ValueError('官方画面未确认正常释放，已回收的会话不能作为转接成功 / Official Viewer graceful release is unconfirmed; reclaimed sessions do not confirm handover')
        with gate(self.folder):
            stale=reservation(self.folder)
            if stale and stale.get('token')!=expected_token:
                # A completed old stop must never terminate a subsequent
                # session that acquired the now-free handover marker.
                return self.snapshot()
            if stale:
                if stale.get('kind')!='viz':raise ValueError('另一个 CLI 操作正在进行 / Another CLI operation is in progress')
                if stale.get('backend')=='macos_native':
                    from native_cli_macos import group_exited
                    if self.native_job and not self.native_job.close(timeout=7):
                        raise ValueError('Mac Viewer cleanup remains unconfirmed')
                    if not stale.get('child_start') or not group_exited(stale.get('child_pid')):
                        raise ValueError('Mac Viewer group exit is unconfirmed')
                elif stale.get('backend')=='windows_native':
                    # Never act on a live other workspace or an arbitrary job.
                    if identity(stale.get('pid'))==stale.get('start'):
                        if stale.get('token')!=self.token:raise ValueError('Stop in the owning workspace')
                        if self.native_job and not self.native_job.close(timeout=7):raise ValueError('Native CLI cleanup remains unconfirmed')
                    from windows_process_job import recover_viz_job
                    expected='Local\\HandWorkbench-OfficialViz-'+str(stale.get('token',''))
                    if stale.get('job_name')!=expected or not recover_viz_job(expected,timeout=7):raise ValueError('Native CLI cleanup remains unconfirmed')
                else:
                    from bridge_config import load_config
                    result=subprocess.run(self._command(load_config(),'--stop','/tmp/hand-workbench-official-viz'),capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    if result.returncode:raise ValueError('无法确认旧 CLI 会话退出 / Previous CLI session cleanup not confirmed')
                    try:confirmed=json.loads(result.stdout)
                    except (ValueError,TypeError):raise ValueError('Invalid CLI cleanup confirmation') from None
                    if confirmed.get('cleanup_confirmed') is not True:raise ValueError('CLI cleanup remains unconfirmed')
                if not self._close_transport():raise ValueError('Viewer relay cleanup remains unconfirmed')
                release(stale.get('token'),self.folder)
        with self.lock:
            if self.token not in (None,expected_token):return self.snapshot()
            if native:self.native_job=None;self.process=None;self.token=None
            self.state.update(phase='idle',busy=False,active=False,viewer_url=None,error=None,viewer_error=None)
        return self.snapshot()

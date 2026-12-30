"""Plan a dedicated Windows Ethernet path from this scan's official UDP reports.

A report may nominate an endpoint only. Windows must independently prove the
physical port, uniqueness and continued scan ownership before changing routes.
"""
from datetime import datetime
import ipaddress
import re
import secrets
import time
import uuid

import device_network as net
from official_device_discovery import DiscoveryDeferred, DiscoveryCleanupUnconfirmed, DiscoveryNetworkChanged
from zenoh_route import valid_data_port

# Serialized by device_network._setup_lock. Do not prompt in a loop after a refusal.
_scope = None
_attempts = {}
_types = {'wuji_glove':'WG1', 'wuji_hand':'WH1', 'wuji_hand_2':'WH2'}
_conflict = '多个设备或网口的地址有冲突，请核对接线和设备地址 / Conflicting Ethernet device addresses. Check cabling and addresses.'
_failed = '无法核实专用网口，请检查接线后重新查找 / Could not verify a dedicated port. Check cabling and find devices again.'


def _report(row, now):
    if not isinstance(row,dict):
        return None
    sn,kind=row.get('sn'),row.get('device_type')
    if (not isinstance(sn,str) or not re.fullmatch('[A-Za-z0-9_-]{4,80}',sn)
            or not isinstance(kind,str) or kind not in _types or not sn.startswith(_types[kind])
            or row.get('serial',sn)!=sn or row.get('transport')!='udp'
            or row.get('handedness') not in ('left','right')
            or row.get('side',row['handedness'])!=row['handedness']
            or row.get('status') not in (None,'unroutable','available','online','reachable')
            or row.get('conflict') or row.get('in_use') or row.get('error')):
        return None
    from device_inventory import _one
    normalized,_=_one(row,'official_cli',now,now,30)
    if not normalized or normalized['kind_source']!='device' or normalized['side_source']!='device':
        return None
    address=row.get('address')
    match=isinstance(address,str) and re.fullmatch(r'udp://(192\.168\.[0-9]{1,3}\.[0-9]{1,3}):([1-9][0-9]{0,4})',address)
    if not match or not valid_data_port(int(match[2])):
        return None
    try:
        ip=ipaddress.IPv4Address(match[1])
        seen=datetime.fromisoformat(row.get('last_seen'))
        if (not seen.tzinfo or not 0 <= now-seen.timestamp() < 30 or ip.packed[-1] in (0,255)
                or row.get('ip',str(ip))!=str(ip)):
            return None
    except (TypeError,ValueError,OverflowError,OSError):
        return None
    return str(ip),sn


def _targets(rows):
    now=time.time()
    targets={}
    claims={}
    serials={}
    notice=None
    for row in rows:
        if not isinstance(row,dict):
            return {},_conflict,set()
        for sn in {x for x in (row.get('serial'),row.get('sn')) if isinstance(x,str)}:
            serials[sn]=serials.get(sn,0)+1
        for address in {str(row.get(k,'')).removeprefix('udp://').split(':')[0] for k in ('address','ip')}:
            claims[address]=claims.get(address,0)+1
        pair=_report(row,now)
        if not pair:
            if row.get('status')=='conflict':notice=_conflict
            continue
        host,sn=pair
        targets[host]=sn
    for host,sn in list(targets.items()):
        if claims[host]!=1 or serials[sn]!=1:
            del targets[host]
            notice=_conflict
    return targets,notice,set(claims)


def _ports(adapters,table,host,targets):
    network=ipaddress.IPv4Network(host+'/24',strict=False)
    occupied={str(ipaddress.IPv4Interface(x).ip) for x in table['addresses']}
    if host in occupied:
        raise ValueError(_conflict)
    used=occupied.union(targets)
    ports=[]
    for row in adapters:
        if row.get('ethernet') is not True or row.get('up') is not True:
            continue
        guid,index=net._adapter_guid(row.get('id')),row.get('index')
        ips=[ipaddress.IPv4Interface(v) for v in row['addresses']]
        own=[a for a in ips if a.ip in network]
        if (row.get('gateway') is not False or
                any(not a.ip.is_link_local and (a.network.prefixlen!=24 or a.ip.packed[:2]!=bytes((192,168))) for a in ips)):
            if own:raise ValueError(_conflict)
            continue
        if (not guid or type(index) is not int or not 0<index<=0xffffff or
                index not in table['interface_indices'] or net._index_owners(table,index)!={guid}):
            raise ValueError(_conflict)
        if own:
            if len(own)!=1 or str(own[0]) not in row.get('probe_addresses',row['addresses']):
                raise ValueError(_conflict)
            source=str(own[0].ip)
        else:
            if row.get('saved_address') and all(a.ip.is_link_local for a in ips):
                continue
            pool=[str(network[n]) for n in range(50,100) if str(network[n]) not in used]
            if not pool:raise ValueError(_failed)
            source=secrets.choice(pool)
            used.add(source)
        ports.append((guid,index,source,bool(own)))
    if len(ports)>8 or any(len({p[n] for p in ports})!=len(ports) for n in range(3)):
        raise ValueError(_conflict)
    return sorted(ports)


def _previous(directory,host,route,ports):
    if not directory.is_dir() or directory.is_symlink() or directory.is_junction():
        return None
    for path in directory.glob('observed-*.json'):
        if not re.fullmatch('observed-[0-9a-f]{32}.json',path.name):continue
        try:row=net._route_record(path)
        except (OSError,ValueError):continue
        if (row.get('kind')=='observed-device-v1' and re.fullmatch('[0-9]{16,20}',str(row.get('boot')))
                and row.get('ok') is True and row.get('persistent') is False and row.get('device')==host
                and row.get('route')==host+'/32' and row.get('route_metric')==5
                and route.get('instance_id') and row.get('route_instance')==route['instance_id']
                and any(exists and net._matches_dock_route(route,index)
                        and (guid,index,ip+'/24')==(row.get('adapter'),row.get('interface_index'),row.get('address'))
                        for guid,index,ip,exists in ports)):
            return path
    return None


def _plan(adapters,host,targets,directory,unroutable):
    from windows_ethernet import probe_observed
    table=next((a for a in adapters if 'interface_ids' in a),None)
    if not table or not {'addresses','routes','persistent_routes','interface_indices'}<=table.keys():
        raise ValueError(_failed)
    ports=_ports(adapters,table,host,targets)
    if not ports:return None
    active,saved=net._device_routes(table,host+'/32')
    existing=[p for p in ports if p[3]]
    if not unroutable and len(existing)==1 and len(ports)==1 and not active and not saved:
        return None
    matches=[i for _,i,src,_ in existing if probe_observed(i,src,host)]
    if len(matches)>1:raise ValueError(_conflict)
    if matches:
        best=matches[0]
        if (len(active)==1 and active[0].get('index')==best and active[0].get('next_hop')=='0.0.0.0'
                and (not saved or (len(saved)==1 and saved[0].get('index')==best and saved[0].get('next_hop')=='0.0.0.0'))):
            return None
        if len(existing)==1 and not active and not saved:
            if unroutable:raise ValueError(_conflict)
            return None
    if saved or len(active)>1:raise ValueError(_conflict)
    previous=_previous(directory,host,active[0],ports) if active else None
    if active and not previous:raise ValueError(_conflict)
    if not matches and len(existing)==len(ports):
        raise ValueError(_failed)
    return dict(advertised_device=host,ports=ports,receipt=previous)


def apply(plan,folder,token):
    from runtime_paths import RESOURCE
    directory=folder/'network'
    directory.mkdir(exist_ok=True)
    if directory.is_symlink() or directory.is_junction() or folder.resolve()!=folder:
        raise ValueError(_failed)
    result=directory/('observed-'+uuid.uuid4().hex+'.json')
    specs=';'.join(f'{guid},{idx},{src}' for guid,idx,src,_ in plan['ports'])
    args=['-ScanMarker',str(folder/'session.json'),'-ScanToken',token,'-ResultFile',str(result),
          '-DeviceAddress',plan['advertised_device'],'-Adapters',specs,'-ValidUntil',str(plan['until'])]
    if plan['receipt']:args+=['-PreviousReceiptPath',str(plan['receipt'])]
    net._run_elevated_route_script(RESOURCE/'network_observed.ps1',args)
    return net._route_record(result)


def _confirmed(plan,result):
    host=plan['advertised_device']
    ports=plan['ports']
    winners=[p for p in ports if (p[0],p[1],p[2]+'/24')==(
        result.get('adapter'),result.get('interface_index'),result.get('address'))]
    if (result.get('kind')!='observed-device-v1' or result.get('route_metric')!=5
            or result.get('gateway_changed') is not False or result.get('motors_started') is not False
            or not re.fullmatch(r'[0-9A-Fa-f][02468AaCcEe](?:-[0-9A-Fa-f]{2}){5}',str(result.get('mac')))
            or result['mac']=='00-00-00-00-00-00'
            or result.get('ok') is not True or result.get('persistent') is not False
            or result.get('device')!=host or len(winners)!=1):
        return False
    guid,index,source,existing=winners[0]
    if result.get('temporary_address')!=(None if existing else source+'/24'):return False
    current=net.read_windows()
    table=next((a for a in current if 'interface_ids' in a),None)
    if not table or net._index_owners(table,index)!={guid}:return False
    if not any(a.get('index')==index and net._adapter_guid(a.get('id'))==guid and a.get('up') is True
               and a.get('gateway') is False and source+'/24' in a.get('probe_addresses',a.get('addresses',()))
               for a in current):
        return False
    active,saved=net._device_routes(table,host+'/32')
    if saved:return False
    if not result.get('route'):
        return not active and not any(i!=index and ready for _,i,_,ready in ports)
    return (result['route']==host+'/32' and len(active)==1 and net._matches_dock_route(active[0],index)
            and bool(result.get('route_instance')) and active[0].get('instance_id')==result['route_instance'])


def recover(folder,token,revision,cancelled,check_idle,rows,retry,link_scope):
    global _scope
    targets,notice,claimed=_targets(rows)
    if not targets:return notice
    advertised={row['sn']:row for row in rows if isinstance(row.get('sn'),str)}
    scope=(folder,link_scope if link_scope is not None else revision)
    if scope!=_scope or retry:
        _attempts.clear()
        _scope=scope
    check_idle()
    adapters=net.read_windows()
    for host,serial in sorted(targets.items()):
        if cancelled():return None
        key=(host,serial)
        row=advertised[serial]
        try:
            plan=_plan(adapters,host,claimed,folder/'network',row.get('status')=='unroutable')
        except (KeyError,OSError,ValueError) as error:
            notice=_conflict if str(error)==_conflict else _failed
            continue
        if not plan:
            _attempts.pop(key,None)
            continue
        if key in _attempts:
            notice=_attempts[key]
            continue
        check_idle()
        if cancelled() or not _report(row,time.time()):return _failed
        plan['until']=int(datetime.fromisoformat(row['last_seen']).timestamp())+30
        def expired():
            return cancelled() or time.time()>=plan['until']
        _attempts[key]=_failed
        try:
            result=net._recover_with_cancellation(plan,folder,token,expired)
            if cancelled():return None
            check_idle()
            if not _confirmed(plan,result):return _failed
        except (DiscoveryCleanupUnconfirmed,DiscoveryDeferred):raise
        except (OSError,ValueError,RuntimeError):return _failed
        del _attempts[key]
        # Also retire a scan after route-only changes, which do not change the IPv4 list.
        raise DiscoveryNetworkChanged('Device network changed; refresh the official device list')
    return notice

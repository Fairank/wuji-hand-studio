"""Fresh read-only discovery; never reuse a previous serial or start motion."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from device_profiles import profile
from zenoh_route import DeviceRoute, endpoint, managed_wsl, route_endpoints, strip_udp_prefix

HAND2_SERIAL = re.compile(r'WH2([JK])[A-Z][0-9]{11}')


class SelectionRequired(RuntimeError):
    def __init__(self, devices):
        super().__init__('发现多只灵巧手，请选择设备 / Select one of the discovered hands')
        self.devices = devices


class HandUnavailableBeforeConnect(RuntimeError):
    """The selected hand never reached the SDK open call."""


class HandRouteCleanupUnconfirmed(RuntimeError):
    def __init__(self,bundle,hand=None):
        self.bundle=bundle;self.hand=hand
        super().__init__('灵巧手查找通路退出未确认，请断开原会话后重试 / Hand search route cleanup is unconfirmed; disconnect the owning session')


_SDK_TYPES = {'devicetype.wujihand', 'devicetype.wujihand2', 'devicetype.wujiglove'}


def _collect(found, devices, *, typed_only=False):
    """Keep each explicit type for the entire scan, coalescing only its routes."""
    for device in devices:
        sn = getattr(device, 'sn', None)
        device_type = getattr(device, 'device_type', None)
        address = getattr(device, 'address', None)
        if not sn or device_type is None or address is None:
            continue
        sn, address = str(sn), str(address)
        kind = str(device_type).lower().replace('_', '')
        if kind not in _SDK_TYPES:
            if typed_only or sn in found:
                continue
            # Legacy routed hand lookup accepts an Unknown advertisement
            # with an exact Zenoh serial. It never beats an explicit type.
            kind = None
        if address.startswith('zenoh://') and address != 'zenoh://' + sn:
            continue
        group = found.setdefault(sn, {})
        group.pop(None, None)
        group[kind] = SimpleNamespace(sn=sn, address=address, device_type=device_type)


def unambiguous_advertisements(devices, *, seen=None):
    """A direct SDK selector must not open either side of a collision."""
    found = {}
    _collect(found, devices)
    result = []
    for sn, group in found.items():
        if seen is not None:
            # Retain type evidence across the read window, never old addresses.
            kinds = seen.setdefault(sn, set())
            kinds.update(kind for kind in group if kind is not None)
            if len(kinds) > 1 or (None in group and kinds and 'devicetype.wujihand2' not in kinds):
                continue
        if len(group) == 1:
            result.append(next(iter(group.values())))
    return result


def _hand_rows(devices):
    for device in devices:
        sn, address = str(device.sn), str(device.address)
        kind = str(device.device_type).lower().replace('_', '')
        match = HAND2_SERIAL.fullmatch(sn)
        if kind == 'devicetype.wujihand2' or (kind == 'devicetype.unknown' and match and address == 'zenoh://' + sn):
            generation = 'hand2'
        elif kind == 'devicetype.wujihand':
            generation = 'hand1'
        else:
            continue
        yield dict(serial=sn, address=address, generation=generation,
                   side_hint=('left' if match[1] == 'J' else 'right') if match else None)


def candidates(devices, *, seen=None):
    return sorted(_hand_rows(unambiguous_advertisements(devices, seen=seen)), key=lambda x:x['serial'])


class Routes:
    def __init__(self): self.routes = []

    def open(self, address, serial='', check=lambda: None):
        """Set up only protocol routes in parallel. SDK operations stay on the owner."""
        match = HAND2_SERIAL.fullmatch(serial)
        side = 'right' if match and match[1] == 'K' else 'left'
        for selected in ([side] if address or match else ['left', 'right']):
            for value in route_endpoints(address, selected, serial):
                check()
                self.routes.append(DeviceRoute(value, selected))

        def open_route(route):
            check()
            try:
                route.open()
                return True
            except RuntimeError:
                return False  # Retain even partially opened routes for confirmed cleanup.
        if len(self.routes) == 1:
            return int(open_route(self.routes[0]))
        with ThreadPoolExecutor(max_workers=len(self.routes), thread_name_prefix='Hand discovery route') as pool:
            return sum(pool.map(open_route, self.routes))

    def close(self):
        remaining=[]
        for route in self.routes:
            try:
                if route.close() is False:raise RuntimeError('Route close was not acknowledged')
            except Exception:remaining.append(route)
        self.routes=remaining
        if remaining:raise HandRouteCleanupUnconfirmed(self)
        return True


def scan_only(manager,address='',*,include_gloves=False,cancelled=None):
    """Read discovery advertisements without connecting to or enabling a hand."""
    bundle=Routes()
    def check():
        if cancelled is not None and cancelled():raise RuntimeError('Hand discovery cancelled')
    try:
        check()
        if managed_wsl():
            bundle.open(address, check=check)
            check()
        elif address:
            endpoint(address, 'left')
        found={};deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            check()
            advertisements=list(manager.scan())
            check()
            _collect(found, advertisements, typed_only=include_gloves)
            time.sleep(.1)
        check()
        ads = [d for group in found.values() if include_gloves or len(group) == 1 for d in group.values()]
        rows = list(_hand_rows(ads))
        if include_gloves:
            import wuji_sdk as sdk
            from glove_discovery import scan_gloves
            rows.extend(dict(item, device_type='wuji_glove')
                        for item in scan_gloves(manager, sdk, ads, allow_direct=False))
            # Preserve the evidence for the shared inventory's conflict check,
            # including when the native CLI reports the same serial.
            for row in rows:
                if len(found[row['serial']]) > 1:
                    row['sdk_identity_conflict'] = True
        return sorted(rows, key=lambda r:r['serial'])
    finally:bundle.close()


def _current_hands(manager, serial, requested, seen):
    """Do not let last-row coalescing hide a conflicting concrete locator."""
    host = requested.partition(':')[0]
    ads = list(manager.scan())
    rows = candidates(ads, seen=seen)
    endpoints = {}
    owners = {}
    for ad in ads:
        sn = str(getattr(ad, 'sn', '') or '')
        address = strip_udp_prefix(str(getattr(ad, 'address', '')))
        if not sn or not address[:1].isdigit() or ':' not in address:
            continue
        try:
            value = endpoint(address, 'left')
        except ValueError:
            if sn == serial or not serial and (not host or address.partition(':')[0] == host):
                raise HandUnavailableBeforeConnect('无效的设备数据端口 / Invalid device data port') from None
            continue
        owners.setdefault(value.partition(':')[0], set()).add(sn)
        if str(getattr(ad, 'device_type', '')).lower().replace('_', '') == 'devicetype.wujihand2':
            endpoints.setdefault(sn, set()).add(value)
    if host and serial and owners.get(host, set()) - {serial}:
        raise HandUnavailableBeforeConnect('设备地址冲突，请重新查找 / Another device advertised this address.')
    for row in rows:
        sn = row['serial']
        if row['generation'] != 'hand2' or sn not in endpoints or serial and sn != serial:
            continue
        locations = endpoints[sn]
        ips = {value.partition(':')[0] for value in locations}
        if serial and host and (host not in ips or ':' in requested and requested not in locations):
            raise HandUnavailableBeforeConnect('所选设备地址已变化 / Selected hand address has changed.')
        if host and host not in ips:
            continue
        if len(locations) > 1 or any(len(owners[ip]) > 1 for ip in ips):
            raise HandUnavailableBeforeConnect('设备地址冲突，请重新查找 / Conflicting device addresses. Search again.')
        row['address'] = next(iter(locations))
    return rows


def connect_discovered(manager, address='', serial='', use_routes=None):
    """Address restricts endpoints. Ambiguity always needs a fresh serial choice."""
    bundle = Routes();hand = None
    try:
        routed = managed_wsl() if use_routes is None else use_routes
        target = endpoint(address, 'left') if address else ''
        host = target.partition(':')[0]
        bare = bool(target and ':' not in strip_udp_prefix(address))
        requested = host if bare else target
        match = HAND2_SERIAL.fullmatch(serial or '')
        usb = None
        seen = {}
        if routed and not target and serial and not match:
            # Only an explicit serial with a typed, current USB observation
            # can skip the otherwise necessary Ethernet discovery routes.
            usb = next((d for d in candidates(manager.scan(), seen=seen) if d['serial']==serial
                        and d['generation']=='hand1' and d['address'].startswith('usb://')),None)
        opened_routes = 0
        direct = []
        if routed and bare:
            # A bare IP is a host filter, not evidence of a particular port.
            # A matching current SDK locator needs no extra protocol session.
            direct = [row for row in _current_hands(manager, serial, requested, seen)
                      if row['generation'] == 'hand2' and (not serial or row['serial'] == serial)
                      and strip_udp_prefix(row['address']).startswith(host + ':')]
        if routed and usb is None and not direct:
            opened_routes = bundle.open(address, serial)
            if target and not opened_routes:
                raise HandUnavailableBeforeConnect('指定设备地址无协议回应 / No response from the specified address')
        if usb is not None:
            devices = [usb]
        elif direct:
            devices = direct
        else:
            deadline = time.monotonic() + 3
            while True:
                devices = _current_hands(manager, serial, requested, seen)
                if target:
                    devices = [d for d in devices if d['generation']=='hand2' and (
                               strip_udp_prefix(d['address']) == target or
                               bare and strip_udp_prefix(d['address']).startswith(host + ':') or
                               routed and opened_routes and serial and d['serial'] == serial
                               and d['address'] == 'zenoh://' + serial)]
                # Another hand may advertise before the explicitly selected one.
                # Keep the original bounded discovery window for that exact serial.
                ready = any(d['serial'] == serial for d in devices) if serial else bool(devices)
                if ready or time.monotonic() >= deadline:break
                time.sleep(.1)
        if not devices:
            raise HandUnavailableBeforeConnect('未发现灵巧手，请检查电源、网线或填写自定义地址 / No hand discovered')
        if serial:
            selected = next((d for d in devices if d['serial'] == serial), None)
            if selected is None:raise HandUnavailableBeforeConnect('所选设备已离线，请重新发现 / Selected device is no longer available')
        # Excluding a conflicting serial must not turn an ambiguous scan
        # into permission to open the only remaining hand automatically.
        elif len(devices) == 1 and not any(len(kinds) > 1 for kinds in seen.values()):selected = devices[0]
        else:raise SelectionRequired(devices)
        hand = manager.connect(sn=selected['serial'], device_name='wuji_hand_2' if selected['generation']=='hand2' else 'wuji_hand')
        actual = str(hand.handedness().get() if selected['generation']=='hand2' else hand.handedness_name()).lower().removeprefix('handedness.')
        if actual not in ('left', 'right') or (selected['side_hint'] and selected['side_hint'] != actual):
            raise RuntimeError('设备左右手身份不一致 / Device handedness did not verify')
        if str(hand.serial_number) != selected['serial']:
            raise RuntimeError('设备编号与发现结果不一致 / Device serial did not verify')
        verified = profile(selected['generation'] + '_' + actual)
        return hand, bundle, verified
    except Exception as error:
        retained=None
        if hand is not None:
            try:
                if hand.disconnect() is False:raise RuntimeError('Hand disconnect was not acknowledged')
            except Exception:retained=hand
        try:bundle.close()
        except HandRouteCleanupUnconfirmed as cleanup:
            cleanup.hand=retained
            raise cleanup from error
        if retained is not None:raise HandRouteCleanupUnconfirmed(bundle,retained) from error
        raise

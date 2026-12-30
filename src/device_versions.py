"""Read existing SDK metadata and recognize documented update notifications.

These observations are display-only. They never authorize an upgrade, select a
firmware package, or open a device. Unknown metadata/report formats stay unknown.
"""
import json
import re


CHECK_DOCUMENTATION = 'https://docs.wuji.tech/docs/en/wuji-cli/latest/firmware-upgrade/'
_HEADINGS = ['SN', 'Device Type', 'Current', 'Latest', 'Status']
_DEVICE_TYPES = frozenset(('wuji_glove', 'wuji_hand', 'wuji_hand_2'))
_VERSION = re.compile(r'(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\Z')
_SGR = re.compile(r'\x1b\[[0-9;]*m')


def _plain(value, limit):
    return (type(value) is str and 0 < len(value) <= limit
            and value == value.strip() and all(32 <= ord(c) <= 126 for c in value))


def read_handle_version(handle, expected_sn):
    """Sample ``handle.info`` once on its owner thread; issue no SDK RPC.

    Official DeviceInfo exposes string serial_number and firmware_version. Do
    not replace this with version().get(), re-connect, or decode Hand 1's packed
    integer version. A metadata problem must not turn a good connection into a
    failure or attribute another device's firmware to the selected serial.
    """
    if not _plain(expected_sn, 128):
        return None
    try:
        info = handle.info
        if info is None:
            return None
        serial = info.serial_number
        version = info.firmware_version
        if serial != expected_sn or not _plain(serial, 128) or not _plain(version, 128):
            return None
        return dict(serial=serial, firmware_version=version, source='sdk_handle_info')
    except Exception:
        return None


def _firmware_report(text):
    if type(text) is not str or len(text) > 262144:
        return None
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:raise ValueError('Duplicate official report field')
            result[key] = value
        return result
    def invalid(value):raise ValueError('Non-finite official report value')
    try:
        value = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    except (TypeError, ValueError, RecursionError):
        return None
    if type(value) is not dict:
        return None
    devices = value.get('devices')
    # --sn is an exact single-device operation. A broader/mixed report is not
    # accepted as authority for either a reminder or the confirmation entry.
    if type(devices) is not list or len(devices) != 1 or type(devices[0]) is not dict:
        return None
    return value


def _check_row(text, expected_sn, expected_type):
    if (not _plain(expected_sn, 128)
            or (expected_type is not None and (type(expected_type) is not str or expected_type not in _DEVICE_TYPES))):
        return None
    value = _firmware_report(text)
    # 12.21 may suggest a command. It never determines our arguments or scope.
    if (value is None or set(value) - {'devices', 'next_command'}
            or value.get('next_command') is not None and not _plain(value['next_command'], 2048)):
        return None
    row = value['devices'][0]
    kind = row.get('device_type')
    if (row.get('sn') != expected_sn or type(kind) is not str or kind not in _DEVICE_TYPES
            or (expected_type is not None and kind != expected_type)):
        return None
    # CLI 12.21 includes a per-device hint in some successful checks.
    # Never pass a suggestion into a command or use it to choose the target.
    if 'hint' in row and row.get('error') is None and row.get('status') in (
            'update_available','update available','up_to_date','up to date','unchanged','ahead'):
        hint=row['hint']
        if value.get('next_command') not in (None,hint):
            return None
        if hint is not None and (row['status'] not in ('update_available','update available')
                or hint!='wuji firmware update --sn '+expected_sn):
            return None
        row={k:v for k,v in row.items() if k!='hint'}
    return row


def parse_official_check_json(text, expected_sn, expected_type=None):
    """Read an exact-SN version notice, with no error or mixed component versions."""
    row = _check_row(text, expected_sn, expected_type)
    fields = {'sn', 'device_type', 'current_version', 'latest_version', 'status', 'error'}
    if row is None or set(row) != fields or row['error'] is not None:
        return None
    serial, kind = row['sn'], row['device_type']
    current, latest, status = row['current_version'], row['latest_version'], row['status']
    if (type(current) is not str or type(latest) is not str
            or _VERSION.fullmatch(current) is None or _VERSION.fullmatch(latest) is None):
        return None
    before, after = tuple(map(int,current.split('.'))), tuple(map(int,latest.split('.')))
    available = status in ('update available', 'update_available')
    if available:
        if after <= before:return None
    elif status == 'ahead':
        if before <= after:return None
    elif status in ('up_to_date', 'unchanged'):
        if before != after:return None
    elif status != 'up to date' or before < after:
        return None
    return dict(serial=serial, device_type=kind, current=current, latest=latest,
                update_available=available)


def observe_official_check_failure(text, expected_sn, expected_type):
    """Keep exact-device facts from a failed check, never update authority.

    A catalog failure can coexist with a valid current firmware read. This
    separate observation must not enter the success/reminder/recovery parsers.
    In particular, a missing latest version cannot mean "up to date".
    """
    row = _check_row(text, expected_sn, expected_type)
    required = {'sn', 'device_type', 'current_version', 'latest_version', 'status', 'error'}
    if expected_type is None or row is None or not required <= set(row):
        return None
    current, latest, error = row['current_version'], row['latest_version'], row['error']
    extra = set(row) - required
    reason = row['status']
    if reason == 'last_update_failed':
        history = {'last_update_target', 'last_update_result', 'last_failed_stage', 'last_failure_cause'}
        if (extra - history - {'hint'} or row.get('last_update_result') not in ('failed','unknown','incomplete')
                or any(type(row[key]) is not str for key in extra)
                or 'last_update_target' in row and not _VERSION.fullmatch(row['last_update_target'])):
            return None
        error = 'Last update failed: ' + ' / '.join(row[key] for key in
            ('last_update_result', 'last_update_target', 'last_failed_stage', 'last_failure_cause') if key in row)
    elif reason in ('busy', 'unreachable', 'no_firmware', 'unavailable', 'not_checked'):
        if extra - {'hint'} or error is not None and type(error) is not dict:
            return None
        error = error.get('message') if error else reason
    elif reason != 'failed' or extra:
        return None
    if (current is not None and (type(current) is not str or _VERSION.fullmatch(current) is None)
            or latest is not None and (type(latest) is not str or _VERSION.fullmatch(latest) is None)
            or type(error) is not str or not error.strip() or len(error) > 8192
            or any(ord(c) < 32 and c not in '\n\t' or ord(c) == 127 for c in error)):
        return None
    result = dict(serial=expected_sn, device_type=expected_type, current=current,
                  latest=None, status='failed', error=error, catalog_available=False)
    if reason != 'failed':
        result['reason'] = reason
    return result


def failed_update_readback(text, expected_sn, expected_type):
    """A fresh 12.21 check can repeat a failed history entry indefinitely.

    Only after an exited process and zero check exit code, retain a current
    version in this precise case. It cannot authorize a new attempt or success.
    """
    if expected_type not in ('wuji_hand_2','wuji_glove'):return None
    row=_check_row(text,expected_sn,expected_type)
    if (not row or row.get('status')!='last_update_failed' or row.get('error') is not None
            or not row.get('current_version')):return None
    failed=observe_official_check_failure(text,expected_sn,expected_type)
    if failed and failed.get('current') and failed.get('reason')=='last_update_failed':
        return failed
    return None


def matches_firmware_preflight(text, checked):
    """Require one 12.21 dry run matching both versions in the selected check."""
    report = _firmware_report(text)
    if (not checked or checked.get('update_available') is not True or report is None
            or set(report) - {'devices', 'dry_run', 'status', 'reason'}
            or report.get('dry_run') is not True or report.get('status') != 'would_update'
            or report.get('reason') is not None):
        return False
    row = report['devices'][0]
    return (not set(row) - {'sn', 'status', 'firmware_before', 'firmware_after', 'target_version',
                            'firmware_git_hash_before', 'duration_s', 'detail', 'joints_disabled'}
            and row.get('sn') == checked['serial'] and row.get('status') == 'would_update'
            and row.get('firmware_before') == checked['current'] and row.get('target_version') == checked['latest']
            and row.get('joints_disabled') is None and row.get('duration_s') is None
            and (row.get('detail') is None or type(row['detail']) is str)
            and ('firmware_git_hash_before' not in row or _plain(row['firmware_git_hash_before'],128))
            and 'firmware_after' in row and row['firmware_after'] is None)


def parse_official_resource_json(text, expected_path):
    """Strict string-valued Glove resource response; never accepts a catalog."""
    if type(text) is not str or len(text) > 4096 or expected_path not in ('serial_number', 'firmware_version'):
        return None
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:raise ValueError('Duplicate resource field')
            result[key] = value
        return result
    def invalid(value):raise ValueError('Non-finite resource field')
    try:value = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, TypeError, RecursionError):return None
    if type(value) is not dict or set(value) != {'path', 'value'} or value['path'] != expected_path:
        return None
    result = value['value']
    if not _plain(result, 128):return None
    if expected_path == 'serial_number':
        return result if re.fullmatch(r'WG1[JK][A-Z0-9]{12}', result) else None
    return result if _VERSION.fullmatch(result) else None


def parse_official_check_report(text, expected_sn, expected_type=None):
    """Read the verified JSON or the publicly documented human table only."""
    return (parse_official_check_json(text, expected_sn, expected_type)
            or parse_official_check_table(text, expected_sn, expected_type))


def parse_official_check_table(text, expected_sn, expected_type=None):
    """Recognize only the public CLI ``upgrade --check`` table, for reminders.

    The input must come from a successful, exact-serial, read-only official CLI
    check. JSON envelopes/keys are deliberately not guessed. The caller keeps
    CLI identity, observation time, device revision and ownership provenance;
    this parser's result is never a write plan or an upgrade completion verdict.
    """
    if (not _plain(expected_sn, 128) or type(text) is not str or len(text) > 262144
            or (expected_type is not None and (type(expected_type) is not str or expected_type not in _DEVICE_TYPES))):
        return None
    text = _SGR.sub('', text).replace('\r\n', '\n')
    if any(ord(c) < 32 and c not in '\n\t' or ord(c) == 127 for c in text):
        return None
    lines = text.splitlines()
    if len(lines) > 2048 or any(len(line) > 4096 for line in lines):
        return None

    def cells(line):
        line = line.strip()
        if not (line.startswith('│') and line.endswith('│')):
            return None
        result = [part.strip() for part in line[1:-1].split('┆')]
        return result if len(result) == 5 else None

    headers = [i for i, line in enumerate(lines) if cells(line) == _HEADINGS]
    if len(headers) != 1:
        return None
    observations = {}
    closed = False
    for line in lines[headers[0]+1:]:
        line = line.strip()
        if line.startswith('└') and line.endswith('┘'):
            closed = True
            break
        if ((line.startswith('╞') and line.endswith('╡'))
                or (line.startswith('├') and line.endswith('┤'))):
            continue
        row = cells(line)
        if row is None:
            return None
        serial, kind, current, latest, status = row
        if (not _plain(serial, 128) or serial in observations or kind not in _DEVICE_TYPES
                or _VERSION.fullmatch(current) is None or _VERSION.fullmatch(latest) is None
                or status not in ('update available', 'up to date')):
            return None
        before = tuple(int(p) for p in current.split('.'))
        after = tuple(int(p) for p in latest.split('.'))
        available = status == 'update available'
        if (available and after <= before) or (not available and after > before):
            return None
        observations[serial] = dict(serial=serial, device_type=kind, current=current,
                                    latest=latest, update_available=available)
    if not closed:
        return None
    observation = observations.get(expected_sn)
    if observation is None or (expected_type is not None and observation['device_type'] != expected_type):
        return None
    return observation

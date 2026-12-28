"""Copy an SDK recording from its original reader, without another SDK connection."""
import hashlib
import os
from pathlib import PurePosixPath
import re
import tempfile
import threading

MAX_BYTES = 128 * 1024 * 1024
MAGIC = b'\x89MCAP0\r\n'
_REPLICA_SLOTS = threading.BoundedSemaphore(2)
REPLAY_SLOT = threading.BoundedSemaphore(1)
_FINISHED = threading.Condition()
_IN_FLIGHT = {}


def close_reader(client):
    """Drain only this reader's pending file copies before transport shutdown."""
    with _FINISHED:
        _FINISHED.wait_for(lambda: all(c is not client for c in _IN_FLIGHT.values()), timeout=16.)
    return client.close()


def _identity(report):
    meta = report['mcap']
    size, digest = meta.get('file_size'), meta.get('sha256')
    device = report.get('device_id')
    if (meta.get('status') != 'complete' or not isinstance(device, str) or not device
            or device != meta.get('device_id') or type(size) is not int or not 16 < size <= MAX_BYTES
            or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
            or not isinstance(report.get('id'), str) or not re.fullmatch('[0-9a-f]{32}', report['id'])):
        raise ValueError('Incomplete MCAP identity')
    return report['id'], size, digest


def _destination(folder, ident):
    path = folder / (ident + '.mcap')
    if path.resolve() != folder.resolve() / path.name or path.is_symlink():
        raise ValueError('Invalid MCAP destination')
    return path


def _verified(source, size, digest, target=None):
    checksum = hashlib.sha256()
    remaining = size
    start = tail = b''
    while remaining:
        block = source.read(min(1024 * 1024, remaining))
        if not block or len(block) > remaining:
            raise ValueError('Wrong MCAP length')
        if len(start) < 8:
            start = (start + block)[:8]
        tail = (tail + block[-8:])[-8:]
        checksum.update(block)
        if target is not None:
            target.write(block)
        remaining -= len(block)
    if (source.read(1) or start != MAGIC or tail != MAGIC or checksum.hexdigest() != digest):
        raise ValueError('MCAP integrity check failed')


def restore(folder, report):
    """Availability is host-local. Never trust it from a saved or remote report."""
    if not isinstance(report, dict) or not isinstance(report.get('mcap'), dict):
        return report
    meta = report['mcap']
    meta.update(available=False, copying=False)
    try:
        ident, size, digest = _identity(report)
        path = _destination(folder, ident)
        if path.is_file() and path.stat().st_size == size:
            with path.open('rb') as stream:
                _verified(stream, size, digest)
            meta['available'] = True
    except (OSError, ValueError, RuntimeError):
        pass
    return report


def download(folder, report):
    import io
    ident, size, digest = _identity(report)
    data = io.BytesIO()
    with _destination(folder, ident).open('rb') as source:
        _verified(source, size, digest, data)
    return data.getvalue()


def _copy(client, folder, session, ident, size, digest):
    # Build the path exclusively from the pinned launch and the recording ID.
    # Never open paths taken from feedback, an imported file or an HTTP request.
    directory = PurePosixPath(client.agent_directory)
    if (not directory.is_absolute() or '..' in directory.parts
            or not re.fullmatch('(?:[0-9a-f]{16})?', session)):
        raise ValueError('Invalid controller directory')
    remote = directory / 'sessions' / session / ident / 'feedback.mcap'
    folder.mkdir(parents=True, exist_ok=True)
    path = _destination(folder, ident)
    pending = tempfile.NamedTemporaryFile(dir=folder, prefix=ident + '.', suffix='.pending', delete=False)
    try:
        with pending, client.open_sftp() as files:
            if hasattr(files, 'get_channel'):
                files.get_channel().settimeout(15)
            with files.open(str(remote), 'rb') as stream:
                _verified(stream, size, digest, pending)
            pending.flush()
            os.fsync(pending.fileno())
        # Publish once. Even a concurrent duplicate must never overwrite a file.
        os.link(pending.name, path)
    finally:
        os.unlink(pending.name)


def receive(controller, report, client, serial):
    """Called under the controller lock. Never block the feedback reader on a transfer."""
    meta = report['mcap']
    meta.update(available=False, copying=False)
    if meta.get('status') != 'complete':
        return
    try:
        identity = _identity(report)
        session = getattr(client, 'recording_session', '')
        if (client is None or serial != report.get('device_id') or not isinstance(session, str)
                or not _REPLICA_SLOTS.acquire(blocking=False)):
            raise ValueError('Missing MCAP source')
    except ValueError:
        meta['copy_error'] = True
        return

    token = object()
    with _FINISHED:
        _IN_FLIGHT[token] = client

    def done():
        _REPLICA_SLOTS.release()
        with _FINISHED:
            del _IN_FLIGHT[token]
            _FINISHED.notify_all()

    def copy():
        ok = False
        try:
            _copy(client, controller.reports, session, *identity)
            ok = True
        except Exception:
            # The summary and original controller file remain available for recovery.
            pass
        finally:
            done()
            with controller.lock:
                # Mutate only the original row, never look up a newer owner by ID.
                meta.update(available=ok, copying=False, copy_error=not ok)
                if not ok:
                    controller.log('MCAP 本机副本未通过核验，请保留控制端原件 / Local MCAP copy unavailable. Keep the controller file.')

    meta['copying'] = True
    try:
        threading.Thread(target=copy, name='mcap-copy', daemon=True).start()
    except RuntimeError:
        done()
        meta.update(copying=False, copy_error=True)

"""Check and prepare this application's published installer; never execute it.

No I/O occurs at import or construction. The caller owns idle checks, same-GUID
installation, app exit and restart. ``runner`` is an injectable urllib-style
opener ``runner(Request, timeout=seconds)`` returning a streaming response.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.client import HTTPResponse, IncompleteRead
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.parse import urlsplit,urljoin
from urllib.error import HTTPError,URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from filesystem_commit import path_identity, same_identity


REPOSITORY = 'Fairank/wuji-hand-studio'
REPO_URL = 'https://github.com/' + REPOSITORY
API_URL = 'https://api.github.com/repos/' + REPOSITORY
LATEST_URL = API_URL + '/releases/latest'
MAX_METADATA = 2 * 1024 * 1024
MAX_CHECKSUM = 64 * 1024
MAX_INSTALLER = 1024 * 1024 * 1024
DEFAULT_DOWNLOAD_TIMEOUT = 30 * 60
DEFAULT_METADATA_TIMEOUT = 30
_VERSION = re.compile(r'(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})')
_SHA256 = re.compile(r'[a-fA-F0-9]{64}')


class WorkbenchReleaseError(ValueError):
    """Release metadata, transport or local staging failed verification."""


class _Deadline(WorkbenchReleaseError):
    """The overall download budget expired."""


class _DamagedInstaller(WorkbenchReleaseError):
    """The manifest identifies the expected release, but the bytes are missing or corrupt."""


def _open_response(opener, request, timeout):
    # urllib can raise an HTTPError owning a response before entering "with".
    try:
        return opener(request, timeout=timeout)
    except HTTPError as error:
        error.close()
        raise


def _version(value, *, tag=False):
    if not isinstance(value, str):
        raise WorkbenchReleaseError('Expected a stable X.Y.Z application version')
    match = _VERSION.fullmatch(value[1:] if tag and value.startswith('v') else value)
    if not match or tag and not value.startswith('v'):
        raise WorkbenchReleaseError('Expected a stable vX.Y.Z release tag' if tag else 'Expected a stable X.Y.Z application version')
    return tuple(int(item) for item in match.groups())


def _redirect(url, original, *, asset):
    """Metadata cannot redirect; asset CDN redirects originate at a bound URL."""
    if not isinstance(url, str) or len(url) > 8192:
        raise WorkbenchReleaseError('Invalid release response URL')
    try:
        parsed = urlsplit(url)
        safe = parsed.scheme == 'https' and parsed.username is None and parsed.password is None and parsed.port in (None, 443) and not parsed.fragment
    except ValueError as error:
        raise WorkbenchReleaseError('Invalid release response URL') from error
    if not safe:
        raise WorkbenchReleaseError('Release transport requires trusted HTTPS URLs')
    if url == original:
        return
    if not asset or parsed.hostname not in {'release-assets.githubusercontent.com', 'objects.githubusercontent.com'} or not parsed.path.startswith('/') or parsed.path == '/':
        raise WorkbenchReleaseError('Release request redirected outside trusted GitHub asset storage')


class _RedirectHandler(HTTPRedirectHandler):
    def __init__(self, original, asset):
        self.original, self.asset = original, asset

    def redirect_request(self, request, response, code, message, headers, newurl):
        _redirect(newurl, self.original, asset=self.asset)
        return super().redirect_request(request, response, code, message, headers, newurl)


def _html_redirect(url,original):
    if url==original:return
    prefix=REPO_URL+'/releases/tag/'
    if original!=REPO_URL+'/releases/latest' or not isinstance(url,str) or not url.startswith(prefix):
        raise WorkbenchReleaseError('Release HTML redirected outside this repository latest tag')
    _version(url[len(prefix):],tag=True)


class _HTMLRedirectHandler(HTTPRedirectHandler):
    def __init__(self,original):self.original=original
    def redirect_request(self,request,response,code,message,headers,newurl):
        _html_redirect(newurl,self.original)
        return super().redirect_request(request,response,code,message,headers,newurl)


def _plain(path, *, directory=None):
    """Reject symlinks, Windows junctions/reparse points and unexpected types."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise WorkbenchReleaseError('Update paths must not be filesystem redirects')
    if directory is True and not stat.S_ISDIR(info.st_mode) or directory is False and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise WorkbenchReleaseError('Unexpected update path type')
    return True


def _directory(path, *, create=False):
    for item in [*reversed(path.parents), path]:
        if not _plain(item, directory=True):
            if not create:
                raise WorkbenchReleaseError('Update directory disappeared')
            try:
                item.mkdir()
            except FileExistsError:
                pass
            if not _plain(item, directory=True):
                raise WorkbenchReleaseError('Update directory could not be created')


def _require_owned(owned):
    for path,identity in owned.items():
        if not same_identity(path,identity):
            raise WorkbenchReleaseError('Update staging identity changed; files were preserved')
        _plain(path,directory=identity[2]==stat.S_IFDIR)


def _packet_identity(folder,name):
    _directory(folder)
    entries=[folder,folder/'manifest.json',folder/name]
    return tuple(path_identity(p) for p in entries)


class WorkbenchRelease:
    """A bounded download-only store at data_dir/updates/versions/<version>.

    check() returns public release metadata and an availability flag. prepare()
    accepts that result, its raw ``release`` object, or None to check latest.
    It revalidates every field and atomically commits a version folder only
    after size/hash verification. Existing current/previous pointers are never
    read, changed or used as cleanup targets.
    """
    def __init__(self, data_dir, current_version, *, runner=None, timeout=DEFAULT_DOWNLOAD_TIMEOUT,
                 socket_timeout=15, metadata_timeout=DEFAULT_METADATA_TIMEOUT, max_size=MAX_INSTALLER):
        _version(current_version)
        for value,limit in ((timeout,3600),(socket_timeout,600),(metadata_timeout,600)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= limit:
                raise ValueError('Timeouts must be finite, positive and within their operation limit')
        if type(max_size) is not int or not 0 < max_size <= MAX_INSTALLER:
            raise ValueError('Invalid installer size limit')
        self.data_dir = Path(data_dir).expanduser().absolute()
        self.versions = self.data_dir / 'updates' / 'versions'
        self.current_version, self.runner = current_version, runner
        self.timeout, self.socket_timeout, self.max_size = timeout, socket_timeout, max_size
        self.metadata_timeout = min(metadata_timeout,timeout)

    @staticmethod
    def _cancel(cancel_event, deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise WorkbenchReleaseError('Application update preparation cancelled')
        if time.monotonic() >= deadline:
            raise _Deadline('Application update preparation timed out')

    def _read(self, url, *, limit, deadline, cancel_event, expected=None, output=None, asset=False, progress=None, html=False, with_url=False):
        self._cancel(cancel_event, deadline)
        if not asset and url != LATEST_URL:
            expanded=REPO_URL+'/releases/expanded_assets/'
            if not html or not (url==REPO_URL+'/releases/latest' or url.startswith(expanded)):
                raise WorkbenchReleaseError('Untrusted release metadata endpoint')
            if url.startswith(expanded):_version(url[len(expanded):],tag=True)
        _redirect(url, url, asset=asset)
        request = Request(url, headers={'User-Agent': 'HandWorkbench-ApplicationUpdate', 'Accept': 'text/html' if html else 'application/octet-stream' if asset else 'application/vnd.github+json', 'Accept-Encoding': 'identity'})
        offset=output.tell() if output is not None else 0
        if offset:request.add_header('Range',f'bytes={offset}-')
        opener = self.runner or build_opener(_HTMLRedirectHandler(url) if html else _RedirectHandler(url, asset)).open
        remaining = min(self.socket_timeout, max(.001, deadline - time.monotonic()))
        chunks, total = [], 0
        with _open_response(opener, request, remaining) as response:
            if response.status != 200 and not (offset and response.status==206):
                raise HTTPError(url, response.status, 'GitHub release request failed', response.headers, None)
            final_url=response.geturl()
            if html:_html_redirect(final_url,url)
            else:_redirect(final_url, url, asset=asset)
            if output is not None:
                if response.headers.get('Content-Encoding') not in (None,'identity'):
                    raise WorkbenchReleaseError('Unexpected installer content encoding')
                if response.status==206:
                    if response.headers.get('Content-Range')!=f'bytes {offset}-{expected-1}/{expected}':
                        raise WorkbenchReleaseError('Invalid installer response range')
                    total=offset
                elif response.headers.get('Content-Range') is not None:
                    raise WorkbenchReleaseError('Unexpected range on a complete installer response')
            length = response.headers.get('Content-Length')
            if length is not None:
                if not isinstance(length, str) or not re.fullmatch(r'[0-9]{1,12}', length):
                    raise WorkbenchReleaseError('Invalid release Content-Length')
                length = int(length)
                if length > limit or expected is not None and length+total != expected:
                    raise WorkbenchReleaseError('Release response size differs from metadata')
            restart=bool(offset and not total)
            start=total
            # Keep cancellation responsive when data trickles in more slowly
            # than the time allowed to close the desktop application.
            read=response.read1 if isinstance(response,HTTPResponse) else response.read
            while True:
                self._cancel(cancel_event, deadline)
                try:
                    block = read(min(64 * 1024, limit - total + 1))
                except TimeoutError as error:
                    if output is not None:raise
                    raise WorkbenchReleaseError('Application update metadata request stalled: no data received within the socket timeout') from error
                self._cancel(cancel_event, deadline)
                if not block:
                    break
                if not isinstance(block, bytes):
                    raise WorkbenchReleaseError('Invalid release response bytes')
                total += len(block)
                if total > limit:
                    raise WorkbenchReleaseError('Release response exceeds its size limit')
                if output is None:
                    chunks.append(block)
                else:
                    if total>expected:raise WorkbenchReleaseError('Release download has extra bytes')
                    if restart:
                        # A full response starts at byte zero. Keep the previous
                        # prefix until this response actually supplies data.
                        output.seek(0);output.truncate()
                        restart=False
                    output.write(block)
                    if progress:progress(dict(stage='downloading',received_bytes=total,total_bytes=expected))
            if output is not None and total<expected:
                raise IncompleteRead(b'',expected-total)
            if length is not None and total-start != length or expected is not None and total != expected:
                raise WorkbenchReleaseError('Release download is truncated or has extra bytes')
        result=total if output is not None else b''.join(chunks)
        return (result,final_url) if with_url else result

    def _asset(self, item, name, tag, limit):
        if not isinstance(item, dict) or item.get('name') != name:
            raise WorkbenchReleaseError('Release asset does not match its exact installer name')
        url = REPO_URL + '/releases/download/' + tag + '/' + name
        if item.get('browser_download_url') != url:
            raise WorkbenchReleaseError('Asset URL is not this repository and release')
        if type(item.get('size')) is not int or not 0 < item['size'] <= limit:
            raise WorkbenchReleaseError('Invalid release asset size')
        if item.get('digest') is not None and (not isinstance(item['digest'], str) or not re.fullmatch(r'sha256:[a-fA-F0-9]{64}', item['digest'])):
            raise WorkbenchReleaseError('Malformed GitHub asset SHA-256 digest')
        return dict(item)

    def _metadata(self, release):
        if not isinstance(release, dict):
            raise WorkbenchReleaseError('Release metadata is not an object')
        version = _version(release.get('tag_name'), tag=True)
        tag = release['tag_name']
        if release.get('draft') is not False or release.get('prerelease') is not False or release.get('html_url') != REPO_URL + '/releases/tag/' + tag:
            raise WorkbenchReleaseError('Expected a published stable release from this repository')
        assets = release.get('assets')
        if not isinstance(assets, list) or len(assets) > 200:
            raise WorkbenchReleaseError('Invalid release asset list')
        number = tag[1:]
        name = 'HandWorkbench-' + number + '-windows-x64-setup.exe'
        found = [item for item in assets if isinstance(item, dict) and item.get('name') == name]
        if len(found) != 1:
            raise WorkbenchReleaseError('Release must have exactly one matching Windows x64 installer')
        installer = self._asset(found[0], name, tag, self.max_size)
        checksum = None
        if installer.get('digest') is None:
            matches = [item for item in assets if isinstance(item, dict) and item.get('name') == name + '.sha256']
            if len(matches) != 1:
                raise WorkbenchReleaseError('Installer needs a GitHub SHA-256 digest or one matching .sha256 asset')
            checksum = self._asset(matches[0], name + '.sha256', tag, MAX_CHECKSUM)
        return version, number, installer, checksum

    def check(self, *, cancel_event=None):
        deadline = time.monotonic() + self.metadata_timeout
        try:
            release = json.loads(self._read(LATEST_URL, limit=MAX_METADATA, deadline=deadline, cancel_event=cancel_event))
        except HTTPError as error:
            if error.code in (403,429):
                release=self._html_release(deadline,cancel_event)
            elif error.code == 404:
                return {'current_version': self.current_version, 'latest_version': None,
                        'available': False, 'reason': 'unpublished', 'release': None, 'asset': None}
            else:raise
        except TimeoutError:
            release=self._html_release(deadline,cancel_event)
        except URLError as error:
            if not isinstance(error.reason,TimeoutError):raise
            release=self._html_release(deadline,cancel_event)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise WorkbenchReleaseError('GitHub release metadata is not valid JSON') from error
        version, number, installer, checksum = self._metadata(release)
        return {'current_version': self.current_version, 'latest_version': number,
                'available': version > _version(self.current_version), 'release': release,
                'asset': installer, 'verification': 'github_asset_digest' if checksum is None else 'release_sha256_asset'}

    def _html_release(self,deadline,cancel_event):
        # Reuse the official CLI's already audited row/digest parser. Only the
        # fixed same-repository /latest redirect establishes stable release.
        from cli_release_store import _AssetLinks
        latest=REPO_URL+'/releases/latest'
        _,page=self._read(latest,limit=MAX_METADATA,deadline=deadline,cancel_event=cancel_event,html=True,with_url=True)
        prefix=REPO_URL+'/releases/tag/'
        if not page.startswith(prefix):raise WorkbenchReleaseError('Latest release HTML did not identify an exact tag')
        tag=page[len(prefix):];version='.'.join(map(str,_version(tag,tag=True)))
        expanded=REPO_URL+'/releases/expanded_assets/'+tag
        raw=self._read(expanded,limit=MAX_METADATA,deadline=deadline,cancel_event=cancel_event,html=True)
        try:html=raw.decode('utf-8')
        except UnicodeDecodeError as error:raise WorkbenchReleaseError('Release HTML is not UTF-8') from error
        parser=_AssetLinks(base_url=REPO_URL);parser.feed(html);parser.close()
        name='HandWorkbench-'+version+'-windows-x64-setup.exe';assets=[]
        for filename,limit in ((name,self.max_size),(name+'.sha256',MAX_CHECKSUM)):
            url=REPO_URL+'/releases/download/'+tag+'/'+filename
            if url not in {urljoin(REPO_URL+'/',href) for href in parser.links}:continue
            digest=parser.digest_for(url,filename)
            request=Request(url,method='HEAD',headers={'User-Agent':'HandWorkbench-ApplicationUpdate','Accept-Encoding':'identity'})
            self._cancel(cancel_event,deadline)
            opener=self.runner or build_opener(_RedirectHandler(url,True)).open
            with _open_response(opener,request,min(self.socket_timeout,max(.001,deadline-time.monotonic()))) as response:
                if response.status!=200:raise WorkbenchReleaseError('Release asset size request failed')
                _redirect(response.geturl(),url,asset=True)
                length=response.headers.get('Content-Length')
                if not isinstance(length,str) or not re.fullmatch('[0-9]{1,12}',length) or not 0<int(length)<=limit:
                    raise WorkbenchReleaseError('Release HTML asset has no valid exact byte count')
                if response.headers.get('Content-Encoding') not in (None,'identity'):
                    raise WorkbenchReleaseError('Release asset size uses unexpected encoding')
            self._cancel(cancel_event,deadline)
            assets.append(dict(name=filename,browser_download_url=url,size=int(length),digest=digest))
            if filename==name and digest is not None:break
        release=dict(tag_name=tag,html_url=page,draft=False,prerelease=False,assets=assets,discovery_source='github_latest_release_html')
        self._metadata(release)
        return release

    def _expected(self, installer, checksum, deadline, cancel_event):
        if checksum is None:
            return installer['digest'][7:].lower(), 'github_asset_digest'
        raw = self._read(checksum['browser_download_url'], limit=MAX_CHECKSUM, expected=checksum['size'], deadline=min(deadline,time.monotonic()+self.metadata_timeout), cancel_event=cancel_event, asset=True)
        if checksum.get('digest') and hashlib.sha256(raw).hexdigest() != checksum['digest'][7:].lower():
            raise WorkbenchReleaseError('Checksum asset failed its GitHub digest')
        try:
            lines = [line.strip() for line in raw.decode('utf-8').splitlines() if line.strip()]
        except UnicodeDecodeError as error:
            raise WorkbenchReleaseError('Installer checksum is not UTF-8') from error
        if len(lines) != 1:
            raise WorkbenchReleaseError('Checksum must identify the installer exactly once')
        line = lines[0]
        match = re.fullmatch(r'([a-fA-F0-9]{64})[ \t]+\*?(.+)', line)
        if _SHA256.fullmatch(line):
            return line.lower(), 'release_sha256_asset'
        if match and match[2] == installer['name']:
            return match[1].lower(), 'release_sha256_asset'
        raise WorkbenchReleaseError('Checksum does not identify this exact installer')

    @contextmanager
    def _stage(self):
        _directory(self.versions, create=True)
        stage = Path(tempfile.mkdtemp(prefix='.prepare-', dir=self.versions))
        owned={stage:path_identity(stage)}
        try:
            _require_owned(owned)
            yield stage,owned
        finally:
            # Only our two exact staging files are cleanup targets; never recurse
            # through a changed directory or touch current/previous pointers.
            _directory(self.versions)
            if same_identity(stage,owned[stage]):
                for file,identity in owned.items():
                    if file!=stage and same_identity(stage,owned[stage]) and same_identity(file,identity):
                        _plain(file,directory=False)
                        file.unlink()
                if same_identity(stage,owned[stage]) and not any(stage.iterdir()):
                    stage.rmdir()

    @staticmethod
    def _create(path):
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
        return os.fdopen(os.open(path, flags, 0o600), 'wb')

    def _existing(self, destination, installer, digest, deadline, cancel_event):
        self._cancel(cancel_event, deadline)
        _directory(destination)
        file, manifest_file = destination / installer['name'], destination / 'manifest.json'
        present=_plain(file, directory=False)
        if not _plain(manifest_file, directory=False) or manifest_file.stat().st_size > MAX_CHECKSUM:
            raise WorkbenchReleaseError('Prepared installer record is incomplete')
        try:
            manifest = json.loads(manifest_file.read_bytes())
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise WorkbenchReleaseError('Prepared installer manifest is invalid') from error
        if not isinstance(manifest, dict) or manifest.get('schema_version') != 1 or manifest.get('repository') != REPOSITORY or manifest.get('version') != destination.name or manifest.get('tag') != 'v' + destination.name or manifest.get('release_url') != REPO_URL + '/releases/tag/v' + destination.name or manifest.get('asset_url') != installer['browser_download_url'] or manifest.get('installer') != installer['name'] or manifest.get('sha256') != digest or manifest.get('size') != installer['size']:
            raise WorkbenchReleaseError('Existing prepared installer has different provenance')
        stamp = manifest.get('prepared_at')
        try:
            if not isinstance(stamp, str) or len(stamp) > 80 or datetime.fromisoformat(stamp).tzinfo is None:
                raise ValueError('Invalid timestamp')
        except ValueError as error:
            raise WorkbenchReleaseError('Prepared installer timestamp is invalid') from error
        if not present or file.stat().st_size != installer['size']:
            raise _DamagedInstaller('Prepared installer is missing or incomplete')
        digest_state = hashlib.sha256()
        with file.open('rb') as stream:
            while True:
                self._cancel(cancel_event, deadline)
                chunk = stream.read(64 * 1024)
                if not chunk:
                    break
                digest_state.update(chunk)
        self._cancel(cancel_event, deadline)
        if digest_state.hexdigest() != digest:
            raise _DamagedInstaller('Existing prepared installer failed SHA-256 verification')
        return dict(manifest, prepared=True, installer=str(file), installer_path=str(file), manifest_path=str(manifest_file))

    def _download(self, stage, owned, installer, digest, deadline, cancel_event, progress):
        """Retry transient failures within the original budget. Partial bytes are never executable."""
        name=installer['name']
        target=stage/name
        partial=self.versions.parent/(name+'.'+digest+'.partial')
        size=installer['size']
        if _plain(partial,directory=False) and 0<partial.stat().st_size<size:
            partial.rename(target)
            stream=target.open('r+b')
        else:
            stream=self._create(target)
        try:
            with stream:
                owned[target]=path_identity(target)
                _require_owned(owned)
                stream.seek(0,os.SEEK_END)
                for attempt in range(4):
                    self._cancel(cancel_event,deadline)
                    try:
                        count=self._read(installer['browser_download_url'],limit=self.max_size,
                            expected=size,deadline=deadline,cancel_event=cancel_event,output=stream,asset=True,progress=progress)
                        break
                    except (TimeoutError,ConnectionError,IncompleteRead,URLError) as error:
                        if isinstance(error,HTTPError) and error.code not in (408,500,502,503,504):raise
                        if isinstance(error,URLError) and not isinstance(error,HTTPError) and not isinstance(error.reason,(TimeoutError,ConnectionError)):raise
                        if attempt==3:
                            raise WorkbenchReleaseError('Application update download stalled; retry to resume') from error
                        delay=min(.25*(2**attempt),max(0.,deadline-time.monotonic()))
                        if cancel_event is None:time.sleep(delay)
                        else:cancel_event.wait(delay)
                stream.flush();os.fsync(stream.fileno())
        except Exception as error:
            # A failed connection or throttling response does not invalidate
            # previously received bytes. A rejected range needs a fresh start.
            offline=isinstance(error,URLError) and not (isinstance(error,HTTPError) and error.code==416)
            # Move only this attempt's regular partial. Never promote it as a verified packet.
            if (offline or (cancel_event is not None and cancel_event.is_set()) or isinstance(error,_Deadline)
                    or isinstance(error,WorkbenchReleaseError) and isinstance(error.__cause__,(TimeoutError,ConnectionError,IncompleteRead,URLError))):
                _directory(stage)
                _require_owned(owned)
                if _plain(target,directory=False) and 0<target.stat().st_size<size and not _plain(partial,directory=False):
                    target.rename(partial)
            raise
        if progress:progress(dict(stage='verifying',received_bytes=count,total_bytes=size))
        _require_owned(owned)
        sha=hashlib.sha256()
        with target.open('rb') as source:
            while block:=source.read(256*1024):
                self._cancel(cancel_event,deadline)
                sha.update(block)
        if sha.hexdigest()!=digest:
            raise WorkbenchReleaseError('Installer failed SHA-256 verification')
        return count

    def prepare(self, release=None, *, cancel_event=None, progress=None):
        deadline = time.monotonic() + self.timeout
        self._cancel(cancel_event, deadline)
        if release is None:
            # Keep this operation's deadline across metadata and download too.
            release=self.check(cancel_event=cancel_event)['release']
            self._cancel(cancel_event,deadline)
        elif isinstance(release, dict) and 'release' in release:
            release = release['release']
        version, number, installer, checksum = self._metadata(release)
        if version <= _version(self.current_version):
            raise WorkbenchReleaseError('Installer version must be newer than the current application')
        digest, source = self._expected(installer, checksum, deadline, cancel_event)
        _directory(self.versions, create=True)
        destination = self.versions / number
        if _plain(destination, directory=True):
            identity=_packet_identity(destination,installer['name'])
            if progress:progress(dict(stage='verifying',received_bytes=installer['size'],total_bytes=installer['size']))
            if not identity[0] or _packet_identity(destination,installer['name'])!=identity:
                raise WorkbenchReleaseError('Prepared packet identity changed')
            try:
                return self._existing(destination, installer, digest, deadline, cancel_event)
            except _DamagedInstaller:
                self._retire(destination,installer,digest,digest,'corrupt_installer',deadline,cancel_event,identity)
            except WorkbenchReleaseError:
                # A publisher may replace an asset without changing its tag.
                # Retain an exactly verified old packet as history, rather than
                # installing it or making every explicit retry fail forever.
                if not self._retire_replaced(destination,installer,digest,deadline,cancel_event,identity):raise
        if progress:progress(dict(stage='downloading',received_bytes=0,total_bytes=installer['size']))
        with self._stage() as (stage,owned):
            size=self._download(stage,owned,installer,digest,deadline,cancel_event,progress)
            manifest = {'schema_version': 1, 'repository': REPOSITORY, 'version': number,
                        'tag': release['tag_name'], 'release_url': release['html_url'],
                        'installer': installer['name'], 'asset_url': installer['browser_download_url'],
                        'sha256': digest, 'size': size, 'verification': source,
                        'prepared_at': datetime.now(timezone.utc).isoformat()}
            _require_owned(owned)
            with self._create(stage / 'manifest.json') as stream:
                owned[stage/'manifest.json']=path_identity(stage/'manifest.json')
                _require_owned(owned)
                stream.write((json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
                stream.flush()
                os.fsync(stream.fileno())
            self._cancel(cancel_event, deadline)
            _directory(self.versions)
            _directory(stage)
            if _plain(destination, directory=True):
                raise WorkbenchReleaseError('Installer version was prepared by another operation; retry')
            _require_owned(owned)
            if set(stage.iterdir()) != set(owned)-{stage}:
                raise WorkbenchReleaseError('Unexpected files in update staging')
            stage.rename(destination)
            return self._existing(destination, installer, digest, deadline, cancel_event)

    def _retire_replaced(self,destination,installer,digest,deadline,cancel_event,identity):
        _directory(destination)
        record=destination/'manifest.json'
        if not _plain(record,directory=False) or record.stat().st_size>MAX_CHECKSUM:return False
        try:old=json.loads(record.read_bytes())
        except (UnicodeDecodeError,json.JSONDecodeError):return False
        old_digest=old.get('sha256') if isinstance(old,dict) else None
        old_size=old.get('size') if isinstance(old,dict) else None
        if not isinstance(old_digest,str) or not _SHA256.fullmatch(old_digest) or old_digest==digest:return False
        if type(old_size) is not int or not 0<old_size<=self.max_size:return False
        # Reuse all existing provenance, file-type, size, timestamp and whole
        # SHA checks before retiring anything. Unknown/corrupt cache stays put.
        previous=dict(installer,size=old_size)
        try:self._existing(destination,previous,old_digest,deadline,cancel_event)
        except _DamagedInstaller:
            return self._retire(destination,installer,old_digest,digest,'corrupt_installer',deadline,cancel_event,identity)
        return self._retire(destination,installer,old_digest,digest,'official_asset_replaced',deadline,cancel_event,identity)

    def _retire(self,destination,installer,old_digest,digest,reason,deadline,cancel_event,identity):
        _directory(destination)
        if not _plain(destination/'manifest.json',directory=False):
            raise WorkbenchReleaseError('Update manifest disappeared')
        _plain(destination/installer['name'],directory=False)
        if {p.name for p in destination.iterdir()}-{installer['name'],'manifest.json'}:
            raise WorkbenchReleaseError('Unexpected files in the old update packet; cache was preserved')
        retired_root=self.data_dir/'updates'/'retired';_directory(retired_root,create=True)
        container=Path(tempfile.mkdtemp(prefix=destination.name+'-',dir=retired_root))
        target=container/'package'
        _directory(container);_directory(destination)
        if not destination.resolve().is_relative_to(self.versions.resolve()) or not target.resolve().is_relative_to(retired_root.resolve()):
            raise WorkbenchReleaseError('Retired update path escaped its owned cache')
        self._cancel(cancel_event,deadline)
        if not identity[1] or _packet_identity(destination,installer['name'])!=identity:
            raise WorkbenchReleaseError('Prepared packet was replaced; cache was preserved')
        destination.rename(target)
        history=dict(version=destination.name,previous_sha256=old_digest,replacement_sha256=digest,
                     reason=reason,at=datetime.now(timezone.utc).isoformat())
        with self._create(container/'retired.json') as stream:
            stream.write((json.dumps(history,ensure_ascii=False,indent=2)+'\n').encode());stream.flush();os.fsync(stream.fileno())
        return True

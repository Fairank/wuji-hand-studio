"""Managed stable Windows CLI releases using the existing official release store.

Only app-owned immutable versions are written. No self-update, global Skills,
PATH modification, SDK user migration, device command or active-version switch.
The OfficialCLI coordinator alone owns the idle reservation and pointer switch.
"""
from datetime import date,datetime,timezone
from collections import OrderedDict
import hashlib
import io
import json
import os
from pathlib import Path,PurePosixPath
import re
import shutil
import tempfile
from filesystem_commit import CommitConflict, move_with_retry, path_identity, same_identity
import zipfile

from cli_release_store import CLIReleaseStore,MAX_ARCHIVE,MAX_METADATA,REPOSITORY,REPO_URL,ReleaseStoreError,verify_cli_help
from native_cli import NativeCLIStore,PINNED_VERSION,MAX_MEMBERS,_default_folder,_redirect,_hash


# Accessed under NativeCLIStore._cached's verification lock. Only memoize the
# deterministic ZIP expansion, never the on-disk archive or executable hashes.
_zip_members=OrderedDict()
_SNAPSHOT_LIMIT=64*1024*1024

# Deterministic expansion of the exact published Windows archive. This mirrors
# tuple(sorted(actual.items())) below and does not authorize a release. Each
# fresh Viewer/calibration process must still hash the archive and payload.
_INDEX_ARCHIVE=(
    '2026.12.21','wuji_2026.12.21_x86_64-pc-windows-gnullvm.zip',
    'sha256:005098154f134f5033c7ff174da30b2b5dee58f570e3076bbae4cb4ce0dea275',22081771)
_INDEX_MEMBERS=(
    ('wuji.exe',(59473920,'dbceb047b9ec61f6a298d3b80b441d206e21c893f066383ee7fe2c10ee92c7ce')),)


def version(value):
    if not isinstance(value,str):raise ReleaseStoreError('Invalid stable CLI version')
    value=value.removeprefix('v')
    if not re.fullmatch(r'20\d{2}\.\d{1,2}\.\d{1,2}',value):raise ReleaseStoreError('Invalid stable CLI version')
    try:date(*map(int,value.split('.')))
    except ValueError as error:raise ReleaseStoreError('Invalid stable CLI date') from error
    return value


def read_json(path):
    if _redirect(path) or path.stat().st_size>MAX_METADATA:raise ReleaseStoreError('Invalid native CLI metadata')
    value=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value,dict):raise ReleaseStoreError('Invalid native CLI metadata')
    return value


def selection(folder=None):
    root=Path(folder if folder is not None else _default_folder())
    for path in (root,*root.parents):
        if _redirect(path):raise ReleaseStoreError('Native CLI selection path is redirected')
    try:row=read_json(root/'selection.json')
    except FileNotFoundError:return {}
    for key in ('current','previous'):
        item=row.get(key)
        if item is not None and (not isinstance(item,dict) or version(item.get('version'))!=item.get('version')
                or any(not isinstance(item.get(k),str) or not re.fullmatch('[a-f0-9]{64}',item[k]) for k in ('archive_sha256','binary_sha256'))):
            raise ReleaseStoreError('Invalid selected native CLI identity')
    return row


def version_info(value,*,folder=None,strict=False):
    value=version(value)
    store=NativeCLIStore(folder) if value==PINNED_VERSION else ManagedNativeCLIStore(folder)
    store._safe_root()
    return store._cached(store.root/value,value,strict=strict)


def pointer(info):
    return {key:info[key] for key in ('version','archive_sha256','binary_sha256')}


class ManagedNativeCLIStore(NativeCLIStore):
    def __init__(self,folder=None,*,progress=None,archive_timeout=None,**options):
        super().__init__(folder,**options);self.progress=progress
        self.archive_timeout=archive_timeout

    def _asset(self,value,release):
        value=version(value);tag='v'+value
        # HTML without an explicit stability signal cannot authorize installing.
        if (not isinstance(release,dict) or release.get('tag_name')!=tag
                or release.get('html_url')!=REPO_URL+'/releases/tag/'+tag
                or release.get('draft') is not False or release.get('prerelease') is not False):
            raise ReleaseStoreError('A published stable official CLI release is required')
        assets=release.get('assets')
        names=(f'wuji_{value}_x86_64-pc-windows-msvc.zip',f'wuji_{value}_x86_64-pc-windows-gnullvm.zip')
        if not isinstance(assets,list) or len(assets)>200:raise ReleaseStoreError('Invalid official release assets')
        matches=[a for a in assets if isinstance(a,dict) and a.get('name') in names]
        if len(matches)!=1:raise ReleaseStoreError('Release must list one Windows x86_64 archive')
        asset=dict(size=None,**matches[0]) if 'size' not in matches[0] else dict(matches[0])
        self._asset_url(asset,tag)
        return asset

    def _cached_full(self,directory,value):
        manifest=read_json(directory/'manifest.json');release=read_json(directory/'release.json')
        asset=self._asset(value,release);digest=asset.get('digest')
        if not isinstance(digest,str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',digest):raise ReleaseStoreError('Native CLI stored release digest is invalid')
        expected=dict(schema=2,platform='windows-x86_64',repository=REPOSITORY,version=value,
            tag='v'+value,asset_url=asset['browser_download_url'],archive_sha256=digest[7:],status='prepared',validated=True)
        if any(manifest.get(k)!=v for k,v in expected.items()):raise ReleaseStoreError('Native CLI identity differs from its stable release')
        if value == '2026.12.21':
            verify_cli_help(value, manifest.get('software_checks'))
        archive=directory/asset['name']
        if (not archive.is_file() or _hash(archive)!=digest[7:] or archive.stat().st_size!=manifest.get('archive_size')
                or asset.get('size') not in (None,archive.stat().st_size)):
            raise ReleaseStoreError('Native CLI archive failed integrity verification')
        files=manifest.get('files');paths=manifest.get('paths')
        if not isinstance(files,list) or not 0<len(files)<=MAX_MEMBERS or not isinstance(paths,dict):raise ReleaseStoreError('Native CLI payload manifest is invalid')
        expected_files={}
        for entry in files:
            if not isinstance(entry,dict):raise ReleaseStoreError('Native CLI payload manifest is invalid')
            relative=self._member_path(entry.get('path'));name=relative.as_posix();file=directory/'payload'/Path(*relative.parts)
            if (name in expected_files or not file.is_file() or file.stat().st_size!=entry.get('size') or _hash(file)!=entry.get('sha256')):
                raise ReleaseStoreError('Native CLI payload failed integrity verification')
            expected_files[name]=entry
        # A strict launch always rehashes the ZIP and every unpacked file above.
        # Bind a reusable member index to the very bytes we inflate, so replacing
        # a file between verification and ZIP open cannot poison later checks.
        indexed=(value,asset['name'],digest,archive.stat().st_size)==_INDEX_ARCHIVE
        members=_INDEX_MEMBERS if indexed else _zip_members.get(digest)
        if members is None:
            source_file=archive
            if archive.stat().st_size<=_SNAPSHOT_LIMIT:
                with archive.open('rb') as stream:data=stream.read(_SNAPSHOT_LIMIT+1)
                if len(data)>_SNAPSHOT_LIMIT or hashlib.sha256(data).hexdigest()!=digest[7:]:
                    raise ReleaseStoreError('Native CLI archive changed during verification')
                source_file=io.BytesIO(data)
            with zipfile.ZipFile(source_file) as source:
                actual={}
                for entry in source.infolist():
                    if entry.is_dir():continue
                    name=self._member_path(entry.filename).as_posix()
                    if name in actual or name not in expected_files or entry.file_size!=expected_files[name]['size']:raise ReleaseStoreError('Native CLI archive inventory differs')
                    with source.open(entry) as stream:actual[name]=(entry.file_size,hashlib.file_digest(stream,'sha256').hexdigest())
                members=tuple(sorted(actual.items()))
            if source_file is not archive:
                _zip_members[digest]=members
                while len(_zip_members)>4:_zip_members.popitem(last=False)
        elif not indexed:_zip_members.move_to_end(digest)
        if members!=tuple(sorted((k,(v['size'],v['sha256'])) for k,v in expected_files.items())):
            raise ReleaseStoreError('Native CLI archive and payload differ')
        found={p.relative_to(directory/'payload').as_posix() for p in (directory/'payload').rglob('*') if p.is_file()}
        binaries=[name for name in found if PurePosixPath(name).name.casefold()=='wuji.exe']
        if (found!=set(expected_files) or len(binaries)!=1 or paths!=dict(archive=asset['name'],payload='payload',binary='payload/'+binaries[0])
                or manifest.get('binary_sha256')!=expected_files[binaries[0]]['sha256']):
            raise ReleaseStoreError('Native CLI executable inventory is invalid')
        return dict(manifest,directory=str(directory),binary=str(directory/paths['binary']))

    def prepare(self,value,*,release=None,archive=None,strict=False):
        value=version(value);self._safe_root();self._check_cancel()
        with self._locked():
            final=self.root/value
            if final.exists() or _redirect(final):return self._cached(final,value,strict=strict)
            release=self.fetch_release(value) if release is None else json.loads(json.dumps(release))
            if len(json.dumps(release).encode())>MAX_METADATA:raise ReleaseStoreError('Official release metadata exceeds its limit')
            asset=self._asset(value,release);digest,source=self._expected_sha(release,asset,'v'+value)
            stage=Path(tempfile.mkdtemp(prefix='.prepare-'+value+'-',dir=self.root))
            stage_identity=path_identity(stage);preserve_stage=False
            candidate=stage/asset['name']
            archive_identity=None
            def require_owner():
                if not same_identity(stage,stage_identity) or not same_identity(candidate,archive_identity):
                    raise ReleaseStoreError('Native CLI archive identity changed; preserve files for recovery')
            try:
                if archive is None:
                    with candidate.open('xb') as output:
                        archive_identity=path_identity(candidate)
                        require_owner()
                        actual=self._read_http(asset['browser_download_url'],limit=MAX_ARCHIVE,destination=output,
                            expected_size=asset.get('size'),archive_timeout=self.archive_timeout)
                        output.flush();os.fsync(output.fileno())
                else:
                    local=Path(archive).absolute()
                    if _redirect(local) or not local.is_file() or not 0<local.stat().st_size<=MAX_ARCHIVE:raise ReleaseStoreError('Invalid local official archive')
                    with local.open('rb') as stream,candidate.open('xb') as output:
                        archive_identity=path_identity(candidate)
                        require_owner()
                        shutil.copyfileobj(stream,output)
                    actual=_hash(candidate)
                require_owner()
                if actual!=digest or asset.get('size') not in (None,candidate.stat().st_size):raise ReleaseStoreError('Native CLI archive failed SHA-256 verification')
                if self.progress:self.progress(dict(stage='verifying',received_bytes=candidate.stat().st_size,total_bytes=candidate.stat().st_size))
                self._check_cancel()
                require_owner()
                # Use the same open archive for the on-disk digest and extraction.
                with candidate.open('rb') as verified:
                    if hashlib.file_digest(verified,'sha256').hexdigest()!=digest:
                        raise ReleaseStoreError('Native CLI archive failed SHA-256 verification')
                    verified.seek(0)
                    require_owner()
                    files,binary=self._extract(verified,stage/'payload')
                self._check_cancel()
                require_owner()
                evidence=self._validate_software(stage/'payload'/binary,stage,value,calibration=True)
                require_owner()
                for entry in release['assets']:
                    if isinstance(entry,dict) and entry.get('name')==asset['name']:entry['digest']='sha256:'+digest
                self._write_json(stage/'release.json',release)
                manifest=dict(schema=2,platform='windows-x86_64',repository=REPOSITORY,version=value,tag='v'+value,
                    release_url=release['html_url'],asset_url=asset['browser_download_url'],archive_sha256=digest,
                    archive_size=candidate.stat().st_size,checksum_source=source,binary_sha256=_hash(stage/'payload'/binary),files=files,
                    paths=dict(archive=asset['name'],payload='payload',binary='payload/'+binary),status='prepared',validated=True,
                    compatibility_checked=True,software_checks=evidence,device_commands_executed=False,prepared_at=datetime.now(timezone.utc).isoformat())
                self._write_json(stage/'manifest.json',manifest);self._check_cancel()
                require_owner()
                move_with_retry(stage, final, os.replace, check_cancel=self._check_cancel)
                return self._cached(final,value,strict=True)
            except CommitConflict:
                preserve_stage=True
                raise
            finally:
                if not preserve_stage and stage.exists():
                    if archive_identity is not None:require_owner()
                    if stage_identity is None or path_identity(stage)!=stage_identity:
                        raise ReleaseStoreError('Staging identity changed; preserve files for recovery')
                    if stage.parent!=self.root or not stage.name.startswith('.prepare-') or _redirect(stage) or stage.resolve().parent!=self.root.resolve():raise ReleaseStoreError('Unsafe native CLI staging cleanup path')
                    shutil.rmtree(stage)

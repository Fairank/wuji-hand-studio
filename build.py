"""Build on the target OS. This does not cross-compile or start hardware."""
import hashlib,json,os,platform,shutil,ssl,subprocess,sys,tempfile,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
config=json.loads((ROOT/'src/edition.json').read_text(encoding='utf-8'))
from prepare_official_viewer import verify as verify_official_viewer
verify_official_viewer()
from prepare_official_terminal import verify as verify_official_terminal
verify_official_terminal()
if sys.platform=='win32':
    from prepare_native_cli import verify as verify_native_cli
    verify_native_cli()
edition=config['name'];version=config['version']
name='HandWorkbench'
args=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--name',name,'--paths','src',
    '--collect-all','mujoco','--collect-all','glfw','--collect-all','paramiko','--collect-all','scipy','--hidden-import','console_server','--hidden-import','PIL.Image',
    '--hidden-import','PIL.JpegImagePlugin','--hidden-import','bridge_config',
    '--add-data','src/web'+os.pathsep+'web','--add-data','src/assets'+os.pathsep+'assets',
    '--add-data','src/official_data'+os.pathsep+'official_data',
    '--add-data','src/trial_sdk_poses.json'+os.pathsep+'.','--add-data','src/motion_parameters.py'+os.pathsep+'.',
    '--add-data','src/edition.json'+os.pathsep+'.','--add-data','LICENSE'+os.pathsep+'.',
    '--add-data','src/official_viewer_manifest.json'+os.pathsep+'.',
    '--add-data','src/official_calibration_guides.json'+os.pathsep+'.',
    '--add-data','runtime_payload/official-viewer'+os.pathsep+'official-viewer',
    '--add-data','src/runtime_manifest.json'+os.pathsep+'.',
    '--add-data','src/runtime_update.py'+os.pathsep+'.',
    '--add-data','src/runtime_refresh.py'+os.pathsep+'.',
    '--add-data','src/sdk_release.py'+os.pathsep+'.',
    '--add-data','src/sdk_runtime.py'+os.pathsep+'.',
    '--add-data','src/sdk_environment_update.py'+os.pathsep+'.',
    '--add-data','src/studio_agent.py'+os.pathsep+'.',
    '--add-data','src/studio_manifest.json'+os.pathsep+'.',
    '--add-data','src/network_setup_windows.ps1'+os.pathsep+'.',
    '--add-data','src/network_auto_address.ps1'+os.pathsep+'.',
    '--add-data','src/network_observed.ps1'+os.pathsep+'.',
    '--add-data','THIRD_PARTY_NOTICES.md'+os.pathsep+'.']
# Some Python distributions load an auxiliary OpenSSL distrust policy from
# SSLContext.__new__. Preserve that selected interpreter's exact policy bytes
# beside frozen ssl.py; PyInstaller cannot discover the dynamic file access.
tls_policy_name='codex-rejected-cas.pem'
tls_constructor=getattr(ssl.SSLContext.__new__,'__code__',None)
if tls_constructor is not None and tls_policy_name in tls_constructor.co_consts:
    tls_policy=Path(ssl.__file__).with_name(tls_policy_name)
    if not tls_policy.is_file():raise RuntimeError('Selected Python TLS policy is missing: '+str(tls_policy))
    args+=['--add-data',str(tls_policy)+os.pathsep+'.']
if (ROOT/'src/private_models').exists():raise RuntimeError('Private models are optional local data and must not be bundled')
if sys.platform=='win32':args+=['--windowed','--icon','src/WujiStudio.ico','--collect-all','webview','--collect-all','pythonnet','--collect-all','clr_loader','--hidden-import','webview.platforms.winforms','--hidden-import','webview.platforms.edgechromium']
elif sys.platform=='darwin':
    from PIL import Image
    from scripts.prepare_macos_payload import OUT as mac_payload, validate_payload
    if platform.machine()!='arm64':raise RuntimeError('Build on Apple Silicon with native Python')
    validate_payload(mac_payload)
    icon=ROOT/'build-icons/app.icns';icon.parent.mkdir(exist_ok=True)
    im=Image.open('src/web/app-icon.png').convert('RGBA').resize((1024,1024))
    im.save(icon,format='ICNS');args+=['--windowed','--icon',str(icon),'--osx-bundle-identifier','io.github.fairank.handworkbench',
        '--collect-all','webview','--hidden-import','webview.platforms.cocoa','--hidden-import','macos_desktop',
        '--target-arch','arm64','--hidden-import','AppKit','--hidden-import','WebKit','--hidden-import','Foundation',
        '--hidden-import','native_cli_macos','--hidden-import','macos_runtime','--hidden-import','macos_material',
        '--hidden-import','macos_network','--hidden-import','OpenGL.platform.darwin','--hidden-import','OpenGL.GL',
        '--add-data','src/macos_provision.sh'+os.pathsep+'.']
    (ROOT/'build').mkdir(exist_ok=True)
    controller_source=Path(tempfile.mkdtemp(prefix='controller-source-',dir=ROOT/'build'))
    for source in (ROOT/'src').iterdir():
        if source.is_file() and source.suffix in ('.py','.json') and not source.name.startswith('test_'):
            shutil.copy2(source,controller_source/source.name)
    args+=['--add-data',str(controller_source)+os.pathsep+'controller-source']
else:
    # PyOpenGL loads its backend by plugin name; static analysis cannot see it.
    args+=['--hidden-import','OpenGL.platform.egl','--hidden-import','OpenGL.platform.glx',
           '--hidden-import','OpenGL.platform.osmesa','--hidden-import','OpenGL.EGL',
           '--hidden-import','OpenGL.GL','--hidden-import','OpenGL.osmesa']
import importlib.metadata as metadata

def collect_notices(folder):
    for distribution in metadata.distributions():
        package=distribution.metadata['Name']
        if not package or Path(package).name!=package or package=='..':
            raise ValueError('Invalid distribution name')
        for item in distribution.files or []:
            relative=Path(item)
            parts=[part.lower() for part in relative.parts]
            if relative.anchor or '..' in parts or '__pycache__' in parts:
                continue
            if relative.suffix.lower() in {'.py','.pyc','.pyo','.log','.bak','.tmp'}:
                continue
            # Wheel license metadata can contain arbitrarily named attribution
            # files. A package module called "licenses" is not such a directory.
            declared=any(part.endswith('.dist-info') and parts[i+1]=='licenses'
                         for i,part in enumerate(parts[:-2]))
            if not declared and not any(word in relative.name.lower() for word in ('license','licence','copying','notice')):
                continue
            source=Path(distribution.locate_file(item))
            if source.is_file() and source.stat().st_size<2000000:
                dest=folder/package/relative
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,dest)

if sys.platform=='win32':args+=['--collect-all','winpty','--hidden-import','native_terminal_worker','--hidden-import','native_calibration','--add-data','runtime_payload/official-cli-native'+os.pathsep+'official-cli-native']
args+=['--add-data','src/workbench_update_apply.ps1'+os.pathsep+'.','--add-data','src/official_terminal_manifest.json'+os.pathsep+'.']
if '--package-only' not in sys.argv:
    (ROOT/'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='notices-',dir=ROOT/'build') as folder:
        collect_notices(Path(folder))
        args+=['--add-data',folder+os.pathsep+'third-party-licenses','src/desktop.py']
        with tempfile.TemporaryDirectory(prefix='preview-',dir=ROOT/'build') as preview:
            if sys.platform in ('win32','darwin'):
                # Build for the exact bundled MuJoCo version. Headless builders
                # without GL can still ship the compiled display models.
                subprocess.run([sys.executable,'-B','src/build_preview.py','models',preview],check=True)
                try:
                    subprocess.run([sys.executable,'-B','src/build_preview.py','stills',preview],
                                   check=True,timeout=60)
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
                    print('No startup stills, falling back to native rendering')
                args[-1:-1]=['--paths',preview,'--hidden-import','_preview_index',
                             '--add-data',str(Path(preview)/'preview-models')+os.pathsep+'preview-models']
            subprocess.run(args,check=True)
binary=ROOT/'dist'/name/(name+('.exe' if sys.platform=='win32' else ''))
if sys.platform=='win32':
    candidate=ROOT/'runtime_payload/vision'
    installed=binary.parent/'_internal/vision'
    if candidate.exists() or installed.exists() or '--with-vision' in sys.argv:
        sys.path.insert(0,str(ROOT/'src'))
        from vision_payload import verify as verify_camera
        if '--package-only' not in sys.argv:
            verify_camera(candidate,ROOT)
            shutil.copytree(candidate,installed)
        verify_camera(installed,ROOT)
        sys.path.pop(0)
if sys.platform=='darwin':binary=ROOT/'dist'/(name+'.app')/'Contents/MacOS'/name
if sys.platform=='darwin':
    app=ROOT/'dist'/(name+'.app')
    shutil.copytree(mac_payload,app/'Contents/Resources/mac-runtime',dirs_exist_ok=True,symlinks=True)
    validate_payload(app/'Contents/Resources/mac-runtime')
    shutil.copytree(ROOT/'docs',app/'Contents/Resources/docs',dirs_exist_ok=True)
    for document in ('README.md','LICENSE','THIRD_PARTY_NOTICES.md'):
        shutil.copy2(ROOT/document,app/'Contents/Resources'/document)
    import plistlib
    plist=app/'Contents/Info.plist'
    info=plistlib.loads(plist.read_bytes());info.update(CFBundleDisplayName='Hand Workbench',CFBundleShortVersionString=version,
        NSLocalNetworkUsageDescription='Discover and communicate with your Wuji hand on the local network.',
        CFBundleVersion=version,LSMinimumSystemVersion='14.0')
    plist.write_bytes(plistlib.dumps(info))
    subprocess.run(['codesign','--force','--sign','-',str(app)],check=True)
    subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
(ROOT/'build').mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(prefix='identity-',dir=ROOT/'build') as check_folder:
    check_path=Path(check_folder)/'identity.json'
    subprocess.run([str(binary),'--self-check','--self-check-output',str(check_path)],check=True)
    identity=json.loads(check_path.read_text(encoding='utf-8'))
if identity.get('ok') is not True or identity.get('edition')!=edition or identity.get('version')!=version:
    raise RuntimeError('Cached executable differs from the selected edition/version; rebuild before packaging')
print(json.dumps(identity))
if '--binary-only' in sys.argv:raise SystemExit(0)
if sys.platform=='darwin':
    archive=ROOT/'dist'/f'{name}-{version}-macos-arm64.zip'
    subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',str(app),str(archive)],check=True)
    with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    archive.with_name(archive.name+'.sha256').write_text(digest+'  '+archive.name+'\n')
    print(archive)
    raise SystemExit(0)
# Include documentation/controller sources alongside each executable.
platform_name={'win32':'windows','darwin':'macos'}.get(sys.platform,'ubuntu')
arch='arm64' if platform.machine().lower() in ('arm64','aarch64') else 'x64'
staging=Path(tempfile.mkdtemp(prefix='package-',dir=ROOT/'build'))
release=staging/f'{name}-{version}-{platform_name}-{arch}'
release.mkdir(exist_ok=True)
item=ROOT/'dist'/(name+'.app' if sys.platform=='darwin' else name)
shutil.copytree(item,release/item.name,dirs_exist_ok=True,symlinks=True)
for f in ('README.md','LICENSE','THIRD_PARTY_NOTICES.md'):shutil.copy2(ROOT/f,release/f)
if (ROOT/'docs').is_dir():shutil.copytree(ROOT/'docs',release/'docs')
shutil.copytree(ROOT/'scripts',release/'scripts',ignore=shutil.ignore_patterns('__pycache__'))
shutil.copytree(ROOT/'controller',release/'controller',dirs_exist_ok=True)
shutil.copytree(ROOT/'src',release/'controller/source',ignore=shutil.ignore_patterns('__pycache__','private_models','test_*','desktop.py','web'),dirs_exist_ok=True)
if sys.platform=='win32' and (ROOT/'runtime_payload').is_dir():
    manifest=json.loads((ROOT/'src/runtime_manifest.json').read_text(encoding='utf-8'));folder=release/item.name/'runtime';folder.mkdir(exist_ok=True)
    shutil.copy2(ROOT/'runtime_payload'/manifest['file'],folder/manifest['file'])
if sys.platform=='darwin':
    archive=ROOT/'dist'/(release.name+'.zip')
    subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',str(release),str(archive)],check=True)
elif sys.platform=='win32':archive=Path(shutil.make_archive(str(ROOT/'dist'/release.name),'zip',release.parent,release.name))
else:archive=Path(shutil.make_archive(str(ROOT/'dist'/release.name),'gztar',release.parent,release.name))
archive.with_name(archive.name+'.sha256').write_text(hashlib.sha256(archive.read_bytes()).hexdigest()+'  '+archive.name+'\n')
if staging.resolve().parent!=(ROOT/'build').resolve() or not staging.name.startswith('package-'):raise RuntimeError('Unexpected staging directory')
shutil.rmtree(staging)
print(archive)

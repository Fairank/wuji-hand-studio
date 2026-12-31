"""Pinned Rerun resources for a local Viewer and a session-scoped renderer.

This module never imports the SDK, starts a process, discovers a device or
provides simulated recordings. Live Wuji sessions use official_visualization.
"""
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from runtime_paths import RESOURCE, PORT

MANIFEST = RESOURCE / 'official_viewer_manifest.json'
FOLDER = RESOURCE / 'official-viewer'
if not FOLDER.is_dir():
    FOLDER = RESOURCE.parent / 'runtime_payload' / 'official-viewer'
_server = None
_server_lock = threading.Lock()


def manifest():
    value = json.loads(MANIFEST.read_text(encoding='utf-8'))
    if value.get('version') != '0.36.0' or not isinstance(value.get('files'), dict):
        raise ValueError('Invalid original Viewer manifest')
    return value


def asset(name):
    spec = manifest()
    if name not in spec['files'] or '/' in name or '\\' in name:
        raise ValueError('Unknown original Viewer asset')
    path = FOLDER / name
    row = spec['files'][name]
    if path.is_symlink() or not path.is_file():
        raise ValueError('Original Viewer resources are not installed')
    body = path.read_bytes()
    if len(body) != row['bytes'] or hashlib.sha256(body).hexdigest() != row['sha256']:
        raise ValueError('Original Viewer asset checksum mismatch')
    if name == 'index.html':
        # Only the HTML host shell changes. The original renderer JS/WASM stay
        # byte-for-byte intact. No Google Fonts request is needed offline.
        html = body.decode('utf-8')
        html = re.sub(r'<link\b[^>]*\b(?:href|src)=["\']https://fonts\.(?:googleapis|gstatic)\.com[^>]*>', '', html, flags=re.I)
        body = html.encode('utf-8')
    return body, row['mime']


def registered_port(parent_port):
    """Look up an existing offline viewer without starting a server on navigation."""
    with _server_lock:
        if _server is not None and parent_port in _server.parent_ports:
            return _server.server_address[1]
    return None


def _resources(parent_port):
    global _server
    if type(parent_port) is not int or not 1024<=parent_port<=65535:
        raise ValueError('Invalid Workbench parent port')
    with _server_lock:
        if _server is None:
            created=ThreadingHTTPServer(('127.0.0.1',0),ViewerHandler)
            created.daemon_threads=True
            created.parent_ports=set()
            created.preparations={}
            try:threading.Thread(target=created.serve_forever,name='Original Viewer static resources',daemon=True).start()
            except BaseException:
                created.server_close()
                raise
            _server=created
        _server.parent_ports.add(parent_port)
        return _server


def prepare_url(viewer,row,parent_port,theme=None):
    """While the CLI starts, grant an expiring renderer-only ticket, never a data URL."""
    import secrets
    import weakref
    session=row.get('session_id')
    theme='dark' if theme=='dark' else 'light'
    device=row.get('device') or {}
    serial=device.get('sn') if isinstance(device,dict) else None
    if (row.get('backend')!='windows_native' or row.get('phase')!='starting' or row.get('error')
            or not isinstance(session,str) or not re.fullmatch('[0-9a-f]{32}',session)
            or not isinstance(serial,str) or not re.fullmatch('WG1[A-Za-z0-9_-]{1,77}',serial)
            or device.get('device_type')!='wuji_glove' or device.get('handedness') not in ('left','right')):
        return None
    server=_resources(parent_port)
    with _server_lock:
        table=server.preparations
        now=time.monotonic()
        for key,(ref,port,sid,sn,side,style,until) in list(table.items()):
            if ref() is None or now>=until or ref() is viewer and sid!=session:del table[key]
            elif ref() is viewer and (port,sid,sn,side,style)==(parent_port,session,serial,device['handedness'],theme):break
        else:
            if len(table)>=16:return None
            key=secrets.token_hex(16)
            table[key]=(weakref.ref(viewer),parent_port,session,serial,device['handedness'],theme,now+12)
    return f'http://127.0.0.1:{server.server_address[1]}/prepare/{key}'


def _cli_module():
    # The CDN module bundled for offline use is NOT byte-identical. Only use
    # the exact CLI cache and bytes verified for this Windows release.
    import io
    import zipfile
    path=Path.home()/'.wuji/cli/viz/rerun-web-viewer-0.36.0.zip'
    if not path.is_file() or path.is_symlink() or path.stat().st_size!=13739229:
        raise ValueError('Viewer cache unavailable')
    with path.open('rb') as stream:data=stream.read(13739230)
    if hashlib.sha256(data).hexdigest()!='723674ed562efc7459409af0d3142b47a92db0af278f4b5f512a90e26a7afedf':
        raise ValueError('Unknown CLI renderer')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        code=archive.read('re_viewer_bg.wasm')
    if hashlib.sha256(code).hexdigest()!='496bedb48c418832d36ba9d7ec7d869fffe1601c008611615c9b731978482d61':
        raise ValueError('Unknown CLI module')
    return code


_PREPARE=r'''
const parents=PARENTS;
function notify(message){ for(const origin of parents)parent.postMessage(message,origin); }
window.addEventListener('error',()=>notify('WASM_FAILED'),{once:true});
function prepared(handle){
 let opened=false;
 window.addEventListener('message',async event=>{
  const data=event.data;
  if(opened||event.source!==parent||!parents.includes(event.origin)||
     data?.type!=='OPEN'||data.session!==SESSION||!['dark','light'].includes(data.theme))return;
  opened=true;
  try {
   const res=await fetch('/live/'+location.pathname.split('/').pop(),{cache:'no-store'});
   if(!res.ok||(await res.json()).port!==RELAY)throw Error('Stale Viewer');
   handle.add_receiver('rerun+http://127.0.0.1:RELAY/proxy');
   // eframe can sleep after its first hidden paint. A real resize wakes
   // the queued receiver even when there has been no mouse or key input.
   const paint=()=>new Promise(resolve=>requestAnimationFrame(resolve));
   const canvas=document.getElementById('the_canvas_id'),width=canvas.style.width;
   await paint();
   canvas.style.width='calc(100% - 1px)';
   try{await paint();await paint();}finally{canvas.style.width=width;}
   const until=performance.now()+1500;
   while(!handle.get_active_recording_id()){
    if(handle.has_panicked()||performance.now()>=until)throw Error('No recording');
    await paint();
   }
   parent.postMessage('READY',event.origin);
  }catch{parent.postMessage('WASM_FAILED',event.origin);}
 });
 notify('WASM_READY');
}
'''


def _prepared_resource(server,kind,key):
    with _server_lock:
        entry=server.preparations.get(key)
        if not entry or entry[-1]<=time.monotonic():raise ValueError('Expired preparation')
        ref,port,session,serial,side,theme,_=entry
        if kind=='live':del server.preparations[key]
    viewer=ref()
    if viewer is None:raise ValueError('Viewer closed')
    policy=content_security_policy({port})
    if kind=='module':return _cli_module(),'application/wasm',policy
    if kind=='live':
        relay=viewer.activate_renderer(session,serial,side)
        return json.dumps(dict(port=relay)).encode(),'application/json',policy
    if kind!='prepare':raise ValueError('Unknown resource')
    # Only the host shell changes. Start the pinned renderer with no URL,
    # recording or stored inputs. Later add_receiver uses exactly one local
    # port which cannot listen until the live session has been re-verified.
    page=asset('index.html')[0].decode()
    asset('re_viewer.js')
    relay=viewer.reserve_renderer(session,serial)
    parents=[f'http://{host}:{port}' for host in ('127.0.0.1','localhost')]
    script=(_PREPARE.replace('PARENTS',json.dumps(parents)).replace('SESSION',json.dumps(session))
            .replace('RELAY',str(relay)))
    edits={
        '<script src="re_viewer.js"></script>':'<script>'+script+'</script><script src="/re_viewer.js"></script>',
        'wasm_with_progress();':"""fetch('/module/'+location.pathname.split('/').pop())
          .then(res=>{if(!res.ok)throw Error('Missing module');return wasm_bindgen({module_or_path:res})})
          .then(() => (clearTimeout(timeoutId), on_wasm_loaded()))
          .catch(()=>notify('WASM_FAILED'));""",
        'new URLSearchParams(window.location.search)':f"""new URLSearchParams({{
          hide_welcome_screen:'1',persist:'0',notebook:'0',theme:'{theme}'}})""",
        '.then(on_app_started)':'.then(()=>on_app_started(handle))',
        'window.parent.postMessage("READY", "*");':'prepared(handle);',
        'function on_wasm_error(error) {':"function on_wasm_error(error) { notify('WASM_FAILED');",
    }
    for old,new in edits.items():
        if page.count(old)!=1:raise ValueError('Unexpected Viewer shell')
        page=page.replace(old,new)
    policy=policy.replace("connect-src 'self';",f"connect-src 'self' http://127.0.0.1:{relay};")
    return page.encode(),'text/html; charset=utf-8',policy


def snapshot(parent_port=None):
    try:
        parent_port = PORT if parent_port is None else parent_port
        if type(parent_port) is not int or not 1024 <= parent_port <= 65535:
            raise ValueError('Invalid Workbench parent port')
        spec = manifest()
        for name in spec['files']:
            asset(name)
        port=_resources(parent_port).server_address[1]
        return dict(available=True, version=spec['version'],
                    url=f'http://127.0.0.1:{port}/index.html', device_connected=False,
                    source='original-rerun-web-viewer', error=None)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        return dict(available=False, version=None, url=None, device_connected=False,
                    source='original-rerun-web-viewer', error=str(error)[:300])


def content_security_policy(parent_ports=None):
    # The fixed local renderer can fetch its WASM and use workers, but cannot
    # contact arbitrary remote recordings, telemetry or device endpoints.
    origins = ' '.join(f'http://{host}:{port}' for port in sorted(parent_ports or {PORT})
                       for host in ('127.0.0.1', 'localhost'))
    return ("default-src 'none'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; "
            "connect-src 'self'; worker-src 'self' blob:; "
            f"frame-ancestors {origins}; "
            "base-uri 'none'; form-action 'none'")


class ViewerHandler(BaseHTTPRequestHandler):
    """An independent static origin: never exposes any Workbench API."""
    def log_message(self, *_):
        pass

    def do_POST(self):
        # Drain only a small, bounded request before rejecting it. Closing with
        # unread body bytes can reset the Windows connection before 501 arrives.
        self.close_connection=True
        try:length=int(self.headers.get('Content-Length','0'))
        except (ValueError,TypeError):length=0
        if 0<length<=4096 and not self.headers.get('Transfer-Encoding'):
            previous=self.connection.gettimeout()
            deadline=time.monotonic()+1
            try:
                while length:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:break
                    self.connection.settimeout(remaining)
                    chunk=self.rfile.read1(length)
                    if not chunk:break
                    length-=len(chunk)
            except OSError:pass
            finally:self.connection.settimeout(previous)
        self.send_error(501,"Unsupported method ('POST')")

    def do_GET(self):
        port = self.server.server_address[1]
        if self.headers.get('Host') not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            self.send_error(403)
            return
        name = urlsplit(self.path).path.removeprefix('/') or 'index.html'
        staged=re.fullmatch('(prepare|module|live)/([0-9a-f]{32})',name)
        try:
            if staged:
                body,mime,policy=_prepared_resource(self.server,*staged.groups())
            else:
                body,mime=asset(name)
                policy=content_security_policy(self.server.parent_ports.copy())
        except (OSError, ValueError, KeyError, RuntimeError):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',policy)
        if staged:self.send_header('Referrer-Policy','no-referrer')
        if name == 'index.html' or staged and staged[1]=='prepare':
            # This origin contains no settings or device control. Clear only
            # its own storage before the original renderer can restore a file,
            # source URL or stored credential. Rerun 0.36 ignores persist=false.
            self.send_header('Clear-Site-Data', '"storage"')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # Hiding/reloading the iframe can cancel its WASM download.
            pass


def close():
    global _server
    with _server_lock:
        server, _server = _server, None
    if server:
        server.shutdown()
        server.server_close()

"""Slow but progressing updates, stalls and retries; no network or installation."""
import hashlib
from http.client import HTTPResponse
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import workbench_release as module
from test_workbench_release import Network,Response,release,LATEST_URL,VERSION


class DownloadBudgetTests(unittest.TestCase):
    def setUp(self):
        qa_root=Path(os.environ.get('WUJI_RELEASE_QA_ROOT',str(Path(__file__).resolve().parents[3]/'outputs/update-download-qa')))
        qa_root.mkdir(parents=True,exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(dir=qa_root);self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name)/'isolated';self.data.mkdir()
        self.payload=b'MZ'+b'PUBLIC SYNTHETIC DATA'*14000
        self.release=release(self.payload);self.url=self.release['assets'][0]['browser_download_url']
        self.network=Network();self.network.responses[LATEST_URL]=json.dumps(self.release).encode()
        self.network.responses[self.url]=self.payload;self.clock=0.

    def advance(self):self.clock+=60.
    def store(self,**kwargs):return module.WorkbenchRelease(self.data,'0.2.29',runner=self.network,**kwargs)
    def no_stage(self):self.assertEqual(list((self.data/'updates/versions').glob('.prepare-*')),[])

    def save_partial(self):
        stop=threading.Event()
        def cancel(progress):
            if progress['received_bytes']:stop.set()
        with self.assertRaisesRegex(module.WorkbenchReleaseError,'cancelled'):
            self.store().prepare(self.release,progress=cancel,cancel_event=stop)
        path,=(self.data/'updates').glob('*.partial')
        self.assertEqual(path.read_bytes(),self.payload[:65536])
        return path

    def test_offline_and_throttled_retries_retain_the_last_offset(self):
        partial=self.save_partial()
        errors=[URLError('offline'),HTTPError(self.url,403,'Forbidden',{},io.BytesIO(b'forbidden')),
                HTTPError(self.url,429,'Rate limited',{},io.BytesIO(b'limited'))]
        for error in errors:
            self.network.responses[self.url]=error
            with self.subTest(error=str(error)),self.assertRaises(URLError):
                self.store().prepare(self.release)
            self.assertEqual(self.network.calls[-1][1]['Range'],'bytes=65536-')
            self.assertTrue(partial.exists())
            self.assertEqual(partial.read_bytes(),self.payload[:65536])
            if isinstance(error,HTTPError):self.assertTrue(error.closed)
            self.no_stage()
        def resumed(url):
            response=Response(self.payload[65536:],url,status=206)
            response.headers['Content-Range']=f'bytes 65536-{len(self.payload)-1}/{len(self.payload)}'
            return response
        self.network.responses[self.url]=resumed
        packet=self.store().prepare(self.release)
        self.assertEqual(self.network.calls[-1][1]['Range'],'bytes=65536-')
        self.assertEqual(Path(packet['installer']).read_bytes(),self.payload)
        self.assertFalse(partial.exists())

    def test_retry_closes_error_responses_and_preserves_partial_on_exhaustion(self):
        partial=self.save_partial()
        errors=[]
        def unavailable(url):
            error=HTTPError(url,503,'Unavailable',{},io.BytesIO(b'server error'))
            errors.append(error)
            raise error
        self.network.responses[self.url]=unavailable
        with patch.object(module.time,'sleep'),self.assertRaisesRegex(module.WorkbenchReleaseError,'stalled'):
            self.store().prepare(self.release)
        self.assertEqual(len(errors),4)
        self.assertTrue(all(error.closed for error in errors))
        self.assertEqual(partial.read_bytes(),self.payload[:65536])
        self.no_stage()

    def test_ignored_range_then_immediate_disconnect_cannot_erase_partial(self):
        partial=self.save_partial()
        def disconnect():raise URLError('connection lost')
        self.network.responses[self.url]=lambda url:Response(self.payload,url,after_read=disconnect)
        with self.assertRaises(URLError):self.store().prepare(self.release)
        self.assertEqual(partial.read_bytes(),self.payload[:65536])

    def test_rejected_range_allows_clean_retry(self):
        partial=self.save_partial()
        self.network.responses[self.url]=lambda url:Response(b'',url,status=416)
        with self.assertRaises(HTTPError):self.store().prepare(self.release)
        self.assertFalse(partial.exists())
        self.network.responses[self.url]=self.payload
        self.assertTrue(self.store().prepare(self.release)['prepared'])
        self.assertNotIn('Range',self.network.calls[-1][1])

    def test_newer_partial_is_not_overwritten_on_failed_retry(self):
        partial=self.save_partial()
        def newer(url):
            partial.write_bytes(b'newer transfer')
            raise URLError('offline')
        self.network.responses[self.url]=newer
        with self.assertRaises(URLError):self.store().prepare(self.release)
        self.assertEqual(partial.read_bytes(),b'newer transfer')
        self.no_stage()

    def test_trickling_http_response_observes_cancel_after_one_read(self):
        # Use real HTTPResponse buffering over a synthetic 1 KiB per tick body.
        stop=threading.Event()
        class SlowBody(io.RawIOBase):
            header=True
            def readable(inner):return True
            def readinto(inner,buffer):
                if inner.header:
                    inner.header=False
                    data=f'HTTP/1.1 200 OK\r\nContent-Length: {len(self.payload)}\r\n\r\n'.encode()
                else:
                    self.clock+=1
                    stop.set()
                    data=b'x'*min(1024,len(buffer))
                buffer[:len(data)]=data
                return len(data)
        class Socket:
            def makefile(inner,mode):return io.BufferedReader(SlowBody())
        def stream(url):
            response=HTTPResponse(Socket())
            response.url=url
            response.begin()
            return response
        for operation,url in [('check',LATEST_URL),('prepare',self.url)]:
            with self.subTest(operation=operation):
                self.clock=0;stop.clear()
                self.network.responses[url]=stream
                with self.assertRaisesRegex(module.WorkbenchReleaseError,'cancelled'):
                    if operation=='check':self.store().check(cancel_event=stop)
                    else:self.store().prepare(self.release,cancel_event=stop)
                self.assertEqual(self.clock,1)
                self.no_stage()

    def test_resumed_http_body_must_verify_against_the_whole_installer(self):
        for corrupt in (True,False):
            with self.subTest(corrupt=corrupt):
                self.network.responses[self.url]=self.payload
                partial=self.save_partial()
                if corrupt:
                    partial.write_bytes(b'?' + partial.read_bytes()[1:])
                rest=self.payload[65536:]
                headers=(f'HTTP/1.1 206 Partial Content\r\nContent-Length: {len(rest)}\r\n'
                         f'Content-Range: bytes 65536-{len(self.payload)-1}/{len(self.payload)}\r\n\r\n')
                class Socket:
                    def makefile(inner,mode):return io.BytesIO(headers.encode()+rest)
                response=HTTPResponse(Socket())
                response.url=self.url
                response.begin()
                self.network.responses[self.url]=lambda url:response
                if corrupt:
                    with self.assertRaisesRegex(module.WorkbenchReleaseError,'SHA-256'):
                        self.store().prepare(self.release)
                    self.assertFalse((self.store().versions/VERSION).exists())
                else:
                    packet=self.store().prepare(self.release)
                    self.assertEqual(Path(packet['installer']).read_bytes(),self.payload)
                self.assertTrue(response.closed)
                self.assertFalse(partial.exists())

    def test_timeout_recovers_with_verified_range(self):
        calls=[]
        class Interrupted(Response):
            def read(inner,amount=-1):
                if inner.tell():raise TimeoutError()
                return super().read(amount)
        def transport(request,timeout):
            calls.append(request.get_header('Range'))
            if len(calls)==1:raise TimeoutError('handshake')
            if len(calls)==2:return Interrupted(self.payload,self.url)
            r=Response(self.payload[65536:],self.url,status=206)
            r.headers['Content-Range']=f'bytes 65536-{len(self.payload)-1}/{len(self.payload)}'
            return r
        store=self.store();store.runner=transport
        with patch.object(module.time,'sleep'):
            packet=store.prepare(self.release)
        self.assertEqual(calls,[None,None,'bytes=65536-'])
        self.assertEqual(Path(packet['installer']).read_bytes(),self.payload)

    def test_resume_survives_reopen_and_rejects_wrong_range(self):
        partial=self.save_partial()
        def mismatch(request,timeout):
            self.assertEqual(request.get_header('Range'),'bytes=65536-')
            r=Response(self.payload[65536:],self.url,status=206)
            r.headers['Content-Range']=f'bytes 1-{len(self.payload)-1}/{len(self.payload)}'
            return r
        store=self.store();store.runner=mismatch
        with self.assertRaisesRegex(module.WorkbenchReleaseError,'range'):
            store.prepare(self.release)
        self.assertFalse(partial.exists())
        self.assertFalse((store.versions/VERSION).exists())
        self.assertTrue(self.store().prepare(self.release)['prepared'])

    def test_full_response_to_range_restarts_without_appending(self):
        self.save_partial()
        self.assertTrue(self.store().prepare(self.release)['prepared'])
        self.assertEqual(self.network.calls[-1][1]['Range'],'bytes=65536-')

    def test_different_digest_does_not_adopt_partial_file(self):
        self.save_partial()
        newer=self.payload[:-1]+b'Z'
        self.network.responses[self.url]=newer
        self.assertTrue(self.store().prepare(release(newer))['prepared'])
        self.assertNotIn('Range',self.network.calls[-1][1])

    def test_default_progressing_transfer_can_exceed_old_three_minute_limit(self):
        self.network.responses[self.url]=lambda url:Response(self.payload,url,after_read=self.advance)
        store=self.store();events=[]
        with patch.object(module.time,'monotonic',side_effect=lambda:self.clock):
            result=store.prepare(self.release,progress=events.append)
        self.assertGreater(self.clock,180)
        self.assertEqual(Path(result['installer']).read_bytes(),self.payload)
        self.assertEqual(result['sha256'],hashlib.sha256(self.payload).hexdigest())
        self.assertEqual(events[-1],dict(stage='verifying',received_bytes=len(self.payload),total_bytes=len(self.payload)))
        self.assertEqual(store.metadata_timeout,30)
        self.assertTrue(all(0<call[2]<=15 for call in self.network.calls))
        self.no_stage()

    def test_explicit_short_total_limit_still_stops_and_does_not_commit(self):
        self.network.responses[self.url]=lambda url:Response(self.payload,url,after_read=self.advance)
        with patch.object(module.time,'monotonic',side_effect=lambda:self.clock):
            with self.assertRaisesRegex(module.WorkbenchReleaseError,'timed out'):self.store(timeout=180).prepare(self.release)
        self.assertFalse((self.data/'updates/versions'/VERSION).exists());self.no_stage()

    def test_metadata_remains_short_bounded_for_both_check_and_prepare(self):
        def slow_metadata(url):
            def delay():self.clock+=31
            return Response(json.dumps(self.release).encode(),url,after_read=delay)
        self.network.responses[LATEST_URL]=slow_metadata
        for operation in ('check','prepare'):
            self.clock=0
            with self.subTest(operation=operation),patch.object(module.time,'monotonic',side_effect=lambda:self.clock):
                with self.assertRaisesRegex(module.WorkbenchReleaseError,'timed out'):getattr(self.store(),operation)()
            self.assertFalse((self.data/'updates').exists())

    def test_midstream_socket_stall_keeps_progress_and_retry_verifies_whole_file(self):
        class Interrupted(Response):
            def read(inner,amount=-1):
                if inner.tell():raise TimeoutError('synthetic stalled socket')
                return super().read(amount)
        self.network.responses[self.url]=lambda url:Interrupted(self.payload,url)
        events=[];store=self.store()
        with self.assertRaisesRegex(module.WorkbenchReleaseError,'download stalled'):
            store.prepare(self.release,progress=events.append)
        self.assertEqual(events[-1]['received_bytes'],65536)
        self.assertFalse((self.data/'updates/versions'/VERSION).exists());self.no_stage()
        self.network.responses[self.url]=self.payload
        result=store.prepare(self.release)
        self.assertEqual(Path(result['installer']).read_bytes(),self.payload);self.no_stage()

    def test_cancelled_slow_transfer_cannot_commit_and_explicit_retry_succeeds(self):
        cancelled=threading.Event()
        def received():self.advance();cancelled.set()
        self.network.responses[self.url]=lambda url:Response(self.payload,url,after_read=received)
        store=self.store()
        with patch.object(module.time,'monotonic',side_effect=lambda:self.clock):
            with self.assertRaisesRegex(module.WorkbenchReleaseError,'cancelled'):store.prepare(self.release,cancel_event=cancelled)
        self.assertFalse((self.data/'updates/versions'/VERSION).exists());self.no_stage()
        cancelled.clear();self.network.responses[self.url]=self.payload
        result=store.prepare(self.release,cancel_event=cancelled)
        self.assertEqual(result['sha256'],hashlib.sha256(self.payload).hexdigest())

    def test_invalid_operation_limits_are_rejected_without_creating_files(self):
        for kwargs in ({'timeout':3601},{'metadata_timeout':601},{'metadata_timeout':True},{'metadata_timeout':float('nan')},{'metadata_timeout':0}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):self.store(**kwargs)
        self.assertEqual(list(self.data.iterdir()),[])

    def test_same_tag_new_official_asset_retires_verified_packet_then_downloads_replacement(self):
        store=self.store();old=store.prepare(self.release);old_file=Path(old['installer']);old_bytes=old_file.read_bytes()
        replacement=b'MZ REPLACED OFFICIAL SYNTHETIC PACKET'*240
        new_release=release(replacement);self.network.responses[self.url]=replacement
        result=store.prepare(new_release)
        self.assertEqual(Path(result['installer']).read_bytes(),replacement)
        retired=list((self.data/'updates/retired').glob('*/package'))
        self.assertEqual(len(retired),1)
        self.assertEqual((retired[0]/old_file.name).read_bytes(),old_bytes)
        history=json.loads((retired[0].parent/'retired.json').read_text())
        self.assertEqual(history['previous_sha256'],old['sha256'])
        self.assertEqual(history['replacement_sha256'],result['sha256'])
        self.no_stage()

    def test_packet_with_unrecognized_extra_file_is_preserved_and_never_moved(self):
        store=self.store();old=store.prepare(self.release);old_file=Path(old['installer'])
        extra=old_file.parent/'user-file.txt';extra.write_bytes(b'PRESERVE')
        replacement=b'MZ NEW PACKET';new_release=release(replacement)
        self.network.responses[self.url]=replacement
        with self.assertRaisesRegex(module.WorkbenchReleaseError,'Unexpected files'):store.prepare(new_release)
        self.assertEqual(old_file.read_bytes(),self.payload);self.assertEqual(extra.read_bytes(),b'PRESERVE')
        self.assertFalse((self.data/'updates/retired').exists())

if __name__=='__main__':unittest.main()

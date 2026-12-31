"""Loopback left-hand console; explicit bounded commissioning and playback."""
import collections
import base64
import os
import copy
import hashlib
import io
import errno
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import secrets
import socket
import sys
import threading
import time
import traceback
from urllib.parse import parse_qs, urlsplit

from console_agent import validate_command, HARDWARE_COMMANDS
from vision_owner import VisionStart
from feedback_stream import feedback_release_confirmed
import recording_store
from pose_view import PoseView, validate_mapping
from demo_player import DemoPlayer
from motion_history import summarize as summarize_motion
from view_camera import DEFAULT as DEFAULT_CAMERA, validate_camera
from parameter_store import ParameterStore
from gesture_library import catalog,CATALOG,CUSTOM_IDS
from official_replay import NEW_OPPOSITION,check_preview_recording
from performance_program import PROGRAM_IDS, NEW_DANCE_IDS, DANCES
from playback_rates import PLAYBACK_SPEEDS

from runtime_paths import RESOURCE, DATA, initialize
HERE = RESOURCE
PROJECT = HERE.parents[1]
REPORTS = DATA/'console_reports'
from runtime_paths import PORT
ORIGIN = f'http://127.0.0.1:{PORT}'
REPORT_MEMORY_ITEMS=40
REPORT_MEMORY_BYTES=32*1024*1024
REPORT_MEMORY_FILE_BYTES=8*1024*1024


def local_file_error(error):
    """Describe known local file failures without publishing arbitrary exceptions."""
    from filesystem_commit import CommitConflict
    number=getattr(error,'errno',None);windows=getattr(error,'winerror',None)
    if isinstance(error,CommitConflict):
        reason='保存记录已被替换，请重新打开工作台核对 / Saved record changed; reopen the workbench to review'
    elif isinstance(error,PermissionError) or number in (errno.EACCES,errno.EPERM):
        reason='没有文件访问权限 / File access denied'
    elif number==errno.ENOSPC or windows==112:
        reason='本机存储空间不足 / Local storage is full'
    elif number==errno.EROFS:
        reason='文件位置只读 / File location is read-only'
    elif isinstance(error,FileNotFoundError):
        reason='文件或文件夹不存在 / File or folder is missing'
    elif isinstance(error,NotADirectoryError):
        reason='需要文件夹，但该位置是文件 / Expected a folder at this location'
    elif isinstance(error,IsADirectoryError):
        reason='需要文件，但该位置是文件夹 / Expected a file at this location'
    elif isinstance(error,FileExistsError):
        reason='该位置已存在文件 / A file already exists at this location'
    elif number==errno.ENAMETOOLONG:
        reason='文件路径过长 / File path is too long'
    else:
        reason='本机文件操作未完成 / Local file operation did not complete'
    code=windows if type(windows) is int else number if type(number) is int else None
    if code is not None:reason+=' (OS '+str(code)+')'
    path=getattr(error,'filename',None)
    if isinstance(path,(str,bytes)):
        if isinstance(path,bytes):path=os.fsdecode(path)
        path=''.join(c for c in path if c.isprintable())[:512]
        if path:reason+=': '+path
    return reason


def vm_client():
    from bridge_config import bridge_client
    return bridge_client()


class _FinishedFeedbackReader:
    """A verified ended reader, without retaining Windows thread handles."""
    __slots__=()

    def is_alive(self):return False
    def join(self,timeout=None):pass


_FINISHED_FEEDBACK_READER=_FinishedFeedbackReader()


def _usable_retry_frame(frame):
    # Both adapters supply a host-readable sequence and finite joint positions.
    # A connected transport alone cannot supply a renderable hand pose.
    if not isinstance(frame,dict) or type(frame.get('seq')) is not int:return False
    joints=frame.get('joints')
    if not isinstance(joints,list) or not joints:return False
    seen=set()
    for joint in joints:
        if not isinstance(joint,dict):return False
        nid=joint.get('nid');position=joint.get('position_rad')
        if (type(nid) is not int or nid in seen or type(position) not in (float,int)
                or not -math.inf<position<math.inf):return False
        seen.add(nid)
    return True


class Controller:
    def __init__(self, factory=vm_client, reports=REPORTS,parameter_path=None):
        self.factory, self.reports = factory, Path(reports)
        if self.reports == REPORTS: initialize()
        self.lock = threading.RLock()
        self._unsaved_reports=collections.OrderedDict();self._unsaved_report_bytes=0
        from device_termination import TerminationJournal
        self.termination=TerminationJournal(self.reports.parent/'device_termination.json')
        self.session_devices={}
        self.session_epochs={0:self.termination.new_session()};self.hardware_generation=0
        self.parameters=ParameterStore(parameter_path or self.reports.parent/'motion_parameters.py')
        self.parameter_worker=None
        self.player = DemoPlayer()
        from doctor import Doctor
        self.doctor=Doctor()
        from glove_bridge import GloveBridge
        self.glove=GloveBridge(factory,self.termination)
        from calibration_cli import CalibrationCLI
        self.calibration=CalibrationCLI(self.reports.parent/'calibration_reports')
        from retarget_workspace import RetargetWorkspace
        self.retarget=RetargetWorkspace(self.reports.parent)
        from retarget_tuning import TuningStore
        self.tuning=TuningStore(self.retarget.folder/'official_tuning')
        from solver_runtime import SolverRuntime
        self.solver_runtime=SolverRuntime()
        from official_tools import OfficialTools
        self.official_tools=OfficialTools()
        from studio_component import StudioComponent
        self.studio=StudioComponent()
        from official_cli import OfficialCLI
        from official_visualization import OfficialVisualization
        self.official_cli=OfficialCLI()
        self.official_viz=OfficialVisualization()
        from calibration_handover import CalibrationHandover
        self.calibration_handover=CalibrationHandover(self)
        from teleoperation_handover import TeleoperationHandover
        self.teleoperation_handover=TeleoperationHandover(self)
        from connection_switch import ConnectionSwitch
        self.connection_switch=ConnectionSwitch(self)
        self.feedback_sessions={}
        self._retired_feedback_through=-1
        self.sdk_session_configs={}
        from program_runner import ProgramRunner
        self.program=ProgramRunner(self)
        self._program_hardware_owner=None
        from group_participant import GroupParticipant
        self.group=GroupParticipant(self)
        self.client = self.stdin = None
        self.generation = 0
        self.last_update = 0.
        self.csrf = secrets.token_urlsafe(32)
        self.state = dict(connection='disconnected', message='选择设备后，点击“连接”', devices=[],
            latest=None, metrics=dict(host_hz=None, device_hz=None, age_ms=None),
            device_id=None, identified_device=None, joint_rates=[], mapping=[], mapping_device_id=None, display_selected=None,
            recording=dict(active=False, frames=0, elapsed_s=0, label='baseline', seconds=30),
            sessions=[], log=[], read_only=True, recognition_enabled=False,
            motion_enabled=False, instance='wuji-studio-v1',motion_history=[],
            camera=copy.deepcopy(DEFAULT_CAMERA),camera_revision=0,view_source='feedback',teleoperation_view_mode='automatic')
        from device_profiles import selected_profile
        self.state['device_profile']=selected_profile()
        self.state['hardware'] = dict(ready=False,active=False,actions=[],probe_ready=False,reason='先连接左手，进行单关节试动')
        self.hardware_lease = None
        self._vision_cancel_lock=threading.Lock()
        self._vision_retired=set()
        self.hardware_seen_active = False
        self.hardware_lease_generation = None
        self.hardware_lease_device = None
        motion_dir=self.reports.parent/'motion_reports'
        for path in sorted(motion_dir.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:20]:
            try:self.state['motion_history'].append(summarize_motion(json.loads(path.read_text(encoding='utf-8'))))
            except (OSError,ValueError,TypeError):pass
        if self.reports.exists():
            for path in sorted(self.reports.glob('*.json'), key=lambda p:p.stat().st_mtime, reverse=True)[:20]:
                try:
                    report = json.loads(path.read_text(encoding='utf-8'))
                    if isinstance(report,dict) and report.get('id') == path.stem:
                        self.state['sessions'].append(recording_store.restore(self.reports, report))
                except (OSError, ValueError):
                    pass
        self.log('控制台已启动，等待连接；没有自动连接设备')
        mapping_path = self.reports.parent/'display_mapping.json'
        if mapping_path.exists():
            try:
                config = json.loads(mapping_path.read_text(encoding='utf-8'))
                self.state['mapping'] = validate_mapping(config['entries'])
                self.state['mapping_device_id'] = config['device_id']
            except (ValueError, KeyError, TypeError):
                self.log('已有显示映射无效，请重新核对')
        from calibrated_teleoperation import CalibratedTeleoperation
        from calibration_portability import export_native_bundle
        self._continuation_profile=None
        self.calibrated_teleoperation=CalibratedTeleoperation(
            self._continuation_calibration,
            self._start_calibrated_session,
            self.glove.disconnect_session,self.glove.snapshot,self._continuation_idle,
            lambda proof,**kw:export_native_bundle(proof,self.reports.parent/'calibration_transfer',**kw),
            owner_workspace=os.environ.get('WUJI_FLEET_ID','main'),
            workflow_lock=self.calibration_handover.workflow_lock,
            owner_check=self._continuation_owner_check)

    def _start_calibrated_session(self,bundle):
        continuation=self.calibrated_teleoperation
        with continuation.lock:
            run_id=continuation.state.get('run_id');attempt_id=continuation.state.get('attempt_id')
        if bundle.get('source_run_id')!=run_id:raise ValueError('Calibration continuation source changed')
        guard=lambda:continuation.open_guard(run_id,attempt_id)
        with guard():pass
        config=self.connection_switch._config()
        # Host discovery and a managed Linux controller can be on
        # different broadcast domains. Carry only this freshly observed exact
        # glove endpoint; the SDK still checks its serial/side before use.
        from bridge_config import load_config
        from official_device_discovery import use_host_cli
        host_config=load_config()
        startup={}
        if use_host_cli(host_config):
            from calibration_transport import route_from_discovery
            if (getattr(self,'factory',None) is vm_client and host_config.get('mode')=='wsl'
                    and sys.platform=='win32' and getattr(sys,'frozen',False)):
                startup['pending_release']=self.glove.prefetch_release()
            route=route_from_discovery(self.calibration_devices(fresh=True),bundle['serial'])
            if route is not None:bundle={**bundle,'glove_route':route}
        def ready(receipt):
            # A late receipt must not change mapping settings after its exact
            # intent was cancelled. The same guard is repeated at mutations
            # and by the Bridge around its final open dispatch.
            with guard():pass
            return self._continuation_model_ready(receipt,_open_guard=guard)
        with guard():pass
        Controller._retire_sdk_session_config(self)
        session=self.glove.start_calibrated(bundle,ready,expected_profile=self._continuation_profile,open_guard=guard,**startup)
        self.sdk_session_configs[session]=config
        return session

    def _saved_profile_scope(self,proof=None,*,attempt=None,config=None,expected_profile=None,internal=False):
        """Only the exact live purpose switch may consume a saved native profile."""
        switch=self.connection_switch
        with switch.lock:
            current=copy.deepcopy(switch.state)
            if (current.get('busy') is not True or not current.get('attempt_id')
                    or internal and not switch.internal or attempt is not None and current['attempt_id']!=attempt):
                raise ValueError('设备用途切换已改变，未接入手套 / Device purpose switch changed; glove was not opened')
        switch._check_cancel()
        if config is not None and switch._config()!=config:raise ValueError('Controller configuration changed during saved-profile transfer')
        with self.lock:
            if getattr(self,'desktop_closing',False):raise ValueError('Session is closing')
            if proof is not None and (proof.get('source_kind')!='saved_profile' or proof.get('source_run_id') is not None
                    or proof.get('source_workspace')!=(os.environ.get('WUJI_FLEET_ID') or 'main')):
                raise ValueError('Saved profile belongs to another workspace or source')
            if expected_profile is not None:
                selected=self.state['device_profile']
                if selected['id']!=expected_profile or proof is None or selected['side']!=proof.get('side'):
                    raise ValueError('Saved profile side or teleoperation target changed')
        return current

    def _warm_teleoperation_runtime(self,route):
        if getattr(self,'factory',None) is vm_client and route.get('mode')=='wsl':
            from managed_runtime import warm_for_teleoperation
            warm_for_teleoperation()

    def _saved_profile_preflight(self,serial,side,profile=None,*,cancel_check=None):
        from saved_calibration import preflight_saved_profile
        from cli_coordination import gate,reservation
        from connection_switch import owner
        from bridge_config import load_config
        from official_device_discovery import use_native
        route=load_config()
        if not use_native(route):raise ValueError('Saved native profiles are unavailable for this controller')
        scope=self._saved_profile_scope(internal=True);attempt=scope['attempt_id'];config=self.connection_switch._config()
        def check():
            if cancel_check is not None:cancel_check()
            self._saved_profile_scope(attempt=attempt,config=config)
        # Pin the exact owner around read-only official profile export. This
        # allows its own Viewer, never an unrelated reservation or SDK session.
        with gate(self.official_viz.folder):
            check();source=owner(self.snapshot())
            if source!=scope.get('source'):raise ValueError('Device owner changed before saved-profile preflight')
            marker=reservation(self.official_viz.folder)
            if marker and not (source and source['mode']=='official' and marker.get('kind')=='viz' and marker.get('token')==source['session']):
                raise ValueError('Another device task owns the official profile')
            self._warm_teleoperation_runtime(route)
            # Read the SDK catalog while the exact wearer is being exported.
            # No client, device or profile import starts on this thread.
            pending=None
            def lookup():
                nonlocal pending
                pending=self.glove.prefetch_release()
            options={}
            if (getattr(self,'factory',None) is vm_client and route.get('mode')=='wsl'
                    and sys.platform=='win32' and getattr(sys,'frozen',False)):
                options['wearer_verified']=lookup
            proof=preflight_saved_profile(serial,side,profile,folder=self.reports.parent/'saved_profile_transfer',
                workspace=os.environ.get('WUJI_FLEET_ID') or 'main',cancel_check=check,**options)
            check()
            if owner(self.snapshot())!=source:raise ValueError('Device owner changed during saved-profile preflight')
            if pending is not None:
                with self.lock:
                    self._saved_catalog=(attempt,config,proof['transfer_id'],pending)
            return proof

    def _prepare_saved_profile(self,proof,*,cancel_check=None):
        from saved_calibration import _prepare_pinned_saved_profile
        scope=self._saved_profile_scope(proof,internal=True);config=self.connection_switch._config()
        def check():
            if cancel_check is not None:cancel_check()
            self._saved_profile_scope(proof,attempt=scope['attempt_id'],config=config)
        return _prepare_pinned_saved_profile(proof,cancel_check=check)

    def _start_saved_profile_session(self,bundle,proof,*,expected_profile,timeout_ms=250):
        from calibration_portability import CONTEXT_FIELDS,validate_continuation
        from saved_calibration import verify_saved_snapshot
        if type(timeout_ms) is not int or not 100<=timeout_ms<=2000:
            raise ValueError('Invalid saved-profile glove timeout')
        proof=copy.deepcopy(proof)
        private={k:copy.deepcopy(v) for k,v in bundle.items() if k in CONTEXT_FIELDS|{'bundle_path','glove_route','source_kind','transfer_id'}}
        private=validate_continuation(private,path=True)
        keys=('source_kind','source_run_id','transfer_id','source_workspace','serial','side','source_profile',
              'source_user_id','model_sha256','model_bytes','bundle_sha256','bundle_bytes')
        if any(private.get(k)!=proof.get(k) for k in keys):raise ValueError('Saved profile transfer identity changed')
        scope=self._saved_profile_scope(proof,expected_profile=expected_profile,internal=True)
        attempt=scope['attempt_id'];config=self.connection_switch._config();started={}
        def check():self._saved_profile_scope(proof,attempt=attempt,config=config,expected_profile=expected_profile)
        # The source has already been released. Use the existing exact official
        # route across Windows/managed-controller broadcast domains.
        from bridge_config import load_config
        from official_device_discovery import use_native
        controller_route=load_config()
        startup={}
        guard_link=None
        if use_native(controller_route):
            from calibration_transport import route_from_discovery
            check()
            with self.lock:
                lookup=getattr(self,'_saved_catalog',None)
                if lookup and lookup[:3]==(attempt,config,proof['transfer_id']):
                    self._saved_catalog=None
                    startup['pending_release']=lookup[3]
            recent=getattr(getattr(self,'official_viz',None),'take_entry_device',None)
            row=(recent(proof['serial'],glove_side=proof['side'])
                 if scope.get('source') is None and callable(recent) else None)
            route=route_from_discovery([row],proof['serial']) if isinstance(row,dict) else None
            source=scope.get('source')
            if (route is None and scope.get('source_released') is True and scope.get('phase')=='connecting'
                    and isinstance(source,dict) and source.get('mode')=='official' and source.get('kind')=='glove'
                    and source.get('serial')==proof['serial'] and source.get('session')):
                handover=getattr(self.official_viz,'take_released_glove',None)
                if callable(handover):
                    released=handover(source,proof['serial'],proof['side'],controller_route)
                    if released is not None:route,guard_link=released
            if route is None:
                # Retain scan overlap for callers without an earlier lookup.
                if (not startup and getattr(self,'factory',None) is vm_client and controller_route.get('mode')=='wsl'
                        and sys.platform=='win32' and getattr(sys,'frozen',False)):
                    startup['pending_release']=self.glove.prefetch_release()
                route=route_from_discovery(self.calibration_devices(fresh=True),proof['serial'])
            check()
            if route is not None:private['glove_route']=route
        def ready(receipt):
            check()
            expected={k:proof[k] for k in ('source_kind','source_run_id','transfer_id','source_workspace','source_profile','serial','side','model_sha256')}
            if (not isinstance(receipt,dict) or any(receipt.get(k)!=v for k,v in expected.items())
                    or receipt.get('owner_user_id')!=proof['source_user_id'] or type(receipt.get('imported')) is not bool):
                raise ValueError('Saved profile SDK readback identity differs')
            # The switch's main thread owns the workflow/file gate while it
            # awaits this reader. Do not acquire that gate again in the reader.
            verify_saved_snapshot(proof,cancel_check=check)
            if guard_link is not None:guard_link()
            with self.lock:
                check()
                with self.glove.lock:
                    context=self.glove._continuation or {}
                    if (self.glove.stopping or self.glove.session!=started.get('session')
                            or any(context.get(k)!=private.get(k) for k in keys)):
                        raise ValueError('Saved profile SDK session changed')
                selected=self.state['device_profile'];binding=self.retarget.context(selected)['binding']
                # Binding reads may block while this exact switch is cancelled
                # or its bridge changes. Guard the writes in the same Bridge ->
                # switch order used by the bridge's final open dispatch.
                with self.glove.lock:
                    with self.connection_switch.open_guard(attempt):
                        check()
                        context=self.glove._continuation or {}
                        if (self.glove.stopping or self.glove.session!=started.get('session')
                                or any(context.get(k)!=private.get(k) for k in keys)):
                            raise ValueError('Saved profile SDK session changed')
                        context=self.retarget.select({**binding,'glove_serial':proof['serial'],'sdk_user':proof['source_user_id']},selected)
                        tuning=self.tuning.context(context['binding'])
                        if tuning['engine']!='sdk':self.tuning.select_engine(context['binding'],'sdk')
                        self.state['view_source']='glove'
                        return dict(timeout_ms=timeout_ms,retarget=context['settings'],solver=dict(engine='sdk',values=tuning['values']))
        with self.lock:
            check()
            Controller._retire_sdk_session_config(self)
            started['session']=self.glove.start_calibrated(private,ready,expected_profile=expected_profile,
                open_guard=lambda:self.connection_switch.open_guard(attempt),**startup)
            self.sdk_session_configs[started['session']]=config
        return started['session']

    def _continuation_calibration(self):
        # No discovery, user refresh or SDK access in this read-only view.
        with self.calibration.lock:
            run=copy.deepcopy(self.calibration.run)
        return dict(run=run,cleanup_required=(run.get('source') in ('official_tty','official_jsonl_native','official_user_import_tty','official_user_import_copy')
            and run.get('running') is False and run.get('id') is not None and run.get('cleanup_confirmed') is not True))

    def _continuation_idle(self):
        from studio_component import require_idle
        from cli_coordination import reservation
        from managed_runtime import status as runtime_status
        if getattr(self,'desktop_closing',False):raise ValueError('Session is closing')
        if runtime_status().get('busy'):raise ValueError('Wait for controller installation')
        state=self.snapshot()
        switch=getattr(self,'connection_switch',None)
        if switch is not None and switch.internal:state['connection_switch']={}
        if (state['calibration_connection'].get('busy') or state['teleoperation_connection'].get('busy')):
            raise ValueError('Another device task is switching')
        continuation=state.get('calibrated_teleoperation') or {}
        if continuation.get('busy') and not self.calibrated_teleoperation.internal:
            raise ValueError('Calibration continuation is still in progress')
        if reservation(self.official_viz.folder) or any(state['official_viz'].get(k) for k in ('active','busy','reserved','scanning')):
            raise ValueError('Finish the official CLI device session first')
        if any(state['official_studio'].get(k) for k in ('active','busy','reserved')):
            raise ValueError('Finish the Studio session first')
        require_idle(state,self.doctor.snapshot())

    def _continuation_owner_check(self,proof):
        from studio_component import enforce_session_owner
        from cli_coordination import enforce
        # This private entry bypasses the ordinary action dispatcher, so it
        # must retain both existing global native/component owner gates.
        enforce_session_owner(dict(name='glove_scan'))
        enforce(dict(name='glove_scan'))
        with self.lock:
            selected=self.state['device_profile']
            if (getattr(self,'desktop_closing',False) or self._continuation_profile!=selected['id']
                    or selected['side']!=proof['side']
                    or proof['source_workspace']!=os.environ.get('WUJI_FLEET_ID','main')):
                raise ValueError('工作区或目标型号已变化，请重新核对 / Workspace or target profile changed; review it first')

    def _continuation_model_ready(self,receipt,*,_open_guard=None):
        from calibration_portability import file_digest,IDENT
        from contextlib import nullcontext
        with self.lock:
            proof=self.calibrated_teleoperation._current_proof()
            self._continuation_owner_check(proof)
            expected={k:proof[k] for k in ('source_run_id','source_workspace','source_profile','serial','side','model_sha256')}
            if (not isinstance(receipt,dict) or any(receipt.get(k)!=v for k,v in expected.items())
                    or not isinstance(receipt.get('owner_user_id'),str) or not IDENT.fullmatch(receipt['owner_user_id'])
                    or receipt.get('owner_user_id')!=proof.get('source_user_id')
                    or type(receipt.get('imported')) is not bool
                    or file_digest(proof['model_path'])!=(proof['model_sha256'],proof['model_bytes'])):
                raise ValueError('标定接续证明已变化，未打开手套 / Calibration continuation identity changed; glove was not opened')
            with self.glove.lock:
                context=self.glove._continuation or {}
                if (self.glove.stopping or context.get('source_user_id')!=proof.get('source_user_id')
                        or any(context.get(k)!=v for k,v in expected.items())):
                    raise ValueError('Calibration controller session changed')
            # Bridge.lock above is released before taking the local intent
            # guard. Never invert the final Bridge -> continuation lock order.
            with _open_guard() if _open_guard is not None else nullcontext():
                profile=self.state['device_profile']
                binding=self.retarget.context(profile)['binding']
                binding=dict(binding,glove_serial=proof['serial'],sdk_user=receipt['owner_user_id'])
                context=self.retarget.select(binding,profile)
                tuning=self.tuning.context(context['binding'])
                if tuning['engine']!='sdk':self.tuning.select_engine(context['binding'],'sdk')
                # The human URDF stays in the official SDK user store. The worker
                # applies a missing online-IK model parameter and verifies readback;
                # it never replaces a foreign override or the robot model.
                self.state['view_source']='glove'
                return dict(timeout_ms=250,retarget=context['settings'],
                    solver=dict(engine='sdk',values=tuning['values']))

    def task_context_action(self,expected_context,action,payload=None):
        from task_control import execute
        return execute(self,expected_context,action,payload)

    def _task_context_dispatch(self,action,payload,state):
        glove=state.get('glove') or {}
        if action=='continue_teleoperation':
            offered=self.calibrated_teleoperation.snapshot()
            return self.action(dict(name='calibrated_teleoperation_continue',
                run_id=offered.get('run_id'),expected_revision=offered.get('expected_revision')))
        if action=='pair_prepare':
            profile=state['device_profile'];binding=self.retarget.context(profile)['binding']
            if (payload['profile']!=profile['id'] or payload['sdk_user']!=binding['sdk_user']
                    or payload['sdk_user']!=(glove.get('user') or {}).get('user_id')
                    or glove.get('connection')!='receiving' or not (glove.get('stream') or {}).get('fresh')
                    or (glove.get('feedback') or {}).get('device_id')):
                raise ValueError('Pairing source, user or target profile changed')
            from connection_switch import _observed_hand_endpoint,_reject_address_conflict
            directory=self.device_inventory()
            _reject_address_conflict(directory['devices'],payload['hand_serial'])
            from retarget_workspace import MappingSwitchRequired
            try:self.action(dict(name='retarget_binding_save',binding=dict(binding,hand_serial=payload['hand_serial'])))
            except MappingSwitchRequired:
                from task_sessions import context_digest
                return self.connection_switch.start(dict(name='connection_switch',request_id=secrets.token_hex(16),
                    expected_owner=context_digest(state),target=dict(mode='teleoperation',serial=binding['glove_serial'],
                        user_id=binding['sdk_user'],profile=profile['id'],hand_serial=payload['hand_serial'])),pair_target=payload)
            prepare=dict(name='glove_prepare',serial=payload['hand_serial'])
            from bridge_config import load_config
            if profile['generation']=='hand2' and load_config().get('mode') in ('wsl','macvm'):
                # A task-released hand can disappear from the directory. The
                # SDK still verifies the exact serial when no locator remains.
                row=next((r for r in directory['devices'] if r['sn']==prepare['serial']
                    and r.get('kind')=='hand' and r.get('generation')=='hand2' and r.get('side')==profile['side']
                    and r.get('stale') is False and not r.get('conflict') and not r.get('workspace_owners')),None)
                if row and not directory.get('workspace_errors'):
                    address=_observed_hand_endpoint(row,profile['side'])
                    if address:prepare['address']=address
            return self.action(prepare)
        if action=='unpair':
            session=glove.get('session_id')
            old=self.retarget.context(state['device_profile'])['binding']
            result=self.action(dict(name='glove_unpair'))
            deadline=time.monotonic()+5.
            while time.monotonic()<deadline:
                current=self.glove.snapshot()
                if current.get('session_id')!=session:raise ValueError('Glove session changed during unpair')
                if current.get('hand_unpaired') is True and not (current.get('feedback') or {}).get('device_id'):
                    with self.lock:
                        binding=self.retarget.context(self.state['device_profile'])['binding']
                        if binding!=old:raise ValueError('Pairing changed during hand cleanup')
                        self.retarget.select(dict(binding,hand_serial=''),self.state['device_profile'])
                    return dict(unpaired=True,glove=current)
                if not current.get('busy') or current.get('connection')!='receiving':break
                time.sleep(.025)
            raise ValueError('灵巧手释放尚未确认，未标记解除配对 / Hand cleanup unconfirmed; unpair was not marked complete')
        if action in ('pause','resume'):
            if glove.get('busy'):
                if action=='resume':raise ValueError('Start hand following explicitly from teleoperation')
                return self.action(dict(name='glove_stop'))
            from task_sessions import hand_playback,hand_group_active
            controls=hand_playback(state)
            if hand_group_active(state):
                raise ValueError('Use the ensemble pause/resume control')
            if action=='pause' and controls['can_resume']:return dict(paused=True)
            if action=='resume' and controls['can_pause']:return dict(paused=False)
            if controls['can_'+action]:
                prefix={'program':'program','hardware':'hardware','preview':'demo'}[controls['mode']]
                command=dict(name=prefix+'_'+action)
                if prefix=='hardware':command['lease']=self.hardware_lease
                return self.action(command)
            # Old clients used pause as the emergency stop for pending/unknown
            # hardware. Preserve that escape, never reinterpret it as resume.
            if action=='resume' or not (self.hardware_lease or (state.get('hardware') or {}).get('active') is not False):
                raise ValueError('This playback control is unavailable; refresh the task')
            action='stop'
        if action=='stop':
            if glove.get('busy'):return self.action(dict(name='glove_stop'))
            result=self.action(dict(name='program_stop'))
            if self.hardware_lease or (state.get('hardware') or {}).get('active') is not False:
                return self.action(dict(name='hardware_stop'))
            if (state.get('playback') or {}).get('active'):return self.action(dict(name='demo_stop'))
            return result
        if action=='disconnect':
            if (state.get('calibrated_teleoperation') or {}).get('busy'):
                return self.action(dict(name='calibrated_teleoperation_cancel',
                    run_id=state['calibrated_teleoperation'].get('run_id'),
                    attempt_id=state['calibrated_teleoperation'].get('attempt_id')))
            from task_sessions import pending_teleoperation
            pending=pending_teleoperation(state)
            if pending:
                return self.action(dict(name='teleoperation_handover_cancel',
                    viewer_token=pending['viewer_token'],attempt_id=pending['attempt_id']))
            if glove.get('busy'):
                from device_termination import unconfirmed
                if (glove.get('hardware') or {}).get('active',False) is not False or self.glove.lease or unconfirmed(state):
                    raise ValueError('请先停止动作并确认停用，再断开设备 / Stop and confirm the exact hand disable before disconnecting')
                return self.action(dict(name='glove_disconnect'))
            if (state.get('official_viz') or {}).get('active'):return self.action(dict(name='official_viz_stop'))
            if (state.get('calibration') or {}).get('running'):return self.action(dict(name='calibration_cancel'))
            from device_termination import unconfirmed
            if self.hardware_lease or (state.get('hardware') or {}).get('active') is not False or unconfirmed(state):
                raise ValueError('请先停止动作并确认停用，再断开设备 / Stop and confirm the exact hand disable before disconnecting')
            return self.action(dict(name='disconnect'))
        raise ValueError('Unsupported typed task action')

    def log(self, text):
        self.state['log'].append(dict(time=datetime.now().strftime('%H:%M:%S'), text=text))
        self.state['log'] = self.state['log'][-60:]

    def _demonstration_scope(self):
        with self.lock:
            if not hasattr(self,'demonstrations'):
                from demonstration_scope import DemonstrationScope
                self.demonstrations=DemonstrationScope()
            return self.demonstrations

    def _demonstration_action(self,command):
        with self.lock:
            if getattr(self,'desktop_closing',False) and command.get('name')!='demo_stop':
                raise ValueError('会话正在结束，请稍候 / Session is closing; please wait')
            return self._demonstration_scope().command(command)

    def demonstration_snapshot(self,profile_id,display=None):
        from demonstration_scope import demonstration_state,display_profile
        profile_id=display_profile(profile_id)['id']
        with self.lock:
            return demonstration_state(self.snapshot(),profile_id,self._demonstration_scope().snapshot(profile_id),display)

    def snapshot(self):
        with self.lock:
            result = copy.deepcopy(self.state)
            result['hardware'].pop('handled_lease',None)
            result['hardware']['start_pending'] = bool(self.hardware_lease and not self.hardware_seen_active)
            result['session_generation']=getattr(self,'generation',0)
            # The current feedback reader remains an owned transport after a
            # stale/error event clears live device identity. This projection
            # authorizes only an exact explicit cleanup request, never connect.
            result['hand_feedback_session']=None
            record=getattr(self,'feedback_sessions',{}).get(result['session_generation'])
            if record is not None and result.get('connection')!='disconnected':
                serial=record.get('serial');actual=getattr(self,'session_devices',{}).get(result['session_generation'])
                if (isinstance(serial,str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial)
                        and actual in (None,serial)):
                    hardware=result.get('hardware') or {};identity=record.get('identity') or {}
                    result['hand_feedback_session']=dict(source='owned_feedback_reader',serial=serial,
                        session=result['session_generation'],profile=identity.get('profile'),
                        can_disconnect=hardware.get('active') is False and not self.hardware_lease and not self.glove.busy,
                        exit_confirmed=feedback_release_confirmed(record) and not self.hardware_lease)
            try:result['retarget_binding']=self.retarget.selection(result['device_profile'])
            except (ValueError,OSError):result['retarget_binding']=None
            result['solver_runtime']=self.solver_runtime.snapshot()
            result['official_studio']=self.studio.snapshot()
            result['official_viz']=self.official_viz.snapshot()
            result['official_cli']=self.official_cli.snapshot()
            from cli_coordination import reservation
            marker=reservation()
            result['maintenance']=dict(busy=marker.get('kind') in {'firmware_check','firmware','sdk_check','sdk_update','unknown'},
                kind=marker.get('kind'),serial=marker.get('serial'))
            catalog_observer = getattr(self, 'firmware_catalog_observer', None)
            if catalog_observer is not None:
                catalog_state = catalog_observer()
                result['maintenance']['catalog_busy'] = catalog_state.get('busy') is True
            # The user explicitly requested a live visual preview before full
            # calibration. This observed node-group profile is provisional and
            # display-only; it must never authorize hardware command mapping.
            expected = list(range(20)) if result['device_profile']['generation']=='hand1' else [f*5+j+1 for f in range(5) for j in range(4)]
            observed = sorted(r['nid'] for r in result['joint_rates'])
            verified = bool(result['mapping']) and result['mapping_device_id']==result['device_id']
            result['mapping_verified'] = verified
            if not verified and observed == expected and result['device_id']:
                result['mapping'] = [dict(index=i,nid=nid,sign=1,offset=0.,verified=False) for i,nid in enumerate(expected)]
                result['mapping_device_id'] = result['device_id']
                result['mapping_source'] = 'provisional_observed_node_groups_display_only'
            age = result['metrics'].get('age_ms')
            if age is not None:
                age += max(0, time.monotonic()-self.last_update)*1000
            stale = age is None or age > 500 or result['connection'] != 'connected'
            result['stale'] = stale
            result['metrics']['age_ms'] = age
            if stale:
                result['latest'] = None
                result['metrics']['host_hz'] = result['metrics']['device_hz'] = None
                for joint in result['joint_rates']:
                    joint.update(host_hz=None, device_hz=None, status='stale')
            result['csrf'] = self.csrf
            result['playback'] = self.player.snapshot(profile_id=result['device_profile']['id'])
            result['demonstration_playback'] = self._demonstration_scope().snapshot()
            result['parameter_sync']=dict(self.parameters.sync_status)
            result['glove']=self.glove.snapshot()
            (result['glove'].get('hardware') or {}).pop('handled_lease',None)
            result['glove']['controller_config']=getattr(self,'sdk_session_configs',{}).get(result['glove'].get('session_id'))
            result['unconfirmed_devices']=self.termination.snapshot()
            result['program']=self.program.snapshot()
            # Public run identity without exposing the secret motion lease.
            result['hardware_control_id']=(__import__('hashlib').sha256(self.hardware_lease.encode()).hexdigest()
                if self.hardware_lease else None)
            result['group']=self.group.snapshot()
            with self.calibration.lock:
                result['calibration']={k:self.calibration.run.get(k) for k in ('running','status','side','user','id','serial','source','phase','cleanup_confirmed','interface')}
                result['calibration']['cleanup_required']=(self.calibration.run.get('source') in ('official_tty','official_jsonl_native','official_user_import_tty','official_user_import_copy')
                    and self.calibration.run.get('running') is False and self.calibration.run.get('id') is not None
                    and self.calibration.run.get('cleanup_confirmed') is not True)
            result['calibration_connection']=self.calibration_handover.snapshot()
            result['teleoperation_connection']=self.teleoperation_handover.snapshot()
            continuation=getattr(self,'calibrated_teleoperation',None)
            result['calibrated_teleoperation']=continuation.snapshot() if continuation is not None else dict(busy=False,can_continue=False)
            switch=getattr(self,'connection_switch',None)
            if switch is not None:result['connection_switch']=switch.snapshot(result)
            observer=getattr(self,'version_observer',None)
            if observer:observer([result])
            return result

    def parameter_snapshot(self):
        with self.lock:return self.parameters.snapshot()

    def device_inventory(self):
        """A passive shared directory. Reading it never discovers or connects."""
        from device_inventory import build_inventory,merge_inventories
        from cli_coordination import reservation
        state=self.snapshot();viz=state['official_viz']
        result=build_inventory(viz=viz,controller=state,glove=state['glove'])
        local_official={row['sn'] for row in result['devices'] if row['official_available']}
        owners={};workspace_errors=[];inventories=[result]
        for workspace in getattr(self,'inventory_observer',lambda:[])():
            if not workspace.get('state'):
                workspace_errors.append(dict(id=workspace.get('id'),error='Workspace unavailable'));continue
            observed=workspace['state']
            child=build_inventory(viz=observed.get('official_viz'),controller=observed,glove=observed.get('glove'))
            inventories.append(child)
            for row in child['devices']:
                if row['in_use']:owners.setdefault(row['sn'],[]).append(dict(id=workspace.get('id'),label=workspace.get('label')))
        if len(inventories)>1:result=merge_inventories(inventories)
        for row in result['devices']:
            # A sibling's advertisement is not this Viewer's scan authority.
            row['official_available']=row['sn'] in local_official
            if row['sn'] in owners:row['workspace_owners']=owners[row['sn']]
        reason=None
        sdk_scan=False
        cli_scanning=bool(viz.get('scanning'))
        cli_reserved=bool(reservation(self.official_viz.folder))
        sdk_scanning=bool(state['glove'].get('busy') and state['glove'].get('hand_scanning') is True
            and not cli_scanning and not cli_reserved)
        if cli_scanning:reason='正在扫描设备 / Device discovery is running'
        elif cli_reserved:reason='官方 CLI 会话正在使用设备目录 / An official CLI session is active'
        elif sdk_scanning:
            reason='正在查找灵巧手 / Hand discovery is running';sdk_scan=True
        else:
            try:self.official_viz.check_scan()
            except (ValueError,OSError,RuntimeError) as error:reason=str(error)[:700]
        # Explain the common local owner instead of an opaque global failure.
        if reason and state['glove'].get('busy') and not (cli_scanning or cli_reserved or sdk_scanning):
            reason='手套预览或遥操作正在使用设备；已有设备仍可查看，请先在原会话中断开再重新扫描 / Glove preview or teleoperation owns the device; disconnect in its session before rescanning'
            check=getattr(self,'sdk_hand_scan_check',None)
            if callable(check):
                try:check();reason=None;sdk_scan=True
                except (ValueError,OSError,RuntimeError):pass
        if workspace_errors and not reason:reason='无法确认其他工作区的状态 / Another workspace state is unavailable'
        from connection_switch import readonly_discovery
        # An empty but successful native scan is a valid result. Only the
        # optional supplemental scan depends on preparing teleoperation.
        optional_missing=bool(not sdk_scan and not viz.get('error') and viz.get('scanned_at') is not None
                              and viz.get('sdk_optional_unavailable') and viz.get('sdk_error'))
        result.update(scanning=cli_scanning or sdk_scanning,
                      scanned_at=state['glove'].get('hands_at') if sdk_scan else viz.get('scanned_at'),
                      scan_completed_at=state['glove'].get('hands_at') if sdk_scan else viz.get('scan_completed_at'),
                      discovery_interruptible=readonly_discovery(state) and not workspace_errors
                          and (state.get('connection_switch') or {}).get('can_switch') is True,
                      error=(state['glove'].get('hand_scan_error') or None) if sdk_scan else
                          viz.get('error') or (viz.get('sdk_error') if not result['devices'] and not optional_missing else None),
                      sdk_optional_unavailable=optional_missing,
                      scan_allowed=not reason and bool(viz.get('supported')),
                      blocked_reason=reason,backend='sdk_session' if sdk_scan else viz.get('backend'),
                      sdk_error=viz.get('sdk_error'),network_notice=viz.get('network_notice'),workspace_errors=workspace_errors)
        return result

    def calibration_devices(self,fresh=False):
        from device_inventory import normalize_devices
        if fresh:
            rows=self.official_viz.discover_inline()
            return [row for row in normalize_devices(rows,source='official_cli',observed_at=time.time())['devices'] if row['selectable']]
        state=self.official_viz.snapshot()
        if (state.get('error') or state.get('scanning') or not state.get('scanned_at')
                or not 0<=time.time()-state['scanned_at']<=30):return []
        return [row for row in normalize_devices(state.get('devices',[]),source='official_cli',observed_at=state['scanned_at'])['devices'] if row['selectable']]

    def visualization_status(self,theme=None):
        result=self.official_viz.snapshot(theme)
        if result.get('can_start'):
            try:self.official_viz.idle_check()
            except (ValueError,OSError,RuntimeError) as error:
                result.update(can_start=False,blocked_reason=str(error)[:700])
        return result

    def synchronize_parameters(self,source):
        client=None;error=None
        try:
            client=self.factory();self.parameters.transfer(client,source)
        except Exception:
            error='请检查控制端连接配置；保留本机参数'
        finally:
            if client:
                try:client.close()
                except Exception:pass
            with self.lock:
                self.parameters.finish_sync(source,error)
                self.log(self.parameters.sync_status['message'])

    def clear_live(self):
        self.state['identified_device']=None
        self.state['device_version']=None
        self.state['hardware']['probe_ready']=False
        self.state['hardware']['trial_ready']=False
        self.state['latest'] = None
        self.state['metrics'] = dict(host_hz=None, device_hz=None, age_ms=None)
        self.state['joint_rates'] = []
        if self.state['hardware'].get('active'):
            self.state['hardware'].update(ready=False,active=None,reason='连接已结束，电机停用结果待确认')
            self.state['motion_enabled']=None
        else:
            self.state['hardware'].update(ready=False,actions=[])
        self.termination.observe('hand',self.state.get('device_id'),self.state['hardware'],self.session_epochs.get(self.hardware_generation,0))

    def _retire_feedback_sessions(self):
        """Called under lock; never discard a current or uncertain reader."""
        pinned={self.generation,self.hardware_generation}
        if self.hardware_lease:pinned.add(self.hardware_lease_generation)
        for generation,record in list(self.feedback_sessions.items()):
            if generation in pinned:continue
            hardware=record.get('hardware') or {};thread=record.get('thread')
            if thread is not None and not thread.is_alive():
                # Retain unknown device/ACK evidence, not the dead thread's
                # synchronization handles. This is not a worker-close ACK.
                record['thread']=thread=_FINISHED_FEEDBACK_READER
            if not feedback_release_confirmed(record):continue
            self.feedback_sessions.pop(generation)
            self.session_epochs.pop(generation,None)
            self.session_devices.pop(generation,None)
            self._retired_feedback_through=max(getattr(self,'_retired_feedback_through',-1),generation)

    def _retire_sdk_session_config(self):
        """Retain current/unknown SDK ownership; retire one confirmed predecessor."""
        if not self.sdk_session_configs:return
        with self.lock:
            state=self.glove.snapshot();session=state.get('session_id');cleanup=state.get('session_cleanup') or {}
            if (state.get('busy') is False and type(session) is int
                    and type(cleanup.get('session_id')) is int and cleanup['session_id']==session
                    and cleanup.get('cleanup_confirmed') is True):
                self.sdk_session_configs.pop(session,None)

    def send(self, command):
        if self.stdin is None:
            raise ValueError('尚未建立反馈连接')
        self.stdin.write(json.dumps(command)+'\n')
        self.stdin.flush()

    def _validate_glove_intent(self,command):
        from glove_bridge import session_intent
        from glove_protocol import CancellationNotDispatched
        expected,revision,_=session_intent(command)
        with self.glove.lock:
            if expected!=self.glove.session or revision!=self.glove.action_revision:
                raise CancellationNotDispatched('手套会话已改变，原操作未发送 / Glove session changed; the original command was not sent')
            if command.get('name')=='glove_open':self.glove._require_openable()
    def _scoped_glove_stop(self,command,*,workflow_held=False):
        if command.get('name') not in ('glove_stop','glove_disconnect'):raise ValueError('Invalid scoped glove stop')
        self._validate_glove_intent(command)
        # A local stop of the old SDK owner must not cancel or release the
        # source of a newer handover. Its exact Cancel has separate tokens.
        workflow=self.calibration_handover.workflow_lock
        if not workflow_held and not workflow.acquire(blocking=False):
            raise ValueError('设备正在切换，请使用当前任务的取消按钮 / A device task is switching; use its Cancel button')
        try:
            with self.lock,self.glove.lock:
                result=self.glove.action(command)
                return dict(result or {},session_id=self.glove.session,action_revision=self.glove.action_revision)
        finally:
            if not workflow_held:workflow.release()

    def action(self, command,*,_workflow_held=False):
        if isinstance(command,dict) and command.get('name')=='calibration_cancel' and set(command)!={'name'}:
            keys=set(command)
            if keys=={'name','request_id'}:
                run_id=self.calibration_handover.cancel_request(command['request_id'])
                with self.calibration.lock:current=copy.deepcopy(self.calibration.run)
                if run_id is not None and current.get('id')==run_id:
                    from glove_protocol import CancellationNotDispatched
                    try:result=self.calibration.cancel(expected_run=run_id)
                    except CancellationNotDispatched:
                        with self.calibration.lock:current=copy.deepcopy(self.calibration.run)
                        if current.get('id')==run_id:raise
                        result=dict(run=current)
                else:result=dict(run=current)
                return dict(calibration=result,calibration_connection=self.calibration_handover.snapshot(),cancelled_request_id=command['request_id'])
            if keys=={'name','expected_run'}:
                expected=command['expected_run']
                if not isinstance(expected,str) or not re.fullmatch('[0-9a-f]{32}',expected):raise ValueError('Invalid calibration run identity')
                return dict(calibration=self.calibration.cancel(expected_run=expected))
            raise ValueError('Invalid scoped calibration cancellation')
        if isinstance(command,dict) and command.get('name')!='hand_feedback_disconnect' and ('expected_session' in command
                or command.get('name') in ('glove_stop','glove_disconnect','glove_follow','glove_open') and 'expected_revision' in command):
            if command.get('name') in ('glove_stop','glove_disconnect'):return self._scoped_glove_stop(command)
            self._validate_glove_intent(command)
        if isinstance(command,dict) and command.get('name')=='connection_switch_cancel':
            return self.connection_switch.cancel(command)
        if isinstance(command,dict) and 'display_profile' in command:
            return self._demonstration_action(command)
        if isinstance(command,dict) and command.get('name')=='session_close':
            from desktop_lifecycle import close_block_reason
            with self.lock:
                deadline=command.get('update_close_deadline')
                if deadline is not None:
                    from desktop_tools import update_remaining
                    if update_remaining(deadline)>10.:raise ValueError('Invalid application update close budget')
                blocked=close_block_reason(self.snapshot(),self.doctor.snapshot())
                if blocked:return dict(ok=False,error=blocked)
            # A timed update close cannot cancel transitions before its final
            # preflight. Their owning workflow must finish independently.
            if deadline is not None:return self._coordinated_action(command)
        if isinstance(command,dict) and command.get('name') in {'connection_switch','connect','official_viz_start','glove_connect','glove_open','glove_scan','calibration_start','calibration_begin','calibration_handover','teleoperation_handover','calibrated_teleoperation_continue'}:
            priority=getattr(self,'version_check_priority',None)
            if priority and not priority():raise ValueError('只读版本检查正在结束，请稍候重试 / Finishing the background version check; retry shortly')
        if isinstance(command,dict) and command.get('name')=='official_viz_start':
            preflight=getattr(self,'connection_version_check',None)
            if preflight:preflight(command.get('serial'))
        from firmware_host import enforce_maintenance
        enforce_maintenance(command)
        # A long-lived preview may outlast the official stable catalog. Do the
        # finite version lookup before controller/file locks; the bridge checks
        # this exact worker/session again at the actual follow dispatch.
        if isinstance(command,dict) and command.get('name')=='glove_follow':self.glove.verify_follow_sdk()
        from calibration_handover import workflow_action
        name=command.get('name') if isinstance(command,dict) else None
        switch=getattr(self,'connection_switch',None)
        if switch is not None:
            if name=='parameters_sync_reconnect':
                from studio_component import enforce_session_owner
                enforce_session_owner(dict(name='parameters_sync'))
                return switch.synchronize_parameters(command)
            if name=='hand_feedback_disconnect':return switch.disconnect_hand(command)
            if name=='connection_switch':return switch.start(command)
            if name=='connection_switch_users':
                if set(command)!={'name'}:raise ValueError('Invalid wearer directory request')
                return switch.users()
            if (not switch.internal and switch.catalog.get('busy') and workflow_action(command)):
                raise ValueError('SDK wearer directory cleanup is still in progress')
            if name in {'disconnect','glove_disconnect','glove_stop','hardware_stop','official_viz_stop','session_close','calibration_cancel'}:
                switch.request_cancel()
            if not switch.internal and workflow_action(command):
                from studio_component import enforce_session_owner
                enforce_session_owner(command)
                from connection_switch import unsettled
                if unsettled(self.snapshot()):raise ValueError('设备切换或退出尚未确认 / Device switch or cleanup is unconfirmed')
        continuation=getattr(self,'calibrated_teleoperation',None)
        if name in {'task_owner','task_context_action','pair_prepare','unpair'}:
            raise ValueError('Task owner operations require the private controller service')
        if name=='calibrated_teleoperation_continue':
            if not isinstance(command,dict) or set(command)!={'name','run_id','expected_revision'}:raise ValueError('Invalid continuation request')
            if continuation.snapshot().get('busy'):raise ValueError('Continuation is still in progress')
            with self.lock:self._continuation_profile=self.state['device_profile']['id']
            return dict(calibrated_teleoperation=continuation.execute({k:command[k] for k in ('run_id','expected_revision')}))
        if name=='calibrated_teleoperation_cancel':
            if set(command)!={'name','run_id','attempt_id'}:raise ValueError('Invalid continuation cancellation')
            return dict(calibrated_teleoperation=continuation.cancel({k:command[k] for k in ('run_id','attempt_id')}))
        if continuation is not None:
            if name in {'glove_disconnect','session_close'} and continuation.snapshot().get('busy'):continuation.cancel()
            if not continuation.internal and continuation.snapshot().get('busy') and (workflow_action(command) or name in {
                    'retarget_binding_save','retarget_engine_select','retarget_tuning_save','retarget_save','retarget_apply'}):
                raise ValueError('标定资料正在接续，请先等待或取消 / Calibration continuation is in progress; wait or cancel first')
        handover=self.calibration_handover
        teleoperation=getattr(self,'teleoperation_handover',None)
        if name=='teleoperation_handover':return self.teleoperation_handover.start(command)
        if name=='teleoperation_handover_cancel':
            if set(command)!={'name','viewer_token','attempt_id'}:raise ValueError('Invalid teleoperation cancellation')
            return self.teleoperation_handover.cancel({k:command[k] for k in ('viewer_token','attempt_id')})
        if teleoperation is not None and name in {'glove_disconnect','official_viz_stop','session_close'}:teleoperation.request_cancel()
        if name=='calibration_begin':return handover.begin(command)
        if name=='calibration_handover':return handover.start(command)
        if name in {'calibration_cancel','official_viz_stop','session_close'}:handover.request_cancel()
        if not workflow_action(command):return self._workflow_action(command)
        if _workflow_held:return self._workflow_action(command)
        if not handover.workflow_lock.acquire(blocking=False):
            raise ValueError('设备任务正在切换，请等待本次操作完成 / A device task transition is in progress')
        try:return self._workflow_action(command)
        finally:handover.workflow_lock.release()

    def _workflow_action(self, command):
        if isinstance(command,dict) and command.get('name')=='official_system_check':
            if set(command)!={'name'}:raise ValueError('Host check does not accept device selectors')
            if getattr(self,'desktop_closing',False):raise ValueError('Session is closing')
            from doctor import native_host_check
            return dict(host_check=native_host_check())
        if isinstance(command,dict) and command.get('name') in {'connect','runtime_select','bridge_config_save','bridge_password_save','bridge_password_forget','parameters_sync','doctor_version','doctor_run','doctor_support','device_profile_select','glove_connect'}:
            from managed_runtime import status as runtime_status
            if runtime_status()['busy']:raise ValueError('内置控制环境正在安装，请等待完成 / Wait for controller setup to finish')
        if isinstance(command,dict) and command.get('name') in {'official_cli_check','official_cli_update','official_cli_rollback','official_cli_auto_update','official_viz_scan','device_inventory_scan','official_viz_start','official_viz_stop'}:
            if getattr(self,'desktop_closing',False) and command['name']!='official_viz_stop':raise ValueError('Session is closing')
            name=command['name']
            if name=='official_cli_auto_update':
                if set(command)!={'name','enabled'} or type(command.get('enabled')) is not bool:raise ValueError('Invalid CLI automatic update preference')
                return dict(official_cli=self.official_cli.set_auto_update(command['enabled']))
            if name=='official_cli_check':return dict(official_cli=self.official_cli.start(check_only=True))
            if name=='official_cli_update':return dict(official_cli=self.official_cli.start())
            if name=='official_cli_rollback':
                versions=('expected_current','expected_previous')
                if set(command)!={'name',*versions} or any(
                        not isinstance(command[k],str) or not command[k].strip() or len(command[k])>80 for k in versions):
                    raise ValueError('请重新读取 CLI 版本后再切换 / Reload the CLI versions before switching')
                return dict(official_cli=self.official_cli.rollback(**{k:command[k] for k in versions}))
            if name in {'official_viz_scan','device_inventory_scan'}:
                retry_network=command.get('retry_network',False)
                if type(retry_network) is not bool:raise ValueError('Invalid device network retry')
                if name=='device_inventory_scan' and self.glove.snapshot().get('busy'):
                    check=getattr(self,'sdk_hand_scan_check',None)
                    if not callable(check):raise ValueError('SDK session discovery is unavailable')
                    check();self.glove.action(dict(name='glove_hand_scan'))
                    return dict(glove=self.glove.snapshot())
                if name=='device_inventory_scan':
                    options={'retry_network':True} if retry_network else {}
                    return dict(official_viz=self.official_viz.scan(supplement=True,**options))
                return dict(official_viz=self.official_viz.scan())
            if name=='official_viz_start':return dict(official_viz=self.official_viz.start(command.get('serial'),command.get('theme','light')))
            return dict(official_viz=self.official_viz.stop())
        from cli_coordination import gate,enforce
        # Stop/close must remain available while a component owns the gate.
        if isinstance(command,dict) and command.get('name') in {'session_close','disconnect','hardware_stop','glove_stop','glove_disconnect','calibration_cancel','calibration_terminal_input','program_stop','group_stop','group_abort'}:
            return self._coordinated_action(command)
        with gate():
            from firmware_host import enforce_maintenance
            enforce_maintenance(command)
            enforce(command)
            return self._coordinated_action(command)

    def _coordinated_action(self, command):
        from studio_component import enforce_session_owner
        enforce_session_owner(command)
        if isinstance(command,dict) and command.get('name')=='control_tools_check':
            with self.lock:return self.official_tools.start_check()
        if isinstance(command,dict) and command.get('name')=='session_close':
            deadline=command.get('update_close_deadline')
            def budget():
                if deadline is not None:
                    from desktop_tools import update_remaining
                    update_remaining(deadline)
            # The reader must acquire this lock to deliver a stop ACK. Reserve
            # the transition, then wait outside the lock while starts are gated.
            with self.lock:
                if getattr(self,'desktop_closing',False):return dict(ok=False,error='会话正在结束 / Session is already closing')
                self.desktop_closing=True
            try:
                from desktop_lifecycle import close_block_reason,close_sessions
                budget()
                with self.lock:
                    blocked=close_block_reason(self.snapshot(),self.doctor.snapshot())
                    if blocked:return dict(ok=False,error=blocked)
                budget()
                self.program.stop()
                budget()
                camera=getattr(self,'_vision_session',None)
                if camera:camera.close_current()
                if self.group.active:self.group.stop('工作区正在关闭 / Workspace closing')
                budget()
                self.calibration.cancel()
                budget()
                return close_sessions(self,**(dict(deadline=deadline) if deadline is not None else {}))
            finally:
                with self.lock:self.desktop_closing=False
        if isinstance(command,dict) and command.get('name') in {'connect','runtime_select','bridge_config_save','bridge_password_save','bridge_password_forget','parameters_sync','doctor_version','doctor_run','doctor_support','device_profile_select','glove_connect'}:
            from managed_runtime import status as runtime_status
            if runtime_status()['busy']:
                raise ValueError('内置控制环境正在安装，请等待完成 / Wait for controller setup to finish')
        if isinstance(command,dict) and command.get('name') in {'runtime_install','runtime_select'}:
            from managed_runtime import start_install,select,status
            with self.lock:
                enforce_session_owner(command)
                if getattr(self,'desktop_closing',False):raise ValueError('会话正在结束 / Session is closing')
                if self.state['connection']!='disconnected' or self.state['hardware'].get('active') is not False or self.glove.busy or self.doctor.snapshot()['running'] or self.parameters.sync_status['busy']:
                    raise ValueError('Disconnect devices before setting up the control environment / 请先断开设备再配置控制环境')
                if command['name']=='runtime_select':select();return dict(runtime=status())
                checked=self.official_tools.snapshot()['check']
                if checked['busy']:raise ValueError('请等待官方组件检查完成 / Wait for the component check')
                repair=checked['status'] in {'ready','failed'} and not checked['compatible']
                return dict(runtime=start_install(repair=repair))
        # Serialize starts and configuration changes with diagnostics. RLock
        # also covers existing command branches that take the same lock.
        with self.lock:
            # A Studio reservation may have appeared while this request was
            # waiting for the controller lock. Recheck at the actual handover.
            enforce_session_owner(command)
            return self._action(command)

    def _action(self, command):
        if not isinstance(command,dict):raise ValueError('Invalid request')
        name=command.get('name','')
        if '_glove_route' in command and (name!='glove_scan' or not getattr(getattr(self,'connection_switch',None),'internal',False)):
            raise ValueError('Selected glove route requires the private connection switch')
        if 'display_profile' in command:return self._demonstration_action(command)
        if name in ('glove_follow','glove_open') and {'expected_session','expected_revision'}&set(command):
            self._validate_glove_intent(command)
        from demonstration_scope import require_expected_profile
        if name=='hardware_trial' and {'expected_profile','expected_serial'}&set(command):
            require_expected_profile(command,self.state['device_profile']['id'],self.state.get('device_id'))
        if name in {'program_pause','program_resume','program_stop'} and 'expected_run' in command:
            # _coordinated_action holds the controller lock through validation
            # and dispatch. A late UI command must not affect a replacement run
            # (or stop a newly started group through the branch below).
            expected=command['expected_run']
            if (not isinstance(expected,str) or not re.fullmatch('[a-f0-9]{32}',expected)
                    or expected!=self.program.snapshot().get('run_id')):
                raise ValueError('节目单已切换，请核对当前播放后重试 / Playlist changed; check the current run and retry')
        if name in {'demo_pause','demo_resume','demo_stop'} and 'expected_run' in command:
            # Validate before a global stop could cascade into a different group.
            with self.player.lock:
                expected=command['expected_run']
                if not isinstance(expected,str) or not expected or expected!=self.player.run_id:
                    raise ValueError('预览已切换，请核对当前动作后重试 / Preview changed; check the current routine and retry')
        if name in {'hardware_trial','demo_start'} and threading.current_thread() is self.program.thread:
            # This is the final start boundary under the controller lock. A
            # pause between playlist entries cannot leak one more start.
            self.program.check()
            if name=='hardware_trial':
                self.program.require_target(self.state,self.generation)
            if self.program.snapshot()['paused']:
                from program_runner import ProgramEntryPaused
                raise ProgramEntryPaused('Playlist is paused before the next entry')
        if getattr(self,'desktop_closing',False) and name not in {'disconnect','hardware_stop','glove_stop','glove_disconnect','glove_keepalive','hardware_keepalive','demo_stop','calibration_cancel','group_stop','group_abort','program_stop'}:
            raise ValueError('会话正在结束，请稍候 / Session is closing; please wait')
        if name.startswith('group_'):
            return dict(group=self.group.handle(command))
        if self.group.active and not self.group.internal:
            if name in {'hardware_stop','demo_stop','disconnect','session_close','program_stop'}:
                scoped_program=name=='program_stop' and 'expected_run' in command
                scoped_demo=name=='demo_stop' and 'expected_run' in command
                same_preview=(getattr(self.group,'mode',None)=='preview'
                    and getattr(self.group,'_preview_run',None)==command.get('expected_run'))
                if not scoped_program and (not scoped_demo or same_preview):
                    self.group.stop('手动停止 / Manually stopped')
            elif name not in {'session_keepalive','hardware_keepalive','view_camera','display_selected'}:
                raise ValueError('请先停止编组 / Stop the group before changing this hand')
        if self.calibration.run['running'] and name in {'program_start','connect','hardware_start','hardware_trial','hardware_probe','demo_start','glove_scan','glove_hand_scan','glove_open','glove_prepare','glove_follow','doctor_run','doctor_version','doctor_support'}:
            raise ValueError('Finish hand-model calibration first / 请先结束手部模型标定')
        if name=='session_keepalive':
            if self.program.lease:self.program.keepalive(self.program.lease)
            if self.hardware_lease and self.state['hardware'].get('active'):
                self._action(dict(name='hardware_keepalive',lease=self.hardware_lease))
            if self.glove.lease:
                self._action(dict(name='glove_keepalive',lease=self.glove.lease))
            return dict(kept=True)
        if name=='program_start':return self.program.start(command)
        if name=='program_keepalive':return self.program.keepalive(command.get('lease'))
        if name=='program_stop':
            self.program.stop()
            owner=getattr(self,'_program_hardware_owner',None)
            owns_hardware=owner is not None and owner==(
                self.program.snapshot().get('run_id'),getattr(self,'generation',None),
                self.state.get('device_id'),self.hardware_lease) and (
                owner[1],owner[2])==(self.hardware_lease_generation,self.hardware_lease_device)
            if self.state['hardware'].get('active') is not False and ('expected_run' not in command or owns_hardware):
                self._action(dict(name='hardware_stop'))
            return dict(stopping=True)
        if name=='program_pause':return self.program.pause(True)
        if name=='program_resume':return self.program.pause(False)
        if self.program.snapshot()['active'] and threading.current_thread() is not self.program.thread:
            if name in {'hardware_start','hardware_trial','hardware_probe','demo_start','glove_scan','glove_hand_scan','glove_open','glove_prepare','glove_follow'}:
                raise ValueError('请先停止节目单 / Stop the active playlist first')
            if name in {'hardware_stop','disconnect','glove_stop','glove_disconnect'}:
                self.program.stop()
        if name=='calibration_cancel':
            return dict(calibration=self.calibration.cancel())
        if name=='calibration_terminal_input':
            if self.calibration.native is None:raise ValueError('No official terminal is active')
            return self.calibration.native.input(command)
        if name in {'calibration_profile_create','calibration_profile_switch','calibration_start','calibration_backup_restore'}:
            if self.program.snapshot()['active'] or self.glove.busy or self.state['connection']!='disconnected' or self.state['hardware'].get('active') is not False or self.doctor.snapshot()['running']:
                raise ValueError('End glove, hand and diagnostic sessions before calibration / 标定前请结束手套、灵巧手和诊断会话')
            if name=='calibration_profile_create':
                return dict(calibration=self.calibration.profile('create',command.get('profile')))
            if name=='calibration_profile_switch':
                return dict(calibration=self.calibration.profile('switch',command.get('profile')))
            if name=='calibration_backup_restore':
                fields = {'name','backup_id','expected_sha256'}
                if (set(command) not in (fields, fields | {'copy'}) or type(command.get('copy', False)) is not bool):
                    raise ValueError('Invalid calibration backup restore request')
                return dict(calibration=self.calibration.restore_backup(
                    command['backup_id'], command['expected_sha256'], restore_copy=command.get('copy', False)))
            return dict(calibration=self.calibration.start(command.get('side'),command.get('serial'),command.get('replace',False)))
        if name=='retarget_context':
            return dict(mapping=self.retarget.context(self.state['device_profile']))
        if name in {'solver_probe','solver_install'}:
            if self.glove.busy or self.calibration.run.get('running') or self.state['connection']!='disconnected':
                raise ValueError('Finish device sessions before preparing the solver environment')
            return dict(solver_runtime=self.solver_runtime.start(install=name=='solver_install'))
        if name=='retarget_engine_select':
            binding=self.retarget.context(self.state['device_profile'])['binding']
            if command.get('binding')!=binding:raise ValueError('Pairing changed; reload first')
            engine=command.get('engine')
            if engine not in ('sdk','official_open'):raise ValueError('Unknown solver engine')
            g=self.glove.snapshot()
            if (g.get('feedback') or {}).get('device_id') or self.glove.lease or self.state['connection']!='disconnected':
                raise ValueError('先断开灵巧手反馈再切换求解器 / Disconnect hand feedback before switching solver')
            context=self.tuning.context(binding)
            if command.get('revision')!=context['revision']:raise ValueError('Tuning changed; reload first')
            if self.glove.busy and g.get('connection') not in ('receiving','ready','error'):
                raise ValueError('Wait for glove connection to finish')
            if engine=='official_open':context=self.tuning.save(binding,command.get('values'),context['revision'])
            if g.get('connection')=='receiving':
                self.glove.action(dict(name='glove_solver',solver=dict(engine=engine,values=context['values'])))
            self.tuning.select_engine(binding,engine)
            return dict(tuning=self.tuning.context(binding),submitted=True,runtime_applied=False)
        if name in {'retarget_tuning_context','retarget_tuning_save','retarget_tuning_export'}:
            binding=self.retarget.context(self.state['device_profile'])['binding']
            if name=='retarget_tuning_context':return dict(tuning=self.tuning.context(binding))
            if command.get('binding')!=binding:raise ValueError('Device pairing changed; reload the tuning table / 配对已改变，请重新载入参数表')
            if name=='retarget_tuning_save':return dict(tuning=self.tuning.save(binding,command.get('values'),command.get('revision')))
            return dict(tuning_export=self.tuning.export(binding,command.get('values')))
        if name=='retarget_binding_save':
            glove=self.glove.snapshot()
            if glove['connection']=='receiving':
                from mapping_library import validate_binding
                binding=validate_binding(command.get('binding'))
                current=self.retarget.context(self.state['device_profile'])['binding']
                immutable=('generation','side','glove_serial','sdk_user')
                if (not self.glove.busy or not glove.get('stream',{}).get('fresh')
                        or (glove.get('feedback') or {}).get('device_id') or glove.get('hardware')
                        or self.glove.lease or any(binding[k]!=current[k] for k in immutable)
                        or current['glove_serial']!=glove.get('glove_serial')
                        or current['sdk_user']!=(glove.get('user') or {}).get('user_id')
                        or any(current[k]!=self.state['device_profile'][k] for k in ('generation','side'))):
                    raise ValueError('仅可在本次新鲜纯手套预览中选择目标灵巧手；其他配对字段须断开后修改 / Only target hand selection may change in this fresh glove-only preview')
                if binding['hand_serial']!=current['hand_serial']:
                    # Choosing a target must not silently load that target's
                    # other saved gain/solver settings into an existing stream.
                    from retarget_settings import validate as validate_output
                    target=self.retarget.library.snapshot(binding)
                    tuning=self.tuning.context(binding)
                    stream=glove.get('stream') or {};solver=stream.get('solver') or {}
                    try:equal=validate_output(stream.get('retarget'))==target['settings']
                    except ValueError:equal=False
                    equal=equal and solver.get('applied') is True and solver.get('engine')==tuning['engine']
                    if tuning['engine']=='official_open':equal=equal and solver.get('values_sha256')==tuning['values_sha256']
                    if not equal:
                        from retarget_workspace import MappingSwitchRequired
                        raise MappingSwitchRequired('此目标使用另一套映射，请使用连接灵巧手进行切换 / This target uses different mapping settings; use Connect hand to switch')
            elif glove['connection'] not in ('disconnected','ready','error'):
                raise ValueError('先断开手套预览再改变配对 / Disconnect preview before changing pairing')
            return dict(mapping=self.retarget.select(command.get('binding'),self.state['device_profile']))
        if name in {'retarget_save','retarget_preset_save','retarget_preset_delete','retarget_apply'}:
            from retarget_settings import validate
            context=self.retarget.context(self.state['device_profile'])
            if name=='retarget_preset_save':self.retarget.library.save_preset(command.get('preset'),validate(command.get('values')))
            elif name=='retarget_preset_delete':
                try:self.retarget.library.delete_preset(command.get('preset'))
                except KeyError:raise ValueError('Preset no longer exists / 预设已不存在，请刷新') from None
            elif name=='retarget_apply':
                g=self.glove.snapshot()
                if g.get('connection')!='receiving' or (g.get('feedback') or {}).get('device_id') or self.glove.lease:
                    raise ValueError('只在未连接灵巧手的手套预览中应用；已有反馈时请重新连接 / Apply in glove-only preview or reconnect')
                self.glove.action(dict(name='glove_retarget',retarget=context['settings']))
            else:
                self.retarget.library.save(context['binding'],validate(command.get('values')),command.get('revision'))
            return dict(mapping=self.retarget.context(self.state['device_profile']))
        if name=='glove_open':
            from glove_protocol import validate
            opening=command
            if {'expected_session','expected_revision'}&set(command):
                from glove_bridge import session_intent
                _,_,opening=session_intent(command)
            validate(opening)
            context=self.retarget.open_glove(opening,self.state['device_profile'],self.glove.snapshot().get('user') or {})
            tuning=self.tuning.context(context['binding'])
            if tuning['engine']!='sdk':self.tuning.select_engine(context['binding'],'sdk')
            command=dict(command,retarget=context['settings'],solver=dict(engine='sdk',values=tuning['values']))
        if name=='glove_prepare':
            serial=self.retarget.context(self.state['device_profile'])['binding']['hand_serial']
            if serial and command.get('serial') and command['serial']!=serial:raise ValueError('Hand differs from saved pairing / 灵巧手与保存配对不符')
            command=dict(command,serial=serial or command.get('serial',''))
        if name=='glove_follow':
            # Preparation verified a typed SDK device. Recheck the published
            # identity against the *current* binding before forwarding start;
            # dropdowns, old discovery and a fresh target alone are not proof.
            profile=self.state['device_profile'];binding=self.retarget.context(profile)['binding']
            glove=self.glove.snapshot();feedback=glove.get('feedback') or {}
            identity=feedback.get('identified_device') or {};user=glove.get('user') or {}
            hand=binding['hand_serial']
            if (not self.glove.busy or self.glove.stopping or glove.get('connection')!='receiving'
                    or not hand or feedback.get('device_id')!=hand or identity.get('serial')!=hand
                    or identity.get('source')!='sdk_identity' or identity.get('profile')!=profile['id']
                    or profile['id']!=profile['generation']+'_'+profile['side']
                    or glove.get('profile')!=profile['id']
                    or any(binding[k]!=profile[k] for k in ('generation','side'))
                    or not binding['glove_serial'] or glove.get('glove_serial')!=binding['glove_serial']
                    or not isinstance(user.get('user_id'),str) or user['user_id']!=binding['sdk_user']):
                raise ValueError('遥操作实际设备或档案与当前配对不符，请重新核对连接 / Actual teleoperation device or SDK profile differs from the current pairing; review the connection')
        if name=='hardware_stop' and self.glove.busy:
            return self.glove.action(dict(name='glove_stop'))
        if isinstance(name,str) and name.startswith('glove_'):
            if name not in {'glove_stop','glove_disconnect','glove_keepalive'} and (self.state['connection']!='disconnected' or self.state['hardware'].get('active') is not False or self.doctor.snapshot()['running'] or self.parameters.sync_status['busy']):
                raise ValueError('先结束其他设备会话或诊断 / Finish the other device session or diagnostics first')
            switch=getattr(self,'connection_switch',None)
            config=switch._config() if switch is not None and name in ('glove_scan','glove_connect') else None
            if name in ('glove_scan','glove_connect'):Controller._retire_sdk_session_config(self)
            if '_glove_route' in command:
                command=dict(command);route=command.pop('_glove_route')
                result=self.glove.action(command,selected_route=route)
            else:result=self.glove.action(command)
            if config is not None:self.sdk_session_configs[self.glove.session]=config
            if name in {'glove_scan','glove_open','glove_follow','glove_prepare'}:
                self.player.command(dict(name='demo_stop'));self.state['view_source']='glove'
            return result
        if self.glove.busy and name in {'connect','device_profile_select','bridge_config_save','parameters_sync','doctor_version','doctor_run','doctor_support','demo_start','hardware_start','hardware_probe','hardware_trial'}:
            raise ValueError('先断开手套遥操作会话 / Disconnect the glove session first')
        if command.get('name') in {'doctor_version','doctor_run','doctor_support'}:
            with self.lock:
                if self.state['connection']!='disconnected' or self.state['hardware'].get('active') is not False or self.parameters.sync_status['busy']:
                    raise ValueError('先断开设备连接，再运行独立诊断 / Disconnect the SDK session before diagnostics')
                if name=='doctor_support':return self.doctor.start_support(command.get('days',1),command.get('description',''))
                return self.doctor.start('version' if command['name']=='doctor_version' else 'diagnose',command.get('serial',''),command.get('address',''))
        if self.doctor.snapshot()['running'] and command.get('name') in {'connect','bridge_config_save','parameters_sync','device_profile_select'}:
            raise ValueError('官方诊断正在运行，请稍候 / Official diagnostic in progress')
        if isinstance(command,dict) and command.get('name') == 'device_profile_select':
            with self.lock:
                if self.state['connection']!='disconnected' or self.state['hardware'].get('active') is not False:
                    raise ValueError('Disconnect before changing hand generation/side')
                from device_profiles import save_profile
                self.player.command(dict(name='demo_stop'))
                self.state['device_profile']=save_profile(command.get('profile'))
                self.state['mapping']=[];self.state['mapping_device_id']=None
                return dict(device_profile=self.state['device_profile'])
        if isinstance(command,dict) and command.get('name') in {'bridge_config_save','bridge_password_save','bridge_password_forget'}:
            if self.state['connection'] != 'disconnected' or self.state['hardware'].get('active') is not False:
                raise ValueError('Disconnect before editing controller settings / 先断开再修改控制端')
            if self.glove.busy or self.doctor.snapshot()['running'] or self.parameters.sync_status['busy']:
                raise ValueError('Wait for the controller session to finish / 请先结束控制端会话')
            from bridge_config import save_config,load_config
            if command['name']=='bridge_config_save':save_config(command.get('values'))
            else:
                from controller_credentials import save,forget
                if command['name']=='bridge_password_save':save(load_config(),command.get('password'))
                else:forget(load_config())
            return dict(saved=True)
        if isinstance(command,dict) and command.get('name') in {'desktop_viewer','desktop_open'}:
            from desktop import open_app
            return dict(native_opened=open_app(viewer=command['name']=='desktop_viewer'))
        if isinstance(command,dict) and command.get('name') in {'parameters_save','parameters_sync'}:
            with self.lock:
                if command['name']=='parameters_save':
                    result=self.parameters.save(command.get('values'),command.get('revision'))
                    self.log('参数已保存到本机；未改变当前动作或启动电机')
                    return dict(parameters=result)
                if (self.state['connection']!='disconnected' or self.state['hardware'].get('active') is not False
                    or self.hardware_lease or self.state['recording']['active']):
                    raise ValueError('先停止动作并断开左手，再同步参数；保存本机参数不受此影响')
                source=self.parameters.begin_sync(command.get('revision'))
                try:
                    self.parameter_worker=threading.Thread(target=self.synchronize_parameters,args=(source,),daemon=True)
                    self.parameter_worker.start()
                except Exception as error:
                    self.parameter_worker=None
                    self.parameters.finish_sync(source,str(error))
                    raise
                return dict(parameters=self.parameters.snapshot())
        if isinstance(command,dict) and command.get('name') in HARDWARE_COMMANDS:
            with self.lock:
                if command['name']=='hardware_stop':
                    if self.stdin:self.send(command)
                    elif self.state['hardware'].get('active') is None:
                        raise ValueError('反馈连接已断，无法确认电机停用状态')
                    return
                if self.state['connection']!='connected' or self.snapshot()['stale']:
                    raise ValueError('先连接左手并等待实时反馈')
                name=command['name']
                if name in {'hardware_start','hardware_probe','hardware_trial'}:
                    from device_termination import require_confirmed_stops
                    require_confirmed_stops(self.termination)
                    hardware=self.state['hardware']
                    if ('expected_generation' in command and (type(command['expected_generation']) is not int or
                            command['expected_generation']!=self.generation)):
                        raise ValueError('灵巧手连接已改变，请重新确认 / Hand session changed')
                    if ('expected_control_mode' in command and
                            command['expected_control_mode']!=hardware.get('control_mode')):
                        raise ValueError('灵巧手控制模式已改变，请重新确认 / Hand control mode changed')
                    if name!='hardware_trial' and {'expected_profile','expected_serial'}&set(command):
                        require_expected_profile(dict(command,name='hardware_trial'),
                            self.state['device_profile']['id'],self.state.get('device_id'))
                    if hardware.get('active') is not False:raise ValueError('实机动作进行中或停用状态待确认')
                    if self.hardware_lease:raise ValueError('已有实机启动请求，请等待或先停止')
                    if self.state['recording']['active']:raise ValueError('先停止采集')
                    if name in {'hardware_probe','hardware_trial'} and hardware.get('trial_controls_version')!=3:
                        raise ValueError('请断开后重新连接，加载官方参数版本的动作程序')
                    if isinstance(command,VisionStart):
                        from vision_owner import prepare
                        outgoing=prepare(self,command)
                    elif name=='hardware_start':
                        if command.get('action')=='vision_follow':raise ValueError('Private camera owner required')
                        if not hardware['ready']:raise ValueError(hardware['reason'])
                        if command.get('action') not in hardware['actions']:raise ValueError('该动作尚未实机核验')
                        outgoing={k:command.get(k) for k in ('name','action','speed','cycles')}
                    elif name=='hardware_probe':
                        if not hardware.get('probe_ready'):raise ValueError(hardware.get('probe_reason','等待完整反馈与诊断'))
                        if (type(command.get('index')) is not int or not 0<=command['index']<20 or
                            type(command.get('direction')) is not int or command['direction'] not in {-1,1} or
                            command.get('workspace_clear') is not True):raise ValueError('请选择关节和方向，确认周围已清空')
                        outgoing={k:command.get(k) for k in ('name','index','direction','workspace_clear')}
                    else:
                        if not hardware.get('trial_ready'):raise ValueError(hardware.get('probe_reason','等待完整反馈与诊断'))
                        if self.state['device_profile']['generation']=='hand1' and command.get('action') not in {'open','fist'}:
                            raise ValueError('一代实机当前支持官方张开/握拳适配，其余动作仅预览')
                        fast=type(command.get('speed',1.)) in {int,float} and command.get('speed',1.)>1
                        if fast and self.state['device_profile']['generation']=='hand1':
                            raise ValueError('一代实机暂不支持超过1倍；可用画面预览 / Hand 1 supports up to 1x on hardware')
                        action_id=command.get('action','')
                        revised=action_id in DANCES or action_id in {'count_digits','clock','text_sequence','splay'} or str(action_id).startswith('digit_')
                        required=5 if action_id==NEW_OPPOSITION else 4 if revised else 3 if fast else 2 if action_id in PROGRAM_IDS else 1
                        version=hardware.get('gesture_library_version',0)
                        if (fast or action_id in CUSTOM_IDS or action_id==NEW_OPPOSITION) and (type(version) is not int or version<required):
                            raise ValueError('控制端需升级到对应动作库版本，再重新连接 / Update the controller gesture library, then reconnect')
                        if action_id==NEW_OPPOSITION:
                            # Bind the UI's confirmation to the original hand and session.
                            # Never infer missing intent from a replacement connection.
                            from capture import canonical_motion_mode
                            identity=self.state.get('identified_device')
                            required_target={'expected_profile','expected_serial','expected_generation','expected_control_mode'}
                            if (not required_target.issubset(command)
                                    or not isinstance(identity,dict) or identity.get('source')!='sdk_identity'
                                    or identity.get('serial')!=command['expected_serial']
                                    or identity.get('profile')!=command['expected_profile']
                                    or canonical_motion_mode(command['expected_control_mode']) not in ('Mit','MitV2')):
                                raise ValueError('请重新核对灵巧手、连接与控制模式 / Confirm the hand, session and control mode again')
                        from bimanual_program import INTERNAL_IDS
                        grouped=self.group.active and self.group.internal and self.group.mode=='hardware'
                        if (command.get('action') not in ({x['id'] for x in CATALOG} | (INTERNAL_IDS if grouped else set())) or
                            type(command.get('amplitude')) not in {int,float} or command['amplitude'] not in {.25,.5,.75,1.} or
                            type(command.get('speed',1.)) not in {int,float} or command.get('speed',1.) not in PLAYBACK_SPEEDS or
                            type(command.get('cycles')) is not int or command['cycles'] not in {1,3} or
                            command.get('workspace_clear') is not True):raise ValueError('选择试运行幅度和1/3轮，并确认周围清空')
                        outgoing={k:command.get(k) for k in ('name','action','amplitude','cycles','workspace_clear')}
                        outgoing['speed']=command.get('speed',1.)
                        if grouped:outgoing['group_sync']=dict(token=self.group.token)
                        if command.get('action')=='text_sequence':
                            from phrase_text import normalize_phrase
                            outgoing['text']=normalize_phrase(command.get('text'))
                        if command.get('action')=='clock':outgoing['clock_at']=datetime.now().astimezone().isoformat()
                    if name=='hardware_trial' and {'expected_profile','expected_serial'}&set(command):
                        require_expected_profile(command,self.state['device_profile']['id'],self.state.get('device_id'))
                    # Bind the queued start to the controller's own observation.
                    # No browser-provided unit, gain or limit has authority.
                    if 'control_mode' in hardware:
                        outgoing['expected_control_mode']=hardware['control_mode']
                    lease=secrets.token_hex(16)
                    pending=dict(hardware,active=None,stop_confirmed=False,start_pending=True)
                    # Nothing has reached the transport yet. If persistence
                    # fails, restore only this locked journal transaction and
                    # retain its dirty/error evidence for a later save retry.
                    with self.termination.lock:
                        require_confirmed_stops(self.termination)
                        prior_rows=copy.deepcopy(self.termination.rows)
                        prior_confirmed=dict(self.termination.confirmed)
                        try:self.termination.observe('hand',self.state.get('device_id'),pending,
                            self.session_epochs.get(self.generation,0))
                        except Exception:
                            self.termination.rows=prior_rows
                            self.termination.confirmed=prior_confirmed
                            self.termination.dirty=True
                            self.log('停用记录未保存，启动请求未发送 / Stop journal could not be saved; start was not sent')
                            raise
                        if isinstance(command,VisionStart):
                            # Durable storage can block. A queued stop or old
                            # capture invalidates consent before lease creation.
                            from vision_owner import dispatchable
                            if not dispatchable(self,command):
                                self.termination.rows=prior_rows
                                self.termination.confirmed=prior_confirmed
                                self.termination.dirty=True
                                self.termination.save()
                                raise ValueError('跟随已取消或画面过期，未发送 / Stale camera start cancelled')
                    self.hardware_lease=lease
                    self.hardware_lease_generation=self.generation
                    self.hardware_lease_device=self.state.get('device_id')
                    self.hardware_seen_active=False
                    if isinstance(command,VisionStart):
                        self._vision_owner=(command.ticket,command.target,lease)
                        self._vision_beat=time.monotonic()
                        self._vision_seq=command['vision']['seq']
                        self._vision_captured=command['vision']['captured']
                    if name=='hardware_trial' and threading.current_thread() is self.program.thread:
                        # Bind only this playlist thread's actual allocated start,
                        # including a later failed write/flush, never a UI lease.
                        self._program_hardware_owner=(self.program.snapshot().get('run_id'),
                            self.generation,self.state.get('device_id'),lease)
                    outgoing['lease']=self.hardware_lease
                    self.player.command(dict(name='demo_stop'))
                    self.state['view_source']='feedback'
                    # A write/flush may fail after delivering the request. Keep
                    # this exact session uncertain until its worker acknowledges.
                    hardware.update(pending)
                    self.state.update(motion_enabled=None,read_only=False)
                    try:self.send(outgoing)
                    except Exception:
                        self.log('启动请求发送结果未确认，请停止并等待同一设备确认 / Start delivery is unconfirmed; stop and wait for the same device')
                        raise
                    self.hardware_requested_at=time.monotonic()
                    self.log('请求低力度整套试运行，候选姿态尚未实机验收' if name=='hardware_trial' else '请求实机单关节3°试动' if name=='hardware_probe' else '请求实机展示；画面将使用实际关节反馈')
                    return dict(lease=self.hardware_lease)
                if name!='hardware_stop' and command.get('lease')!=self.hardware_lease:
                    raise ValueError('实机控制会话已过期')
                self.send(command)
                return
        if isinstance(command, dict) and command.get('name') == 'view_camera':
            camera = validate_camera(command.get('camera'))
            with self.lock:
                self.state['camera'] = camera
                self.state['camera_revision'] += 1
                return dict(camera=copy.deepcopy(camera),camera_revision=self.state['camera_revision'])
        if isinstance(command, dict) and command.get('name') == 'view_source':
            if self.glove.busy:raise ValueError('手套会话期间显示映射或实际反馈 / Glove session owns the view source')
            source = command.get('source')
            if source not in {'feedback','preview'}:
                raise ValueError('请选择实机反馈或动作预览')
            with self.lock:
                if source=='preview' and (self.hardware_lease or self.state['hardware'].get('active') is not False):
                    raise ValueError('实机展示期间画面保持跟随实际反馈')
                self.state['view_source'] = source
                if source=='feedback':self.player.command(dict(name='demo_stop'))
            return
        if isinstance(command,dict) and command.get('name')=='teleoperation_view_mode':
            if set(command)-{'name','mode'} or command.get('mode') not in ('automatic','target','constrained','feedback'):
                raise ValueError('Unknown teleoperation display source')
            self.state['teleoperation_view_mode']=command['mode'];self.state['view_source']='glove'
            return dict(teleoperation_view_mode=command['mode'])
        if isinstance(command, dict) and str(command.get('name','')).startswith('demo_'):
            if command['name']=='demo_start' and (self.hardware_lease or self.state['hardware'].get('active') is not False):
                raise ValueError('先停止实机展示，再播放仿真预览')
            if command['name']=='demo_start' and command.get('action')==NEW_OPPOSITION:
                check_preview_recording(self.state['device_profile']['id'],NEW_OPPOSITION)
            self.player.command(command)
            with self.lock:
                if command['name']=='demo_start':self.state['view_source']='preview'
                elif command['name']=='demo_stop':self.state['view_source']='feedback'
            return
        if isinstance(command, dict) and command.get('name') == 'display_selected':
            index = command.get('index')
            if type(index) is not int or not 0<=index<20:
                raise ValueError('无效的显示关节')
            with self.lock:
                self.state['display_selected'] = index
            return
        if isinstance(command, dict) and command.get('name') == 'display_mapping':
            with self.lock:
                if self.state['connection'] != 'connected' or not self.state['device_id']:
                    raise ValueError('连接左手后再核对显示映射')
                context=command.get('expected_context')
                expected=dict(service_token=self.csrf,session_generation=self.generation,
                    device_id=self.state['device_id'],profile=self.state['device_profile']['id'])
                if (type(context) is not dict or set(context)!=set(expected)
                        or type(context.get('session_generation')) is not int
                        or not 1<=context['session_generation']<=2**53-1
                        or any(type(context.get(key)) is not str or not context[key]
                               for key in ('service_token','device_id','profile'))
                        or context!=expected):
                    raise ValueError('Display device changed; review the mapping before saving')
                entries = validate_mapping(command.get('entries'))
                observed = {r['nid'] for r in self.state['joint_rates']}
                if any(e['nid'] not in observed for e in entries):
                    raise ValueError('只能映射已收到反馈的设备关节')
                config = dict(device_id=self.state['device_id'], entries=entries,
                              source='user_verified_display_only', no_hardware_commands=True)
                self.reports.parent.mkdir(parents=True, exist_ok=True)
                (self.reports.parent/'display_mapping.json').write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')
                self.state['mapping'], self.state['mapping_device_id'] = entries, config['device_id']
                self.log(f'保存{len(entries)}个显示关节对应；没有向灵巧手发送命令')
            return
        validate_command(command)
        with self.lock:
            name = command['name']
            if name == 'connect':
                command = dict(command)
                command.setdefault('auto_detect', True)
                if self.parameters.sync_status['busy']:raise ValueError('参数同步中，请完成后连接')
                if self.state['connection'] in {'connected', 'connecting'}:
                    raise ValueError('已有连接正在进行')
                if self.hardware_lease:
                    raise ValueError('启动或停用结果尚未确认，请先核对原设备 / Confirm the original hardware start or stop before reconnecting')
                self.clear_live()
                self._retire_feedback_sessions()
                retained_hardware=copy.deepcopy(self.state['hardware']);retained_hardware_generation=self.hardware_generation
                self.generation += 1
                generation = self.generation
                self.session_epochs[generation]=self.termination.new_session();self.hardware_generation=generation
                self.state['connection'] = 'connecting'
                self.state['message'] = '正在重新发现设备并核对型号、左右手'
                self.state['device_id'] = None
                self.state['devices'] = []
                self.state['hardware'] = dict(ready=False, active=False, actions=[], probe_ready=False, reason='正在识别新设备')
                self.hardware_lease = None
                self.log('用户请求连接所选设备，仅接收反馈')
                try:
                    thread=threading.Thread(target=self.read_session,args=(command,generation),daemon=True)
                    self.feedback_sessions[generation]=dict(serial=command.get('serial'),thread=thread,
                        worker_closed=False,transport_closed=False,reader_finished=False)
                    from contextlib import nullcontext
                    guard=getattr(self,'_feedback_open_guard',None)
                    with guard() if callable(guard) else nullcontext():thread.start()
                except Exception as error:
                    # No transport was opened. Retire only this new attempt,
                    # retaining older records and any uncertain hardware stop.
                    self.feedback_sessions.pop(generation,None);self.session_epochs.pop(generation,None)
                    self.hardware_generation=retained_hardware_generation
                    self.state.update(connection='disconnected',hardware=retained_hardware,
                        message='反馈任务未启动，请重试 / Feedback task did not start; retry: '+str(error)[:300])
                    raise
            elif name == 'disconnect':
                if self.hardware_lease or self.state['hardware'].get('active') is not False:
                    raise ValueError('先停止动作并等待停用确认；旧控制端若一直等待启动确认，请升级 / Stop and wait for confirmation; update an older controller if startup remains pending')
                self.generation += 1
                # Ask the worker to flush recordings; its reader may still save
                # final reports, but stale states cannot revive the connection.
                client, stream = self.client, self.stdin
                if stream:
                    try:
                        stream.write('{"name":"disconnect"}\n'); stream.flush()
                    except Exception:
                        pass
                self.client = self.stdin = None
                self.state['connection'] = 'disconnected'
                self.state['message'] = '已请求断开；不会自动重连'
                self.state['recording']['active'] = False
                self.clear_live()
                self.log('用户断开反馈连接')
                if client:
                    threading.Timer(3., lambda: recording_store.close_reader(client)).start()
            elif name == 'record':
                if self.snapshot()['stale'] or self.state['connection'] != 'connected':
                    raise ValueError('请先连接左手并等待新鲜反馈')
                if self.state['recording']['active']:
                    raise ValueError('已有采集正在进行')
                self.send(command)
                self.state['recording'] = dict(active=True, frames=0, elapsed_s=0,
                                              seconds=command['seconds'], label=command['label'])
                self.log('已请求采集；标签来自你的选择，不是模型判断')
            else:
                if self.stdin:
                    self.send(command)
                self.log('已请求停止采集并保存记录；此操作不是硬件急停')

    def _report_memory_flag(self,identifier,available):
        for key in ('sessions','motion_history'):
            for row in self.state.get(key,[]):
                if isinstance(row,dict) and row.get('id')==identifier and isinstance(row.get('workbench_storage'),dict):
                    row['workbench_storage']['memory_available']=available

    def _retain_unsaved_report(self,identifier,content):
        previous=self._unsaved_reports.pop(identifier,None)
        if previous is not None:self._unsaved_report_bytes-=len(previous)
        self._report_memory_flag(identifier,False)
        if len(content)>min(REPORT_MEMORY_FILE_BYTES,REPORT_MEMORY_BYTES):return False
        self._unsaved_reports[identifier]=content;self._unsaved_report_bytes+=len(content)
        while len(self._unsaved_reports)>REPORT_MEMORY_ITEMS or self._unsaved_report_bytes>REPORT_MEMORY_BYTES:
            old,removed=self._unsaved_reports.popitem(last=False);self._unsaved_report_bytes-=len(removed)
            self._report_memory_flag(old,False)
        return identifier in self._unsaved_reports

    def unsaved_report(self,identifier):
        """Read only the exact current unsaved report; never repair disk on GET."""
        with self.lock:return getattr(self,'_unsaved_reports',{}).get(identifier)

    def _save_report(self,report,*,motion=False):
        if not hasattr(self,'_unsaved_reports'):
            self._unsaved_reports=collections.OrderedDict();self._unsaved_report_bytes=0
        content=json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False).encode('utf-8')
        folder=self.reports.parent/'motion_reports' if motion else self.reports
        path=folder/(report['id']+'.json');pending=folder/(report['id']+'.'+secrets.token_hex(8)+'.pending')
        try:
            folder.mkdir(parents=True,exist_ok=True)
            with pending.open('xb') as stream:stream.write(content);stream.flush();os.fsync(stream.fileno())
            os.replace(pending,path)
        except OSError as error:
            available=self._retain_unsaved_report(report['id'],content)
            detail=local_file_error(error)
            self.log(('报告未保存到磁盘；本次原件暂存内存，可立即导出（仅保留最近报告） / Report was not saved to disk; its original is temporarily in memory for immediate export: ' if available else
                '报告未保存到磁盘，且超过内存保留上限；本次完整原件无法导出 / Report was not saved to disk and exceeds the memory retention limit; its complete original cannot be exported: ')+detail)
            return dict(saved=False,save_error=detail,memory_available=available)
        else:
            old=self._unsaved_reports.pop(report['id'],None)
            if old is not None:self._unsaved_report_bytes-=len(old)
            self._report_memory_flag(report['id'],False)
            return None
        finally:
            try:pending.unlink(missing_ok=True)
            except OSError:pass

    def _hardware_event(self,event,generation):
        hardware=copy.deepcopy(event['hardware'])
        acknowledgment=hardware.pop('handled_lease',None)
        lease=self.hardware_lease
        if not lease or generation!=self.hardware_lease_generation:return hardware
        serial=event.get('device_id') or self.session_devices.get(generation)
        exact=self.hardware_lease_device is not None and serial==self.hardware_lease_device
        confirmed=(hardware.get('active') is False and hardware.get('stop_confirmed') is True)
        handled=acknowledgment==lease
        if exact and confirmed and (handled or self.hardware_seen_active or event.get('type')=='closed'):
            self.hardware_lease=None
        elif exact and hardware.get('active') is True:
            self.hardware_seen_active=True
        elif not self.hardware_seen_active or not exact:
            # A pre-request idle frame is not a start rejection or a stop ACK.
            # Project uncertainty before the journal sees this event as well.
            hardware.update(active=None,stop_confirmed=False)
        hardware['start_pending']=bool(self.hardware_lease and not self.hardware_seen_active)
        return hardware

    def event(self, event, generation, *, recording_client=None):
        with self.lock:
            kind = event.get('type')
            feedback_record=getattr(self,'feedback_sessions',{}).get(generation)
            if feedback_record and feedback_record.get('retry_profile'):
                # Check before processing a lease acknowledgement, changing a
                # journal or saving a profile. A foreign reader cannot confirm
                # either its claimed serial or this reader's cleanup.
                expected=feedback_record['retry_profile']
                serial=feedback_record['serial']
                if (feedback_record.get('identity_mismatch')
                        or event.get('device_id',serial)!=serial
                        or kind=='identity' and (event.get('profile')!=expected or event.get('device_id')!=serial)
                        or kind=='state' and (event.get('device_id')!=serial
                            or feedback_record.get('identity')!=dict(serial=serial,profile=expected))):
                    feedback_record['identity_mismatch']=True
                    if generation==self.generation:
                        self.state.update(connection='error',message='重连设备身份不符 / Reconnected hand identity differs')
                        self.clear_live()
                    return
                if kind=='state' and event.get('connection')=='connected':
                    metrics=event.get('metrics') or {}
                    age=metrics.get('age_ms')
                    if (type(age) not in (int,float) or not 0<=age<math.inf
                            or not _usable_retry_frame(event.get('latest'))):
                        event=dict(event,metrics=dict(metrics,age_ms=None),latest=None)
            if 'hardware' in event:event=dict(event,hardware=self._hardware_event(event,generation))
            if kind=='motion_report':
                report=event['report']
                if not re.fullmatch('[a-f0-9]{32}',report.get('id','')):raise ValueError('Invalid motion report id')
                storage=self._save_report(report,motion=True)
                summary=summarize_motion(report)
                if storage:summary=dict(summary,workbench_storage=storage)
                self.state['motion_history'].insert(0,summary)
                self.state['motion_history']=self.state['motion_history'][:20]
                returned=summary['return_error_deg']
                result=(f'实际回位误差{returned:.2f}°' if returned is not None else
                    f"未完成回位验收，中止时偏离起点{summary['displacement_at_stop_deg']:.2f}°")
                self.log(f"试动结束：实际最大变化{report['peak_actual_delta_deg']:.2f}°，{result}；{report['reason']}")
            if kind == 'report':
                report = event['report']
                if not re.fullmatch('[a-f0-9]{32}', report.get('id', '')):
                    raise ValueError('Invalid report id')
                mcap = report.get('mcap')
                if (any(item.get('id') == report['id'] and isinstance(item.get('mcap'),dict)
                        for item in self.state['sessions']) or (self.reports / (report['id']+'.mcap')).exists()):
                    return
                if isinstance(mcap,dict):
                    serial = self.session_devices.get(generation)
                    if (feedback_record and (feedback_record.get('serial') not in (None,serial)
                            or feedback_record.get('client',recording_client) is not recording_client)
                            or mcap.get('status') == 'complete' and
                            (not serial or serial != report.get('device_id') or serial != mcap.get('device_id'))):
                        self.log('采集来源与原会话不符，已拒收 / Recording source did not match this session')
                        return
                    if (any(item.get('id') == report['id'] for item in self.state['sessions'])
                            or (self.reports / (report['id'] + '.json')).exists()):
                        return
                    original = dict(mcap)
                    for field in ('available','copying','copy_error'):
                        original.pop(field,None)
                    report = dict(report,mcap=original)
                storage=self._save_report(report)
                if isinstance(mcap,dict):
                    recording_store.receive(self, report, recording_client, serial)
                self.state['sessions'].insert(0, dict(report,workbench_storage=storage) if storage else report)
                self.state['sessions'] = self.state['sessions'][:20]
                if not storage:self.log(f"采集已保存：{report['frames']}帧，结束原因 {report['reason']}")
            # Reports can arrive after a reader's UI lifetime. Retired readers
            # cannot recreate device/epoch state or a new journal uncertainty.
            if (generation<=getattr(self,'_retired_feedback_through',-1)
                    and generation not in self.feedback_sessions and generation not in self.session_epochs):return
            # Late close acknowledgements still belong to the old serial. They
            # may confirm that stop, but must never revive the new connection.
            if event.get('device_id'):self.session_devices[generation]=event['device_id']
            if kind=='identity' and feedback_record is not None:
                if feedback_record.get('serial') is None:feedback_record['serial']=event.get('device_id')
                feedback_record['identity']=dict(serial=event.get('device_id'),profile=event.get('profile'))
            if kind=='closed' and 'hardware' in event and feedback_record is not None:
                feedback_record['worker_closed']=True
                feedback_record['hardware']=copy.deepcopy(event['hardware'])
                feedback_record['feedback_cleanup']=copy.deepcopy(event.get('feedback_cleanup'))
            if 'hardware' in event:
                self.termination.observe('hand',event.get('device_id') or self.session_devices.get(generation),event['hardware'],self.session_epochs.get(generation,0))
                if event['hardware'].get('active') is False and event['hardware'].get('stop_confirmed') is True:
                    self.glove.confirm_termination(event.get('device_id') or self.session_devices.get(generation),self.session_epochs.get(generation,0))
                if kind=='closed' and self.hardware_generation==generation and self.state['connection']=='disconnected' and self.state.get('device_id')==self.session_devices.get(generation):
                    self.state['hardware']=event['hardware']
                    self.state['motion_enabled']=event['hardware'].get('active')
                    self.state['read_only']=self.state['motion_enabled'] is False
            if generation != self.generation:
                return
            if kind == 'identity':
                from device_profiles import save_profile
                self.state['device_profile'] = save_profile(event['profile'])
                self.state['device_id'] = event['device_id']
                self.state['identified_device'] = dict(serial=event['device_id'],profile=event['profile'],source='sdk_identity')
                self.state['mapping'] = []
                self.state['mapping_device_id'] = None
                self.state['display_selected'] = None
                self.player.command(dict(name='demo_stop'))
                self.log('自动识别：'+self.state['device_profile']['zh']+' · '+event['device_id'])
            elif kind == 'selection':
                self.state['devices'] = event['devices']
                self.state['devices_at'] = time.time()
                self.state['connection'] = 'error'
                self.state['message'] = event['message']
                self.clear_live()
            elif kind == 'state':
                self.last_update = time.monotonic()
                self.state['device_version']=copy.deepcopy(event.get('device_version'))
                for key in ('connection', 'message', 'latest', 'metrics', 'recording', 'device_id', 'joint_rates'):
                    self.state[key] = event[key]
                if 'hardware' in event:
                    self.state['hardware']=event['hardware'];self.hardware_generation=generation
                if self.state['hardware'].get('active'):self.hardware_seen_active=True
                self.state['motion_enabled']=self.state['hardware']['active']
                self.state['read_only']=self.state['motion_enabled'] is False
            elif kind == 'error':
                self.state['connection'] = 'error'
                message = str(event.get('message', '连接失败'))[:300]
                self.state['message'] = ('未发现左手，请检查电源与网线后重新连接'
                                         if message == 'Device not found' else message)
                self.state['recording']['active'] = False
                self.clear_live()
                self.log(self.state['message'])
            elif kind == 'notice':
                self.log(str(event.get('message', ''))[:300])
            elif kind == 'closed' and 'hardware' in event:
                self.state['hardware']=event['hardware']
                self.state['motion_enabled']=event['hardware'].get('active')
                self.state['read_only']=self.state['motion_enabled'] is False

    def read_session(self, command, generation):
        client = None
        try:
            client = self.factory()
            with self.lock:
                record=self.feedback_sessions.get(generation)
                if record is not None:record['client']=client
            stdin, stdout, stderr = client.exec_command(client.agent_command, timeout=25)
            # Drain SDK diagnostics locally without placing them in the web UI.
            def drain_diagnostics():
                while not stdout.channel.closed:
                    try:
                        if not stderr.read(4096):break
                    except socket.timeout:continue
                    except (OSError,EOFError):break
            threading.Thread(target=drain_diagnostics, daemon=True).start()
            with self.lock:
                if generation != self.generation:
                    return
                self.client, self.stdin = client, stdin
                self.send(command)
            for line in stdout:
                if line.startswith('WUJI_JSON:'):
                    event = json.loads(line[len('WUJI_JSON:'):])
                    if event.get('type') == 'report':
                        self.event(event, generation, recording_client=client)
                    else:
                        self.event(event, generation)
            with self.lock:
                if generation == self.generation and self.state['connection'] != 'error':
                    self.event(dict(type='error', message='反馈连接已结束，请手动重新连接'), generation)
        except Exception:
            # Never expose credential/configuration tracebacks through HTTP.
            (DATA/'bridge_error.log').write_text(traceback.format_exc(), encoding='utf-8')
            self.event(dict(type='error', message='未建立稳定反馈连接，请检查电源、设备地址及控制端设置'), generation)
        finally:
            closed=False
            try:
                if client and recording_store.close_reader(client) is False:raise ValueError('Feedback transport exit is unconfirmed')
                closed=True
            finally:
                with self.lock:
                    record=getattr(self,'feedback_sessions',{}).get(generation)
                    if record is not None:
                        record.update(transport_closed=closed,reader_finished=True)
                        if closed:record.pop('client',None)
            with self.lock:
                if generation == self.generation:
                    self.client = self.stdin = None
                    self.state['recording']['active'] = False
                    self.clear_live()

    def stop_feedback_confirmed(self,generation,serial,timeout=8.,*,allow_unidentified=False,before_disconnect=None):
        """Release exactly one inactive feedback reader, preserving uncertainty."""
        with self.lock:
            record=self.feedback_sessions.get(generation)
            retry=allow_unidentified and generation!=self.generation
            if (record is None or record.get('serial')!=serial
                    or self.state['hardware'].get('active') is not False or self.hardware_lease
                    or allow_unidentified and self.session_devices.get(generation,serial)!=serial
                    or retry and (self.state.get('connection')!='disconnected' or self.client is not None)
                    or not retry and (generation!=self.generation
                        or self.state.get('device_id')!=serial and not (allow_unidentified
                            and self.state.get('connection') in ('connecting','error','disconnected')
                            and self.state.get('device_id') in (None,serial)))):
                raise ValueError('Hand feedback owner changed or stop is unconfirmed')
            thread=record['thread']
            # Validation and the exact stop request share Controller.lock.
            # A delayed scoped click cannot disconnect a replacement owner.
            if not retry:
                if before_disconnect is not None:before_disconnect()
                self.action(dict(name='disconnect'))
        thread.join(timeout)
        if not thread.is_alive() and record.get('reader_finished') and not record.get('transport_closed'):
            original=record.get('client')
            if original is not None and original.close() is not False:
                with self.lock:
                    record['transport_closed']=True;record.pop('client',None)
        with self.lock:
            if self.hardware_lease or not feedback_release_confirmed(record):
                raise ValueError('Hand feedback release is unconfirmed; no new device was opened')
        return dict(serial=serial,session=generation,cleanup_confirmed=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _discard_post_body(self):
        # The authorization/field decision is already made. A small refused
        # POST still needs its bytes consumed before close, or Windows can
        # reset the connection before the JSON refusal reaches the caller.
        if getattr(self,'_post_body_read',False):return
        self._post_body_read=True;self.close_connection=True
        try:length=int(self.headers.get('Content-Length','0'))
        except (ValueError,TypeError):return
        if length<=0 or self.headers.get('Transfer-Encoding') is not None:return
        if hasattr(self.headers,'get_all') and len(self.headers.get_all('Content-Length',[]))!=1:return
        if length>4096:
            # Recording uploads have a separate size limit. Discard only after
            # rejecting the operation, with the same total deadline and bounded
            # memory. Do not parse the file or acquire the replay slot.
            if (getattr(self,'path','').partition('?')[0]!='/api/offline-recording'
                    or length>recording_store.MAX_BYTES or not self.allowed_host()
                    or self.headers.get('Origin') not in (None,ORIGIN,f'http://localhost:{PORT}')
                    or self.headers.get('Content-Type','').split(';')[0]!='application/octet-stream'):
                return
        previous=self.connection.gettimeout();deadline=time.monotonic()+1
        try:
            while length:
                remaining=deadline-time.monotonic()
                if remaining<=0:break
                self.connection.settimeout(remaining)
                chunk=self.rfile.read1(min(length,65536))
                if not chunk:break
                length-=len(chunk)
        except OSError:pass
        finally:self.connection.settimeout(previous)

    def reply(self, status, body, mime='application/json; charset=utf-8', filename=None):
        if status>=400 and getattr(self,'command',None)=='POST':Handler._discard_post_body(self)
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
        style_nonce=None
        if mime.startswith('text/html') and b'<head>' in body:
            style_nonce=secrets.token_urlsafe(24)
            body=body.replace(b'<head>',b'<head><meta name="workbench-style-nonce" content="'+style_nonce.encode('ascii')+b'">',1)
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        parent=os.environ.get('WUJI_FLEET_PARENT','')
        ancestor=parent if re.fullmatch(r'http://127\.0\.0\.1:[0-9]{4,5}',parent) else "'none'"
        studio_view=urlsplit(self.path).path=='/official_studio_viewer.html'
        connect="'self' ws://127.0.0.1:*" if studio_view else "'self'"
        if studio_view or urlsplit(self.path).path=='/offline_lab.html':ancestor="'self'"
        task_query=parse_qs(urlsplit(self.path).query)
        if (urlsplit(self.path).path=='/' and task_query.get('task_view')==['1']
                and task_query.get('embedded')==['1'] and not parent
                and hasattr(self.server,'_tasks')
                and self.server._tasks.allows_embedded_main(task_query.get('task_id',[None])[0])):
            ancestor="'self'"
        styles="'self'"+(" 'nonce-"+style_nonce+"'" if style_nonce else '')
        # WebKit checks the parent frame policy for sandboxed JSON downloads.
        # The Cocoa navigation delegate permits these URLs only as downloads.
        frames="http://127.0.0.1:*"
        if sys.platform=='darwin' and urlsplit(self.path).path=='/':frames+=" blob:"
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; style-src "+styles+"; script-src 'self'; connect-src "+connect+"; frame-src "+frames+"; frame-ancestors "+ancestor+"; base-uri 'none'; form-action 'self'")
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def allowed_host(self):
        return self.headers.get('Host') in {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}

    def _task_view_options(self):
        # Read only an already-created catalog. A task-page check must not
        # create a controller, a workspace, or a device discovery process.
        workspaces=getattr(self.server,'_workspaces',None)
        tasks=getattr(self.server,'_tasks',None)
        if os.environ.get('WUJI_FLEET_PARENT') or workspaces is None or tasks is None:return {}
        return dict(read_groups=lambda:[row for row in tasks.snapshot()['tasks'] if row.get('kind')=='ensemble'],
                    group_action=workspaces.action,group_lock=workspaces.lock)

    def _task_view_headers(self):
        ident=self.headers.get('X-Task-Id')
        context=self.headers.get('X-Task-Context')
        query=parse_qs(urlsplit(self.headers.get('Referer','')).query)
        embedded=query.get('task_view')==['1']
        if not embedded and ident is None and context is None:return None
        if (not isinstance(ident,str) or not re.fullmatch('[0-9a-f]{24}',ident)
                or not isinstance(context,str) or not re.fullmatch('[0-9a-f]{64}',context)
                or embedded and query.get('task_id')!=[ident]):
            raise ValueError('任务页面归属尚未核对，请重新打开此任务 / Task page owner is unverified; reopen this task')
        return ident,context

    def _recording_download(self, url):
        controller = self.server.controller
        if not secrets.compare_digest(self.headers.get('X-Console-Token', ''), controller.csrf):
            return self.reply(403, dict(error='Session changed'))
        query = parse_qs(url.query, keep_blank_values=True)
        if (set(query) != {'id'} or len(query['id']) != 1
                or not re.fullmatch('[a-f0-9]{32}', query['id'][0])):
            return self.reply(400, dict(error='Invalid recording'))
        ident = query['id'][0]
        with controller.lock:
            report = next((item for item in controller.state['sessions'] if item.get('id') == ident), None)
            meta = report.get('mcap') if report else None
            available = isinstance(meta, dict) and meta.get('available') is True
        if not available:
            return self.reply(404, dict(error='MCAP 本机副本不可用 / Local MCAP copy unavailable'))
        try:
            content = recording_store.download(controller.reports, report)
        except (OSError, ValueError, RuntimeError):
            return self.reply(409, dict(error='MCAP 文件已变化或无法读取 / MCAP file changed or unreadable'))
        return self.reply(200, content, mime='application/octet-stream', filename='feedback-'+ident+'.mcap')

    def _offline_recording(self):
        from mcap_replay import MultipleDevices, read_mcap
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        try:
            if (set(query) - {'serial'} or 'serial' in query and
                    (len(query['serial']) != 1 or not 0 < len(query['serial'][0]) <= 128)):
                raise ValueError
            length = int(self.headers.get('Content-Length', '0'))
            if (not 0 < length <= recording_store.MAX_BYTES or self.headers.get('Transfer-Encoding')
                    or self.headers.get('Content-Type', '').split(';')[0] != 'application/octet-stream'):
                raise ValueError
        except (ValueError, TypeError):
            return self.reply(400, dict(error='请选择不超过 128 MiB 的 MCAP 文件 / Select an MCAP file up to 128 MiB'))
        if not recording_store.REPLAY_SLOT.acquire(blocking=False):
            return self.reply(429, dict(error='正在读取另一份记录 / Another recording is being read'))
        try:
            self._post_body_read = True
            previous = self.connection.gettimeout()
            try:
                self.connection.settimeout(30)
                data = self.rfile.read(length)
            except OSError:
                return self.reply(400, dict(error='Recording transfer interrupted'))
            finally:
                self.connection.settimeout(previous)
            if len(data) != length:
                return self.reply(400, dict(error='Incomplete recording'))
            try:
                replay = read_mcap(io.BytesIO(data), serial=query.get('serial',[None])[0])
                del data
                body = json.dumps(replay, allow_nan=False, separators=(',',':')).encode('utf-8')
            except MultipleDevices as error:
                return self.reply(409, dict(error='请选择设备 / Select a device', serials=error.serials))
            except (ValueError, OverflowError, RecursionError):
                return self.reply(400, dict(error='MCAP 内容无效、超过限制或没有该设备的关节数据 / Invalid, too large or missing joint states for this hand'))
            return self.reply(200, body)
        finally:
            recording_store.REPLAY_SLOT.release()

    def do_GET(self):
        if not self.allowed_host():
            return self.reply(403, dict(error='Local host required'))
        url = urlsplit(self.path)
        if url.path == '/api/recording':
            return Handler._recording_download(self, url)
        if url.path=='/api/connection-switch':
            try:
                query=parse_qs(url.query)
                if (set(query)!={'request_id'} or len(query['request_id'])!=1
                        or not re.fullmatch('[0-9a-f]{32}',query['request_id'][0])):raise ValueError('Invalid switch result query')
                switch=self.server.controller.connection_switch
                state=self.server.controller.snapshot();result=state['connection_switch']
                if result.get('request_id')!=query['request_id'][0]:raise ValueError('Switch request is not current')
                payload=dict(connection_switch={key:result.get(key) for key in (
                    'busy','phase','request_id','attempt_id','target','source','receipt','error','cleanup_error','source_released','unchanged')})
            except (ValueError,TypeError) as error:return self.reply(400,dict(error=str(error)))
            except Exception:return self.reply(503,dict(error='Switch result unavailable'))
            # The POST completing cancels its parallel progress poll. Once a
            # body write starts, do not send a second response on that socket.
            try:return self.reply(200,payload)
            except ConnectionError:return
        if url.path=='/api/task-view':
            try:
                from task_view import scope
                query=parse_qs(url.query)
                if set(query)!={'task_id'} or len(query['task_id'])!=1:raise ValueError('Invalid task view query')
                options=self._task_view_options()
                result=scope(self.server.controller,query['task_id'][0],read_groups=options.get('read_groups'))
                if not result['current'] and not os.environ.get('WUJI_FLEET_PARENT') and hasattr(self.server,'_fleet'):
                    # Resolve solely through the registered task/fleet records;
                    # a browser can never supply a controller URL or child ID.
                    tasks=self.server.tasks.snapshot().get('tasks',[])
                    matches=[r for r in tasks if r.get('task_id')==query['task_id'][0]
                             and r.get('endpoint_id')!='main' and r.get('status') not in ('disconnected','conflict')]
                    if len(matches)==1:
                        with self.server.fleet.lock:child=self.server.fleet.children.get(matches[0]['endpoint_id'])
                        if child is not None:
                            result=self.server.fleet.get(child,'/api/task-view?task_id='+query['task_id'][0])
                return self.reply(200,result)
            except (ValueError,TypeError) as error:return self.reply(400,dict(error=str(error)))
            except Exception:return self.reply(503,dict(error='Task owner state unavailable'))
        if url.path=='/api/task-sessions':
            if os.environ.get('WUJI_FLEET_PARENT'):return self.reply(403,dict(error='Use tasks in the main window'))
            return self.reply(200,self.server.tasks.snapshot())
        if url.path=='/api/official-studio':return self.reply(200,self.server.studio.snapshot())
        if url.path=='/api/control-tools':return self.reply(200,self.server.controller.official_tools.snapshot())
        if url.path=='/api/official-cli':return self.reply(200,self.server.controller.official_cli.snapshot())
        if url.path=='/api/device-maintenance':
            if os.environ.get('WUJI_FLEET_PARENT'):return self.reply(403,dict(error='Use device maintenance in the main window'))
            return self.reply(200,self.server.maintenance_snapshot())
        if url.path=='/api/sdk-maintenance':
            if os.environ.get('WUJI_FLEET_PARENT'):return self.reply(403,dict(error='Use component maintenance in the main window'))
            return self.reply(200,self.server.sdk_maintenance.snapshot())
        if url.path=='/api/update-notifications':
            if os.environ.get('WUJI_FLEET_PARENT'):return self.reply(403,dict(error='Use update notifications in the main window'))
            return self.reply(200,self.server.update_notifications.snapshot())
        if url.path=='/api/firmware-terminal':
            if os.environ.get('WUJI_FLEET_PARENT'):return self.reply(403,dict(error='Use device maintenance in the main window'))
            try:
                query=parse_qs(url.query)
                if set(query)!={'run','after'} or any(len(v)!=1 for v in query.values()):raise ValueError('Invalid firmware terminal query')
                return self.reply(200,self.server.firmware_transport.terminal_read(query['run'][0],int(query['after'][0])))
            except (ValueError,TypeError) as error:return self.reply(400,dict(error=str(error)))
        if url.path=='/api/official-viz':
            controller=self.server.controller
            value=controller.visualization_status(parse_qs(url.query).get('theme',[None])[0])
            if value.get('phase')=='starting' and value.get('backend')=='windows_native':
                from official_viewer import prepare_url
                try:prepare=prepare_url(controller.official_viz,value,self.server.server_address[1],
                                        parse_qs(url.query).get('theme',[None])[0])
                except (OSError,ValueError,TypeError,RuntimeError):prepare=None
                if prepare:value['renderer_prepare_url']=prepare
            return self.reply(200,value)
        if url.path=='/api/device-inventory':return self.reply(200,self.server.controller.device_inventory())
        if url.path=='/api/calibration-connection':return self.reply(200,self.server.controller.calibration_handover.snapshot())
        if url.path=='/api/calibration-guide':
            try:
                from official_calibration_guides import read_guide
                step=parse_qs(url.query).get('step',[])
                if len(step)!=1 or not re.fullmatch(r'[0-9]{1,2}',step[0]):raise ValueError('Invalid official calibration step')
                data,mime=read_guide(int(step[0]))
                return self.reply(200,data,mime)
            except (OSError,ValueError,RuntimeError,TimeoutError) as error:
                return self.reply(503,dict(error=str(error)[:500]))
        if url.path=='/api/official-viewer':
            from official_viewer import snapshot
            return self.reply(200,snapshot(parent_port=self.server.server_address[1]))
        if url.path.startswith('/studio-assets/'):
            try:path=self.server.studio.asset(url.path.removeprefix('/studio-assets/'))
            except (ValueError,OSError) as error:return self.reply(404,dict(error=str(error)))
            mime={'.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.txt':'text/plain; charset=utf-8','.svg':'image/svg+xml','.png':'image/png'}[path.suffix]
            return self.reply(200,path.read_bytes(),mime)
        if url.path=='/api/workspaces':
            if os.environ.get('WUJI_FLEET_PARENT'):return self.reply(403,dict(error='Use the main window'))
            return self.reply(200,self.server.workspaces.snapshot())
        if url.path=='/api/workspace-view':
            member=parse_qs(url.query).get('member',['main'])[0]
            if member=='main':
                jpeg,meta=self.server.pose.get()
                result=dict(meta=meta,image='data:image/jpeg;base64,'+base64.b64encode(jpeg).decode('ascii') if jpeg else None)
            else:
                with self.server.fleet.lock:r=self.server.fleet.children.get(member)
                if not r:return self.reply(404,dict(error='Unknown hand session'))
                try:result=self.server.fleet.get(r,'/api/view')
                except (OSError,ValueError):return self.reply(503,dict(error='Hand view unavailable'))
            return self.reply(200,result)
        if url.path == '/api/fleet':
            return self.reply(200,dict(devices=self.server.fleet.snapshot() if not os.environ.get('WUJI_FLEET_PARENT') else [],embedded=bool(os.environ.get('WUJI_FLEET_PARENT'))))
        if url.path in {'/api/retarget','/api/retarget/context'}:
            c=self.server.controller
            try:
                with c.lock:result=c.retarget.context(c.state['device_profile'])
            except (ValueError,OSError) as error:
                return self.reply(409,dict(error=str(error)))
            return self.reply(200,result if url.path.endswith('/context') else result['settings'])
        if url.path == '/api/calibration':
            return self.reply(200,self.server.controller.calibration.snapshot(refresh=parse_qs(url.query).get('refresh')==['1']))
        if url.path == '/api/calibration-backup':
            try:
                from calibration_backups import CalibrationBackups
                query=parse_qs(url.query)
                if set(query)!={'backup_id'} or len(query['backup_id'])!=1:raise ValueError('Invalid calibration backup request')
                record,path=CalibrationBackups().load(query['backup_id'][0])
                body=path.read_bytes()
                if hashlib.sha256(body).hexdigest()!=record['sha256']:raise ValueError('Calibration backup changed while reading')
                return self.reply(200,body,mime='application/zip',filename='calibration-backup-'+record['id']+'.zip')
            except (ValueError,OSError,TypeError,KeyError):return self.reply(404,dict(error='Calibration backup is unavailable or unverified'))
        if url.path == '/api/workbench-update':
            return self.reply(200,self.server.updates.snapshot())
        if url.path == '/api/calibration-terminal':
            try:
                session=self.server.controller.calibration.native
                if session is None:raise ValueError('No official terminal is available')
                query=parse_qs(url.query);after=int(query.get('after',['0'])[0])
                result=session.output(query.get('run',[''])[0],after)
            except (ValueError,TypeError) as error:return self.reply(409,dict(error=str(error)))
            return self.reply(200,result)
        if url.path == '/api/desktop':
            host=getattr(self.server,'desktop',None)
            return self.reply(200,host.info() if host else dict(native=False,api_version=1,operations=[]))
        if url.path == '/api/installation':
            from bridge_config import load_config
            from controller_credentials import status as credential_status
            from device_profiles import PROFILES
            from runtime_paths import EDITION
            from model_pack import status as model_status
            config=load_config()
            from managed_runtime import status as runtime_status
            runtime=runtime_status()
            required=('agent_directory','python')+(('host','username') if config['mode']=='ssh' else ())
            missing=[key for key in required if not config[key]]
            return self.reply(200,dict(edition=EDITION,version=EDITION['version'],optional_model=model_status(),local_controller_supported=sys.platform.startswith('linux'),bridge=config,controller_configured=runtime['ready'] if config['mode'] in ('wsl','macvm') else not missing,missing_controller_fields=missing,credential=credential_status(config),runtime=runtime,profiles=list(PROFILES.values()),selected_profile=self.server.controller.state['device_profile']['id'],unofficial=True))
        if url.path=='/api/support':
            from support_bundle import artifact
            try:
                query=parse_qs(url.query);path=artifact(query.get('id',[''])[0],query.get('kind',['all'])[0])
                stream=path.open('rb')
            except (ValueError,FileNotFoundError) as error:return self.reply(404,dict(error=str(error)))
            except OSError as error:return self.reply(503,dict(error=local_file_error(error),error_code='local_file_error'))
            with stream:
                self.send_response(200)
                self.send_header('Content-Type','application/zip' if path.suffix=='.zip' else 'text/plain; charset=utf-8')
                self.send_header('Content-Length',str(os.fstat(stream.fileno()).st_size))
                self.send_header('Content-Disposition','attachment; filename="'+path.name+'"')
                self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff')
                self.end_headers()
                import shutil
                shutil.copyfileobj(stream,self.wfile,1024*1024)
            return
        if url.path in ('/api/doctor','/api/doctor/report'):
            state=self.server.controller.doctor.snapshot()
            if url.path.endswith('/report'):
                query=parse_qs(url.query,keep_blank_values=True)
                if 'report_id' in query:
                    from doctor import report_identity
                    tokens=query['report_id']
                    if len(tokens)!=1 or not re.fullmatch('[a-f0-9]{64}',tokens[0]):
                        return self.reply(400,dict(error='Invalid diagnostic report identity'))
                    if tokens[0]!=report_identity(state.get('report')):
                        return self.reply(409,dict(error='诊断报告已变化，请重新读取后导出 / Diagnostic report changed; reload it before exporting',error_code='report_changed'))
                if not state.get('report'):return self.reply(404,dict(error='No completed diagnostic report'))
                fmt=parse_qs(url.query).get('format',['json'])[0]
                if fmt=='txt':
                    from doctor_export import report_text
                    return self.reply(200,report_text(state['report']).encode('utf-8-sig'),'text/plain; charset=utf-8',filename='wuji-doctor-report.txt')
                if fmt=='raw':
                    return self.reply(200,state['report']['stdout'].encode('utf-8'),'application/json; charset=utf-8',filename='wuji-doctor-official.json')
                if fmt!='json':return self.reply(400,dict(error='Unknown report format'))
                return self.reply(200,state['report'],filename='wuji-doctor-report.json')
            return self.reply(200,state)
        if url.path == '/api/state':
            return self.reply(200, self.server.controller.snapshot())
        if url.path == '/api/teleoperation-terminal':
            from teleoperation_terminal import KEY_HEADER
            desktop=getattr(self.server,'desktop',None)
            read=getattr(desktop,'teleoperation_terminal_snapshot',None)
            data=read(self.headers.get(KEY_HEADER,'')) if read is not None and not url.query else None
            return self.reply(200,data) if data is not None else self.reply(403,dict(error='No terminal session'))
        if url.path == '/api/parameters':
            return self.reply(200,self.server.controller.parameter_snapshot())
        if url.path == '/api/catalog':
            query=parse_qs(url.query,keep_blank_values=True)
            try:
                from demonstration_scope import query_profile
                if set(query)-{'profile'}:raise ValueError('Unknown demonstration catalog selector')
                selected=query_profile(query)
                result=catalog(selected)
                return self.reply(200,result)
            except (ValueError,TypeError) as error:return self.reply(400,dict(error=str(error)))
        if url.path == '/api/performance':
            from performance_export import export_program
            query=parse_qs(url.query,keep_blank_values=True)
            try:
                action=query.get('action',[''])[0];text=query.get('text',['WUJI TECH'])[0];fmt=query.get('format',['json'])[0]
                from demonstration_scope import query_profile
                profile_id=query_profile(query,default=self.server.controller.state['device_profile']['id'])
                body=export_program(action,text,profile_id,fmt)
                return self.reply(200,body,'text/csv; charset=utf-8' if fmt=='csv' else 'application/json; charset=utf-8',filename=f'{profile_id}-{action}-nominal.{fmt}')
            except (ValueError,TypeError) as error:return self.reply(400,dict(error=str(error)))
        if url.path == '/api/view':
            query=parse_qs(url.query,keep_blank_values=True)
            if query:
                if query=={'teleoperation':['preview']}:
                    jpeg,meta=self.server.pose.get(teleoperation='preview')
                elif set(query) in ({'profile'},{'profile','display'}) and len(query['profile'])==1:
                    try:
                        from device_profiles import profile as hand_profile
                        selected=hand_profile(query['profile'][0])['id']
                        display=query.get('display',[None])
                        if len(display)!=1 or display[0] not in (None,'feedback','preview'):
                            raise ValueError('Unknown demonstration display source')
                    except (ValueError,TypeError):
                        return self.reply(400,dict(error='Unknown demonstration profile'))
                    if display[0] is None:jpeg,meta=self.server.pose.get(profile=selected)
                    else:jpeg,meta=self.server.pose.get(profile=selected,display=display[0])
                else:
                    return self.reply(400,dict(error='Unknown display selector'))
            else:jpeg, meta = self.server.pose.get()
            return self.reply(200, dict(meta=meta, image='data:image/jpeg;base64,'+base64.b64encode(jpeg).decode('ascii') if jpeg else None, service_token=self.server.controller.csrf))
        if url.path in {'/api/joints', '/api/joint-reference'}:
            from joint_reference import catalog as joint_catalog, image_path
            query = parse_qs(url.query)
            pid = query.get('profile', ['hand2_left'])[0]
            try:
                if url.path == '/api/joints':
                    return self.reply(200, joint_catalog(pid, query.get('language', ['zh'])[0]))
                path = image_path(pid, int(query.get('index', ['-1'])[0]))
            except (ValueError, TypeError):
                return self.reply(400, dict(error='Invalid joint reference'))
            if not path.is_file():
                return self.reply(404, dict(error='Joint reference unavailable'))
            return self.reply(200, path.read_bytes(), 'image/png')
        if url.path == '/api/report':
            ident = parse_qs(url.query).get('id', [''])[0]
            if not re.fullmatch('[a-f0-9]{32}', ident):
                return self.reply(400, dict(error='Invalid report'))
            content=getattr(self.server.controller,'unsaved_report',lambda identifier:None)(ident)
            if content is not None:
                return self.reply(200,content,filename='left-hand-'+ident+'.json')
            path = self.server.controller.reports/(ident+'.json')
            try:
                return self.reply(200, path.read_bytes(), filename='left-hand-'+ident+'.json')
            except FileNotFoundError:return self.reply(404, dict(error='Report not found'))
            except OSError as error:return self.reply(503,dict(error=local_file_error(error),error_code='local_file_error'))
        window_query=parse_qs(url.query,keep_blank_values=True)
        assets = {'/': ('index.html', 'text/html; charset=utf-8'),
                  '/style.css': ('style.css', 'text/css; charset=utf-8'),
                  '/app.js': ('app.js', 'text/javascript; charset=utf-8')}
        assets.update({'/visual.js': ('visual.js', 'text/javascript; charset=utf-8'),
                       '/playback.js': ('playback.js', 'text/javascript; charset=utf-8'),
                       '/camera.js': ('camera.js', 'text/javascript; charset=utf-8'),
                       '/camera_gesture.mjs': ('camera_gesture.mjs', 'text/javascript; charset=utf-8'),
                       '/visual.css': ('visual.css', 'text/css; charset=utf-8')})
        assets.update({'/workspace.js':('workspace.js','text/javascript; charset=utf-8'),
            '/workspace.css':('workspace.css','text/css; charset=utf-8'),
            '/parameters.js':('parameters.js','text/javascript; charset=utf-8')})
        for name in ('studio.js','locale.js','floating_panel.js','viewer.js','action_picker.js','brand.js','installation.js','profiles.js','doctor.js','glove.js','desktop_shell.js','device_network.js','connection_toolbar.js','workbench_upgrade.js','connection_hub.js','official_calibration.js','settings.js','group_panel.js','workspaces.js','group_view.js','workbench_sheet.js','workbench_clarity.js','numeric_grid.js','retarget_tuning.js','joint_inspector.js','connection_refinement.js','action_row.js','control_surfaces.js','navigation_motion.js','playlist_rows.js','playlist_editor.js'):
            assets['/'+name]=(name,'text/javascript; charset=utf-8')
        for name in ('studio.css','floating_panel.css','glass.css','glove.css','desktop_glass.css','desktop_refinement.css','glass_refresh.css','workbench_upgrade.css','connection_hub.css','official_calibration.css','group_panel.css','workspaces.css','group_view.css','workbench_sheet.css','workbench_clarity.css','numeric_grid.css','retarget_tuning.css','joint_inspector.css','connection_refinement.css','control_surfaces.css','spring_motion.css','navigation_motion.css','playlist_editor.css'):
            assets['/'+name]=(name,'text/css; charset=utf-8')
        assets['/viewer']=('viewer.html','text/html; charset=utf-8')
        for name in ('official_tools.js','official_studio.js','official_studio_viewer.js','official_viz.js'):assets['/'+name]=(name,'text/javascript; charset=utf-8')
        for name in ('official_tools.css','official_studio.css','official_studio_viewer.css','official_viz.css'):assets['/'+name]=(name,'text/css; charset=utf-8')
        assets['/device_maintenance.js']=('device_maintenance.js','text/javascript; charset=utf-8')
        assets['/device_maintenance.css']=('device_maintenance.css','text/css; charset=utf-8')
        assets['/sdk_maintenance.js']=('sdk_maintenance.js','text/javascript; charset=utf-8')
        assets['/update_checks.js']=('update_checks.js','text/javascript; charset=utf-8')
        assets['/sdk_maintenance.css']=('sdk_maintenance.css','text/css; charset=utf-8')
        assets['/update_notifications.js']=('update_notifications.js','text/javascript; charset=utf-8')
        assets['/update_notifications.css']=('update_notifications.css','text/css; charset=utf-8')
        for name in ('device_inventory.js','device_workflows.js','device_history.js','simple_mode.js','demonstration_navigation.js'):assets['/'+name]=(name,'text/javascript; charset=utf-8')
        assets['/device_inventory.css']=('device_inventory.css','text/css; charset=utf-8')
        for name in ('simple_mode.css','toolbar_refinement.css','demonstration_navigation.css'):assets['/'+name]=(name,'text/css; charset=utf-8')
        for name in ('official_terminal.js','workbench_update.js','vendor/terminal/xterm.js','vendor/terminal/addon-fit.js'):assets['/'+name]=(name,'text/javascript; charset=utf-8')
        for name in ('official_terminal.css','workbench_update.css','vendor/terminal/xterm.css'):assets['/'+name]=(name,'text/css; charset=utf-8')
        assets['/official_studio_viewer.html']=('official_studio_viewer.html','text/html; charset=utf-8')
        for name in ('task_workspace.js','calibration_continuation.js','viewport_resize.js'):assets['/'+name]=(name,'text/javascript; charset=utf-8')
        for name in ('task_frame_host.js','task_window.js'):assets['/'+name]=(name,'text/javascript; charset=utf-8')
        assets['/task_window.css']=('task_window.css','text/css; charset=utf-8')
        for name in ('task_workspace.css','calibration_continuation.css','viewport_resize.css','workbench_visual.css'):assets['/'+name]=(name,'text/css; charset=utf-8')
        for name in ('connection_progress.js','health_snapshot.js','workbench_tools.js',
                     'connection_guide.js','pose_workspace.js','workspace_polish.js','vision.js',
                     'offline_lab.js','offline_traces.js','offline_model.js'):
            assets['/'+name]=(name,'text/javascript; charset=utf-8')
        for name in ('connection_progress.css','workbench_tools.css','offline_lab.css',
                     'connection_guide.css','pose_workspace.css','workspace_polish.css','vision.css'):
            assets['/'+name]=(name,'text/css; charset=utf-8')
        assets['/offline_lab.html']=('offline_lab.html','text/html; charset=utf-8')
        assets['/mac-feedback']=('mac_feedback.html','text/html; charset=utf-8')
        assets['/mac_feedback.js']=('mac_feedback.js','text/javascript; charset=utf-8')
        assets['/mac_feedback.css']=('mac_feedback.css','text/css; charset=utf-8')
        assets['/favicon.ico']=('favicon.ico','image/x-icon')
        assets['/app-icon.png']=('app-icon.png','image/png')
        assets['/wuji-logo.png']=('wuji-logo.png','image/png')
        if url.path=='/' and 'task_window' in window_query:
            ids=window_query['task_window']
            if len(ids)!=1 or not re.fullmatch(r'[0-9a-f]{24}',ids[0]) or any(key not in {'task_window','desktop'} for key in window_query) or ('desktop' in window_query and window_query['desktop']!=['1']):
                return self.reply(400,dict(error='Invalid task window'))
            if not any(task.get('task_id')==ids[0] and task.get('status')!='disconnected' for task in self.server.tasks.snapshot().get('tasks',[])):
                return self.reply(404,dict(error='Device task is not available'))
            assets['/']=('task_window.html','text/html; charset=utf-8')
        if url.path not in assets:
            return self.reply(404, dict(error='Not found'))
        name, mime = assets[url.path]
        return self.reply(200, (HERE/'web'/name).read_bytes(), mime)

    def do_POST(self):
        self._post_body_read=False
        origin = self.headers.get('Origin')
        if self.path in ('/api/vision','/api/vision-owner'):
            from vision_service import handle
            return handle(self,origin,ORIGIN,PORT)
        if self.path=='/api/connection-switch-owner-check':
            if not self.allowed_host() or os.environ.get('WUJI_FLEET_PARENT') or origin or not hasattr(self.server,'_fleet'):
                return self.reply(403,dict(ok=False,error='Registered child controller required'))
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=2048:raise ValueError('Invalid child switch check')
                self._post_body_read=True
                payload=json.loads(self.rfile.read(size))
                if not isinstance(payload,dict) or set(payload)!={'workspace','request_id','attempt_id','expected_owner'}:
                    raise ValueError('Invalid child switch fields')
                if not re.fullmatch('[0-9a-f]{16}',str(payload['workspace'])):raise ValueError('Invalid child workspace')
                with self.server.fleet.lock:child=self.server.fleet.children.get(payload['workspace'])
                if child is None or not child.get('owner_token') or not secrets.compare_digest(self.headers.get('X-Workbench-Owner',''),child['owner_token']):
                    return self.reply(403,dict(ok=False,error='Registered child controller required'))
                state=self.server.fleet.get(child,'/api/state');transition=state.get('connection_switch') or {}
                from task_sessions import context_digest
                if (transition.get('busy') is not True or transition.get('request_id')!=payload['request_id']
                        or transition.get('attempt_id')!=payload['attempt_id'] or context_digest(state)!=payload['expected_owner']):
                    raise ValueError('Child switch owner changed')
                self.server.switch_siblings_idle(payload['workspace'])
                return self.reply(200,dict(ok=True))
            except (ValueError,TypeError,OSError) as error:return self.reply(400,dict(ok=False,error=str(error)[:700]))
            except Exception:return self.reply(503,dict(ok=False,error='Parent workspace ownership unavailable'))
        if self.path=='/api/task-owner':
            parent=os.environ.get('WUJI_FLEET_PARENT','')
            token=os.environ.get('WUJI_FLEET_OWNER_TOKEN','')
            if (not self.allowed_host() or not parent or origin!=parent or not token
                    or not secrets.compare_digest(self.headers.get('X-Workbench-Owner',''),token)):
                return self.reply(403,dict(ok=False,error='Parent task owner required'))
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096 or self.headers.get('Content-Type','').split(';')[0]!='application/json':
                    raise ValueError('Invalid private task request')
                self._post_body_read=True
                payload=json.loads(self.rfile.read(length))
                if not isinstance(payload,dict) or set(payload)!={'expected_context','action','payload'}:
                    raise ValueError('Invalid private task fields')
                result=self.server.controller.task_context_action(payload['expected_context'],payload['action'],payload['payload'])
                return self.reply(200,dict(ok=True,**(result or {})))
            except (ValueError,TypeError) as error:return self.reply(409,dict(ok=False,error=str(error)))
            except Exception:return self.reply(503,dict(ok=False,error='Task owner unavailable'))
        if (not self.allowed_host() or origin not in {None, ORIGIN, f'http://localhost:{PORT}'}
                or not secrets.compare_digest(self.headers.get('X-Console-Token', ''), self.server.controller.csrf)):
            return self.reply(403, dict(ok=False, error='本机控制会话校验失败，请刷新页面'))
        if urlsplit(self.path).path == '/api/offline-recording':
            return Handler._offline_recording(self)
        if self.path not in ('/api/action','/api/desktop'):
            return self.reply(404, dict(ok=False, error='Unsupported endpoint'))
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 4096:
                raise ValueError('Invalid request length')
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError('JSON required')
            # A partial/failed read must not wait again for the full body.
            self._post_body_read=True
            payload=json.loads(self.rfile.read(length))
            if not isinstance(payload,dict):raise ValueError('JSON object required')
            task_scope=self._task_view_headers()
            if (self.path=='/api/action' and task_scope is None
                    and payload.get('name') in ('glove_open','glove_follow','glove_stop','glove_disconnect')):
                from glove_bridge import session_intent
                session_intent(payload)
            if str(payload.get('name','')).startswith(('firmware_','sdk_update','sdk_release_')):
                if self.path!='/api/action' or task_scope is not None or os.environ.get('WUJI_FLEET_PARENT'):
                    raise ValueError('设备维护请在主窗口操作 / Use device maintenance in the main window')
                result=self.server.maintenance_action(payload)
                return self.reply(200,dict(ok=True,**(result or {})))
            if task_scope is not None:
                from task_view import execute
                if self.path!='/api/action':raise ValueError('Task pages cannot manage the desktop')
                if (os.environ.get('WUJI_FLEET_PARENT') and payload.get('name') in {
                        'official_viz_start','calibration_start','calibration_begin','calibration_handover',
                        'calibration_profile_create','calibration_profile_switch','official_cli_update','official_cli_rollback','official_cli_auto_update'}):
                    raise ValueError('请在主工作台执行官方标定任务 / Open official calibration in the main workbench')
                result=execute(self.server.controller,*task_scope,payload,**self._task_view_options())
            elif self.path == '/api/desktop':
                from desktop_tools import dispatch
                host=getattr(self.server,'desktop',None)
                if not host:return self.reply(409,dict(ok=False,error='Open the desktop application to use this interface'))
                result=dispatch(host,payload)
            elif payload.get('name') in ('desktop_open','desktop_viewer') and getattr(self.server,'desktop',None):
                result=self.server.desktop.open_viewer() if payload['name']=='desktop_viewer' else dict(ok=True,native_opened=True)
            elif payload.get('name')=='task_session_action':
                if os.environ.get('WUJI_FLEET_PARENT'):raise ValueError('Use tasks in the main window')
                result=self.server.tasks.action(payload)
            elif (os.environ.get('WUJI_FLEET_PARENT') and payload.get('name') in {
                    'official_viz_start','calibration_start','calibration_begin','calibration_handover',
                    'calibration_profile_create','calibration_profile_switch','official_cli_update','official_cli_rollback','official_cli_auto_update'}):
                raise ValueError('请在主工作台执行官方标定任务 / Open official calibration in the main workbench')
            elif str(payload.get('name','')).startswith('official_studio_'):
                if payload.get('name') not in {'official_studio_close','official_studio_probe'}:
                    raise ValueError('官方 Studio 已停用；请在设置中使用官方 CLI / SDK / Studio integration is retired; use official CLI / SDK in Settings')
                if os.environ.get('WUJI_FLEET_PARENT'):raise ValueError('请在主工作台打开官方 Studio / Open official Studio in the main workbench')
                result=self.server.studio.handle(payload)
            elif str(payload.get('name','')).startswith(('workspace_','ensemble_')):
                if os.environ.get('WUJI_FLEET_PARENT'):raise ValueError('Open workspaces in the main window')
                result=self.server.workspaces.action(payload)
            elif payload.get('name')=='fleet_create':
                if os.environ.get('WUJI_FLEET_PARENT'):raise ValueError('Open device manager in the main workspace')
                result=dict(device=self.server.fleet.create(payload.get('label'),payload.get('profile')))
            elif payload.get('name')=='fleet_remove':
                if os.environ.get('WUJI_FLEET_PARENT'):raise ValueError('Open device manager in the main workspace')
                result=self.server.fleet.remove(payload.get('id'))
            elif payload.get('name')=='fleet_rename':
                if os.environ.get('WUJI_FLEET_PARENT'):raise ValueError('Open device manager in the main workspace')
                result=dict(device=self.server.fleet.rename(payload.get('id'),payload.get('label')))
            elif payload.get('name')=='fleet_keepalive':
                self.server.controller.action(dict(name='session_keepalive'))
                result=dict(errors=self.server.fleet.heartbeat())
            elif payload.get('name')=='fleet_stop':
                if hasattr(self.server,'_workspaces'):
                    for coordinator in self.server._workspaces.coordinators.values():coordinator.stop()
                errors=[]
                for name in ('program_stop','glove_stop' if self.server.controller.glove.busy else 'hardware_stop'):
                    try:self.server.controller.action(dict(name=name))
                    except (ValueError, OSError) as error:errors.append(dict(id='main',action=name,error=str(error)))
                result=dict(errors=errors+self.server.fleet.stop_all())
            elif payload.get('name') in {'workbench_update_check','workbench_update_prepare','workbench_update_apply'}:
                name=payload['name']
                if name=='workbench_update_apply':result=dict(workbench_update=self.server.updates.apply())
                else:result=dict(workbench_update=self.server.updates.start('check' if name=='workbench_update_check' else 'prepare'))
            else:result = self.server.controller.action(payload)
            self.reply(200, {'ok':True, **(result or {})})
        except (ValueError, TypeError) as error:
            self.reply(400, dict(ok=False, error=str(error)))
        except Exception as error:
            # These operations only read/write application files. Preserve the
            # OS failure category; device/session exceptions retain their guard.
            file_action=(self.path=='/api/action' and isinstance(locals().get('payload'),dict)
                and payload.get('name') in {'workbench_update_check','workbench_update_prepare','workbench_update_apply',
                    'parameters_save','retarget_tuning_save','retarget_tuning_export','workspace_create','workspace_remove'})
            file_desktop=(self.path=='/api/desktop' and isinstance(locals().get('payload'),dict)
                and payload.get('operation') in {'import_model','prepare_update'})
            if (file_action or file_desktop) and isinstance(error,OSError) and not isinstance(error,TimeoutError):
                return self.reply(503,dict(ok=False,error=local_file_error(error),error_code='local_file_error'))
            if self.path == '/api/desktop':
                import logging
                logging.exception('Desktop code interface failed')
                return self.reply(503,dict(ok=False,error='Desktop operation unavailable; check desktop.log'))
            self.reply(503, dict(ok=False, error='反馈通道暂不可用，请检查连接状态'))


class ConsoleHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    # A cold WebView loads many local assets before the accept loop catches up.
    request_queue_size = 128

    @property
    def firmware_catalog(self):
        with self.controller.lock:
            if not hasattr(self, '_firmware_catalog'):
                from firmware_catalog_service import FirmwareCatalogService
                from official_firmware_catalog import fetch_catalog
                from official_firmware_package import prepare_package, validate_package
                def guard():
                    if getattr(self.controller, 'desktop_closing', False):raise ValueError('Workbench is closing')
                    sdk = getattr(self, '_sdk_maintenance', None)
                    if sdk is not None:
                        state = sdk.snapshot()
                        if state.get('recovery_required') or (state.get('busy') and state.get('last_operation') == 'update'):
                            raise ValueError('Official SDK maintenance must finish first')
                    service = getattr(self, '_firmware', None)
                    if service is not None:
                        state = service.snapshot()
                        if state.get('busy') or state.get('locked'):raise ValueError('Official firmware task must finish first')
                        return state['operation_generation']
                    return 0
                self._firmware_catalog = FirmwareCatalogService(fetch_catalog,
                    lambda entry, sn, kind, **kw:prepare_package(entry, sn, kind, DATA/'firmware-packages'/secrets.token_hex(16), **kw),
                    validate_package, self.firmware_observed_version, guard)
                self.controller.firmware_catalog_observer = self._firmware_catalog.snapshot
            return self._firmware_catalog

    def firmware_observed_version(self, serial):
        """Only already-observed version facts; never scans or opens a device."""
        service = getattr(self, '_firmware', None)
        if service is not None:
            state = service.snapshot()
            device = state.get('device') or {}
            if ((device.get('sn') or device.get('serial')) == serial and device.get('kind') == 'glove'
                    and state.get('current_version') and state.get('checked_at')):
                return dict(serial=serial, device_type='wuji_glove', version=state['current_version'],
                    observed_at=state['checked_at'], source='official_cli_observation')
        monitor = getattr(self, '_update_notifications', None)
        if monitor is not None:
            with monitor.lock:
                row = copy.deepcopy(monitor.known.get(serial))
            if row and row.get('kind') == 'glove' and row.get('firmware_version') and row.get('firmware_observed_at'):
                return dict(serial=serial, device_type='wuji_glove', version=row['firmware_version'],
                    observed_at=row['firmware_observed_at'], source=row.get('firmware_version_source', 'sdk_handle_info'))
        return None

    @property
    def firmware_transport(self):
        with self.controller.lock:
            if not hasattr(self,'_firmware_transport'):
                from firmware_host import FirmwareHost
                self._firmware_transport=FirmwareHost(self.controller)
            return self._firmware_transport

    @property
    def firmware(self):
        with self.controller.lock:
            if not hasattr(self,'_firmware'):
                from firmware_service import FirmwareService
                host=self.firmware_transport
                host.package_validator = self.firmware_catalog.validate_claim
                host.package_releaser = self.firmware_catalog.release_owner
                service=FirmwareService(host,host.cli_identity,self.controller.official_cli.idle_check,
                    host.acquire,host.release,host.device,recovery_check=host.recovery_check,cancel_query=host.cancel_background_check,
                    claim_package=self.firmware_catalog.claim_package, validate_package=host.validate_package_claim,
                    file_readback=host.file_readback,refresh_device=host.refresh_device)
                from cli_coordination import reservation
                marker=reservation(host.folder)
                if marker.get('kind')=='firmware':service.restore_unknown(marker)
                self._firmware_session=secrets.token_hex(16)
                self._firmware=service
            return self._firmware

    def maintenance_snapshot(self):
        from bridge_config import load_config
        from official_device_discovery import use_native
        result=self.firmware.snapshot()
        run=self.firmware_transport.run_snapshot()
        device=result.get('device') or {}
        # A subsequent read belongs to a new operation. Do not attach the old
        # completed PTY (or another device's PTY) to its progress and controls.
        result['run']=run if (result.get('operation') in ('upgrade','rollback') and isinstance(run,dict)
            and run.get('serial')==(device.get('sn') or device.get('serial'))) else None
        result['supported']=use_native(load_config())
        if sys.platform=='darwin':result['platform']='macos'
        result['official_catalog'] = self.firmware_catalog.snapshot()
        # Presentation hint only. The firmware workflow revalidates the binary.
        if result['supported']:
            from firmware_service import uses_firmware_commands
            from native_cli_update import selection, ReleaseStoreError
            manager = getattr(self.controller, 'official_cli', None)
            store = getattr(manager, 'native_store', None)
            if store is not None:
                try:
                    component=selection(store.folder).get('current')
                    result['online_firmware_only'] = uses_firmware_commands(component)
                    if isinstance(component,dict) and component.get('version')=='2026.12.21':
                        result['firmware_session']=getattr(self,'_firmware_session',None)
                except (OSError, ValueError, ReleaseStoreError):
                    result['online_firmware_only'] = None
        viewer=self.controller.official_viz.snapshot()
        result['viewer']=dict(active=viewer.get('active') is True,phase=viewer.get('phase'),
            serial=(viewer.get('reported_device') or {}).get('sn'),session_id=viewer.get('session_id'))
        return result

    def firmware_check_from_viewer(self,serial,viewer_token):
        """One explicit action ends only its exact read-only Viewer, then checks."""
        viewer=self.controller.official_viz;workflow=self.controller.calibration_handover.workflow_lock
        if not workflow.acquire(blocking=False):raise ValueError('设备任务正在切换，请稍候 / A device task is switching')
        try:
            from cli_coordination import gate
            with gate(viewer.folder):
                if getattr(self.controller,'desktop_closing',False):raise ValueError('Workbench is closing')
                viewer.connection_record(serial,viewer_token,require_glove=False)
                self.firmware_preview_idle(viewer_token)
            viewer.stop_owned(serial,viewer_token,require_glove=False)
            self.controller.official_cli.idle_check()
            rows=self.controller.calibration_devices(fresh=True)
            if not any((row.get('serial') or row.get('sn'))==serial for row in rows):
                raise ValueError('所选设备暂不可见，未检查其它设备 / Selected device is unavailable; no other device was checked')
            return self.firmware.start_check(serial)
        finally:workflow.release()

    def start_firmware_check(self,serial):
        """An explicit version check refreshes expired discovery once, for this SN."""
        if not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial):
            raise ValueError('Select a discovered device')
        workflow=self.controller.calibration_handover.workflow_lock
        if not workflow.acquire(blocking=False):raise ValueError('设备任务正在切换，请稍候 / A device task is switching')
        try:
            if getattr(self.controller,'desktop_closing',False):raise ValueError('Workbench is closing')
            self.controller.official_cli.idle_check()
            rows=self.controller.calibration_devices()
            if not any((row.get('serial') or row.get('sn'))==serial for row in rows):
                rows=self.controller.calibration_devices(fresh=True)
            if not any((row.get('serial') or row.get('sn'))==serial for row in rows):
                raise ValueError('所选设备暂不可见，未检查其它设备 / Selected device is unavailable; no other device was checked')
            # The service repeats freshness and reserves the shared gate before
            # its exact-SN read. Discovery alone never authorizes an upgrade.
            return self.firmware.start_check(serial)
        finally:workflow.release()

    def start_firmware_package_upgrade(self, serial, package_token, confirmed):
        """Fresh device identification occurs only when opening installation."""
        if confirmed is not True:raise ValueError('Explicitly open the official installation')
        catalog = self.firmware_catalog
        workflow = self.controller.calibration_handover.workflow_lock
        if not workflow.acquire(blocking=False):raise ValueError('A device task is switching')
        transfer = None
        try:
            if getattr(self.controller, 'desktop_closing', False):raise ValueError('Workbench is closing')
            # A leftover package token must not stop the viewer when the
            # selected CLI only supports the online workflow.
            from firmware_service import uses_firmware_commands
            if uses_firmware_commands(self.firmware.cli_identity()):
                raise ValueError('本地固件包请使用 CLI 2026.11.23 / Local firmware packages require CLI 2026.11.23')
            transfer = catalog.begin_transfer(package_token, serial)
            catalog.guard()
            viewer = self.controller.official_viz
            status = viewer.snapshot()
            if status.get('active') is True:
                reported = status.get('reported_device') or {}
                if (reported.get('sn') or reported.get('serial')) == serial:
                    token = status.get('session_id')
                    if not isinstance(token, str) or re.fullmatch('[a-f0-9]{32}', token) is None:
                        raise ValueError('Official preview ownership is unverified')
                    from cli_coordination import gate
                    with gate(viewer.folder):
                        viewer.connection_record(serial, token, require_glove=True)
                        self.firmware_preview_idle(token)
                        catalog.validate_transfer(transfer, serial)
                        catalog.guard()
                    viewer.stop_owned(serial, token, require_glove=True)
            catalog.validate_transfer(transfer, serial)
            catalog.guard()
            self.controller.official_cli.idle_check()
            rows = self.controller.calibration_devices()
            if not any((r.get('serial') or r.get('sn')) == serial for r in rows):
                rows = self.controller.calibration_devices(fresh=True)
            if not any((r.get('serial') or r.get('sn')) == serial for r in rows):
                raise ValueError('所选设备暂不可见 / Selected device is unavailable')
            catalog.validate_transfer(transfer, serial)
            catalog.guard()
            return self.firmware.start_file_upgrade(serial, transfer, confirmed=confirmed)
        finally:
            if transfer is not None:catalog.finish_transfer(transfer)
            workflow.release()

    def check_connect_version(self,serial):
        """A bounded read in an explicit connection, never a mandatory update.

        It precedes the Viewer opening its SDK handle. Offline reads may be
        skipped only after their child has certainly ended and released its
        lease. An uncertain exit never permits a competing device connection.
        """
        if not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial):return
        # Glove firmware metadata has its own manual HTTPS route. Opening a
        # view/teleoperation session must not open a second device handle or
        # wait for a catalog whose availability is unrelated to connection.
        if re.fullmatch(r'WG1[JK][A-Z0-9]{12}', serial):return
        from bridge_config import load_config
        from official_device_discovery import use_native
        if not use_native(load_config()):return
        from native_cli import resolve
        try:resolve()
        except (OSError,ValueError):return  # Existing connection prepares CLI.
        service=self.firmware;state=service.snapshot();report=state.get('notification') or {}
        if report.get('serial')==serial and type(state.get('checked_at')) in (int,float) and 0<=time.time()-state['checked_at']<24*3600:return
        from cli_coordination import reservation
        if reservation(self.firmware_transport.folder):return  # Original gate explains its current owner.
        started=time.monotonic()
        try:service.start_check(serial,notification_only=True)
        except Exception:
            if service.snapshot().get('locked'):raise
            return
        thread=service.thread
        if thread:thread.join(max(0.,3.-(time.monotonic()-started)))
        if service.snapshot().get('busy') and not service.cancel_notification_check(timeout=2):
            raise ValueError('版本检查退出尚未确认，未打开另一会话 / Version check exit is unconfirmed; no competing session was opened')
        if service.snapshot().get('locked'):raise ValueError('版本检查退出尚未确认 / Version check exit is unconfirmed')

    def maintenance_action(self,command):
        name=command.get('name')
        # SDKMaintenance.start does not hold the connection workflow lock.
        # Serialize its device-affecting dispatch with Viewer-to-firmware
        # handover, before either side changes ownership or stops a Viewer.
        workflow = None
        if name in {'firmware_check','firmware_upgrade','firmware_package_upgrade','firmware_recovery_check',
                    'firmware_plan_check','firmware_guided_upgrade','firmware_rollback',
                    'sdk_update_prepare','sdk_update_recover'}:
            workflow = self.controller.calibration_handover.workflow_lock
            if not workflow.acquire(blocking=False):raise ValueError('A device task is switching')
        try:return self._priority_maintenance_action(command)
        finally:
            if workflow is not None:workflow.release()

    def _priority_maintenance_action(self,command):
        name=command.get('name')
        if (name != 'firmware_terminal_input' and getattr(self.controller, 'desktop_closing', False)):
            raise ValueError('Workbench is closing')
        if name in {'firmware_check','firmware_upgrade','firmware_package_upgrade','firmware_recovery_check',
                    'firmware_plan_check','firmware_guided_upgrade','firmware_rollback',
                    'sdk_release_check','sdk_update_prepare','sdk_update_recover'}:
            # The operator's request yields our read-only discovery first.
            # No Viewer, calibration, teleoperation or firmware write is stopped.
            with self.controller.official_viz.discovery_priority():
                monitor=getattr(self,'_update_notifications',None)
                if monitor is not None and not monitor.give_user_priority():
                    raise ValueError('版本检查退出尚未确认 / Version-check process exit is unconfirmed')
                return self._maintenance_action(command)
        return self._maintenance_action(command)

    def _firmware_plan_action(self,command):
        """One device at a time. Neither a plan nor a queue can send a terminal answer."""
        name=command['name']
        keys={'name','serial','firmware_session','expected_generation','device_type'}
        if name!='firmware_rollback':keys.add('request_id')
        if name=='firmware_guided_upgrade':keys.add('preview_token')
        serial=command.get('serial')
        generation=command.get('expected_generation')
        expected=command.get('device_type')
        if (set(command)!=keys or not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',serial)
                or type(generation) is not int or generation<0 or expected not in ('wuji_glove','wuji_hand_2')
                or any(not isinstance(command[k],str) or not re.fullmatch('[0-9a-f]{32}',command[k])
                       for k in keys & {'firmware_session','request_id'})):
            raise ValueError('Invalid firmware request')
        def current():
            value=self.maintenance_snapshot()
            if (value.get('firmware_session')!=command['firmware_session'] or value.get('operation_generation')!=generation
                    or value.get('supported') is not True or value.get('online_firmware_only') is not True
                    or any(value.get(key) for key in ('busy','locked','recovery_required'))
                    or (value.get('viewer') or {}).get('active') or (value.get('official_catalog') or {}).get('busy')
                    or getattr(self.controller,'desktop_closing',False)):
                raise ValueError('设备或会话已变化，请重新检查 / Firmware session changed. Check again.')
            return value
        def matches(row):
            return ((row.get('serial') or row.get('sn'))==serial and row.get('sn',serial)==serial
                and (row.get('kind')=='glove' if expected=='wuji_glove'
                     else row.get('kind')=='hand' and row.get('generation')=='hand2'))
        state=current()
        if name=='firmware_plan_check':
            self.controller.official_cli.idle_check()
            rows=self.controller.calibration_devices()
            if not any(r.get('serial')==serial for r in rows):rows=self.controller.calibration_devices(fresh=True)
            candidates=[r for r in rows if r.get('serial')==serial]
            if len(candidates)!=1:raise ValueError('Device unavailable or ambiguous')
            row=candidates[0]
            if (not matches(row) or row.get('kind_source')!='device' or row.get('selectable') is not True
                    or any(row.get(k) for k in ('conflict','stale','address_conflicts','in_use'))):
                raise ValueError('无法核对设备身份 / Cannot verify device identity')
            current()
            self.firmware.start_check(serial,request_id=command['request_id'])
        elif not matches(state.get('device') or {}):
            raise ValueError('Firmware target changed')
        elif name=='firmware_rollback':
            if expected!='wuji_hand_2' or state.get('can_rollback') is not True:raise ValueError('Rollback unavailable')
            self.firmware.start_rollback(serial,expected_generation=generation)
        else:
            preview=state.get('preview') or {}
            token=command['preview_token']
            if (state.get('can_guided_upgrade') is not True or state.get('request_id')!=command['request_id']
                    or preview.get('sn')!=serial or not isinstance(token,str) or not 0<len(token)<=256
                    or preview.get('token')!=token):
                raise ValueError('Firmware plan expired. Check again.')
            self.firmware.start_guided_upgrade(token,serial=serial)
        return dict(device_maintenance=self.maintenance_snapshot())

    def _maintenance_action(self,command):
        name=command.get('name')
        if name in {'firmware_plan_check','firmware_guided_upgrade','firmware_rollback'}:
            return self._firmware_plan_action(command)
        if name in {'sdk_release_check','sdk_update_prepare'} and set(command)=={'name'}:
            return dict(sdk_maintenance=self.sdk_maintenance.start('check' if name=='sdk_release_check' else 'update'))
        if name=='sdk_update_recover' and set(command)=={'name'}:
            return dict(sdk_maintenance=self.sdk_maintenance.recover())
        if name=='firmware_catalog_check' and set(command)=={'name','serial'}:
            self.firmware_catalog.start_check(command['serial'])
            return dict(device_maintenance=self.maintenance_snapshot())
        if name=='firmware_package_prepare' and set(command)=={'name','serial','catalog_token'}:
            self.firmware_catalog.start_prepare(command['serial'], command['catalog_token'])
            return dict(device_maintenance=self.maintenance_snapshot())
        if name=='firmware_package_upgrade' and set(command)=={'name','serial','package_token','confirmed'}:
            self.start_firmware_package_upgrade(command['serial'], command['package_token'], command['confirmed'])
            return dict(device_maintenance=self.maintenance_snapshot())
        if name=='firmware_check' and set(command)=={'name','serial','viewer_token'}:
            self.firmware_check_from_viewer(command['serial'],command['viewer_token'])
        elif name=='firmware_check' and set(command)=={'name','serial'}:
            self.start_firmware_check(command['serial'])
        elif name=='firmware_upgrade' and set(command)=={'name','preview_token','confirmed'}:
            self.firmware.start_upgrade(command['preview_token'],confirmed=command['confirmed'])
        elif name=='firmware_terminal_input':
            return self.firmware_transport.terminal_input(command)
        elif name=='firmware_recovery_check' and set(command)=={'name'}:
            self.firmware.verify_recovery()
        else:raise ValueError('Unsupported device maintenance request')
        return dict(device_maintenance=self.maintenance_snapshot())

    @property
    def sdk_maintenance(self):
        with self.controller.lock:
            if not hasattr(self,'_sdk_maintenance'):
                from sdk_maintenance import SDKMaintenance
                from bridge_config import load_config
                host=self.firmware_transport
                self._sdk_maintenance=SDKMaintenance(acquire=host.acquire,release=host.release,
                    idle=self.controller.official_cli.idle_check,config=load_config,folder=host.folder)
                from cli_coordination import reservation
                marker=reservation(host.folder)
                if marker.get('kind')=='sdk_update':self._sdk_maintenance.restore_unknown(marker)
            return self._sdk_maintenance

    @property
    def update_notifications(self):
        with self.controller.lock:
            if not hasattr(self,'_update_notifications'):
                from update_notifications import UpdateNotifications
                def states():
                    rows=[self.controller.snapshot()]
                    if hasattr(self,'_fleet'):
                        rows.extend(row['state'] for row in self._fleet.inventory_snapshots() if row.get('state'))
                    return rows
                self._update_notifications=UpdateNotifications(states=states,
                    app=lambda:self.updates,cli=lambda:self.controller.official_cli,
                    sdk=lambda:self.sdk_maintenance,firmware=lambda:self.firmware,
                    devices=self.controller.calibration_devices,idle=lambda:self.controller.official_cli.idle_check())
                self.controller.version_observer=self._update_notifications.observe
                self.controller.version_check_priority=self._update_notifications.give_user_priority
                self.controller.connection_version_check=self.check_connect_version
            return self._update_notifications

    def configure_official_cli(self,startup=True):
        def check_workspaces(check,allow_local_viewer=None,allow_local_device=None,exclude_workspace=None,allow_local_scan=None):
            from managed_runtime import status as runtime_status
            if runtime_status().get('busy'):raise ValueError('Wait for control environment installation')
            if getattr(self.controller,'desktop_closing',False):raise ValueError('Workbench is closing')
            def one(state,doctor,local=False):
                checked=state
                local_switch=getattr(self.controller,'connection_switch',None)
                if local and local_switch is not None and local_switch.internal:
                    checked=copy.deepcopy(state);checked['connection_switch']={}
                    if allow_local_device is not None:
                        from connection_switch import owner
                        if owner(state)!=allow_local_device:raise ValueError('Device owner changed before preflight')
                        checked.update(connection='disconnected',glove={'busy':False},hardware={'active':False},
                            recording={'active':False},unconfirmed_devices=[],program={'active':False})
                check(checked,doctor)
                transition=state.get('calibration_connection') or {}
                if transition.get('busy') and not (local and self.controller.calibration_handover.internal):
                    raise ValueError('另一个工作区正在切换设备任务 / Another workspace is switching device tasks')
                teleoperation=state.get('teleoperation_connection') or {}
                local_teleop=getattr(self.controller,'teleoperation_handover',None)
                if teleoperation.get('busy') and not (local and local_teleop is not None and local_teleop.internal):
                    raise ValueError('另一个工作区正在切换遥操作任务 / Another workspace is switching teleoperation tasks')
                switch=state.get('connection_switch') or {}
                local_switch=getattr(self.controller,'connection_switch',None)
                if switch.get('busy') and not (local and local_switch is not None and local_switch.internal):
                    raise ValueError('另一个工作区正在切换设备 / Another workspace is switching devices')
                continuation=state.get('calibrated_teleoperation') or {}
                local_continuation=getattr(self.controller,'calibrated_teleoperation',None)
                if continuation.get('busy') and not (local and local_continuation is not None and local_continuation.internal):
                    raise ValueError('另一个工作区正在接续标定任务 / Another workspace is continuing calibration')
                if (state.get('calibration') or {}).get('cleanup_required') is True:
                    raise ValueError('标定退出尚未确认，请先核对原会话 / Calibration cleanup is unconfirmed; review its owning session')
                viewer=state.get('official_viz') or {}
                owned=viewer.get('active') or viewer.get('busy') or viewer.get('scanning') or viewer.get('session_id') or viewer.get('phase') in ('starting','running','stopping')
                if owned and not (local and allow_local_viewer and viewer.get('session_id')==allow_local_viewer
                                  and viewer.get('active') is True and viewer.get('phase')=='running') and not (
                        local and allow_local_scan and __import__('desktop_tools').owned_update_scan(self.controller)==allow_local_scan):
                    raise ValueError('请先结束原版画面会话 / Finish the original Viewer session first')
            one(self.controller.snapshot(),self.controller.doctor.snapshot(),True)
            if self.controller.official_tools.snapshot()['check']['busy']:raise ValueError('Wait for official software checks')
            if hasattr(self,'_fleet'):
                with self.fleet.lock:records=list(self.fleet.children.values())
                for row in records:
                    if exclude_workspace is not None and row.get('id')==exclude_workspace:continue
                    try:one(self.fleet.get(row,'/api/state'),self.fleet.get(row,'/api/doctor'))
                    except OSError:raise ValueError('无法确认另一个工作区状态 / Another workspace state is unavailable') from None
        def all_idle():
            from studio_component import require_idle
            handover=self.controller.calibration_handover
            teleoperation=getattr(self.controller,'teleoperation_handover',None)
            switch=getattr(self.controller,'connection_switch',None)
            token=handover.viewer_token if handover.internal else teleoperation.viewer_token if teleoperation is not None and teleoperation.internal else switch.viewer_token if switch is not None and switch.internal else None
            check_workspaces(require_idle,token)
        def scan_idle():
            from bridge_config import load_config
            from official_device_discovery import use_host_cli
            from discovery_guard import require_discovery_idle
            if use_host_cli(load_config()):check_workspaces(require_discovery_idle)
            else:all_idle()
        self.controller.official_cli.idle_check=all_idle
        self.software_update_idle=lambda token:check_workspaces(__import__('studio_component').require_idle,allow_local_scan=token)
        self.switch_siblings_idle=lambda ident:check_workspaces(__import__('studio_component').require_idle,exclude_workspace=ident)
        self.controller.official_viz.idle_check=all_idle
        self.controller.official_viz.scan_check=scan_idle
        def sdk_hand_scan_check():
            from cli_coordination import reservation
            from official_device_discovery import sdk_preview_scan_allowed
            from studio_component import require_idle
            if reservation(self.controller.official_viz.folder):raise ValueError('An official CLI session is active')
            def check(state,doctor):
                if state.get('csrf')==self.controller.csrf:
                    if not sdk_preview_scan_allowed(state):raise ValueError('Fresh unpaired SDK preview is required for hand discovery')
                    state={**state,'glove':{**state['glove'],'busy':False}}
                require_idle(state,doctor)
            check_workspaces(check)
        self.controller.sdk_hand_scan_check=sdk_hand_scan_check
        def recover_discovery_routes(config,cancelled,token,revision,retry_network,rows=None):
            from bridge_config import load_config
            from official_device_discovery import use_native,DiscoveryDeferred,DiscoveryCleanupUnconfirmed
            from studio_component import lease_state,require_idle
            from device_network import recover_dock_routes
            if not use_native(config):return None
            from windows_ethernet import TOPOLOGY
            links=TOPOLOGY.links()
            if not links or not any(link[2]==1 for link in links):return None
            viewer=self.controller.official_viz
            # The transaction can add its own address. Full topology still
            # invalidates the inventory scan once the transaction exits.
            def repair_cancelled():
                return (viewer is not self.controller.official_viz or viewer.scan_token!=token
                        or viewer.scan_cancel.is_set() or TOPOLOGY.links()!=links)
            def check():
                if repair_cancelled() or config!=load_config():raise DiscoveryDeferred('Device network recovery scope changed')
                if lease_state().get('reserved'):raise ValueError('Official Studio owns the device network')
                def idle(state,doctor):
                    require_idle(state,doctor)
                    if any((state.get('official_studio') or {}).get(key) for key in ('active','busy','reserved')):
                        raise ValueError('Official Studio owns the device network')
                check_workspaces(idle,allow_local_scan=token)
            try:
                if rows is None:
                    return recover_dock_routes(viewer.folder,token,revision,repair_cancelled,check,
                                               retry=retry_network,link_scope=links)
                from device_network import recover_observed_routes
                if cancelled() or repair_cancelled():raise DiscoveryDeferred('Device network recovery scope changed')
                notice=recover_observed_routes(viewer.folder,token,revision,repair_cancelled,check,rows,
                                               retry=retry_network,link_scope=links)
            except (DiscoveryDeferred,DiscoveryCleanupUnconfirmed):
                raise
            except (OSError, ValueError, RuntimeError):
                notice='暂时无法核对专用网卡路由 / Could not verify the dedicated device routes'
            if repair_cancelled():raise DiscoveryDeferred('Device network recovery scope changed')
            return notice
        self.controller.official_viz.before_discovery=recover_discovery_routes
        self.controller.official_viz.after_discovery=recover_discovery_routes
        def supplement_scan(config,cancelled,token,*,allow_host=False):
            from bridge_config import load_config
            from official_device_discovery import sdk_devices,use_native,DiscoveryDeferred
            from studio_component import require_idle
            from task_sessions import context_digest
            if not use_native(config):return None
            self.controller.teleoperation_handover._runtime()
            def current():
                if cancelled() or config!=load_config():raise DiscoveryDeferred('Discovery controller configuration changed')
                check_workspaces(require_idle,allow_local_scan=token)
                return context_digest(self.controller.snapshot())
            expected=current()
            import windows_sdk_discovery as host
            def check_owner():
                if current()!=expected:raise DiscoveryDeferred('Discovery workspace owner changed')
            result=None
            # On deep scans keep both observations, with their original clocks.
            # Start the second reader only once the controller has fully exited.
            if not allow_host:
                result=sdk_devices(self.controller.factory,cancelled=cancelled)
                check_owner()
            if host.available():
                try:
                    native=host.scan(cancelled,token)
                    if result is None:result=dict(native,backend='windows')
                    else:result=dict(result,host_observation=native)
                except host.WindowsSDKUnavailable:
                    # Only a confirmed closed worker permits a fallback.
                    check_owner()
                    self.controller.teleoperation_handover._runtime()
            if result is None:
                result=sdk_devices(self.controller.factory,cancelled=cancelled)
            check_owner()
            return result
        self.controller.official_viz.supplement_scan=supplement_scan
        from functools import partial
        self.controller.official_viz.host_supplement_scan=partial(supplement_scan,allow_host=True)
        self.controller.calibration.device_provider=self.controller.calibration_devices
        def calibration_idle():
            from cli_coordination import reservation
            if reservation(self.controller.official_viz.folder):
                raise ValueError('官方 CLI 会话正在运行；用户档案暂不刷新 / Official CLI session active; user profiles have not been refreshed')
            all_idle()
        self.controller.calibration.metadata_check=calibration_idle
        self.controller.calibration_handover.idle_check=all_idle
        def firmware_preview_idle(token):
            from studio_component import require_idle
            check_workspaces(require_idle,token)
        self.firmware_preview_idle=firmware_preview_idle
        if hasattr(self.controller,'teleoperation_handover'):self.controller.teleoperation_handover.idle_check=all_idle
        if hasattr(self.controller,'connection_switch'):self.controller.connection_switch.idle_check=all_idle
        if hasattr(self.controller,'connection_switch'):
            def switch_preflight(source):
                from studio_component import require_idle
                token=source['session'] if source and source['mode']=='official' else None
                check_workspaces(require_idle,token,source)
            self.controller.connection_switch.preflight_check=switch_preflight
        if hasattr(self.controller,'calibrated_teleoperation'):self.controller.calibrated_teleoperation.idle_check=all_idle
        def profile_read_idle():
            # Native user list/show reads local SDK files, not a device. A
            # discovery/calibration reservation must not require a connected
            # Viewer or turn a harmless metadata refresh into a device task.
            # Mutations/start/handover retain calibration_idle/all_idle above.
            from managed_runtime import status as runtime_status
            if runtime_status().get('busy'):raise ValueError('Wait for control environment installation')
            if getattr(self.controller,'desktop_closing',False):raise ValueError('Workbench is closing')
            if self.controller.official_tools.snapshot()['check']['busy']:raise ValueError('Wait for official software checks')
        self.controller.calibration.profile_read_check=profile_read_idle
        self.controller.inventory_observer=lambda:self.fleet.inventory_snapshots() if hasattr(self,'_fleet') else []
        if startup:
            self.controller.official_cli.startup()
            self.update_notifications.startup()

    @property
    def updates(self):
        with self.controller.lock:
            if not hasattr(self,'_workbench_updates'):
                from workbench_update import WorkbenchUpdate
                from runtime_paths import EDITION
                def update_idle():
                    self.controller.official_cli.idle_check()
                    catalog = getattr(self, '_firmware_catalog', None)
                    if catalog is not None and catalog.snapshot().get('busy'):
                        raise ValueError('请等待官方固件包准备结束 / Wait for official firmware package preparation')
                def update_available():
                    # Availability is a pure status check; GET must not cancel
                    # discovery, and a known scan never grants install authority.
                    from cli_coordination import reservation
                    from desktop_tools import owned_update_scan
                    token=owned_update_scan(self.controller)
                    marker=reservation()
                    if marker and (not token or marker.get('token')!=token or marker.get('kind')!='scan'):
                        raise ValueError('Finish the official CLI session before updating')
                    if token:self.software_update_idle(token)
                    else:self.controller.official_cli.idle_check()
                    catalog=getattr(self,'_firmware_catalog',None)
                    if catalog is not None and catalog.snapshot().get('busy'):raise ValueError('Wait for official firmware package preparation')
                from desktop_tools import update_discovery_priority
                from contextlib import contextmanager
                @contextmanager
                def update_start_scope():
                    with self.controller.lock:
                        if getattr(self.controller,'desktop_closing',False):raise ValueError('Workbench is closing')
                        yield
                self._workbench_updates=WorkbenchUpdate(DATA,EDITION,
                    idle_check=update_idle,desktop=lambda:getattr(self,'desktop',None),availability_check=update_available,
                    priority=lambda **kw:update_discovery_priority(self.controller,**kw),start_scope=update_start_scope)
            return self._workbench_updates

    @property
    def studio(self):
        def all_idle():
            from studio_component import require_idle
            require_idle(self.controller.snapshot(),self.controller.doctor.snapshot())
            if hasattr(self,'_fleet'):
                with self.fleet.lock:records=list(self.fleet.children.values())
                for row in records:
                    try:require_idle(self.fleet.get(row,'/api/state'),self.fleet.get(row,'/api/doctor'))
                    except OSError:raise ValueError('无法确认其他工作区状态，请先结束其会话 / Another workspace state is unavailable') from None
        self.controller.studio.idle_check=all_idle
        return self.controller.studio

    @property
    def workspaces(self):
        # Lazy construction can race first polling and first button request.
        with self.controller.lock:
            if not hasattr(self,'_workspaces'):
                from workspace_groups import WorkspaceGroups
                self._workspaces=WorkspaceGroups(self.fleet,self.controller,DATA)
            return self._workspaces

    @property
    def tasks(self):
        with self.controller.lock:
            if not hasattr(self,'_tasks'):
                from task_groups import TaskWorkspaces
                self._tasks=TaskWorkspaces(self)
            return self._tasks

    @property
    def fleet(self):
        with self.controller.lock:
            if not hasattr(self,'_fleet'):
                from device_fleet import DeviceFleet
                self._fleet=DeviceFleet(DATA,RESOURCE,f'http://127.0.0.1:{self.server_address[1]}')
            return self._fleet

    def server_bind(self):
        if sys.platform == 'win32':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self):
        camera=getattr(self,'_vision',None)
        if camera:camera.shutdown()
        monitor=getattr(self,'_update_notifications',None)
        if monitor:monitor.close()
        super().server_close()


def main():
    server = ConsoleHTTPServer(('127.0.0.1', PORT), Handler)
    server.controller = Controller()
    server.pose = PoseView(server.controller)
    server.configure_official_cli()
    try:
        server.serve_forever()
    finally:
        try:
            if hasattr(server,'_fleet'):server._fleet.close()
        finally:
            server.controller.action(dict(name='disconnect'))
            server.server_close()


if __name__ == '__main__':
    main()

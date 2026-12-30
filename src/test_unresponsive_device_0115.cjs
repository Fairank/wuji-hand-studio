/* Render both panels against synthetic snapshots. No live clocks, services or devices. */
'use strict';
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm');
const test=require('node:test'), assert=require('node:assert/strict');
const device={sn:'G-TEST',kind:'glove',generation:'glove1',source:'official_cli',official_available:true,selectable:true};
function fixture(moduleName,snapshot,lang='zh'){
  const nodes=[],reads=[];
  function node(){
    const el={nodeType:1,dataset:{},classList:{add(){},toggle(){}},textContent:'',value:'',
      setAttribute(){},removeAttribute(){},append(){},after(){},prepend(){},replaceChildren(){},insertBefore(){},
      closest(){return {};},addEventListener(type,fn){this['on'+type]=fn;},querySelector:query};
    nodes.push(el);return el;
  }
  const get=id=>nodes.find(el=>el.id===id);
  function query(key){return get(key.slice(1))||Object.assign(node(),{id:key.slice(1)});}
  const document={hidden:true,createElement:node,querySelector:query,getElementById:get,body:node(),documentElement:node(),addEventListener(){}};
  const window={addEventListener(){},dispatchEvent(){},WujiDeviceInventory:{selection:()=>device},
    WujiLocale:{lang,notice:value=>value?.split(' / ')[lang==='en'?1:0]||value||''},
    HandWorkbenchSheet:{create:()=>({element:node(),body:node(),trigger:node(),open(){this.element.open=true;},setLabels(){}})}};
  window.parent=window;
  const fetch=async(url,options)=>{reads.push([url,options?.method||'GET']);return {ok:true,json:async()=>snapshot};};
  class Observer{observe(){}}
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web',moduleName+'.js'),'utf8'),{
    window,document,fetch,AbortSignal,URLSearchParams,location:{search:''},setInterval(){},setTimeout(){},clearTimeout(){},
    MutationObserver:Observer,ResizeObserver:Observer,CustomEvent:class {},Option:class {}
  });
  return {window,get,node,reads};
}
test('Viewer Teleoperation opens only the verified current session, with no switch fallback',async()=>{
  const session='a'.repeat(32),owner={mode:'official',kind:'glove',serial:device.sn,session};
  const s={active:true,supported:true,devices:[device],device,session_id:session,phase:'running'};
  const {window,node,get}=fixture('official_viz',s),calls=[];
  window.WujiDeviceUse={current:()=>owner,open:async(...args)=>calls.push(args)};
  window.WujiConnectionSwitch={busy:()=>false,run:async()=>calls.push('switch')};
  const panel=window.WujiOfficialViz.mount(node());await panel.refresh();
  const button=get('ov-teleoperation');
  assert.equal(button.textContent,'前往遥操作');assert.equal(button.disabled,false);
  button.onclick();assert.equal(calls[0][0],'teleoperation');assert.equal(calls[0][2].viewOwner.session,session);
  owner.session='c'.repeat(32);button.onclick();
  delete window.WujiDeviceUse;button.onclick();assert.equal(calls.length,1);
});
test('a released Viewer timeout leaves selection, scan and explicit retry available',async()=>{
  const viewer_error='设备接入超时。请重新查找设备，再检查固件。未确认前请勿刷写。 / Device connection timed out. Find devices again and check firmware. Do not flash without confirmation.';
  const s={active:false,supported:true,devices:[device],can_start:true,phase:'error',error:null,viewer_error};
  const {window,get,node,reads}=fixture('official_viz',s);
  const panel=window.WujiOfficialViz.mount(node());
  await panel.refresh();panel.selectDevice(device.sn);
  assert.equal(get('ov-error').textContent,viewer_error.split(' / ')[0]);
  assert.equal(panel.selection().serial,device.sn);
  for(const id of ['ov-scan','ov-device','ov-start'])assert.equal(get(id).disabled,false);
  panel.setTask('calibration');assert.equal(get('ov-error').textContent,'');
  panel.setTask('view');s.reserved=true;await panel.refresh();assert.equal(get('ov-error').textContent,'');
  s.reserved=false;s.error='先处理已有会话 / Existing session';await panel.refresh();
  assert.equal(get('ov-error').textContent,'先处理已有会话');
  s.error=null;s.phase='idle';await panel.refresh();assert.equal(get('ov-error').textContent,'');
  assert.ok(reads.every(([url,method])=>url.startsWith('/api/official-viz?')&&method==='GET'));
});
const failure={code:4,kind:'unavailable',reason:'no_response',message:'Transport error: IO error: 网络不可达 (os error 10051)',hint:'Check device'};
function report(overrides={}){
  const row={sn:device.sn,device_type:'wuji_glove',current_version:null,latest_version:null,status:'unreachable',error:failure,...overrides};
  return JSON.stringify({devices:[row],next_command:null,error:failure},null,2);
}
async function maintenance(stdout,overrides={},lang){
  const state={busy:false,supported:true,online_firmware_only:true,device,operation:'check',phase:'check_failed',
    error:stdout.slice(0,800),check_report:{returncode:4,stdout,stderr:''},...overrides};
  const {window,get,reads}=fixture('device_maintenance',state,lang);
  const panel=window.WujiDeviceMaintenance;
  await panel.refresh();assert.equal(panel.open(),true);await panel.refresh();
  assert.ok(reads.every(([url,method])=>url==='/api/device-maintenance'&&method==='GET'));
  assert.ok(get('dm-records').textContent.includes(stdout));
  assert.doesNotMatch(get('dm-start').textContent,/打开官方升级|Open official update/);
  return get('dm-status').textContent;
}
test('official unreachable check explains the failure without starting an update',async()=>{
  assert.match(await maintenance(report()),/设备未响应.*暂勿刷写/);
  assert.match(await maintenance(report({extra:'x'.repeat(900)})),/设备未响应/);
  assert.match(await maintenance(JSON.stringify({error:failure}),{error:failure.message}),/设备未响应/);
  assert.match(await maintenance(report(),{},'en'),/device did not respond.*Do not flash/i);
});
test('do not replace identity, unrelated, malformed or prior errors with a timeout',async()=>{
  assert.match(await maintenance(report(),{error:'Unverified firmware report for the selected device'}),/未能核对所选设备/);
  for(const raw of [report({sn:'OTHER'}),report({device_type:'wuji_hand'}),report({status:'failed'}),report().slice(0,-1),'no_response']){
    assert.doesNotMatch(await maintenance(raw),/设备未响应/);
  }
  assert.doesNotMatch(await maintenance(report(),{operation:'upgrade',phase:'failed'}),/设备未响应/);
});

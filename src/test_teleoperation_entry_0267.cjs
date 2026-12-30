/* Production entry rendering and exact calibration classification; no SDK/network. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),{test}=require('node:test'),assert=require('node:assert/strict');
const workflows=fs.readFileSync(path.join(__dirname,'web/device_workflows.js'),'utf8'),glove=fs.readFileSync(path.join(__dirname,'web/glove.js'),'utf8');
function fn(source,name){const begin=source.indexOf(' function '+name+'(');assert(begin>=0,'Production function '+name+' must exist');let depth=0,start=source.indexOf('{',begin);for(let end=start;end<source.length;end++){if(source[end]==='{')depth++;else if(source[end]==='}'&&!--depth)return source.slice(begin,end+1);}throw Error('Unclosed production function');}
function missing(message){const c={};vm.runInNewContext(fn(workflows,'calibrationUnavailable')+'\nthis.result=calibrationUnavailable('+JSON.stringify(message)+');',c);return c.result;}
function entry({selected=null,error='',online=true,pending=false,busy=false,transfer=false,canSwitch=true,calibration={}}={}){
 const button={hidden:false,disabled:false,textContent:''},calls=[],window={WujiDeviceUse:{selected:()=>selected,snapshot:()=>({error}),open:async(...args)=>calls.push(args)}},context={window,state:{connection_switch:{can_switch:canSwitch},calibration},online,pending,$:id=>{assert.equal(id,'glove-start');return button;},t:(zh,en)=>en};
 vm.runInNewContext(fn(glove,'renderSharedStart')+'\n'+fn(glove,'beginSharedTeleoperation')+'\nthis.render=renderSharedStart;this.begin=beginSharedTeleoperation;',context);context.render(busy,transfer);return {button,calls,window,context};
}
test('taking over an active viewer requires a separate click bound to this exact glove session',()=>{
 const e=entry({selected:{kind:'glove',serial:'WG_TEST'}});
 let owner={mode:'official',kind:'glove',serial:'WG_TEST',session:'1'.repeat(32)};
 e.window.WujiDeviceUse.current=()=>owner;
 e.context.state.connection_switch.expected_owner='2'.repeat(64);
 e.context.render(false,false);
 assert.equal(e.button.textContent,'End Viewer and take over');
 assert.equal(e.calls.length,0);
 owner={...owner,session:'3'.repeat(32)};
 e.context.begin();assert.equal(e.calls.length,0);
 e.context.render(false,false);
 e.context.state.connection_switch.expected_owner='4'.repeat(64);
 e.context.begin();assert.equal(e.calls.length,0);
 e.context.render(false,false);e.context.begin();
 assert.deepEqual(JSON.parse(JSON.stringify(e.calls)),[['teleoperation',{kind:'glove',serial:'WG_TEST'},{navigate:false,expectedContext:'4'.repeat(64)}]]);
});
test('SDK optional model-path errors never request recalibration',()=>{for(const message of ['Parameter not set: calibration.hand_model_path','Saved calibration archive changed during verification','Official saved model file metadata is unverified; refresh wearer data','标定资料核对临时文件清理未确认 / Saved calibration readback cleanup is unconfirmed','Calibration continuation identity changed; glove was not opened'])assert.equal(missing(message),false,message);});
test('only the two official saved-model absence cases offer calibration',()=>{for(const message of ['请先选择已标定的命名佩戴者，或进行标定 / Select a calibrated named wearer or calibrate first','这位佩戴者尚无此侧标定，请先标定 / This wearer has no calibration for this side; calibrate first'])assert.equal(missing(message),true,message);});
test('idle without selection presents one explicit shared Choose glove entry',async()=>{const e=entry();assert.equal(e.button.hidden,false);assert.equal(e.button.disabled,false);assert.equal(e.button.textContent,'Choose glove');e.context.begin();await Promise.resolve();assert.deepEqual(JSON.parse(JSON.stringify(e.calls)),[['teleoperation',null,{navigate:false}]]);});
test('selected device starts or explicitly retries through the same coordinator without invented profile fields',async()=>{for(const error of ['', 'Parameter not set: calibration.hand_model_path']){const selected={kind:'glove',serial:'WG_SYNTHETIC_ENTRY'},e=entry({selected,error});assert.equal(e.button.hidden,false);assert.equal(e.button.disabled,false);assert.equal(e.button.textContent,error?'Retry teleoperation':'Start teleoperation');e.context.begin();await Promise.resolve();assert.deepEqual(JSON.parse(JSON.stringify(e.calls)),[['teleoperation',null,{navigate:false}]]);assert.deepEqual(selected,{kind:'glove',serial:'WG_SYNTHETIC_ENTRY'});}});
test('live SDK ownership and a pending transfer suppress duplicate entry',()=>{for(const options of [{busy:true},{transfer:true}]){const e=entry(options);assert.equal(e.button.hidden,true);e.context.begin();assert.equal(e.calls.length,0);}});
test('offline, blocked selected owner, and actual calibration ownership cannot start another workflow',()=>{for(const options of [{online:false},{pending:true},{selected:{sn:'WG_SYNTHETIC_ENTRY'},canSwitch:false},{calibration:{run:{running:true}}},{calibration:{cleanup_required:true}}]){const e=entry(options);assert.equal(e.button.disabled,true,JSON.stringify(options));e.context.begin();assert.equal(e.calls.length,0);}});
test('the explicit entry remains unavailable without the shared coordinator',()=>{const e=entry();delete e.window.WujiDeviceUse;e.context.render(false,false);assert.equal(e.button.hidden,true);e.context.begin();assert.equal(e.calls.length,0);});

test('a second mouse click in one double click cannot restart a just-failed entry; keyboard and first click remain explicit',async()=>{const e=entry({selected:{sn:'WG_SYNTHETIC_ENTRY'}});e.context.begin({detail:2});assert.equal(e.calls.length,0);e.context.begin({detail:1});e.context.begin({detail:0});await Promise.resolve();assert.equal(e.calls.length,2);});

'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),crypto=require('node:crypto');
const file=name=>require('node:fs').readFileSync(require('node:path').join(__dirname,'web',name),'utf8');
const buffer=Buffer.from('synthetic recording data');
const item={id:'a'.repeat(32),device_id:'TEST',mcap:{device_id:'TEST',status:'complete',available:true,file_size:buffer.length,sha256:crypto.createHash('sha256').update(buffer).digest('hex')}};
function recordingScope(){
 const js=file('app.js'),from=js.indexOf('  function recordingKey('),to=js.indexOf('  function reportControls(');
 assert.ok(from>0);
 const requests=[],state={csrf:'current',sessions:[item]},ctx={state,window:{addEventListener(){}},service:true,serviceRevision:0,t:(zh,en)=>en,crypto:crypto.webcrypto,AbortController,AbortSignal,
  fetch:(url,options)=>new Promise(resolve=>requests.push({url,options,resolve:(data=buffer)=>resolve({ok:true,arrayBuffer:async()=>Uint8Array.from(data).buffer})}))};
 vm.runInNewContext(js.slice(from,to),ctx);return {...ctx,ctx,requests};
}
test('recording labels distinguish active, complete but inaccessible, error and unavailable recordings',()=>{
 const f=recordingScope();
 assert.match(f.recordingLabel({status:'recording'}),/recording/i);
 assert.match(f.recordingLabel(item.mcap),/MCAP/);
 assert.match(f.recordingLabel({...item.mcap,available:false}),/unavailable/i);
 assert.match(f.recordingLabel({status:'error',error:'disk'}),/disk/);
 assert.match(f.recordingLabel({status:'unavailable'}),/unavailable/i);
 assert.match(f.recordingLabel({status:'complete',copying:true}),/retrieving/i);
 assert.match(f.recordingLabel({status:'complete',copy_error:true}),/controller/i);
 assert.equal(f.recordingKey({...item,device_id:'other'}),null);
 assert.equal(f.recordingKey({...item,mcap:{...item.mcap,file_size:128*1024*1024+1}}),null);
});
test('recording retrieval is bounded to its service, exact attachment and known content',async()=>{
 for(const change of ['service','identity','corrupt','none']){
  const f=recordingScope(),pending=f.readRecording(item,new AbortController().signal);
  const request=f.requests[0];assert.equal(request.url,'/api/recording?id='+item.id);assert.equal(request.options.headers['X-Console-Token'],'current');
  if(change==='service')f.ctx.serviceRevision++;
  if(change==='identity')f.state.sessions=[{...item,mcap:{...item.mcap,sha256:'0'.repeat(64)}}];
  request.resolve(change==='corrupt'?Buffer.alloc(buffer.length):buffer);
  if(change!=='none')await assert.rejects(pending);else assert.deepEqual(Buffer.from(await pending),buffer);
 }
});

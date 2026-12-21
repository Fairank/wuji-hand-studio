'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const file=name=>fs.readFileSync(path.join(__dirname,'web',name),'utf8');
function lab(){
 const ctx={};
 for (const f of ['offline_traces.js','offline_model.js'])vm.runInNewContext(file(f),ctx);
 return ctx.WujiOffline;
}
test('the lab is opt-in, isolated and has no transport to a real device',()=>{
 const page=file('index.html'),entry=file('workbench_tools.js');
 assert.match(page,/workbench_tools\.js/);assert.doesNotMatch(page,/offline_traces|offline_lab\.html/);
 assert.match(entry,/sandbox.+allow-scripts/);assert.doesNotMatch(entry,/allow-same-origin/);
 assert.match(file('offline_lab.html'),/connect-src 'none'/);
 for(const f of ['offline_lab.js','offline_model.js'])assert.doesNotMatch(file(f),/fetch\(|XMLHttpRequest|WebSocket|postMessage|localStorage|pywebview|\/api\//);
});
test('five traces, separate hand generations and sides, measured radians, no fake 2.3',()=>{
 const m=lab();assert.equal(m.traces.length,5);
 for(const trace of m.traces){
  assert.match(trace.profile,/^hand[12]_(left|right)$/);assert.equal(trace.frames.length,200);
  for(const f of trace.frames){
   assert.equal(f.length,115);assert.ok(f.every(Number.isFinite));
  }
 }
 assert.equal(new Set(m.traces.map(x=>x.profile)).size,4);
});
test('measured overlay requires explicit nid, monotonic host times and finite unambiguous readings',()=>{
 const m=lab();
 const row=(host_s,joints=[{nid:31,position_rad:.25}])=>JSON.stringify({host_s,joints});
 const series=m.parse([row(120),row(120.02),row(120.25)].join('\n'));
 assert.equal(series.size,1);
 assert.equal(m.at(series.get(31),0),.25);
 assert.equal(m.at(series.get(31),.08),null);
 assert.equal(m.at(series.get(31),.3),null);
 for(const values of [[row(1),row(1)],[row(2),row(1)],[row(1),row(2,[])],[row(1),row(2,[{nid:31,position_rad:null}])],[row(1),row(2,[{nid:5,position_rad:1},{nid:5,position_rad:2}])],['{}','{}'],['oops']]){
  assert.throws(()=>m.parse(values.join('\n')));
 }
});
test('health snapshot never combines device identity or reuses a stale firmware result',()=>{
 const ctx={};vm.runInNewContext(file('health_snapshot.js'),ctx);
 const device={sn:'testA',kind:'hand',generation:'hand2',selectable:true,last_seen:56,hardware_revision:'2.3'};
 const inv={devices:[device],ttl_s:5},fw={device,current_version:'3.2.0',phase:'up_to_date',checked_at:58};
 const view=(d=inv,m=fw)=>ctx.WujiHealth.read(d,m,60000);
 assert.equal(view().rows[0].version,'3.2.0');
 for(const bad of [{...device,sn:'testB'},{...device,generation:'hand1'},{...device,kind:'glove'}])assert.equal(view(inv,{...fw,device:bad}).rows[0].version,null);
 for(const bad of [{...device,stale:true},{...device,conflict:true},{...device,last_seen:20}])assert.equal(view({devices:[bad],ttl_s:5}).rows[0].version,null);
 assert.equal(view(inv,{...fw,busy:true}).rows[0].version,null);
 assert.equal(view(inv,{...fw,phase:'failed'}).rows[0].version,null);
});

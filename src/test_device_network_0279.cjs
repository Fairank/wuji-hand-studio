/* Real network-card module. Native reads, DOM and service changes are isolated; configuration is counted, never executed. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),test=require('node:test'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.join(__dirname,'web/device_network.js'),'utf8');
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const flush=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.hidden=false;this.value='';this.textContent='';this.className='';this.dataset={};this.listeners={};this.parentElement=null;this.open=false;}
 append(...items){for(const item of items){item.remove?.();this.children.push(item);item.parentElement=this;}}prepend(...items){for(const item of [...items].reverse()){item.remove?.();this.children.unshift(item);item.parentElement=this;}}
 remove(){if(this.parentElement){this.parentElement.children.splice(this.parentElement.children.indexOf(this),1);this.parentElement=null;}}
 before(node){const p=this.parentElement;node.remove?.();p.children.splice(p.children.indexOf(this),0,node);node.parentElement=p;}
 insertBefore(node,before){node.remove?.();const index=before?this.children.indexOf(before):-1;this.children.splice(index<0?this.children.length:index,0,node);node.parentElement=this;}
 replaceChildren(...items){for(const child of this.children)child.parentElement=null;this.children=[];this.append(...items);}add(item){this.append(item);}get options(){return this.children;}get nextSibling(){const p=this.parentElement;return p?.children[p.children.indexOf(this)+1]||null;}
 setAttribute(name,value){this[name]=value;}addEventListener(type,fn){(this.listeners[type]??=[]).push(fn);}dispatchEvent(e){for(const fn of this.listeners[e.type]||[])fn(e);}getClientRects(){return this.hidden?[]:[{}];}closest(){return null;}
}
function fixture({native=true,mode='ssh'}={}){
 const listeners={},connection=new Element('section'),body=new Element('body'),address=new Element('input'),inventoryRoot=new Element('section'),reads=[],writes=[],fetches=[],sheets=[],state={csrf:'network-service-A',device_profile:{id:'hand2_right',generation:'hand2',side:'right'}};body.dataset.page='home';address.value='';
 const document={body,hidden:false,documentElement:{lang:'zh-CN'},addEventListener:(n,f)=>(listeners['document:'+n]??=[]).push(f),createElement:tag=>new Element(tag),getElementById:id=>id==='device-address'?address:id==='device-inventory'?inventoryRoot:null};
 const window={document,WujiWorkspace:{views:{connection}},WujiConnection:{state:()=>state},addEventListener:(n,f)=>(listeners[n]??=[]).push(f),dispatchEvent:e=>{for(const f of listeners[e.type]||[])f(e);},HandWorkbenchSheet:{create:()=>{const element=new Element('dialog'),sheet={element,body:new Element('div'),open(){element.open=true;},close(){element.open=false;element.dispatchEvent({type:'close'});},setLabels(){}};sheets.push(sheet);return sheet;}}};
 if(native)window.pywebview={api:{network_status:(address,target)=>{const d=deferred();reads.push({address,target,...d});return d.promise;},configure_device_network:async(...args)=>{writes.push(args);return status();}}};
 const ctx={window,document,console,Promise,Date,JSON,Number,Error,setTimeout:(fn,ms)=>ms===1000?(queueMicrotask(fn),-1):setTimeout(fn,ms),clearTimeout,CustomEvent:class{constructor(type,options={}){this.type=type;this.detail=options.detail;}},getComputedStyle:()=>({visibility:'visible'}),fetch:async url=>{fetches.push(url);return {ok:true,json:async()=>({bridge:{mode}})};},Option:class extends Element{constructor(label,value){super('option');this.textContent=label;this.value=value;}}};
 vm.runInNewContext(source,ctx);const emit=(type,detail)=>window.dispatchEvent({type,detail});return {window,document,connection,address,inventoryRoot,reads,writes,fetches,sheets,state,emit,card:connection.children[0],api:window.WujiNetwork};
}
function status(code='subnet_mismatch'){return {code,hardware_connected:false,adapters:[{id:'synthetic-adapter',name:'USB Ethernet',up:true,addresses:['169.254.30.40/16']}],adapter:{id:'synthetic-adapter',name:'USB Ethernet',up:true,addresses:['169.254.30.40/16']},candidates:[{id:'synthetic-adapter',name:'USB Ethernet'}],can_configure:true,setup:{state:'idle'}};}
const finished={devices:[],scanning:false,scan_allowed:true,scanned_at:100,error:null};
const dock = (id,index) => ({id,index,setup_kind:'route',name:'USB Ethernet',up:true,addresses:['192.0.2.'+index+'/24']});
async function showDocks(f,candidates) {
 const pending=f.api.inspect();
 await flush();
 f.reads.at(-1).resolve({...status('multiple_adapters'),target:'192.168.1.111:7447',network_targets:['hand'],adapters:candidates,candidates});
 await pending;
 return {choice:f.card.children.find(item=>item.tagName==='select'),repair:f.card.children.at(-1).children[1]};
}
test('identical dock names are distinguishable by index and IP and no choice is made',async()=>{
 const f=fixture(),{choice,repair}=await showDocks(f,[dock('A',3),dock('B',7)]);
 assert.equal(choice.value,'');assert.equal(repair.disabled,true);
 assert.match(choice.options[1].textContent,/3.*192\.0\.2\.3/);
 assert.match(choice.options[2].textContent,/7.*192\.0\.2\.7/);
 assert.equal(f.writes.length,0);
});
test('removal, index or setup change requires selecting the adapter again',async()=>{
 for(const next of [[dock('B',7)],[dock('A',8),dock('B',7)],[{...dock('A',3),setup_kind:'address'}]]){
  const f=fixture(),{choice,repair}=await showDocks(f,[dock('A',3),dock('B',7)]);
  choice.value='A';choice.onchange();assert.equal(repair.disabled,false);
  await showDocks(f,next);
  assert.equal(choice.value,'');assert.equal(repair.disabled,true);
  await repair.onclick();assert.equal(f.writes.length,0);
 }
});
test('a reordered Windows selection passes the checked index, operation and endpoint only once',async()=>{
 const f=fixture(),{choice,repair}=await showDocks(f,[dock('A',3),dock('B',7)]);
 choice.value='A';choice.onchange();
 await showDocks(f,[dock('B',7),dock('A',3)]);
 assert.equal(choice.value,'A');
 const writing=repair.onclick();await flush();
 assert.deepEqual(f.writes,[['A','','hand',3,'route','192.168.1.111:7447']]);
 await repair.onclick();
 f.reads.at(-1).resolve({...status('subnet_ready'),can_configure:false});await flush();
 f.reads.at(-1).resolve({...status('subnet_ready'),can_configure:false});await writing;
 assert.equal(f.writes.length,1);
});
test('incomplete Windows setup details cannot fall through to a legacy request',async()=>{
 for(const change of [{index:null},{index:0},{setup_kind:null},{setup_kind:'other'}]){
  const f=fixture(),{repair}=await showDocks(f,[{...dock('A',3),...change}]);
  assert.equal(repair.disabled,true);
  await repair.onclick();assert.equal(f.writes.length,0);
 }
 const f=fixture(),pending=f.api.inspect();await flush();
 f.reads[0].resolve(status());await pending;
 assert.equal(f.card.children.at(-1).children[1].disabled,true);
});
test('a network revision invalidates the displayed configuration and a late diagnostic reply',async()=>{
 const f=fixture();f.state.official_viz={network_revision:1};f.emit('console-state',structuredClone(f.state));
 const {choice,repair}=await showDocks(f,[dock('A',3),dock('B',7)]);
 choice.value='B';choice.onchange();
 const old=f.api.inspect();await flush();
 f.state.official_viz.network_revision=2;f.emit('console-state',structuredClone(f.state));
 f.reads[1].resolve(status('subnet_ready'));await old;
 assert.equal(repair.disabled,true);assert.equal(choice.value,'');
 const current=f.api.inspect();await flush();
 f.reads.at(-1).resolve(status('cable_unplugged'));await current;
 assert.match(f.card.children[1].textContent,/未检测到连接/);assert.equal(f.writes.length,0);
});
test('network preparation exposes the actual cable diagnostic on a failed check',async()=>{
 const f=fixture({mode:'wsl'}),pending=f.api.prepare('');
 await flush();f.reads[0].resolve({...status('cable_unplugged'),can_configure:false});
 await assert.rejects(pending,/未检测到连接/);assert.equal(f.writes.length,0);
});
test('existing diagnostics open in one sheet even for SSH; reading never configures and the same manual card remains available',async()=>{const f=fixture();await flush();const first=f.api.inspect();await flush();assert.equal(f.reads.length,1);assert.equal(f.sheets.length,1);assert.equal(f.sheets[0].body.children[0],f.card);f.reads[0].resolve(status());await first;assert.equal(f.card.hidden,false);const select=f.card.children.find(x=>x.tagName==='select'),repair=f.card.children.at(-1).children[1];assert.equal(select.hidden,false);assert.equal(repair.hidden,false);assert.equal(f.writes.length,0);f.sheets[0].close();assert.equal(f.card.parentElement,f.connection);});
test('automatic completed empty discovery deduplicates; pending/nonempty/hidden discoveries perform no read',async()=>{const f=fixture();await flush();await f.api.observe({...finished,scanning:true});await f.api.observe({...finished,devices:[{sn:'SYNTHETIC'}]});f.document.body.dataset.page='glove';await f.api.observe(finished);assert.equal(f.reads.length,0);f.document.body.dataset.page='home';const a=f.api.observe(finished),b=f.api.observe({...finished});await flush();assert.equal(f.reads.length,1);f.reads[0].resolve(status());await Promise.all([a,b]);await f.api.observe({...finished});assert.equal(f.reads.length,1);assert.equal(f.writes.length,0);});
test('offline then fresh service read is not overwritten or unlocked by the old native reply',async()=>{const f=fixture();await flush();const old=f.api.inspect();await flush();f.emit('console-offline');f.state.csrf='network-service-B';f.emit('console-state',structuredClone(f.state));const current=f.api.inspect();await flush();assert.equal(f.reads.length,2);f.reads[0].resolve(status('subnet_ready'));await old;assert.equal(f.card.children.at(-1).children[0].disabled,true);assert(!f.card.children[1].textContent.includes('已就绪'));f.reads[1].resolve(status('cable_unplugged'));await current;assert.match(f.card.children[1].textContent,/未检测到连接/);assert.equal(f.card.children.at(-1).children[0].disabled,false);});
test('closing and reopening retires a pending read and its error cannot replace the retry',async()=>{const f=fixture();await flush();const a=f.api.inspect();await flush();f.sheets[0].close();const b=f.api.inspect();await flush();f.reads[0].reject(Error('old closed error'));await a.catch(()=>{});assert.equal(f.card.children.at(-1).children[0].disabled,true);f.reads[1].resolve(status('subnet_ready'));await b;assert.match(f.card.children[1].textContent,/已就绪/);assert(!f.card.children[1].textContent.includes('old closed'));assert.equal(f.writes.length,0);});
test('profile change retires old read; USB explanation is retained without invented adapter evidence',async()=>{const f=fixture();await flush();const a=f.api.inspect();await flush();f.state.device_profile={id:'hand1_left',generation:'hand1',side:'left'};f.emit('console-state',structuredClone(f.state));const b=f.api.inspect();await flush();f.reads[1].resolve({code:'usb_device',can_configure:false});await b;f.reads[0].resolve(status('subnet_ready'));await a;assert.match(f.card.children[1].textContent,/USB/);assert(!f.card.children[2].textContent.includes('USB Ethernet'));assert.equal(f.writes.length,0);});
test('read failure has an explicit retry and retains its original diagnostic; missing bridge has no fallback',async()=>{const f=fixture();await flush();const a=f.api.inspect();await flush();f.reads[0].reject(Error('synthetic read failure'));await a.catch(()=>{});const diagnostics=f.card.children.find(item=>item.tagName==='details'),raw=diagnostics.children.find(item=>item.tagName==='pre');assert.match(f.card.children[1].textContent,/请重新检查/);assert.equal(f.card.children[1].dataset.tone,'warning');assert.equal(diagnostics.hidden,false);assert.equal(raw.textContent,'synthetic read failure');assert.equal(f.card.children.at(-1).children[0].disabled,false);const b=f.api.inspect();await flush();f.reads[1].resolve(status());await b;assert.equal(raw.hidden,true);assert(!f.card.children[1].textContent.includes('synthetic'));const absent=fixture({native:false});await flush();assert.equal(absent.api.available(),false);assert.equal(await absent.api.inspect(),null);assert.equal(absent.sheets.length,0);assert.equal(absent.fetches.length,0);});
test('pending system approval and denial stay actionable and localized; a read never configures',async()=>{
 const f=fixture(),read=f.api.inspect();
 await flush();
 f.reads[0].resolve({...status(),setup:{state:'pending'}});
 await read;
 assert.equal(f.card.children[1].textContent,'正在配置设备网口。');
 assert.match(f.card.children[2].textContent,/授权/);
 const rejected=f.api.inspect();
 await flush();
 f.reads[1].resolve({...status(),setup:{state:'failed',error:'Synthetic Windows approval was declined'}});
 await rejected;
 f.document.documentElement.lang='en';
 f.emit('wuji-language');
 assert.match(f.card.children[1].textContent,/Adapter setup did not finish/);
 const diagnostics=f.card.children.find(item=>item.tagName==='details');
 assert.match(diagnostics.children.find(item=>item.tagName==='pre').textContent,/Synthetic Windows/);
 assert.equal(diagnostics.children.find(item=>item.tagName==='ul').children.length,1);
 assert.equal(f.writes.length,0);
});
test('only an explicit enabled adapter configuration click invokes the existing native write and rereads its result',async()=>{const f=fixture(),read=f.api.inspect();await flush();const mac={...status(),platform:'macos',target:'192.168.1.110:7447',network_targets:['hand','glove_left','glove_right']};mac.candidates=mac.candidates.map(a=>({...a,index:7,setup_kind:'address'}));f.reads[0].resolve(mac);await read;const select=f.card.children.find(x=>x.tagName==='select'),repair=f.card.children.at(-1).children[1];select.value='synthetic-adapter';select.onchange();assert.equal(repair.disabled,false);const configured=repair.onclick();await flush();assert.equal(f.writes.length,1);assert.deepEqual(f.writes[0],['synthetic-adapter','','hand',7,'address',mac.target]);assert.equal(f.reads.length,2);const duplicate=f.api.inspect();await flush();assert.equal(f.reads.length,2,'Reopening the same check cannot replace a configuration in progress');await repair.onclick();assert.equal(f.writes.length,1);f.reads[1].resolve({...status('subnet_ready'),can_configure:false});await flush();assert.equal(f.reads.length,3);f.reads[2].resolve({...status('subnet_ready'),can_configure:false});await configured;await duplicate;assert.match(f.card.children[1].textContent,/已就绪/);assert.equal(repair.hidden,true);assert.equal(f.writes.length,1);});
test('the first published replacement service retires a read even before an initial console event',async()=>{const f=fixture(),a=f.api.inspect();await flush();f.state.csrf='network-service-B';f.emit('console-state',structuredClone(f.state));assert.equal(f.card.children.at(-1).children[0].disabled,false);const b=f.api.inspect();await flush();f.reads[0].resolve(status('subnet_ready'));await a;assert.equal(f.card.children.at(-1).children[0].disabled,true);f.reads[1].resolve(status('cable_unplugged'));await b;assert.match(f.card.children[1].textContent,/未检测到连接/);});
test('an address edit without a state publication rejects the old read but leaves explicit check retryable',async()=>{const f=fixture(),a=f.api.inspect();await flush();f.address.value='192.168.2.20:7447';f.reads[0].resolve(status('subnet_ready'));await a;assert.equal(f.card.children.at(-1).children[0].disabled,false);assert(!f.card.children[1].textContent.includes('已就绪'));const b=f.api.inspect();await flush();assert.equal(f.reads[1].address,'192.168.2.20:7447');f.reads[1].resolve(status('cable_unplugged'));await b;});
test('a completed first discovery failure without a previous timestamp can check once, but an unstarted scan cannot',async()=>{const f=fixture();await f.api.observe({...finished,scanned_at:null});assert.equal(f.reads.length,0);const failed={...finished,scanned_at:null,error:'Synthetic discovery failed'},a=f.api.observe(failed);await flush();assert.equal(f.reads.length,1);f.reads[0].resolve(status('no_ethernet'));await a;await f.api.observe({...failed});assert.equal(f.reads.length,1);assert.equal(f.writes.length,0);});
test('Windows connection check can configure the other adapter for the selected glove only',async()=>{
 const f=fixture({mode:'wsl'}),first=f.api.inspect();
 await flush();
 const targets=['hand','glove_left','glove_right'];
 f.reads[0].resolve({...status('subnet_ready'),can_configure:false,network_targets:targets});
 await first;
 const target=f.card.children.find(x=>x.id==='device-network-target');
 assert.equal(target?.hidden,false);
 f.address.value='192.168.1.111';
 target.value='glove_right';target.onchange();
 await flush();
 assert.deepEqual([f.reads[1].address,f.reads[1].target],['','glove_right']);
 f.reads[1].resolve({...status('route_required'),network_targets:targets,
  target:'192.168.1.101:50001',candidates:[{id:'glove-ethernet',name:'Glove Ethernet',index:8,setup_kind:'route'}]});
 await flush();
 const choice=f.card.children.find(x=>x.tagName==='select'&&x!==target);
 const repair=f.card.children.at(-1).children[1];
 choice.value='glove-ethernet';choice.onchange();
 assert.equal(f.writes.length,0);
 const configured=repair.onclick();
 await flush();
 assert.deepEqual(f.writes,[['glove-ethernet','','glove_right',8,'route','192.168.1.101:50001']]);
 f.reads[2].resolve({...status('subnet_ready'),can_configure:false,network_targets:targets});
 await flush();
 f.reads[3].resolve({...status('subnet_ready'),can_configure:false,network_targets:targets});
 await configured;
 assert.match(f.card.children[1].textContent,/已就绪/);
 assert.equal(repair.hidden,true);
});

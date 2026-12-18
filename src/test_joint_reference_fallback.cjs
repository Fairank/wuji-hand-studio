const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname,'web','connection_refinement.js'),'utf8');
const tick = () => new Promise(resolve=>setImmediate(resolve));
const catalog = (profile='hand2_left')=>({
  profile, profileLabel:profile,
  items:Array.from({length:20},(_,index)=>({
    index, fingerLabel:'Finger '+Math.floor(index/4), jointLabel:'Joint '+index,
    movement:'Bend', modelName:'joint_'+index, channelLabel:String(index), rangeLabel:'0-90',
    imageUrl:'/api/joint-reference?profile='+profile+'&index='+index
  }))
});

function setup(page='connection'){
  const ids={}, listeners={}, requests=[], rendered=[], elements=[];
  function element(){
    const node={
      value:'', children:[], dataset:{}, classList:{add(){},toggle(){}},
      append(...items){this.children.push(...items);}, prepend(){}, before(){}, after(){},
      setAttribute(){}, removeAttribute(key){delete this[key];}, addEventListener(){}, closest:()=>element(),
      querySelector(key){
        if(key==='.cr-cell-label')return this.children.find(child=>!child.removed&&child.className==='cr-cell-label');
        if(key.startsWith('input['))return null;
        return element();
      },
      querySelectorAll(){return [];},
      remove(){this.removed=true;}
    };
    elements.push(node);
    return node;
  }
  const get=id=>ids[id]??=element(), find=name=>elements.find(node=>node.className===name);
  get('wb-smoothing').parentElement=element();
  const input=element();input.parentElement=element();input.dataset={gridRow:'1',gridColumn:'0'};
  get('wb-retarget-grid').querySelectorAll=()=>[input];
  const document={body:{dataset:{page}},getElementById:get,createElement:element};
  const window={WujiLocale:{lang:'zh'},addEventListener:(name,fn)=>{listeners[name]=fn;},
    JointInspector:{mount:()=>({render(model){
      if(model.items.some(item=>!item.movement))throw new TypeError('missing movement');
      rendered.push(model);
    }})}};
  const fetch=(url,options)=>new Promise(resolve=>requests.push({
    url,options,reply:(body,ok=true)=>resolve({ok,json:async()=>body})
  }));
  vm.runInNewContext(source,{document,window,fetch,AbortSignal,MutationObserver:class{observe(){}}});
  return {window,input,requests,rendered,emit:(name,detail)=>listeners[name]({detail}),
    fallback:find('cr-reference-error'),host:find('cr-inspector')};
}

test('empty or malformed joint catalogs display a fallback and cannot break later polls',async()=>{
  const badImage=catalog(),badMovement=catalog();
  badImage.items[19].imageUrl=badImage.items[0].imageUrl;
  badMovement.items[0].movement='';
  for(const body of [{},null,{...catalog(),items:[]},{...catalog(),items:{}},
    {...catalog(),items:[null,...catalog().items.slice(1)]},catalog('hand1_right'),badImage,badMovement]){
    const {requests,rendered,emit,host,fallback,input}=setup();
    requests[0].reply(body);
    await tick();
    for(let i=0;i<3;i++)emit('console-state',{csrf:'same'});
    assert.equal(requests.length,1);
    assert.equal(rendered.length,0);
    assert.equal(input.title,undefined);
    assert.equal(host.hidden,true);
    assert.equal(fallback.hidden,false);
    assert.match(fallback.textContent,/重试/);
  }
});

test('retry only on a real revisit, then reuse the validated reference',async()=>{
  const {requests,rendered,emit,host,fallback,input}=setup('home');
  emit('console-state',{csrf:'same'});
  assert.equal(requests.length,1);
  emit('workspace-page','connection');
  emit('workspace-page','connection');
  assert.equal(requests.length,1);
  requests[0].reply({},false);await tick();
  emit('workspace-page','connection');
  assert.equal(requests.length,1);
  emit('workspace-page','home');emit('workspace-page','connection');
  requests[1].reply(catalog());await tick();
  assert.equal(rendered.at(-1).selectedIndex,4);
  assert.match(input.title,/Joint 4/);
  assert.equal(host.hidden,false);
  assert.equal(fallback.hidden,true);
  emit('workspace-page','home');emit('workspace-page','connection');
  assert.equal(requests.length,2);
  emit('console-state',{csrf:'same',device_profile:{id:'hand1_right'}});
  assert.equal(input.title,undefined);
  assert.equal(host.hidden,true);
  requests[2].reply({});await tick();
  assert.match(fallback.textContent,/重试/);
  assert.ok(requests.every(({url,options})=>url.startsWith('/api/joints?')&&!options?.method));
});

test('late page, service, language and model responses cannot replace current joint labels',async()=>{
  const {requests,rendered,emit,host,fallback,window}=setup();
  emit('console-state',{csrf:'first'});
  emit('workspace-page','home');emit('workspace-page','connection');
  assert.equal(requests.length,1);
  emit('console-offline');
  requests[0].reply(catalog());await tick();
  assert.equal(rendered.length,0);
  assert.equal(host.hidden,true);
  emit('console-state',{csrf:'second'});
  emit('console-state',{csrf:'third'});
  window.WujiLocale.lang='en';emit('wuji-language');
  emit('console-state',{csrf:'third',device_profile:{id:'hand1_right'}});
  assert.equal(requests.length,5);
  assert.match(requests[4].url,/profile=hand1_right&language=en/);
  requests[4].reply(catalog('hand1_right'));await tick();
  requests[1].reply(catalog());requests[2].reply({},false);requests[3].reply({});await tick();
  assert.equal(rendered.length,1);
  assert.equal(rendered[0].profileLabel,'hand1_right');
  assert.equal(rendered[0].language,'en');
  assert.equal(host.hidden,false);
  assert.equal(fallback.hidden,true);
});

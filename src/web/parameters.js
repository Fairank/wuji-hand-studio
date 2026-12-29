(() => {
  'use strict';
  const root=document.querySelector('#page-parameters .page-body');
  root.innerHTML=`<div class="parameter-layout"><div class="parameter-main"><div class="parameter-tabs" role="tablist" aria-label="参数类别"><button role="tab" id="tab-motor" data-group="motor" aria-selected="true" aria-controls="fields-motor">电机响应</button><button role="tab" id="tab-speed" data-group="speed" aria-selected="false" aria-controls="fields-speed" tabindex="-1">轨迹与速度</button><button role="tab" id="tab-time" data-group="time" aria-selected="false" aria-controls="fields-time" tabindex="-1">停留与时长</button></div><div id="parameter-fields"></div><p class="parameter-info">保存不启动灵巧手。同步时会断开并重新接入当前手，下一次手动播放才使用新设置。</p><p id="parameter-error" role="alert" hidden></p><div class="parameter-secondary"><button id="parameter-reload" type="button">重读本机保存值</button><button id="parameter-initial" type="button">填入初始值</button><span>填入后仍需保存</span></div></div><aside class="parameter-help"><h3>这些参数是什么？</h3><p>两组增益分别保存。MIT_V2 使用物理单位，力矩上限为 0.08 N·m。旧 MIT 使用电流上限。</p><p>实测电流或力矩及关节状态请看“实时反馈”。</p><a href="https://docs.wuji.tech/zh/wuji-sdk/latest/api/wuji-hand-2" target="_blank" rel="noopener">官方控制说明 ↗</a><dl><dt>本机保存</dt><dd id="parameter-local-state">正在读取</dd><dt>控制端同步</dt><dd id="parameter-remote-state">尚未读取</dd><dt>会话加载</dt><dd id="parameter-loaded-state">未连接</dd></dl></aside></div><div class="parameter-footer"><button id="parameter-save" class="primary" disabled>保存参数</button><button id="parameter-sync" disabled>同步到控制端</button><span id="parameter-status" role="status">正在读取参数</span><a id="parameter-connect" href="#home">前往连接</a></div>`;
  // Present the three different persistence stages before the form.
  const stages=root.querySelector('.parameter-help dl');stages.className='parameter-states';root.prepend(stages);
  const tools=document.createElement('details');tools.className='parameter-tools';tools.innerHTML='<summary>参数说明与更多操作</summary>';
  tools.append(root.querySelector('.parameter-help'),root.querySelector('.parameter-info'),root.querySelector('.parameter-secondary'));
  root.querySelector('.parameter-layout').after(tools);
  const search=document.createElement('div');search.className='parameter-searchbar';
  search.innerHTML='<label class="sr-only" for="parameter-search">搜索全部参数</label><input id="parameter-search" type="search" placeholder="搜索参数：Kp、电流、速度…" autocomplete="off"><button id="parameter-changed-only" aria-pressed="false">只看已修改 <span id="parameter-change-count">0</span></button>';
  root.querySelector('.parameter-tabs').before(search);
  const results=document.createElement('p');results.id='parameter-filter-state';results.className='hint';results.setAttribute('role','status');results.hidden=true;
  root.querySelector('#parameter-fields').before(results);
  const empty=document.createElement('div');empty.id='parameter-empty';empty.hidden=true;empty.innerHTML='<strong id="parameter-empty-text"></strong><button id="parameter-clear-filter">清除筛选</button>';
  root.querySelector('#parameter-fields').after(empty);
  const get=id=>document.getElementById(id);let config=null,revision=null,saved={},inputs={},rows={},loaded={},state=null,dirty=false,busy=false,fetching=false,group='motor',conflict=false,readVersion=0,query='',changedOnly=false,requestEpoch=0,postSlot=null,readSlot=null,configToken=null,syncErrorContext=null,canonical=null;
  const groupNames={motor:'电机响应',speed:'轨迹与速度',time:'停留与时长'};
  const readNotice=document.createElement('p');readNotice.id='parameter-read-error';readNotice.setAttribute('role','alert');readNotice.hidden=true;
  root.querySelector('.parameter-layout').before(readNotice);
  const text=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
  const isV2=key=>key==='MIT_V2_KP'||key==='MIT_V2_KD';
  let motorGroup=null;
  const modeBar=document.createElement('div');modeBar.className='gain-bar';
  modeBar.innerHTML='<div class="gain-choices" role="group"><button type="button" data-gain-mode="v2">MIT_V2</button><button type="button" data-gain-mode="mit">MIT</button></div><span class="gain-note"></span><button id="gain-reset" type="button"></button>';
  root.querySelector('.parameter-tabs').after(modeBar);
  function selectGains(mode){
    motorGroup=mode;
    if(query||changedOnly)setGroup('motor');else filter();
    render();
  }
  for(const b of modeBar.querySelectorAll('button[data-gain-mode]'))b.addEventListener('click',()=>selectGains(b.dataset.gainMode));
  get('gain-reset').addEventListener('click',()=>{
    if(busy||state?.parameter_sync?.busy||!config?.values)return;
    for(const field of config.fields)if(isV2(field.key))inputs[field.key].value=field.initial;
    error('');updateDirty();
  });
  function gainInput(field,input,box){
    const v2=isV2(field.key);
    const slider=document.createElement('input');slider.type='range';slider.id=input.id+'-slider';
    const pair=document.createElement('div');pair.className='gain-pair';
    const rail=document.createElement('div');rail.className='gain-rail';
    const hint=document.createElement('span');hint.id=input.id+'-hint';hint.className='gain-range';
    slider.setAttribute('aria-describedby',hint.id);input.setAttribute('aria-describedby',hint.id+' advice-'+field.key);
    if(v2){
      input.min=slider.min=field.min;input.max=slider.max=field.max;slider.step=field.step;
    }else{
      input.min=slider.min=0;slider.max=field.key==='KP'?5:0.05;slider.step=field.key==='KP'?0.1:0.001;
    }
    slider.addEventListener('input',()=>{
      if(input.disabled||inputs[field.key]!==input)return;
      input.value=slider.value;error('');updateDirty();
    });
    input.addEventListener('keydown',event=>{
      if(!['ArrowUp','ArrowDown'].includes(event.key)||!Number.isFinite(input.valueAsNumber))return;
      event.preventDefault();
      const next=input.valueAsNumber+(event.key==='ArrowUp'?1:-1)*Number(slider.step);
      input.value=Number(Math.min(v2?Number(input.max):Infinity,Math.max(0,Number(input.min),next)).toFixed(10));
      error('');updateDirty();
    });
    rail.append(slider,hint);pair.append(rail,box);return pair;
  }
  function drawGains(locked){
    if(!config?.values)return;
    const hasV2=!!inputs.MIT_V2_KP&&!!inputs.MIT_V2_KD;
    modeBar.hidden=!hasV2||group!=='motor'||!!query||changedOnly;
    modeBar.querySelector('.gain-choices').setAttribute('aria-label',text('编辑增益组','Gains to edit'));
    for(const button of modeBar.querySelectorAll('[data-gain-mode]')){
      const v2=button.dataset.gainMode==='v2';
      button.setAttribute('aria-pressed',String(button.dataset.gainMode===motorGroup));
      button.classList.toggle('has-draft',Object.keys(inputs).some(k=>(v2?isV2(k):['KP','KD','CURRENT_LIMIT_A'].includes(k))&&changed(k)));
    }
    modeBar.querySelector('.gain-note').textContent=text('仅选择编辑的参数，不切换设备模式','Editing these settings leaves device mode unchanged.');
    const reset=get('gain-reset');reset.hidden=motorGroup!=='v2';
    reset.textContent=text('恢复默认增益','Reset gains');
    reset.disabled=locked||config.fields.filter(f=>isV2(f.key)).every(f=>inputs[f.key].valueAsNumber===f.initial);
    for(const field of config.fields){
      const input=inputs[field.key],slider=get(input.id+'-slider');
      if(!slider)continue;
      const value=input.valueAsNumber,valid=input.validity.valid,unit=field.unit?' '+field.unit:'';
      const invalid=!valid||value<Number(slider.min)||value>Number(slider.max);
      slider.disabled=locked;slider.value=Number.isFinite(value)?value:saved[field.key];
      slider.setAttribute('aria-label',input.getAttribute('aria-label')+text(' 滑块',' slider'));
      slider.setAttribute('aria-valuetext',slider.value+unit);
      input.setAttribute('aria-invalid',String(!valid));
      const hint=get(input.id+'-hint');
      hint.classList.toggle('is-error',!valid);
      hint.textContent=(valid?'':text('请输入有效值 · ','Invalid value · '))+
        (isV2(field.key)?slider.min+' – '+slider.max:text('滑块 0 – ','Slider 0 – ')+slider.max+(!valid?text('，数值须非负',' · nonnegative only'):invalid?text('，已用手动值',' · manual value'):''));
    }
  }
  modeBar.hidden=true;
  window.addEventListener('wuji-language',()=>render());
  const changed=key=>inputs[key].value.trim()===''||!Number.isFinite(inputs[key].valueAsNumber)||inputs[key].valueAsNumber!==saved[key];
  function filter(){
    const searching=!!query||changedOnly;let total=0;
    for(const [key,name] of Object.entries(groupNames)){
      const panel=get('fields-'+key);if(!panel)continue;let count=0;
      for(const field of config.fields.filter(f=>f.group===key)){
        const selected=key!=='motor'||searching||!inputs.MIT_V2_KP||isV2(field.key)===(motorGroup==='v2');
        const match=selected&&(!changedOnly||changed(field.key))&&(!query||[field.key,field.label,field.description,field.advice,field.unit,name,inputs[field.key].getAttribute('aria-label')].join(' ').toLocaleLowerCase().includes(query));
        rows[field.key].hidden=!match;count+=Number(match);
      }
      panel.hidden=searching?!count:key!==group;panel.querySelector('.parameter-group-title').hidden=!searching;
      if(!panel.hidden)total+=count;
    }
    modeBar.hidden=!inputs.MIT_V2_KP||group!=='motor'||searching;
    for(const button of root.querySelectorAll('[data-group]')){button.setAttribute('aria-selected',String(!searching&&button.dataset.group===group));button.tabIndex=button.dataset.group===group?0:-1;}
    results.hidden=!searching;results.textContent=`全部类别 · 找到 ${total} 项${changedOnly?'已修改参数':'参数'}`;
    empty.hidden=total>0||!config;get('parameter-empty-text').textContent=changedOnly&&!query?'当前没有未保存的修改':'未找到匹配的设置项，请尝试其他关键词';
  }
  function error(message){get('parameter-error').textContent=message;get('parameter-error').hidden=!message;syncErrorContext=null;}
  function setGroup(next){group=next;query='';changedOnly=false;get('parameter-search').value='';get('parameter-changed-only').setAttribute('aria-pressed','false');filter();}
  get('parameter-search').addEventListener('input',e=>{query=e.target.value.trim().toLocaleLowerCase();filter();});
  get('parameter-changed-only').addEventListener('click',()=>{changedOnly=!changedOnly;get('parameter-changed-only').setAttribute('aria-pressed',String(changedOnly));filter();});
  get('parameter-clear-filter').addEventListener('click',()=>setGroup(group));
  for(const b of root.querySelectorAll('[data-group]'))b.addEventListener('click',()=>setGroup(b.dataset.group));
  root.querySelector('.parameter-tabs').addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();const tabs=[...root.querySelectorAll('[data-group]')],i=tabs.findIndex(b=>b.dataset.group===group);const n=e.key==='Home'?0:e.key==='End'?2:(i+(e.key==='ArrowRight'?1:2))%3;setGroup(tabs[n].dataset.group);tabs[n].focus();});
  function draft(){const v={};for(const [key,input] of Object.entries(inputs)){if(input.value.trim()===''||!Number.isFinite(input.valueAsNumber)||!input.validity.valid)throw new Error(text('请填写有效数字：','Invalid value for ')+input.getAttribute('aria-label'));v[key]=input.valueAsNumber;}return v;}
  function updateDirty(){try{const v=draft();dirty=Object.keys(v).some(k=>v[k]!==saved[k]);}catch{dirty=true;}render();}
  function build(){
    get('parameter-fields').replaceChildren();inputs={};rows={};
    if(motorGroup===null)motorGroup=['Mit','mit','MIT'].includes(state?.latest?.control_mode)?'mit':'v2';
    for(const key of ['motor','speed','time']){
      const section=document.createElement('section');section.dataset.fields=key;section.id='fields-'+key;section.setAttribute('role','tabpanel');section.setAttribute('aria-labelledby','tab-'+key);
      section.innerHTML='<h3 class="parameter-group-title"></h3><div class="parameter-column-head"><span>参数 / 本机保存值</span><span>当前编辑值</span><span>会话已加载</span></div>';section.querySelector('h3').textContent=groupNames[key];
      for(const field of config.fields.filter(f=>f.group===key)){
        const row=document.createElement('div');row.className='parameter-row';rows[field.key]=row;
        const label=document.createElement('label');label.htmlFor='parameter-'+field.key;const strong=document.createElement('strong');strong.textContent=field.label;const desc=document.createElement('span');desc.textContent='本机 '+saved[field.key]+(field.unit?' '+field.unit:'');label.append(strong,desc);
        const box=document.createElement('div');box.className='parameter-input';const input=document.createElement('input');input.type='number';input.step='any';input.required=true;input.id='parameter-'+field.key;input.setAttribute('aria-label',field.label);input.setAttribute('aria-describedby','advice-'+field.key);input.value=config.values[field.key];input.addEventListener('input',()=>{error('');updateDirty();});inputs[field.key]=input;box.append(input);if(field.unit){const unit=document.createElement('span');unit.textContent=field.unit;box.append(unit);}
        const live=document.createElement('output');live.dataset.loaded=field.key;live.setAttribute('aria-label',field.label+'已加载值');live.textContent='—';
        const detail=document.createElement('details');detail.className='parameter-detail';const summary=document.createElement('summary');summary.textContent='说明';
        const help=document.createElement('p');help.id='advice-'+field.key;help.textContent=field.description+' '+field.advice;detail.append(summary,help);
        const restore=document.createElement('button');restore.type='button';restore.className='parameter-restore';restore.textContent='撤销修改';restore.title='将此项恢复为已保存的值（不是默认值）';restore.setAttribute('aria-label','撤销'+field.label+'的修改');restore.hidden=true;
        const gain=isV2(field.key)||['KP','KD'].includes(field.key);
        if(gain)row.classList.add('gain-row');
        restore.addEventListener('click',()=>{input.value=saved[field.key];error('');updateDirty();});row.append(label,gain?gainInput(field,input,box):box,live,detail,restore);section.append(row);
      }get('parameter-fields').append(section);
    }filter();
  }
  function render(){
    const sync=state?.parameter_sync||config?.sync||{},syncing=sync.busy===true,cleanup=syncing&&sync.cleanup_required===true;
    const connected=state?.connection==='connected'&&!state.stale;
    const mode=state?.latest?.control_mode;
    const torque=connected&&['MitV2','mit_v2','MIT_V2'].includes(mode),legacy=connected&&['Mit','mit','MIT'].includes(mode);
    const used=key=>['KP','KD','CURRENT_LIMIT_A'].includes(key)?legacy:['MIT_V2_KP','MIT_V2_KD'].includes(key)?torque:true;
    loaded=connected?(state.hardware?.commissioning_policy?.editable_parameters||{}):{};
    for(const output of root.querySelectorAll('[data-loaded]')){
      const key=output.dataset.loaded,unused=!used(key);
      output.textContent=!unused&&Number.isFinite(loaded[key])?String(loaded[key]):'—';
    }
    const count=Object.keys(inputs).filter(changed).length;
    for(const key of Object.keys(inputs)){const modified=changed(key);rows[key].classList.toggle('is-modified',modified);const restore=rows[key].querySelector('.parameter-restore');restore.hidden=!modified;restore.disabled=busy||syncing;}
    get('parameter-change-count').textContent=count;
    const nav=document.querySelector('.directory a[data-page="parameters"]');nav?.classList.toggle('has-draft',dirty);if(nav)nav.title=dirty?`${count}项参数尚未保存`:'参数调节';
    get('parameter-save').disabled=!config?.values||!state?.csrf||configToken!==state.csrf||busy||syncing||!dirty||conflict;
    get('parameter-save').textContent=count?`保存 ${count} 项修改`:'保存参数';
    const owner=state?.connection_switch?.current_owner,identity=state?.identified_device,exactHand=state?.connection==='connected'&&owner?.mode==='hand'&&owner.serial===state.device_id&&owner.session===state.session_generation&&identity?.source==='sdk_identity'&&identity.serial===owner.serial&&identity.profile===state.device_profile?.id;
    let validDraft=true;try{draft();}catch{validDraft=false;}
    if(!validDraft||config?.readError)get('parameter-save').disabled=true;
    get('parameter-sync').textContent=cleanup?'重试结束同步':exactHand?'同步并重新接入':'同步到控制端';
    get('parameter-sync').disabled=!config?.values||!state?.csrf||configToken!==state.csrf||busy||syncing&&!cleanup||!cleanup&&(!validDraft||conflict)||cleanup&&(!canonical?.values||!/^[a-f0-9]{64}$/.test(canonical.revision||''))||!/^[a-f0-9]{64}$/.test(state?.connection_switch?.expected_owner||'')||!(state.connection==='disconnected'||exactHand)||state.hardware?.active!==false||state.hardware?.stop_confirmed===false||state.recording?.active===true||state.program?.active===true||state.group?.active===true||state.glove?.busy===true;
    if(!cleanup&&(config?.readError||state?.connection_switch?.busy||state?.connection==='connected'&&!connected))get('parameter-sync').disabled=true;
    get('parameter-reload').disabled=busy||syncing;get('parameter-initial').disabled=!config?.values||busy||syncing;
    for(const input of Object.values(inputs))input.disabled=busy||syncing;
    if(config?.fields?.length)drawGains(busy||syncing);
    get('parameter-local-state').textContent=conflict?'文件有外部更新':dirty?`${count}项未保存`:config?.values?'已保存':'读取失败';
    get('parameter-remote-state').textContent=!state?.csrf||configToken!==state.csrf?'尚未核对':syncing?'同步中':sync.state==='failed'?'同步失败':sync.revision===revision?sync.reconnect_state==='failed'?'已同步 · 上次重新接入未完成':'与本机一致':'待同步';
    const current=torque?'MIT_V2':legacy?'MIT':'';
    const comparable=Object.keys(saved).filter(used);
    get('parameter-loaded-state').textContent=state?.connection!=='connected'?'未连接':!current||!comparable.length||comparable.some(k=>!Number.isFinite(loaded[k]))?'待核对':current+' · '+(comparable.every(k=>loaded[k]===saved[k])?'与本机一致':'与本机不同');
    const issue=get('parameter-read-error');issue.hidden=!config?.readError;issue.textContent=config?.readError||'';
    if(config?.readError){
      get('parameter-local-state').textContent='读取失败';
      get('parameter-remote-state').textContent='尚未核对';
      if(!syncing){get('parameter-status').textContent=text('请重新读取参数','Reload settings');filter();return;}
    }
    if(!validDraft&&!busy&&!syncing&&!conflict){
      const first=Object.values(inputs).find(i=>!i.validity.valid);
      get('parameter-status').textContent=text('请检查数值 · ','Check value · ')+(first?.getAttribute('aria-label')||'');
      filter();return;
    }
    get('parameter-status').textContent=!state?'本机服务未连接':configToken!==state.csrf?'正在核对参数状态':syncing?(sync.message||'正在同步并重新接入，不会启动动作'):conflict?'文件已更新；请先重读再修改':dirty?`${count}项修改尚未保存`:sync.state==='failed'?sync.message:sync.reconnect_state==='failed'?'参数已同步；上次重新接入未完成。':sync.revision===revision?'已同步':exactHand?'同步时将重新接入当前灵巧手':'已保存 · 待同步';filter();
  }
  function retireRequests(){requestEpoch++;readVersion++;postSlot=readSlot=null;busy=fetching=false;}
  function postOwn(own){return postSlot===own&&requestEpoch===own.epoch&&state?.csrf===own.token;}
  async function read(force=false){
    if(fetching||busy)return;const own={epoch:requestEpoch,version:readVersion,token:state?.csrf||null};readSlot=own;fetching=true;
    const owns=()=>readSlot===own&&own.epoch===requestEpoch&&own.version===readVersion&&(state?.csrf||null)===own.token;
    try{const r=await fetch('/api/parameters',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!r.ok)throw Error('参数读取失败');const next=await r.json();if(!owns())return;if(next.error)throw Error(next.error);
      canonical=next;let sameDraft=false;try{const current=draft();sameDraft=next.values&&Object.keys(current).length===Object.keys(next.values).length&&Object.keys(current).every(k=>current[k]===next.values[k]);}catch{}
      if(!config?.values||force||next.revision!==revision&&(!dirty||sameDraft)){config=next;revision=next.revision;saved={...next.values};dirty=false;conflict=false;build();}else{conflict=dirty&&next.revision!==revision;config.sync=next.sync;}delete config.readError;configToken=own.token;render();
    }catch(e){if(owns()){config??={};config.readError=e.message||'参数读取失败';render();}}finally{if(readSlot===own){readSlot=null;fetching=false;}}
  }
  async function post(body,options){
    if(config?.readError&&!(body.name==='parameters_sync_reconnect'&&state?.parameter_sync?.busy===true&&state.parameter_sync.cleanup_required===true))return;
    if(busy||postSlot||!state?.csrf||configToken!==state.csrf)return;const own={epoch:requestEpoch,token:state.csrf,owner:body.expected_owner||null};postSlot=own;busy=true;readVersion++;readSlot=null;fetching=false;error('');render();
    try{const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':own.token},body:JSON.stringify(body),signal:AbortSignal.timeout(body.name==='parameters_sync_reconnect'?60000:6000)});const result=await r.json();if(!postOwn(own))return;
      if(own.owner&&state.connection_switch?.expected_owner!==own.owner&&state.connection_switch?.expected_owner!==result.connection_switch?.expected_owner)return;
      if(!r.ok||!result.ok)throw Error(result.error||'操作未完成');if(!result.parameters?.values||typeof result.parameters.revision!=='string')throw Error('参数结果尚未核对，请重新读取。');
      config=result.parameters;canonical=config;configToken=own.token;revision=config.revision;saved={...config.values};dirty=false;conflict=false;build();if(options?.preserveDraft){for(const [key,value]of Object.entries(options.preserveDraft))if(inputs[key])inputs[key].value=value;dirty=Object.keys(inputs).some(key=>inputs[key].value.trim()===''||!Number.isFinite(inputs[key].valueAsNumber)||inputs[key].valueAsNumber!==saved[key]);}if(state)state.parameter_sync=result.parameters.sync;render();
    }catch(e){if(postOwn(own)){error(e.message);if(body.name==='parameters_sync_reconnect')syncErrorContext={token:own.token,session:state.session_generation,serial:state.device_id};}}finally{if(postOwn(own)){postSlot=null;busy=false;render();if(body.name==='parameters_sync_reconnect')await read();}}
  }
  get('parameter-save').addEventListener('click',()=>{try{post({name:'parameters_save',values:draft(),revision});}catch(e){error(e.message);}});
  get('parameter-sync').addEventListener('click',()=>{try{if(get('parameter-sync').disabled)return;const cleanup=state.parameter_sync?.busy===true&&state.parameter_sync.cleanup_required===true,request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');post({name:'parameters_sync_reconnect',request_id,expected_owner:state.connection_switch.expected_owner,revision:cleanup?canonical.revision:revision,values:cleanup?canonical.values:draft()},{preserveDraft:cleanup&&dirty?Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.value])):null});}catch(e){error(e.message);}});
  get('parameter-connect').addEventListener('click',event=>{event.preventDefault();if(window.WujiDeviceInventory)window.WujiDeviceInventory.show('hand');else{location.hash='#home';window.WujiWorkspace?.showPage();}});
  get('parameter-reload').addEventListener('click',()=>{error('');read(true);});
  get('parameter-initial').addEventListener('click',()=>{for(const field of config.fields)inputs[field.key].value=field.initial;error('');updateDirty();});
  window.addEventListener('console-state',e=>{const next=e.detail;if(syncErrorContext&&(next?.csrf!==syncErrorContext.token||next?.connection==='connected'&&next.identified_device?.source==='sdk_identity'&&next.identified_device.serial===next.device_id&&(next.session_generation!==syncErrorContext.session||next.device_id!==syncErrorContext.serial)))error('');if(state?.csrf!==next?.csrf)retireRequests();state=next;render();if(document.body.dataset.page==='parameters'&&configToken!==state?.csrf)read();});window.addEventListener('console-offline',()=>{retireRequests();state=null;render();});
  window.addEventListener('workspace-page',e=>{if(e.detail==='parameters')read();else retireRequests();});
  setInterval(()=>{if(document.body.dataset.page==='parameters'&&!busy)read();},4000);read();
})();

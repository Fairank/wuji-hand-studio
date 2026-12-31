/* Settings reuse the existing controls and handlers; no second copy of preferences. */
(()=>{
 'use strict';
 const $=id=>document.getElementById(id),L=window.WujiLocale,t=(zh,en)=>L.lang==='en'?en:zh;
 const page=$('page-settings'),body=page?.querySelector('.page-body');if(!body)return;
 const directory=document.querySelector('.directory'),advanced=directory.querySelector('.nav-advanced');
 const devicesLink=directory.querySelector('[data-page=devices]');if(devicesLink)directory.insertBefore(devicesLink,advanced);
 directory.insertBefore(directory.querySelector('[data-page=settings]'),directory.querySelector('.nav-brand-note'));
 const textNodes=[];
 function text(node,zh,en){textNodes.push([node,zh,en]);node.textContent=t(zh,en);return node;}
 function el(tag,zh,en,className){const node=document.createElement(tag);if(className)node.className=className;if(zh!==undefined)text(node,zh,en);return node;}
 const appearance=$('wb-appearance-title').closest('.wb-card');
 const tabs=el('div',undefined,undefined,'hub-tabs settings-tabs');tabs.setAttribute('role','tablist');
 const sections={},definitions=[['appearance','外观','Appearance'],['devices','连接与设备','Connections'],['updates','更新','Updates'],['tools','关于与工具','About & tools']];
 for(const [key,zh,en] of definitions){
  const button=el('button',zh,en);button.type='button';button.id='settings-tab-'+key;button.setAttribute('role','tab');button.setAttribute('aria-controls','settings-'+key);tabs.append(button);
  const section=el('section',undefined,undefined,'settings-section');section.id='settings-'+key;section.setAttribute('role','tabpanel');section.setAttribute('aria-labelledby',button.id);sections[key]=section;
  button.onclick=()=>show(key);
 }
 function show(key,focus=false){for(const [name,node] of Object.entries(sections)){node.hidden=name!==key;const tab=$('settings-tab-'+name);tab.setAttribute('aria-selected',String(name===key));tab.tabIndex=name===key?0:-1;if(focus&&name===key)tab.focus();}}
 let pendingReveal=null;
 function reveal(key,target){
  if(!sections[key])return;
  if(location.hash!=='#settings'||page.hidden){pendingReveal={key,target};location.hash='#settings';return;}
  pendingReveal=null;show(key,!target);
  if(target?.isConnected){target.focus({preventScroll:true});target.scrollIntoView({block:'nearest'});}
 }
 // The workspace first shows the page and resets its scroll on navigation.
 window.addEventListener('hashchange',()=>{
  const request=pendingReveal;pendingReveal=null;
  if(request&&location.hash==='#settings')reveal(request.key,request.target);
 });
 window.WujiSettings={reveal};
 tabs.addEventListener('keydown',event=>{const keys=definitions.map(x=>x[0]),i=keys.findIndex(key=>$('settings-tab-'+key)===event.target);if(i<0)return;
  let next;if(event.key==='ArrowRight')next=(i+1)%keys.length;else if(event.key==='ArrowLeft')next=(i+keys.length-1)%keys.length;else if(event.key==='Home')next=0;else if(event.key==='End')next=keys.length-1;else return;
  event.preventDefault();show(keys[next],true);
 });
 body.replaceChildren(tabs,...Object.values(sections));sections.appearance.append(appearance);
 function card(parent,zh,en,noteZh,noteEn){const node=el('div',undefined,undefined,'wb-card');node.append(el('h3',zh,en));if(noteZh)node.append(el('p',noteZh,noteEn));parent.append(node);return node;}
 const discovery=card(sections.devices,'设备连接','Device connections','空闲时每 5 秒查找设备。请在设备页选择接入。','Discovery runs every five seconds while idle. Choose a device on Devices to connect.');
 discovery.id='settings-device-discovery';
 const appearanceRow=$('wb-theme').closest('.wb-row');appearanceRow.classList.add('settings-row');
 const languageRow=el('div',undefined,undefined,'wb-row settings-row'),languageLabel=el('label','语言','Language'),language=el('select');language.id='settings-language';languageLabel.htmlFor=language.id;
 language.append(new Option('简体中文','zh'),new Option('English','en'));language.value=L.lang;language.onchange=()=>L.setLanguage(language.value);languageRow.append(languageLabel,language);appearanceRow.after(languageRow);
 // Keep one visible language control. Studio retains its detached select reference
 // for async rendering; changing the locale remains owned by this settings row.
 for(const tools of document.querySelectorAll('.top-actions .studio-tools')){for(const select of tools.querySelectorAll('select'))select.remove();if(!tools.children.length)tools.remove();}
 function installGlassControl(parent){
  const root=document.documentElement,key='wuji-glassTransparency',fallback=65;
  const row=el('div',undefined,undefined,'settings-row settings-glass');
  const label=el('label','磨砂通透度','Glass transparency'),range=el('input'),value=el('output');
  const reset=el('button','恢复默认','Reset'),hint=el('small');
  range.id='settings-glass';range.type='range';range.min='0';range.max='100';range.step='1';
  label.htmlFor=range.id;value.setAttribute('for',range.id);
  reset.id='settings-glass-reset';reset.type='button';
  hint.id='settings-glass-hint';range.setAttribute('aria-describedby',hint.id);
  row.append(label,range,value,reset,hint);parent.append(row);

  let saved;
  try{saved=localStorage.getItem(key);}catch{}
  range.value=typeof saved==='string'&&/^(?:0|[1-9]\d?|100)$/.test(saved)?saved:String(fallback);
  const reduced=window.matchMedia('(prefers-reduced-transparency: reduce)');
  const forced=window.matchMedia('(forced-colors: active)');
  function preview(){
   root.style.setProperty('--wb-glass',String(Number(range.value)/100));
   value.textContent=range.value+'%';
   range.setAttribute('aria-valuetext',value.textContent);
   reset.disabled=range.disabled||Number(range.value)===fallback;
  }
  function availability(){
   const system=reduced.matches||forced.matches;
   range.disabled=system||root.dataset.reduceTransparency==='true';
   hint.textContent=system?t('系统已限制透明效果。','Transparency is limited by your system.')
    :range.disabled?t('关闭“减少透明效果”后可调节。','Turn off Reduce transparency to adjust.')
    :t('向右拖动让背景更通透。','Slide right for a clearer background.');
   preview();
  }
  function commit(){
   preview();
   try{localStorage.setItem(key,range.value);}catch{}
  }
  range.oninput=preview;range.onchange=commit;
  reset.onclick=()=>{range.value=String(fallback);commit();};
  new MutationObserver(availability).observe(root,{attributeFilter:['data-reduce-transparency']});
  for(const media of [reduced,forced])media.addEventListener('change',availability);
  window.addEventListener('wuji-language',availability);
  availability();
 }
 installGlassControl(appearance);
 // Move, do not clone: checked state, native callbacks and persistence stay intact.
 const oldPreferenceSection=$('desktop-transparency').closest('.desktop-menu-section');
 for(const id of ['desktop-transparency','desktop-motion']){const label=$(id).closest('label');label.className='settings-row settings-toggle';appearance.append(label);}
 oldPreferenceSection.remove();
 appearance.append(el('p','不支持透明效果时使用实色背景。','Uses a solid background when transparency is unavailable.','settings-footnote'));
 function route(parent,zh,en,noteZh,noteEn,callback){const button=el('button',undefined,undefined,'settings-route');button.type='button';const copy=el('span');copy.append(el('strong',zh,en),el('small',noteZh,noteEn));const arrow=document.createElementNS('http://www.w3.org/2000/svg','svg');arrow.setAttribute('viewBox','0 0 16 16');arrow.setAttribute('aria-hidden','true');arrow.innerHTML='<path d="m6 3 5 5-5 5"/>';button.append(copy,arrow);button.onclick=callback;parent.append(button);return button;}
 const openPage=key=>{location.hash='#'+key;window.WujiWorkspace.showPage();};
 const connections=el('details',undefined,undefined,'settings-workflow');connections.append(el('summary','标定与映射','Calibration & mapping'));discovery.append(connections);
 route(connections,'手型标定','Hand-model calibration','SDK 用户、左右手标定与状态','SDK profiles, hand side and calibration status',()=>window.WujiConnectionHub.show('calibration'));
 route(connections,'手套 → 手映射','Glove → hand mapping','各关节幅度、偏移与平滑','Per-joint gain, offset and smoothing',()=>window.WujiConnectionHub.show('retarget'));
 const research=el('details',undefined,undefined,'settings-research');
 research.append(el('summary','触碰实验','Touch research'));
 research.append(el('p','用于采集和离线识别。自动轻扣仍待实机验证。','Data capture and offline recognition. Automatic grasp response still requires hardware validation.','settings-footnote'));
 route(research,'触碰采集','Touch capture','按手指标注并保存反馈','Label a finger and record feedback',()=>openPage('capture'));
 route(research,'触碰识别研究','Touch recognition research','查看模型状态与流程预览','Model status and workflow preview',()=>openPage('interaction'));
 sections.tools.append(research);
 const about=card(sections.tools,'关于工作台','About Hand Workbench');
 const version=el('p');version.id='settings-version';about.append(version);
 function syncNative(){version.textContent=$('desktop-about').textContent;}
 const observer=new MutationObserver(syncNative);observer.observe($('desktop-about'),{childList:true,subtree:true});syncNative();
 window.addEventListener('wuji-language',()=>{for(const [node,zh,en] of textNodes)node.textContent=t(zh,en);language.value=L.lang;tabs.setAttribute('aria-label',t('设置分类','Settings categories'));syncNative();});
 tabs.setAttribute('aria-label',t('设置分类','Settings categories'));show('appearance');
})();

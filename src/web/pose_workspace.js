/* The pose renderer owns frame validation and selection. This panel only
   reads the same accepted snapshot as the joint table. No polling or transport. */
(()=>{
  'use strict';
  const host=document.getElementById('pose-console'),grid=document.getElementById('joint-grid');
  if(!host||!grid)return;
  const legend=host.querySelector('.joint-legend'),titles=grid.querySelectorAll('.finger-column h3');
  const buttons=Array.from(grid.querySelectorAll('.joint-tile'));
  const values=buttons.map(b=>b.querySelector('strong'));
  const heading=host.querySelector('h2'),image=document.getElementById('pose-image');
  const en=()=>window.WujiLocale?.lang==='en'||(!window.WujiLocale&&document.documentElement.lang==='en');
  const t=(zh,english)=>en()?english:zh;
  const fingers=()=>en()?['Thumb','Index','Middle','Ring','Little']:['拇指','食指','中指','无名指','小指'];
  const title=i=>fingers()[Math.floor(i/4)]+' J'+i%4;
  const put=(el,s)=>{if(el.textContent!==s)el.textContent=s;};
  const fmt=(n,unit,digits=3)=>Number.isFinite(n)?n.toFixed(digits)+(unit?' '+unit:''):'—';
  const summary=document.createElement('section');
  summary.id='pose-selected-joint';
  summary.innerHTML='<div class="pw-joint"><strong></strong><span></span></div>'+
    '<dl><div><dt></dt><dd></dd></div><div><dt></dt><dd></dd></div><div><dt></dt><dd></dd></div></dl>'+
    '<button type="button" class="pw-detail-link" aria-controls="joint-detail"></button>';
  grid.before(summary);
  const name=summary.querySelector('strong'),note=summary.querySelector('span'),jump=summary.querySelector('button');
  const labels=summary.querySelectorAll('dt'),out=summary.querySelectorAll('dd');
  const choice=document.createElement('div');
  choice.className='pw-metric';choice.setAttribute('role','group');
  choice.innerHTML='<button type="button" aria-pressed="true"></button><button type="button" aria-pressed="false"></button>';
  const [rate,angle]=choice.children;
  legend.append(choice);
  let selected=null,frame=null,highlight=null,position=false;
  function highlightRow(row){
    if(row===highlight)return;
    highlight?.classList.remove('pw-selected');
    highlight=row;
    if(row){row.classList.add('pw-selected');row.tabIndex=-1;}
  }
  function reading(marker){
    if(!marker||!frame||frame.meta.mode!=='live'||!frame.latest||
        !Number.isSafeInteger(frame.meta.source_seq)||frame.meta.source_seq<0||
        frame.meta.source_seq!==frame.latest.seq||!Number.isInteger(marker.nid)||
        !['live','provisional'].includes(marker.status)||frame.rates.get(marker.nid)?.status!=='fresh')return null;
    return frame.readings.get(marker.nid);
  }
  function render(){
    // The library may have been displaying a different hand. Identify the
    // feedback model only from its accepted frame, including after a language change.
    if(document.body.dataset.page==='feedback'){
      const match=/^hand([12])_(left|right)$/.exec(frame?.meta.device_profile);
      const model=match?'Wuji Hand '+match[1]+' · '+(match[2]==='left'?t('左手','Left'):t('右手','Right')):t('MuJoCo · 姿态同步','MuJoCo · Pose');
      put(heading,model);
      const alt=model+t('原生模型',' native model');
      if(image.alt!==alt)image.alt=alt;
    }
    const marker=frame?.meta.joints?.find(j=>j.index===selected),joint=reading(marker);
    const row=joint&&frame.detailRows.get(marker.nid);
    highlightRow(row||null);
    jump.disabled=!row;
    const active=Number.isInteger(selected);
    const fallback=active?t('等待新鲜反馈','Waiting for fresh data'):t('选中关节，在模型中定位并查看读数','Select a joint to locate it and view readings');
    put(name,active?title(selected):t('关节读数','Joint readings'));
    const effort=joint&&frame.effort.field?frame.effort:null;
    let detail=joint?'ID '+marker.nid+(marker.status==='provisional'?t(' · 映射待核对',' · Mapping unverified'):''):fallback;
    if(active&&!joint&&marker?.status==='out_of_range')detail=t('角度超出模型范围','Angle outside model range');
    if(active&&!joint&&marker?.status==='unmapped')detail=t('尚未配置关节映射','Joint not mapped');
    if(active&&!joint&&['demo','preview'].includes(frame?.meta.mode))detail=t('模型预览 · 无实测读数','Preview · No measured data');
    if(effort?.delay!=null)detail+=t(' · 已核验值早 ',' · Effort lag ')+effort.delay+' ms';
    put(note,detail);
    put(labels[2],!effort?t('关节反馈','Effort'):effort.unit==='A'?t('电流','Current'):
      effort.unit?t('力矩','Torque'):t('原始值 · 单位未知','Raw · Unit unknown'));
    put(out[0],fmt(joint?.position_rad,'rad'));
    put(out[1],fmt(joint?.velocity_rad_s,'rad/s'));
    put(out[2],fmt(effort?.field?frame.effortByNid.get(marker.nid)?.[effort.field]:null,effort?.unit));
  }
  function showValues(){
    if(frame)for(const j of frame.meta.joints||[]){
      if(!values[j.index])continue;
      const value=position?fmt(reading(j)?.position_rad,'rad'):
        ['live','provisional'].includes(j.status)?fmt(j.hz,'Hz',0):'—';
      put(values[j.index],value);
      const button=buttons[j.index];
      const hint=[title(j.index),button.querySelector('small').textContent,
        (position?t('位置','Position'):t('回报率','Rate'))+' '+value].join(' · ');
      if(button.title!==hint)button.title=hint;
    }
  }
  function showMetric(){
    rate.setAttribute('aria-pressed',String(!position));
    angle.setAttribute('aria-pressed',String(position));
    grid.dataset.metric=position?'position':'rate';
    showValues();
  }
  function localize(){
    put(legend.querySelector('strong'),t('20 个关节','20 joints'));
    put(legend.querySelector('span'),t('灰色无反馈 · 橙色待核对 · 青色已核对','Grey · No data     Amber · Unverified     Teal · Verified'));
    put(labels[0],t('位置','Position'));put(labels[1],t('速度','Velocity'));
    put(jump,t('查看明细','Show details'));put(rate,t('回报率','Rate'));put(angle,t('位置','Position'));
    choice.setAttribute('aria-label',t('显示读数','Displayed value'));
    summary.setAttribute('aria-label',t('所选关节','Selected joint'));
    grid.setAttribute('role','group');grid.setAttribute('aria-label',t('模型关节，方向键切换，回车定位','Model joints. Use arrows to navigate and Enter to locate.'));
    titles.forEach((h,i)=>put(h,fingers()[i]));
    buttons.forEach((b,i)=>b.setAttribute('aria-label',t('定位 ','Locate ')+title(i)));
    render();
  }
  function tabStop(index){
    buttons.forEach((b,i)=>{b.tabIndex=i===index?0:-1;});
  }
  grid.addEventListener('focusin',e=>{
    const index=buttons.indexOf(e.target);
    if(index>=0)tabStop(index);
  });
  grid.addEventListener('keydown',e=>{
    const i=buttons.indexOf(e.target);
    if(i<0||e.altKey||e.metaKey||e.ctrlKey||e.shiftKey)return;
    const narrow=getComputedStyle(grid).flexDirection==='column'&&getComputedStyle(grid).display==='flex';
    const x=narrow?1:4,y=narrow?4:1;
    const delta={ArrowLeft:-x,ArrowRight:x,ArrowUp:-y,ArrowDown:y}[e.key];
    let next=e.key==='Home'?0:e.key==='End'?buttons.length-1:null;
    if(delta){
      next=i+delta;
      if(Math.abs(delta)===1&&Math.floor(next/4)!==Math.floor(i/4))next=i;
    }
    if(next==null)return;
    e.preventDefault();
    if(buttons[next]){tabStop(next);buttons[next].focus();}
  });
  jump.addEventListener('click',()=>{
    if(!highlight||!highlight.isConnected||jump.disabled)return;
    document.getElementById('joint-detail').open=true;
    highlight.focus({preventScroll:true});
    highlight.scrollIntoView({block:'center',inline:'nearest'});
  });
  rate.addEventListener('click',()=>{position=false;showMetric();});
  angle.addEventListener('click',()=>{position=true;showMetric();});
  function clear(){frame=null;render();}
  window.WujiPoseWorkspace=Object.freeze({
    clear,
    select(index){selected=index;render();},
    positionMode:()=>position&&document.body.dataset.page==='feedback',
    frame(data){
      if(document.body.dataset.page!=='feedback'){if(frame)clear();return;}
      frame=data;selected=data.selected;
      if(position)showValues();
      render();
    }
  });
  window.addEventListener('wuji-language',localize);
  tabStop(0);localize();showMetric();
})();

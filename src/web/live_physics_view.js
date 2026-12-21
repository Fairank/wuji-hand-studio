/* Presentation only. The sheet owner manages simulation sessions and frame ordering. */
(()=>{
 'use strict';
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 const clamp=(v,low,high)=>Math.max(low,Math.min(high,v));
 const defaults=()=>({mode:'auto',amount:0,azimuth:0,elevation:0,zoom:1});
 const number=(v,digits)=>Number.isFinite(v)?v.toFixed(digits):'—';
 const degrees=(values,i)=>Array.isArray(values)&&values.length===20&&Number.isFinite(values[i])?
  number(values[i]*180/Math.PI,1)+'°':'—';
 function create(root,onChange){
  let input=defaults(),side='right',playMode='auto',stage='loading',message='',data=null,fps=null,drag=null,dead=false;
  const bindings=[],labels=[],controls=[];
  function listen(node,event,fn,options){
   node.addEventListener(event,fn,options);
   bindings.push(()=>node.removeEventListener(event,fn,options));
  }
  function update(node,text){if(node.textContent!==text)node.textContent=text;}
  function make(parent,tag,cls,zh,en){
   const node=document.createElement(tag);
   node.className='lp-'+cls;parent.append(node);
   if(zh)labels.push(()=>update(node,t(zh,en)));
   return node;
  }
  function button(parent,cls,zh,en,action){
   const b=make(parent,'button',cls,zh,en);b.type='button';controls.push(b);
   listen(b,'click',()=>{if(!dead&&!b.disabled)action();});
   return b;
  }
  function group(parent,zh,en){
   const node=make(parent,'div','group');node.setAttribute('role','group');
   labels.push(()=>node.setAttribute('aria-label',t(zh,en)));return node;
  }
  const main=make(root,'div','main'),layout=make(main,'div','layout');
  const visual=make(layout,'div','visual'),scene=make(visual,'div','scene'),image=make(scene,'img','image');
  image.draggable=false;image.width=640;image.height=480;
  const clock=make(scene,'span','clock'),cover=make(scene,'div','cover');
  const statusText=make(cover,'div','message');statusText.setAttribute('role','status');
  const retry=button(cover,'retry','重试','Retry',()=>reload({action:'retry'}));
  const camera=make(visual,'div','camera');
  const flip=button(camera,'flip','翻转视角','Flip view',()=>rotate(input.azimuth+180,input.elevation));
  const home=button(camera,'home','镜头复位','Center',()=>rotate(0,0,1));
  const out=button(camera,'minus','−','−',()=>scale(-.1)),zoom=make(camera,'span','zoom');
  const plus=button(camera,'plus','+','+',()=>scale(.1));
  const tools=make(layout,'div','tools');
  const sides=group(tools,'仿真手','Simulated hand');
  function switchSide(value){
   if(value===side)return;
   side=value;reload({action:'side',side});
  }
  const left=button(sides,'side-left','左手','Left hand',()=>switchSide('left'));
  const right=button(sides,'side-right','右手','Right hand',()=>switchSide('right'));
  const motion=make(tools,'div','motion'),modes=group(motion,'按压方式','Press control');
  const auto=button(modes,'auto','自动按压','Auto press',()=>mode('auto'));
  const manual=button(modes,'manual','手动','Manual',()=>mode('manual'));
  const field=make(motion,'label','bend'),fieldTop=make(field,'span','field');
  make(fieldTop,'span','caption','手指弯曲','Finger curl');
  const percent=make(fieldTop,'strong','percent'),slider=make(field,'input','amount');
  slider.type='range';slider.min='0';slider.max='100';slider.step='1';slider.value='0';
  const actions=make(motion,'div','actions');
  const pause=button(actions,'pause',null,null,()=>mode(input.mode==='paused'?playMode:'paused'));
  button(actions,'reset','重置场景','Reset scene',()=>{
   input=defaults();playMode='auto';cancelDrag();empty();refresh();onChange({action:'reset'});
  });
  const metrics=make(tools,'div','metrics'),heading=make(metrics,'div','field');
  make(heading,'span','caption','按键位移','Key travel');
  const contact=make(heading,'span','contact'),measurement=make(metrics,'div','measurement');
  const travel=make(measurement,'strong','travel');make(measurement,'span','unit','mm','mm');
  const meter=make(metrics,'progress','meter');meter.max=35;meter.value=0;
  const hint=make(visual,'div','hint','拖动旋转 · 滚轮缩放','Drag to rotate · Scroll to zoom');
  const details=make(main,'details','angles');
  make(details,'summary','summary','20 个关节角度','20 joint angles');
  make(details,'div','legend','目标角度 / 仿真角度（度）','Target / simulated angle in degrees');
  const table=make(details,'table','table'),head=make(make(table,'thead','head'),'tr','row');
  make(head,'th','finger','手指','Finger').scope='col';
  for(let i=0;i<4;i++)make(head,'th','joint','J'+i,'J'+i).scope='col';
  const body=make(table,'tbody','body'),angles=[];
  for(const [zh,en] of [['拇指','Thumb'],['食指','Index'],['中指','Middle'],['无名指','Ring'],['小指','Little']]){
   const row=make(body,'tr','row');make(row,'th','finger',zh,en).scope='row';
   for(let j=0;j<4;j++){
    const cell=make(row,'td','pair'),target=make(cell,'span','target');
    const position=make(cell,'strong','position');
    angles.push({target,position});
   }
  }
  const active=()=>!dead&&stage==='ready';
  function empty(){data=null;fps=null;image.removeAttribute('src');}
  function reload(action){
   status('loading');onChange(action);
  }
  function changed(){refresh();onChange({action:'input'});}
  function amount(){
   return playMode==='auto'&&Number.isFinite(data?.amount)?clamp(data.amount,0,1):input.amount;
  }
  function mode(next){
   if(input.mode===next)return;
   if(next==='manual')input.amount=amount();
   if(next!=='paused')playMode=next;
   input.mode=next;changed();
  }
  listen(slider,'input',()=>{
   if(!active()||slider.disabled)return;
   const v=Number(slider.value);if(!Number.isFinite(v))return;
   const next=clamp(v,0,100)/100;
   if(input.mode==='manual'&&input.amount===next)return;
   input.mode=playMode='manual';input.amount=next;changed();
  });
  function rotate(a,e,z=input.zoom){
   if(!active()||![a,e,z].every(Number.isFinite))return;
   const azimuth=((Math.round(a)+180)%360+360)%360-180;
   const elevation=clamp(Math.round(e),-50,50),scale=clamp(Math.round(z*100)/100,.7,1.6);
   if(input.azimuth===azimuth&&input.elevation===elevation&&input.zoom===scale)return;
   Object.assign(input,{azimuth,elevation,zoom:scale});updateCamera();onChange({action:'input'});
  }
  function scale(delta){rotate(input.azimuth,input.elevation,input.zoom+delta);}
  function cancelDrag(e){
   if(!drag||e&&e.pointerId!==drag.id)return;
   const id=drag.id;drag=null;scene.dataset.drag='false';
   if(scene.hasPointerCapture(id))scene.releasePointerCapture(id);
  }
  listen(scene,'pointerdown',e=>{
   if(!active()||!data||drag||e.button!==0||e.isPrimary===false)return;
   scene.setPointerCapture(e.pointerId);
   drag={id:e.pointerId,x:e.clientX,y:e.clientY,a:input.azimuth,e:input.elevation};
   scene.dataset.drag='true';
  });
  listen(scene,'pointermove',e=>{
   if(drag&&drag.id===e.pointerId)rotate(drag.a+(e.clientX-drag.x)*.6,drag.e+(e.clientY-drag.y)*.4);
  });
  for(const event of ['pointerup','pointercancel','lostpointercapture'])listen(scene,event,cancelDrag);
  listen(scene,'wheel',e=>{
   if(!active()||!data||e.ctrlKey||e.metaKey||!e.deltaY)return;
   e.preventDefault();scale(-e.deltaY*(e.deltaMode?.08:.0015));
  },{passive:false});
  listen(scene,'keydown',e=>{
   if(!active()||e.ctrlKey||e.altKey||e.metaKey)return;
   const a=input.azimuth,v=input.elevation;
   switch(e.key){
    case 'ArrowLeft':rotate(a-10,v);break;
    case 'ArrowRight':rotate(a+10,v);break;
    case 'ArrowUp':rotate(a,v+5);break;
    case 'ArrowDown':rotate(a,v-5);break;
    case '+':case '=':scale(.1);break;
    case '-':scale(-.1);break;
    case 'Home':rotate(0,0,1);break;
    default:return;
   }
   e.preventDefault();
  });
  function updateCamera(){
   update(zoom,Math.round(input.zoom*100)+'%');
   plus.disabled=!active()||input.zoom>=1.6;out.disabled=!active()||input.zoom<=.7;
  }
  function updateAngles(){
   if(!details.open)return;
   angles.forEach((cell,i)=>{
    update(cell.target,degrees(data?.target,i));update(cell.position,degrees(data?.position,i));
   });
  }
  function readings(){
   const v=Math.round(amount()*100);update(percent,v+'%');
   if(slider.value!==String(v))slider.value=String(v);
   const speed=Number.isFinite(fps)&&fps>0?Math.round(fps)+' FPS':'— FPS';
   update(clock,number(data?.time,2)+' s  ·  '+speed);
   update(travel,number(data?.travel,2));meter.value=Number.isFinite(data?.travel)?clamp(data.travel,0,35):0;
   const touching=data?.contact;
   update(contact,touching===true?t('已接触','Contact'):touching===false?t('未接触','No contact'):'—');
   contact.dataset.active=String(touching===true);
   updateAngles();
  }
  function overlay(){
   const ready=active()&&!!data;
   clock.hidden=image.hidden=!ready;
   cover.hidden=ready;
   retry.hidden=retry.disabled=stage!=='error';
   update(statusText,message||(stage==='error'?t('无法载入场景','Scene unavailable'):
    stage==='paused'?t('已暂挂仿真','Simulation suspended'):
    stage==='ready'?t('等待首帧…','Waiting for the first frame…'):t('正在载入仿真场景…','Loading simulation…')));
  }
  function refresh(){
   for(const b of controls)b.disabled=!active();
   scene.tabIndex=active()?0:-1;
   scene.dataset.ready=String(active());
   for(const [button,value] of [[left,side==='left'],[right,side==='right'],[manual,playMode==='manual'],[auto,playMode==='auto']]){
    button.setAttribute('aria-pressed',String(value));
   }
   slider.disabled=auto.disabled=manual.disabled=!active()||input.mode==='paused';
   update(pause,input.mode==='paused'?t('继续','Resume'):t('暂停','Pause'));
   image.alt=(side==='left'?t('左手','Left hand'):t('右手','Right hand'))+t(' · 按键仿真',' · Key press simulation');
   updateCamera();overlay();readings();
  }
  function language(){
   for(const fn of labels)fn();
   scene.setAttribute('aria-label',t('方向键旋转，加减键缩放，Home 键复位镜头。','Arrow keys rotate, plus and minus zoom, Home centers the view.'));
   scene.title=hint.textContent;
   out.setAttribute('aria-label',t('缩小','Zoom out'));plus.setAttribute('aria-label',t('放大','Zoom in'));
   meter.setAttribute('aria-label',t('按键位移（毫米）','Key travel in millimeters'));
   refresh();
  }
  function status(next,note=''){
   if(dead||!['loading','error','ready','paused'].includes(next))return;
   if(stage===next&&message===note)return;
   stage=next;message=note;
   if(!active())cancelDrag();
   if(next==='loading'||next==='error')empty();
   refresh();
  }
  function frame(next,rate){
   if(dead||stage==='error'||stage==='paused'||typeof next?.jpeg!=='string'||!next.jpeg)return;
   data=next;fps=rate;
   image.src='data:image/jpeg;base64,'+data.jpeg;
   if(image.hidden)overlay();
   readings();
  }
  function destroy(){
   if(dead)return;dead=true;
   cancelDrag();for(const remove of bindings)remove();
   empty();main.remove();
  }
  listen(details,'toggle',updateAngles);listen(window,'wuji-language',language);language();
  return {values:()=>({...input}),frame,status,destroy};
 }
 window.WujiPhysicsView=Object.freeze({create});
})();

// One read at a time. Closing this view has no effect on the controller.
(()=>{
 'use strict';
 const log=document.querySelector('main');
 let last=null,live=true;
 function line(value){
  const entry=document.createElement('p');
  entry.textContent=new Date().toLocaleTimeString()+'   '+value;
  const follow=window.scrollY+innerHeight>=document.documentElement.scrollHeight-24;
  log.append(entry);
  while(log.children.length>200)log.firstElementChild.remove();
  if(follow)entry.scrollIntoView({block:'end'});
 }
 async function refresh(){
  if(!live)return;
  try{
   const item=await window.pywebview.api.read();
   if(!live)return;
   if(item&&item.key!==last)line(item.line);
   last=item?.key??null;
  }catch{
   if(live&&last!=='error')line('暂时无法读取反馈 · Feedback unavailable');
   last='error';
  }
  if(live)setTimeout(refresh,500);
 }
 window.addEventListener('pagehide',()=>{live=false;},{once:true});
 if(window.pywebview?.api?.read)refresh();
 else window.addEventListener('pywebviewready',refresh,{once:true});
})();

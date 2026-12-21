// Only the open sheet owns a stream. Never queue frames behind a slow renderer.
(()=>{
 'use strict';
 let closing=Promise.resolve();
 const period=1000/24;
 const sessionId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
 function start(root,csrf){
  const ui=window.WujiPhysicsView.create(root,change);
  let owner=null,side='right',dead=false,epoch=0;
  async function request(s,action,params={}){
   const controller=new AbortController(),close=action==='close';
   if(!close)s.pending=controller;
   const timer=setTimeout(()=>controller.abort(),action==='open'?25000:close?3000:8000);
   try{
    const response=await fetch('/api/live-physics',{
     method:'POST',cache:'no-store',signal:controller.signal,keepalive:close,
     headers:{'Content-Type':'application/json','X-Console-Token':csrf},
     body:JSON.stringify({action,session:s.id,...params})
    });
    const result=await response.json();
    if(!response.ok||!result.ok||result.session!==s.id)throw new Error();
    return result;
   }finally{
    clearTimeout(timer);
    if(s.pending===controller)s.pending=null;
   }
  }
  function stop(){
   epoch++;
   const s=owner;
   owner=null;
   if(!s)return;
   clearTimeout(s.timer);
   s.pending?.abort();
   // The server retires this ID even if close overtakes a delayed open.
   closing=request(s,'close').catch(()=>{});
  }
  function failed(s){
   if(s!==owner)return;
   stop();
   ui.status('error',window.WujiLocale?.lang==='en'?'Simulation unavailable. Try again.':'仿真暂时不可用，请重试。');
  }
  function schedule(s){
   if(owner!==s||!s.ready||s.pending)return;
   clearTimeout(s.timer);
   const ping=ui.values().mode==='paused'&&!s.dirty;
   const delay=ping?8000:Math.max(0,Math.ceil(s.next-performance.now()));
   s.timer=setTimeout(()=>tick(s,ping),delay);
  }
  async function tick(s,ping){
   if(owner!==s)return;
   try{
    if(ping)await request(s,'ping');
    else{
     const input=ui.values(),reset=s.reset;
     s.reset=s.dirty=false;
     s.next=performance.now()+period;
     const result=await request(s,'frame',{...input,reset});
     if(owner!==s)return;
     if(!result.jpeg)throw new Error();
     const now=performance.now();
     if(input.mode==='paused'){
      s.fps=0;s.count=0;s.start=0;
     }else if(!s.start)s.start=now;
     else{
      s.count++;
      if(now-s.start>=1000){
       s.fps=1000*s.count/(now-s.start);s.count=0;s.start=now;
      }
     }
     if(!s.reset)ui.frame(result,s.fps);
    }
    schedule(s);
   }catch{failed(s)}
  }
  async function open(){
   stop();
   if(dead)return;
   if(document.hidden){ui.status('paused');return;}
   ui.status('loading');
   const at=epoch;
   await closing;
   if(dead||at!==epoch)return;
   const s=owner={id:sessionId(),next:0,count:0,fps:0,start:0,dirty:true,reset:false};
   try{
    await request(s,'open',{side});
    if(owner!==s)return;
    s.ready=true;
    ui.status('ready');schedule(s);
   }catch{failed(s)}
  }
  function change(event){
   if(dead)return;
   if(event.action==='side')side=event.side;
   if(event.action==='side'||event.action==='retry'){void open();return;}
   if(!owner)return;
   owner.dirty=true;
   if(event.action==='reset')owner.reset=true;
   schedule(owner);
  }
  function destroy(){
   if(dead)return;
   dead=true;
   window.removeEventListener('pagehide',destroy);
   document.removeEventListener('visibilitychange',open);
   stop();ui.destroy();
  }
  window.addEventListener('pagehide',destroy);
  document.addEventListener('visibilitychange',open);
  void open();
  return {destroy};
 }
 window.WujiPhysicsBridge=Object.freeze({start});
})();

/* Group ordinary release checks only. Each card keeps its own recovery and install actions. */
(()=>{
 'use strict';
 const host=document.getElementById('settings-updates');
 if(!host||!window.WujiSettings)return;
 const bar=document.createElement('div'),all=document.createElement('button');
 bar.className='update-card update-checks';
 all.id='check-all-updates';all.type='button';all.className='primary';
 bar.append(all);host.prepend(bar);
 const checks=new Map();
 let pending=false;
 function targets(){
  return [...checks.values()].filter(({button})=>host.contains(button));
 }
 function render(){
  const group=targets(),eligible=group.filter(({button})=>!button.disabled);
  const en=window.WujiLocale?.lang==='en';
  bar.hidden=!group.length;
  all.disabled=pending||!eligible.length;
  all.textContent=pending?(en?'Checking…':'正在检查…'):
   eligible.length===3?(en?'Check all updates':'检查全部更新'):(en?'Check updates':'检查更新');
 }
 window.WujiSettings.setCheck=(button,run)=>{
  if(run&&host.contains(button)){
   checks.set(button,{button,run});
   button.hidden=true;
  }else{
   checks.delete(button);
   button.hidden=false;
  }
  render();
 };
 all.onclick=async()=>{
  if(pending||all.disabled)return;
  const batch=targets().filter(({button})=>!button.disabled);
  pending=true;render();
  try{
   await Promise.allSettled(batch.map(async item=>{
    // A component may have gone offline or moved into its standalone sheet.
    if(checks.get(item.button)===item&&!item.button.disabled&&host.contains(item.button))await item.run();
   }));
  }finally{pending=false;render();}
 };
 window.addEventListener('wuji-language',render);
 render();
})();

// One read-only cross-check. Never infer a firmware version from the model.
(() => {
 'use strict';
 const sn=d=>d?.sn||d?.serial;
 const instant=x=>typeof x==='number'&&Number.isFinite(x)?x*(x<1e12?1000:1):Date.parse(x||'');
 function read(inv,fw,now){
  const all=Array.isArray(inv?.devices)?inv.devices:[], ttl=inv?.ttl_s>0?Math.min(inv.ttl_s,30):30;
  const rows=[];
  for(const d of all){
   const serial=sn(d);
   if(typeof serial!=='string'||!serial)continue;
   const age=now-instant(d.last_seen);
   const conflict=d.conflict||d.address_conflicts?.length||all.filter(r=>sn(r)===serial).length!==1;
   const fresh=!conflict&&!inv.error&&!d.stale&&!d.pending_review&&age>=0&&age<ttl*1000;
   const record=fw?.device,when=instant(fw?.checked_at);
   const match=fresh&&sn(record)===serial&&d.kind===record.kind&&d.generation&&d.generation===record.generation&&
    (!d.side||!record.side||d.side===record.side)&&(!d.hardware_revision||!record.hardware_revision||d.hardware_revision===record.hardware_revision);
   const version=match&&!fw.busy&&!fw.error&&['verified','checked','up_to_date','available'].includes(fw.phase)&&
    when>0&&when<=now&&/^\d+\.\d+\.\d+$/.test(fw.current_version)?fw.current_version:null;
   rows.push({serial,conflict:!!conflict,fresh,version,when:version?when:null,kind:d.kind,generation:d.generation,
    selectable:fresh&&d.selectable===true&&(inv.scanning!==true||inv.discovery_interruptible===true),side:d.side,revision:d.hardware_revision});
  }
  return {rows,issue:inv?.error||inv?.network_notice||inv?.blocked_reason||'',scanning:inv?.scanning===true};
 }
 globalThis.WujiHealth=Object.freeze({read});
})();

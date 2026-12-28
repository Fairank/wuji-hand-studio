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
 // Display a version comparison only. This does not identify or authorize a device.
 function numericVersion(value){
  if(typeof value!=='string'||!/^\d{1,4}\.\d{1,3}\.\d{1,3}$/.test(value))return null;
  const [a,b,c]=value.split('.').map(Number);
  return (a*1000+b)*1000+c;
 }
 function components(cli,sdk){
  const current=cli?.current,proof=sdk?.proof;
  return {
   cli:!cli?.busy&&!cli?.update?.recovery_required&&current?.validated===true&&numericVersion(current.version)!==null?current.version:null,
   sdk:!sdk?.busy&&!sdk?.error&&!sdk?.recovery_required&&sdk?.context_current!==false&&sdk?.catalog_current!==false&&
    proof?.available===true&&proof.api_compatible===true&&numericVersion(proof.version)!==null?proof.version:null
  };
 }
 function compatibility(row,cli,sdk){
  if(!row?.fresh||row.conflict)return null;
  const hand=row.kind==='hand'&&row.generation==='hand2';
  if(hand&&row.revision==='2.1')return 'archived';
  if(!(hand&&['2.2','2.3'].includes(row.revision))&&!(row.kind==='glove'&&['1.0','1.3'].includes(row.revision)))return null;
  const checked=components(cli,sdk);
  if(!checked.cli||!checked.sdk)return 'components_unknown';
  if([checked.cli,checked.sdk].some(v=>numericVersion(v)<numericVersion('2026.12.21')))return 'components_old';
  const fw=numericVersion(row.version);
  if(fw===null)return 'firmware_unknown';
  if(fw<numericVersion(hand?'3.3.0':'1.2.0'))return hand?'hand_older':'glove_older';
  return 'baseline';
 }
 globalThis.WujiHealth=Object.freeze({read,components,compatibility});
})();

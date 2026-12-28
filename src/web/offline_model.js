// Offline playback has no command or connection transport.
(() => {
 'use strict';
 // Older logs reused the mode read at connection. After a mode switch even
 // a plausible field name cannot establish the unit without a frame check.
 function effort(row,joint){
  const fields=['effort_A','effort_Nm','effort_raw'].filter(k=>joint[k]!=null);
  if(fields.length!==1||!Number.isFinite(joint[fields[0]]))return [null,null];
  const key=fields[0],value=joint[key],mode=row.control_mode;
  if(row.effort_verified!==true)return [value,null];
  const unit=key==='effort_A'&&['Mit','mit','legacy'].includes(mode)?'A':
    key==='effort_Nm'&&['MitV2','mit_v2','Position','position'].includes(mode)?'N*m':null;
  const stated=row.effort_unit??row.units?.effort;
  return [value,stated==null||stated===unit||unit==='N*m'&&stated==='N·m'?unit:null];
 }
 function jsonl(text) {
  const nids=[],frames=[];
  let origin=null,last=null;
  for(const line of text.split(/\r?\n/)){
   if(!line.trim())continue;
   const row=JSON.parse(line),{host_s:t,joints}=row;
   if(!Number.isFinite(t)||t<0||(last!==null&&t<=last)||!Array.isArray(joints)||!joints.length||joints.length>20)throw Error('frame');
   if(origin===null)origin=t;
   const seen=new Set(),angles=[],efforts=[],units=[];
   for(const joint of joints){
    const {nid,position_rad:q}=joint;
    if(!Number.isInteger(nid)||nid<0||nid>65535||seen.has(nid)||!Number.isFinite(q)||Math.abs(q)>7)throw Error('joint');
    seen.add(nid);
    if(!nids.includes(nid))nids.push(nid);
    if(nids.length>20)throw Error('mixed record');
    const idx=nids.indexOf(nid);
    angles[idx]=q;[efforts[idx],units[idx]]=effort(row,joint);
   }
   last=t;
   frames.push([t-origin,angles,efforts,units]);
   if(frames.length>40000)throw Error('limit');
  }
  if(frames.length<2)throw Error('empty');
  return {nids,frames,format:'JSONL'};
 }
 function mcap(recording){
  const {nids,frames,serial}=recording;
  if(typeof serial!=='string'||!serial||!Array.isArray(nids)||!nids.length||nids.length>20||new Set(nids).size!==nids.length||
   nids.some(n=>!Number.isInteger(n)||n<0||n>65535)||!Array.isArray(frames)||!frames.length||frames.length>100000||frames[0][0]!==0)throw Error('recording');
  let last=0;
  for(const frame of frames){
   if(!Array.isArray(frame)||frame.length!==4)throw Error('frame');
   const [t,q,values,units]=frame;
   if(!Number.isFinite(t)||t<last||![q,values,units].every(a=>Array.isArray(a)&&a.length===nids.length)||
    q.some(v=>v!==null&&!Number.isFinite(v))||values.some(v=>v!==null&&!Number.isFinite(v))||
    units.some(v=>v!==null&&v!=='A'&&v!=='N*m'))throw Error('sample');
   last=t;
  }
  return {nids,frames,serial,format:'MCAP'};
 }
 function overlay({nids,frames},selected){
  const out=new Map(nids.filter(n=>selected===undefined||n===selected).map(n=>[n,[]]));
  for(const [t,angles] of frames){
   if(t>4)break;
   nids.forEach((n,i)=>{if(out.has(n)&&Number.isFinite(angles[i]))out.get(n).push([t,angles[i]]);});
  }
  for(const [key,points] of out)if(points.length<2)out.delete(key);
  return out;
 }
 function parse(text){return overlay(jsonl(text));}
 function at(points,t){
  if(!points?.length||t<points[0][0]||t>points.at(-1)[0]+1e-8)return null;
  let a=0,b=points.length-1;
  while(a<b){const mid=Math.ceil((a+b)/2);if(points[mid][0]<=t+1e-8)a=mid;else b=mid-1;}
  return t-points[a][0]<=.02000001?points[a][1]:null;
 }
 function nearest(frames,t){
  let a=0,b=frames.length-1;
  while(a<b){const mid=Math.floor((a+b)/2);if(frames[mid][0]<t)a=mid+1;else b=mid;}
  return a>0&&t-frames[a-1][0]<frames[a][0]-t?a-1:a;
 }
 globalThis.WujiOffline=Object.freeze({traces:globalThis.WujiTraces,parse,at,jsonl,mcap,overlay,nearest});
})();

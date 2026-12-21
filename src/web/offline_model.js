// Offline playback has no command or connection transport.
(() => {
 'use strict';
 function parse(text) {
  const out=new Map();
  let origin=null,last=null,count=0;
  for(const line of text.split(/\r?\n/)){
   if(!line.trim())continue;
   const {host_s:t,joints}=JSON.parse(line);
   if(!Number.isFinite(t)||t<0||(last!==null&&t<=last)||!Array.isArray(joints)||!joints.length||joints.length>20)throw Error('frame');
   if(origin===null)origin=t;
   const seen=new Set();
   for(const {nid,position_rad:q} of joints){
    if(!Number.isInteger(nid)||nid<0||nid>65535||seen.has(nid)||!Number.isFinite(q)||Math.abs(q)>7)throw Error('joint');
    seen.add(nid);
    if(!out.has(nid))out.set(nid,[]);
    if(out.size>20)throw Error('mixed record');
    if(t-origin<=4)out.get(nid).push([t-origin,q]);
   }
   last=t;
   if(++count>40000)throw Error('limit');
  }
  for(const [key,points] of out)if(points.length<2)out.delete(key);
  if(!out.size)throw Error('empty');
  return out;
 }
 function at(points,t){
  if(!points?.length||t<points[0][0]||t>points.at(-1)[0]+1e-8)return null;
  let a=0,b=points.length-1;
  while(a<b){const mid=Math.ceil((a+b)/2);if(points[mid][0]<=t+1e-8)a=mid;else b=mid-1;}
  return t-points[a][0]<=.02000001?points[a][1]:null;
 }
 globalThis.WujiOffline=Object.freeze({traces:globalThis.WujiTraces,parse,at});
})();

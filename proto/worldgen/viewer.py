"""Eigenstaendiger HTML-Viewer (Canvas, Zoom/Pan, Tooltip, Legende). Keine externen Ressourcen.

800x800 Kacheln werden einmal in ein Offscreen-Canvas gerendert; pro Frame wird nur der
sichtbare Ausschnitt gezeichnet.
"""
from __future__ import annotations

TEMPLATE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<title>Startgebiet Seed __SEED__</title>
<style>
html,body{margin:0;height:100%;background:#15171c;color:#ddd;font:13px system-ui,sans-serif;overflow:hidden}
#wrap{display:flex;height:100%}
#cv{flex:1;display:block;cursor:grab;min-width:0}
#side{width:250px;padding:10px;background:#1d2027;overflow:auto;box-sizing:border-box}
#side h3{margin:8px 0 4px;font-size:13px;color:#fff}
button{background:#2b3140;color:#eee;border:1px solid #556;border-radius:4px;padding:5px 8px;margin:2px 4px 2px 0;cursor:pointer}
button:hover{background:#39425a}
.row{display:flex;align-items:center;margin:2px 0}
.sw{width:14px;height:14px;margin-right:6px;border:1px solid #000;flex:none}
#tip{position:fixed;pointer-events:none;background:rgba(10,10,14,.92);border:1px solid #555;
padding:6px 8px;border-radius:4px;white-space:pre;display:none;max-width:360px;z-index:5;font-size:12px}
</style></head><body>
<div id="wrap"><canvas id="cv"></canvas><div id="side"></div></div>
<div id="tip"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
"use strict";
const D=JSON.parse(document.getElementById('data').textContent);
const N=D.width,TM=D.tile_m;
const GC={grass:'#5b8c4a',park_grass:'#4f8a3c',asphalt:'#3a3a3f',sidewalk:'#9a9a9a',path:'#c9b88a',
driveway:'#7d7d82',lot:'#6e6e73',floor:'#d8c9a8',canopy:'#8fa3b8',buffer:'#466e3c',carport:'#aaaa96'};
const SC={wall:'#1b1b1b',door:'#8b5a2b',window:'#7ec8e3',fence:'#a67c52',hedge:'#2f6b2f',tree:'#2e5e22',post:'#000'};
const SHOPFLOOR='#cfe0e8',INDFLOOR='#cdcdb8';
const OC={container:'#c0792a',plain:'#8a6a9a',remains:'#d62d2d',fuel_pump:'#e5c100',car:'#4a78c2'};
const gl=D.legend.ground,sl=D.legend.struct;
function b64(s){const b=atob(s),a=new Uint8Array(b.length);for(let i=0;i<b.length;i++)a[i]=b.charCodeAt(i);return a}
const GR=b64(D.ground),ST=b64(D.struct);
function hex(c){return [parseInt(c.substr(1,2),16),parseInt(c.substr(3,2),16),parseInt(c.substr(5,2),16)]}
// Lookup-Raster aus Rechteck-Listen
const BLD=new Int16Array(N*N).fill(-1),ROOM=new Int16Array(N*N).fill(-1),OBJ=new Int32Array(N*N).fill(-1),PLOT=new Int16Array(N*N).fill(-1);
function fillR(a,x,y,w,h,v){for(let j=y;j<y+h;j++)a.fill(v,j*N+x,j*N+x+w)}
D.plots.forEach(p=>fillR(PLOT,p.x,p.y,p.w,p.h,p.id));
D.buildings.forEach(b=>b.frame==null&&fillR(BLD,b.rect[0],b.rect[1],b.rect[2],b.rect[3],b.id));
D.rooms.forEach(r=>r.frame==null&&r.rects.forEach(q=>fillR(ROOM,q[0],q[1],q[2],q[3],r.id)));
D.objects.forEach(o=>o.frame==null&&fillR(OBJ,o.x,o.y,o.w,o.h,o.id));
function objColor(o){if(o.type==='remains')return OC.remains;if(o.type==='fuel_pump')return OC.fuel_pump;
if(o.type==='car')return OC.car;return o.loot_tag?OC.container:OC.plain}
const off=document.createElement('canvas');off.width=N;off.height=N;
const octx=off.getContext('2d');const img=octx.createImageData(N,N);
const gcol=gl.map(n=>hex(GC[n]||'#ff00ff')),scol=sl.map(n=>n&&n!=='frame'?hex(SC[n]||'#ff00ff'):null);
const IND={electronics_factory:1,metal_works:1,car_repair:1,warehouse:1};
for(let i=0;i<N*N;i++){
 let c=gcol[GR[i]];
 if(gl[GR[i]]==='floor'){const b=BLD[i];if(b>=0){const B=D.buildings[b];
  c=hex(B.start?'#f3e3a0':(B.type==='house'||B.type==='garage'?GC.floor:(IND[B.type]?INDFLOOR:SHOPFLOOR)))}}
 if(ST[i]&&scol[ST[i]])c=scol[ST[i]];
 const o=OBJ[i];if(o>=0)c=hex(objColor(D.objects[o]));
 const k=i*4;img.data[k]=c[0];img.data[k+1]=c[1];img.data[k+2]=c[2];img.data[k+3]=255}
octx.putImageData(img,0,0);
const cv=document.getElementById('cv'),ctx=cv.getContext('2d'),tip=document.getElementById('tip');
let s=1,ox=0,oy=0,hov=null,drag=null,fitS=1,pending=false;
function sched(){if(!pending){pending=true;requestAnimationFrame(()=>{pending=false;draw()})}}
function resize(){cv.width=cv.clientWidth;cv.height=cv.clientHeight;sched()}
function fit(){fitS=Math.min(cv.width,cv.height)/N;s=fitS;ox=(cv.width-N*s)/2;oy=(cv.height-N*s)/2}
function gotoStart(){const ps=D.player_start;if(!ps)return;s=Math.max(fitS,Math.min(40,Math.min(cv.width,cv.height)/(60/TM)));
 ox=cv.width/2-(ps[0]+1)*s;oy=cv.height/2-(ps[1]+1)*s;sched()}
function nice(m){const p=Math.pow(10,Math.floor(Math.log10(m))),f=m/p;return (f>=5?5:f>=2?2:1)*p}
function draw(){ctx.fillStyle='#15171c';ctx.fillRect(0,0,cv.width,cv.height);
 // nur sichtbaren Ausschnitt zeichnen
 let x0=Math.max(0,Math.floor(-ox/s)),y0=Math.max(0,Math.floor(-oy/s));
 let x1=Math.min(N,Math.ceil((cv.width-ox)/s)),y1=Math.min(N,Math.ceil((cv.height-oy)/s));
 if(x1<=x0||y1<=y0)return;
 ctx.imageSmoothingEnabled=false;
 ctx.drawImage(off,x0,y0,x1-x0,y1-y0,ox+x0*s,oy+y0*s,(x1-x0)*s,(y1-y0)*s);
 if(s>=10){ctx.strokeStyle='rgba(0,0,0,.18)';ctx.lineWidth=1;ctx.beginPath();
  for(let x=x0;x<=x1;x++){ctx.moveTo(ox+x*s,oy+y0*s);ctx.lineTo(ox+x*s,oy+y1*s)}
  for(let y=y0;y<=y1;y++){ctx.moveTo(ox+x0*s,oy+y*s);ctx.lineTo(ox+x1*s,oy+y*s)}
  ctx.stroke()}
 const sb=D.buildings[D.start_building];
 if(sb){const r=sb.rect;ctx.strokeStyle='#ffd400';ctx.lineWidth=Math.max(2,Math.min(4,s*1.5));
  ctx.strokeRect(ox+r[0]*s-2,oy+r[1]*s-2,r[2]*s+4,r[3]*s+4)}
 const ps=D.player_start;if(ps){ctx.fillStyle='#00e5ff';ctx.strokeStyle='#000';ctx.lineWidth=1;
  ctx.beginPath();ctx.arc(ox+(ps[0]+1)*s,oy+(ps[1]+1)*s,Math.max(4,s*1),0,7);ctx.fill();ctx.stroke()}
 if(hov){ctx.strokeStyle='#fff';ctx.lineWidth=1;ctx.strokeRect(ox+hov[0]*s,oy+hov[1]*s,Math.max(1,s),Math.max(1,s))}
 // Massstabsleiste (Meter)
 const pxm=s/TM,m=nice(110/pxm),w=m*pxm;
 ctx.fillStyle='rgba(0,0,0,.6)';ctx.fillRect(10,cv.height-34,w+20,26);
 ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(20,cv.height-18);ctx.lineTo(20+w,cv.height-18);
 ctx.moveTo(20,cv.height-23);ctx.lineTo(20,cv.height-13);ctx.moveTo(20+w,cv.height-23);ctx.lineTo(20+w,cv.height-13);ctx.stroke();
 ctx.fillStyle='#fff';ctx.font='12px system-ui';ctx.fillText(m+' m',24,cv.height-24)}
function tileAt(ev){const r=cv.getBoundingClientRect();const x=Math.floor((ev.clientX-r.left-ox)/s),y=Math.floor((ev.clientY-r.top-oy)/s);
 return(x>=0&&y>=0&&x<N&&y<N)?[x,y]:null}
function describe(x,y){const L=[];const i=y*N+x;const g=gl[GR[i]];const sc=ST[i];
 L.push('Kachel ('+x+','+y+')  =  ('+(x*TM).toFixed(2)+' m, '+(y*TM).toFixed(2)+' m)');
 L.push('Boden: '+g+(sc?'  Struktur: '+sl[sc]:''));
 const b=BLD[i];if(b>=0){const B=D.buildings[b];L.push('Gebaeude: '+B.name+' ['+B.template+'] #'+b+(B.start?'  (STARTHAUS)':''))}
 const r=ROOM[i];if(r>=0)L.push('Raum: '+D.rooms[r].name);
 const p=PLOT[i];if(p>=0)L.push('Grundstueck #'+p+' ('+D.plots[p].zone+')');
 const o=OBJ[i];if(o>=0){const O=D.objects[o];L.push('Objekt: '+O.type+' '+(O.w*TM).toFixed(2)+' x '+(O.h*TM).toFixed(2)+' m'+(O.loot_tag?'  loot_tag='+O.loot_tag:''));
  if(O.contents){L.push('Inhalt:');O.contents.forEach(c=>L.push('  '+c.count+' x '+c.item))}}
 D.loose_items.forEach(l=>{if(l.x===x&&l.y===y)L.push('Lose Gegenstaende: '+l.items.join(', '))});
 if(D.player_start&&x>=D.player_start[0]&&x<D.player_start[0]+2&&y>=D.player_start[1]&&y<D.player_start[1]+2)L.push('Spielerstart (Figur 2x2 Kacheln = 0,5 m)');
 return L.join('\n')}
cv.addEventListener('mousemove',ev=>{
 if(drag){ox+=ev.clientX-drag[0];oy+=ev.clientY-drag[1];drag=[ev.clientX,ev.clientY];sched();return}
 const t=tileAt(ev);hov=t;sched();
 if(t){tip.style.display='block';tip.textContent=describe(t[0],t[1]);
  tip.style.left=Math.min(ev.clientX+14,innerWidth-380)+'px';tip.style.top=Math.max(4,Math.min(ev.clientY+14,innerHeight-tip.offsetHeight-8))+'px'}
 else tip.style.display='none'});
cv.addEventListener('mousedown',ev=>{drag=[ev.clientX,ev.clientY];cv.style.cursor='grabbing'});
addEventListener('mouseup',()=>{drag=null;cv.style.cursor='grab'});
cv.addEventListener('mouseleave',()=>{hov=null;tip.style.display='none';sched()});
cv.addEventListener('wheel',ev=>{ev.preventDefault();const r=cv.getBoundingClientRect();
 const mx=ev.clientX-r.left,my=ev.clientY-r.top;const k=ev.deltaY<0?1.2:1/1.2;
 const ns=Math.min(40,Math.max(fitS*0.8,s*k));ox=mx-(mx-ox)*ns/s;oy=my-(my-oy)*ns/s;s=ns;sched()},{passive:false});
const side=document.getElementById('side');
function btn(label,fn){const b=document.createElement('button');b.textContent=label;b.onclick=fn;side.appendChild(b)}
const ti=document.createElement('div');ti.innerHTML='<b>Startgebiet</b> Seed '+D.seed+'<br>'+N+' x '+N+' Kacheln = '+(N*TM)+' x '+(N*TM)+' m (1 Kachel = '+TM+' m)<br>'+D.buildings.length+' Gebaeude';side.appendChild(ti);
btn('Zum Starthaus (H)',gotoStart);btn('Gesamtkarte (G)',()=>{fit();sched()});
addEventListener('keydown',e=>{if(e.key==='h'||e.key==='H')gotoStart();else if(e.key==='g'||e.key==='G'){fit();sched()}});
function leg(title,map,labels){const h=document.createElement('h3');h.textContent=title;side.appendChild(h);
 Object.keys(map).forEach(k=>{const r=document.createElement('div');r.className='row';
  const w=document.createElement('div');w.className='sw';w.style.background=map[k];
  const t=document.createElement('span');t.textContent=(labels&&labels[k])||k;r.appendChild(w);r.appendChild(t);side.appendChild(r)})}
leg('Boden',GC);leg('Struktur',SC);
leg('Objekte',{'Behaelter (loot_tag)':OC.container,'Moebel':OC.plain,'remains':OC.remains,'Auto':OC.car,'fuel_pump':OC.fuel_pump});
leg('Gebaeudeboden',{'Wohnhaus':GC.floor,'Laden':SHOPFLOOR,'Industrie':INDFLOOR,'Starthaus':'#f3e3a0'});
const hp=document.createElement('p');hp.textContent='Starthaus: gelber Rahmen, Spielerstart: cyan. Mausrad = Zoom, Ziehen = Verschieben, Hover = Details inkl. Meter-Koordinaten.';side.appendChild(hp);
addEventListener('resize',()=>{const was=s===fitS;resize();if(was){fit();sched()}});
function initView(){resize();if(cv.width>0&&cv.height>0){fit();sched()}else{requestAnimationFrame(initView)}}
addEventListener('load',initView);
</script></body></html>
"""


def render_html(data_json: str, seed: int) -> str:
    safe = data_json.replace("<", "\\u003c")
    return TEMPLATE.replace("__SEED__", str(seed)).replace("__DATA__", safe)

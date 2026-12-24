"use strict";
const $ = id => document.getElementById(id);
let snapshot, selected, last, messageTimer, sortKey="created", sortDirection=-1, page=1, pending=false, revision=0;
const api = async (path, data) => {
  const r=await fetch(path,data===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  const result=await r.json();
  if(!r.ok)throw new Error(result.error||"Request failed");
  return result;
};
const stamp=unix=>new Date(unix*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"});
const formatChartTime=(unix, span)=>new Date(unix*1000).toLocaleString([],span>86400?{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"}:{hour:"2-digit",minute:"2-digit",second:span<300?"2-digit":undefined});
const label=s=>({"dead-letter":"Dead letter",delivered:"Delivered",retrying:"Retrying",queued:"Queued",accepted:"Accepted",duplicate:"Duplicate suppressed",replay:"Replay scheduled"}[s]||s);
const modeHints={healthy:"Delivered on the first attempt.",flaky:"First attempt fails; automatic retry succeeds.",offline:"Three failures move an event to dead letter."};
function toast(message){$("toast").textContent=message;$("toast").classList.add("visible");clearTimeout(messageTimer);messageTimer=setTimeout(()=>$("toast").classList.remove("visible"),3500)}
function cell(tr,str){const td=document.createElement("td");td.textContent=str;tr.append(td);return td}
function badge(status){const element=document.createElement("span");element.className="badge "+status;element.textContent=label(status);return element}
function renderChart(){
 const events=snapshot.recent;
 const now=snapshot.now||Date.now()/1000;
 const startRaw=events.length?Math.min(...events.map(e=>e.created)):now;
 const endRaw=events.length?Math.max(...events.map(e=>e.created)):now;
 const start=Math.floor(startRaw);
 const step=Math.max(5,Math.ceil((endRaw-start+0.001)/12));
 const span=step*12;
 const bins=Array.from({length:12},()=>({delivered:0,queued:0,"dead-letter":0}));
 for(const e of events){const bin=bins[Math.max(0,Math.min(11,Math.floor((e.created-start)/step)))];bin[e.status==="delivered"?"delivered":e.status==="dead-letter"?"dead-letter":"queued"]++}
 const top=Math.max(3,Math.ceil(Math.max(0,...bins.map(b=>Object.values(b).reduce((a,v)=>a+v,0)))/3)*3);
 const scale=$("chartScale");scale.replaceChildren(...[top,top*2/3,top/3,0].map(v=>{const s=document.createElement("span");s.textContent=v;return s}));
 const plot=$("plot");plot.replaceChildren(...bins.map((b,i)=>{
   const bar=document.createElement("div");bar.className="bucket";const stack=document.createElement("div");stack.className="stack";
   const total=Object.values(b).reduce((a,v)=>a+v,0);stack.style.height=(total/top*100)+"%";
   for(const [state,count] of Object.entries(b)){if(count){const segment=document.createElement("div");segment.className="bar "+state;segment.style.height=(count/total*100)+"%";stack.append(segment)}}
   bar.append(stack);bar.title=formatChartTime(start+step*i,span)+" – "+total+" events ("+b.delivered+" delivered, "+b.queued+" in progress, "+b["dead-letter"]+" dead letter)";return bar;
 }));
 $("chartLabels").replaceChildren(...[start,start+4*step,start+8*step,start+span].map(v=>{const el=document.createElement("span");el.textContent=formatChartTime(v,span);return el}));
 $("chart").setAttribute("aria-label","Arrival volume for "+events.length+" recent events; "+bins.reduce((a,b)=>a+b.delivered,0)+" delivered, "+bins.reduce((a,b)=>a+b.queued,0)+" in progress, "+bins.reduce((a,b)=>a+b["dead-letter"],0)+" dead letter.");
}
function render(){
 const c=snapshot.counts,s=snapshot.stats;
 $("total").textContent=snapshot.total;$("delivered").textContent=c.delivered||0;
 $("rate").textContent=(snapshot.total?Math.round(100*(c.delivered||0)/snapshot.total):0)+"%";
 $("inflight").textContent=(c.queued||0)+(c.retrying||0);$("dead").textContent=c["dead-letter"]||0;
 $("dupes").textContent=s.duplicates||0;$("rejected").textContent=s.rejected||0;$("attemptCount").textContent=s.attempts||0;
 const track=$("rateTrack").children;[c.delivered||0,(c.queued||0)+(c.retrying||0),c["dead-letter"]||0].forEach((n,i)=>track[i].style.width=(snapshot.total?n/snapshot.total*100:0)+"%");
 document.querySelectorAll("[data-mode]").forEach(b=>{const active=b.dataset.mode===snapshot.mode;b.classList.toggle("active",active);b.setAttribute("aria-pressed",String(active))});
 $("modeDesc").textContent=modeHints[snapshot.mode];
 const state=$("filter").value, rows=snapshot.events;
 page=snapshot.page;
 const focused=document.activeElement?.dataset?.id;
 const scroll=document.querySelector(".tablewrap").scrollTop;
 document.querySelectorAll("[data-facet]").forEach(b=>{const active=b.dataset.facet===state;b.classList.toggle("active",active);b.setAttribute("aria-pressed",String(active))});$("eventsBody").replaceChildren();$("empty").hidden=rows.length>0;
 for(const e of rows){
   const tr=document.createElement("tr");tr.dataset.id=e.id;tr.tabIndex=0;tr.setAttribute("aria-label",e.type+" "+e.id+", "+label(e.status));
   if(e.id===selected)tr.classList.add("selected");
   cell(tr,"").append(badge(e.status));const td=cell(tr,""),name=document.createElement("span"),id=document.createElement("span");
   name.className="event-type";name.textContent=e.type;id.className="event-id";id.textContent=e.id;td.append(name,id);
   cell(tr,e.attempts+"/3");cell(tr,stamp(e.created));
   const choose=()=>{selected=e.id;render();detail().catch(x=>toast(x.message))};
   tr.onclick=choose;tr.onkeydown=event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();choose()}};
   $("eventsBody").append(tr);
   if(e.id===focused)tr.focus({preventScroll:true});
 }
 document.querySelector(".tablewrap").scrollTop=scroll;
 const from=rows.length?(page-1)*snapshot.size+1:0;
 $("tableFoot").textContent=from+"–"+(from?from+rows.length-1:0)+" of "+snapshot.matching+" matching";
 $("pageNumber").textContent=page+" / "+snapshot.pages;
 $("prevPage").disabled=page<=1;
 $("nextPage").disabled=page>=snapshot.pages;
 document.querySelectorAll("[data-sort]").forEach(b=>{const active=b.dataset.sort===sortKey;b.querySelector("span").textContent=active?(sortDirection===1?"↑":"↓"):"";b.closest("th").setAttribute("aria-sort",active?(sortDirection===1?"ascending":"descending"):"none")});
 renderChart();
}
async function detail(){
 if(!selected)return;
 const id=selected,result=await api("/api/events/"+encodeURIComponent(id));if(id!==selected)return;
 const e=result.event;$("inspectEmpty").hidden=true;$("inspectContent").hidden=false;
 $("inspectTitle").textContent=e.type;$("inspectId").textContent=e.id;$("inspectTime").textContent=stamp(e.created);
 $("inspectAttempts").textContent=e.attempts+" / 3";$("inspectReplays").textContent=e.replays;
 $("detailBadge").replaceChildren(badge(e.status));$("payload").textContent=JSON.stringify(JSON.parse(e.payload),null,2);$("payloadPreview").textContent=$("payload").textContent;
 $("replay").hidden=e.status!=="dead-letter";
 $("timeline").replaceChildren(...result.timeline.map(a=>{
   const li=document.createElement("li"),title=document.createElement("b"),time=document.createElement("time"),sub=document.createElement("small");
   if(a.action==="dead-letter")li.className="failed";else if(a.action==="retrying")li.className="retry";
   title.textContent=label(a.action);time.textContent=stamp(a.at);time.dateTime=new Date(a.at*1000).toISOString();sub.textContent=a.detail;li.append(title,time,sub);return li;
 }));
}
let busy=false;
async function refresh(){
 if(busy){pending=true;return}busy=true;
 const rev=revision;
 try{
   const params=new URLSearchParams({q:$("search").value.trim(),state:$("filter").value,sort:sortKey,direction:sortDirection===1?"asc":"desc",page:String(page),size:"25"});
   const data=await api("/api/state?"+params);
   if(rev!==revision)return;
   snapshot=data;$("connection").textContent="Connected";
   if(!selected&&snapshot.events.length)selected=snapshot.events[0].id;
   render();await detail();
 }catch(e){$("connection").textContent="Reconnecting"}finally{busy=false;if(pending){pending=false;refresh()}}
}
function changeQuery(reset=true){
 if(reset)page=1;
 document.querySelector(".tablewrap").scrollTop=0;
 revision++;
 refresh();
}
async function action(path,data,success){
 try{
   const result=await api(path,data);
   if(result.id){last=result.id;selected=result.id;$("duplicate").disabled=false;$("filter").value="";$("search").value="";sortKey="created";sortDirection=-1;page=1}
   toast(success);changeQuery(false);
 }catch(e){toast(e.message)}
}
function chooseTab(payload){
 $("payloadButton").setAttribute("aria-selected",String(payload));$("timelineButton").setAttribute("aria-selected",String(!payload));$("payloadTab").hidden=!payload;$("timelineTab").hidden=payload;document.querySelector(".payload-summary").hidden=payload;
}
$("timelineButton").onclick=()=>chooseTab(false);$("payloadButton").onclick=()=>chooseTab(true);
$("refresh").onclick=refresh;
$("jumpSimulator").onclick=()=>{$("simulator").scrollIntoView({block:"nearest"});$("kind").focus({preventScroll:true})};
$("send").onclick=()=>action("/api/demo",{type:$("kind").value},"Signed event accepted.");
$("duplicate").onclick=()=>action("/api/demo",{duplicate:last},"Duplicate suppressed.");
$("replay").onclick=()=>action("/api/events/"+encodeURIComponent(selected)+"/replay",{},"Replay scheduled.");
document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>action("/api/mode",{mode:b.dataset.mode},"Destination: "+b.dataset.mode+"."));
document.querySelectorAll("[data-sort]").forEach(b=>b.onclick=()=>{if(sortKey===b.dataset.sort)sortDirection*=-1;else{sortKey=b.dataset.sort;sortDirection=sortKey==="created"?-1:1;}changeQuery()});
document.querySelectorAll("[data-facet]").forEach(b=>b.onclick=()=>{$("filter").value=b.dataset.facet;changeQuery()});
if(matchMedia("(max-width: 800px)").matches)document.querySelector(".side-stats").open=false;
$("filter").onchange=()=>changeQuery();$("search").oninput=()=>changeQuery();
$("prevPage").onclick=()=>{if(page>1){page--;changeQuery(false)}};
$("nextPage").onclick=()=>{if(snapshot&&page<snapshot.pages){page++;changeQuery(false)}};
refresh();setInterval(refresh,900);

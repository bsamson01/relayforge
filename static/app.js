"use strict";
const $ = id => document.getElementById(id);
let snapshot, selected, last, messageTimer;
const api = async (path, data) => {
  const r = await fetch(path, data === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  const result = await r.json();
  if (!r.ok) throw new Error(result.error || "Request failed");
  return result;
};
function toast(message) {
  $("toast").textContent = message; $("toast").classList.add("visible");
  clearTimeout(messageTimer); messageTimer=setTimeout(()=> $("toast").classList.remove("visible"),3500);
}
const cell = (tr, str) => {const c=document.createElement("td");c.textContent=str;tr.append(c);return c;};
const stamp = unix => new Date(unix*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"});
const hints = {
 healthy:["Healthy destination","All events are delivered on the first attempt."],
 flaky:["Intermittent destination","First attempt fails with 503. Automatic retry succeeds."],
 offline:["Offline destination","All attempts fail. Events move to the dead-letter queue after three attempts."]
};
function render() {
 const c=snapshot.counts,s=snapshot.stats;
 $("total").textContent=snapshot.total; $("delivered").textContent=c.delivered||0;
 $("rate").textContent=(snapshot.total?Math.round(100*(c.delivered||0)/snapshot.total):0)+"% delivery rate";
 $("inflight").textContent=(c.queued||0)+(c.retrying||0); $("dead").textContent=c["dead-letter"]||0;
 $("dupes").textContent=s.duplicates||0; $("rejected").textContent=s.rejected||0;
 document.querySelectorAll("[data-mode]").forEach(b=>{const active=b.dataset.mode===snapshot.mode;b.classList.toggle("active",active);b.setAttribute("aria-pressed",active);});
 [$("modeHint").textContent,$("modeDesc").textContent]=hints[snapshot.mode];
 const rows=snapshot.events.filter(e=>!$("filter").value||e.status===$("filter").value);
 $("eventsBody").replaceChildren(); $("empty").hidden=rows.length>0;
 for(const e of rows){
   const tr=document.createElement("tr");tr.dataset.id=e.id;tr.tabIndex=0;
   if(e.id===selected)tr.classList.add("selected");
   const td=cell(tr,""),name=document.createElement("span"),id=document.createElement("span");
   name.className="event-type";name.textContent=e.type;id.className="event-id";id.textContent=e.id;td.append(name,id);
   const badge=document.createElement("span");badge.className="badge "+e.status;badge.textContent=e.status;cell(tr,"").append(badge);
   cell(tr,e.attempts+"/3");cell(tr,stamp(e.created));
   const choose=()=>{selected=e.id;render();detail().catch(x=>toast(x.message));};
   tr.onclick=choose;tr.onkeydown=event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();choose();}};
   $("eventsBody").append(tr);
 }
 $("tableFoot").textContent=rows.length+" shown · "+snapshot.total+" total · "+(s.attempts||0)+" delivery attempts";
}
async function detail(){
 if(!selected)return;
 const id=selected,result=await api("/api/events/"+encodeURIComponent(id)); if(id!==selected)return;
 $("inspectTitle").textContent=result.event.id;
 $("payload").textContent=JSON.stringify(JSON.parse(result.event.payload),null,2);
 $("replay").hidden=result.event.status!=="dead-letter";
 $("timeline").replaceChildren(...result.timeline.map(a=>{
  const li=document.createElement("li"), title=document.createElement("b"),sub=document.createElement("small");
  title.textContent=a.action+" · "+stamp(a.at);sub.textContent=a.detail;li.append(title,sub);return li;
 }));
}
let busy=false;
async function refresh(){
 if(busy)return;busy=true;
 try{snapshot=await api("/api/state");$("connection").textContent="Live connection";if(!selected&&snapshot.events.length)selected=snapshot.events[0].id;render();await detail();}
 catch(e){$("connection").textContent="Reconnecting";}
 finally{busy=false;}
}
async function action(path,data,success){
 try{const result=await api(path,data);if(result.id){last=result.id;selected=result.id;$("duplicate").disabled=false;}toast(success);await refresh();}
 catch(e){toast(e.message);}
}
$("send").onclick=()=>action("/api/demo",{type:$("kind").value},"Signed event accepted.");
$("duplicate").onclick=()=>action("/api/demo",{duplicate:last},"Duplicate suppressed.");
$("replay").onclick=()=>action("/api/events/"+encodeURIComponent(selected)+"/replay",{},"Replay scheduled.");
document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>action("/api/mode",{mode:b.dataset.mode},"Simulator changed to "+b.dataset.mode+"."));
$("filter").onchange=()=>{if(snapshot)render()};
refresh();setInterval(refresh,900);

"use strict";
const $=id=>document.getElementById(id);
let state=null,active=null,messages=[],flight=null,busy=false,selectInitialized=false,noticeTimer=null,saveChain=Promise.resolve(),generation=0;
const models=()=>state?.models||[];
const engine=()=>state?.engine||{status:"offline"};
const fmtBytes=n=>Number.isFinite(n)?(n/1073741824).toFixed(2)+" GiB":"";
function tell(text,kind="error"){
  clearTimeout(noticeTimer);
  const n=$("notice");n.textContent=text;n.className=kind;n.hidden=!text;
  if(kind==="info") noticeTimer=setTimeout(()=>n.hidden=true,4500);
}
async function api(path,body){
  const options={cache:"no-store",credentials:"same-origin"};
  if(body!==undefined){options.method="POST";options.headers={"Content-Type":"application/json","X-Lab-Token":state?.csrf||""};options.body=JSON.stringify(body);}
  const r=await fetch("/api/"+path,options);
  let j;
  try{j=await r.json()}catch{throw new Error("Runtime returned an invalid response ("+r.status+").")}
  if(!r.ok)throw new Error(j.error?.message||j.error||j.message||("Request failed ("+r.status+")"));
  return j;
}
function renderSessions(){
  const wrap=$("sessions");wrap.replaceChildren();
  const sessions=state?.sessions||[];
  $("sessionCount").textContent=String(sessions.length);
  if(!sessions.length){const p=document.createElement("p");p.className="subtle";p.textContent="Your chats will appear here.";wrap.append(p);}
  for(const item of sessions){
    const b=document.createElement("button");b.type="button";b.className="session"+(item.id===active?" active":"");
    b.disabled=!!flight||busy;b.setAttribute("aria-current",item.id===active?"true":"false");
    const icon=document.createElement("span");icon.textContent="◇";icon.setAttribute("aria-hidden","true");
    const text=document.createElement("span");text.textContent=item.title||"Conversation";
    b.append(icon,text);b.title=text.textContent;b.addEventListener("click",()=>openSession(item.id));wrap.append(b);
  }
}
function renderModels(){
  const s=$("model"),previous=s.value,current=engine().model;
  s.replaceChildren();const all=models();
  const first=new Option(all.length?"Choose a GGUF…":"No models found","");
  s.append(first);
  for(const m of all){
    const option=new Option(m.id+(m.bytes?" · "+fmtBytes(m.bytes):"")+(m.eligible===false?" · unavailable":""),m.id);
    option.disabled=m.eligible===false;option.title=m.reason||m.id;s.append(option);
  }
  if(previous && all.some(m=>m.id===previous&&m.eligible!==false))s.value=previous;
  else if(current&&all.some(m=>m.id===current&&m.eligible!==false))s.value=current;
  else if(!selectInitialized){s.value=all.find(m=>m.eligible!==false)?.id||"";}
  if(!selectInitialized&&current&&engine().context)$("context").value=String(engine().context);
  if(all.length)selectInitialized=true;
  $("modelCount").textContent=all.length+" GGUF";$("modelCount").title=all.filter(m=>m.eligible!==false).length+" loadable";
  $("modelDir").textContent=(state?.root?"Lab: "+state.root+"\n":"")+"Models: "+(state?.model_dir||"models/gguf");
  $("endpoint").textContent=state?.endpoint||"http://127.0.0.1:8080/v1";
}
function controls(){
  const e=engine(),loaded=e.status==="ready",pending=!!flight||busy;
  const reason=models().find(m=>m.id===$("model").value)?.reason; $("selectedReason").textContent=reason||""; $("selectedReason").hidden=!reason;
  const s=$("engineBadge"),title=e.status==="ready"?"Ready":e.status==="loading"?"Loading":e.status==="failed"?"Error":"Offline";
  s.className="status "+e.status;s.lastElementChild.textContent=title;
  $("engineDetail").textContent=(e.model?e.model+"\n":"")+(e.context?e.context.toLocaleString()+" tokens · ":"")+(e.detail||title);
  $("composeModel").textContent=e.model&&loaded?e.model:"No model loaded";
  $("prompt").disabled=!loaded||pending;$("prompt").placeholder=loaded?"Message your model...":"Load a model to begin...";
  $("send").disabled=!loaded||pending||!$("prompt").value.trim();$("stopChat").hidden=!flight;
  $("load").disabled=!$("model").value||pending||e.status==="loading";
  $("unload").disabled=pending||e.status==="offline";
  $("model").disabled=pending;$("context").disabled=pending;$("maxTokens").disabled=pending;$("systemPrompt").disabled=pending;$("temp").disabled=pending;
  $("newChat").disabled=pending;
  $("emptyDesc").textContent=loaded?"Ask anything, work through an idea, or start a coding session.":e.status==="loading"?"Your model is loading. This can take a moment.":"Load a model to start a private conversation. No data goes to a cloud service.";
  document.querySelectorAll(".starter button").forEach(b=>b.disabled=!loaded||pending);
}
async function refresh(){
  try{state=await api("state");renderModels();renderSessions();controls();}
  catch(e){if(!state)tell(e.message);else $("engineDetail").textContent="Unable to refresh runtime: "+e.message;}
}
function renderMessages(){
  const wrap=$("messages");wrap.replaceChildren();$("emptyState").hidden=messages.length>0;
  for(const message of messages){
    if(message.role==="system")continue;
    const article=document.createElement("article");article.className="bubble "+(message.role==="user"?"user":"assistant");
    const avatar=document.createElement("span");avatar.className="avatar";avatar.textContent=message.role==="user"?"J":"◈";avatar.setAttribute("aria-hidden","true");
    const content=document.createElement("div");content.className="bubble-body";
    const role=document.createElement("span");role.className="role";role.textContent=message.role==="user"?"You":"Model";
    const body=document.createElement("div");body.className="content";body.textContent=message.content;
    if(message===messages[messages.length-1]&&message.role==="assistant"&&flight)body.classList.add("waiting");
    content.append(role,body);article.append(avatar,content);wrap.append(article);
  }
  $("chatArea").scrollTop=$("chatArea").scrollHeight;
}
function closeRail(){ $("conversationRail").classList.remove("visible");$("mobileChats").setAttribute("aria-expanded","false"); }
function newChat(){
  if(flight||busy)return;
  generation++;
  closeRail();active=null;messages=[];$("systemPrompt").value="";$("prompt").value="";$("metrics").textContent="No generation metrics yet.";
  renderSessions();renderMessages();controls();$("prompt").focus();
}
async function openSession(id){
  if(flight||busy)return;
  busy=true;closeRail();controls();renderSessions();
  try{const session=await api("sessions/"+encodeURIComponent(id));active=session.id;messages=(session.messages||[]).filter(m=>["user","assistant","system"].includes(m.role)&&typeof m.content==="string");$("systemPrompt").value=messages.find(m=>m.role==="system")?.content||"";$("prompt").value="";$("metrics").textContent="No generation metrics for this saved session.";renderMessages();}
  catch(e){tell(e.message);}finally{busy=false;renderSessions();controls();}
}
function persist(){
  const snapshot=messages.filter(m=>m.content!=="").map(({role,content})=>({role,content}));
  if(!snapshot.some(m=>m.role==="user"))return Promise.resolve();
  const g=generation;
  saveChain=saveChain.catch(()=>{}).then(async()=>{
    if(g!==generation)return;
    const result=await api("session",Object.assign({messages:snapshot},active?{id:active}:{}));
    active=result.id;await refresh();
  }).catch(e=>tell("Conversation could not be saved: "+e.message));
  return saveChain;
}
async function load(){
  if(busy||flight||!$("model").value)return;
  busy=true;controls();
  try{await api("load",{model:$("model").value,context:Number($("context").value)});tell("Model launch requested.","info");}
  catch(e){tell(e.message);}finally{busy=false;await refresh();}
}
async function unload(){
  if(busy||flight)return;busy=true;controls();
  try{await api("unload",{});tell("Model unloaded.","info");}catch(e){tell(e.message);}finally{busy=false;await refresh();}
}
async function send(){
  const prompt=$("prompt").value.trim(),temp=Number($("temp").value),max=Number($("maxTokens").value);
  if(!prompt||flight||busy||engine().status!=="ready")return;
  if(!Number.isSafeInteger(max)||max<1||max>32768){tell("Max output tokens must be between 1 and 32,768.");return;}
  tell("");messages=messages.filter(m=>m.role!=="system");
  const sys=$("systemPrompt").value.trim();if(sys)messages.unshift({role:"system",content:sys});
  messages.push({role:"user",content:prompt});$("prompt").value="";
  const outgoing=messages.map(m=>({...m}));const answer={role:"assistant",content:""};messages.push(answer);
  const ctrl=new AbortController();flight=ctrl;controls();renderSessions();renderMessages();
  let usage=null,timings=null,first=null,err=null,start;
  $("metrics").textContent="Waiting for first token…";
  await persist();
  start=performance.now();
  try{
    const response=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json","X-Lab-Token":state?.csrf||""},body:JSON.stringify({messages:outgoing,temperature:temp,max_tokens:max}),signal:ctrl.signal,cache:"no-store"});
    if(!response.ok||!response.headers.get("content-type")?.includes("text/event-stream")){
      const j=await response.json().catch(()=>({}));throw new Error(j.error?.message||j.error||j.message||"Chat stream unavailable. ("+response.status+")");
    }
    const reader=response.body?.getReader();if(!reader)throw new Error("Streaming is not supported by this browser.");
    const decoder=new TextDecoder();let buffer="",doneMarker=false;
    function handle(chunk){
      for(const l of chunk.split(/\r?\n/)){
        if(!l.startsWith("data:"))continue;
        const raw=l.slice(5).trim();
        if(raw==="[DONE]"){doneMarker=true;continue;}
        if(!raw)continue;
        let j;try{j=JSON.parse(raw);}catch{throw new Error("Malformed stream from model.");}
        if(j.error)throw new Error(j.error.message||j.error);
        const delta=j.choices?.[0]?.delta?.content;
        if(typeof delta==="string"&&delta){if(first===null)first=(performance.now()-start)/1000;answer.content+=delta;const last=$("messages").lastElementChild?.querySelector(".content");if(last){last.textContent=answer.content;const area=$("chatArea");area.scrollTop=area.scrollHeight;}}
        if(j.usage)usage=j.usage;
        if(j.timings)timings=j.timings;
      }
    }
    while(true){
      const part=await reader.read();if(part.done)break;
      buffer+=decoder.decode(part.value,{stream:true});
      const records=buffer.split(/\r?\n\r?\n/);buffer=records.pop()||"";
      for(const record of records)handle(record);
    }
    buffer+=decoder.decode();if(buffer.trim())handle(buffer);
    if(!doneMarker&&!ctrl.signal.aborted)throw new Error("The server ended the stream without a completion marker.");
  }catch(e){if(!ctrl.signal.aborted){err=e;trustError(e);}}
  finally{
    flight=null;
    if(!answer.content)messages=messages.filter(m=>m!==answer);
    renderMessages();controls();renderSessions();
    const stats=[];
    if(ctrl.signal.aborted)stats.push("Stopped");else if(err)stats.push("Interrupted");
    if(first!==null)stats.push("First token: "+first.toFixed(2)+" s");
    if(Number.isFinite(usage?.completion_tokens))stats.push(usage.completion_tokens+" output tokens");
    if(Number.isFinite(timings?.predicted_per_second))stats.push(timings.predicted_per_second.toFixed(1)+" tok/s");
    stats.push(((performance.now()-start)/1000).toFixed(2)+" s elapsed");
    $("metrics").textContent=stats.join(" · ");
    busy=true;controls();renderSessions();await persist();busy=false;renderSessions();controls();$("prompt").focus();
  }
}
function trustError(error){tell(error.message||String(error));}
async function readLogs(){
  try{const j=await api("logs");$("logs").textContent=j.text||"No runtime log yet."; $("logs").scrollTop=$("logs").scrollHeight;}
  catch(e){$("logs").textContent="Failed to read logs: "+e.message;}
}
$("model").addEventListener("change",controls);$("prompt").addEventListener("input",controls);
$("temp").addEventListener("input",()=>{$("tempValue").textContent=Number($("temp").value).toFixed(2);});
$("newChat").addEventListener("click",newChat);$("refresh").addEventListener("click",refresh);
$("load").addEventListener("click",load);$("unload").addEventListener("click",unload);
$("stopChat").addEventListener("click",()=>flight?.abort());
$("composer").addEventListener("submit",e=>{e.preventDefault();send()});
$("prompt").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();send();}});
document.querySelectorAll(".starter button").forEach(b=>b.addEventListener("click",()=>{$("prompt").value=b.dataset.prompt;controls();$("prompt").focus();}));
$("copyEndpoint").addEventListener("click",async()=>{try{await navigator.clipboard.writeText($("endpoint").textContent);tell("API endpoint copied.","info");}catch{tell("Clipboard not available. Select the endpoint to copy it manually.");}});
$("logsRefresh").addEventListener("click",readLogs);document.querySelector(".logs-panel").addEventListener("toggle",e=>{if(e.target.open)readLogs()});
$("mobileChats").addEventListener("click",()=>{const v=$("conversationRail").classList.toggle("visible");$("mobileChats").setAttribute("aria-expanded",String(v));if(v){$("settings").classList.remove("visible");$("mobileControls").setAttribute("aria-expanded","false");}});
$("mobileControls").addEventListener("click",()=>{closeRail();const visible=$("settings").classList.toggle("visible");$("mobileControls").setAttribute("aria-expanded",String(visible))});
async function init(){
  await refresh();
  // Re-open most recent conversation after a page refresh.
  if(state?.sessions?.[0]?.id)await openSession(state.sessions[0].id);
  setInterval(refresh,2500);
}
init();

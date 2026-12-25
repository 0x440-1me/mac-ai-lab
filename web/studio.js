"use strict";
const $=id=>document.getElementById(id);
const meta={
 llama:{name:"llama.cpp",eyebrow:"NATIVE INFERENCE · GGUF",description:"Configure local GGUF inference, context, GPU offload, sampling defaults and server networking.",glyph:"◈",log:"llama-server.log",port:8080},
 vllm:{name:"vLLM Metal",eyebrow:"NATIVE INFERENCE · APPLE SILICON",description:"Configure native Metal inference, MLX/HF models, selected experimental GGUF models, memory and batching.",glyph:"▦",log:"vllm.log",port:8082},
 mlx:{name:"MLX-LM",eyebrow:"NATIVE INFERENCE · MLX",description:"Configure Apple Silicon language models, prompt caching, batching and serving through the local MLX-LM engine.",glyph:"⊞",log:"mlx.log",port:8081}
};
let engine="llama",view="settings",csrf="",busy=false,seq=0,noticeTimer=null,logText="",revealedKey=null,showAdvanced=false;
const stores={llama:{models:[],settings:{},draft:{},fields:[],presets:[],status:{}},vllm:{models:[],settings:{},draft:{},fields:[],presets:[],status:{}},mlx:{models:[],settings:{},draft:{},fields:[],presets:[],status:{}}};
const current=()=>stores[engine];
const selectedLocalModel=s=>{
  if(engine==="llama")return s.models.find(m=>m.id===s.draft.model);
  const source=s.draft.source||"local";
  if(source!=="local"&&source!=="gguf")return undefined;
  return s.models.find(m=>m.id===s.draft.model&&(source==="gguf"?m.format==="gguf":m.format==="safetensors"||!m.format));
};
const declaredContext=m=>Number.isSafeInteger(m?.context_length)&&m.context_length>0?m.context_length:null;
const contextText=n=>n===null?"Unknown":n.toLocaleString()+" tokens";
function maxContextAllowed(s,f,n){
  if(!Number.isSafeInteger(n)||n<=0||Number.isFinite(f.min)&&n<f.min||Number.isFinite(f.max)&&n>f.max)return false;
  // llama.cpp's nonzero context is total KV capacity, with at least 512 per slot.
  if(f.key==="ctx_size"&&n<512*(Number(s.draft.parallel)||1))return false;
  return true;
}
function updateModelContext(){
  const s=current(),m=selectedLocalModel(s),n=declaredContext(m),note=$("modelContextHint"),action=$("useModelMax");
  if(!note)return;
  note.textContent="Model-declared maximum: "+contextText(n)+". "+(n===null?"No supported local metadata available.": "Metadata only; actual usable context depends on runtime settings and memory.");
  note.title=m?.context_source?"Metadata key: "+String(m.context_source):"";
  if(action){
    const f=s.fields.find(x=>x.key===action.dataset.contextKey),valid=!!f&&m?.eligible!==false&&maxContextAllowed(s,f,n);
    action.disabled=busy||!valid;
    if(f?.key==="ctx_size"&&(Number(s.draft.parallel)||1)>1)note.textContent+=" llama.cpp context is total KV capacity shared by "+s.draft.parallel+" slots, not per-slot context.";
    if(m?.eligible===false)note.textContent+=" This model is not available for the selected runtime.";
    if(n!==null&&!valid&&f&&m?.eligible!==false){
      const minimum=f.key==="ctx_size"?Math.max(f.min||0,512*(Number(s.draft.parallel)||1)):f.min;
      if(Number.isFinite(f.max)&&n>f.max)note.textContent+=" This setting supports at most "+contextText(f.max)+"; choose a smaller value manually.";
      else if(Number.isFinite(minimum)&&n<minimum)note.textContent+=" This configuration requires at least "+contextText(minimum)+".";
    }
    action.title=m?.eligible===false?"This model is unavailable for the selected runtime.":n===null?"Select a model with known local context metadata.":valid?"Set this draft context exactly to the declared maximum. Save or start afterward; this may exceed available memory.":"Declared maximum is outside this runtime setting's supported range.";
  }
}

const labelStatus=s=>({ready:"Ready",running:"Running",loading:"Loading",idle:"Ready · idle",starting:"Starting",failed:"Error",error:"Error",offline:"Offline",stopped:"Offline",missing:"Not installed",stopping:"Stopping",unhealthy:"Unhealthy"})[s]||"Offline";
const isRunning=s=>["ready","running","idle","loading","starting","stopping","unhealthy"].includes(s);
const readable=x=>String(x??"").replaceAll("_"," ").replace(/\b\w/g,c=>c.toUpperCase());
const fmtBytes=n=>Number.isFinite(n)?n===0?"0 B":n>=1073741824?(n/1073741824).toFixed(2)+" GiB":n>=1048576?(n/1048576).toFixed(1)+" MiB":n>=1024?(n/1024).toFixed(1)+" KiB":n+" B":"—";
const fmtTime=s=>Number.isFinite(s)?(s>=3600?Math.floor(s/3600)+"h ":"")+(s>=60?Math.floor(s%3600/60)+"m ":"")+Math.floor(s%60)+"s":"—";
const equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
const profileValues=s=>Object.fromEntries((s.editor?.keys||[]).map(k=>[k,s.draft[k]]));
const isDirty=()=>{const s=current();return s.editor?!equal(profileValues(s),s.editor.baseline):!equal(s.settings,s.draft);};
function modelDraft(s,m,base=s.draft){
 const next={...base,...(m.profile?.settings||{}),model:m.id};
 if(engine!=="llama")next.source=engine==="vllm"&&m.format==="gguf"?"gguf":"local";
 return next;
}
function leaveProfile(s=current(),keep=true){
 if(!s.editor)return;
 s.profileDrafts=s.profileDrafts||{};
 if(keep&&isDirty()){s.profileDrafts[s.editor.model]=profileValues(s);delete (s.tunes||{})[s.editor.model];}
 else delete s.profileDrafts[s.editor.model];
 s.draft=s.editor.before;s.editor=null;
}
function editProfile(m,override=null){
 const s=current();if(!m.profile||busy)return;
 leaveProfile(s);const before={...s.draft},keys=m.profile.keys||[];
 const baseline=Object.fromEntries(keys.map(k=>[k,m.profile.settings[k]]));
 s.editor={model:m.id,name:m.api_alias||m.name||m.id,keys,baseline,before};
 const pending=s.profileDrafts?.[m.id]||{};
 s.draft={...modelDraft(s,m),...pending,...(override||{})};
 $("settingsSearch").value="";renderSettings();renderActions();setView("settings");
}
function applyModel(m){
 const s=current();leaveProfile(s);s.draft=modelDraft(s,m);renderSettings();renderActions();setView("settings");
}
function tell(text,kind="error"){clearTimeout(noticeTimer);const n=$("notice");n.textContent=text;n.className=kind;n.hidden=!text;if(kind==="info")noticeTimer=setTimeout(()=>n.hidden=true,4200);}
async function api(path,query,body,force=false,extra={}){
  const options={cache:"no-store",credentials:"same-origin"};
  if(body!==undefined){options.method="POST";options.headers={"Content-Type":"application/json","X-Lab-Token":csrf};options.body=JSON.stringify(body);}
  const params=new URLSearchParams();if(query)params.set("engine",query);if(force)params.set("refresh","1");for(const [k,v] of Object.entries(extra))params.set(k,v);
  const r=await fetch("/api/"+path+(params.size?"?"+params.toString():""),options);
  let j;try{j=await r.json()}catch{throw new Error("Runtime returned an invalid response ("+r.status+").")}
  if(!r.ok)throw new Error(j.error?.message||j.error||j.message||("Request failed ("+r.status+")"));
  if(j.csrf)csrf=j.csrf;
  return j;
}
function normalizeFields(fields){
  if(Array.isArray(fields))return fields.flatMap(f=>Array.isArray(f.fields)?f.fields.map(x=>({...x,group:x.group||f.name||f.label||f.group})):f);
  if(fields&&typeof fields==="object")return Object.entries(fields).flatMap(([group,x])=>Array.isArray(x)?x.map(f=>({...f,group:f.group||group})):[]);
  return [];
}
function readConfig(j,s,discard=false){
  const dirty=!equal(s.settings,s.draft),previous=s.settings;
  s.fields=normalizeFields(j.fields).filter(f=>!["alias","served_model_name"].includes(f.key));s.presets=Array.isArray(j.presets)?j.presets:Object.entries(j.presets||{}).map(([name,settings])=>({name,settings}));
  s.settings={...j.settings};s.modelDir=j.model_dir||s.modelDir;s.profileKeys=j.profile_keys||[];
  if(s.editor){s.initialized=true;return;}
  if(!s.initialized||discard||!dirty){s.draft={...s.settings};}
  else if(!equal(previous,s.settings)){
    const changed=Object.fromEntries(Object.entries(s.draft).filter(([k,v])=>!equal(v,previous[k])));
    s.draft={...s.settings,...changed};
  }
  s.initialized=true;
}
async function readAll(target=engine,discard=false){
  const s=stores[target],old=seq;
  const [c,m,st]=await Promise.all([api("config",target),api("models",target,undefined,true),api("status",target)]);
  if(target!==engine||old!==seq)return;
  readConfig(c,s,discard);s.models=Array.isArray(m)?m:m.models||[];s.tunes={};
  s.modelDir=m.model_dir||s.modelDir;
  s.status=st.engine&&typeof st.engine==="object"?st.engine:st;
  renderAll();
}
async function poll(){
  for(const target of Object.keys(stores)){
    try{const j=await api("status",target);stores[target].status=j.engine&&typeof j.engine==="object"?j.engine:j;updateDot(target);}
    catch(e){if(target===engine){$("monitorDetail").textContent="Cannot refresh status: "+e.message;}}
  }
  renderStatus();renderActions();
  if(view==="logs")await loadLogs();
  else if(!revealedKey){await loadLogs(true);}
}
function updateDot(target){const s=stores[target].status.status||"offline";$(target+"Dot").className="dot "+s;}
function renderAll(){
  renderTitle();renderSettings();renderModels();renderStatus();renderActions();renderView();
}
function renderTitle(){
  const m=meta[engine];$("engineTitle").replaceChildren(document.createTextNode(m.name),Object.assign(document.createElement("span"),{className:"title-period",textContent:"."}));
  $("engineEyebrow").textContent=m.eyebrow;$("heroDescription").textContent=m.description;$("heroGlyph").textContent=m.glyph;$("logTitle").textContent=m.log;
  
  document.querySelectorAll("[data-engine]").forEach(el=>el.classList.toggle("active",el.dataset.engine===engine));
}
function renderView(){
  for(const v of ["settings","models","logs"]){$(v+"View").hidden=v!==view;}
  document.querySelectorAll("button[data-view]:not(.text-link)").forEach(el=>{el.classList.toggle("active",el.dataset.view===view);if(el.classList.contains("tab"))el.setAttribute("aria-current",el.dataset.view===view?"page":"false");});
}
function setView(v){if(!["settings","models","logs"].includes(v))return;if(v!=="settings"&&current().editor){leaveProfile();renderSettings();renderActions();}view=v;if(v==="models")renderModels();renderView();$("mainScroll").scrollTop=0;closeSidebar();if(v==="logs")loadLogs();}
function closeSidebar(){$("sidebar").classList.remove("visible");$("mobileNav").setAttribute("aria-expanded","false");}
async function selectEngine(target){
  if(target===engine||busy)return;leaveProfile();engine=target;seq++;revealedKey=null;$("lanKey").textContent="";$("lanKeyValue").hidden=true;$("revealLanKey").textContent="Reveal LAN API key";$("keyValue").hidden=true;$("apiKey").textContent="";$("revealKey").textContent="Reveal API key";closeSidebar();tell("");
  renderAll();
  busy=true;renderActions();try{await readAll(target);}catch(e){tell(e.message);}finally{busy=false;renderActions();await loadLogs(true);}
}
function groupIcon(g){const value=String(g).toLowerCase();return value.includes("model")?"◈":value.includes("memory")||value.includes("gpu")?"▦":value.includes("server")||value.includes("network")||value.includes("endpoint")?"≋":value.includes("sampl")||value.includes("generation")?"≛":value.includes("batch")||value.includes("performance")?"▤":"⊞";}
function optionObject(x){return x!==null&&typeof x==="object"?{value:x.value??x.id??x.name,label:x.label??x.name??x.value??x.id}: {value:x,label:x};}
function makeField(f){
  const s=current(),wrap=document.createElement("div");wrap.className="field";
  const label=document.createElement("label");const id="field-"+f.key;label.htmlFor=id;label.textContent=f.label||readable(f.key);
  const type=String(f.type||"text").toLowerCase(),value=s.draft[f.key]??f.default??"";
  let input,parse;
  if(["boolean","bool","checkbox","toggle"].includes(type)){
    input=document.createElement("input");input.type="checkbox";input.checked=!!value;label.className="check-label";label.append(input);wrap.append(label);parse=()=>input.checked;
  }else if(type==="model"||type==="auxiliary"||type==="select"||Array.isArray(f.options)||Array.isArray(f.choices)||(f.key==="model"&&engine!=="llama"&&["local","gguf"].includes(s.draft.source||"local"))){
    input=document.createElement("select");const isModel=type==="model"||f.key==="model"||f.key==="model_id";
    const auxiliary=type==="auxiliary";const opts=(isModel||auxiliary)?s.models.filter(m=>(!auxiliary||m.kind===f.kind||(f.kind==="draft"&&m.eligible!==false))&&(engine==="llama"||!isModel||(s.draft.source==="gguf"?m.format==="gguf":m.format==="safetensors"||!m.format))).map(m=>({value:m.id,label:(m.name||m.id)+(Number.isFinite(m.bytes)?" · "+fmtBytes(m.bytes):""),disabled:!auxiliary&&m.eligible===false,reason:m.reason})): (f.options||f.choices||[]).map(optionObject);
    if(isModel||auxiliary||!opts.length)input.append(new Option(auxiliary?"None":opts.length?"Select a model…":"No models found",""));
    for(const opt of opts){const labels={local:"Local Safetensors / MLX",hf:"Hugging Face repository",gguf:"Local GGUF (experimental)",hf_gguf:"Hugging Face GGUF (experimental)"};const optionLabel=f.key==="source"&&engine!=="llama"?labels[opt.value]||opt.label:opt.label;const op=new Option(String(optionLabel??opt.value),String(opt.value));op.disabled=!!opt.disabled;op.title=opt.reason||String(opt.label??opt.value);input.append(op);}
    if(value!==""&&!Array.from(input.options).some(o=>o.value===String(value))){const missing=new Option(String(value)+" · unavailable",String(value));missing.disabled=true;input.append(missing);}
    input.value=String(value);
    parse=()=>{const match=opts.find(o=>String(o.value)===input.value);return match?match.value:input.value;};
    wrap.append(label,input);
  }else if(type==="textarea"){
    input=document.createElement("textarea");input.value=String(value);input.rows=3;parse=()=>input.value;wrap.append(label,input);
  }else{
    input=document.createElement("input");const numeric=["integer","int","number","float"].includes(type);input.type=numeric?"number":type==="password"?"password":"text";input.value=String(value);
    if(numeric){input.required=true;if(Number.isFinite(f.min))input.min=String(f.min);if(Number.isFinite(f.max))input.max=String(f.max);input.step=["float","number"].includes(type)?"any":"1";}
    if(f.placeholder)input.placeholder=String(f.placeholder);else if(engine==="vllm"&&f.key==="model"&&s.draft.source==="hf_gguf")input.placeholder="namespace/repository:QUANT";
    parse=()=>numeric?(input.value===""?null:Number(input.value)):input.value;wrap.append(label,input);
  }
  input.id=id;input.dataset.key=f.key;input.disabled=!!f.disabled||!!f.readonly;
  input.addEventListener("input",()=>{if(!input.checkValidity()){$("dirtyBadge").hidden=false;renderActions();return;}s.draft[f.key]=parse();renderActions();});
  input.addEventListener("change",()=>{if(input.checkValidity()){s.draft[f.key]=parse();if(f.key==="model"&&!s.editor){const m=selectedLocalModel(s);if(m?.profile){s.draft=modelDraft(s,m);renderSettings();tell("Loaded this model’s saved/default settings.","info");}}else if(f.key==="source"&&engine!=="llama"){s.draft.model="";renderSettings();}else if(s.fields.some(candidate=>candidate.visible_if&&Object.hasOwn(candidate.visible_if,f.key))){renderSettings();}renderActions();}});
  if(f.help||f.description){const small=document.createElement("small");small.id=id+"-help";small.textContent=f.help||f.description;input.setAttribute("aria-describedby",small.id);wrap.append(small);}
  if((engine==="llama"&&f.key==="ctx_size")||(engine==="vllm"&&f.key==="max_model_len")||(engine==="mlx"&&f.key==="model")){
    const note=document.createElement("small");note.id="modelContextHint";note.className="model-context-hint";wrap.append(note);
    if(engine!=="mlx"){
      const use=document.createElement("button");use.type="button";use.id="useModelMax";use.className="secondary model-max-action";use.dataset.contextKey=f.key;use.textContent="Use model max";
      use.addEventListener("click",()=>{const m=selectedLocalModel(s),n=declaredContext(m);if(busy||s!==current()||!m||m.eligible===false||!maxContextAllowed(s,f,n))return;s.draft[f.key]=n;input.value=String(n);renderActions();tell("Draft context set to "+contextText(n)+". This model-declared maximum may exceed available memory. Save or start to apply.","info");});
      wrap.append(use);
    }
  }

  return wrap;
}
function renderSettings(){
  const s=current(),groups=$("settingsGroups");groups.replaceChildren();const grouped=new Map();const q=$("settingsSearch").value.trim().toLowerCase();
  $("profileEditor").hidden=!s.editor;if(s.editor)$("profileTitle").textContent="Model defaults · "+s.editor.name;
  const fieldsToShow=s.editor?s.fields.filter(f=>s.editor.keys.includes(f.key)):s.fields;
  for(const f of fieldsToShow){if(!f.key)continue;const g=f.group||"General";if(!grouped.has(g))grouped.set(g,[]);grouped.get(g).push(f);}
  for(const [group,fields] of grouped){const card=document.createElement("section");card.className="setting-group";const visible=fields.filter(f=>(!f.visible_if||Object.entries(f.visible_if).every(([key,value])=>Array.isArray(value)?value.includes(s.draft[key]):value===s.draft[key]))&&(!q||[f.label,f.key,f.help,group].some(v=>String(v||"").toLowerCase().includes(q))));card.hidden=visible.length===0;const head=document.createElement("div");head.className="group-head";
    const icon=document.createElement("span");icon.className="group-icon";icon.textContent=groupIcon(group);icon.setAttribute("aria-hidden","true");const text=document.createElement("div"),h=document.createElement("h3"),small=document.createElement("small");h.textContent=group;small.textContent=fields.length+" settings";text.append(h,small);head.append(icon,text);card.append(head);
    const advanced=fields.filter(f=>f.advanced),basic=fields.filter(f=>!f.advanced);for(const f of basic){const item=makeField(f);item.hidden=!visible.includes(f);card.append(item);}if(advanced.length){const more=document.createElement("details");more.className="advanced-fields";more.open=showAdvanced||!!q||!basic.length;const summary=document.createElement("summary");summary.textContent="Advanced ("+advanced.length+")";more.append(summary);for(const f of advanced){const item=makeField(f);item.hidden=!visible.includes(f);more.append(item);}more.hidden=!advanced.some(f=>visible.includes(f));card.append(more);}groups.append(card);}
  $("settingsCount").textContent=fieldsToShow.length+" settings";$("expandAdvanced").textContent=showAdvanced?"Hide advanced":"Show advanced";
  if(!s.fields.length){const p=document.createElement("div");p.className="loading-block";p.textContent=s.initialized?"No settings returned by this runtime.":"Loading runtime settings…";groups.append(p);}
  const presets=$("presetButtons");presets.replaceChildren();$("presets").hidden=!s.presets.length;
  for(const preset of s.presets){if(!preset||!(preset.settings||preset.values))continue;const b=document.createElement("button");b.textContent=preset.name||preset.label||"Profile";b.title=preset.description||preset.help||"";b.addEventListener("click",()=>{if(busy)return;const values=preset.settings||preset.values;s.draft={...s.draft,...(s.editor?Object.fromEntries(Object.entries(values).filter(([k])=>s.editor.keys.includes(k))):values)};renderSettings();renderActions();tell("Preset applied to draft. Save to keep it.","info");});presets.append(b);}
  updateModelContext();
}
function renderModels(){
  const s=current(),rows=$("modelRows");rows.replaceChildren();$("modelDirectory").textContent=s.modelDir?"Local directory: "+s.modelDir:"Models in your lab directory";
  $("navCount").textContent=String(s.models.length);$("tabCount").textContent=String(s.models.length);
  const q=$("modelSearch").value.toLowerCase(),filter=$("modelFilter").value,list=s.models.filter(m=>(!q||[m.id,m.name,m.reason,m.architecture,m.kind].some(v=>String(v||"").toLowerCase().includes(q)))&&(filter==="all"||filter==="eligible"&&m.eligible!==false||filter==="other"&&m.eligible===false));
  for(const m of list){
    const row=document.createElement("article");row.className="model-row";const icon=document.createElement("span");icon.className="model-icon";icon.textContent="◈";const body=document.createElement("div"),title=document.createElement("b"),detail=document.createElement("small");title.textContent=m.name||m.id;
    detail.textContent=[m.format==="gguf"&&engine==="vllm"?"GGUF · experimental":m.kind||m.architecture|| (engine==="llama"?"GGUF":"MLX / HF"),Number.isFinite(m.bytes)?fmtBytes(m.bytes):"",m.shards>1?m.shards+" shards":"","Model-declared max: "+contextText(declaredContext(m)),m.reason||""].filter(Boolean).join(" · ");body.append(title,detail);
    if(m.api_alias){
      const form=document.createElement("div");form.className="model-alias-form";
      const label=document.createElement("label");label.textContent="API alias";label.className="model-alias-label";
      const input=document.createElement("input");input.value=m.api_alias;input.maxLength=96;input.pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,95}";input.required=true;input.dataset.modelAlias="true";input.setAttribute("aria-label","API alias for "+(m.name||m.id));label.append(input);
      const save=document.createElement("button");save.textContent="Save alias";save.className="secondary model-alias-save";save.disabled=busy||isRunning(s.status?.status);
      save.addEventListener("click",async()=>{if(busy||s!==current()||isRunning(s.status?.status))return;if(!input.checkValidity()){tell("Alias must be 1–96 letters, digits, dot, underscore or hyphen.");return;}busy=true;renderActions();try{await api("model-alias",null,{engine,model:m.id,alias:input.value});await readAll(engine);tell("Model API alias saved.","info");}catch(e){tell(e.message);}finally{busy=false;renderActions();}});
      form.append(label,save);body.append(form);
    }
    if(m.profile){
      const line=document.createElement("small"),cfg=m.profile.settings;
      line.className="profile-summary";line.textContent=(m.profile.saved?"Saved defaults":"Independent defaults")+" · "+(engine==="mlx"?"Reply limit "+cfg.max_tokens.toLocaleString():("Context "+((cfg.ctx_size??cfg.max_model_len)===0?"model default":(cfg.ctx_size??cfg.max_model_len).toLocaleString()+" tokens")))+" · Applies on next model load";body.append(line);
      const actions=document.createElement("div");actions.className="profile-actions";
      const edit=document.createElement("button");edit.className="secondary profile-edit";edit.textContent="Edit defaults";edit.disabled=busy;edit.addEventListener("click",()=>editProfile(m));
      const tune=document.createElement("button");tune.className="secondary profile-tune";tune.textContent="Auto tune";tune.disabled=busy;
      tune.addEventListener("click",async()=>{if(busy||s!==current())return;if(s.profileDrafts?.[m.id]){tell("This model has unsaved defaults. Save or revert those edits before calculating a new estimate.");return;}busy=true;renderActions();try{const estimate=await api("model-tune",engine,undefined,false,{model:m.id});if(s!==current())return;s.tunes=s.tunes||{};s.tunes[m.id]=estimate;renderModels();}catch(e){tell(e.message);}finally{busy=false;renderActions();}});
      actions.append(edit,tune);body.append(actions);
      const estimate=s.tunes?.[m.id];
      if(estimate){
        const panel=document.createElement("div");panel.className="tune-preview";
        const top=document.createElement("b");top.textContent="Hardware-aware estimate";
        const figures=document.createElement("div");figures.className="tune-figures";
        const pairs=[["Unified memory",fmtBytes(estimate.hardware?.memory_bytes)],["Metal recommended",fmtBytes(estimate.hardware?.metal_working_set_bytes)],["Model weights",fmtBytes(estimate.weights_bytes)],["Reserved for OS",fmtBytes(estimate.reserve_bytes)],["Inference budget",fmtBytes(estimate.device_budget_bytes)],["KV budget",fmtBytes(estimate.kv_budget_bytes)],["Balanced",contextText(estimate.balanced_context??null)],["Estimated max",contextText(estimate.estimated_max_context??null)]];
        for(const [name,value] of pairs){const item=document.createElement("div");const label=document.createElement("small");label.textContent=name;const v=document.createElement("strong");v.textContent=value;item.append(label,v);figures.append(item);}
        const notes=document.createElement("ul");for(const warning of estimate.warnings||[]){const li=document.createElement("li");li.textContent=warning;notes.append(li);}
        panel.append(top,figures,notes);
        if(estimate.safe){
          const opts=document.createElement("div");opts.className="profile-actions";
          for(const [label,values] of [["Review balanced",estimate.balanced_settings],["Review max estimate",estimate.max_settings]]){
            if(!values||!Object.keys(values).length)continue;
            const apply=document.createElement("button");apply.className="secondary profile-tune-apply";apply.textContent=label;apply.disabled=busy;apply.addEventListener("click",()=>{editProfile(m,values);tell("Auto Tune applied to draft only. Review the model settings, then Save defaults.","info");});opts.append(apply);
          }
          panel.append(opts);
        }
        body.append(panel);
      }
    }
    const button=document.createElement("button");button.className="secondary model-use";button.textContent=m.eligible===false?"Unavailable":"Use model";button.dataset.modelEligible=String(m.eligible!==false);button.disabled=m.eligible===false||busy;
    button.addEventListener("click",()=>{if(busy||m.eligible===false||s!==current())return;const field=s.fields.find(f=>f.type==="model"||f.key==="model"||f.key==="model_id");if(!field){tell("This runtime has no model selector.");return;}applyModel(m);});row.append(icon,body,button);rows.append(row);
  }
  if(!list.length){const empty=document.createElement("div");empty.className="empty-models";const title=document.createElement("strong");title.textContent=s.models.length?"No matching models":"No models found";const body=document.createElement("p");body.textContent=s.models.length?"Try another filter.":engine==="llama"?"Place supported GGUF files in the lab model directory, then rescan." :engine==="vllm"?"Place supported local MLX/Hugging Face model folders or eligible experimental GGUFs in the lab model directory, then rescan.":"Place supported MLX/Hugging Face model folders in the lab model directory, then rescan.";empty.append(title,body);rows.append(empty);}
}
function metric(label,value,title){const d=document.createElement("div");d.className="metric";const l=document.createElement("span");l.textContent=label;const b=document.createElement("strong");b.textContent=value??"—";if(title)d.title=title;d.append(l,b);return d;}
function renderStatus(){
 const s=current(),st=s.status||{},status=st.status||"offline",nice=st.installed===false&&status==="offline"?"Not installed":labelStatus(status),running=isRunning(status),metrics=st.metrics||{};
 $("engineBadge").className="status "+status;$("engineBadge").lastElementChild.textContent=nice;
 $("monitorBadge").textContent=nice;$("monitorOrb").className="monitor-orb "+status;$("monitorStatus").textContent=nice;$("monitorDetail").textContent=st.profile_pending?"Saved model defaults changed; the loaded process still uses its previous profile until next load.":st.detail||(st.installed===false?"Install with ./install.sh "+engine+".":!running?"Server is not running.":"Managed local process.");
 $("heroModel").textContent=running?(st.catalog?.armed?(st.catalog.loaded||"No model loaded"):(st.model||st.active_settings?.model||"No model loaded")):(s.draft.model?"Selected: "+s.draft.model:"No model selected");$("heroModel").title=$("heroModel").textContent;
 const lan=st.lan||{},lanAuth=lan.auth_required!==false;if(!lan.enabled||!lanAuth){$("lanKey").textContent="";$("lanKeyValue").hidden=true;$("revealLanKey").textContent="Reveal LAN API key";}$("lanPanel").hidden=!(lan.active||lan.enabled);$("revealLanKey").hidden=!lanAuth;$("revealLanKey").disabled=!lan.enabled||!lanAuth;$("lanAuthNote").textContent=lanAuth?"Trusted LAN only · plain HTTP · separate API key":"No LAN API key required. Devices on your active physical LAN subnet and previously approved peers may use inference. Keep this on a trusted isolated network.";$("lanAuthNote").classList.toggle("lan-auth-warning",!lanAuth);$("lanEndpoint").textContent=lan.endpoint||"Available when server starts";$("copyLanEndpoint").disabled=!lan.endpoint;$("hostNote").textContent=lan.detail||(lan.active?"Direct LAN is active for this runtime.":"Mac-local inference endpoint.");
 $("endpoint").textContent=st.endpoint||"http://127.0.0.1:"+meta[engine].port+"/v1";const activeAlias=st.catalog?.armed?st.catalog.loaded:(st.alias||st.active_settings?.served_model_name||selectedLocalModel(s)?.api_alias||(engine==="mlx"?"default_model":null));$("apiAlias").textContent=(st.catalog?.armed?(activeAlias?"Active alias: "+activeAlias:"Choose an alias from the Models catalog")+" · ":(activeAlias?"Selected model alias: "+activeAlias+" · ":""))+(st.auth_supported===false?"Native API has no authentication; LAN access has separate settings":st.auth_enabled?"Bearer auth enabled":"OpenAI-compatible API");$("keyPanel").hidden=st.auth_supported===false||!(st.auth_enabled||s.settings.api_key_enabled);
 $("metrics").replaceChildren(metric("Process ID",metrics.pid??st.pid??"—"),metric("Uptime",fmtTime(metrics.uptime_seconds??metrics.uptime??st.uptime_seconds)),engine==="mlx"?metric("Output limit",st.active_settings?.max_tokens??s.settings.max_tokens??"—","Default reply length, not the model context window"):metric("Context",metrics.context??st.active_settings?.ctx_size??st.active_settings?.max_model_len??st.context??s.settings.ctx_size??s.settings.max_model_len??"—"),metric("Process RSS",fmtBytes(metrics.rss_bytes??metrics.memory_bytes??st.rss_bytes),"Measured process footprint, if reported"));
 if(st.catalog?.armed){$("metrics").append(metric("Model idle TTL",(st.catalog.loaded?st.catalog.idle_ttl_seconds:(s.settings.idle_ttl_minutes??0)*60)===0?"Disabled":fmtTime(st.catalog.loaded?st.catalog.idle_ttl_seconds:(s.settings.idle_ttl_minutes??0)*60)),metric("In-flight requests",st.catalog.inflight??0),metric("Idle time",fmtTime(st.catalog.idle_seconds)));if(st.catalog.detail)$("monitorDetail").textContent=st.catalog.detail;}
 const extra=Object.entries(metrics).filter(([key,val])=>!["pid","uptime_seconds","uptime","context","rss_bytes","memory_bytes"].includes(key)&&typeof val!=="object"&&val!==null);
 for(const [key,val] of extra.slice(0,6))$("metrics").append(metric(readable(key),/bytes$/.test(key)?fmtBytes(val):typeof val==="number"?Number(val.toFixed(2)).toLocaleString():String(val)));
 const modelKey=s.fields.find(f=>f.type==="model"||f.key==="model"||f.key==="model_id")?.key||"model";
 const selected=s.models.find(m=>m.id===(running?st.model||st.active_settings?.model:s.draft[modelKey]));
 $("modelMemory").textContent=fmtBytes(selected?.bytes);
 $("memoryNote").textContent=selected&&Number.isFinite(selected.bytes)?"On-disk model size, not a GPU memory measurement. Runtime overhead varies.":"File size only when available. Actual unified memory usage varies.";
 updateDot(engine);
}
function renderActions(){
 const s=current(),st=s.status||{},dirty=isDirty(),running=isRunning(st.status),restart=!!(st.needs_restart||st.restart_required),uninitialized=!s.initialized;
 const invalid=Array.from(document.querySelectorAll("#settingsGroups input,#settingsGroups select")).some(x=>!x.checkValidity());
 $("dirtyBadge").hidden=!dirty;$("revert").disabled=busy||(!dirty&&!invalid);$("save").disabled=busy||uninitialized||!dirty||invalid;
 const transitional=["starting","loading","stopping"].includes(st.status);
 $("start").disabled=!!s.editor||busy||uninitialized||invalid||transitional||running||st.installed===false||(!s.draft.model&&!s.draft.model_catalog_enabled);
 $("start").replaceChildren(document.createTextNode(running?"Server running ":"Start server "),Object.assign(document.createElement("span"),{textContent:"›"}));
 $("stop").disabled=busy||(!running&&!(st.status==="failed"||st.status==="error"));
 $("refresh").disabled=busy;
 document.querySelectorAll("button[data-engine]").forEach(x=>x.disabled=busy);
 $("scanModels").disabled=busy; document.querySelectorAll(".profile-edit,.profile-tune,.profile-tune-apply").forEach(x=>x.disabled=busy);
 $("save").textContent=s.editor?"Save defaults":"Save settings";
 document.querySelectorAll("button.model-use").forEach(x=>x.disabled=busy||x.dataset.modelEligible!=="true");
 document.querySelectorAll(".model-alias-save,[data-model-alias]").forEach(x=>x.disabled=busy||running);
 updateModelContext();
 $("actionTitle").textContent=invalid?"Fix invalid settings":s.editor?(dirty?"Unsaved model defaults":"Model defaults synced"):dirty?"Unsaved configuration":restart?"Restart required":st.profile_pending?"Next model load uses saved profile":running?"Server configured":"Configuration synced";
 $("actionDetail").textContent=invalid?"Check the bounded values in the settings form.":s.editor?"Only the selected model is affected; shared endpoint stays unchanged.":dirty?"Save settings or apply when starting the server.":restart?"Stop server, then start again to apply saved settings.":"Stored inside the AI Lab workspace.";
}
function takeDraft(){const s=current(),fields=Array.from(document.querySelectorAll("#settingsGroups input,#settingsGroups select"));if(fields.some(x=>!x.checkValidity()))throw new Error("One or more settings contains an invalid value.");return {...s.draft};}
async function mutate(action,body,success,discard=true){
 if(busy)return;const target=engine;busy=true;renderActions();
 try{await api(action,null,{engine:target,...body});await readAll(target,discard);tell(success,"info");}
 catch(e){tell(e.message);try{const st=await api("status",target);stores[target].status=st;renderStatus();}catch{}}
 finally{busy=false;renderActions();}
}
async function startServer(){
 try{const settings=takeDraft();await mutate("load",{settings},"Server start requested.");}catch(e){tell(e.message);}
}
async function saveSettings(){
 const s=current();
 try{
   takeDraft();
   if(!s.editor){await mutate("config",{settings:takeDraft()},"Configuration saved.");return;}
   if(busy)return;busy=true;renderActions();
   const selected=s.editor.model;
   try{await api("model-profile",null,{engine,model:selected,settings:profileValues(s)});delete (s.tunes||{})[selected];leaveProfile(s,false);await readAll(engine);setView("models");tell("Defaults saved for this model. They apply at its next load.","info");}
   finally{busy=false;renderActions();}
 }catch(e){tell(e.message);}
}
async function refresh(){if(busy)return;busy=true;renderActions();try{await readAll(engine);}catch(e){tell(e.message);}finally{busy=false;renderActions();}}
async function loadLogs(preview=false){
 const target=engine;try{const j=await api("logs",target);if(target!==engine)return;logText=String(j.logs??j.text??"");$("logPreview").textContent=logText.split("\n").slice(-6).join("\n")||"No log output yet.";if(!preview||view==="logs"){$("logText").textContent=logText||"No runtime logs yet.";}}
 catch(e){if(target===engine){if(!preview)$("logText").textContent=e.message;else $("logPreview").textContent="No log output available.";}}
}
async function copy(text){try{await navigator.clipboard.writeText(text);tell("Copied to clipboard.","info");}catch{tell("Clipboard not available. Select and copy the text manually.");}}
async function reveal(){
 if(revealedKey){revealedKey=null;$("apiKey").textContent="";$("keyValue").hidden=true;$("revealKey").textContent="Reveal API key";return;}
 try{const target=engine;const j=await api("key",null,{engine:target});if(engine!==target)return;revealedKey=String(j.key||"");if(!revealedKey){tell("No API key is configured.","info");return;}$("apiKey").textContent=revealedKey;$("keyValue").hidden=false;$("revealKey").textContent="Hide API key";}catch(e){tell(e.message);}
}
document.querySelectorAll("[data-engine]").forEach(b=>b.addEventListener("click",()=>selectEngine(b.dataset.engine)));
document.querySelectorAll("[data-view]").forEach(b=>b.addEventListener("click",()=>setView(b.dataset.view)));
$("mobileNav").addEventListener("click",()=>{const show=$("sidebar").classList.toggle("visible");$("mobileNav").setAttribute("aria-expanded",String(show))});
$("refresh").addEventListener("click",refresh);$("scanModels").addEventListener("click",refresh);
$("save").addEventListener("click",saveSettings);$("start").addEventListener("click",startServer);$("stop").addEventListener("click",()=>mutate("unload",{},"Server stopped.",false));
$("revert").addEventListener("click",()=>{const s=current();s.draft=s.editor?{...s.draft,...s.editor.baseline}:{...s.settings};renderSettings();renderActions();tell("Discarded unsaved changes.","info");});
$("closeProfileEditor").addEventListener("click",()=>setView("models"));
$("settingsSearch").addEventListener("input",renderSettings);$("expandAdvanced").addEventListener("click",()=>{showAdvanced=!showAdvanced;renderSettings();});$("modelSearch").addEventListener("input",renderModels);$("modelFilter").addEventListener("change",renderModels);
$("refreshLogs").addEventListener("click",()=>loadLogs());$("copyLogs").addEventListener("click",()=>copy(logText));
$("copyEndpoint").addEventListener("click",()=>copy($("endpoint").textContent));
$("copyLanEndpoint").addEventListener("click",()=>{if(!$("copyLanEndpoint").disabled)copy($("lanEndpoint").textContent);});
$("revealLanKey").addEventListener("click",async()=>{
 const value=$("lanKeyValue"),key=$("lanKey"),button=$("revealLanKey");
 if(!value.hidden){key.textContent="";value.hidden=true;button.textContent="Reveal LAN API key";return;}
 const target=engine;try{const j=await api("lan-key",null,{engine:target});if(engine!==target)return;key.textContent=String(j.key||"");value.hidden=!key.textContent;button.textContent="Hide LAN API key";}catch(e){tell(e.message);}
});
$("copyLanKey").addEventListener("click",()=>{if($("lanKey").textContent)copy($("lanKey").textContent);});
$("revealKey").addEventListener("click",reveal);$("copyKey").addEventListener("click",()=>{if(revealedKey)copy(revealedKey);});
window.addEventListener("beforeunload",e=>{if(Object.values(stores).some(s=>(s.editor?!equal(profileValues(s),s.editor.baseline):!equal(s.settings,s.draft))||Object.keys(s.profileDrafts||{}).length)){e.preventDefault();e.returnValue="";}});
async function init(){renderAll();await refresh();await poll();setInterval(poll,2500);}
init();

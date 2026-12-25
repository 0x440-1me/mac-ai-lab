"""Validated, loopback-only llama.cpp process control and launch settings."""
import contextlib
import http.client
import json
import math
import os
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from gguf_catalog import inspect_card, contained, SHARD, SIDE, integer

LOOP = "127.0.0.1"
CACHE_TYPES = ["f16","f32","bf16","q8_0","q5_0","q5_1","q4_0","q4_1","iq4_nl","f8_e4m3"]

def field(group,key,label,field_type,default,help,**kw):
    return dict(group=group,key=key,label=label,type=field_type,default=default,help=help,**kw)

def choice(group,key,label,default,options,help,**kw):
    return field(group,key,label,"select",default,help,options=options,**kw)

def num(group,key,label,default,lo,hi,help,step=1,**kw):
    return field(group,key,label,"integer" if step==1 else "number",default,help,min=lo,max=hi,step=step,**kw)

def toggle(group,key,label,default,help,**kw):
    return field(group,key,label,"boolean",default,help,**kw)

def txt(group,key,label,default,help,**kw):
    return field(group,key,label,"text",default,help,**kw)

FIELDS = [
    field("Model","model","Model","model","","Select a compatible local GGUF. Only first shards can be loaded."),
    txt("Model","alias","API model alias","local","The model ID sent by OpenAI-compatible clients."),
    field("Model","mmproj","Vision projector","auxiliary","","Optional matching mmproj GGUF from your library.",kind="projector"),
    field("Model","lora","LoRA adapter","auxiliary","","Optional local GGUF adapter; must match the base model.",kind="adapter"),
    toggle("Model","check_tensors","Validate tensors",False,"Check for invalid tensor values during model load.",advanced=True),
    num("Memory & compute","ctx_size","Context tokens",8192,0,1048576,"Total KV capacity; 0 uses the model training context. More tokens consume more unified memory."),
    txt("Memory & compute","gpu_layers","GPU layers","auto","auto, all, or a nonnegative number. Use 0 for CPU-only.",placeholder="auto"),
    choice("Memory & compute","flash_attn","Flash attention","auto",["auto","on","off"],"Choose automatic, forced or disabled; quantized V cache may require Flash Attention."),
    num("Memory & compute","threads","Generation threads",-1,-1,256,"-1 lets llama.cpp detect the CPU. Matches performance/efficiency tradeoffs."),
    num("Memory & compute","threads_batch","Prompt threads",-1,-1,256,"-1 follows generation threads."),
    num("Memory & compute","batch_size","Logical batch",2048,1,65536,"Maximum tokens in a prompt processing batch."),
    num("Memory & compute","ubatch_size","Physical microbatch",512,1,65536,"Smaller microbatches reduce peak memory; must not exceed the logical batch."),
    choice("Memory & compute","cache_type_k","K cache data type","f16",CACHE_TYPES,"Lower-bit KV caches trade some fidelity for memory savings."),
    choice("Memory & compute","cache_type_v","V cache data type","f16",CACHE_TYPES,"Quantized V requires Flash Attention; availability is backend/model-dependent."),
    toggle("Memory & compute","kv_offload","GPU KV cache",True,"Keep KV operations on the GPU for Metal inference."),
    choice("Memory & compute","load_mode","Model loading","auto",["auto","none","mmap","mlock","mmap+mlock"],"Memory mapping or resident memory; mlock can fail under OS pressure.",advanced=True),
    choice("Memory & compute","lazy_mode","Lazy tensor loading","auto",["auto","on","off"],"On-demand embedding reads require memory mapping.",advanced=True),
    toggle("Memory & compute","fit","Automatic memory fitting",True,"Allow llama.cpp to fit unset arguments to device memory.",advanced=True),
    num("Memory & compute","fit_target","Fit headroom (MiB)",1024,128,32768,"Minimum memory margin kept free when fitting.",advanced=True),
    num("Memory & compute","cpu_moe","MoE layers on CPU",0,0,1024,"Store first N Mixture-of-Experts layers on CPU; relevant only for MoE models.",advanced=True),
    toggle("Memory & compute","op_offload","Host tensor op offload",True,"Offload supported host tensor operations to device.",advanced=True),
    toggle("Memory & compute","repack","Weight repacking",True,"Permit optimized weight repacking.",advanced=True),
    num("Scheduling & cache","parallel","Parallel slots",1,1,64,"Number of simultaneous request slots; context is shared/split according to KV mode."),
    toggle("Scheduling & cache","cont_batching","Continuous batching",True,"Process requests together dynamically."),
    toggle("Scheduling & cache","kv_unified","Unified KV buffer",False,"Share KV storage across sequences (advanced; model support varies)."),
    toggle("Scheduling & cache","context_shift","Context shifting",False,"Shift older tokens out when generating beyond available context."),
    num("Scheduling & cache","keep","Keep initial prompt tokens",0,-1,1048576,"-1 keeps all initial prompt tokens when shifting.",advanced=True),
    toggle("Scheduling & cache","cache_prompt","Prompt caching",True,"Reuse compatible prefix tokens."),
    num("Scheduling & cache","cache_reuse","Cache reuse chunk size",0,0,65536,"Minimum matching chunks reused by shifting; requires prompt caching.",advanced=True),
    num("Scheduling & cache","cache_ram","Prompt cache MiB",2048,-1,32768,"0 disables RAM cache; -1 unlimited (avoid on a 64 GiB Mac)."),
    toggle("Scheduling & cache","disk_cache","Persist prompt cache",False,"Optional experimental local disk cache. Prompt data remains in the lab.",advanced=True),
    num("Scheduling & cache","disk_cache_size","Disk cache limit MiB",4096,256,65536,"Max space for disk prompt cache; only applies when enabled.",advanced=True),
    num("Scheduling & cache","ctx_checkpoints","Context checkpoints",32,0,256,"Limits per-slot prompt checkpoints.",advanced=True),
    toggle("Scheduling & cache","warmup","Warm up after load",True,"Runs a small internal warmup before serving requests.",advanced=True),
    choice("Context & templates","rope_scaling","RoPE scaling","model",["model","none","linear","yarn"],"Leave at model default unless a model explicitly supports extended context."),
    num("Context & templates","rope_scale","RoPE scale",1,0.01,128,"Context scaling factor; applied only when different from 1.",step=.01,advanced=True),
    num("Context & templates","rope_freq_base","RoPE base frequency",0,0,1000000000,"0 keeps model default.",advanced=True),
    num("Context & templates","yarn_orig_ctx","YaRN original context length",0,0,1048576,"0 uses the model original context.",advanced=True),
    toggle("Context & templates","jinja","Jinja chat template",True,"Render the model's supported template for client chat/tool requests; this dashboard has no chat."),
    txt("Context & templates","template_file","Template relative path","","Optional .jinja or .jinja2 file under models/, never an arbitrary file.",advanced=True),
    choice("Context & templates","reasoning","Reasoning mode","auto",["auto","on","off"],"Interpret thinking according to model support."),
    choice("Context & templates","reasoning_format","Reasoning format","auto",["auto","none","deepseek","deepseek-legacy"],"How thought tokens are represented in the API."),
    choice("Context & templates","reasoning_effort","Reasoning effort","default",["default","minimal","low","medium","high","xhigh","max"],"A model-template hint; unsupported templates may ignore it.",advanced=True),
    num("Context & templates","reasoning_budget","Reasoning token budget",-1,-1,1048576,"-1 unrestricted; 0 stops thinking immediately where supported.",advanced=True),
    choice("Speculation","spec_type","Speculative decoding","none",["none","draft-simple","draft-eagle3","draft-mtp","draft-dflash","draft-dspark","draft-dflash2","draft-lilicorr","ngram-simple","ngram-map-k","ngram-map-k4v","ngram-mod","ngram-cache"],"Choose only a method explicitly supported by your selected model.",advanced=True),
    field("Speculation","draft_model","Draft model","auxiliary","","Optional eligible local GGUF or matching MTP draft sidecar.",kind="draft",advanced=True),
    txt("Speculation","draft_gpu_layers","Draft GPU layers","auto","auto, all, or exact nonnegative layer count.",advanced=True),
    num("Speculation","draft_max","Max draft tokens",3,1,128,"Maximum drafted tokens for draft model methods.",advanced=True),
    num("Speculation","draft_min","Min draft tokens",0,0,128,"Must not exceed max draft tokens.",advanced=True),
    num("Sampling defaults","temperature","Temperature",0.8,0,2,"Default only; API request may override.",step=.01),
    num("Sampling defaults","top_k","Top K",40,0,65536,"0 disables top K."),
    num("Sampling defaults","top_p","Top P",.95,0,1,"1 disables nucleus filtering.",step=.01),
    num("Sampling defaults","min_p","Min P",.05,0,1,"0 disables min-p filtering.",step=.01),
    num("Sampling defaults","repeat_penalty","Repeat penalty",1.0,.1,4,"1 disables repetition penalty.",step=.01),
    num("Sampling defaults","repeat_last_n","Repeat history",64,-1,1048576,"-1 uses the full context.",advanced=True),
    num("Sampling defaults","typical_p","Typical P",1.0,0,1,"1 disables typical sampling.",step=.01,advanced=True),
    num("Sampling defaults","presence_penalty","Presence penalty",0.0,-2,2,"Default presence penalty.",step=.01),
    num("Sampling defaults","frequency_penalty","Frequency penalty",0.0,-2,2,"Default frequency penalty.",step=.01),
    num("Sampling defaults","dry_multiplier","DRY multiplier",0.0,0,5,"0 disables DRY repetition control.",step=.01,advanced=True),
    num("Sampling defaults","seed","RNG seed",-1,-1,2147483647,"-1 uses a random seed.",advanced=True),
    num("Sampling defaults","n_predict","Maximum output tokens",-1,-1,1048576,"-1 lets the server use its normal limit; requests can supply their own."),
    num("Endpoint & diagnostics","port","API port",8080,1024,65535,"Mac loopback; when LAN is enabled, both use this same port. Changes require restart."),
    toggle("Endpoint & diagnostics","lan_enabled","Expose to LAN",False,"Trusted private network only. save to enable on the active API port, or start the model. Save off to close access immediately."),
    toggle("Endpoint & diagnostics","lan_api_key_enabled","Require LAN API key",True,"Recommended. Turn off only on a trusted isolated LAN: devices on the active physical LAN subnet and existing explicitly approved peers may use the inference API without a key. Applies to new requests after Save."),
    toggle("Endpoint & diagnostics","model_catalog_enabled","On-demand model catalog",False,"Start a managed local API gateway. Its installed model catalog remains available while weights are unloaded; requires restart."),
    num("Endpoint & diagnostics","idle_ttl_minutes","Idle model TTL (minutes)",15,0,1440,"0 keeps weights loaded; 1–1440 minutes since inference completes. No idle unload while requests are active.",visible_if={"model_catalog_enabled":True}),
    toggle("Endpoint & diagnostics","api_key_enabled","Require API key",False,"Generated locally; clients send it as a Bearer token."),
    num("Endpoint & diagnostics","timeout","Server timeout (seconds)",3600,5,86400,"HTTP read/write timeout.",advanced=True),
    num("Endpoint & diagnostics","threads_http","HTTP threads",-1,-1,256,"-1 lets llama.cpp determine HTTP worker count.",advanced=True),
    num("Endpoint & diagnostics","verbosity","Log verbosity",3,0,5,"Higher levels may retain more request details in local logs.",advanced=True),
    toggle("Endpoint & diagnostics","perf","Detailed performance timings",True,"Enable local timing metrics.",advanced=True),
    toggle("Endpoint & diagnostics","metrics","Prometheus metrics",True,"Enable /metrics for request, token, timing and slot counters."),
]

FLAGS = {
    "ctx_size":"--ctx-size","gpu_layers":"--gpu-layers","flash_attn":"--flash-attn","threads":"--threads","threads_batch":"--threads-batch",
    "batch_size":"--batch-size","ubatch_size":"--ubatch-size","cache_type_k":"--cache-type-k","cache_type_v":"--cache-type-v","load_mode":"--load-mode","lazy_mode":"--lazy-mode",
    "fit_target":"--fit-target","cpu_moe":"--n-cpu-moe","parallel":"--parallel","keep":"--keep","cache_reuse":"--cache-reuse","cache_ram":"--cache-ram","ctx_checkpoints":"--ctx-checkpoints",
    "rope_scaling":"--rope-scaling","rope_scale":"--rope-scale","rope_freq_base":"--rope-freq-base","yarn_orig_ctx":"--yarn-orig-ctx",
    "reasoning":"--reasoning","reasoning_format":"--reasoning-format","reasoning_effort":"--reasoning-effort","reasoning_budget":"--reasoning-budget",
    "spec_type":"--spec-type","draft_gpu_layers":"--spec-draft-ngl","draft_max":"--spec-draft-n-max","draft_min":"--spec-draft-n-min",
    "temperature":"--temp","top_k":"--top-k","top_p":"--top-p","min_p":"--min-p","repeat_penalty":"--repeat-penalty","repeat_last_n":"--repeat-last-n","typical_p":"--typical-p",
    "presence_penalty":"--presence-penalty","frequency_penalty":"--frequency-penalty","dry_multiplier":"--dry-multiplier","seed":"--seed","n_predict":"--n-predict",
    "port":"--port","timeout":"--timeout","threads_http":"--threads-http","verbosity":"--verbosity",
}
SWITCHES = {
    "check_tensors":("--check-tensors",None),"kv_offload":("--kv-offload","--no-kv-offload"),"op_offload":("--op-offload","--no-op-offload"),"repack":("--repack","--no-repack"),
    "cont_batching":("--cont-batching","--no-cont-batching"),"kv_unified":("--kv-unified","--no-kv-unified"),"context_shift":("--context-shift","--no-context-shift"),
    "cache_prompt":("--cache-prompt","--no-cache-prompt"),"warmup":("--warmup","--no-warmup"),"jinja":("--jinja","--no-jinja"),"metrics":("--metrics",None),"perf":("--perf","--no-perf"),
}

PRESETS = [
    {"name":"Balanced · 8K","settings":{"ctx_size":8192,"gpu_layers":"auto","parallel":1,"batch_size":2048,"ubatch_size":512,"cache_type_k":"f16","cache_type_v":"f16","flash_attn":"auto","cache_ram":2048}},
    {"name":"Long context · 64K","settings":{"ctx_size":65536,"gpu_layers":"auto","parallel":1,"batch_size":1024,"ubatch_size":256,"cache_type_k":"q8_0","cache_type_v":"q8_0","flash_attn":"on","cache_ram":1024}},
    {"name":"Concurrent · 4 slots","settings":{"ctx_size":32768,"gpu_layers":"auto","parallel":4,"batch_size":2048,"ubatch_size":512,"cache_type_k":"f16","cache_type_v":"f16","flash_attn":"auto","cache_ram":2048,"cont_batching":True}},
    {"name":"Low memory · 4K","settings":{"ctx_size":4096,"gpu_layers":"auto","parallel":1,"batch_size":512,"ubatch_size":128,"cache_type_k":"q8_0","cache_type_v":"q8_0","flash_attn":"on","cache_ram":0}},
]
PROM_METRICS = {
    "llamacpp:prompt_tokens_total": "Prompt tokens",
    "llamacpp:tokens_predicted_total": "Generated tokens",
    "llamacpp:prompt_tokens_seconds": "Prompt tokens/s",
    "llamacpp:predicted_tokens_seconds": "Generation tokens/s",
    "llamacpp:requests_processing": "Active requests",
    "llamacpp:requests_deferred": "Queued requests",
    "llamacpp:kv_cache_usage_ratio": "KV cache utilization",
}

def atomic_private(path,value):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.is_symlink(): raise ValueError("Unexpected configuration symlink")
    p=path.with_name(path.name+"."+secrets.token_hex(8)+".tmp")
    try:
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write("\n");f.flush();os.fsync(f.fileno())
        p.replace(path)
    finally:
        with contextlib.suppress(FileNotFoundError):p.unlink()

class LlamaEngine:
    def __init__(self,root,port=8080):
        self.root=Path(root).resolve(); self.dir=self.root/"models"; self.bin=self.root/"bin"/"llama-server"
        self.log=self.root/"logs"/"llama-server.log";self.file=self.root/"studio"/"llama-settings.json"
        self.keyfile=self.root/"studio"/"llama-key.txt"
        for d in (self.dir/"gguf",self.dir/"library",self.log.parent,self.file.parent):
            if not contained(d,self.root):raise ValueError("Unsafe llama storage path")
            d.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.lock=threading.RLock();self.catalog_lock=threading.Lock()
        self.cached_rows=[];self.header_cache={};self.catalog_stamp=-1e9
        self.defaults={f["key"]:f["default"] for f in FIELDS};self.defaults["port"]=port
        self.settings=dict(self.defaults);self.active_settings=None;self.backend_port=None;self.proc=None;self.model=None;self.started=None;self.key=None;self.config_error=""
        if self.file.is_file() and not self.file.is_symlink():
            try:self.settings=self.validate(json.loads(self.file.read_text()),base=self.defaults)
            except (ValueError,OSError,TypeError):self.config_error="Stored settings are incompatible; defaults restored in memory. Save to replace them."
    def models(self,refresh=False):
        with self.catalog_lock:
            now=time.monotonic()
            if refresh or now-self.catalog_stamp>4:
                self.cached_rows=self.scan();self.catalog_stamp=now
            return list(self.cached_rows)
    def scan(self):
        result={};kept={}
        for folder in ("gguf","library"):
            base=self.dir/folder
            if not contained(base,self.dir) or base.is_symlink():continue
            for p in base.rglob("*"):
                if p.suffix.lower()!=".gguf" or p.is_symlink() or not contained(p,self.dir) or not p.is_file():continue
                rel=p.relative_to(self.dir).as_posix();m=SHARD.match(p.name)
                if m and int(m[2])!=1:continue
                try:
                    info=p.stat();size=info.st_size;fingerprint=(info.st_ino,size,info.st_mtime_ns,info.st_ctime_ns)
                    cached=self.header_cache.get(rel);pair=cached[1] if cached and cached[0]==fingerprint else inspect_card(p);kept[rel]=(fingerprint,pair)
                    good,why,ctx,ctx_source=pair;kind="model";shards=int(m[3]) if m else 1
                    # Sidecar classification is deliberately conservative; no vision/adapter/model mix-ups.
                    if re.search(r"(?:^|[-_/. ])(?:mmproj|projector)(?:$|[-_/. 0-9])",rel,re.I):kind="projector";good=False;why="Optional vision projector; select with matching base model"
                    elif re.search(r"(?:^|[-_/. ])(?:lora|adapter)(?:$|[-_/. 0-9])",rel,re.I):kind="adapter";good=False;why="Optional LoRA adapter; select with matching base model"
                    elif re.search(r"(?:^|[-_/. ])(?:mtp|draft)(?:$|[-_/. 0-9])",rel,re.I):kind="draft";good=False;why="Optional speculative draft/sidecar"
                    elif SIDE.search(rel) or not good:kind="auxiliary";good=False;why=why if not pair[0] else "Auxiliary or non-language model; preserved in library"
                    complete=1<=shards<=999
                    if m and complete:
                        for n in range(2,shards+1):
                            sibling=p.with_name("%s-%05d-of-%s%s"%(m[1],n,m[3],m[4]))
                            if not sibling.is_file() or sibling.is_symlink() or not contained(sibling,self.dir):complete=False;break
                            size+=sibling.stat().st_size
                    if not complete:good=False;kind="auxiliary";why="Incomplete or unsupported GGUF shard set"
                    result[rel]={"id":rel,"bytes":size,"eligible":good,"reason":why,"kind":kind,"shards":shards,"context_length":ctx if good else None,"context_source":ctx_source if good else None}
                except OSError:continue
        self.header_cache=kept
        return [result[k] for k in sorted(result,key=str.casefold)]
    def configuration(self):
        with self.lock:return {"engine":"llama","settings":dict(self.settings),"fields":FIELDS,"presets":PRESETS,"model_dir":str(self.dir),"detail":self.config_error}
    def validate(self,d,base=None):
        if not isinstance(d,dict):raise ValueError("Settings must be an object")
        if set(d)-self.defaults.keys():raise ValueError("Unknown settings: "+", ".join(sorted(set(d)-self.defaults.keys())))
        v=dict(base if base is not None else self.settings);v.update(d)
        for f in FIELDS:
            k=f["key"];x=v[k];t=f["type"]
            if t=="integer":integer(x,f["min"],f["max"],f["label"])
            elif t=="number":
                if isinstance(x,bool) or not isinstance(x,(float,int)) or not math.isfinite(x) or not f["min"]<=x<=f["max"]:raise ValueError("Invalid "+f["label"])
            elif t=="boolean":
                if not isinstance(x,bool):raise ValueError("Invalid "+f["label"])
            elif t=="select":
                if x not in f["options"]:raise ValueError("Invalid "+f["label"])
            elif not isinstance(x,str) or len(x)>4096 or any(c in x for c in ("\0","\r","\n")):raise ValueError("Invalid "+f["label"])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}",v["alias"]):raise ValueError("Model alias: use 1–128 letters, numbers, dot, underscore or hyphen")
        for k in ("gpu_layers","draft_gpu_layers"):
            if not re.fullmatch(r"auto|all|[0-9]{1,4}",v[k]):raise ValueError("GPU layers must be auto, all, or a nonnegative count")
        if v["port"] in (8787,9120,8081):raise ValueError("Choose a port not reserved for Studio, Hermes or MLX-LM")
        if v["ctx_size"] not in (0,) and v["ctx_size"]<512:raise ValueError("Context must be 0 or at least 512 tokens")
        if v["ctx_size"] and v["ctx_size"]//v["parallel"]<512:raise ValueError("Allow at least 512 context tokens per slot")
        if v["ubatch_size"]>v["batch_size"]:raise ValueError("Physical microbatch cannot exceed logical batch")
        if v["cache_type_v"] not in ("f16","f32","bf16") and v["flash_attn"]=="off":raise ValueError("Quantized V cache requires Flash Attention")
        if v["lazy_mode"]=="on" and v["load_mode"] not in ("mmap","mmap+mlock","auto"):raise ValueError("Lazy tensor loading requires memory mapping")
        if v["disk_cache"] and v["cache_ram"]==0:raise ValueError("Disk prompt cache requires nonzero RAM cache")
        if v["cache_reuse"] and not v["cache_prompt"]:raise ValueError("Cache reuse requires prompt caching")
        if v["draft_min"]>v["draft_max"]:raise ValueError("Minimum draft tokens cannot exceed maximum")
        if v["spec_type"].startswith("draft-") and not v["draft_model"] and v["spec_type"]!="draft-mtp":raise ValueError("Choose a compatible draft model for this speculative method")
        if v["draft_model"] and not v["spec_type"].startswith("draft-"):raise ValueError("Choose a draft-based speculative method to load the draft model")
        if v["rope_scaling"]=="model" and any(v[k]!=self.defaults[k] for k in ("rope_scale","rope_freq_base","yarn_orig_ctx")):raise ValueError("Select a RoPE method before overriding scaling or frequency")
        if v["yarn_orig_ctx"] and v["rope_scaling"]!="yarn":raise ValueError("YaRN original context requires YaRN scaling")
        for k in ("model","mmproj","lora","draft_model","template_file"):
            value=v[k]
            if value and (Path(value).is_absolute() or ".." in Path(value).parts or not contained(self.dir/value,self.dir)):raise ValueError("Model and sidecar paths must stay under the model library")
        return v
    def validate_selection(self,v):
        rows={r["id"]:r for r in self.models(True)}
        for key,kinds in (("model",("model",)),("mmproj",("projector",)),("lora",("adapter",)),("draft_model",("draft","model"))):
            ident=v[key]
            if key!="model" and not ident:continue
            row=rows.get(ident)
            path=self.dir/ident
            if not row or row["kind"] not in kinds or not path.is_file() or path.is_symlink() or not contained(path,self.dir) or (key=="model" and not row["eligible"]):raise ValueError("Choose a compatible "+key.replace("_"," ")+" from the local catalog")
            if key=="lora" and ("," in str(path) or ":" in str(path)):raise ValueError("LoRA path contains a separator used by llama.cpp")
            if key=="draft_model" and ident==v["model"]:raise ValueError("Draft model cannot be the selected main model")
        if v["template_file"]:
            p=self.dir/v["template_file"]
            if p.suffix not in (".jinja",".jinja2") or p.is_symlink() or not p.is_file() or not contained(p,self.dir):raise ValueError("Template must be an existing local .jinja or .jinja2 file under models/")
    def config(self,d):
        with self.lock:
            v=self.validate(d)
            atomic_private(self.file,v);self.settings=v;self.config_error=""
            return dict(v)
    def get_key(self):
        if self.keyfile.is_symlink() or not contained(self.keyfile,self.root):raise ValueError("Unexpected API key path")
        try:
            if self.keyfile.stat().st_mode & 0o077 or not self.keyfile.is_file():raise ValueError("API key file is not private")
            key=self.keyfile.read_text().strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",key):raise ValueError("Invalid stored key")
            return key
        except FileNotFoundError:
            key=secrets.token_urlsafe(36)
            fd=os.open(self.keyfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,"w") as f:f.write(key+"\n")
            return key
    def reveal_key(self):
        with self.lock:
            if not (self.settings["api_key_enabled"] or self.active_settings and self.active_settings["api_key_enabled"]):raise ValueError("Enable API key authentication first")
            return self.get_key()
    def process_env(self):
        # Runtime wrapper supplies the lab home/caches; never inherit flags that can enable tools, tunnels or arbitrary binds.
        return {k:v for k,v in os.environ.items() if not k.startswith("LLAMA_ARG_") and k not in ("LLAMA_API_KEY","LLAMA_LOG_LEVEL","MTMD_BACKEND_DEVICE")}
    def args(self,v):
        args=[str(self.bin),"--model",str(self.dir/v["model"]),"--host",LOOP,"--alias",v["alias"],"--no-ui","--cors-origins","localhost","--no-cors-credentials","--log-colors","off"]
        for k,flag in FLAGS.items():
            if k in ("draft_gpu_layers","draft_min","draft_max") and not v["spec_type"].startswith("draft-"):continue
            if k=="spec_type" and v[k]=="none":continue
            if k=="rope_scaling" and v[k]=="model":continue
            if k in ("rope_scale","rope_freq_base","yarn_orig_ctx") and v[k]==self.defaults[k]:continue
            if k in ("cpu_moe","cache_reuse") and v[k]==0:continue
            args += [flag,str(v[k])]
        for k,(yes,no) in SWITCHES.items():
            if flag:=yes if v[k] else no:args.append(flag)
        args+=["--fit","on" if v["fit"] else "off"]
        for k,flag in (("mmproj","--mmproj"),("lora","--lora"),("draft_model","--spec-draft-model"),("template_file","--chat-template-file")):
            if v[k]:args += [flag,str(self.dir/v[k])]
        if v["disk_cache"]:
            disk=self.root/"cache"/"llama-prompts"
            if not contained(disk,self.root):raise ValueError("Prompt cache path escapes the lab")
            disk.mkdir(mode=0o700,parents=True,exist_ok=True)
            args+=["--cache-disk",str(disk),"--cache-disk-max-size",str(v["disk_cache_size"])]
        if v["api_key_enabled"]:
            self.get_key();args+=["--api-key-file",str(self.keyfile)]
        return args
    def state(self):
        with self.lock:
            v=self.active_settings or self.settings
            result={"engine":"llama","model":self.model,"context":v["ctx_size"],"detail":self.config_error,"endpoint":f"http://{LOOP}:{v['port']}/v1","settings":dict(self.settings),"active_settings":dict(self.active_settings) if self.active_settings else None,"needs_restart":bool(self.active_settings and self.settings!=self.active_settings),"installed":self.bin.is_file() and contained(self.bin,self.root) and os.access(self.bin,os.X_OK),"auth_enabled":v["api_key_enabled"],"key_hint":"••••••••" if v["api_key_enabled"] else "","alias":v["alias"],"metrics":{}}
            if self.proc is None:result["status"]="offline"
            elif self.proc.poll() is not None:
                result.update(status="failed",detail=f"llama-server exited ({self.proc.returncode}). Check engine log.")
            else:
                result.update(status="loading",pid=self.proc.pid,uptime_seconds=int(time.monotonic()-self.started))
                with contextlib.suppress(OSError,subprocess.SubprocessError,ValueError):
                    result["rss_bytes"]=int(subprocess.check_output(["/bin/ps","-o","rss=","-p",str(self.proc.pid)],text=True,timeout=.8).strip())*1024
                try:
                    code,raw=self.http(v,"/health")
                    if code==200 and self.proc.poll() is None:
                        result["status"]="ready"
                        if v["metrics"]:
                            code,m=self.http(v,"/metrics")
                            if code==200:
                                for k,line in PROM_METRICS.items():
                                    match=re.search(r"^"+re.escape(k)+r"(?:\{[^}]*\})?\s+([-+eE.0-9]+)(?:\s|$)",m,re.M)
                                    if match:
                                        with contextlib.suppress(ValueError):
                                            n=float(match[1])
                                            if math.isfinite(n):result["metrics"][line]=round(n,3)
                except (OSError,http.client.HTTPException):pass
            return result
    def http(self,v,path):
        conn=http.client.HTTPConnection(LOOP,self.backend_port or v["port"],timeout=.45)
        try:
            headers={"Authorization":"Bearer "+self.key} if self.key and v["api_key_enabled"] else {}
            conn.request("GET",path,headers=headers)
            r=conn.getresponse();return r.status,r.read(262144).decode(errors="replace")
        finally:conn.close()
    def logs(self):
        if not self.log.is_file() or self.log.is_symlink():return ""
        with self.log.open("rb") as f:
            f.seek(max(0,self.log.stat().st_size-24000));raw=f.read(24000).decode(errors="replace")
        keys=[self.key]
        if self.keyfile.is_file() and not self.keyfile.is_symlink() and contained(self.keyfile,self.root):
            with contextlib.suppress(OSError):keys.append(self.keyfile.read_text().strip())
        for key in keys:
            if key:raw=raw.replace(key,"[REDACTED]")
        return raw
    def unload(self):
        with self.lock:
            p=self.proc
            if p and p.poll() is None:
                p.terminate()
                try:p.wait(timeout=8)
                except subprocess.TimeoutExpired:p.kill();p.wait(timeout=4)
            self.proc=None;self.model=None;self.active_settings=None;self.backend_port=None;self.started=None;self.key=None
    def load(self,d,*,internal_port=None,persist=True):
        with self.lock:
            v=self.validate(d);self.validate_selection(v)
            if not self.bin.is_file() or not contained(self.bin,self.root) or not os.access(self.bin,os.X_OK):raise ValueError("llama.cpp is not installed. Run ./install.sh llama.")
            if self.proc and self.proc.poll() is None:
                if self.active_settings==v:return self.state()
                raise ValueError("Server already running; stop before applying changed settings")
            current_port=self.active_settings["port"] if self.active_settings and self.proc and self.proc.poll() is None else None
            listen_port=internal_port or v["port"]
            if listen_port!=current_port:
                with socket.socket() as sock:
                    sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                    try:sock.bind((LOOP,listen_port))
                    except OSError:raise ValueError("API port is busy; no process was stopped")
            args=self.args({**v,"port":listen_port})
            # Save only validated choices; stop our prior process only after validation and port preflight.
            if persist:self.config(v)
            self.unload()
            self.key=self.get_key() if v["api_key_enabled"] else None
            if self.log.is_symlink():raise ValueError("Unexpected log symlink")
            with self.log.open("wb") as out:self.proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,env=self.process_env(),cwd=self.root)
            self.active_settings=dict(v);self.backend_port=listen_port;self.model=v["model"];self.started=time.monotonic()
            return self.state()

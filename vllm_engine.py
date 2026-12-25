"""Local vLLM-Metal management; no inference/chat implementation in this UI."""
from pathlib import Path
import contextlib, http.client, json, math, os, re, secrets, signal, socket, struct, subprocess, threading, time

from gguf_catalog import INT_TYPES, context_value, record_context
from gguf_catalog import local_hf_context

LOOP = "127.0.0.1"
PORT = 8082
# Based on official vLLM-Metal Recipes + Configuration and vLLM serve docs.
# Scope explicitly excludes arbitrary CLI/remote code, worker/Ray network settings,
# executable paths, filesystem-media access, and unverified experimental flags.
def field(group,key,label,kind,default,help="",**extra):
    return dict(group=group,key=key,label=label,type=kind,default=default,help=help,**extra)

FIELDS = [
    field("Model","source","Model source","select","local","Safetensors local/HF, or experimental supported single-file GGUF local/HF; not all GGUF architectures work in Metal.",options=["local","hf","gguf","hf_gguf"]),
    field("Model","model","Model folder / HF repo ID","text","","Local path relative to models or HF namespace/repo, with :QUANT for experimental remote GGUF."),
    field("Model","tokenizer_source","GGUF tokenizer source","select","hf","Choose matching original Hugging Face config/tokenizer or a local copy.",options=["local","hf"],visible_if={"source":["gguf","hf_gguf"]}),
    field("Model","tokenizer","Matching GGUF tokenizer","text","","Required for GGUF; you must choose the exact matching model variant and vocabulary. Remote tokenizer matching is not verified before startup. Vision, shard sets, LoRA and some quant types are not supported.",visible_if={"source":["gguf","hf_gguf"]}),
    field("Model","hf_offline","Use HF cache only","boolean",True,"Disable network fetching. For a first HF repository download, intentionally switch this off."),
    field("Model","served_model_name","API model alias","text","local","Use this name in external OpenAI-compatible clients."),
    field("Memory & batching","max_model_len","Context window","integer",8192,"Reduce this if Metal cannot fit the requested KV cache.",min=512,max=262144,step=512),
    field("Memory & batching","max_num_seqs","Maximum sequences","integer",4,"Maximum simultaneous requests admitted per scheduler step.",min=1,max=128,step=1),
    field("Memory & batching","max_num_batched_tokens","Maximum batched tokens","integer",2048,"Lower this to reduce prefill peak memory. Native paged KV routing is chosen by Metal for eligible models, not a generic on/off switch.",min=256,max=65536,step=256),
    field("Memory & batching","prefix_caching","Prefix caching","boolean",True,"Reuse eligible previously computed prompt prefixes; disable for isolated performance comparisons."),
    field("Memory & batching","gpu_memory_utilization","Metal memory fraction","number",0.75,"Fraction of Metal recommended working set used by weights and cache; not total system RAM.",min=0.1,max=0.95,step=0.05),
    field("Memory & batching","dtype","Compute dtype","select","auto","Auto follows model configuration; explicit precision must be supported by the model.",options=["auto","float16","bfloat16"]),
    field("Agent support","tool_call_parser","Tool-call parser","select","none","Enable only when the specific model uses this tool format.",options=["none","qwen3_coder","hermes"]),
    field("Agent support","reasoning_parser","Reasoning parser","select","none","Use the supported model-specific reasoning format.",options=["none","qwen3"]),
    field("Endpoint","port","API port","integer",PORT,"Mac loopback; when LAN is enabled, both use this same port. Changes require restart.",min=1024,max=65535,step=1),
    field("Endpoint","lan_enabled","Expose to LAN","boolean",False,"Trusted private network only. save to enable on the active API port, or start the model. Save off to close access immediately."),
    field("Endpoint","lan_api_key_enabled","Require LAN API key","boolean",True,"Recommended. Turn off only on a trusted isolated LAN: devices on the active physical LAN subnet and existing explicitly approved peers may use the inference API without a key. Applies to new requests after Save."),
    field("Endpoint","model_catalog_enabled","On-demand model catalog","boolean",False,"Start a managed local API gateway. Its installed model catalog remains available while weights are unloaded; requires restart."),
    field("Endpoint","idle_ttl_minutes","Idle model TTL (minutes)","integer",15,"0 keeps weights loaded; 1–1440 minutes since inference completes. No idle unload while requests are active.",min=0,max=1440,step=1,visible_if={"model_catalog_enabled":True}),
    field("Endpoint","api_key_enabled","Protect OpenAI API","boolean",True,"Generated local secret protects upstream OpenAI API routes only; some diagnostic/native routes remain unauthenticated. Never expose or forward the listener."),
]
DEFAULTS={f["key"]:f["default"] for f in FIELDS}
PRESETS=[
    {"name":"Memory cautious","settings":{"max_model_len":4096,"max_num_seqs":1,"max_num_batched_tokens":1024,"gpu_memory_utilization":0.60}},
    {"name":"Balanced 64 GiB","settings":{"max_model_len":8192,"max_num_seqs":4,"max_num_batched_tokens":2048,"gpu_memory_utilization":0.75}},
    {"name":"Long agent context","settings":{"max_model_len":32768,"max_num_seqs":2,"max_num_batched_tokens":2048,"gpu_memory_utilization":0.80}},
    {"name":"Qwen agent tools","settings":{"tool_call_parser":"qwen3_coder","reasoning_parser":"qwen3"}},
]
HF_RE=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
ALIAS_RE=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}\Z")
GGUF_ARCHES={"qwen2","qwen3","qwen3moe","llama","mistral","qwen35","qwen35moe","gemma3","gemma4","inkling2_loop"}
GGUF_QTYPES={0,1,2,3,6,7,8,10,11,12,13,14,16,17,18,20,21,22,23,30}
GGUF_REMOTE_QUANTS={"Q8_0","Q4_0","Q4_1","Q5_0","Q5_1","Q2_K","Q2_K_S","Q2_K_M","Q2_K_L","Q3_K","Q3_K_S","Q3_K_M","Q3_K_L","Q4_K_S","Q4_K_M","Q4_K_L","Q5_K_S","Q5_K_M","Q5_K_L","Q6_K","Q6_K_L","IQ4_NL","IQ4_XS","IQ3_S","IQ3_M","IQ3_XS","IQ3_XXS","IQ2_M","IQ2_S","IQ2_XS","IQ2_XXS","F32","F16","BF16"}
GGUF_AUX=re.compile(r"(?:^|[-_./ ])(?:mmproj|projector|vision.encoder|adapter|lora|mtp|draft|eagle)(?:$|[-_./ 0-9])",re.I)
GGUF_SHARD=re.compile(r"-[0-9]{5}-of-[0-9]{5}\.gguf$",re.I)
GGUF_TOKENIZER_TYPES={
    "llama":{"llama","mistral"},"mistral":{"mistral","llama"},
    "qwen2":{"qwen2"},"qwen3":{"qwen3"},"qwen3moe":{"qwen3_moe","qwen3moe"},
    "qwen35":{"qwen3_5","qwen35","qwen3_5_text"},"qwen35moe":{"qwen3_5_moe","qwen35moe","qwen3_5_moe_text"},
    "gemma3":{"gemma3","gemma3_text"},"gemma4":{"gemma4","gemma4_text"},"inkling2_loop":{"inkling2_loop","inkling2"},
}
def valid_hf(repo):
    return isinstance(repo,str) and bool(HF_RE.fullmatch(repo)) and "--" not in repo and ".." not in repo and not repo.endswith((".","-",".git"))

def gguf_header(p,with_context=False):
    """Inspect architecture and actual quant tensor metadata, no weights loaded."""
    if GGUF_AUX.search(p.name) or GGUF_SHARD.search(p.name):
        raise ValueError("Auxiliary or sharded GGUF is not supported by vLLM-Metal")
    sizes={0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
    with p.open("rb") as f:
        limit=min(os.fstat(f.fileno()).st_size,128*1024*1024)
        item_budget=2_000_000
        def take(n):
            if n<0 or f.tell()+n>limit: raise ValueError("GGUF header exceeds inspection bounds")
            data=f.read(n)
            if len(data)!=n: raise ValueError("Truncated GGUF header")
            return data
        def advance(n):
            if n<0 or f.tell()+n>limit: raise ValueError("Truncated or over-budget GGUF header")
            f.seek(n,os.SEEK_CUR)
        def u32(): return struct.unpack("<I",take(4))[0]
        def u64(): return struct.unpack("<Q",take(8))[0]
        def string(maxlen):
            n=u64()
            if n>maxlen: raise ValueError("GGUF metadata string too long")
            return take(n).decode("utf-8")
        def skip(typ,depth=0):
            nonlocal item_budget
            if depth>2: raise ValueError("Unsupported GGUF metadata nesting")
            if typ in sizes: advance(sizes[typ])
            elif typ==8: advance(u64())
            elif typ==9:
                sub=u32(); n=u64()
                if sub in sizes: advance(n*sizes[sub])
                else:
                    item_budget-=n
                    if item_budget<0: raise ValueError("GGUF metadata list too large")
                    for _ in range(n): skip(sub,depth+1)
            else: raise ValueError("Unrecognized GGUF metadata type")
        if take(4)!=b"GGUF" or u32() not in (2,3): raise ValueError("Not a supported GGUF v2/v3 container")
        nt,nkv=u64(),u64()
        if not 0<nt<=300000 or nkv>65536: raise ValueError("GGUF tensor/metadata count outside inspection bounds")
        arch=None
        arch_invalid=False
        contexts={}
        experts=[]
        split_count=1
        for _ in range(nkv):
            key=string(16384); typ=u32()
            if key=="general.architecture":
                if typ!=8:
                    arch_invalid=True;skip(typ);continue
                name=string(256)
                if arch is not None and arch!=name: raise ValueError("Conflicting GGUF architecture metadata")
                arch=name
            elif re.fullmatch(r"[A-Za-z0-9_-]+\.context_length",key):
                if typ in INT_TYPES: record_context(contexts,key,int.from_bytes(take(sizes[typ]),"little",signed=typ in (1,3,5,11)))
                else: record_context(contexts,key,None);skip(typ)
            elif key=="split.count" and typ in (0,1,2,3,4,5,10,11):
                split_count=int.from_bytes(take(sizes[typ]),"little",signed=typ in (1,3,5,11))
            elif key.endswith(".expert_count") and typ in (4,5,10,11):
                experts.append((key,int.from_bytes(take(sizes[typ]),"little",signed=typ in (5,11))))
            else: skip(typ)
        if split_count!=1: raise ValueError("Sharded GGUF metadata is not supported by vLLM-Metal")
        if arch not in GGUF_ARCHES: raise ValueError("GGUF architecture not in verified Metal families: "+str(arch))
        if arch=="gemma4" and any(n>0 for _,n in experts):
            raise ValueError("Gemma 4 MoE GGUF is unsupported; dense variants only")
        unsupported=set()
        for _ in range(nt):
            string(16384)
            nd=u32()
            if nd==0 or nd>4: raise ValueError("Invalid GGUF tensor dimensions")
            advance(nd*8); qtype=u32(); u64()
            if qtype not in GGUF_QTYPES: unsupported.add(qtype)
        if unsupported: raise ValueError("Unsupported GGUF tensor qtype IDs: "+", ".join(str(x) for x in sorted(unsupported)))
        return (arch,*(context_value(contexts,arch) if not arch_invalid else (None,None))) if with_context else arch


def inside(path,root):
    try: path.resolve().relative_to(root.resolve()); return True
    except (OSError, ValueError, RuntimeError): return False

def safe_save(path,obj):
    tmp=path.with_name(path.name+"."+secrets.token_hex(8)+".tmp")
    with tmp.open("x", encoding="utf-8") as f:
        os.fchmod(f.fileno(),0o600)
        json.dump(obj,f,indent=2)
    tmp.replace(path)

class VLLMEngine:
    def __init__(self,root,port=PORT):
        self.root=Path(root).resolve()
        self.model_dir=self.root/"models"
        self.bin=self.root/"bin"/"vllm"
        self.dir=self.root/"studio"
        self.log=self.root/"logs"/"vllm.log"
        self.pref=self.dir/"vllm-settings.json"
        self.key_file=self.dir/"vllm-key"
        for p in (self.dir,self.model_dir,self.log.parent):
            if not inside(p,self.root): raise ValueError("Unsafe vLLM storage path")
            p.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.lock=threading.RLock()
        self.settings={**DEFAULTS,"port":port}
        if self.pref.is_file() and not self.pref.is_symlink():
            try:
                data=json.loads(self.pref.read_text(encoding="utf-8"))
                self.settings=self.validate(data,self.settings)
            except (ValueError,TypeError,OSError): pass
        self.active_settings=None
        self.proc=None
        self.started=None
        self.active_key=None
        self.cached_rows=[]
        self.gguf_cache={}
        self.catalog_stamp=-1e9
        self.catalog_lock=threading.Lock()
        self.last_ready=False
        self.last_metric={}
        self.metrics_time=-1e9
        self.metrics_previous=None

    def validate(self,data,base=None):
        if not isinstance(data,dict): raise ValueError("Expected vLLM settings object")
        if "settings" in data and isinstance(data["settings"],dict): data=data["settings"]
        # Route wrapper engine and action names are not model settings.
        data={k:v for k,v in data.items() if k not in ("engine","action")}
        unknown=set(data)-set(DEFAULTS)
        if unknown: raise ValueError("Unknown vLLM setting: "+", ".join(sorted(unknown)))
        result={**(base or DEFAULTS),**data}
        for f in FIELDS:
            v=result[f["key"]]; t=f["type"]
            if t=="select":
                if v not in f["options"]: raise ValueError("Invalid "+f["label"])
            elif t=="integer":
                if isinstance(v,bool) or not isinstance(v,int) or not f["min"]<=v<=f["max"]: raise ValueError("Invalid "+f["label"])
            elif t=="number":
                if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not f["min"]<=v<=f["max"]: raise ValueError("Invalid "+f["label"])
            elif t=="boolean":
                if not isinstance(v,bool): raise ValueError("Invalid "+f["label"])
            elif t=="text":
                if not isinstance(v,str) or len(v)>1024 or any(ord(c)<32 or ord(c)==127 for c in v): raise ValueError("Invalid "+f["label"])
        if result["port"] in (8080,8081,8787,9120): raise ValueError("Port reserved by another AI Lab service")
        if not ALIAS_RE.fullmatch(result["served_model_name"]): raise ValueError("Invalid API model alias")
        model=result["model"]
        if model:
            if result["source"]=="hf" and not valid_hf(model):
                raise ValueError("Hugging Face model must be namespace/repo, not URL, revision or executable path")
            if result["source"]=="hf_gguf":
                repo,sep,quant=model.rpartition(":")
                if not sep or not valid_hf(repo) or quant not in GGUF_REMOTE_QUANTS:
                    raise ValueError("GGUF reference must be namespace/repo:SUPPORTED_QUANT (e.g. Q4_K_M)")
            if result["source"] in ("local","gguf"): self.model_path(model)
        if result["source"] in ("gguf","hf_gguf") and result["tokenizer"]:
            if result["tokenizer_source"]=="hf" and not valid_hf(result["tokenizer"]):
                raise ValueError("GGUF tokenizer must be matching namespace/repo")
            if result["tokenizer_source"]=="local": self.model_path(result["tokenizer"])
        return result

    def model_path(self,name):
        if not isinstance(name,str) or not name or Path(name).is_absolute() or "\\" in name or any(ord(c)<32 or ord(c)==127 for c in name):
            raise ValueError("Choose a model folder relative to the model library")
        parts=name.split("/")
        if any(x in ("",".","..") or x.startswith("-") for x in parts):
            raise ValueError("Invalid relative model path")
        p=self.model_dir/name
        if not inside(p,self.model_dir): raise ValueError("Model folder escapes the model library")
        return p

    def probe_model(self,p):
        if not p.is_dir() or not inside(p,self.model_dir):
            return False,0,"Missing or external model directory"
        cfg=p/"config.json"
        try:
            if not cfg.is_file() or not inside(cfg,self.model_dir) or cfg.stat().st_size>2*1024*1024:
                return False,0,"Missing bounded config.json"
            v=json.loads(cfg.read_text(encoding="utf-8"))
            if not isinstance(v,dict) or not isinstance(v.get("model_type"),str) and not isinstance(v.get("architectures"),list):
                return False,0,"No recognized model architecture metadata"
            weights=list(p.glob("*.safetensors"))
            if not weights: return False,0,"No Safetensors weights in this directory; GGUF files belong to llama.cpp"
            size=0
            for directory,dirs,files in os.walk(p,followlinks=False):
                for name in dirs+files:
                    w=Path(directory)/name
                    # Reject even non-weight links outside root (tokenizers,
                    # generation config, and other assets are also read upstream).
                    if not inside(w,self.model_dir): return False,0,"Directory contains a path outside the model library"
                    if w.is_symlink() and w.is_dir(): return False,0,"Directory symlinks are unsupported"
            for w in weights:
                if not w.is_file() or not inside(w,self.model_dir): return False,0,"Invalid Safetensors path"
                size+=w.stat().st_size
            return True,size,"Safetensors + config; backend architecture compatibility verified at startup"
        except (OSError,ValueError,UnicodeError): return False,0,"Cannot inspect model metadata"

    def probe_gguf(self,p):
        if p.suffix.lower()!=".gguf" or not p.is_file() or p.is_symlink() or not inside(p,self.model_dir):
            return False,0,"Missing or outside GGUF file",None,None,None
        try:
            size=p.stat().st_size
            arch,ctx,source=gguf_header(p,with_context=True)
            return True,size,arch+" • selected single-file GGUF; matching HF tokenizer/config required; load compatibility unverified",arch,ctx,source
        except (OSError,ValueError,UnicodeError,struct.error) as exc:
            return False,0,str(exc),None,None,None

    def tokenizer_path(self,name,arch):
        p=self.model_path(name)
        cfg=p/"config.json"
        try:
            if not p.is_dir() or not cfg.is_file() or not inside(cfg,self.model_dir) or cfg.stat().st_size>2*1024*1024:
                raise ValueError("GGUF tokenizer folder must include config.json")
            v=json.loads(cfg.read_text(encoding="utf-8"))
            if not isinstance(v,dict): raise ValueError("Invalid tokenizer config")
            model_type=v.get("model_type")
            if arch and model_type not in GGUF_TOKENIZER_TYPES.get(arch,set()):
                raise ValueError("Tokeniser config model_type does not match GGUF family "+arch)
            if not any((p/x).is_file() for x in ("tokenizer.json","tokenizer.model","vocab.json","spiece.model")):
                raise ValueError("Tokenizer folder needs actual tokenizer vocabulary/model files")
            for directory,dirs,files in os.walk(p,followlinks=False):
                for name in dirs+files:
                    q=Path(directory)/name
                    if not inside(q,self.model_dir) or q.is_symlink() and q.is_dir(): raise ValueError("Tokenizer path escapes library")
            return str(p.resolve())
        except (OSError,UnicodeError) as exc: raise ValueError("Cannot read tokenizer metadata") from exc

    def models(self,refresh=False):
        with self.catalog_lock:
            if not refresh and time.monotonic()-self.catalog_stamp<4: return list(self.cached_rows)
            rows={}
            next_cache={}
            # os.walk does not follow directory symlinks; separately allow
            # Hugging Face's file links into the contained blobs store.
            for directory,dirs,files in os.walk(self.model_dir,followlinks=False):
                p=Path(directory)
                dirs[:]=[d for d in dirs if not (p/d).is_symlink() and inside(p/d,self.model_dir)]
                if "config.json" in files:
                    ok,size,why=self.probe_model(p)
                    ident=p.relative_to(self.model_dir).as_posix()
                    if ident!=".":
                        ctx,source=local_hf_context(p,self.model_dir) if ok else (None,None)
                        rows[ident]={"id":ident,"bytes":size,"eligible":ok,"reason":why,"format":"safetensors","context_length":ctx,"context_source":source}
                for name in files:
                    if not name.lower().endswith(".gguf"): continue
                    model=p/name
                    ident=model.relative_to(self.model_dir).as_posix()
                    try:
                        stat=model.lstat()
                        stamp=(stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
                    except OSError: continue
                    old=self.gguf_cache.get(ident)
                    result=old[1] if old and old[0]==stamp else self.probe_gguf(model)
                    next_cache[ident]=(stamp,result)
                    ok,size,why,arch,ctx,source=result
                    rows[ident]={"id":ident,"bytes":size,"eligible":ok,"reason":why,"format":"gguf","architecture":arch,"context_length":ctx,"context_source":source}
            self.gguf_cache=next_cache
            self.cached_rows=[rows[k] for k in sorted(rows,key=str.casefold)]
            self.catalog_stamp=time.monotonic()
            return list(self.cached_rows)

    def config(self,data):
        with self.lock:
            result=self.validate(data,self.settings)
            if self.pref.is_symlink() or not inside(self.pref,self.dir): raise ValueError("Unsafe vLLM settings storage")
            safe_save(self.pref,result)
            self.settings=result
            return self.configuration()

    def configuration(self):
        with self.lock:
            return {"engine":"vllm","settings":dict(self.settings),"fields":FIELDS,"presets":PRESETS,"model_dir":str(self.model_dir)}

    def _get_key(self):
        if self.key_file.is_symlink() or not inside(self.key_file,self.dir): raise ValueError("Unsafe API key storage")
        key=secrets.token_urlsafe(32)
        try:
            fd=os.open(self.key_file,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,"w") as f: f.write(key)
        except FileExistsError:
            if not self.key_file.is_file() or self.key_file.is_symlink() or self.key_file.stat().st_mode & 0o077:
                raise ValueError("API key file is not a private regular file")
            key=self.key_file.read_text().strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}",key): raise ValueError("Invalid API key file")
        return key

    def reveal_key(self):
        with self.lock:
            if self.active_settings is not None:
                if not self.active_settings["api_key_enabled"]: return ""
                return self.active_key or self._get_key()
            return self._get_key() if self.settings["api_key_enabled"] else ""

    def command(self,s):
        model=s["model"]
        if not model: raise ValueError("Choose a local model or enter a Hugging Face repository")
        if s["source"]=="local":
            p=self.model_path(model)
            ok,_,why=self.probe_model(p)
            if not ok: raise ValueError(why)
            model=str(p.resolve())
        gguf=s["source"] in ("gguf","hf_gguf")
        tokenizer=None
        if gguf:
            arch=None
            if s["source"]=="gguf":
                p=self.model_path(model)
                ok,_,why,arch,_,_=self.probe_gguf(p)
                if not ok: raise ValueError(why)
                model=str(p.resolve())
            if not s["tokenizer"]: raise ValueError("GGUF requires matching tokenizer/config source")
            tokenizer=self.tokenizer_path(s["tokenizer"],arch) if s["tokenizer_source"]=="local" else s["tokenizer"]
        args=[str(self.bin),"serve",model,"--host",LOOP,"--port",str(s["port"]),
        "--served-model-name",s["served_model_name"],"--max-model-len",str(s["max_model_len"]),
        "--max-num-seqs",str(s["max_num_seqs"]),"--max-num-batched-tokens",str(s["max_num_batched_tokens"]),
        "--gpu-memory-utilization",str(s["gpu_memory_utilization"]),"--dtype",s["dtype"],
        "--no-trust-remote-code","--allowed-origins","[]","--no-allow-credentials","--disable-fastapi-docs",
        "--enable-prefix-caching" if s["prefix_caching"] else "--disable-prefix-caching"]
        if gguf: args+=["--tokenizer",tokenizer] # Metal detects GGUF itself; no CUDA vllm-gguf-plugin.
        else: args+=["--load-format","safetensors"]
        if s["tool_call_parser"]!="none":
            args+=["--enable-auto-tool-choice","--tool-call-parser",s["tool_call_parser"]]
        if s["reasoning_parser"]!="none": args+=["--reasoning-parser",s["reasoning_parser"]]
        return args

    def load(self,d=None,*,internal_port=None,persist=True):
        with self.lock:
            s=self.validate(d or {},self.settings)
            listen_port=internal_port or s["port"]
            if self.proc is not None and self.proc.poll() is None:
                raise ValueError("vLLM is already running; stop it before applying changed settings")
            args=self.command({**s,"port":listen_port})
            if not self.bin.is_file() or not os.access(self.bin,os.X_OK) or not inside(self.bin,self.root):
                raise ValueError("vLLM-Metal is not installed; run ./install.sh vllm")
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                try: sock.bind((LOOP,listen_port))
                except OSError: raise ValueError("API port is already in use; no external process was stopped")
            if self.log.is_symlink() or not inside(self.log,self.root/"logs"): raise ValueError("Unsafe log path")
            key=self._get_key() if s["api_key_enabled"] else None
            env={k:v for k,v in os.environ.items() if not k.startswith("VLLM_") and k not in ("HF_HUB_OFFLINE","TRANSFORMERS_OFFLINE","PYTHONPATH","PYTHONHOME","VIRTUAL_ENV","HF_TOKEN")}
            # Reassert canonical roots after clearing inherited VLLM_* overrides.
            # Also scope direct imports/tests without relying on the caller's shell.
            locations={"HOME":"home","XDG_CACHE_HOME":"cache","XDG_CONFIG_HOME":"config",
                       "XDG_DATA_HOME":"data","XDG_STATE_HOME":"state","TMPDIR":"tmp",
                       "VLLM_CACHE_ROOT":"cache/vllm","VLLM_CONFIG_ROOT":"config/vllm",
                       "VLLM_METAL_MODELSCOPE_CACHE":"cache/modelscope","HF_HOME":"models/huggingface",
                       "HF_HUB_CACHE":"models/huggingface/hub","HUGGINGFACE_HUB_CACHE":"models/huggingface/hub",
                       "TRANSFORMERS_CACHE":"models/huggingface/hub","TORCH_HOME":"cache/torch",
                       "PYTHONPYCACHEPREFIX":"cache/pyc","PYTHONUSERBASE":"tools/python-user"}
            for name,rel in locations.items():
                dest=self.root/rel
                if not inside(dest,self.root): raise ValueError("Unsafe engine storage path: "+rel)
                dest.mkdir(mode=0o700,parents=True,exist_ok=True)
                env[name]=str(dest)
            token=self.root/"models/huggingface/token"
            if not inside(token,self.root): raise ValueError("Unsafe Hugging Face token path")
            env.update(VLLM_NO_USAGE_STATS="1",VLLM_DO_NOT_TRACK="1",VLLM_HOST_IP=LOOP,
                       HF_HUB_OFFLINE="1" if s["hf_offline"] else "0",
                       TRANSFORMERS_OFFLINE="1" if s["hf_offline"] else "0",
                       HF_HUB_DISABLE_TELEMETRY="1",HF_TOKEN_PATH=str(token),
                       PYTHONNOUSERSITE="1",PATH=os.pathsep.join((str(self.bin.resolve().parent),str(self.root/"bin"),"/usr/bin","/bin","/usr/sbin","/sbin")))
            if s["source"] in ("gguf","hf_gguf"): env["VLLM_METAL_MULTIMODAL_MODE"]="text-only"
            if key: env["VLLM_API_KEY"]=key
            if persist:self.config(s)
            with self.log.open("wb") as out:
                self.proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,env=env,start_new_session=True)
            self.active_settings=s
            self.backend_port=listen_port
            self.active_key=key
            self.started=time.monotonic()
            self.last_ready=False
            self.metrics_previous=None
            self.last_metric={}
            self.metrics_time=-1e9

    def unload(self):
        with self.lock:
            p=self.proc
            if p is not None and p.poll() is None:
                # This is the process group created by our own Popen, not a
                # searched global PID/listener. Workers receive shutdown too.
                try: os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError: pass
                try: p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    try: os.killpg(p.pid,signal.SIGKILL)
                    except ProcessLookupError: pass
                    p.wait(timeout=4)
            self.proc=None;self.active_settings=None;self.backend_port=None;self.started=None
            self.active_key=None;self.last_ready=False;self.last_metric={};self.metrics_previous=None

    def logs(self):
        if not self.log.is_file() or self.log.is_symlink() or not inside(self.log,self.root):
            return ""
        with self.log.open("rb") as f:
            f.seek(max(0,self.log.stat().st_size-24000)); txt=f.read(24000).decode(errors="replace")
        keys=[self.active_key]
        if self.key_file.is_file() and not self.key_file.is_symlink():
            try: keys.append(self.key_file.read_text().strip())
            except OSError: pass
        for key in keys:
            if key: txt=txt.replace(key,"[API key redacted]")
        return txt

    def _health(self):
        conn=http.client.HTTPConnection(LOOP,getattr(self,"backend_port",None) or self.active_settings["port"],timeout=.6)
        try:
            conn.request("GET","/health"); r=conn.getresponse(); return r.status==200
        except (OSError,http.client.HTTPException): return False
        finally: conn.close()

    def metrics(self):
        now=time.monotonic()
        if now-self.metrics_time<2: return dict(self.last_metric)
        self.metrics_time=now
        conn=http.client.HTTPConnection(LOOP,getattr(self,"backend_port",None) or self.active_settings["port"],timeout=.6)
        try:
            conn.request("GET","/metrics")
            r=conn.getresponse()
            if r.status!=200: return {}
            txt=r.read(512*1024).decode(errors="replace")
        except (OSError,http.client.HTTPException): return {}
        finally: conn.close()
        lookup={"num_requests_running":"running_requests","num_requests_waiting":"waiting_requests","kv_cache_usage_perc":"kv_cache_fraction","generation_tokens_total":"generated_tokens","prompt_tokens_total":"prompt_tokens"}
        vals={}
        for line in txt.splitlines():
            m=re.match(r"^vllm:([a-z_]+)(?:\{[^}]*\})? ([+-]?[0-9.eE+-]+)(?: |$)",line)
            if not m or m[1] not in lookup: continue
            try: x=float(m[2])
            except ValueError: continue
            if math.isfinite(x): vals[lookup[m[1]]]=vals.get(lookup[m[1]],0)+x
        total=vals.get("generated_tokens")
        if total is not None and self.metrics_previous:
            previous_time,previous_total=self.metrics_previous
            if now>previous_time and total>=previous_total: vals["tokens_per_second"]=(total-previous_total)/(now-previous_time)
        if total is not None: self.metrics_previous=(now,total)
        self.last_metric=vals
        return dict(vals)

    def state(self):
        with self.lock:
            active=dict(self.active_settings) if self.active_settings else None
            effective=active or self.settings
            installed=self.bin.is_file() and os.access(self.bin,os.X_OK) and inside(self.bin,self.root)
            st={"status":"offline","detail":"","installed":installed,"model":effective["model"] or None,"settings":dict(self.settings),"active_settings":active,"needs_restart":bool(active and active!=self.settings),"endpoint":f"http://{LOOP}:{effective['port']}/v1","pid":None,"auth_enabled":effective["api_key_enabled"],"key_hint":"Generated • reveal explicitly" if effective["api_key_enabled"] else "Disabled","metrics":{}}
            if self.proc is None: return st
            rc=self.proc.poll()
            if rc is not None:
                st.update(status="failed",detail=f"vLLM exited ({rc}). See engine log.")
                return st
            st.update(pid=self.proc.pid,uptime_seconds=int(time.monotonic()-self.started))
            with contextlib.suppress(OSError,subprocess.SubprocessError,ValueError):
                st["rss_bytes"]=int(subprocess.check_output(["/bin/ps","-o","rss=","-p",str(self.proc.pid)],text=True,timeout=.8).strip())*1024
            ready=self._health() and self.proc.poll() is None
            st.update(status="ready" if ready else ("unhealthy" if self.last_ready else "loading"),detail="" if ready else "Waiting for engine health; first model download/load may take time.")
            if ready:
                self.last_ready=True
                st["metrics"]=self.metrics()
            return st

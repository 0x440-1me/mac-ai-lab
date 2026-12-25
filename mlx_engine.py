"""Native MLX-LM HTTP server controls (verified flags: mlx-lm v0.32.2).

The upstream server is intended for trusted local clients, not hostile callers.
It has no native API-key flag and may accept per-request model/adapter paths.
Never integrate an untrusted remote caller directly, or publish this listener.
"""
from pathlib import Path
import contextlib, http.client, json, math, os, signal, socket, subprocess, threading, time
from vllm_engine import field, inside, safe_save, valid_hf
from gguf_catalog import local_hf_context

LOOP="127.0.0.1"
PORT=8081
FIELDS=[
    field("Model","source","Model source","select","local","MLX/HF Safetensors model directory or explicit Hugging Face repository; GGUF uses llama.cpp or selected vLLM-Metal modes.",options=["local","hf"]),
    field("Model","model","Model folder / HF repository","text","","Choose a local model with config, weights and tokenizer or type an explicit HF ID."),
    field("Model","hf_offline","Use HF cache only","boolean",True,"Keep offline for existing models; intentionally disable for a first HF download."),
    field("Generation defaults","max_tokens","Default reply tokens","integer",1024,"Default output limit when the client does not specify max_tokens; not a context-window setting.",min=1,max=65536,step=1),
    field("Generation defaults","temperature","Temperature","number",0.65,"Default sampling temperature; clients may override it.",min=0,max=2,step=.05),
    field("Generation defaults","top_p","Top P","number",0.95,"Default nucleus sampling threshold.",min=0,max=1,step=.05),
    field("Generation defaults","top_k","Top K","integer",0,"0 disables top-k sampling.",min=0,max=1024,step=1),
    field("Generation defaults","min_p","Min P","number",0.0,"0 disables min-p sampling.",min=0,max=1,step=.05),
    field("Generation defaults","thinking","Thinking template","select","model-default","Applies enable_thinking only when the model tokenizer's template supports it.",options=["model-default","on","off"]),
    field("Memory & batching","decode_concurrency","Decode concurrency","integer",4,"Maximum parallel decode requests when the model and KV cache support batching.",min=1,max=64,step=1),
    field("Memory & batching","prompt_concurrency","Prompt concurrency","integer",2,"Prefill requests processed in parallel when batchable.",min=1,max=16,step=1),
    field("Memory & batching","prefill_step_size","Prefill step tokens","integer",2048,"Lower reduces peak memory while reading prompts, but may reduce prefill speed.",min=128,max=8192,step=128),
    field("Memory & batching","prompt_cache_size","Prompt cache entries","integer",6,"Maximum distinct KV caches to retain; not a total system memory bound.",min=1,max=64,step=1),
    field("Memory & batching","prompt_cache_gib","Requested prompt-cache GiB","integer",6,"Passes the official byte-cap option; upstream cache limits are not a hard total-RAM cap and transient allocations can exceed them.",min=1,max=32,step=1),
    field("Memory & batching","kv_bits","KV cache precision","select","none","4/8-bit quantized KV saves memory but disables batching and may change quality. Use a smaller prefill step.",options=["none","4","8"]),
    field("Memory & batching","kv_group_size","KV group size","integer",64,"32, 64 or 128. Applies only when KV quantization is enabled.",min=32,max=128,step=32,visible_if={"kv_bits":["4","8"]}),
    field("Memory & batching","quantized_kv_start","KV quantization start","integer",5000,"Token position where quantization begins; applies only with KV bits set.",min=0,max=65536,step=1,visible_if={"kv_bits":["4","8"]}),
    field("Endpoint","port","API port","integer",PORT,"Mac loopback; when LAN is enabled, both use this same port. Changes require restart.",min=1024,max=65535,step=1),
    field("Endpoint","lan_enabled","Expose to LAN","boolean",False,"Trusted private network only. save to enable on the active API port, or start the model. Save off to close access immediately."),
    field("Endpoint","lan_api_key_enabled","Require LAN API key","boolean",True,"Recommended. Turn off only on a trusted isolated LAN: devices on the active physical LAN subnet and existing explicitly approved peers may use the inference API without a key. Applies to new requests after Save."),
    field("Endpoint","model_catalog_enabled","On-demand model catalog","boolean",False,"Start a managed local API gateway. Its installed model catalog remains available while weights are unloaded; requires restart."),
    field("Endpoint","idle_ttl_minutes","Idle model TTL (minutes)","integer",15,"0 keeps weights loaded; 1–1440 minutes since inference completes. No idle unload while requests are active.",min=0,max=1440,step=1,visible_if={"model_catalog_enabled":True}),
]
DEFAULTS={f["key"]:f["default"] for f in FIELDS}
PRESETS=[
    {"name":"Memory cautious","settings":{"decode_concurrency":1,"prompt_concurrency":1,"prefill_step_size":512,"prompt_cache_size":2,"prompt_cache_gib":3,"kv_bits":"none","max_tokens":512}},
    {"name":"Balanced 64 GiB","settings":{"decode_concurrency":4,"prompt_concurrency":2,"prefill_step_size":2048,"prompt_cache_size":6,"prompt_cache_gib":6,"kv_bits":"none","max_tokens":1024}},
    {"name":"Quantized long prompts","settings":{"decode_concurrency":1,"prompt_concurrency":1,"prefill_step_size":512,"prompt_cache_size":2,"prompt_cache_gib":6,"kv_bits":"4","kv_group_size":64,"quantized_kv_start":5000,"max_tokens":2048}},
    {"name":"Local concurrent clients","settings":{"decode_concurrency":8,"prompt_concurrency":2,"prefill_step_size":1024,"prompt_cache_size":8,"prompt_cache_gib":8,"kv_bits":"none"}},
]

class MLXEngine:
    def __init__(self,root,port=PORT):
        self.root=Path(root).resolve()
        self.model_dir=self.root/"models"; self.bin=self.root/"bin"/"mlx_lm.server"
        self.dir=self.root/"studio"; self.log=self.root/"logs"/"mlx.log"
        self.pref=self.dir/"mlx-settings.json"
        for p in (self.dir,self.model_dir,self.log.parent):
            if not inside(p,self.root): raise ValueError("Unsafe MLX storage path")
            p.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.settings={**DEFAULTS,"port":port}
        if self.pref.is_file() and not self.pref.is_symlink():
            with contextlib.suppress(ValueError,TypeError,OSError):
                self.settings=self.validate(json.loads(self.pref.read_text(encoding="utf-8")),self.settings)
        self.lock=threading.RLock(); self.catalog_lock=threading.Lock()
        self.cached_rows=[]; self.catalog_stamp=-1e9
        self.proc=None;self.active_settings=None;self.backend_port=None;self.started=None;self.last_ready=False

    def model_path(self,name):
        if not isinstance(name,str) or not name or Path(name).is_absolute() or "\\" in name or any(ord(c)<32 or ord(c)==127 for c in name):
            raise ValueError("Choose a model folder relative to the model library")
        if any(x in ("",".","..") or x.startswith("-") for x in name.split("/")): raise ValueError("Invalid relative model path")
        p=self.model_dir/name
        if not inside(p,self.model_dir): raise ValueError("Model folder escapes the model library")
        return p

    def validate(self,data,base=None):
        if not isinstance(data,dict): raise ValueError("Expected MLX settings object")
        if "settings" in data and isinstance(data["settings"],dict): data=data["settings"]
        data={k:v for k,v in data.items() if k not in ("engine","action")}
        unknown=set(data)-set(DEFAULTS)
        if unknown: raise ValueError("Unknown MLX setting: "+", ".join(sorted(unknown)))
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
        if result["port"] in (8080,8082,8787,9120): raise ValueError("Port reserved by another AI Lab service")
        if result["kv_group_size"] not in (32,64,128): raise ValueError("KV group size must be 32, 64 or 128")
        if result["kv_bits"]!="none" and (result["decode_concurrency"]!=1 or result["prompt_concurrency"]!=1):
            raise ValueError("Quantized KV disables batching: set both concurrency values to 1")
        model=result["model"]
        if model:
            if result["source"]=="hf" and not valid_hf(model): raise ValueError("Hugging Face model must be namespace/repo")
            if result["source"]=="local": self.model_path(model)
        return result

    def probe_model(self,p):
        if not p.is_dir() or not inside(p,self.model_dir): return False,0,"Missing or external model directory"
        try:
            cfg=p/"config.json"
            if not cfg.is_file() or not inside(cfg,self.model_dir) or cfg.stat().st_size>2*1024*1024: return False,0,"Missing bounded config.json"
            v=json.loads(cfg.read_text(encoding="utf-8"))
            if not isinstance(v,dict) or not isinstance(v.get("model_type"),str) and not isinstance(v.get("architectures"),list):
                return False,0,"Missing model architecture metadata"
            weights=list(p.glob("*.safetensors"))
            if not weights: return False,0,"No Safetensors weights; GGUF is not an MLX-LM server model"
            if not any((p/n).is_file() for n in ("tokenizer.json","tokenizer.model","vocab.json","spiece.model","tokenizer.tiktoken")):
                return False,0,"No local tokenizer vocabulary/model file"
            for directory,dirs,files in os.walk(p,followlinks=False):
                for n in dirs+files:
                    q=Path(directory)/n
                    if not inside(q,self.model_dir) or q.is_symlink() and q.is_dir(): return False,0,"Model contents escape the library"
            size=sum(w.stat().st_size for w in weights if w.is_file())
            if not size: return False,0,"No nonempty weights found"
            return True,size,"Config, tokenizer and Safetensors found; MLX model compatibility is checked at actual load"
        except (OSError,UnicodeError,ValueError): return False,0,"Cannot inspect model metadata"

    def models(self,refresh=False):
        with self.catalog_lock:
            if not refresh and time.monotonic()-self.catalog_stamp<4: return list(self.cached_rows)
            rows={}
            for directory,dirs,files in os.walk(self.model_dir,followlinks=False):
                p=Path(directory);dirs[:]=[d for d in dirs if not (p/d).is_symlink() and inside(p/d,self.model_dir)]
                if "config.json" not in files: continue
                ok,size,why=self.probe_model(p)
                ident=p.relative_to(self.model_dir).as_posix()
                if ident!=".":
                    ctx,source=local_hf_context(p,self.model_dir) if ok else (None,None)
                    rows[ident]={"id":ident,"bytes":size,"eligible":ok,"reason":why,"format":"safetensors","context_length":ctx,"context_source":source}
            self.cached_rows=[rows[k] for k in sorted(rows,key=str.casefold)];self.catalog_stamp=time.monotonic()
            return list(self.cached_rows)

    def configuration(self):
        with self.lock:
            return {"engine":"mlx","settings":dict(self.settings),"fields":FIELDS,"presets":PRESETS,"model_dir":str(self.model_dir)}

    def config(self,data):
        with self.lock:
            result=self.validate(data,self.settings)
            if self.pref.is_symlink() or not inside(self.pref,self.dir): raise ValueError("Unsafe MLX settings file")
            safe_save(self.pref,result);self.settings=result
            return self.configuration()

    def command(self,s):
        model=s["model"]
        if not model: raise ValueError("Choose an MLX model or specify a Hugging Face repository")
        if s["source"]=="local":
            p=self.model_path(model);ok,_,why=self.probe_model(p)
            if not ok: raise ValueError(why)
            model=str(p.resolve())
        args=[str(self.bin),"--model",model,"--host",LOOP,"--port",str(s["port"]),"--allowed-origins","",
            "--max-tokens",str(s["max_tokens"]),"--temp",str(s["temperature"]),
            "--top-p",str(s["top_p"]),"--top-k",str(s["top_k"]),"--min-p",str(s["min_p"]),
            "--decode-concurrency",str(s["decode_concurrency"]),"--prompt-concurrency",str(s["prompt_concurrency"]),
            "--prefill-step-size",str(s["prefill_step_size"]),"--prompt-cache-size",str(s["prompt_cache_size"]),
            "--prompt-cache-bytes",str(s["prompt_cache_gib"]*1024**3)]
        if s["kv_bits"]!="none":
            args+=["--kv-bits",s["kv_bits"],"--kv-group-size",str(s["kv_group_size"]),"--quantized-kv-start",str(s["quantized_kv_start"])]
        if s["thinking"]!="model-default":
            args+=["--chat-template-args",json.dumps({"enable_thinking":s["thinking"]=="on"},separators=(",",":"))]
        return args

    def environment(self,s):
        env={k:v for k,v in os.environ.items() if not k.startswith(("MLX_","VLLM_","HF_")) and k not in ("TRANSFORMERS_OFFLINE","PYTHONPATH","PYTHONHOME","VIRTUAL_ENV","HUGGING_FACE_HUB_TOKEN","PYTHONSTARTUP")}
        roots={"HOME":"home","XDG_CACHE_HOME":"cache","XDG_CONFIG_HOME":"config",
            "XDG_DATA_HOME":"data","XDG_STATE_HOME":"state","TMPDIR":"tmp",
            "HF_HOME":"models/huggingface","HF_HUB_CACHE":"models/huggingface/hub",
            "HUGGINGFACE_HUB_CACHE":"models/huggingface/hub","TRANSFORMERS_CACHE":"models/huggingface/hub",
            "TORCH_HOME":"cache/torch","PYTHONPYCACHEPREFIX":"cache/pyc","PYTHONUSERBASE":"tools/python-user",
            "MLX_CACHE_DIR":"cache/mlx"}
        for name,rel in roots.items():
            p=self.root/rel
            if not inside(p,self.root): raise ValueError("Unsafe engine storage path: "+rel)
            p.mkdir(mode=0o700,parents=True,exist_ok=True);env[name]=str(p)
        token=self.root/"models/huggingface/token"
        if not inside(token,self.root): raise ValueError("Unsafe Hugging Face token path")
        env.update(HF_HUB_OFFLINE="1" if s["hf_offline"] else "0",TRANSFORMERS_OFFLINE="1" if s["hf_offline"] else "0",
                   HF_HUB_DISABLE_TELEMETRY="1",HF_TOKEN_PATH=str(token),PYTHONNOUSERSITE="1",
                   PATH=os.pathsep.join((str(self.bin.resolve().parent),str(self.root/"bin"),"/usr/bin","/bin","/usr/sbin","/sbin")))
        return env

    def load(self,d=None,*,internal_port=None,persist=True):
        with self.lock:
            s=self.validate(d or {},self.settings)
            listen_port=internal_port or s["port"]
            if self.proc is not None and self.proc.poll() is None: raise ValueError("MLX is already running; stop it before applying settings")
            args=self.command({**s,"port":listen_port})
            if not self.bin.is_file() or not os.access(self.bin,os.X_OK) or not inside(self.bin,self.root):
                raise ValueError("MLX-LM is not installed; run ./install.sh mlx")
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                try:sock.bind((LOOP,listen_port))
                except OSError:raise ValueError("API port is already in use; no external process was stopped")
            if self.log.is_symlink() or not inside(self.log,self.root/"logs"):raise ValueError("Unsafe MLX log path")
            env=self.environment(s)
            if persist:self.config(s)
            with self.log.open("wb") as out:
                self.proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,env=env,start_new_session=True)
            self.active_settings=s;self.backend_port=listen_port;self.started=time.monotonic();self.last_ready=False

    def unload(self):
        with self.lock:
            p=self.proc
            if p is not None and p.poll() is None:
                try:os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    try:os.killpg(p.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    p.wait(timeout=4)
            self.proc=None;self.active_settings=None;self.backend_port=None;self.started=None;self.last_ready=False

    def reveal_key(self):
        # Upstream mlx_lm.server has no native authentication option.
        return ""

    def logs(self):
        if not self.log.is_file() or self.log.is_symlink() or not inside(self.log,self.root):return ""
        with self.log.open("rb") as f:
            f.seek(max(0,self.log.stat().st_size-24000));return f.read(24000).decode(errors="replace")

    def _health(self):
        conn=http.client.HTTPConnection(LOOP,getattr(self,"backend_port",None) or self.active_settings["port"],timeout=.6)
        try:
            conn.request("GET","/health");r=conn.getresponse();return r.status==200
        except (OSError,http.client.HTTPException):return False
        finally:conn.close()

    def state(self):
        with self.lock:
            active=dict(self.active_settings) if self.active_settings else None
            effective=active or self.settings
            installed=self.bin.is_file() and os.access(self.bin,os.X_OK) and inside(self.bin,self.root)
            out={"status":"offline","detail":"","installed":installed,"model":effective["model"] or None,
                "settings":dict(self.settings),"active_settings":active,"needs_restart":bool(active and active!=self.settings),
                "endpoint":f"http://{LOOP}:{effective['port']}/v1","pid":None,"auth_enabled":False,
                "auth_supported":False,"key_hint":"No native API authentication • trusted loopback only","model_alias":"default_model","metrics":{}}
            if self.proc is None:return out
            rc=self.proc.poll()
            if rc is not None:
                out.update(status="failed",detail=f"MLX-LM exited ({rc}). See engine log.");return out
            out.update(pid=self.proc.pid,uptime_seconds=int(time.monotonic()-self.started))
            out["metrics"]["uptime_seconds"]=out["uptime_seconds"]
            with contextlib.suppress(OSError,subprocess.SubprocessError,ValueError):
                out["rss_bytes"]=int(subprocess.check_output(["/bin/ps","-o","rss=","-p",str(self.proc.pid)],text=True,timeout=.8).strip())*1024
                out["metrics"]["rss_bytes"]=out["rss_bytes"]
            ready=self._health() and self.proc.poll() is None
            out.update(status="ready" if ready else ("unhealthy" if self.last_ready else "loading"),
                detail="HTTP health check passed; generation untested" if ready else "Waiting for MLX HTTP health; first model download/load may take time.")
            if ready:self.last_ready=True
            return out

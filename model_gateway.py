"""Opt-in, same-port model catalog gateway and idle lifetime management."""
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import socket
import threading
import time
from pathlib import Path

import lan_bridge as lan
from llama_engine import atomic_private

ALIAS=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z")
TTL_MAX=24*60*60
LOAD_TIMEOUT=600

class Busy(RuntimeError):pass
class Unavailable(RuntimeError):pass

class Aliases:
    """Only local Studio can change these; paths never leave the gateway."""
    def __init__(self,root,name,engine):
        self.name=name;self.engine=engine;self.lock=threading.RLock()
        self.file=Path(root)/"studio"/(name+"-model-aliases.json")
        self.saved={}
        if os.path.lexists(self.file):
            try:
                if self.file.is_symlink() or not self.file.is_file() or self.file.stat().st_mode&0o077:raise ValueError("Unsafe model alias file")
                value=json.loads(self.file.read_text())
                if not isinstance(value,dict) or any(not isinstance(k,str) or not isinstance(v,str) or not ALIAS.fullmatch(v) for k,v in value.items()) or len({v.lower() for v in value.values()})!=len(value):raise ValueError("Invalid model alias file")
                self.saved=value
            except (OSError,ValueError) as exc:raise ValueError("Unable to read model aliases") from exc
        self.migrated=False
    def _migrate(self,rows):
        if self.migrated:return
        cfg=self.engine.configuration()["settings"]
        model=cfg.get("model")
        alias=cfg.get("alias") or cfg.get("served_model_name") or "default_model"
        if model in rows and ALIAS.fullmatch(alias) and model not in self.saved and alias.lower() not in {a.lower() for a in self.saved.values()}:
            self.saved[model]=alias
            atomic_private(self.file,self.saved)
        self.migrated=True
    def mapping(self,refresh=False):
        with self.lock:
            rows={r["id"]:r for r in self.engine.models(refresh) if r.get("eligible")}
            self._migrate(rows)
            aliases=dict(self.saved)
            used={a.lower() for a in aliases.values()}
            for key in sorted(rows):
                if key in aliases:continue
                stem=re.sub(r"[^A-Za-z0-9._-]+","-",Path(key).stem).strip("._-")[:72] or "model"
                digest=hashlib.sha256((self.name+"\0"+key).encode()).hexdigest()
                # Every generated alias gets a digest, so adding a new model cannot rename an old alias.
                candidate=stem+"-"+digest[:12]
                if candidate.lower() in used:candidate="model-"+digest
                if candidate.lower() in used:raise ValueError("Model alias collision; choose a unique alias in Studio")
                aliases[key]=candidate;used.add(candidate.lower())
            return rows,aliases
    def set(self,model,alias):
        if not isinstance(model,str) or not isinstance(alias,str) or not ALIAS.fullmatch(alias):raise ValueError("Alias must be 1–96 letters, digits, dot, underscore or hyphen")
        with self.lock:
            rows,aliases=self.mapping(True)
            if model not in rows:raise ValueError("Choose an existing compatible local model")
            if any(k!=model and a.lower()==alias.lower() for k,a in aliases.items()):raise ValueError("Alias is already in use")
            updated={**self.saved,model:alias}
            atomic_private(self.file,updated);self.saved=updated
    def for_model(self,model,default=None):
        _,aliases=self.mapping()
        return aliases.get(model,default)
    def studio_rows(self,refresh=False):
        _,aliases=self.mapping(refresh)
        return [{**r,"api_alias":aliases.get(r["id"])} for r in self.engine.models(False)]

def free_backend_port():
    with socket.socket() as sock:
        sock.bind((lan.LOOP,0))
        return sock.getsockname()[1]

class GatewayServer(lan.Server):
    def __init__(self,cfg,keyfile,manager,local=False):
        self.gateway=manager;self.local=local
        self.peers=None if cfg["peers"] is None else frozenset(cfg["peers"])
        self.network=cfg["network"];self.host=cfg["bind"]+":"+str(cfg["port"])
        self.keyfile=keyfile;self.stopping=threading.Event();self.connections_lock=threading.Lock();self.clients=set();self.upstreams=set()
        self.slots=threading.BoundedSemaphore(16)
        lan.http.server.ThreadingHTTPServer.__init__(self,(cfg["bind"],cfg["port"]),lan.Handler);self.timeout=.25
    def alive(self):return not self.stopping.is_set() and not self.gateway.stopping.is_set()
    def lan_key_required(self):
        return bool(self.gateway.settings.get("lan_api_key_enabled",True))
    def allowed_peer(self,addr,required=None):
        return addr==lan.LOOP if self.local else super().allowed_peer(addr,self.lan_key_required() if required is None else required)
    def allowed_host(self,values):
        return values==[self.host] or self.local and values==["localhost:"+str(self.server_port)]
    def expected_key(self,required=None):
        if self.local:return self.gateway.local_key()
        if required is None:required=self.lan_key_required()
        return lan.read_key(self.keyfile) if required else None

class Gateway:
    def __init__(self,root,name,engine,aliases,settings,profiles=None):
        self.root=Path(root);self.name=name;self.engine=engine;self.aliases=aliases
        if profiles is None:
            from model_profiles import Profiles
            profiles=Profiles(root,name,engine)
        self.profiles=profiles
        self.settings=dict(settings);self.lock=threading.RLock();self.stopping=threading.Event()
        self.local=None;self.remote=None;self.threads=[]
        self.inflight=0;self.model=None;self.active_alias=None;self.ready=False;self.last_done=None;self.uncertain=False;self.ttl_seconds=self.settings["idle_ttl_minutes"]*60
        self.detail="";self.monitor=None
    def local_key(self):
        if not self.settings.get("api_key_enabled"):return None
        if self.name=="llama":return self.engine.get_key()
        if self.name=="vllm":return self.engine._get_key()
        return None
    def _server(self,cfg,local):
        s=GatewayServer(cfg,self.root/"lan-api"/"api-key.txt",self,local)
        def work():
            try:
                while s.alive():s.handle_request()
            finally:s.abort_connections();s.server_close()
        t=threading.Thread(target=work,name="ribbon-model-gateway",daemon=True)
        self.threads.append(t);t.start()
        return s
    def start(self,lan_enabled=False):
        port=self.settings["port"]
        local={"bind":lan.LOOP,"network":None,"peers":None,"port":port}
        self.local=self._server(local,True)
        self.monitor=threading.Thread(target=self._monitor,name="ribbon-idle-ttl",daemon=True);self.monitor.start()
        if lan_enabled:self.set_lan(True)
    def set_lan(self,enabled):
        if enabled:
            if self.remote and self.remote.alive():return
            cfg=lan.read_config(self.root,self.settings["port"])
            self.remote=self._server(cfg,False)
        elif self.remote:
            s=self.remote;self.remote=None;s.abort_connections()
            # Closing the listener immediately releases the port; work loop closes again harmlessly.
            s.server_close()
        self.settings["lan_enabled"]=bool(enabled)
    def set_lan_auth(self,required):
        self.settings={**self.settings,"lan_api_key_enabled":bool(required)}
    def set_ttl(self,minutes):
        with self.lock:
            self.settings["idle_ttl_minutes"]=minutes;self.ttl_seconds=minutes*60
    def _monitor(self):
        while not self.stopping.wait(.5):
            try:self.expire()
            except (OSError,RuntimeError,ValueError):self.detail="Idle unload failed; check local Studio logs."
    def _reconcile_dead(self):
        p=self.engine.proc
        if self.inflight==0 and self.model is not None and (p is None or p.poll() is not None):
            self.engine.unload();self.model=None;self.active_alias=None;self.ready=False;self.last_done=None;self.uncertain=False
            self.detail="Previous model process exited; the gateway remains available."
    def expire(self,now=None):
        with self.lock:
            self._reconcile_dead()
            if self.stopping.is_set() or not self.model or self.inflight or self.uncertain or not self.ttl_seconds or self.last_done is None:return False
            if (time.monotonic() if now is None else now)-self.last_done<self.ttl_seconds:return False
            self.engine.unload();self.model=None;self.active_alias=None;self.ready=False;self.last_done=None
            return True
    def row_available(self,key,row):
        # vLLM GGUF requires separately validated matching tokenizer configuration.
        # Other installed GGUFs are listed in the local Studio but not remotely loadable.
        if self.name=="vllm" and row.get("format")=="gguf":
            try:
                profile=self.profiles.get(key,row)
                if profile.get("tokenizer_source")!="local" or not profile.get("tokenizer"):return False
                self.engine.tokenizer_path(profile["tokenizer"],row.get("architecture"));return True
            except (ValueError,OSError,TypeError):return False
        return True
    def advertised_context(self,key,row,loaded):
        """The OpenAI-compatible model list advertises the serving window,
        not the larger training declaration. A pending profile edit applies
        only on the next load, so a resident model retains its active value."""
        active=self.engine.active_settings
        cfg=dict(active) if key==loaded and active and active.get("model")==key else self.profiles.get(key,row)
        if self.name=="llama":
            n=cfg.get("ctx_size")
            if n==0:n=row.get("context_length") # explicit native model default
            slots=cfg.get("parallel",1)
            # llama.cpp's configured KV capacity is shared/split across slots.
            # The per-request conservative allocation must not be overstated.
            if type(n) is int and n>0 and type(slots) is int and slots>0:return n//slots
        elif self.name=="vllm":
            n=cfg.get("max_model_len")
            if type(n) is int and n>0:return n
        # MLX-LM has no universal hard context flag; reply max_tokens is not
        # a context window. Do not tell clients an unverified usable size.
        return None
    def catalog(self):
        rows,aliases=self.aliases.mapping()
        p=self.engine.proc;loaded=self.model if self.ready and p is not None and p.poll() is None else None
        result=[]
        for key,row in rows.items():
            if not self.row_available(key,row):continue
            context=self.advertised_context(key,row,loaded)
            item={"id":aliases[key],"object":"model","created":0,"owned_by":"ribbon-ai-lab",
                  "name":Path(key).name,"loaded":key==loaded,"context_length":context,
                  "declared_context_length":row.get("context_length"),"bytes":row.get("bytes")}
            if context is not None:item["n_ctx"]=context
            result.append(item)
        return result
    def resolve(self,alias):
        rows,aliases=self.aliases.mapping(True)
        if alias is None:
            chosen=self.model or self.settings.get("model")
            alias=aliases.get(chosen)
        if not isinstance(alias,str) or not ALIAS.fullmatch(alias):raise ValueError("Choose an installed model alias from /v1/models")
        matches=[(k,rows[k]) for k,a in aliases.items() if a==alias and k in rows and self.row_available(k,rows[k])]
        if len(matches)!=1:raise ValueError("Unknown or unavailable model alias; use /v1/models")
        return matches[0][0],matches[0][1],alias
    def launch_settings(self,key,row,alias):
        cfg=self.profiles.merge(self.settings,key,row)
        if self.name=="llama":cfg["alias"]=alias
        elif self.name=="vllm":cfg["served_model_name"]=alias
        if self.name!="llama":cfg["hf_offline"]=True
        return cfg
    def _wait_ready(self):
        deadline=time.monotonic()+LOAD_TIMEOUT
        while time.monotonic()<deadline:
            if self.stopping.is_set():raise Unavailable("Managed gateway stopped")
            p=self.engine.proc
            if p is None or p.poll() is not None:raise Unavailable("Model failed to start; see Studio logs")
            if self.engine.state().get("status")=="ready":return
            self.stopping.wait(.25)
        raise Unavailable("Model did not become ready in time; see Studio logs")
    def _ensure(self,alias):
        self._reconcile_dead()
        key,row,alias=self.resolve(alias)
        p=self.engine.proc
        if self.model==key and p is not None and p.poll() is None:
            self._wait_ready();self.ready=True
            return alias
        if self.inflight or self.uncertain:raise Busy("Model is busy; wait for active requests or stop it in Studio")
        if self.model is not None or p is not None:self.engine.unload()
        self.model=None;self.active_alias=None;self.ready=False;self.last_done=None
        try:
            config=self.launch_settings(key,row,alias)
            self.engine.load(config,internal_port=free_backend_port(),persist=False)
            self.model=key;self.active_alias=alias
            self._wait_ready();self.ready=True
            self.last_done=time.monotonic();self.detail=""
            return alias
        except Exception:
            self.engine.unload();self.model=None;self.active_alias=None;self.ready=False;self.last_done=None
            raise
    def _ttl(self,requested):
        if requested is not None:
            # Per-load/client override is seconds. No zero/negative remote overrides;
            # the owner can set 0 in Studio to disable automatic unload.
            if type(requested) is not int or not 1<=requested<=TTL_MAX:raise ValueError("ttl must be an integer from 1 to 86400 seconds")
        return self.settings["idle_ttl_minutes"]*60 if requested is None else requested
    def load(self,alias,ttl=None):
        """Explicit load, or inference preflight; no saved model settings changed."""
        with self.lock:
            if self.stopping.is_set():raise Unavailable("Managed gateway stopped")
            value=self._ttl(ttl);previous=self.model
            alias=self._ensure(alias)
            if ttl is not None or self.model!=previous:self.ttl_seconds=value
            self.last_done=time.monotonic()
            return alias
    def reserve(self,alias,ttl=None):
        with self.lock:
            if self.stopping.is_set():raise Unavailable("Managed gateway stopped")
            value=self._ttl(ttl);previous=self.model;alias=self._ensure(alias)
            if ttl is not None or self.model!=previous:self.ttl_seconds=value
            self.inflight+=1
            key=getattr(self.engine,"key",None) or getattr(self.engine,"active_key",None)
            # The MLX server accepts its native default alias, not the exposed catalog alias.
            native="default_model" if self.name=="mlx" else self.active_alias
            return self.engine.backend_port,key,native,alias
    def release(self,certain=True):
        with self.lock:
            self.inflight-=1;self.last_done=time.monotonic()
            if not certain:self.uncertain=True;self.detail="Request completion uncertain; idle unload paused. Stop or restart in Studio."
    def unload_model(self,alias):
        with self.lock:
            key,_,name=self.resolve(alias)
            if key!=self.model:return name
            if self.inflight or self.uncertain:raise Busy("Model is busy; wait for active requests or stop it in Studio")
            self.engine.unload();self.model=None;self.active_alias=None;self.ready=False;self.last_done=None
            return name
    def shutdown(self):
        self.stopping.set()
        for server in (self.local,self.remote):
            if server:server.abort_connections();server.server_close()
        with self.lock:
            self.engine.unload();self.model=None;self.active_alias=None;self.ready=False;self.last_done=None
        for t in self.threads:t.join(1)
        if self.monitor:self.monitor.join(1)
    def status(self):
        p=self.engine.proc;loaded=self.active_alias if self.ready and p is not None and p.poll() is None else None
        return {"armed":not self.stopping.is_set(),"loaded":loaded,"inflight":self.inflight,
                "idle_ttl_seconds":self.ttl_seconds,"idle_seconds":None if self.inflight or self.last_done is None else int(time.monotonic()-self.last_done),
                "uncertain":self.uncertain,"detail":self.detail}
    def lan_status(self,enabled):
        remote=self.remote if self.remote and self.remote.alive() else None
        return {"enabled":bool(enabled),"active":bool(remote),"auth_required":bool(self.settings.get("lan_api_key_enabled",True)),"endpoint":"http://"+remote.host+"/v1" if remote else None,
                "detail":"Gateway remains reachable while models are idle." if remote else ""}


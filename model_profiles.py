"""Private per-engine model defaults, keyed by stable local catalog ID."""
import json
import os
import threading
from pathlib import Path
from llama_engine import atomic_private

IDENTITY={"model","source","alias","served_model_name","hf_offline"}
COMMON={"port","lan_enabled","lan_api_key_enabled","api_key_enabled","model_catalog_enabled","idle_ttl_minutes"}
# Endpoint diagnostics are runtime-wide except model-specific inference values;
# other settings (including approved local projector/adapter/tokenizer) are profiles.
SHARED=IDENTITY|COMMON

class Profiles:
    def __init__(self,root,name,engine):
        self.root=Path(root);self.name=name;self.engine=engine;self.lock=threading.RLock()
        self.file=self.root/"studio"/(name+"-model-profiles.json")
        fields=engine.configuration()["fields"]
        self.keys=frozenset(f["key"] for f in fields if f["key"] not in SHARED and not f["group"].startswith("Endpoint"))
        self.defaults={f["key"]:f["default"] for f in fields if f["key"] in self.keys}
        self.saved={};self.migrated=False
        if os.path.lexists(self.file):
            if self.file.is_symlink() or not self.file.is_file() or self.file.stat().st_uid!=os.getuid() or self.file.stat().st_mode&0o077 or self.file.stat().st_size>8*1024*1024:
                raise ValueError("Unsafe model profile file")
            data=json.loads(self.file.read_text())
            if not isinstance(data,dict) or data.get("version")!=1 or not isinstance(data.get("profiles"),dict):raise ValueError("Invalid model profile file")
            for key,profile in data["profiles"].items():
                if not isinstance(key,str) or not isinstance(profile,dict) or set(profile)-self.keys:raise ValueError("Invalid model profile entry")
            self.saved=data["profiles"];self.migrated=True
    def rows(self,refresh=False):
        return {r["id"]:r for r in self.engine.models(refresh) if r.get("eligible")}
    def source(self,row):
        return "gguf" if self.name=="vllm" and row.get("format")=="gguf" else "local"
    def local(self,key,source=None):
        row=self.rows().get(key) if isinstance(key,str) else None
        return row if row and (self.name=="llama" or source in (None,self.source(row))) else None
    def _write(self,new):
        atomic_private(self.file,{"version":1,"profiles":new});self.saved=new;self.migrated=True
    def migrate(self,rows=None):
        # Existing user's selected local profile is preserved once. A blank or
        # remote selection is not arbitrarily assigned to an unrelated model.
        with self.lock:
            if self.migrated:return
            cfg=self.engine.configuration()["settings"]
            rows=rows if rows is not None else self.rows()
            key=cfg.get("model")
            row=rows.get(key)
            new={}
            if isinstance(key,str) and key and (self.name=="llama" or cfg.get("source") in ("local","gguf")):
                # A temporarily missing selected local model keeps its old profile
                # under that exact validated ID; never assign it to another row.
                new[key]={k:cfg[k] for k in self.keys}
            self._write(new)
    def initial(self,row):
        defaults=dict(self.defaults);ctx=row.get("context_length")
        if isinstance(ctx,int) and ctx>0:
            if self.name=="llama":defaults["ctx_size"]=max(512,min(defaults["ctx_size"],ctx))
            if self.name=="vllm":defaults["max_model_len"]=max(512,min(defaults["max_model_len"],ctx))
        if self.name=="vllm" and row.get("format")=="gguf":defaults["tokenizer_source"]="local"
        return defaults
    def get(self,key,row=None):
        with self.lock:
            if row is None:row=self.rows().get(key)
            if not row or row.get("id")!=key:raise ValueError("Choose an installed compatible model")
            self.migrate()
            profile={**self.initial(row),**self.saved.get(key,{})}
            return profile
    def profile(self,key,row=None):
        result=self.get(key,row)
        return {"model":key,"settings":result,"saved":key in self.saved,"keys":sorted(self.keys)}
    def merge(self,base,key,row,overrides=None):
        cfg={**base,**self.get(key,row),**(overrides or {}),"model":key}
        if self.name!="llama":cfg["source"]=self.source(row)
        return cfg
    def validate(self,key,row,profile,base=None):
        if not isinstance(profile,dict) or set(profile)-self.keys:
            raise ValueError("Only per-model runtime settings belong to a model profile")
        cfg=self.merge(base or self.engine.configuration()["settings"],key,row,profile)
        cfg=self.engine.validate(cfg,base or self.engine.configuration()["settings"])
        if self.name=="llama":
            self.engine.validate_selection(cfg)
        elif self.name=="vllm" and row.get("format")=="gguf":
            if cfg["tokenizer"] and cfg["tokenizer_source"]=="local":
                self.engine.tokenizer_path(cfg["tokenizer"],row.get("architecture"))
        return {k:cfg[k] for k in self.keys}
    def save(self,key,settings,row=None,base=None):
        with self.lock:
            row=row or self.rows(True).get(key)
            if not row:raise ValueError("Choose an installed compatible model")
            self.migrate();validated=self.validate(key,row,settings,base)
            if self.saved.get(key)!=validated:
                new={**self.saved,key:validated};self._write(new)
            return self.profile(key,row)
    def decorate(self,rows):
        eligible={r["id"]:r for r in rows if r.get("eligible")}
        self.migrate(eligible)
        return [{**r,"profile":self.profile(r["id"],r) if r.get("eligible") else None} for r in rows]


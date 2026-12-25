#!/usr/bin/env python3
"""Ribbon AI Lab: dependency-free local server setup and controls. No chat or history."""
import atexit
import json
import os
import secrets
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from gguf_catalog import card, integer
from llama_engine import LlamaEngine
from vllm_engine import VLLMEngine
from mlx_engine import MLXEngine
from lan_bridge import LanBridge
from model_gateway import Aliases, Gateway
from model_profiles import Profiles, IDENTITY
from model_tuning import for_model

WEB=Path(__file__).resolve().parent/"web"
LOOP="127.0.0.1"
PORT=8787
ENGINE_PORT=8080
MAX_REQUEST=128*1024

class Studio:
    def __init__(self,root,engine_port=ENGINE_PORT,vllm_port=8082,mlx_port=8081):
        self.root=Path(root).resolve()
        self.dir=self.root/"models"
        self.token=secrets.token_urlsafe(32)
        self.lan=LanBridge(self.root)
        self.lock=threading.RLock()
        self.engines={"llama":LlamaEngine(self.root,engine_port),"vllm":VLLMEngine(self.root,vllm_port),"mlx":MLXEngine(self.root,mlx_port)}
        self.aliases={name:Aliases(self.root,name,engine) for name,engine in self.engines.items()}
        self.profiles={name:Profiles(self.root,name,engine) for name,engine in self.engines.items()}
        self.gateways={}
    def engine(self,name):
        if not isinstance(name,str) or name not in self.engines:raise ValueError("Choose llama, vllm or mlx")
        return self.engines[name]
    def configuration(self,name):
        engine=self.engine(name);result=engine.configuration();profiles=self.profiles[name];settings=result["settings"]
        row=profiles.local(settings.get("model"),settings.get("source"))
        if row:result["settings"]=profiles.merge(settings,row["id"],row)
        result["profile_keys"]=sorted(profiles.keys)
        return result
    def merge_configuration(self,name,settings):
        engine=self.engine(name);profiles=self.profiles[name];base=self.configuration(name)["settings"]
        edited={**base,**settings};row=profiles.local(edited.get("model"),edited.get("source"))
        if row:
            overrides={k:v for k,v in settings.items() if k in profiles.keys}
            candidate=profiles.merge(edited,row["id"],row,overrides)
            candidate=engine.validate(candidate,base)
            validated=profiles.validate(row["id"],row,{k:candidate[k] for k in profiles.keys},candidate)
            return candidate,row,validated
        return engine.validate(edited,base),None,None
    def engine_state(self,name):
        engine=self.engine(name);result=engine.state();gateway=self.gateways.get(name);profiles=self.profiles[name]
        result["settings"]=self.configuration(name)["settings"]
        enabled=result["settings"].get("lan_enabled",False)
        active=result.get("active_settings")
        if active:
            row=profiles.local(active.get("model"),active.get("source"))
            if row:
                profile=profiles.get(row["id"],row)
                result["profile_pending"]=any(active.get(k)!=v for k,v in profile.items())
        if not gateway:return {**result,"lan":self.lan.status(name,enabled,result["settings"].get("lan_api_key_enabled",True)),"catalog":{"armed":False}}
        result["lan"]=gateway.lan_status(enabled);result["catalog"]=gateway.status()
        result["endpoint"]=f"http://{LOOP}:{gateway.settings['port']}/v1"
        result["auth_enabled"]=bool(gateway.settings.get("api_key_enabled"))
        result["needs_restart"]=any(gateway.settings.get(k)!=v for k,v in result["settings"].items() if k not in profiles.keys and k not in IDENTITY)
        if result["status"]=="offline":
            result.update(status="idle",detail="Gateway is ready; models load on demand.",active_settings=dict(gateway.settings),model=None)
        return result
    def assert_lan_available(self,name):
        if self.lan.server and self.lan.server.alive() and self.lan.owner!=name:
            raise OSError("Another runtime already owns LAN access. Disable it first.")
        if any(k!=name and g.remote and g.remote.alive() for k,g in self.gateways.items()):
            raise OSError("Another runtime already owns LAN access. Disable it first.")
    def stop(self,name):
        gateway=self.gateways.pop(name,None)
        if gateway:gateway.shutdown()
        self.lan.stop(name);self.engine(name).unload()
    def config_alias(self,name,settings):
        eng=self.engine(name);merged={**eng.configuration()["settings"],**settings};result=dict(settings)
        # Preserve the previous explicit alias before a model selection changes.
        registry=self.aliases[name];registry.mapping()
        key="alias" if name=="llama" else "served_model_name" if name=="vllm" else None
        if key:
            prior=eng.configuration()["settings"]
            selected=merged.get("model")
            value=registry.for_model(selected)
            # A first local selection inherits the configured compatibility alias
            # if the user has not already assigned that alias to another model.
            if value and selected not in registry.saved and (not prior.get("model") or key in settings and settings[key]!=prior.get(key)):
                try:registry.set(selected,merged[key]);value=merged[key]
                except ValueError:pass
            if value:result[key]=value
        return result
    def state(self):
        return {"csrf":self.token,"root":str(self.root),"model_dir":str(self.dir),"engines":{name:self.engine_state(name) for name in self.engines}}
    def unload(self):
        with self.lock:
            failures=[]
            try:self.lan.stop()
            except Exception as exc:failures.append("LAN: "+str(exc))
            for name,engine in self.engines.items():
                try:self.stop(name)
                except Exception as exc:failures.append(name+": "+str(exc))
            if failures:raise OSError("Some managed servers could not stop: "+", ".join(failures))

class Handler(BaseHTTPRequestHandler):
    server_version="RibbonLab/2"
    def log_message(self,*args):pass
    @property
    def app(self):return self.server.app
    def response(self,code,body=b"",mime="application/json"):
        if isinstance(body,dict):body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(body)));self.common();self.end_headers()
        if body:self.wfile.write(body)
    def common(self):
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
    def check(self,mutation=False):
        port=self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}",f"localhost:{port}"):raise PermissionError("Use the local Studio URL")
        origin=self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{port}",f"http://localhost:{port}"):raise PermissionError("Foreign origin")
        if self.headers.get("Sec-Fetch-Site")=="cross-site":raise PermissionError("Foreign origin")
        if mutation and not secrets.compare_digest(self.headers.get("X-Lab-Token",""),self.app.token):raise PermissionError("Refresh the Studio tab to reconnect")
    def dispatch(self,post=False):
        try:
            self.check(post)
            u=urlsplit(self.path);path=u.path
            if not post:
                if path=="/api/state":return self.response(200,self.app.state())
                if path in ("/api/status","/api/config","/api/logs","/api/models","/api/model-profile","/api/model-tune"):
                    query=parse_qs(u.query,max_num_fields=8)
                    name=query.get("engine",["llama"])[0];eng=self.app.engine(name);profiles=self.app.profiles[name]
                    if path=="/api/status":return self.response(200,{**self.app.engine_state(name),"csrf":self.app.token})
                    if path=="/api/config":return self.response(200,{**self.app.configuration(name),"csrf":self.app.token})
                    if path=="/api/logs":return self.response(200,{"logs":eng.logs()})
                    if path in ("/api/model-profile","/api/model-tune"):
                        key=query.get("model",[""])[0];row=profiles.rows(True).get(key)
                        if not row:raise ValueError("Choose an installed compatible model")
                        if path=="/api/model-profile":return self.response(200,profiles.profile(key,row))
                        return self.response(200,for_model(name,eng,row,profiles.get(key,row)))
                    rows=self.app.aliases[name].studio_rows(query.get("refresh",["0"])[0]=="1")
                    return self.response(200,{"models":profiles.decorate(rows),"model_dir":str(self.app.dir)})
                files={"/":("index.html","text/html; charset=utf-8"),"/studio.css":("studio.css","text/css; charset=utf-8"),"/studio.js":("studio.js","text/javascript; charset=utf-8"),"/icon.svg":("icon.svg","image/svg+xml")}
                if path in files:
                    name,mime=files[path];return self.response(200,(WEB/name).read_bytes(),mime)
            else:
                if path not in ("/api/config","/api/load","/api/unload","/api/key","/api/lan-key","/api/model-alias","/api/model-profile"):return self.response(404,{"error":"Not found"})
                if self.headers.get_content_type()!="application/json":raise ValueError("Expected JSON")
                n=integer(int(self.headers.get("Content-Length","0")),1,MAX_REQUEST,"request length")
                d=json.loads(self.rfile.read(n))
                if not isinstance(d,dict) or set(d)-({"engine","model","alias"} if path=="/api/model-alias" else {"engine","model","settings"} if path=="/api/model-profile" else {"engine","settings"}):raise ValueError("Expected engine with optional settings object")
                name=d.get("engine")
                eng=self.app.engine(name)
                with self.app.lock:
                    if path=="/api/model-profile":
                        return self.response(200,self.app.profiles[name].save(d.get("model"),d.get("settings")))
                    if path=="/api/model-alias":
                        if self.app.gateways.get(name) or eng.proc and eng.proc.poll() is None:
                            raise ValueError("Stop this runtime before changing model aliases")
                        self.app.aliases[name].set(d.get("model"),d.get("alias"))
                        if eng.configuration()["settings"].get("model")==d.get("model"):
                            eng.config(self.app.config_alias(name,{}))
                        return self.response(200,{"ok":True})
                    if path=="/api/key":return self.response(200,{"key":eng.reveal_key()})
                    if path=="/api/lan-key":
                        config=eng.configuration()["settings"]
                        if not config.get("lan_enabled"):raise ValueError("Enable and save LAN access first")
                        if not config.get("lan_api_key_enabled",True):raise ValueError("LAN key requirement is off. Enable and save it to reveal the existing key.")
                        return self.response(200,{"key":self.app.lan.reveal_key()})
                    if path=="/api/unload":
                        self.app.stop(name);return self.response(200,{"ok":True})
                    settings=d.get("settings",{})
                    if not isinstance(settings,dict):raise ValueError("Expected settings object")
                    # Configuration changes must not collide with any other managed engine.
                    port=settings.get("port",eng.configuration()["settings"]["port"])
                    for other_name,other in self.app.engines.items():
                        if other_name==name:continue
                        other_settings=other.configuration()["settings"]
                        state=other.state()
                        other_gateway=self.app.gateways.get(other_name)
                        if port==other_settings["port"] or state.get("active_settings") and port==state["active_settings"]["port"] or other_gateway and port==other_gateway.settings["port"]:raise ValueError("Port belongs to "+other_name+" (configured or running)")
                    settings=self.app.config_alias(name,settings)
                    gateway=self.app.gateways.get(name)
                    merged,row,profile=self.app.merge_configuration(name,settings)
                    if path=="/api/load":
                        if gateway:raise ValueError("Gateway is already running; stop before applying changed settings")
                        if merged.get("lan_enabled"):self.app.assert_lan_available(name)
                        if merged.get("model_catalog_enabled"):
                            if eng.proc and eng.proc.poll() is None:raise ValueError("Stop model before starting managed catalog")
                            if not eng.state()["installed"]:raise ValueError("Runtime is not installed")
                            if row:self.app.profiles[name].save(row["id"],profile,row,merged)
                            eng.config(merged)
                            gateway=Gateway(self.app.root,name,eng,self.app.aliases[name],merged,self.app.profiles[name])
                            try:gateway.start(merged.get("lan_enabled"))
                            except BaseException:gateway.shutdown();raise
                            self.app.gateways[name]=gateway
                        else:
                            if row:self.app.profiles[name].save(row["id"],profile,row,merged)
                            eng.load(merged)
                            self.app.lan.start(name,eng)
                        return self.response(200,{"ok":True})
                    if row:self.app.profiles[name].save(row["id"],profile,row,merged)
                    eng.config(merged)
                    saved=self.app.configuration(name)["settings"]
                    if gateway:
                        # One object replacement publishes consistent identity
                        # to concurrent gateway readers without touching common
                        # listener settings or interrupting an in-flight load.
                        gateway.settings={**gateway.settings,**{k:saved[k] for k in IDENTITY if k in saved}}
                        gateway.set_lan_auth(saved["lan_api_key_enabled"])
                        if gateway.settings["idle_ttl_minutes"]!=saved["idle_ttl_minutes"]:
                            gateway.set_ttl(saved["idle_ttl_minutes"])
                        if not saved.get("lan_enabled"):
                            gateway.set_lan(False)
                        elif gateway.settings["port"]==saved["port"]:
                            self.app.assert_lan_available(name);gateway.set_lan(True)
                        return self.response(200,{"ok":True,"settings":saved})
                    self.app.lan.set_auth(name,saved["lan_api_key_enabled"])
                    with eng.lock:
                        if eng.active_settings:eng.active_settings["lan_api_key_enabled"]=saved["lan_api_key_enabled"]
                    if not saved.get("lan_enabled"):
                        self.app.lan.stop(name)
                        with eng.lock:
                            if eng.active_settings:eng.active_settings["lan_enabled"]=False
                    elif eng.active_settings and eng.active_settings["port"]==saved["port"]:
                        self.app.assert_lan_available(name);self.app.lan.start(name,eng,enabled=True)
                        with eng.lock:
                            if eng.active_settings:eng.active_settings["lan_enabled"]=True
                    return self.response(200,{"ok":True,"settings":saved})
            return self.response(404,{"error":"Not found"})
        except PermissionError as e:return self.response(403,{"error":str(e)})
        except FileNotFoundError as e:return self.response(404,{"error":str(e)})
        except (ValueError,TypeError) as e:return self.response(400,{"error":str(e)})
        except (BrokenPipeError,ConnectionResetError):return
        except OSError as e:return self.response(503,{"error":str(e)})
    def do_GET(self):self.dispatch()
    def do_POST(self):self.dispatch(True)

def serve():
    os.umask(0o077)
    root=Path(os.environ.get("AI_LAB_ROOT",Path.home()/"AI-Lab"))
    if not (root/".ai-lab-owned.json").is_file():raise SystemExit("Initialize the lab with ./install.sh first.")
    app=Studio(root)
    class HTTP(ThreadingHTTPServer):
        daemon_threads=True
    server=HTTP((LOOP,PORT),Handler);server.app=app
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:threading.Thread(target=server.shutdown,daemon=True).start())
    atexit.register(app.unload)
    print(f"Ribbon AI Lab • http://{LOOP}:{PORT}",flush=True)
    try:server.serve_forever()
    finally:
        try:app.unload()
        finally:server.server_close()

if __name__=="__main__":serve()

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
    def engine(self,name):
        if not isinstance(name,str) or name not in self.engines:raise ValueError("Choose llama, vllm or mlx")
        return self.engines[name]
    def engine_state(self,name):
        engine=self.engine(name)
        return {**engine.state(),"lan":self.lan.status(name,engine.configuration()["settings"].get("lan_enabled",False))}
    def state(self):
        return {"csrf":self.token,"root":str(self.root),"model_dir":str(self.dir),"engines":{name:self.engine_state(name) for name in self.engines}}
    def unload(self):
        with self.lock:
            failures=[]
            try:self.lan.stop()
            except Exception as exc:failures.append("LAN: "+str(exc))
            for name,engine in self.engines.items():
                try:engine.unload()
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
                if path in ("/api/status","/api/config","/api/logs","/api/models"):
                    query=parse_qs(u.query,max_num_fields=8)
                    name=query.get("engine",["llama"])[0];eng=self.app.engine(name)
                    if path=="/api/status":return self.response(200,{**self.app.engine_state(name),"csrf":self.app.token})
                    if path=="/api/config":return self.response(200,{**eng.configuration(),"csrf":self.app.token})
                    if path=="/api/logs":return self.response(200,{"logs":eng.logs()})
                    return self.response(200,{"models":eng.models(query.get("refresh",["0"])[0]=="1"),"model_dir":str(self.app.dir)})
                files={"/":("index.html","text/html; charset=utf-8"),"/studio.css":("studio.css","text/css; charset=utf-8"),"/studio.js":("studio.js","text/javascript; charset=utf-8"),"/icon.svg":("icon.svg","image/svg+xml")}
                if path in files:
                    name,mime=files[path];return self.response(200,(WEB/name).read_bytes(),mime)
            else:
                if path not in ("/api/config","/api/load","/api/unload","/api/key","/api/lan-key"):return self.response(404,{"error":"Not found"})
                if self.headers.get_content_type()!="application/json":raise ValueError("Expected JSON")
                n=integer(int(self.headers.get("Content-Length","0")),1,MAX_REQUEST,"request length")
                d=json.loads(self.rfile.read(n))
                if not isinstance(d,dict) or set(d)-{"engine","settings"}:raise ValueError("Expected engine with optional settings object")
                name=d.get("engine")
                eng=self.app.engine(name)
                with self.app.lock:
                    if path=="/api/key":return self.response(200,{"key":eng.reveal_key()})
                    if path=="/api/lan-key":
                        if not eng.configuration()["settings"].get("lan_enabled"):raise ValueError("Enable and save LAN access first")
                        return self.response(200,{"key":self.app.lan.reveal_key()})
                    if path=="/api/unload":
                        self.app.lan.stop(name);eng.unload();return self.response(200,{"ok":True})
                    settings=d.get("settings",{})
                    if not isinstance(settings,dict):raise ValueError("Expected settings object")
                    # Configuration changes must not collide with any other managed engine.
                    port=settings.get("port",eng.configuration()["settings"]["port"])
                    for other_name,other in self.app.engines.items():
                        if other_name==name:continue
                        other_settings=other.configuration()["settings"]
                        state=other.state()
                        if port==other_settings["port"] or state.get("active_settings") and port==state["active_settings"]["port"]:raise ValueError("Port belongs to "+other_name+" (configured or running)")
                    if path=="/api/load":
                        eng.load(settings);self.app.lan.start(name,eng);return self.response(200,{"ok":True})
                    eng.config(settings)
                    saved=eng.configuration()["settings"]
                    if not saved.get("lan_enabled"):
                        self.app.lan.stop(name)
                        with eng.lock:
                            if eng.active_settings:eng.active_settings["lan_enabled"]=False
                    elif eng.active_settings and eng.active_settings["port"]==saved["port"]:
                        self.app.lan.start(name,eng,enabled=True)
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

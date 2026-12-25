#!/usr/bin/env python3
"""Ribbon AI Lab: dependency-free, loopback-only model control plane."""
import atexit
import contextlib
import http.client
import json
import os
import re
import secrets
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parent / "web"
LOOP = "127.0.0.1"
PORT = 8787
ENGINE_PORT = 8080
MAX_REQUEST = 2 * 1024 * 1024
SHARD = re.compile(r"^(.*)-(\d{5})-of-(\d{5})(\.gguf)$", re.I)
SID = re.compile(r"^[a-f0-9]{32}$")
SIDE = re.compile(r"(?:^|[-_/. ])(mmproj|projector|mtp|tts|vocoder|vae|clip.vision|text.encoder|embedding|reranker|stable.diffusion|flux|wan2|ltxv|whisper)(?:$|[-_/. 0-9])", re.I)
OTHER_ARCH = {"clip", "stable-diffusion", "flux", "t5encoder", "bert", "nomic-bert", "whisper", "wavtokenizer-dec", "w2v-bert", "qwen3vl-vision", "unet"}
TYPES = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}

def contained(path, base):
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False

def card(path):
    """Inspect bounded GGUF metadata without materializing the tokenizer vocabulary."""
    lim = 0
    elements = 0
    def check(n):
        if n < 0 or f.tell()+n > lim: raise ValueError()
    def take(n):
        check(n)
        b=f.read(n)
        if len(b) != n: raise ValueError()
        return b
    def advance(n):
        check(n)
        f.seek(n,os.SEEK_CUR)
    def length():
        return struct.unpack("<Q",take(8))[0]
    def skip(t, depth=0):
        nonlocal elements
        if depth>2: raise ValueError()
        if t in TYPES: advance(TYPES[t])
        elif t==8: advance(length())
        elif t==9:
            sub,count=struct.unpack("<IQ",take(12))
            if sub in TYPES: advance(count*TYPES[sub])
            else:
                elements+=count
                if elements>1_000_000: raise ValueError()
                for _ in range(count): skip(sub,depth+1)
        else: raise ValueError()
    try:
        with path.open("rb") as f:
            lim=min(os.fstat(f.fileno()).st_size,64*1024*1024)
            if take(4)!=b"GGUF": return False,"Not a GGUF container"
            ver,nt,nkv=struct.unpack("<IQQ",take(20))
            if ver not in (2,3) or nt==0: return False,"Unsupported GGUF version or empty tensor list"
            for _ in range(min(4096,nkv)):
                n=length()
                if n>16384: raise ValueError()
                key=take(n); t=struct.unpack("<I",take(4))[0]
                if key==b"general.architecture" and t==8:
                    n=length()
                    if n==0 or n>256: raise ValueError()
                    arch=take(n).decode("utf-8")
                    if not re.fullmatch(r"[a-zA-Z0-9_-]+",arch): raise ValueError()
                    if arch in OTHER_ARCH: return False,arch+" is not a chat model"
                    return True,arch+" • chat template and backend compatibility checked at load"
                skip(t)
    except (ValueError,UnicodeError,struct.error):
        return False,"Cannot identify model architecture in the bounded GGUF header"
    except OSError:
        return False,"Cannot read this model"
    return False,"No language-model architecture found in the inspected GGUF header"

def integer(v, low, high, label):
    if isinstance(v,bool) or not isinstance(v,int) or not low<=v<=high: raise ValueError("Invalid "+label)
    return v

class Studio:
    def __init__(self, root,engine_port=ENGINE_PORT):
        self.root=Path(root).resolve()
        self.engport=engine_port
        self.bin=self.root/"bin"/"llama-server"
        self.dir=self.root/"models"
        self.sessions=self.root/"studio"/"sessions"
        self.log=self.root/"logs"/"llama-server.log"
        for d in (self.dir/"gguf", self.sessions, self.log.parent): d.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.token=secrets.token_urlsafe(32)
        self.lock=threading.RLock()
        self.slock=threading.RLock()
        self.catalog_lock=threading.Lock()
        self.cached_rows=[]
        self.header_cache={}
        self.catalog_stamp=-1e9
        self.proc=None
        self.model=None
        self.context=8192

    def models(self, refresh=False):
        with self.catalog_lock:
            now=time.monotonic()
            if refresh or now-self.catalog_stamp>4:
                self.cached_rows=self.scan()
                self.catalog_stamp=now
            return self.cached_rows

    def scan(self):
        result={}
        kept={}
        for p in (p for folder in ("gguf","library") for p in (self.dir/folder).rglob("*")):
            if p.suffix.lower()!=".gguf" or p.is_symlink() or not contained(p,self.dir) or not p.is_file(): continue
            rel=p.relative_to(self.dir).as_posix()
            m=SHARD.match(p.name)
            if m and int(m[2])!=1: continue
            try:
                info=p.stat()
                size=info.st_size
                fingerprint=(info.st_ino,size,info.st_mtime_ns)
                cached=self.header_cache.get(rel)
                info_pair=cached[1] if cached and cached[0]==fingerprint else card(p)
                kept[rel]=(fingerprint,info_pair)
                good,why=info_pair
                if SIDE.search(rel): good,why=False,"Auxiliary or non-chat model; kept in library"
                if m and good:
                    count=int(m[3]); good=0<count<=999
                    if good:
                        for n in range(2,count+1):
                            sibling=p.with_name("%s-%05d-of-%s%s"%(m[1],n,m[3],m[4]))
                            if not sibling.is_file() or sibling.is_symlink() or not contained(sibling,self.dir): good=False; break
                            size+=sibling.stat().st_size
                    if not good: why="Incomplete or unsupported GGUF shard set"
                result[rel]={"id":rel,"bytes":size,"eligible":good,"reason":why}
            except OSError: continue
        self.header_cache=kept
        return [result[k] for k in sorted(result,key=str.casefold)]

    def logs(self):
        if not self.log.exists(): return ""
        with self.log.open("rb") as f:
            f.seek(max(0,self.log.stat().st_size-16000))
            return f.read(16000).decode(errors="replace")
    def state(self):
        with self.lock:
            result={"model":self.model,"context":self.context,"detail":""}
            if self.proc is None: result.update(status="offline")
            elif self.proc.poll() is not None:
                result.update(status="failed",detail="llama-server exited (%d). Check engine log."%self.proc.returncode)
            else:
                conn=http.client.HTTPConnection(LOOP,self.engport,timeout=.6)
                try:
                    conn.request("GET","/health"); res=conn.getresponse()
                    # Refresh only if our managed child survived the probe.
                    result.update(status="ready" if res.status==200 and self.proc.poll() is None else "loading")
                except OSError: result.update(status="loading")
                finally: conn.close()
            return result

    def unload(self):
        with self.lock:
            p=self.proc
            if p is not None and p.poll() is None:
                p.terminate()
                try: p.wait(timeout=8)
                except subprocess.TimeoutExpired: p.kill();p.wait(timeout=4)
            self.proc=None; self.model=None

    def load(self, model, ctx):
        if not isinstance(model,str): raise ValueError("Choose a model")
        ctx=integer(ctx,512,131072,"context length (512–131072)")
        row=next((r for r in self.models(True) if r["id"]==model),None)
        if not row or not row["eligible"]: raise ValueError("Choose an eligible local GGUF: "+(row["reason"] if row else "not found"))
        if not self.bin.is_file() or not os.access(self.bin,os.X_OK):
            raise ValueError("llama.cpp is not installed. Run ./install.sh llama in the checkout.")
        with self.lock:
            self.unload()
            with socket.socket() as sock:
                try: sock.bind((LOOP,self.engport))
                except OSError: raise ValueError("Engine port is already in use; no other process was stopped")
            args=[str(self.bin),"-m",str(self.dir/model),"-c",str(ctx),"-ngl","auto","--host",LOOP,"--port",str(self.engport),"--jinja","--alias","local"]
            with self.log.open("wb") as out:
                self.proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT)
            self.model=model;self.context=ctx

    def session_file(self,sid):
        if not isinstance(sid,str) or not SID.fullmatch(sid): raise ValueError("Invalid conversation id")
        return self.sessions/(sid+".json")
    def messages(self,items,require=False):
        if not isinstance(items,list) or len(items)>512 or require and not items: raise ValueError("Invalid message list")
        for item in items:
            if not isinstance(item,dict) or item.get("role") not in ("user","assistant","system") or not isinstance(item.get("content"),str): raise ValueError("Message must contain a role and text")
        return [{"role":m["role"],"content":m["content"]} for m in items]
    def get_session(self,sid):
        p=self.session_file(sid)
        if not p.is_file() or p.is_symlink(): raise FileNotFoundError("Conversation not found")
        return json.loads(p.read_text())
    def list_sessions(self):
        items=[]
        for p in self.sessions.glob("*.json"):
            try:
                if p.is_symlink() or not SID.fullmatch(p.stem): continue
                v=self.get_session(p.stem); items.append({"id":p.stem,"title":v["title"],"updated":v["updated"]})
            except (OSError,ValueError,KeyError): continue
        return sorted(items,key=lambda e:e["updated"],reverse=True)
    def save(self,d):
        msgs=self.messages(d.get("messages"))
        sid=d.get("id") or uuid.uuid4().hex
        p=self.session_file(sid)
        if d.get("id") and not p.is_file(): raise FileNotFoundError("Conversation not found")
        title=next((" ".join(m["content"].split())[:60] for m in msgs if m["role"]=="user" and m["content"].strip()),"New conversation")
        value={"id":sid,"messages":msgs,"title":title,"updated":datetime.now(timezone.utc).isoformat()}
        with self.slock:
            tmp=p.with_suffix("."+secrets.token_hex(8)+".tmp")
            with tmp.open("x",encoding="utf-8") as f: json.dump(value,f,ensure_ascii=False)
            tmp.replace(p)
        return {"id":sid,"title":title}

class Handler(BaseHTTPRequestHandler):
    server_version="RibbonLab/1"
    def log_message(self,*args): pass
    @property
    def app(self): return self.server.app
    def response(self,code,body=b"",mime="application/json"):
        if isinstance(body,dict): body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(code);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(body)));self.common();self.end_headers()
        if body: self.wfile.write(body)
    def common(self):
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
    def check(self,mutation=False):
        port=self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}",f"localhost:{port}"): raise PermissionError("Use the local Studio URL")
        origin=self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{port}",f"http://localhost:{port}"): raise PermissionError("Foreign origin")
        if self.headers.get("Sec-Fetch-Site")=="cross-site": raise PermissionError("Foreign origin")
        if mutation and not secrets.compare_digest(self.headers.get("X-Lab-Token",""),self.app.token): raise PermissionError("Refresh the Studio tab to reconnect")
    def dispatch(self,post=False):
        try:
            self.check(post)
            path=urlsplit(self.path).path
            if not post:
                if path=="/api/state": return self.response(200,{"csrf":self.app.token,"root":str(self.app.root),"engine":self.app.state(),"models":self.app.models(),"sessions":self.app.list_sessions(),"model_dir":str(self.app.dir),"endpoint":f"http://{LOOP}:{self.app.engport}/v1"})
                if path=="/api/logs": return self.response(200,{"text":self.app.logs()})
                if path.startswith("/api/sessions/"): return self.response(200,self.app.get_session(path.split("/")[-1]))
                files={"/":("index.html","text/html; charset=utf-8"),"/studio.css":("studio.css","text/css; charset=utf-8"),"/studio.js":("studio.js","text/javascript; charset=utf-8")}
                if path in files:
                    name,mime=files[path];return self.response(200,(WEB/name).read_bytes(),mime)
            else:
                if self.headers.get_content_type()!="application/json": raise ValueError("Expected JSON")
                n=integer(int(self.headers.get("Content-Length","0")),1,MAX_REQUEST,"request length")
                d=json.loads(self.rfile.read(n))
                if not isinstance(d,dict): raise ValueError("Expected an object")
                if path=="/api/load": self.app.load(d.get("model"),d.get("context",8192));return self.response(200,{"ok":True})
                if path=="/api/unload": self.app.unload();return self.response(200,{"ok":True})
                if path=="/api/session": return self.response(200,self.app.save(d))
                if path=="/api/chat": return self.chat(d)
            return self.response(404,{"error":"Not found"})
        except PermissionError as e: return self.response(403,{"error":str(e)})
        except FileNotFoundError as e: return self.response(404,{"error":str(e)})
        except (ValueError,TypeError) as e: return self.response(400,{"error":str(e)})
        except (BrokenPipeError,ConnectionResetError): return
        except OSError as e: return self.response(503,{"error":str(e)})
    def do_GET(self): self.dispatch()
    def do_POST(self): self.dispatch(True)
    def chat(self,d):
        messages=self.app.messages(d.get("messages"),True)
        temp=d.get("temperature",.65)
        if isinstance(temp,bool) or not isinstance(temp,(int,float)) or not 0<=temp<=2: raise ValueError("Temperature must be 0–2")
        count=integer(d.get("max_tokens",1024),1,32768,"reply length")
        if self.app.state()["status"]!="ready": return self.response(409,{"error":"Load a local GGUF and wait until the engine is ready"})
        conn=http.client.HTTPConnection(LOOP,self.app.engport,timeout=180)
        try:
            data={"model":"local","messages":messages,"temperature":temp,"max_tokens":count,"stream":True,"stream_options":{"include_usage":True}}
            conn.request("POST","/v1/chat/completions",json.dumps(data),{"Content-Type":"application/json"})
            r=conn.getresponse()
            if r.status!=200:
                raw=r.read(8192).decode(errors="replace")
                return self.response(r.status if 400<=r.status<600 else 502,{"error":raw or "Engine rejected this request"})
            self.send_response(200);self.send_header("Content-Type","text/event-stream");self.common();self.end_headers()
            try:
                while True:
                    chunk=r.readline(1048576)
                    if not chunk: break
                    self.wfile.write(chunk);self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError,TimeoutError): pass
        finally: conn.close()

def serve():
    os.umask(0o077)
    root=Path(os.environ.get("AI_LAB_ROOT",Path.home()/"AI-Lab"))
    if not (root/".ai-lab-owned.json").is_file():
        raise SystemExit("Initialize the lab with ./install.sh first.")
    app=Studio(root)
    class HTTP(ThreadingHTTPServer):
        daemon_threads=True
    server=HTTP((LOOP,PORT),Handler);server.app=app
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:threading.Thread(target=server.shutdown,daemon=True).start())
    atexit.register(app.unload)
    print(f"Ribbon AI Lab • http://{LOOP}:{PORT}",flush=True)
    try: server.serve_forever()
    finally: app.unload();server.server_close()

if __name__=="__main__": serve()

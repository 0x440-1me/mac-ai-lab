"""Opt-in private LAN inference listener, owned by Studio's runtime lifecycle."""
import contextlib
import hmac
import http.client
import http.server
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
from pathlib import Path
import threading

LOOP="127.0.0.1"
GET={"/v1/models"}
POST={"/v1/chat/completions","/v1/completions","/v1/embeddings"}
MAX_BODY=32*1024*1024
REMOTE_MEDIA={"image_url","audio_url","video_url","file_url"}

def unique_object(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError("Duplicate JSON key")
        result[k]=v
    return result

def unsafe_media(value):
    # Allow embedded media, not requests that cause the model server to fetch
    # local files or URLs on the user’s network. Use an iterative bounded walk.
    # Tool/function definitions and output schemas are descriptive JSON, not
    # engine media input. Cline-like clients may define an image_url property.
    todo=[{k:v for k,v in value.items() if k not in ("tools","functions","response_format")}]
    while todo:
        item=todo.pop()
        if isinstance(item,list):todo.extend(item)
        elif isinstance(item,dict):
            for key,child in item.items():
                if key in ("tool_calls","function_call"):continue
                if key in REMOTE_MEDIA:
                    url=child.get("url") if isinstance(child,dict) else child
                    if not isinstance(url,str) or not re.match(r"^data:(image|audio|video)/[a-zA-Z0-9.+-]+;base64,",url):return True
                todo.append(child)
    return False

def private_ipv4(value):
    try:a=ipaddress.IPv4Address(value)
    except (ValueError,TypeError):return False
    return any(a in ipaddress.IPv4Network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))

def owned_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid!=os.getuid() or path.stat().st_mode&0o077:
        raise ValueError("LAN configuration and key must be owner-only regular files")
    return path

def data_folder(root):
    folder=root/"lan-api"
    folder.mkdir(mode=0o700,exist_ok=True)
    if not folder.is_dir() or folder.is_symlink() or folder.stat().st_uid!=os.getuid() or folder.stat().st_mode&0o077:
        raise ValueError("Unsafe LAN configuration directory")
    return folder

def ensure_key(root):
    path=data_folder(root)/"api-key.txt"
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    except FileExistsError:pass
    else:
        with os.fdopen(fd,"w") as f:f.write(secrets.token_urlsafe(40)+"\n")
    return read_key(path)

def private_interface():
    """Resolve the active physical default-route interface, never a tunnel or all interfaces."""
    route=subprocess.run(["/sbin/route","-n","get","default"],capture_output=True,text=True,timeout=3,check=False)
    match=re.search(r"^\s*interface:\s*(en[0-9]+)\s*$",route.stdout,re.M)
    if not match:raise ValueError("No physical private LAN default route")
    iface=match.group(1)
    state=subprocess.run(["/sbin/ifconfig",iface],capture_output=True,text=True,timeout=3,check=False)
    for line in state.stdout.splitlines():
        m=re.match(r"\s*inet ([0-9.]+) netmask (0x[0-9a-fA-F]+)\b",line)
        if not m or not private_ipv4(m.group(1)):continue
        addr=m.group(1);mask=str(ipaddress.IPv4Address(int(m.group(2),16)))
        network=ipaddress.IPv4Network(f"{addr}/{mask}",strict=False)
        if not any(network.subnet_of(ipaddress.IPv4Network(n)) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
            continue
        return addr,network
    raise ValueError("No suitable private IPv4 subnet on the default interface")

def read_config(root,port):
    if type(port) is not int or not 1024<=port<=65535:raise ValueError("Invalid managed LAN API port")
    folder=data_folder(root); legacy=folder/"config.json"
    bind,network=private_interface()
    peers=None
    if os.path.lexists(legacy):
        f=owned_file(legacy)
        if f.stat().st_size>8192:raise ValueError("LAN configuration too large")
        data=json.loads(f.read_text())
        # Preserve the previous installation's explicitly trusted peers. Its
        # old fixed port and old enable flag are superseded by the per-engine UI.
        if not isinstance(data,dict) or set(data)!={"enabled","bind","port","peers"} or not private_ipv4(data.get("bind")):
            raise ValueError("Invalid legacy LAN configuration")
        peers=data.get("peers")
        if not isinstance(peers,list) or not 1<=len(peers)<=16 or not all(private_ipv4(x) for x in peers):
            raise ValueError("Invalid legacy LAN peer allowlist")
    ensure_key(root)
    return {"bind":bind,"port":port,"peers":peers,"network":network}

def read_key(path):
    f=owned_file(path)
    if f.stat().st_size>512:raise ValueError("LAN key too long")
    key=f.read_text().strip()
    if len(key)<32 or not key.isascii() or any(c.isspace() for c in key):
        raise ValueError("Invalid LAN key")
    return key

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="RibbonAI-LAN"
    sys_version=""
    def setup(self):
        super().setup()
        self.connection.settimeout(60)
    def log_message(self,*args):pass
    def reply(self,code,message):
        raw=json.dumps({"error":{"message":message,"type":"lan_bridge_error"}}).encode()
        self.send_response(code);self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.send_header("Connection","close")
        if code==401:self.send_header("WWW-Authenticate","Bearer")
        self.end_headers();self.wfile.write(raw)
    def json_response(self,code,data):
        raw=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code);self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.send_header("Connection","close")
        self.end_headers();self.wfile.write(raw)
    def dispatch(self):
        srv=self.server
        manager=getattr(srv,"gateway",None);reserved=False;certain=True
        try:
            if not srv.alive():self.reply(503,"LAN model is no longer running");return
            required=srv.lan_key_required()
            if not srv.allowed_peer(self.client_address[0],required):self.reply(403,"Client is not an approved LAN peer");return
            host=self.headers.get_all("Host")
            if not (srv.allowed_host(host) if manager else host==[srv.host]) or self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")=="cross-site":
                self.reply(403,"Use a trusted direct API client");return
            auth=self.headers.get_all("Authorization") or []
            key=srv.expected_key(required)
            if key is not None and (len(auth)!=1 or not auth[0].isascii() or not hmac.compare_digest(auth[0],"Bearer "+key)):
                self.reply(401,"Valid API key required");return
            get_paths=GET|({"/health","/metrics"} if manager and srv.local else set())
            post_paths=POST|({"/v1/models/load","/v1/models/unload"} if manager else set())
            if (self.command=="GET" and self.path not in get_paths) or (self.command=="POST" and self.path not in post_paths):
                self.reply(404,"Only supported inference /v1 endpoints are available");return
            data=None;payload=None
            if self.command=="POST":
                lengths=self.headers.get_all("Content-Length") or []
                if len(lengths)!=1 or self.headers.get("Transfer-Encoding") or not lengths[0].isdigit():
                    self.reply(411,"Content-Length required");return
                n=int(lengths[0])
                if self.headers.get_content_type()!="application/json":self.reply(415,"JSON required");return
                if not 0<n<=MAX_BODY:self.reply(413,"Request exceeds LAN proxy limit");return
                data=self.rfile.read(n)
                if len(data)!=n:self.reply(400,"Incomplete request");return
                try:payload=json.loads(data,object_pairs_hook=unique_object)
                except (ValueError,UnicodeError,RecursionError):self.reply(400,"Invalid JSON");return
                if not isinstance(payload,dict):self.reply(400,"Expected request object");return
                if (not manager and payload.get("model",srv.model)!=srv.model) or any(k in payload for k in ("adapter","adapters","adapter_path","model_path","tokenizer","tokenizer_path","lora","lora_path","trust_remote_code")):
                    self.reply(400,"Only permitted installed model aliases are available");return
                if unsafe_media(payload):self.reply(400,"Media must be embedded; remote or local file URLs are not allowed");return
                try:data=json.dumps(payload,allow_nan=False,ensure_ascii=True,separators=(",",":")).encode()
                except (ValueError,RecursionError):self.reply(400,"Invalid JSON values");return
            elif self.headers.get("Content-Length") not in (None,"0") or self.headers.get("Transfer-Encoding"):
                self.reply(400,"Unexpected GET body");return
            if not srv.alive():self.reply(503,"Managed API stopped");return
            upstream_port=None;upstream_key=None;public_alias=None
            if manager:
                from model_gateway import Busy,Unavailable
                if self.path=="/v1/models":return self.json_response(200,{"object":"list","data":manager.catalog()})
                if self.path=="/health":return self.json_response(200,{"status":"ok","loaded":bool(manager.model)})
                try:
                    if self.path in ("/v1/models/load","/v1/models/unload"):
                        allowed={"model","ttl"} if self.path.endswith("/load") else {"model"}
                        if set(payload)-allowed or not isinstance(payload.get("model"),str):raise ValueError("Expected model alias and optional ttl on load")
                        alias=manager.load(payload["model"],payload.get("ttl")) if self.path.endswith("/load") else manager.unload_model(payload["model"])
                        return self.json_response(200,{"model":alias,"status":"loaded" if self.path.endswith("/load") else "unloaded"})
                    if self.path=="/metrics":
                        # Local read-only metrics do not keep a model resident or start it.
                        with manager.lock:
                            proc=manager.engine.proc
                            if not manager.model or proc is None or proc.poll() is not None:return self.json_response(200,{})
                            upstream_port=manager.engine.backend_port
                            upstream_key=getattr(manager.engine,"key",None) or getattr(manager.engine,"active_key",None)
                    else:
                        upstream_port,upstream_key,native,public_alias=manager.reserve(payload.get("model"),payload.pop("ttl",None))
                        reserved=True
                        payload["model"]=native
                        data=json.dumps(payload,allow_nan=False,ensure_ascii=True,separators=(",",":")).encode()
                except Busy:self.reply(409,"A model is busy; retry later or stop it in Studio");return
                except Unavailable:self.reply(503,"Managed model unavailable; see Studio logs");return
                except (ValueError,OSError,RuntimeError):self.reply(400,"Unable to select requested model or TTL; see Studio");return
            else:
                upstream_port=srv.upstream_port;upstream_key=srv.upstream_key
            headers={"Accept":"application/json, text/event-stream","Connection":"close"}
            if upstream_key:headers["Authorization"]="Bearer "+upstream_key
            if data is not None:headers["Content-Type"]="application/json"
            conn=http.client.HTTPConnection(LOOP,upstream_port,timeout=900)
            sent=False;upstream_socket=None
            try:
                conn.connect();upstream_socket=conn.sock
                with srv.connections_lock:
                    if not srv.alive():return
                    srv.upstreams.add(upstream_socket)
                if reserved:certain=False
                conn.request(self.command,self.path,body=data,headers=headers)
                r=conn.getresponse()
                if 300<=r.status<=399:self.reply(502,"Unexpected backend redirect");return
                if manager and r.status>=400:
                    r.read();certain=True
                    self.reply(r.status,"Model server rejected this request; inspect local Studio log for details");return
                mime=r.getheader("Content-Type","application/json")
                if manager and public_alias and "json" in mime and "event-stream" not in mime:
                    raw=r.read();certain=True
                    try:
                        result=json.loads(raw)
                        if isinstance(result,dict) and "model" in result:result["model"]=public_alias
                        return self.json_response(r.status,result)
                    except (ValueError,TypeError):self.reply(502,"Invalid model server response");return
                if not srv.alive():return
                self.send_response(r.status);self.send_header("Content-Type",mime)
                n=r.getheader("Content-Length")
                if n is not None and n.isdigit() and not r.getheader("Transfer-Encoding") and not (manager and public_alias):
                    self.send_header("Content-Length",n)
                self.send_header("Cache-Control","no-store");self.send_header("Connection","close");self.end_headers();sent=True
                client_alive=True
                while srv.alive():
                    chunk=r.readline(1024*1024) if manager and public_alias and "event-stream" in mime else r.read1(16384)
                    if not chunk:certain=True;break
                    if manager and public_alias and chunk.startswith(b"data:") and b"[DONE]" not in chunk:
                        try:
                            event=json.loads(chunk[5:])
                            if isinstance(event,dict) and "model" in event:
                                event["model"]=public_alias;chunk=b"data: "+json.dumps(event,ensure_ascii=True,separators=(",",":")).encode()+b"\n"
                        except (ValueError,TypeError):pass
                    if client_alive:
                        try:self.wfile.write(chunk);self.wfile.flush()
                        except OSError:client_alive=False
                    # Drain the upstream to completion after client cancellation;
                    # backend may keep generating after the client disconnects.
                    if not manager and not client_alive:break
            except (OSError,http.client.HTTPException,ValueError):
                if not sent:
                    with contextlib.suppress(OSError):self.reply(503,"Managed local inference server unavailable")
            finally:
                with srv.connections_lock:srv.upstreams.discard(upstream_socket)
                conn.close()
        except (OSError,ValueError,RuntimeError):
            with contextlib.suppress(OSError):self.reply(503,"API gateway unavailable")
        finally:
            if reserved:manager.release(certain)
    def do_GET(self):self.dispatch()
    def do_POST(self):self.dispatch()
    def do_OPTIONS(self):self.reply(405,"Use an OpenAI-compatible API client")

class Server(http.server.ThreadingHTTPServer):
    daemon_threads=True
    block_on_close=False
    allow_reuse_address=True
    def __init__(self,cfg,keyfile,engine,proc,upstream_port,upstream_key):
        self.peers=None if cfg["peers"] is None else frozenset(cfg["peers"]);self.network=cfg["network"];self.host=cfg["bind"]+":"+str(cfg["port"])
        self.keyfile=keyfile;self.engine=engine;self.proc=proc
        self.upstream_port=upstream_port;self.upstream_key=upstream_key
        settings=engine.active_settings
        self.model=settings.get("alias") or settings.get("served_model_name") or "default_model"
        self.auth_required=settings.get("lan_api_key_enabled",True)
        self.connections_lock=threading.Lock();self.clients=set();self.upstreams=set()
        self.stopping=threading.Event();self.slots=threading.BoundedSemaphore(12)
        super().__init__((cfg["bind"],cfg["port"]),Handler);self.timeout=.25
    def lan_key_required(self):
        return bool(self.auth_required)
    def allowed_peer(self,addr,required=None):
        if not private_ipv4(addr):return False
        if required is None:required=bool(getattr(self,"auth_required",True))
        explicit=self.peers is not None and addr in self.peers
        on_link=ipaddress.IPv4Address(addr) in self.network
        # Family mode (key intentionally disabled) admits only the actual
        # private on-link subnet plus the existing explicit approved peers.
        # Key-enabled mode retains the original peer filter exactly.
        return explicit or (on_link and (self.peers is None or not required))
    def expected_key(self,required=None):
        if required is None:required=self.lan_key_required()
        return read_key(self.keyfile) if required else None
    def abort_connections(self):
        self.stopping.set()
        with self.connections_lock:
            for sock in list(self.clients)+list(self.upstreams):
                with contextlib.suppress(OSError):sock.shutdown(socket.SHUT_RDWR)
    def alive(self):
        return not self.stopping.is_set() and self.engine.proc is self.proc and self.proc.poll() is None
    def process_request(self,request,address):
        if not self.alive():self.shutdown_request(request);return
        if not self.slots.acquire(False):
            with contextlib.suppress(OSError):request.sendall(b"HTTP/1.0 503 Busy\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            self.shutdown_request(request);return
        with self.connections_lock:self.clients.add(request)
        try:super().process_request(request,address)
        except BaseException:
            with self.connections_lock:self.clients.discard(request)
            self.slots.release();raise
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:
            with self.connections_lock:self.clients.discard(request)
            self.slots.release()

class LanBridge:
    """A single LAN port, pinned to the first explicitly started engine."""
    def __init__(self,root):
        self.root=Path(root);self.lock=threading.RLock();self.server=None;self.thread=None;self.owner=None;self.error=""
    def reveal_key(self):
        return ensure_key(self.root)
    def set_auth(self,name,required):
        # New requests use the new rule; peer/host/origin filtering is unchanged.
        with self.lock:
            if self.server is not None and self.owner==name:
                self.server.auth_required=bool(required)
    def start(self,name,engine,enabled=None):
        with self.lock:
            self.error=""
            active=engine.active_settings;proc=engine.proc
            if not active or proc is None or proc.poll() is not None:
                self.error="LAN not started because the managed model did not start.";return
            if enabled is None:enabled=active.get("lan_enabled",False)
            if not enabled:return
            if self.server is not None and self.server.alive():
                if self.owner==name:return
                self.error="Local server started, but another runtime already owns LAN access. Stop it first."
                raise OSError(self.error)
            if self.server is not None:raise OSError("Previous LAN listener is stopping; retry when it is closed")
            port=active.get("port")
            try:cfg=read_config(self.root,port)
            except (ValueError,OSError,subprocess.SubprocessError) as exc:
                self.error="Local server started, but LAN could not be configured. Check your private network and retry."
                raise OSError(self.error) from exc
            key=getattr(engine,"key",None) or getattr(engine,"active_key",None)
            if active.get("api_key_enabled") and not key:
                raise OSError("Managed loopback authentication is unavailable")
            try:s=Server(cfg,self.root/"lan-api"/"api-key.txt",engine,proc,port,key)
            except OSError as exc:
                self.error=f"Local server started, but its private LAN port {port} could not bind.";raise OSError(self.error) from exc
            self.owner=name;self.server=s
            def work():
                try:
                    while s.alive():s.handle_request()
                finally:
                    s.abort_connections();s.server_close()
                    with self.lock:
                        if self.server is s:self.server=None;self.owner=None;self.thread=None
            self.thread=threading.Thread(target=work,name="ribbon-lan-bridge",daemon=True);self.thread.start()
    def stop(self,name=None):
        with self.lock:
            s=self.server;t=self.thread
            if s is None or name is not None and name!=self.owner:return
            s.abort_connections()
        if t is not None:t.join(timeout=3)
        if t is not None and t.is_alive():
            raise OSError("LAN listener is still stopping")
    def status(self,name,enabled=False,auth_required=True):
        with self.lock:
            active=self.server is not None and self.server.alive()
            same=bool(active and self.owner==name)
            result={"enabled":bool(enabled),"active":same,"auth_required":bool(self.server.auth_required if same else auth_required),"endpoint":"http://"+self.server.host+"/v1" if same else None,"detail":""}
            if self.error and enabled and not same:result["detail"]=self.error
            elif active and not same:result["detail"]="LAN is in use by "+self.owner+". Stop it before exposing another runtime."
            elif enabled and not same:result["detail"]="LAN opens on the next model server start, on the configured API port."
            return result

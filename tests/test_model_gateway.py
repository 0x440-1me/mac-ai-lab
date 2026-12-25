"""Managed catalog alias and TTL tests (no model weights or user data)."""
import http.client
import ipaddress
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as st
import model_gateway as mg
import lan_bridge as lan
from test_studio import free,gguf

class CatalogAPI(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve()
        ep,vp,mp,hp=list(dict.fromkeys(free() for _ in range(24)))[:4]
        self.port=ep;self.hp=hp;self.a=st.Studio(self.root,ep,vp,mp);self.e=self.a.engine("llama")
        self.s=st.ThreadingHTTPServer(("127.0.0.1",hp),st.Handler);self.s.app=self.a
        self.thread=threading.Thread(target=self.s.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.a.unload);self.addCleanup(self.thread.join);self.addCleanup(self.s.server_close);self.addCleanup(self.s.shutdown)
        gguf(self.e.dir/"gguf"/"tiny.gguf");gguf(self.e.dir/"gguf"/"other.gguf")
        self.e.bin.parent.mkdir(exist_ok=True);self.e.bin.write_text("#!"+sys.executable+"\n"+r'''
import sys,json,time
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
alias=sys.argv[sys.argv.index('--alias')+1]
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  body=b'{}';self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_POST(self):
  d=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  if d.get('stream'):
   self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
   self.wfile.write(('data: '+json.dumps({'model':alias,'choices':[]})+'\n\n').encode());self.wfile.flush();time.sleep(1.25)
   self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush();return
  if d.get('prompt')=='slow':time.sleep(1.25)
  body=json.dumps({'model':alias,'received':d}).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
ThreadingHTTPServer(('127.0.0.1',int(sys.argv[sys.argv.index('--port')+1])),H).serve_forever()
''');self.e.bin.chmod(0o700)
    def call(self,host,port,path,body=None,headers=None,raw=False):
        conn=http.client.HTTPConnection(host,port,timeout=10)
        try:
            h={"Content-Type":"application/json",**(headers or {})}
            conn.request("GET" if body is None else "POST",path,json.dumps(body) if body is not None else None,h)
            r=conn.getresponse();res=r.read()
            return r.status,res if raw else json.loads(res)
        finally:conn.close()
    def studio(self,path,body=None):
        return self.call("127.0.0.1",self.hp,path,body,{"X-Lab-Token":self.a.token})
    def api(self,path,body=None,raw=False):
        return self.call("127.0.0.1",self.port,path,body,raw=raw)
    def arm(self,**extra):
        cfg={"model":"gguf/tiny.gguf","alias":"local","gpu_layers":"0","port":self.port,"model_catalog_enabled":True,"idle_ttl_minutes":2,**extra}
        self.assertEqual(self.studio("/api/load",{"engine":"llama","settings":cfg})[0],200)
        return self.a.gateways["llama"]
    def wait(self,predicate,seconds=6):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if predicate():return
            time.sleep(.05)
        self.fail("State did not converge")
    def test_alias_catalog_lifetime_and_restart(self):
        # Existing legacy alias stays attached to selected model, not the current arbitrary load.
        self.e.config({"model":"gguf/tiny.gguf","alias":"local"})
        other=self.studio("/api/model-alias",{"engine":"llama","model":"gguf/other.gguf","alias":"second"})
        self.assertEqual(other[0],200)
        self.assertEqual(self.studio("/api/model-alias",{"engine":"llama","model":"gguf/other.gguf","alias":"LOCAL"})[0],400)
        g=self.arm()
        self.assertEqual(self.studio("/api/status?engine=llama")[1]["status"],"idle")
        code,out=self.api("/v1/models")
        self.assertEqual(code,200);self.assertEqual(set(r["id"] for r in out["data"]),{"local","second"})
        self.assertNotIn(str(self.root),json.dumps(out));self.assertIsNone(self.e.proc)
        self.assertEqual(self.api("/v1/models/load",{"model":"../outside"})[0],400)
        self.assertEqual(self.api("/v1/models/load",{"model":"second","ttl":0})[0],400)
        self.assertEqual(self.api("/v1/models/load",{"model":"second","ttl":2})[0],200)
        pid=self.e.proc.pid;self.assertNotEqual(self.e.backend_port,self.port)
        self.assertEqual(self.api("/v1/completions",{"model":"second","prompt":"hi"})[1]["model"],"second")
        self.assertEqual(g.ttl_seconds,2)
        self.assertEqual(self.e.configuration()["settings"]["model"],"gguf/tiny.gguf")
        done=g.last_done
        self.api("/v1/models");self.assertEqual(g.last_done,done)
        self.assertTrue(g.expire(done+3));self.assertIsNone(self.e.proc)
        self.assertEqual(self.api("/v1/models")[0],200)
        self.assertEqual(self.api("/v1/completions",{"model":"second","prompt":"again"})[0],200)
        self.assertNotEqual(pid,self.e.proc.pid)
        self.e.proc.terminate();self.e.proc.wait(timeout=4)
        self.assertFalse(any(row["loaded"] for row in self.api("/v1/models")[1]["data"]))
        self.assertEqual(self.api("/v1/completions",{"model":"second","prompt":"crash recovery"})[0],200)
        self.assertEqual(self.api("/v1/models/unload",{"model":"second"})[0],200)
        self.assertIsNone(self.e.proc)
        self.assertEqual(self.studio("/api/model-alias",{"engine":"llama","model":"gguf/other.gguf","alias":"third"})[0],400)
        self.assertEqual(self.studio("/api/unload",{"engine":"llama"})[0],200)
        with self.assertRaises(OSError):self.api("/v1/models")
        fresh=mg.Aliases(self.root,"llama",self.e)
        self.assertEqual(fresh.for_model("gguf/other.gguf"),"second")
    def test_queue_stream_and_lan_switch(self):
        g=self.arm();other=next(x["id"] for x in self.api("/v1/models")[1]["data"] if x["id"]!="local")
        self.assertEqual(self.api("/v1/models/load",{"model":"local","ttl":1})[0],200)
        result=[]
        t=threading.Thread(target=lambda:result.append(self.api("/v1/chat/completions",{"model":"local","stream":True},raw=True)));t.start();self.addCleanup(t.join)
        self.wait(lambda:g.inflight==1)
        self.assertFalse(g.expire(time.monotonic()+99))
        self.assertEqual(self.api("/v1/models/unload",{"model":"local"})[0],409)
        self.assertEqual(self.api("/v1/completions",{"model":other,"prompt":"hi"})[0],409)
        t.join();self.assertIn(b'[DONE]',result[0][1]);self.assertEqual(g.inflight,0)
        self.assertTrue(g.expire(g.last_done+2));self.assertIsNone(self.e.proc)
        try:addr,_=lan.private_interface()
        except (OSError,ValueError):return
        self.assertEqual(self.studio("/api/config",{"engine":"llama","settings":{"lan_enabled":True}})[0],200)
        key=self.studio("/api/lan-key",{"engine":"llama"})[1]["key"]
        self.assertEqual(self.call(addr,self.port,"/v1/models")[0],401)
        headers={"Authorization":"Bearer "+key}
        self.assertEqual(self.studio("/api/config",{"engine":"llama","settings":{"lan_api_key_enabled":False}})[0],200)
        self.assertFalse(self.studio("/api/status?engine=llama")[1]["lan"]["auth_required"])
        self.assertEqual(self.call(addr,self.port,"/v1/models")[0],200)
        self.assertEqual(self.call(addr,self.port,"/api/state")[0],404)
        self.assertEqual(self.call(addr,self.port,"/v1/models",headers={"Origin":"https://foreign.invalid"})[0],403)
        remote=g.remote;peers=remote.peers;network=remote.network;remote.peers=frozenset(["192.0.2.1"])
        try:
            self.assertEqual(self.call(addr,self.port,"/v1/models")[0],200)
            remote.network=ipaddress.ip_network("192.0.2.0/24")
            self.assertEqual(self.call(addr,self.port,"/v1/models")[0],403)
        finally:remote.peers=peers;remote.network=network
        self.assertEqual(self.call(addr,self.port,"/v1/completions",{"model":other,"prompt":"hi","ttl":1})[0],200)
        self.assertEqual(self.studio("/api/config",{"engine":"llama","settings":{"lan_api_key_enabled":True}})[0],200)
        self.assertEqual(self.studio("/api/lan-key",{"engine":"llama"})[1]["key"],key)
        self.assertEqual(self.call(addr,self.port,"/v1/models")[0],401)
        self.assertEqual(self.call(addr,self.port,"/api/state",headers=headers)[0],404)
        self.assertEqual(self.call(addr,self.port,"/v1/completions",{"model":other,"prompt":"hi","ttl":1},headers)[0],200)
        self.assertEqual(self.studio("/api/config",{"engine":"llama","settings":{"lan_enabled":False}})[0],200)
        self.assertEqual(self.api("/v1/models")[0],200)
        with self.assertRaises(OSError):self.call(addr,self.port,"/v1/models",headers=headers)
        new_port=free()
        self.assertEqual(self.studio("/api/config",{"engine":"llama","settings":{"port":new_port}})[0],200)
        self.assertEqual(self.studio("/api/status?engine=llama")[1]["endpoint"],f"http://127.0.0.1:{self.port}/v1")
        self.assertEqual(self.studio("/api/config",{"engine":"vllm","settings":{"port":self.port}})[0],400)
if __name__=="__main__":unittest.main()


import http.client
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest

SRC=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SRC))
import studio as st
from llama_engine import LlamaEngine

def gguf(path,arch="llama"):
    key=b"general.architecture";val=arch.encode()
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(b"GGUF"+struct.pack("<IQQQ",3,1,1,len(key))+key+struct.pack("<IQ",8,len(val))+val)
def free():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1",0));return sk.getsockname()[1]

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.dir=Path(self.temp.name);self.ep=free();self.vp=free()
        while self.vp==self.ep:self.vp=free()
        self.mp=free()
        while self.mp in (self.ep,self.vp):self.mp=free()
        self.a=st.Studio(self.dir,self.ep,self.vp,self.mp);self.hp=free();self.e=self.a.engine("llama")
        self.s=st.ThreadingHTTPServer(("127.0.0.1",self.hp),st.Handler);self.s.app=self.a
        self.thread=threading.Thread(target=self.s.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):
        self.s.shutdown();self.s.server_close();self.thread.join();self.a.unload();self.temp.cleanup()
    def call(self,path,d=None,headers=None,parse=True):
        c=http.client.HTTPConnection("127.0.0.1",self.hp,timeout=7)
        try:
            h={"Content-Type":"application/json","X-Lab-Token":self.a.token};h.update(headers or {})
            c.request("POST" if d is not None else "GET",path,None if d is None else json.dumps(d),h)
            r=c.getresponse();body=r.read().decode()
            return r.status,json.loads(body) if parse else body
        finally:c.close()
    def set_config(self,settings,engine="llama"):return self.call("/api/config",{"engine":engine,"settings":settings})
    def load(self,settings,engine="llama"):return self.call("/api/load",{"engine":engine,"settings":settings})
    def status(self,engine="llama"):return self.call("/api/status?engine="+engine)[1]
    def test_empty_and_no_chat(self):
        n,x=self.call("/api/state");self.assertEqual(n,200)
        self.assertEqual(set(x["engines"]),{"llama","vllm","mlx"})
        self.assertEqual([v["status"] for v in x["engines"].values()],["offline","offline","offline"])
        self.assertEqual(self.call("/api/models?engine=llama")[1]["models"],[])
        self.assertEqual(self.call("/",parse=False)[0],200)
        self.assertEqual(self.call("/icon.svg",parse=False)[0],200)
        self.assertEqual(self.status("mlx")["auth_supported"],False)
        for old in ("/api/chat","/api/session","/api/sessions/test"):
            self.assertEqual(self.call(old,{} if old!="/api/sessions/test" else None)[0],404)
        self.assertFalse((self.dir/"studio"/"sessions").exists())
    def test_security(self):
        for hdr in ({"Origin":"http://outsider.example"},{"X-Lab-Token":"wrong"},{"Host":"outside.example"},{"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.call("/api/unload",{"engine":"llama"},hdr)[0],403)
        self.assertEqual(self.call("/api/state",headers={"Host":"localhost.evil:8787"})[0],403)
        self.assertEqual(self.call("/../../studio.py",parse=False)[0],404)
        self.assertEqual(self.set_config({"host":"0.0.0.0"})[0],400)
        self.assertEqual(self.set_config({"extra_args":["--agent"]})[0],400)
        self.assertEqual(self.call("/api/status?engine=arbitrary")[0],400)
        self.assertEqual(self.call("/api/key",{"engine":"llama"},{"X-Lab-Token":"wrong"})[0],403)
        n,body=self.call("/api/key",{"engine":"mlx"});self.assertEqual(n,200);self.assertEqual(body["key"],"")
    def test_models(self):
        d=self.e.dir/"library";gguf(d/"small.gguf");gguf(d/"qwen-MTP.gguf");gguf(d/"vision.gguf","clip")
        for i in (1,2):gguf(d/("split-%05d-of-00002.gguf"%i))
        gguf(d/"bad-00001-of-00003.gguf");gguf(d/"mmproj-qwen.gguf","clip");gguf(d/"lora-adapter.gguf")
        outside=self.dir/"outside.gguf";gguf(outside);(d/"escape.gguf").symlink_to(outside)
        vals={r["id"]:r for r in self.call("/api/models?engine=llama&refresh=1")[1]["models"]}
        self.assertEqual(len(vals),7);self.assertTrue(vals["library/small.gguf"]["eligible"]);self.assertFalse(vals["library/vision.gguf"]["eligible"]);self.assertEqual(vals["library/qwen-MTP.gguf"]["kind"],"draft")
        self.assertFalse(vals["library/bad-00001-of-00003.gguf"]["eligible"])
        self.assertEqual(vals["library/split-00001-of-00002.gguf"]["shards"],2)
        self.assertEqual(vals["library/split-00001-of-00002.gguf"]["bytes"],2*(d/"split-00001-of-00002.gguf").stat().st_size)
        self.assertEqual(vals["library/mmproj-qwen.gguf"]["kind"],"projector")
        self.assertEqual(vals["library/lora-adapter.gguf"]["kind"],"adapter")
        for m in ("../outside.gguf","library/bad-00001-of-00003.gguf","library/qwen-MTP.gguf"):
            self.assertEqual(self.load({"model":m})[0],400)
    def test_config_persistence_and_bounds(self):
        c=self.call("/api/config?engine=llama")[1]
        self.assertGreaterEqual(len(c["fields"]),50);self.assertGreaterEqual(len(c["presets"]),3)
        self.assertEqual(self.set_config({"ctx_size":16384,"parallel":4,"gpu_layers":"all"})[0],200)
        self.assertEqual(LlamaEngine(self.dir).configuration()["settings"]["ctx_size"],16384)
        self.assertEqual(self.set_config({"batch_size":128,"ubatch_size":256})[0],400)
        self.assertEqual(self.set_config({"flash_attn":"off","cache_type_v":"q4_0"})[0],400)
        self.assertEqual(self.set_config({"ctx_size":513,"parallel":4})[0],400)
        self.assertEqual(self.set_config({"cache_ram":0,"disk_cache":True})[0],400)
        self.assertEqual(self.set_config({"rope_scale":2})[0],400)
        self.assertEqual(self.set_config({"model":"../unsafe"})[0],400)
        self.assertEqual(self.set_config({"template_file":"/etc/passwd"})[0],400)
        self.assertEqual(self.set_config({"port":self.vp})[0],400)
        self.assertEqual(self.set_config({"port":self.ep},"vllm")[0],400)
        self.assertEqual(self.set_config({"port":self.mp},"llama")[0],400)
        self.assertEqual(self.set_config({"port":self.mp},"vllm")[0],400)
        self.assertEqual(self.set_config({"port":self.vp},"mlx")[0],400)
    def test_api_key_local_explicit(self):
        self.assertEqual(self.call("/api/key",{"engine":"llama"})[0],400)
        self.assertEqual(self.set_config({"api_key_enabled":True})[0],200)
        k=self.call("/api/key",{"engine":"llama"})[1]["key"]
        self.assertGreater(len(k),31)
        self.assertEqual(self.e.keyfile.stat().st_mode & 0o777,0o600)
        for p in ("/api/state","/api/config?engine=llama","/api/status?engine=llama","/api/logs?engine=llama"):self.assertNotIn(k,json.dumps(self.call(p)[1]))
        self.assertEqual(self.call("/api/key",{"engine":"llama"})[1]["key"],k)
    def test_process_settings_and_metrics_fixture(self):
        gguf(self.e.dir/"gguf"/"tiny test.gguf")
        executable=self.e.bin;executable.parent.mkdir()
        executable.write_text("#!"+sys.executable+"\n"+r"""
import sys,json
from http.server import HTTPServer,BaseHTTPRequestHandler
assert '--no-ui' in sys.argv and '--cors-origins' in sys.argv
assert sys.argv[sys.argv.index('--gpu-layers')+1]=='0'
assert sys.argv[sys.argv.index('--ctx-size')+1]=='2048'
assert '--agent' not in sys.argv and '--tools' not in sys.argv
print('fixture startup',flush=True)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers()
  self.wfile.write(b'llamacpp:tokens_predicted_total 17\n' if self.path=='/metrics' else b'{"status":"ok"}')
HTTPServer(('127.0.0.1',int(sys.argv[sys.argv.index('--port')+1])),H).serve_forever()
""")
        executable.chmod(0o700)
        req={"model":"gguf/tiny test.gguf","ctx_size":2048,"gpu_layers":"0"}
        with socket.socket() as held:
            held.bind(("127.0.0.1",self.ep));held.listen()
            self.assertEqual(self.load(req)[0],400)
        self.assertEqual(self.load(req)[0],200)
        for _ in range(80):
            if self.status()["status"]=="ready":break
            time.sleep(.04)
        self.assertEqual(self.status()["status"],"ready")
        self.assertEqual(self.status()["metrics"]["Generated tokens"],17)
        self.assertIn("fixture startup",self.call("/api/logs?engine=llama")[1]["logs"])
        self.assertEqual(self.set_config({"ctx_size":4096})[0],200)
        self.assertTrue(self.status()["needs_restart"])
        self.assertEqual(self.status()["active_settings"]["ctx_size"],2048)
        self.assertEqual(self.load({})[0],400)
        self.assertEqual(self.call("/api/unload",{"engine":"llama"})[0],200)
        self.assertEqual(self.status()["status"],"offline")
        self.assertEqual(self.status()["settings"]["ctx_size"],4096)
if __name__=="__main__":unittest.main()

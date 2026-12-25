import http.client
import importlib.util
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest

SRC=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("studio",SRC/"studio.py")
st=importlib.util.module_from_spec(spec);spec.loader.exec_module(st)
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
        self.dir=Path(self.temp.name);self.a=st.Studio(self.dir,free());self.hp=free()
        self.s=st.ThreadingHTTPServer(("127.0.0.1",self.hp),st.Handler);self.s.app=self.a
        self.thread=threading.Thread(target=self.s.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):
        self.s.shutdown();self.s.server_close();self.thread.join();self.a.unload();self.temp.cleanup()
    def call(self,path,d=None,headers=None,parse=True):
        c=http.client.HTTPConnection("127.0.0.1",self.hp,timeout=5)
        try:
            h={"Content-Type":"application/json","X-Lab-Token":self.a.token};h.update(headers or {})
            c.request("POST" if d is not None else "GET",path,None if d is None else json.dumps(d),h)
            r=c.getresponse();body=r.read().decode()
            return r.status,json.loads(body) if parse else body
        finally:c.close()
    def test_empty_and_page(self):
        n,x=self.call("/api/state");self.assertEqual(n,200);self.assertEqual((x["models"],x["engine"]["status"]),([],"offline"))
        self.assertEqual(self.call("/",parse=False)[0],200)
        self.assertEqual(self.call("/api/chat",{"messages":[{"role":"user","content":"hi"}]})[0],409)
    def test_security(self):
        for hdr in ({"Origin":"http://outsider.example"},{"X-Lab-Token":"wrong"},{"Host":"outside.example"},{"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.call("/api/unload",{},hdr)[0],403)
        self.assertEqual(self.call("/api/state",headers={"Host":"localhost.evil:8787"})[0],403)
        self.assertEqual(self.call("/../../studio.py",parse=False)[0],404)
    def test_models(self):
        d=self.a.dir/"library";gguf(d/"small.gguf");gguf(d/"qwen-MTP.gguf");gguf(d/"vision.gguf","clip")
        for i in (1,2): gguf(d/("split-%05d-of-00002.gguf"%i))
        gguf(d/"bad-00001-of-00003.gguf")
        outside=self.dir/"outside.gguf";gguf(outside);(d/"escape.gguf").symlink_to(outside)
        vals={r["id"]:r for r in self.call("/api/state")[1]["models"]}
        self.assertEqual(len(vals),5);self.assertTrue(vals["library/small.gguf"]["eligible"]);self.assertFalse(vals["library/vision.gguf"]["eligible"]);self.assertFalse(vals["library/qwen-MTP.gguf"]["eligible"])
        self.assertFalse(vals["library/bad-00001-of-00003.gguf"]["eligible"])
        self.assertEqual(vals["library/split-00001-of-00002.gguf"]["bytes"],2*(d/"split-00001-of-00002.gguf").stat().st_size)
        for m in ("../outside.gguf","library/bad-00001-of-00003.gguf","library/qwen-MTP.gguf"):
            self.assertEqual(self.call("/api/load",{"model":m})[0],400)
    def test_sessions_and_bounds(self):
        msgs=[{"role":"user","content":"Can you explain a Rust lifetime?"}]
        n,r=self.call("/api/session",{"messages":msgs});self.assertEqual(n,200);sid=r["id"]
        self.assertEqual(self.call("/api/sessions/"+sid)[1]["messages"],msgs)
        self.assertEqual(self.call("/api/state")[1]["sessions"][0]["id"],sid)
        self.assertEqual(self.call("/api/session",{"id":sid,"messages":msgs+[{"role":"assistant","content":"fixture"}]})[1]["id"],sid)
        self.assertEqual(self.call("/api/session",{"id":"../x","messages":[]})[0],400)
        self.assertEqual(self.call("/api/session",{"messages":[{"role":"admin","content":"no"}]})[0],400)
        self.assertEqual(self.call("/api/chat",{"temperature":1e5,"messages":msgs})[0],400)
    def test_process_and_stream_fixture(self):
        # No real inference in this fixture. Exercise alternate argv binding, health, SSE, usage, and unload.
        gguf(self.a.dir/"gguf"/"tiny test.gguf")
        executable=self.a.bin;executable.parent.mkdir()
        import sys
        executable.write_text("#!"+sys.executable+"\n"+r"""
import sys,json
from http.server import HTTPServer,BaseHTTPRequestHandler
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers();self.wfile.write(b'{"status":"ok"}')
 def do_POST(self):
  data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
  assert data["model"]=="local" and data["stream_options"]["include_usage"] and data["messages"][0]["content"]=="ping"
  self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
  for obj in ({"choices":[{"delta":{"content":"pong"}}]},{"usage":{"completion_tokens":1}}):
   self.wfile.write(('data: '+json.dumps(obj)+'\n\n').encode())
  self.wfile.write(b'data: [DONE]\n\n')
HTTPServer(('127.0.0.1',int(sys.argv[sys.argv.index('--port')+1])),H).serve_forever()
""")
        executable.chmod(0o700)
        req={"model":"gguf/tiny test.gguf","context":2048}
        with socket.socket() as held:
            held.bind(("127.0.0.1",self.a.engport));held.listen()
            self.assertEqual(self.call("/api/load",req)[0],400)
        self.assertEqual(self.call("/api/load",req)[0],200)
        for _ in range(50):
            if self.a.state()["status"]=="ready":break
            time.sleep(.04)
        self.assertEqual(self.a.state()["status"],"ready")
        n,raw=self.call("/api/chat",{"messages":[{"role":"user","content":"ping"}]},parse=False)
        self.assertEqual(n,200);self.assertIn("pong",raw);self.assertIn("[DONE]",raw)
        self.assertEqual(self.call("/api/unload",{})[0],200);self.assertEqual(self.a.state()["status"],"offline")

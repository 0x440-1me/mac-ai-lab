"""Same-port LAN proxy integration tests; credentials and fixture models are temporary."""
import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import lan_bridge as lan
import studio as st
from test_studio import free,gguf

class ConfigTests(unittest.TestCase):
    def test_private_network_and_legacy_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);addr="192.168.100.20";net=ipaddress.ip_network("192.168.100.0/24")
            with patch.object(lan,"private_interface",return_value=(addr,net)):
                with self.assertRaises(ValueError):lan.read_config(root,True)
                cfg=lan.read_config(root,1234)
                self.assertEqual((cfg["bind"],cfg["port"],cfg["peers"]),(addr,1234,None))
                key=lan.ensure_key(root);self.assertGreaterEqual(len(key),32)
                self.assertEqual((root/"lan-api/api-key.txt").stat().st_mode&0o777,0o600)
                legacy=root/"lan-api/config.json"
                legacy.write_text(json.dumps({"enabled":True,"bind":"192.168.99.20","port":8080,"peers":["192.168.101.10"]}));legacy.chmod(0o600)
                cfg=lan.read_config(root,5678)
                self.assertEqual((cfg["bind"],cfg["port"],cfg["peers"]),(addr,5678,["192.168.101.10"]))
                self.assertEqual(lan.ensure_key(root),key)
                legacy.chmod(0o644)
                with self.assertRaises(ValueError):lan.read_config(root,1234)
    def test_network_discovery_fails_closed(self):
        def result(out):return SimpleNamespace(stdout=out)
        for route,info in [("interface: utun7"," inet 10.0.0.2 netmask 0xffffff00"),("interface: en0"," inet 192.168.1.4 netmask 0x00000000"),("interface: en0"," inet 8.8.8.8 netmask 0xffffff00")]:
            with patch.object(lan.subprocess,"run",side_effect=[result(route),result(info)]):
                with self.assertRaises(ValueError):lan.private_interface()
        with patch.object(lan.subprocess,"run",side_effect=[result(" interface: en0\n"),result("\tinet 192.168.20.4 netmask 0xffffff00 broadcast 192.168.20.255\n")]):
            self.assertEqual(lan.private_interface(),("192.168.20.4",ipaddress.ip_network("192.168.20.0/24")))
    def test_defaults_and_peer_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=st.Studio(tmp)
            for name,eng in a.engines.items():
                self.assertIs(eng.configuration()["settings"]["lan_enabled"],False)
                self.assertFalse(a.engine_state(name)["lan"]["enabled"])
                self.assertFalse(a.engine_state(name)["lan"]["active"])
                self.assertIs(eng.configuration()["settings"]["lan_api_key_enabled"],True)
                self.assertIs(a.engine_state(name)["lan"]["auth_required"],True)
                with self.assertRaises(ValueError):eng.config({"lan_api_key_enabled":"no"})
                with self.assertRaises(ValueError):eng.config({"lan_enabled":"yes"})
            self.assertFalse((Path(tmp)/"lan-api").exists())
        dummy=SimpleNamespace(peers=None,network=ipaddress.ip_network("192.168.20.0/24"))
        self.assertTrue(lan.Server.allowed_peer(dummy,"192.168.20.100"))
        self.assertFalse(lan.Server.allowed_peer(dummy,"8.8.8.8"))
        self.assertFalse(lan.Server.allowed_peer(dummy,"192.168.21.100"))
        dummy.peers=frozenset(["192.168.21.100"])
        self.assertFalse(lan.Server.allowed_peer(dummy,"192.168.20.100"))
        self.assertTrue(lan.Server.allowed_peer(dummy,"192.168.21.100"))
        self.assertTrue(lan.Server.allowed_peer(dummy,"192.168.20.100",False))
        self.assertTrue(lan.Server.allowed_peer(dummy,"192.168.21.100",False))
        self.assertFalse(lan.Server.allowed_peer(dummy,"192.168.22.100",False))
        self.assertFalse(lan.Server.allowed_peer(dummy,"8.8.8.8",False))

class SamePortTests(unittest.TestCase):
    def setUp(self):
        try:self.addr,_=lan.private_interface()
        except (OSError,ValueError,lan.subprocess.SubprocessError) as exc:self.skipTest("No testable physical private LAN: "+str(exc))
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        ep,vp,mp,hp=list(dict.fromkeys(free() for _ in range(24)))[:4]
        self.port=ep;self.hp=hp;self.a=st.Studio(self.root,ep,vp,mp);self.e=self.a.engine("llama")
        self.s=st.ThreadingHTTPServer(("127.0.0.1",hp),st.Handler);self.s.app=self.a
        thread=threading.Thread(target=self.s.serve_forever,daemon=True);thread.start()
        self.addCleanup(self.a.unload);self.addCleanup(thread.join);self.addCleanup(self.s.server_close);self.addCleanup(self.s.shutdown)
        gguf(self.e.dir/"gguf"/"tiny.gguf")
        self.e.bin.parent.mkdir(exist_ok=True);self.e.bin.write_text("#!"+sys.executable+"\n"+r'''
import sys,json
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  body=json.dumps({'data':[{'id':'test-alias'}]}).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_POST(self):
  data=json.loads(self.rfile.read(int(self.headers['Content-Length'])));body=json.dumps({'payload':data,'upstream_auth':self.headers.get('Authorization')}).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
ThreadingHTTPServer(('127.0.0.1',int(sys.argv[sys.argv.index('--port')+1])),H).serve_forever()
''');self.e.bin.chmod(0o700)
    def call(self,host,port,path,body=None,headers=None,raw=False):
        c=http.client.HTTPConnection(host,port,timeout=3)
        try:
            h={"Content-Type":"application/json"};h.update(headers or {})
            c.request("GET" if body is None else "POST",path,body if raw or body is None else json.dumps(body),h)
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    def studio(self,path,body=None,token=True):
        return self.call("127.0.0.1",self.hp,path,body,{"X-Lab-Token":self.a.token if token else "bad"})
    def config(self,**kw):return self.studio("/api/config",{"engine":"llama","settings":kw})
    def load(self,**kw):return self.studio("/api/load",{"engine":"llama","settings":kw})
    def lan_call(self,path,body=None,key=None,raw=False,headers=None):
        h={} if key is None else {"Authorization":"Bearer "+key};h.update(headers or {})
        return self.call(self.addr,self.port,path,body,h,raw)
    def unavailable(self):
        with self.assertRaises(OSError):self.lan_call("/v1/models")
    def wait_ready(self):
        for _ in range(100):
            try:
                if self.call("127.0.0.1",self.port,"/v1/models")[0]==200:return
            except OSError:pass
            time.sleep(.05)
        self.fail("Model fixture not ready")
    def test_optional_lan_key_preserves_native_key_and_peer_rules(self):
        self.assertEqual(self.load(model="gguf/tiny.gguf",alias="test-alias",gpu_layers="0",port=self.port,api_key_enabled=True,lan_enabled=True)[0],200)
        self.wait_ready()
        key=self.studio("/api/lan-key",{"engine":"llama"})[1]["key"]
        native=self.e.get_key()
        self.assertNotEqual(key,native)
        self.assertEqual(self.lan_call("/v1/models")[0],401)
        self.assertEqual(self.config(lan_api_key_enabled=False)[0],200)
        self.assertFalse(self.studio("/api/status?engine=llama")[1]["lan"]["auth_required"])
        self.assertEqual(self.studio("/api/lan-key",{"engine":"llama"})[0],400)
        self.assertEqual(self.lan_call("/v1/models")[0],200)
        code,result=self.lan_call("/v1/chat/completions",{"model":"test-alias","messages":[{"role":"user","content":"Hi"}]})
        self.assertEqual(code,200);self.assertEqual(result["upstream_auth"],"Bearer "+native)
        self.assertEqual(self.lan_call("/api/state")[0],404)
        self.assertEqual(self.lan_call("/v1/models",headers={"Host":"outside.example"})[0],403)
        self.assertEqual(self.lan_call("/v1/models",headers={"Origin":"http://outside.example"})[0],403)
        # Existing peer list is checked before authentication, including with no key.
        server=self.a.lan.server;original=server.peers;network=server.network
        disallowed="192.0.2.1";server.peers=frozenset([disallowed])
        try:
            # Family on-link access survives the old explicit allowlist.
            self.assertEqual(self.lan_call("/v1/models")[0],200)
            server.network=ipaddress.ip_network("192.0.2.0/24")
            self.assertEqual(self.lan_call("/v1/models")[0],403)
        finally:server.peers=original;server.network=network
        self.assertEqual(self.config(lan_api_key_enabled=True)[0],200)
        self.assertTrue(self.studio("/api/status?engine=llama")[1]["lan"]["auth_required"])
        self.assertEqual(self.lan_call("/v1/models")[0],401)
        self.assertEqual(self.studio("/api/lan-key",{"engine":"llama"})[1]["key"],key)
        self.assertEqual(self.lan_call("/v1/models",key=key)[0],200)
    def test_same_port_auth_toggle_and_local_continuity(self):
        self.assertEqual(self.load(model="gguf/tiny.gguf",alias="test-alias",gpu_layers="0",port=self.port)[0],200)
        self.wait_ready();self.unavailable()
        self.assertEqual(self.studio("/api/lan-key",{"engine":"llama"})[0],400)
        self.assertEqual(self.config(lan_enabled=True)[0],200)
        self.assertEqual(self.studio("/api/lan-key",{"engine":"llama"},token=False)[0],403)
        key=self.studio("/api/lan-key",{"engine":"llama"})[1]["key"]
        status=self.studio("/api/status?engine=llama")[1]
        self.assertEqual(status["lan"]["endpoint"],f"http://{self.addr}:{self.port}/v1")
        self.assertTrue(status["lan"]["active"]);self.assertFalse(status["needs_restart"])
        self.assertNotIn(key,json.dumps(status))
        self.assertEqual(self.lan_call("/v1/models")[0],401)
        self.assertEqual(self.lan_call("/v1/models",key="incorrect")[0],401)
        self.assertEqual(self.lan_call("/v1/models",key=key)[0],200)
        self.assertEqual(self.lan_call("/api/state",key=key)[0],404)
        self.assertEqual(self.lan_call("/metrics",key=key)[0],404)
        self.assertEqual(self.lan_call("/v1/models",key=key,headers={"Host":"outside.example"})[0],403)
        self.assertEqual(self.lan_call("/v1/models",key=key,headers={"Origin":"http://evil.example"})[0],403)
        good={"model":"test-alias","messages":[{"role":"user","content":"Hi"}],"tools":[{"type":"function","function":{"name":"example","parameters":{"type":"object","properties":{"image_url":{"type":"string"}}}}}]}
        code,result=self.lan_call("/v1/chat/completions",good,key)
        self.assertEqual(code,200);self.assertEqual(result["payload"],good);self.assertIsNone(result["upstream_auth"])
        for bad in ({"model":"other"},{"adapter":"/etc/passwd"},{"model":"test-alias","messages":[{"content":[{"image_url":{"url":"http://127.0.0.1/private"}}]}]}):
            self.assertEqual(self.lan_call("/v1/chat/completions",bad,key)[0],400)
        self.assertEqual(self.lan_call("/v1/chat/completions",'{"model":"other","model":"test-alias"}',key,raw=True)[0],400)
        self.assertEqual(self.config(lan_enabled=False)[0],200);self.unavailable()
        self.assertEqual(self.call("127.0.0.1",self.port,"/v1/models")[0],200)
        self.assertEqual(self.studio("/api/lan-key",{"engine":"llama"})[0],400)
        self.assertFalse(self.studio("/api/status?engine=llama")[1]["lan"]["active"])
        self.assertEqual(self.config(lan_enabled=True)[0],200)
        self.assertEqual(self.lan_call("/v1/models",key=key)[0],200)
        self.assertEqual(self.studio("/api/unload",{"engine":"llama"})[0],200);self.unavailable()
        self.port=free()
        self.assertEqual(self.load(port=self.port)[0],200);self.wait_ready()
        self.assertEqual(self.lan_call("/v1/models",key=key)[0],200)
        self.assertEqual(self.studio("/api/status?engine=llama")[1]["lan"]["endpoint"],f"http://{self.addr}:{self.port}/v1")

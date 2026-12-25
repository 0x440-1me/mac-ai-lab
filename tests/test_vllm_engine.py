import json, os, socket, struct, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from vllm_engine import VLLMEngine

class VLLMContract(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.e=VLLMEngine(self.root)
        self.model=self.root/"models/library/fixture"
        self.model.mkdir(parents=True)
        (self.model/"config.json").write_text('{"model_type":"qwen3"}')
        (self.model/"model.safetensors").write_bytes(b"test fixture, not actual weights")
    def tearDown(self):
        self.e.unload()
        self.tmp.cleanup()
    def test_catalog(self):
        self.assertTrue(self.e.models(True)[0]["eligible"])
    def test_local_command_uses_fixed_binary_loopback_and_native_flags(self):
        s=self.e.validate({"model":"library/fixture","tool_call_parser":"qwen3_coder","reasoning_parser":"qwen3"})
        args=self.e.command(s)
        self.assertEqual(args[:3],[str(self.root/"bin/vllm"),"serve",str(self.model)])
        self.assertEqual(args[args.index("--host")+1],"127.0.0.1")
        self.assertEqual(args[args.index("--port")+1],"8082")
        self.assertIn("--enable-auto-tool-choice",args)
        self.assertIn("--load-format",args)
        self.assertNotIn("--trust-remote-code",args)
        self.assertNotIn("--api-key",args)
        self.assertEqual(args[args.index("--allowed-origins")+1],"[]")
        self.assertIn("--disable-fastapi-docs",args)
        self.assertIn("--no-trust-remote-code",args)
        self.assertIn("--enable-prefix-caching",args)
        s["prefix_caching"]=False
        self.assertIn("--disable-prefix-caching",self.e.command(s))
    def test_hf_id_allowlist(self):
        s=self.e.validate({"source":"hf","model":"mlx-community/Qwen3.5-35B-A3B-4bit"})
        self.assertEqual(self.e.command(s)[2],"mlx-community/Qwen3.5-35B-A3B-4bit")
        for invalid in ["http://fake.example/payload","../repo","a/b/c","a/--evil","a/test.git","a/b@main"]:
            with self.assertRaises(ValueError): self.e.validate({"source":"hf","model":invalid})
    def write_gguf(self,name,arch="qwen3",qtype=12,split=None,experts=None):
        def st(s):
            b=s.encode(); return struct.pack("<Q",len(b))+b
        meta=[st("general.architecture")+struct.pack("<I",8)+st(arch)]
        if split is not None: meta.append(st("split.count")+struct.pack("<II",4,split))
        if experts is not None: meta.append(st(arch+".expert_count")+struct.pack("<II",4,experts))
        header=b"GGUF"+struct.pack("<IQQ",3,1,len(meta))+b"".join(meta)
        header+=st("fixture.weight")+struct.pack("<IQIQ",1,32,qtype,0)
        p=self.root/"models/library"/name;p.write_bytes(header)
        return p
    def test_gguf_native_catalog_and_command(self):
        p=self.write_gguf("qwen3-Q4_K_M.gguf")
        rows=self.e.models(True); row=next(r for r in rows if r["format"]=="gguf")
        self.assertTrue(row["eligible"],row)
        self.assertEqual(row["architecture"],"qwen3")
        s=self.e.validate({"source":"gguf","model":"library/"+p.name,"tokenizer_source":"hf","tokenizer":"Qwen/Qwen3-0.6B"})
        args=self.e.command(s)
        self.assertEqual(args[2],str(p))
        self.assertEqual(args[args.index("--tokenizer")+1],"Qwen/Qwen3-0.6B")
        self.assertNotIn("--load-format",args)
        self.assertTrue(s["hf_offline"])
    def test_gguf_unsupported_sources_rejected(self):
        for name,kwargs in [("wrong.gguf",{"arch":"unknown"}),("qtype.gguf",{"qtype":19}),("shard-00001-of-00002.gguf",{}),("hidden-shard.gguf",{"split":2}),("gemma4moe.gguf",{"arch":"gemma4","experts":32}),("mmproj-test.gguf",{})]:
            p=self.write_gguf(name,**kwargs)
            s=self.e.validate({"source":"gguf","model":"library/"+p.name,"tokenizer_source":"hf","tokenizer":"Qwen/Qwen3-0.6B"})
            with self.assertRaises(ValueError): self.e.command(s)
    def test_gguf_local_tokenizer_must_match(self):
        p=self.write_gguf("qwen3.gguf")
        (self.model/"tokenizer.json").write_text("{}")
        s=self.e.validate({"source":"gguf","model":"library/"+p.name,"tokenizer_source":"local","tokenizer":"library/fixture"})
        args=self.e.command(s);self.assertEqual(args[args.index("--tokenizer")+1],str(self.model))
        (self.model/"config.json").write_text('{"model_type":"llama"}')
        with self.assertRaises(ValueError): self.e.command(s)
    def test_gguf_remote_ref_and_tokenizer_allowlists(self):
        s=self.e.validate({"source":"hf_gguf","model":"bartowski/Qwen_Qwen3-0.6B-GGUF:Q8_0","tokenizer":"Qwen/Qwen3-0.6B"})
        self.assertEqual(self.e.command(s)[2],s["model"])
        for bad in ["a/b:IQ1_S","a/b:Q4_K_M:Q8_0","a/b","https://a/b:Q8_0"]:
            with self.assertRaises(ValueError): self.e.validate({"source":"hf_gguf","model":bad})
        with self.assertRaises(ValueError): self.e.command({**s,"tokenizer":""})
    def test_no_arbitrary_flags_or_network(self):
        for data in [{"host":"0.0.0.0"},{"exec":"/bin/sh"},{"trust_remote_code":True},{"port":8787},{"port":8080},{"max_num_seqs":True},{"gpu_memory_utilization":float("nan")}]:
            with self.assertRaises(ValueError): self.e.validate(data)
    def test_escape_prevented(self):
        for bad in ["../../etc","/etc","library/../fixture","library/-danger"]:
            with self.assertRaises(ValueError): self.e.validate({"model":bad})
        with tempfile.TemporaryDirectory() as outside:
            (self.root/"models/escape").symlink_to(outside,target_is_directory=True)
            with self.assertRaises(ValueError): self.e.validate({"model":"escape"})
            (self.model/"escape.json").symlink_to(Path(outside)/"not-here")
            self.assertFalse(self.e.models(True)[0]["eligible"])
    def test_persist_settings(self):
        self.e.config({"settings":{"model":"library/fixture","port":28882,"max_model_len":4096}})
        rebuilt=VLLMEngine(self.root)
        self.assertEqual(rebuilt.settings["port"],28882)
        self.assertEqual(rebuilt.settings["max_model_len"],4096)
        self.assertEqual(rebuilt.state()["endpoint"],"http://127.0.0.1:28882/v1")
    def test_key_private_and_logs_masked(self):
        key=self.e.reveal_key()
        self.assertEqual(len(key),43)
        self.assertEqual(self.e.key_file.stat().st_mode&0o077,0)
        self.e.log.write_text("key="+key)
        self.assertNotIn(key,self.e.logs())
        self.assertNotIn(key,json.dumps(self.e.state()))
        self.assertEqual(VLLMEngine(self.root).reveal_key(),key)
        self.e.config({"api_key_enabled":False})
        self.assertEqual(self.e.reveal_key(),"")
    def test_no_other_listener_stopped(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port=s.getsockname()[1]
            binary=self.root/"bin/vllm";binary.parent.mkdir();binary.write_text("#!/bin/sh\nexit 20\n");binary.chmod(0o700)
            with self.assertRaisesRegex(ValueError,"port is already in use"):
                self.e.load({"model":"library/fixture","port":port})
            self.assertIsNone(self.e.proc)
    def test_runtime_argv_and_scoped_key(self):
        binary=self.root/"bin/vllm";binary.parent.mkdir();binary.write_text("#!/bin/sh\nexit 20\n");binary.chmod(0o700)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        class Fake:
            pid=999999
            def poll(self): return 1
        with patch.dict(os.environ, {"VLLM_CACHE_ROOT":"/outside","VLLM_CONFIG_ROOT":"/outside","VLLM_METAL_BACKEND":"mps","HF_HOME":"/outside"},clear=False), patch("vllm_engine.subprocess.Popen",return_value=Fake()) as popen:
            self.e.load({"model":"library/fixture","port":port})
            args=popen.call_args.args[0];kw=popen.call_args.kwargs
            self.assertEqual(kw["env"]["VLLM_API_KEY"],self.e.reveal_key())
            self.assertNotIn(self.e.reveal_key(),args)
            self.assertTrue(kw["start_new_session"])
            self.assertEqual(kw["env"]["VLLM_CACHE_ROOT"],str(self.root/"cache/vllm"))
            self.assertEqual(kw["env"]["VLLM_CONFIG_ROOT"],str(self.root/"config/vllm"))
            self.assertEqual(kw["env"]["HF_HOME"],str(self.root/"models/huggingface"))
            self.assertNotIn("VLLM_METAL_BACKEND",kw["env"])
            self.assertEqual(self.e.state()["status"],"failed")

if __name__=="__main__": unittest.main()

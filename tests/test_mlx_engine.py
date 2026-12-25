import json,os,socket,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mlx_engine import MLXEngine

class MLXContract(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.e=MLXEngine(self.root)
        self.model=self.root/"models/library/fixture";self.model.mkdir(parents=True)
        (self.model/"config.json").write_text('{"model_type":"qwen3"}')
        (self.model/"tokenizer.json").write_text("{}")
        (self.model/"model.safetensors").write_bytes(b"fixture only")
    def tearDown(self):
        self.e.unload();self.tmp.cleanup()
    def binary(self):
        b=self.root/"bin/mlx_lm.server";b.parent.mkdir();b.write_text("#!/bin/sh\nexit 20\n");b.chmod(0o700)
    def free_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));return s.getsockname()[1]
    def test_catalog_requires_tokenizer_config_weights(self):
        row=self.e.models(True)[0]
        self.assertTrue(row["eligible"]);self.assertEqual(row["format"],"safetensors")
        (self.model/"tokenizer.json").unlink();self.assertFalse(self.e.models(True)[0]["eligible"])
    def test_cli_contract_local(self):
        s=self.e.validate({"source":"local","model":"library/fixture","thinking":"off"})
        a=self.e.command(s)
        self.assertEqual(a[:3],[str(self.root/"bin/mlx_lm.server"),"--model",str(self.model)])
        self.assertEqual(a[a.index("--host")+1],"127.0.0.1")
        self.assertEqual(a[a.index("--port")+1],"8081")
        self.assertEqual(a[a.index("--allowed-origins")+1],"")
        self.assertEqual(a[a.index("--prompt-cache-bytes")+1],str(6*1024**3))
        self.assertEqual(json.loads(a[a.index("--chat-template-args")+1]),{"enable_thinking":False})
        self.assertNotIn("--max-kv-size",a);self.assertNotIn("--api-key",a);self.assertNotIn("--trust-remote-code",a)
        self.assertNotIn("--kv-bits",a)
    def test_quantization_requires_single_request(self):
        with self.assertRaisesRegex(ValueError,"disables batching"):self.e.validate({"kv_bits":"4"})
        s=self.e.validate({"source":"local","model":"library/fixture","kv_bits":"4","prompt_concurrency":1,"decode_concurrency":1,"kv_group_size":64})
        a=self.e.command(s)
        self.assertEqual(a[a.index("--kv-bits")+1],"4")
        self.assertEqual(a[a.index("--kv-group-size")+1],"64")
        self.assertEqual(a[a.index("--quantized-kv-start")+1],"5000")
        with self.assertRaises(ValueError):self.e.validate({"kv_group_size":96})
    def test_hf_reference(self):
        s=self.e.validate({"source":"hf","model":"mlx-community/Qwen3-4B-4bit"})
        self.assertEqual(self.e.command(s)[2],s["model"])
        self.assertTrue(s["hf_offline"])
        for bad in ("http://a/b","../b","a/b.git","a/b:Q4_K_M","a/b@main","/etc"):
            with self.assertRaises(ValueError):self.e.validate({"source":"hf","model":bad})
    def test_path_escape_and_unknown_settings(self):
        for bad in ("../etc","/etc","library/../fixture","library\\fixture"):
            with self.assertRaises(ValueError):self.e.validate({"model":bad})
        with tempfile.TemporaryDirectory() as outside:
            (self.model/"oops.txt").symlink_to(Path(outside)/"not-there")
            self.assertFalse(self.e.models(True)[0]["eligible"])
        for d in ({"host":"0.0.0.0"},{"api_key":"fake"},{"trust_remote_code":True},{"port":8787},{"temperature":float("nan")},{"top_k":True}):
            with self.assertRaises(ValueError):self.e.validate(d)
    def test_settings_persist_and_status_truthful(self):
        self.e.config({"settings":{"model":"library/fixture","port":28881,"decode_concurrency":2}})
        e2=MLXEngine(self.root)
        self.assertEqual(e2.settings["port"],28881)
        st=e2.state()
        self.assertEqual(st["endpoint"],"http://127.0.0.1:28881/v1")
        self.assertFalse(st["auth_supported"]);self.assertFalse(st["auth_enabled"])
        self.assertEqual(st["model_alias"],"default_model")
        self.assertEqual(e2.reveal_key(),"")
    def test_conflicting_listener_not_stopped(self):
        self.binary()
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));s.listen()
            with self.assertRaisesRegex(ValueError,"already in use"):
                self.e.load({"model":"library/fixture","port":s.getsockname()[1]})
            self.assertIsNone(self.e.proc)
    def test_scoped_env_and_owned_process(self):
        self.binary();port=self.free_port()
        class Fake:
            pid=999999
            def poll(self):return 1
        with patch.dict(os.environ,{"HF_HOME":"/outside","HF_TOKEN":"sensitive","MLX_CACHE_DIR":"/outside","VLLM_API_KEY":"do-not-inherit"}),patch("mlx_engine.subprocess.Popen",return_value=Fake()) as p:
            self.e.load({"model":"library/fixture","port":port})
            kw=p.call_args.kwargs
            self.assertTrue(kw["start_new_session"])
            self.assertEqual(kw["env"]["HF_HOME"],str(self.root/"models/huggingface"))
            self.assertEqual(kw["env"]["MLX_CACHE_DIR"],str(self.root/"cache/mlx"))
            self.assertNotIn("HF_TOKEN",kw["env"])
            self.assertNotIn("VLLM_API_KEY",kw["env"])
            self.assertEqual(self.e.state()["status"],"failed")

if __name__=="__main__":unittest.main()

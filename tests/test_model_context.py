"""Model-declared context fixtures, no weights, model download, or native engine."""
import json,struct,tempfile,unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gguf_catalog import card,inspect_card,declared_hf_context,local_hf_context
from llama_engine import LlamaEngine
from vllm_engine import VLLMEngine,gguf_header
from mlx_engine import MLXEngine

def st(s):
    b=s.encode();return struct.pack("<Q",len(b))+b
def kv(key,kind,data):
    return st(key)+struct.pack("<I",kind)+data
def arch(name):
    return kv("general.architecture",8,st(name))
def integer(key,value,kind=4):
    return kv(key,kind,struct.pack({4:"<I",5:"<i",10:"<Q",11:"<q",7:"<?"}[kind],value))
def header(*fields,qtype=12):
    return (b"GGUF"+struct.pack("<IQQ",3,1,len(fields))+b"".join(fields)
            +st("fixture.weight")+struct.pack("<IQIQ",1,32,qtype,0))
def row(engine,name):
    return next(r for r in engine.models(True) if r["id"]==name)

class ModelContext(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.llama=LlamaEngine(self.root);self.vllm=VLLMEngine(self.root);self.mlx=MLXEngine(self.root)
        self.dir=self.root/"models/library"
    def tearDown(self):
        self.tmp.cleanup()
    def gguf(self,name,*fields,**kw):
        p=self.dir/name;p.write_bytes(header(*fields,**kw));return p
    def test_exact_key_order_types_and_actual_model_descriptor_values(self):
        for i,(family,ctx,typ) in enumerate([("qwen3",40960,4),("qwen35",262144,10),("qwen4exp",1048576,11),("llama",8192,5)]):
            with self.subTest(family=family):
                p=self.gguf(str(i)+".gguf",integer(family+".context_length",ctx,typ),arch(family),
                            integer("unrelated.context_length",999999),integer(family+".rope.scaling.original_context_length",1024))
                self.assertEqual(inspect_card(p)[2:],(ctx,family+".context_length"))
                self.assertEqual(row(self.llama,"library/"+p.name)["context_length"],ctx)
                if family!="qwen4exp":
                    self.assertEqual(gguf_header(p,with_context=True),(family,ctx,family+".context_length"))
                    self.assertEqual(row(self.vllm,"library/"+p.name)["context_length"],ctx)
                else:
                    self.assertFalse(row(self.vllm,"library/"+p.name)["eligible"])
    def test_unknown_malformed_context_preserves_existing_eligibility(self):
        variants=[[],[integer("llama.rope.scaling.original_context_length",4096)],
                  [integer("other.context_length",32768)],
                  [integer("llama.context_length",-1,5)],
                  [integer("llama.context_length",0)],
                  [integer("llama.context_length",2**62,10)],
                  [integer("llama.context_length",True,7)],
                  [kv("llama.context_length",8,st("32768"))],
                  [integer("llama.context_length",4096),integer("llama.context_length",8192)]]
        for i,fields in enumerate(variants):
            p=self.gguf("bad"+str(i)+".gguf",arch("llama"),*fields)
            self.assertTrue(card(p)[0])
            self.assertEqual(inspect_card(p)[2:],(None,None))
            self.assertEqual(gguf_header(p,with_context=True),("llama",None,None))
        self.assertEqual(row(self.llama,"library/bad1.gguf")["context_length"],None)
    def test_wrong_typed_architecture_duplicate_makes_context_unknown(self):
        wrong=integer("general.architecture",1)
        for i,fields in enumerate([(wrong,arch("llama")),(arch("llama"),wrong)]):
            p=self.gguf("arch-"+str(i)+".gguf",*fields,integer("llama.context_length",8192))
            self.assertTrue(card(p)[0])
            self.assertEqual(inspect_card(p)[2:],(None,None))
            self.assertEqual(gguf_header(p,with_context=True),("llama",None,None))
    def test_split_first_shard_and_incomplete_set(self):
        p=self.gguf("model-00001-of-00002.gguf",arch("qwen3"),integer("qwen3.context_length",40960),integer("split.count",2))
        self.assertIsNone(row(self.llama,"library/"+p.name)["context_length"])
        self.gguf("model-00002-of-00002.gguf",arch("qwen3"),integer("split.count",2))
        first=row(self.llama,"library/"+p.name)
        self.assertTrue(first["eligible"]);self.assertEqual(first["context_length"],40960)
        self.assertFalse(any(x["id"].endswith("00002-of-00002.gguf") for x in self.llama.models(True)))
        self.assertFalse(row(self.vllm,"library/"+p.name)["eligible"])
        self.assertIsNone(row(self.vllm,"library/"+p.name)["context_length"])
    def test_truncated_after_arch_preserves_classification_but_context_unknown(self):
        p=self.dir/"partial.gguf"
        p.write_bytes(b"GGUF"+struct.pack("<IQQ",3,1,3)+arch("llama")+integer("llama.context_length",4096)+st("tokenizer") + struct.pack("<IQ",8,2**62))
        self.assertTrue(card(p)[0]);self.assertEqual(inspect_card(p)[2:],(None,None))
        self.assertFalse(row(self.vllm,"library/partial.gguf")["eligible"])
    def test_hf_direct_and_nested_text_declared_metadata(self):
        expected=(262144,"config.json.text_config.max_position_embeddings")
        cfg={"model_type":"qwen3_5","max_position_embeddings":1024,"vision_config":{"max_position_embeddings":502},
             "text_config":{"max_position_embeddings":262144,"rope_scaling":{"factor":4},"sliding_window":2048}}
        self.assertEqual(declared_hf_context(cfg),expected)
        self.assertEqual(declared_hf_context({"model_type":"gpt2","n_positions":1024}),(1024,"config.json.n_positions"))
        self.assertEqual(declared_hf_context({"max_seq_len":65536,"max_position_embeddings":32768}),(32768,"config.json.max_position_embeddings"))
        for invalid in ({"text_config":{},"max_position_embeddings":4096},{"max_position_embeddings":True},{"model_max_length":10**30},{"rope_scaling":{"factor":8,"original_max_position_embeddings":4096}},{"max_position_embeddings":"4096"}):
            self.assertEqual(declared_hf_context(invalid),(None,None))
        folder=self.dir/"hf";folder.mkdir();(folder/"config.json").write_text(json.dumps(cfg));(folder/"model.safetensors").write_bytes(b"fixture only");(folder/"tokenizer.json").write_text("{}")
        for e in (self.mlx,self.vllm):
            x=row(e,"library/hf")
            self.assertTrue(x["eligible"]);self.assertEqual((x["context_length"],x["context_source"]),expected)
    def test_hf_duplicate_keys_never_guess_context(self):
        p=self.dir/"duplicate";p.mkdir();cfg=p/"config.json"
        (p/"model.safetensors").write_bytes(b"fixture");(p/"tokenizer.json").write_text("{}")
        for data in ('{"model_type":"llama","max_position_embeddings":8192,"max_position_embeddings":262144}',
                     '{"model_type":"llama","model_type":"qwen3","max_position_embeddings":8192}',
                     '{"model_type":"qwen3","text_config":{"max_position_embeddings":4096,"max_position_embeddings":8192}}'):
            cfg.write_text(data)
            self.assertEqual(local_hf_context(p,self.dir),(None,None))
            for engine in (self.mlx,self.vllm):
                self.assertIsNone(row(engine,"library/duplicate")["context_length"])
    def test_hf_bounded_malformed_unsafe(self):
        p=self.dir/"hf";p.mkdir();cfg=p/"config.json"
        cfg.write_bytes(b"x"*(2*1024*1024+1));self.assertEqual(local_hf_context(p,self.dir),(None,None))
        cfg.write_text('{"max_position_embeddings":');self.assertEqual(local_hf_context(p,self.dir),(None,None))
        with tempfile.TemporaryDirectory() as d:
            ext=Path(d)/"config.json";ext.write_text('{"max_position_embeddings":4096}')
            cfg.unlink();cfg.symlink_to(ext)
            self.assertEqual(local_hf_context(p,self.dir),(None,None))

if __name__=="__main__": unittest.main()

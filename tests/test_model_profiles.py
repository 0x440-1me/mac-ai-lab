"""Independent model profile + hardware recommendation coverage."""
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import model_profiles as mp
import model_tuning as mt
import test_model_gateway as fixture

G=1024**3

class ProfileAPI(fixture.CatalogAPI):
    def test_isolated_profiles_and_actual_gateway_launch_settings(self):
        a="gguf/tiny.gguf";b="gguf/other.gguf"
        self.assertEqual(self.studio("/api/model-alias",{"engine":"llama","model":a,"alias":"alpha"})[0],200)
        self.assertEqual(self.studio("/api/model-alias",{"engine":"llama","model":b,"alias":"beta"})[0],200)
        self.assertEqual(self.studio("/api/model-profile",{"engine":"llama","model":a,"settings":{"ctx_size":4096,"gpu_layers":"0","temperature":0.25}})[0],200)
        self.assertEqual(self.studio("/api/model-profile",{"engine":"llama","model":b,"settings":{"ctx_size":16384,"gpu_layers":"0","temperature":0.85}})[0],200)
        for bad in ({"port":9999},{"lan_enabled":True},{"api_key_enabled":True},{"ctx_size":-1},{"mmproj":"../private.gguf"}):
            self.assertEqual(self.studio("/api/model-profile",{"engine":"llama","model":a,"settings":bad})[0],400)
        self.assertEqual(self.studio("/api/model-alias",{"engine":"llama","model":a,"alias":"alpha-renamed"})[0],200)
        fresh=mp.Profiles(self.root,"llama",self.e)
        self.assertEqual(fresh.get(a)["ctx_size"],4096)
        self.assertEqual(fresh.get(b)["ctx_size"],16384)
        self.assertEqual((self.root/"studio/llama-model-profiles.json").stat().st_mode&0o777,0o600)
        # Selecting B in ordinary Config without supplying profile keys uses B's defaults.
        self.assertEqual(self.studio("/api/config",{"engine":"llama","settings":{"model":b}})[0],200)
        cfg=self.studio("/api/config?engine=llama")[1]["settings"]
        self.assertEqual((cfg["ctx_size"],cfg["temperature"],cfg["port"]),(16384,.85,self.port))
        self.assertEqual(self.studio("/api/load",{"engine":"llama","settings":{"model_catalog_enabled":True}})[0],200)
        advertised={m["id"]:m for m in self.api("/v1/models")[1]["data"]}
        self.assertEqual(advertised["alpha-renamed"]["context_length"],4096)
        self.assertEqual(advertised["beta"]["context_length"],16384)
        self.assertEqual(advertised["beta"]["n_ctx"],16384)
        self.assertIn("declared_context_length",advertised["beta"])
        self.assertEqual(self.api("/v1/models/load",{"model":"alpha-renamed"})[0],200)
        self.assertEqual((self.e.active_settings["ctx_size"],self.e.active_settings["temperature"]),(4096,.25))
        self.assertEqual(self.api("/v1/models/unload",{"model":"alpha-renamed"})[0],200)
        self.assertEqual(self.api("/v1/models/load",{"model":"beta"})[0],200)
        self.assertEqual((self.e.active_settings["ctx_size"],self.e.active_settings["temperature"]),(16384,.85))
        self.assertEqual(self.studio("/api/model-profile",{"engine":"llama","model":b,"settings":{"ctx_size":8192}})[0],200)
        self.assertEqual(self.e.active_settings["ctx_size"],16384)
        self.assertEqual(next(m for m in self.api("/v1/models")[1]["data"] if m["id"]=="beta")["context_length"],16384)
        status=self.studio("/api/status?engine=llama")[1];self.assertTrue(status["profile_pending"]);self.assertFalse(status["needs_restart"])
        self.assertEqual(self.api("/v1/models/unload",{"model":"beta"})[0],200)
        self.assertEqual(next(m for m in self.api("/v1/models")[1]["data"] if m["id"]=="beta")["context_length"],8192)
        self.assertEqual(self.api("/v1/models/load",{"model":"beta"})[0],200)
        self.assertEqual((self.e.active_settings["ctx_size"],self.e.active_settings["temperature"]),(8192,.85))
        self.assertEqual(self.studio("/api/unload",{"engine":"llama"})[0],200)
        self.assertEqual(self.studio("/api/load",{"engine":"llama","settings":{"model_catalog_enabled":False,"model":a}})[0],200)
        self.assertEqual(self.e.active_settings["ctx_size"],4096)
        self.assertEqual(self.e.active_settings["temperature"],.25)
    def test_migration_and_remote_profile_not_exposed(self):
        a="gguf/tiny.gguf";b="gguf/other.gguf"
        self.e.config({"model":a,"ctx_size":4096,"temperature":.1})
        registry=self.a.profiles["llama"]
        # Profiles have not yet been requested from local Studio.
        self.assertEqual(registry.get(a)["ctx_size"],4096)
        self.assertEqual(registry.get(b)["ctx_size"],8192)
        self.assertEqual(registry.get(b)["temperature"],.8)
        self.assertEqual(self.studio("/api/load",{"engine":"llama","settings":{"model_catalog_enabled":True}})[0],200)
        self.assertEqual(self.api("/api/model-profile")[0],404)
        self.assertEqual(self.api("/api/model-tune")[0],404)
        self.assertEqual(self.api("/v1/models")[0],200)

class Tuning(unittest.TestCase):
    def setUp(self):
        self.host={"memory_bytes":32*G,"metal_working_set_bytes":25*G,"cpu_cores":12,"unified_memory":True}
        self.dense={"architecture":"qwen3","block_count":40,"embedding_length":5120,"attention.head_count":40,
                    "attention.head_count_kv":8,"attention.key_length":128,"attention.value_length":128}
        self.hybrid={"architecture":"qwen35","block_count":33,"embedding_length":4096,"attention.head_count":16,
                     "attention.head_count_kv":4,"attention.key_length":256,"attention.value_length":256,
                     "full_attention_interval":4,"nextn_predict_layers":1}
    def test_realistic_minmax_fits_and_excludes_oversized(self):
        a=mt.estimate("llama",{"bytes":int(2.6*G),"context_length":262144},{},self.hybrid,self.host)
        b=mt.estimate("llama",{"bytes":int(8.4*G),"context_length":40960},{},self.dense,self.host)
        c=mt.estimate("llama",{"bytes":int(33.75*G),"context_length":1048576},{},self.hybrid,self.host)
        for r,declared in ((a,262144),(b,40960)):
            self.assertTrue(r["safe"]);self.assertGreaterEqual(r["balanced_context"],512)
            self.assertLessEqual(r["estimated_max_context"],declared);self.assertEqual(r["estimated_max_context"]%256,0)
            self.assertLessEqual(r["estimated_kv_max_bytes"],r["kv_budget_bytes"])
            self.assertLessEqual(r["device_budget_bytes"],25*G*.85)
            self.assertEqual(r["max_settings"]["parallel"],1)
        self.assertFalse(c["safe"]);self.assertEqual(c["max_settings"],{});self.assertIn("no safe in-RAM",c["warnings"][0])
        self.assertLess(mt.kv_geometry(self.hybrid,2,2)["attention_layers"],33)
        self.assertEqual(mt.kv_geometry(self.dense,2,2)["kv_bytes_per_token"],204800)
        self.assertGreater(mt.kv_geometry({**self.hybrid,"nextn_predict_layers":None},2,2)["attention_layers"],10)
    def test_quant_unknown_and_sidecar_bounds(self):
        row={"bytes":int(8.4*G),"context_length":40960}
        f=mt.estimate("llama",row,{},self.dense,self.host)
        q=mt.estimate("llama",row,{"cache_type_k":"q4_0","cache_type_v":"q4_0"},self.dense,self.host)
        self.assertLess(q["geometry"]["kv_bytes_per_token"],f["geometry"]["kv_bytes_per_token"])
        self.assertFalse(mt.estimate("llama",{**row,"sidecar_bytes":20*G},{},self.dense,self.host)["safe"])
        u=mt.estimate("llama",row,{},{"architecture":"bad"},self.host)
        self.assertTrue(u["safe"]);self.assertIsNone(u["estimated_max_context"]);self.assertFalse(u["max_settings"])
        self.assertFalse(mt.estimate("llama",row,{},self.dense,{**self.host,"memory_bytes":None})["safe"])
        huge=mt.estimate("llama",row,{},self.dense,{**self.host,"memory_bytes":1024*G,"metal_working_set_bytes":850*G})
        self.assertLessEqual(huge["balanced_settings"]["fit_target"],32768)
        v=mt.estimate("vllm",row,{},self.dense,self.host);self.assertTrue(v["safe"])
        self.assertLessEqual(v["device_budget_bytes"],self.host["metal_working_set_bytes"]*v["max_settings"]["gpu_memory_utilization"])
        hybrid_near_limit=mt.estimate("mlx",{"bytes":int(13.5*G),"context_length":262144},{},self.hybrid,self.host)
        self.assertFalse(hybrid_near_limit["safe"])
        m=mt.estimate("mlx",row,{},self.dense,self.host);self.assertTrue(m["safe"])
        self.assertTrue(all("max_model_len" not in d and "ctx_size" not in d for d in (m["balanced_settings"],m["max_settings"])))
        self.assertFalse(mt.estimate("mlx",{"bytes":int(14*G),"context_length":32768},{},self.dense,self.host)["safe"])

if __name__=="__main__":unittest.main()


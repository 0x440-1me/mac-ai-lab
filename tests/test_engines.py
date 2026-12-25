import json
import subprocess
import tempfile
import unittest
from pathlib import Path
ENGINE_SCRIPT = Path(__file__).resolve().parents[1] / "engines.sh"

def asset(name, digest="sha256:"+"a"*64, domain="github.com"):
    return {"name":name, "browser_download_url":f"https://{domain}/team/project/releases/download/v1/{name}", "digest":digest}

class ReleaseResolver(unittest.TestCase):
    def resolve(self, selector, tag, assets, prerelease=False, draft=False, body=""):
        with tempfile.TemporaryDirectory() as tmp:
            metadata=Path(tmp)/"release.json"
            metadata.write_text(json.dumps({"tag_name":tag, "draft":draft, "prerelease":prerelease, "assets":assets,"body":body}))
            return subprocess.run(["bash",str(ENGINE_SCRIPT),"--resolve-asset",selector,str(metadata)],capture_output=True,text=True)
    def test_llama_mac(self):
        name="llama-b13368-bin-macos-arm64.tar.gz"
        result=self.resolve("llama","b13368",[asset(name),asset("llama-b13368-bin-macos-x64.tar.gz")],prerelease=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.splitlines()[1],name)
    def test_llama_stable_pointer(self):
        result=self.resolve("llama-pointer","v1.2.0",[asset("nightly-tag.txt")])
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.splitlines()[1],"nightly-tag.txt")
    def test_uv_arm_only(self):
        result=self.resolve("uv","0.14.0",[asset("uv-x86_64-apple-darwin.tar.gz"),asset("uv-aarch64-apple-darwin.tar.gz")])
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.splitlines()[1],"uv-aarch64-apple-darwin.tar.gz")
    def test_removed_engine_asset_rejected(self):
        result=self.resolve("ollama","v0.40.26",[asset("ollama-darwin.tgz"),asset("Ollama.dmg"),asset("Ollama-darwin.zip")])
        self.assertNotEqual(result.returncode,0)
        self.assertIn("No unique compatible Apple Silicon release asset", result.stderr)
    def test_vllm_matching_py(self):
        result=self.resolve("vllm-metal","v0.35.0",[asset("vllm_metal-0.35.0-cp313-cp313-macosx_15_0_arm64.whl"),asset("vllm_metal-0.35.0-cp312-cp312-macosx_15_0_arm64.whl")])
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("cp312-cp312",result.stdout)
    def test_vllm_core(self):
        result=self.resolve("vllm-core","v0.35.0",[asset("vllm-0.35.0+cpu-cp38-abi3-macosx_11_0_arm64.whl")])
        self.assertEqual(result.returncode,0,result.stderr)
    def test_hermes_tag(self):
        result=self.resolve("tag","v1.1.1",[])
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.strip(),"v1.1.1")
    def test_hermes_desktop_official_stable_cdn(self):
        url="https://hermes-assets.nousresearch.com/releases/tag/rc.1-v1.1.1/HermesBundled-1.1.1-mac-arm64.dmg"
        result=self.resolve("hermes-desktop","v1.1.1",[],body="| macOS Apple Silicon | [Download]("+url+") |")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.splitlines()[2],url)
    def test_hermes_desktop_reject_unofficial_cdn_and_version_mismatch(self):
        bad="https://fake.example/releases/tag/rc.1-v1.1.1/HermesBundled-1.1.1-mac-arm64.dmg"
        mismatch="https://hermes-assets.nousresearch.com/releases/tag/rc.1-v1.1.0/HermesBundled-1.1.0-mac-arm64.dmg"
        for url in [bad,mismatch]:
            self.assertNotEqual(self.resolve("hermes-desktop","v1.1.1",[],body=url).returncode,0)
    def test_wrong_architecture_rejected(self):
        self.assertNotEqual(self.resolve("llama","b10",[asset("llama-b10-bin-macos-x64.tar.gz")]).returncode,0)
    def test_non_official_domain_rejected(self):
        self.assertNotEqual(self.resolve("uv","1",[asset("uv-aarch64-apple-darwin.tar.gz",domain="example.invalid")]).returncode,0)
    def test_bad_tag_rejected(self):
        self.assertNotEqual(self.resolve("tag","../outside",[]).returncode,0)
    def test_bad_hash_rejected(self):
        self.assertNotEqual(self.resolve("uv","1",[asset("uv-aarch64-apple-darwin.tar.gz",digest="sha1:123")]).returncode,0)
    def test_ambiguous_matches_rejected(self):
        self.assertNotEqual(self.resolve("llama","b10",[asset("llama-b10-bin-macos-arm64.tar.gz"),asset("llama-b10-alternate-macos-arm64.tar.gz")]).returncode,0)
    def test_prerelease_rejected_except_nightly_pointer_target(self):
        self.assertNotEqual(self.resolve("tag","v1.1.1",[],prerelease=True).returncode,0)
        self.assertNotEqual(self.resolve("llama","v1.1.1",[asset("llama-v1.1.1-bin-macos-arm64.tar.gz")],prerelease=True).returncode,0)
    def test_draft_rejected(self):
        self.assertNotEqual(self.resolve("tag","v1.1.1",[],draft=True).returncode,0)
if __name__=="__main__":
    unittest.main()

import json
import os
import subprocess
import sys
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


class ArchiveBinaryResolver(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"extracted"
        self.root.mkdir()

    def executable(self, path):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b"fixture")
        path.chmod(0o700)
        return path

    def resolve(self,name):
        return subprocess.run(["bash",str(ENGINE_SCRIPT),"--find-binary",str(self.root),name],capture_output=True,text=True)

    def test_actual_llama_archive_layout_with_private_umask(self):
        # The official b13708 tarball has this nested executable + adjacent
        # dylib. Extracting its 0755 members under umask 077 yields 0700.
        binary=self.executable(self.root/"llama-b13708/llama-server")
        library=self.executable(binary.parent/"libllama-server-impl.dylib")
        old=subprocess.run(["find",str(self.root),"-type","f","-name","llama-server","-perm","-111","-print"],capture_output=True,text=True,check=True)
        self.assertEqual(old.stdout,"")
        result=self.resolve("llama-server")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(Path(result.stdout.strip()),binary.resolve())
        self.assertTrue(library.is_file())
        self.assertEqual(binary.stat().st_mode&0o777,0o700)

    def test_private_uv_release_binary(self):
        binary=self.executable(self.root/"uv-aarch64-apple-darwin/uv")
        result=self.resolve("uv")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(Path(result.stdout.strip()),binary.resolve())

    def test_internal_executable_symlink_resolved_and_external_refused(self):
        target=self.executable(self.root/"bin/server-real")
        link=self.root/"llama-server"
        link.symlink_to(target.relative_to(self.root))
        result=self.resolve("llama-server")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(Path(result.stdout.strip()),target.resolve())
        outside=self.executable(Path(self.tmp.name)/"outside")
        link.unlink(); link.symlink_to(outside)
        result=self.resolve("llama-server")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("outside extraction directory",result.stderr)

    def test_missing_nonexecutable_or_ambiguous_matches_refused(self):
        result=self.resolve("llama-server")
        self.assertNotEqual(result.returncode,0)
        path=self.root/"llama-server";path.write_bytes(b"not executable");path.chmod(0o600)
        self.assertNotEqual(self.resolve("llama-server").returncode,0)
        path.chmod(0o700)
        self.executable(self.root/"duplicate/llama-server")
        result=self.resolve("llama-server")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("multiple distinct",result.stderr)

class HermesUvScope(unittest.TestCase):
    def test_webapp_build_only_does_not_pass_runtime_bind_flags(self):
        source = ENGINE_SCRIPT.read_text()
        self.assertIn('"$target" webapp --build-only', source)
        self.assertNotIn('webapp --host 127.0.0.1 --port 9120 --build-only', source)

    def test_only_conflicting_preference_is_removed_and_store_preserved(self):
        scope=ENGINE_SCRIPT.with_name("hermes_env.sh")
        preserved={"UV_PYTHON_INSTALL_DIR":"/lab/python","UV_CACHE_DIR":"/lab/cache/uv",
                   "UV_TOOL_DIR":"/lab/tools","HOME":"/lab/home",
                   "HERMES_HOME":"/lab/data/hermes","HERMES_RUNTIME_DIR":"/lab/data/hermes/tools",
                   "UV_PYTHON_DOWNLOADS":"never","UV_NO_CONFIG":"1"}
        env=dict(os.environ,UV_PYTHON_PREFERENCE="only-managed",**preserved)
        test="import json,os,sys; print(json.dumps([dict(os.environ),sys.argv[1:]]))"
        result=subprocess.run(["/bin/bash",str(scope),sys.executable,"-c",test,"one with spaces","two"],env=env,capture_output=True,text=True,check=True)
        child,args=json.loads(result.stdout)
        self.assertNotIn("UV_PYTHON_PREFERENCE",child)
        self.assertEqual(args,["one with spaces","two"])
        for key,value in preserved.items(): self.assertEqual(child[key],value)
        self.assertEqual(env["UV_PYTHON_PREFERENCE"],"only-managed")

    def test_hermes_scope_propagates_upstream_failure(self):
        scope=ENGINE_SCRIPT.with_name("hermes_env.sh")
        result=subprocess.run(["/bin/bash",str(scope),"/bin/bash","-c","exit 23"],capture_output=True,text=True)
        self.assertEqual(result.returncode,23)

if __name__=="__main__":
    unittest.main()

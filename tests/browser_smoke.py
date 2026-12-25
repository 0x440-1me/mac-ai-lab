"""Optional local Chromium test, real dashboard/backend + deterministic process fixture.
Install Playwright in a separate developer env, then run python tests/browser_smoke.py.
Set CHROMIUM_PATH for an alternate browser, STUDIO_SCREENSHOTS for output directory.
No real model inference, network fetch or actual GPU measurement is involved.
"""
import sys, tempfile, struct, threading, socket, os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

SRC=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SRC))
import studio

def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0));return s.getsockname()[1]
def gguf(p,arch="llama"):
    key=b"general.architecture";val=arch.encode()
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(b"GGUF"+struct.pack("<IQQQ",3,1,1,len(key))+key+struct.pack("<IQ",8,len(val))+val)
def runner(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text("#!"+sys.executable+"\n"+r"""
import sys
from http.server import HTTPServer,BaseHTTPRequestHandler
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers()
  self.wfile.write(b"llamacpp:requests_processing 0\nllamacpp:prompt_tokens_total 0\n" if self.path=="/metrics" else b'{"status":"ok"}')
HTTPServer(("127.0.0.1",int(sys.argv[sys.argv.index("--port")+1])),H).serve_forever()
""")
    path.chmod(0o700)

shots=Path(os.environ.get("STUDIO_SCREENSHOTS",tempfile.mkdtemp(prefix="studio-browser-shots-")))
shots.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory(prefix="studio-control-fixture-") as tmp:
    app=studio.Studio(tmp,free(),free()); hp=free()
    srv=studio.ThreadingHTTPServer(("127.0.0.1",hp),studio.Handler);srv.app=app
    t=threading.Thread(target=srv.serve_forever,daemon=True);t.start()
    try:
      with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"),headless=True,args=["--no-sandbox"] if os.environ.get("STUDIO_CONTAINER_NO_SANDBOX")=="1" else [])
        p=b.new_page(viewport={"width":1440,"height":900})
        err=[];p.on("pageerror",lambda e:err.append(str(e)))
        p.goto(f"http://127.0.0.1:{hp}")
        expect(p.locator("#settingsGroups")).to_contain_text("Context tokens",timeout=10000)
        expect(p.locator("#start")).to_be_disabled()
        expect(p.locator("#engineBadge")).to_contain_text("Not installed")
        assert p.locator("#prompt").count()==0 and p.locator("#composer").count()==0
        assert p.locator("#sidebar .local-card,#sidebar #rootPath").count()==0
        assert tmp not in p.locator("#sidebar").inner_text()
        p.screenshot(path=shots/"runtime-empty-llama.png")
        # Test a local model picker and explicitly incompatible metadata, then load fake process.
        gguf(app.dir/"gguf"/"Fixture-Only.gguf")
        gguf(app.dir/"gguf"/"Fixture-mmproj.gguf","clip")
        runner(app.engines["llama"].bin)
        mlx=app.dir/"library"/"Synthetic-Safetensors";mlx.mkdir(parents=True)
        (mlx/"config.json").write_text('{"model_type":"qwen3"}')
        (mlx/"model.safetensors").write_bytes(b"fixture")
        (mlx/"tokenizer.json").write_text("{}")
        app.engines["llama"].models(True)
        p.locator("#refresh").click()
        expect(p.locator("#field-model option[value='gguf/Fixture-Only.gguf']")).to_have_count(1)
        expect(p.locator("#field-mmproj option[value='gguf/Fixture-mmproj.gguf']")).to_have_count(1)
        # Model cards rendered while a rescan is busy must recover after it.
        p.locator(".tab[data-view='models']").click()
        eligible=p.locator(".model-row").filter(has_text="Fixture-Only.gguf").locator(".model-use")
        excluded=p.locator(".model-row").filter(has_text="Fixture-mmproj.gguf").locator(".model-use")
        expect(eligible).to_be_enabled()
        expect(excluded).to_be_disabled()
        p.locator("#scanModels").click()
        expect(eligible).to_be_enabled()
        expect(excluded).to_be_disabled()
        eligible.click()
        expect(p.locator("#field-model")).to_have_value("gguf/Fixture-Only.gguf")
        p.locator("#field-ctx_size").fill("4096")
        expect(p.locator("#dirtyBadge")).to_be_visible()
        p.locator("#save").click()
        expect(p.locator("#actionTitle")).to_have_text("Configuration synced")
        p.locator("#start").click()
        expect(p.locator("#engineBadge")).to_have_text("Ready",timeout=12000)
        expect(p.locator("#metrics")).to_contain_text("4096")
        p.locator("#field-ctx_size").fill("8192")
        p.locator("#save").click()
        expect(p.locator("#actionTitle")).to_have_text("Restart required")
        expect(p.locator("#start")).to_be_disabled()
        p.screenshot(path=shots/"runtime-fixture-llama.png")
        p.locator("#stop").click()
        expect(p.locator("#engineBadge")).to_have_text("Offline",timeout=12000)
        p.locator("#start").click()
        try: expect(p.locator("#engineBadge")).to_have_text("Ready",timeout=12000)
        except AssertionError:
            print("Restart notice:",p.locator("#notice").inner_text(),flush=True);raise
        expect(p.locator("#metrics")).to_contain_text("8192")
        p.locator("#stop").click()
        expect(p.locator("#engineBadge")).to_have_text("Offline",timeout=12000)
        p.locator(".tab[data-view='models']").click()
        expect(p.locator("#modelRows")).to_contain_text("Fixture-Only.gguf")
        expect(p.locator("#modelRows")).to_contain_text("Unavailable")
        p.route("**/api/models?engine=llama&refresh=1",lambda route: route.fulfill(status=503,json={"error":"Fixture scan failed"}),times=1)
        p.locator("#scanModels").click()
        expect(p.locator("#notice")).to_contain_text("Fixture scan failed")
        expect(eligible).to_be_enabled()
        expect(excluded).to_be_disabled()
        p.locator(".tab[data-view='logs']").click()
        expect(p.locator("#logText")).to_contain_text("GET /health")
        # HF/local model settings, profile and API key reveal, no external requests.
        p.locator("[data-engine='vllm']").click()
        expect(p.locator("#engineTitle")).to_contain_text("vLLM Metal")
        p.locator(".tab[data-view='settings']").click()
        expect(p.locator("#field-source")).to_have_value("local")
        p.locator(".tab[data-view='models']").click()
        local_card=p.locator(".model-row").filter(has_text="Synthetic-Safetensors").locator(".model-use")
        expect(local_card).to_be_enabled()
        local_card.click()
        expect(p.locator("#field-model")).to_have_value("library/Synthetic-Safetensors")
        expect(p.locator("#field-model option[value='library/Synthetic-Safetensors']")).to_have_count(1)
        expect(p.locator("#field-model option[value='gguf/Fixture-Only.gguf']")).to_have_count(0)
        expect(p.locator("#field-tokenizer")).to_be_hidden()
        p.locator("#field-source").select_option("gguf")
        expect(p.locator("#field-model option[value='gguf/Fixture-Only.gguf']")).to_have_count(1)
        expect(p.locator("#field-model option[value='library/Synthetic-Safetensors']")).to_have_count(0)
        expect(p.locator("#field-tokenizer")).to_be_visible()
        p.locator("#field-source").select_option("hf")
        expect(p.locator("#field-tokenizer")).to_be_hidden()
        expect(p.locator("#field-model")).to_have_attribute("type","text")
        p.locator("#field-model").fill("mlx-community/synthetic-test")
        p.locator("#save").click()
        expect(p.locator("#actionTitle")).to_have_text("Configuration synced")
        p.reload()
        expect(p.locator("#field-ctx_size")).to_have_value("8192")
        p.locator("[data-engine='vllm']").click()
        expect(p.locator("#field-model")).to_have_value("mlx-community/synthetic-test")
        p.locator("#revealKey").click()
        expect(p.locator("#apiKey")).to_be_visible()
        p.locator("#revealKey").click()
        expect(p.locator("#apiKey")).to_be_hidden()
        p.screenshot(path=shots/"runtime-vllm.png")
        p.locator("#field-source").select_option("hf_gguf")
        expect(p.locator("#field-model")).to_have_attribute("type","text")
        expect(p.locator("#field-tokenizer")).to_be_visible()
        p.locator("#field-model").fill("bartowski/Qwen_Qwen3-30B-A3B-GGUF:IQ2_M")
        p.locator("#field-tokenizer").fill("Qwen/Qwen3-30B-A3B")
        p.locator("#save").click()
        expect(p.locator("#actionTitle")).to_have_text("Configuration synced")
        p.set_viewport_size({"width":1440,"height":1100})
        expect(p.locator("#notice")).to_be_hidden(timeout=6500)
        p.locator("#mainScroll").evaluate("(el)=>el.scrollTop=0")
        p.wait_for_timeout(300)
        p.screenshot(path=shots/"runtime-vllm-gguf.png")
        # Third runtime: MLX only, native endpoint/no auth, independent settings.
        p.locator("[data-engine='mlx']").click()
        expect(p.locator("#engineTitle")).to_have_text("MLX-LM.")
        expect(p.locator("#field-source")).to_have_value("local")
        expect(p.locator("#field-model option[value='library/Synthetic-Safetensors']")).to_have_count(1)
        expect(p.locator("#field-model option[value='gguf/Fixture-Only.gguf']")).to_have_count(0)
        p.locator("#field-model").select_option("library/Synthetic-Safetensors")
        p.locator("#field-max_tokens").fill("1024")
        p.locator("#save").click()
        expect(p.locator("#actionTitle")).to_have_text("Configuration synced")
        expect(p.locator("#metrics")).to_contain_text("Output limit")
        expect(p.locator("#metrics")).to_contain_text("1024")
        expect(p.locator("#apiAlias")).to_contain_text("no authentication")
        expect(p.locator("#keyPanel")).to_be_hidden()
        p.locator("#field-source").select_option("hf")
        expect(p.locator("#field-model")).to_have_attribute("type","text")
        p.locator("#field-model").fill("mlx-community/synthetic-test")
        p.locator("#save").click()
        expect(p.locator("#actionTitle")).to_have_text("Configuration synced")
        expect(p.locator("#notice")).to_be_hidden(timeout=6500)
        p.locator("#mainScroll").evaluate("(el)=>el.scrollTop=0")
        p.wait_for_timeout(300)
        p.screenshot(path=shots/"runtime-mlx.png")
        p.set_viewport_size({"width":390,"height":844})
        p.locator("#mobileNav").click();expect(p.locator("#sidebar")).to_be_visible()
        assert p.locator("#sidebar .local-card,#sidebar #rootPath").count()==0
        assert tmp not in p.locator("#sidebar").inner_text()
        p.screenshot(path=shots/"runtime-mobile-sidebar.png")
        p.locator("[data-engine='llama']").click()
        expect(p.locator("#engineTitle")).to_have_text("llama.cpp.")
        assert p.evaluate("document.documentElement.scrollWidth===innerWidth")
        p.screenshot(path=shots/"runtime-mobile.png")
        assert not err,err
        print("Browser QA passed: no chat; three-runtime config, GGUF sidecar picker, real process fixture, restart, metrics, logs, HF input, conditional GGUF/tokenizer, MLX catalog and config, auth distinction, key reveal, reload, mobile")
        b.close()
    finally:
      app.unload();srv.shutdown();srv.server_close();t.join()
print("Screenshots:",shots)

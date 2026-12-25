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
        gguf(app.dir/"gguf"/"Fixture-Unknown.gguf")
        gguf(app.dir/"gguf"/"Fixture-Huge.gguf")
        gguf(app.dir/"gguf"/"Fixture-mmproj.gguf","clip")
        # UI contract fixtures isolate metadata display from backend parser tests.
        declared={"Fixture-Only.gguf":65536,"Fixture-Unknown.gguf":None,
                  "Fixture-Huge.gguf":4194304,"Fixture-mmproj.gguf":8192,"Synthetic-Safetensors":32768}
        def catalog_contract(original):
            def catalog(refresh=False):
                rows=original(refresh)
                return [{**row,"context_length":declared.get(row["id"].split("/")[-1]),
                         "context_source":"fixture context metadata"} for row in rows]
            return catalog
        for runtime in app.engines.values():
            runtime.models=catalog_contract(runtime.models)
        runner(app.engines["llama"].bin)
        mlx=app.dir/"library"/"Synthetic-Safetensors";mlx.mkdir(parents=True)
        (mlx/"config.json").write_text('{"model_type":"qwen3"}')
        (mlx/"model.safetensors").write_bytes(b"fixture")
        (mlx/"tokenizer.json").write_text("{}")
        app.engines["llama"].models(True)
        # Existing catalog is fetched on initial page load. A supported card
        # must become clickable when that asynchronous request settles.
        p.reload()
        expect(p.locator("#field-model option[value='gguf/Fixture-Only.gguf']")).to_have_count(1)
        p.locator(".tab[data-view='models']").click()
        eligible=p.locator(".model-row").filter(has_text="Fixture-Only.gguf").locator("button.model-use")
        incompatible=p.locator(".model-row").filter(has_text="Fixture-mmproj.gguf").locator("button.model-use")
        expect(eligible).to_be_enabled(timeout=1800)
        expect(incompatible).to_be_disabled()
        expect(p.locator(".model-row").filter(has_text="Fixture-Only.gguf")).to_contain_text("65,536 tokens")
        expect(p.locator(".model-row").filter(has_text="Fixture-Unknown.gguf")).to_contain_text("Model-declared max: Unknown")
        # Per-model defaults edit leaves the shared API endpoint out of the form.
        unknown=p.locator(".model-row").filter(has_text="Fixture-Unknown.gguf")
        unknown.locator("button.profile-edit").click()
        expect(p.locator("#profileTitle")).to_contain_text("Model defaults")
        expect(p.locator("#field-port")).to_have_count(0)
        p.locator("#field-ctx_size").fill("2048")
        p.locator("#save").click()
        expect(unknown).to_contain_text("Saved defaults · Context 2,048 tokens")
        unknown.locator("button.profile-tune").click()
        expect(unknown.locator(".tune-preview")).to_be_visible()
        eligible.click()
        expect(p.locator("#field-model")).to_have_value("gguf/Fixture-Only.gguf")
        expect(p.locator("#modelContextHint")).to_contain_text("65,536 tokens")
        expect(p.locator("#field-ctx_size")).to_have_value("8192")
        expect(p.locator("#useModelMax")).to_be_enabled()
        p.locator("#field-parallel").fill("2")
        expect(p.locator("#modelContextHint")).to_contain_text("shared by 2 slots")
        p.locator("#useModelMax").click()
        expect(p.locator("#field-ctx_size")).to_have_value("65536")
        expect(p.locator("#field-parallel")).to_have_value("2")
        expect(p.locator("#notice")).to_contain_text("may exceed available memory")
        expect(p.locator("#dirtyBadge")).to_be_visible()
        p.locator("#field-model").select_option("gguf/Fixture-Unknown.gguf")
        expect(p.locator("#modelContextHint")).to_contain_text("Unknown")
        expect(p.locator("#useModelMax")).to_be_disabled()
        expect(p.locator("#field-ctx_size")).to_have_value("2048")
        p.locator("#field-model").evaluate("(el)=>{el.value='gguf/Fixture-mmproj.gguf';el.dispatchEvent(new Event('change',{bubbles:true}))}")
        expect(p.locator("#modelContextHint")).to_contain_text("not available")
        expect(p.locator("#useModelMax")).to_be_disabled()
        p.locator("#field-model").select_option("gguf/Fixture-Huge.gguf")
        expect(p.locator("#modelContextHint")).to_contain_text("4,194,304 tokens")
        expect(p.locator("#modelContextHint")).to_contain_text("at most 1,048,576 tokens")
        expect(p.locator("#useModelMax")).to_be_disabled()
        expect(p.locator("#field-ctx_size")).to_have_value("8192")
        p.locator("#revert").click()
        expect(p.locator("#field-ctx_size")).to_have_value("8192")
        # Rescan success: keep existing cards and rescan disabled in flight.
        p.locator(".tab[data-view='models']").click()
        route_url="**/api/models?engine=llama&refresh=1"
        busy_checks=[]
        def accept_scan(route):
            busy_checks.append(eligible.is_disabled() and p.locator("#scanModels").is_disabled())
            route.continue_()
        p.route(route_url,accept_scan,times=1)
        p.locator("#scanModels").click()
        expect(eligible).to_be_enabled(timeout=8000)
        expect(incompatible).to_be_disabled()
        assert busy_checks==[True],busy_checks
        # Failed scan keeps previous valid rows actionable and reports the
        # error; incompatible rows cannot be selected.
        def fail_scan(route):
            busy_checks.append(eligible.is_disabled() and p.locator("#scanModels").is_disabled())
            route.fulfill(status=503,content_type="application/json",body='{"error":"Fixture rescan failure"}')
        p.route(route_url,fail_scan,times=1)
        p.locator("#scanModels").click()
        expect(p.locator("#notice")).to_contain_text("Fixture rescan failure")
        expect(eligible).to_be_enabled(timeout=8000)
        expect(incompatible).to_be_disabled()
        expect(p.locator("#scanModels")).to_be_enabled()
        assert busy_checks==[True,True],busy_checks
        eligible.click()
        expect(p.locator("#field-model")).to_have_value("gguf/Fixture-Only.gguf")
        p.locator("#revert").click()
        # Switching runtimes while on Model library must expose only each
        # runtime's current selection, after its asynchronous catalog fetch.
        p.locator(".tab[data-view='models']").click()
        p.locator("[data-engine='vllm']").click()
        expect(p.locator("#engineTitle")).to_contain_text("vLLM Metal")
        hv=p.locator(".model-row").filter(has_text="Synthetic-Safetensors").locator("button.model-use")
        expect(hv).to_be_enabled(timeout=8000)
        hv.click()
        expect(p.locator("#field-source")).to_have_value("local")
        expect(p.locator("#field-model")).to_have_value("library/Synthetic-Safetensors")
        expect(p.locator("#modelContextHint")).to_contain_text("32,768 tokens")
        expect(p.locator("#field-max_model_len")).to_have_value("8192")
        expect(p.locator("#useModelMax")).to_be_enabled()
        p.locator("#useModelMax").click()
        expect(p.locator("#field-max_model_len")).to_have_value("32768")
        p.locator("#field-source").select_option("hf")
        # An HF repo string equal to a local relative ID cannot use local metadata.
        p.locator("#field-model").fill("library/Synthetic-Safetensors")
        expect(p.locator("#modelContextHint")).to_contain_text("Unknown")
        expect(p.locator("#useModelMax")).to_be_disabled()
        expect(p.locator("#field-max_model_len")).to_have_value("32768")
        p.locator("#revert").click()
        p.locator(".tab[data-view='models']").click()
        p.locator("[data-engine='mlx']").click()
        hm=p.locator(".model-row").filter(has_text="Synthetic-Safetensors").locator("button.model-use")
        expect(hm).to_be_enabled(timeout=8000)
        hm.click()
        expect(p.locator("#field-model")).to_have_value("library/Synthetic-Safetensors")
        expect(p.locator("#modelContextHint")).to_contain_text("32,768 tokens")
        expect(p.locator("#useModelMax")).to_have_count(0)
        expect(p.locator("#field-max_tokens")).to_have_value("1024")
        p.locator("#revert").click()
        p.locator(".tab[data-view='models']").click()
        p.locator("[data-engine='llama']").click()
        expect(eligible).to_be_enabled(timeout=8000)
        expect(incompatible).to_be_disabled()
        eligible.click()
        expect(p.locator("#field-model")).to_have_value("gguf/Fixture-Only.gguf")
        p.locator("#revert").click()
        print("Model use/context UI regression passed: initial fetch, rescan success and failure, busy guard, all 3 runtimes, exact max draft action, unknown/out-of-range disabled, MLX hint only.",flush=True)
        p.locator("#refresh").click()
        expect(p.locator("#field-model option[value='gguf/Fixture-Only.gguf']")).to_have_count(1)
        expect(p.locator("#field-mmproj option[value='gguf/Fixture-mmproj.gguf']")).to_have_count(1)
        p.locator("#field-model").select_option("gguf/Fixture-Only.gguf")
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
        p.locator(".tab[data-view='logs']").click()
        expect(p.locator("#logText")).to_contain_text("GET /health")
        # HF/local model settings, profile and API key reveal, no external requests.
        p.locator("[data-engine='vllm']").click()
        expect(p.locator("#engineTitle")).to_contain_text("vLLM Metal")
        p.locator(".tab[data-view='settings']").click()
        expect(p.locator("#field-source")).to_have_value("local")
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

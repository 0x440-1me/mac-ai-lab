"""Optional UI smoke: install Playwright into a developer test environment, then run
python tests/browser_smoke.py. CHROMIUM_PATH may select an available browser.
Real UI and HTTP runtime, deterministic mock inference; never loads a real model.
"""
import importlib.util,sys,tempfile,time,threading,socket,os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
src=Path(__file__).resolve().parents[1]
shots=Path(os.environ.get("STUDIO_SCREENSHOTS", tempfile.mkdtemp(prefix="studio-browser-shots-")))
shots.mkdir(parents=True,exist_ok=True)
spec=importlib.util.spec_from_file_location("fixture",src/"tests/test_studio.py")
fix=importlib.util.module_from_spec(spec);spec.loader.exec_module(fix)
with tempfile.TemporaryDirectory(prefix="studio-demo-") as tmp:
    app=fix.st.Studio(tmp,fix.free())
    hp=fix.free()
    srv=fix.st.ThreadingHTTPServer(("127.0.0.1",hp),fix.st.Handler)
    srv.app=app
    thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
    # Real UI + control plane, deterministic tiny synthetic GGUF and executable fixture, no inference.
    try:
      with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"),headless=True,args=["--no-sandbox"] if os.environ.get("STUDIO_CONTAINER_NO_SANDBOX")=="1" else [])
        p=b.new_page(viewport={"width":1440,"height":900})
        err=[]
        p.on("pageerror",lambda e:err.append(str(e)))
        p.goto(f"http://127.0.0.1:{hp}")
        expect(p.locator("#modelDir")).to_contain_text("Models:")
        p.wait_for_timeout(300)
        p.screenshot(path=shots/"studio-empty.png")
        fix.gguf(app.dir/"gguf"/"Demo chat fixture.gguf")
        fix.gguf(app.dir/"gguf"/"Vision-only fixture.gguf","clip")
        app.models(True)
        bin=app.bin; bin.parent.mkdir()
        bin.write_text("#!"+sys.executable+"\n"+'''
import sys,json,time
from http.server import HTTPServer,BaseHTTPRequestHandler
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers();self.wfile.write(b'{"status":"ok"}')
 def do_POST(self):
  payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
  self.send_response(200);self.send_header("Content-Type","text/event-stream");self.end_headers()
  demo=["This is a deterministic ","browser integration fixture.\\n\\n","The chat stream, local session persistence and model controls are connected. Actual model quality, memory usage and GPU speed still need the Mac."] 
  for chunk in demo:
   self.wfile.write(("data: "+json.dumps({"choices":[{"delta":{"content":chunk}}]})+"\\n\\n").encode());self.wfile.flush();time.sleep(.1)
  self.wfile.write(("data: "+json.dumps({"usage":{"completion_tokens":33}})+"\\n\\n").encode())
  self.wfile.write(b"data: [DONE]\\n\\n")
HTTPServer(("127.0.0.1",int(sys.argv[sys.argv.index("--port")+1])),H).serve_forever()
''')
        bin.chmod(0o700)
        p.locator("#refresh").click()
        p.wait_for_selector('option[value="gguf/Demo chat fixture.gguf"]',state="attached")
        assert p.locator('option[value="gguf/Vision-only fixture.gguf"]').is_disabled()
        p.locator("#model").select_option("gguf/Demo chat fixture.gguf")
        p.locator("#load").click()
        p.locator("#engineBadge.ready").wait_for()
        p.locator("#prompt").fill("Run the Model Studio interface integration test.")
        p.locator("#send").click()
        expect(p.locator("#metrics")).to_contain_text("33 output tokens",timeout=15000)
        expect(p.locator("#sessionCount")).to_have_text("1")
        p.wait_for_timeout(300)
        assert "deterministic" in p.locator("#messages").inner_text()
        p.screenshot(path=shots/"studio-fixture.png")
        p.reload();expect(p.locator("#messages")).to_contain_text("deterministic",timeout=10000)
        p.locator("#newChat").click();assert p.locator("#emptyState").is_visible()
        p.set_viewport_size({"width":390,"height":844})
        p.locator("#mobileChats").click();assert p.locator("#conversationRail").is_visible()
        p.locator("#sessions .session").first.click();expect(p.locator("#messages")).to_contain_text("deterministic",timeout=10000)
        p.screenshot(path=shots/"studio-mobile.png")
        p.locator("#mobileControls").click();assert p.locator("#settings").is_visible()
        p.locator("#unload").click();expect(p.locator("#engineBadge")).to_contain_text("Offline",timeout=10000)
        assert p.locator("#prompt").is_disabled()
        assert p.evaluate("document.documentElement.scrollWidth===innerWidth")
        assert not err, err
        print("Screenshots:",shots)
        print("Browser QA passed: empty, eligibility, load, streaming, 33 tokens (fixture), saved reload, new chat, mobile session/settings, unload, no overflow/page errors.")
        b.close()
    finally:
        app.unload();srv.shutdown();srv.server_close();thread.join()

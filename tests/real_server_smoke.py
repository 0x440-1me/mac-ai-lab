"""Opt-in real llama.cpp smoke test; no network, downloads, or Mac performance claims.

Reference fixture used during Linux QA: official ggml-org/llama.cpp release
b13708 (commit 237d04487, verified archive SHA256
547db3d043ef0ceaebd7cd1712b47fdb7031659474bbc95c065efc0cba1a26b3),
ggml-org-dev/stories15M/stories15M-q4_0.gguf (SHA256
66967fbece6dbe97886593fdbb73589584927e29119ec31f08090732d1861739).
Use a user-selected tiny public test GGUF, not a production benchmark.
No real vLLM/Metal fixture is bundled here; that requires native Mac validation.

Example:
    python3 tests/real_server_smoke.py --engine-dir /path/to/llama-b13708 \
       --gguf /path/to/stories15M-q4_0.gguf
"""
import argparse
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio


def free_port():
    # Caller verifies the port again during engine startup.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def json_get(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=15) as r:
        return json.load(r)


def smoke(engine_dir, gguf):
    if not (engine_dir/"llama-server").is_file():
        raise ValueError("Expected the extracted official llama-server binary bundle")
    if not gguf.is_file() or gguf.suffix.lower() != ".gguf":
        raise ValueError("Expected a local tiny GGUF fixture")
    # Everything created by the test is under a single owned temporary path.
    with tempfile.TemporaryDirectory(prefix="ribbon-real-server-qa-") as d:
        root = Path(d)
        bundle = root/"engines"/"llama"
        shutil.copytree(engine_dir, bundle, symlinks=True)
        (root/"bin").mkdir()
        (root/"bin"/"llama-server").symlink_to(bundle/"llama-server")
        model_dir = root/"models"/"gguf"
        model_dir.mkdir(parents=True)
        shutil.copyfile(gguf, model_dir/"test.gguf")
        engine_port, vllm_port = free_port(), free_port()
        while vllm_port == engine_port:
            vllm_port = free_port()
        app = studio.Studio(root, engine_port=engine_port, vllm_port=vllm_port)
        server = studio.ThreadingHTTPServer(("127.0.0.1", 0), studio.Handler)
        server.app = app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            token = json_get(base+"/api/state")["csrf"]

            def post(path, data):
                request = urllib.request.Request(
                    base+path, data=json.dumps(data).encode(),
                    headers={"Content-Type":"application/json", "X-Lab-Token":token}
                )
                with urllib.request.urlopen(request, timeout=30) as r:
                    return json.load(r)

            rows = json_get(base+"/api/models?engine=llama")["models"]
            assert len(rows) == 1 and rows[0]["eligible"], rows
            settings = {
                "model":"gguf/test.gguf", "ctx_size":512, "gpu_layers":"0",
                "threads":2, "batch_size":128, "ubatch_size":64, "parallel":1,
                "port":engine_port, "api_key_enabled":True
            }
            post("/api/config", {"engine":"llama","settings":settings})
            saved = json_get(base+"/api/config?engine=llama")["settings"]
            assert all(saved[k] == v for k,v in settings.items())
            post("/api/load", {"engine":"llama","settings":saved})
            for _ in range(120):
                status = json_get(base+"/api/status?engine=llama")
                if status["status"] == "ready":
                    break
                if status["status"] == "failed":
                    raise RuntimeError("llama-server failed to start: " + status["detail"])
                time.sleep(.25)
            else:
                raise RuntimeError("llama-server readiness timeout")
            endpoint = status["endpoint"]
            try:
                json_get(endpoint+"/models")
            except urllib.error.HTTPError as e:
                assert e.code == 401, e.code
            else:
                raise AssertionError("Unauthenticated OpenAI API request unexpectedly allowed")
            secret = post("/api/key", {"engine":"llama"})["key"]
            assert len(secret) > 16
            headers = {"Authorization":"Bearer "+secret, "Content-Type":"application/json"}
            model = json_get(endpoint+"/models", headers)["data"][0]["id"]
            req = urllib.request.Request(endpoint+"/chat/completions", data=json.dumps({
                "model": model, "messages":[{"role":"user","content":"Once upon a time, a little green frog"}],
                "temperature":0.2, "max_tokens":32, "stream":True,"stream_options":{"include_usage":True}
            }).encode(),headers=headers)
            with urllib.request.urlopen(req,timeout=45) as r:
                stream=r.read().decode()
            chunks=[json.loads(x[6:]) for x in stream.splitlines()
                    if x.startswith("data: ") and x!="data: [DONE]"]
            text="".join(c.get("delta",{}).get("content","") or ""
                         for chunk in chunks for c in chunk.get("choices",[]))
            assert text and "[DONE]" in stream
            # Runtime Studio itself is control-plane only; inference stays on the native API endpoint.
            try:
                post("/api/chat", {"engine":"llama"})
            except urllib.error.HTTPError as e:
                assert e.code == 404, e.code
            else:
                raise AssertionError("Retired chat route still exists")
            assert json_get(base+"/api/logs?engine=llama")["logs"]
            post("/api/unload",{"engine":"llama"})
            assert json_get(base+"/api/status?engine=llama")["status"] == "offline"
            print("PASS: real CPU-only catalog/config/start/HTTP 401 and authorized SSE/log/stop;",len(chunks),"SSE events; no Studio chat route.")
        finally:
            app.unload()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-dir",type=Path)
    parser.add_argument("--gguf",type=Path)
    args=parser.parse_args()
    if args.engine_dir is None or args.gguf is None:
        print("SKIP: supply --engine-dir and --gguf to run real inference. No fixture is downloaded.")
    else:
        smoke(args.engine_dir.resolve(), args.gguf.resolve())

# What was actually tested

## Runtime Studio and inference

The final dashboard is **configuration only**, with separate llama.cpp, vLLM Metal and MLX-LM engines. It has no chat pane, history store or chat relay. External clients communicate directly with a loaded engine.

An official Linux x86-64 CPU build of llama.cpp (b13708, commit `237d04487`) ran the upstream CI GGUF `ggml-org-dev/stories15M/stories15M-q4_0.gguf` (19,077,344 bytes). The tested artifacts were hash-checked and **are not bundled**. The dashboard discovered the model despite a 32,000-entry tokenizer preceding architecture metadata, applied the validated native flags and observed Ready. An authenticated API request to the **native** /v1 endpoint streamed genuine generated tokens (64 in the browser-assisted QA fixture), and unauthenticated /v1/models was rejected with HTTP 401. Actual process RSS, prompt/generation token counters and speed were visible; immediate same-port restart succeeded. This tests the serving path; the small base model is not a useful coding model or a Metal benchmark.

![Actual running llama.cpp dashboard on the small CPU fixture](model-studio.webp)

A distinct vLLM-Metal executable fixture exercised the validated command line, local Safetensors catalog, isolated state, key authentication configuration, health, metrics, log tail, separate endpoint and stop/restart behavior. Additional GGUF fixtures validated supported tensor-qtype/architecture checks, rejected shards and sidecars, and required a matching tokenizer. It does not run native vLLM-Metal or produce real inference. All figures shown in the fixture are explicitly test values.

![Active vLLM dashboard controlled by a deterministic contract fixture, not real Metal inference](vllm-contract.webp)

![Final experimental GGUF configuration view using a documented model/tokenizer example saved offline, uninstalled test environment](vllm-studio.webp)

A distinct MLX-LM contract fixture checked official v0.32.2 flag construction, local Safetensors/tokenizer filtering and HF ID validation, scoped state, actual process RSS/uptime, cache/concurrency and quantized-KV constraint enforcement. Its HTTP health response is a fixture, not genuine MLX inference or throughput. Each of the three engines was started and stopped/restarted independently; stopping one left the other two serving.

![Active MLX-LM configuration against a labelled fixture, not Metal inference](mlx-studio.webp)

The real public entry point `./install.sh --studio-only` → `./lab start` → `/api/state` → `./lab stop` was exercised on Linux, including duplicate start, immediate restart and duplicate stop. All three engine states and loopback ports were checked. All 120 current portable automated tests passed, and the optional browser smoke covered desktop/390px mobile rendering, model selection, advanced settings, save/revert, restart-required, immediate same-port restart, key reveal/hide and process logs. The portable suite covers root chooser, separately installed VS Code, native app build and runtime snapshot fixtures, installer version/asset resolution, preservation of unrelated files, ownership and safe retirement, prompted SMB connection and transfer logic with local test files, settings and path bounds, CSRF/Host checks, no-chat API enforcement, GGUF shards and sidecars, port collision avoidance, generated key privacy and serving process ownership.

The published b13708 macOS arm64 archive was separately downloaded and SHA-256 checked. Its actual nested `llama-b13708/llama-server` and neighboring dylibs were extracted under the installer’s private umask. The previous all-execute-bits finder returned no result for the resulting `0700` executable; the corrected resolver found the actual arm64 Mach-O without granting group/world permissions. Native launch is still a Mac hardware check.

The vLLM-Metal v0.35.0 [release installer](https://github.com/vllm-project/vllm-metal/blob/v0.35.0/install.sh) applies its own shipped [Torch requirements](https://github.com/vllm-project/vllm-metal/blob/v0.35.0/vllm_metal/requirements-torch.txt) over the core's older dependency. Fixtures reproduce the lone native Mac core metadata mismatch, allow only the reviewed release and pinned trio, and reject additional issues, wrong packages, changed pins or wrong platforms. The installer retains the original uv report, requires actual native package imports/MPS support, and does not mark a failed generation installed. The native imports and model inference must run on the Mac itself.

Hermes v1.1.1's [bootstrap](https://github.com/NousResearch/hermes-agent/blob/v1.1.1/setup-hermes.sh) calls its pinned uv 0.13.5 with `python find --managed-python`. A checksum-verified release of that uv reproduced the conflict with our ordinary `UV_PYTHON_PREFERENCE` environment variable. The scoped Hermes launcher removes only that conflicting preference for upstream bootstrap and runtime commands, keeping the managed Python directory, cache, tool store, and Hermes data paths; uv's own explicit managed-interpreter flag remains active. Tests verify the environment scope and upstream exit status. Existing non-Hermes engine isolation is unchanged.

## Private remote control

A real OpenSSH client connected to an isolated AsyncSSH test server using ephemeral Ed25519 host/client keys, strict pinned host-key verification, and same-port local forwarding over two loopback addresses. The forwarded dashboard returned valid status and accepted a CSRF-protected mutation. Wrong hosts, wrong ports, foreign origins, cross-site metadata, and missing CSRF tokens were rejected. Reproduce optionally with `python3 tests/ssh_forward_smoke.py` in a separate test environment with AsyncSSH 2.22.0 and OpenSSH; otherwise the lightweight forwarded-Host unit tests run without optional dependencies. The Mac and your Windows PC's actual pairing have not been exercised. The optional Mac Remote Login setup has 19 mocked consent and safety tests: default-No/noninteractive opt-out, explicit opt-in, preservation of preexisting users and policies, fresh restricted ACL-before-enable ordering, permission/PAM/CLI failures, and rollback after a failed activation. No real macOS sharing or SSH settings were modified; a fresh Mac may still require the official Sharing settings fallback.

## Not tested on hardware

We did **not** run this on the future Mac mini, enter a real SMB password, copy its real server archive, measure M5 Metal speed, or launch a signed native macOS app on Linux. Dependency compatibility, system prompts, signatures/Gatekeeper, available unified memory, and the actual archive's model compatibility must be checked on macOS. Use [the first-boot checklist](../tests/mac-acceptance.md). No throughput target or tool-calling quality is implied by a successful small-model CPU smoke test.

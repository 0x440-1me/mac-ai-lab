# What was actually tested

## Runtime Studio and inference

The final dashboard is **configuration only**, with separate llama.cpp and vLLM Metal engines. It has no chat pane, history store or chat relay. External clients communicate directly with a loaded engine.

An official Linux x86-64 CPU build of llama.cpp (b13708, commit `237d04487`) ran the upstream CI GGUF `ggml-org-dev/stories15M/stories15M-q4_0.gguf` (19,077,344 bytes). The tested artifacts were hash-checked and **are not bundled**. The dashboard discovered the model despite a 32,000-entry tokenizer preceding architecture metadata, applied the validated native flags and observed Ready. An authenticated API request to the **native** /v1 endpoint streamed genuine generated tokens (64 in the browser-assisted QA fixture), and unauthenticated /v1/models was rejected with HTTP 401. Actual process RSS, prompt/generation token counters and speed were visible; immediate same-port restart succeeded. This tests the serving path; the small base model is not a useful coding model or a Metal benchmark.

![Actual running llama.cpp dashboard on the small CPU fixture](model-studio.webp)

A distinct vLLM-Metal executable fixture exercised the validated command line, local Safetensors catalog, isolated state, key authentication configuration, health, metrics, log tail, separate endpoint and stop/restart behavior. Additional GGUF fixtures validated supported tensor-qtype/architecture checks, rejected shards and sidecars, and required a matching tokenizer. It does not run native vLLM-Metal or produce real inference. All figures shown in the fixture are explicitly test values.

![Active vLLM dashboard controlled by a deterministic contract fixture, not real Metal inference](vllm-contract.webp)

![Final experimental GGUF configuration view using synthetic example model references, uninstalled test environment](vllm-studio.webp)

The real public entry point `./install.sh --studio-only` → `./lab start` → `/api/state` → `./lab stop` was exercised on Linux, including duplicate start, immediate restart and duplicate stop. Both engine states and loopback ports were checked. All 58 portable automated tests passed, and the optional browser smoke covered desktop/390px mobile rendering, model selection, advanced settings, save/revert, restart-required, immediate same-port restart, key reveal/hide and process logs. The portable suite covers installer version/asset resolution, absence of the removed engine from new installations and preservation of legacy files, ownership and safe retirement, SMB transfer logic with local test files, settings and path bounds, CSRF/Host checks, no-chat API enforcement, GGUF shards and sidecars, port collision avoidance, generated key privacy and serving process ownership.

## Not tested on hardware

We did **not** run this on the future Mac mini, enter a real SMB password, copy its real server archive, measure M5 Metal speed, or launch a signed native macOS app on Linux. Dependency compatibility, system prompts, signatures/Gatekeeper, available unified memory, and the actual archive's model compatibility must be checked on macOS. Use [the first-boot checklist](../tests/mac-acceptance.md). No throughput target or tool-calling quality is implied by a successful small-model CPU smoke test.

# What was actually tested

## Local Studio and inference

An official Linux x86-64 CPU build of llama.cpp (b13708, commit `237d04487`) ran a real GGUF through this checkout's Python HTTP backend. The fixture was the llama.cpp project's small CI model, `ggml-org-dev/stories15M/stories15M-q4_0.gguf` (19,077,344 bytes); the tested artifacts were hash-checked and **are not bundled**. The backend discovered the architecture despite a 32,000-entry tokenizer preceding it, loaded the model, observed healthy status, streamed 32 generated tokens with a completion marker and engine-supplied timing data, saved and retrieved the conversation, and unloaded the engine. This tests the serving path; the tiny base model is not a useful coding model.

The real public entry point `./install.sh --studio-only` → `./lab start` → `/api/state` → `./lab stop` was exercised on Linux. Starting twice reused the supervisor; stopping twice left the port free. Unit and integration tests also cover storage ownership, input bounds, CSRF/Host checks, conversation persistence, rejection of obvious auxiliary models, split model validation, release selection and resumable local copy with conflicts/unsafe paths rejected.

The running browser UI was also exercised in headless Chromium. A second **real** model run streamed 64 output tokens into the visible chat, displayed measured usage/timings, reopened the saved session after reload and unloaded the engine without a page error. The timings shown in this screenshot are for the tiny CPU test fixture only.

![Real localhost Studio session with the small CPU fixture](live-chat.webp)

An additional deterministic browser fixture checked unavailable GGUFs, both desktop and mobile layouts (390×844), conversation selection, generation controls and empty/offline states. The browser test is optional and not a runtime dependency.

## Not tested on hardware

We did **not** run this on the future Mac mini, enter a real SMB password, copy its real server archive, measure M5 Metal speed, or launch a signed native macOS app on Linux. Dependency compatibility, system prompts, signatures/Gatekeeper, available unified memory, and the actual archive's model compatibility must be checked on macOS. Use [the first-boot checklist](../tests/mac-acceptance.md). No throughput target or tool-calling quality is implied by a successful small-model CPU smoke test.

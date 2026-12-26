# Ribbon AI Lab
A disposable, native Apple Silicon inference workspace. The checkout contains the software; a separate folder contains the installations, models, agent configuration, runtime settings and caches. No Homebrew, Docker, login item, or shell profile edit required.

![Runtime Studio: real llama.cpp CPU smoke-test workspace](docs/model-studio.webp)

## New Mac: clone, install, open

Use an Apple Silicon Mac, macOS 15 or newer, a normal (non-root) Terminal and internet access. This GitHub repository is public and no GitHub account or sign-in is required. If macOS prompts for Command Line Tools when you run Git, finish Apple's installer first; alternatively run `xcode-select --install`.

```sh
git clone https://github.com/0x440-1me/mac-ai-lab.git
cd mac-ai-lab
./install.sh
./lab open-app
```

The full install sets up llama.cpp, MLX-LM, native vLLM-Metal and Nous Hermes with **its native macOS Desktop app and official browser workspace**. Setup asks whether to copy your server model library. Answer `y` while on your home network, then enter the server hostname/IP, share name, relative folder and account when prompted. Enter the **SMB password only in the native macOS Terminal prompt** if requested; input is hidden. No connection defaults or password are written to this repository. No weights are downloaded from the internet unless you explicitly choose an upstream engine action that fetches one.

**Choose the AI folder.** The installer asks `AI install folder [~/AI-Lab]:` (displayed as an absolute path). Press Return for the default, or type a dedicated folder such as `/Volumes/Fast SSD/AI Lab` without surrounding quotes. Choose an empty or new folder on a mounted local APFS disk (model import uses hard links), and allow room for your model library plus runtimes. Reruns default to your previous choice; your clone remembers it in the gitignored `.ai-lab-location`. Later `./lab` commands need no export. Moving the clone preserves the pointer, not the AI files. A fresh clone can be pointed at an existing owned installation. Choosing a different path does **not** move or delete the old lab.

```sh
# Same choice without prompts; existing marked installation is reused:
./install.sh --root "/Volumes/Fast SSD/AI Lab" --noninteractive
```

`--root` takes precedence over `AI_LAB_ROOT`, then the remembered location, then `~/AI-Lab`. The environment variable alone is a temporary override and does not rewrite the pointer. `--noninteractive` skips the location and model-copy prompts; a later manual model import can still ask for credentials. Nonempty, unowned folders are refused. If a saved location disappears, reconnect the volume or explicitly select a new location.

**VS Code is separate.** Standard full setup installs the current signed Apple-silicon [Microsoft VS Code](https://code.visualstudio.com/docs/setup/mac) at `/Applications/Visual Studio Code.app`. A valid existing native/universal installation is reused without a download. The installer verifies Microsoft’s signing identity, Gatekeeper acceptance and arm64 support. It never replaces an existing bundle, installs extensions, changes PATH, or writes VS Code preferences. VS Code uses standard macOS profile locations when launched and survives AI Lab removal. If Applications is not writable, install the [Apple-silicon app](https://code.visualstudio.com/download) through Finder and rerun. Use `--no-vscode` to skip the app. Failed installs can be resumed; `./install.sh llama` installs only llama.cpp. `./install.sh --studio-only` is the offline/no-download setup; neither focused mode installs VS Code.

## Native Ribbon AI Lab app

A normal `./install.sh` compiles a native Apple Silicon **Ribbon AI Lab.app** into the AI folder you selected. It uses AppKit and the built-in WKWebView with the shared Ribbon bow-chip icon, not a browser tab or chat app. Open it with `./lab open-app`, or double-click the app in Finder. You can keep it in the Dock as a shortcut. Do not move the bundle out of your AI folder; it owns a snapshot of the dashboard runtime and opens without the Git checkout. No new `/Applications` copy, login item, privileged helper, or global shell change is needed. macOS itself may remember ordinary app/window/Dock metadata. The embedded WebKit session uses a nonpersistent data store.

The app starts or reconnects to the same verified local Studio (port 8787), refusing a different service that occupies it. Use **Studio → Stop Studio and engines…** to stop the managed services. Closing or quitting the window does **not** stop them; remote/other clients can continue using Studio. The Studio menu also has reconnect/reload and Open Logs. Exit the app and stop Studio before rebuilding after pulling an update:

```sh
./install.sh --mac-app-only   # build/refresh the app without reinstalling engines
./lab open-app
```

A matching managed bundle is reused; an upgraded bundle retains the prior managed app inside `packages/`. An unrecognized existing bundle is refused. The app is built locally with Apple's Command Line Tools and ad-hoc signed, not distributed as an Apple-notarized download. This does not disable Gatekeeper. The normal install can skip the app with `--no-mac-app`; `--studio-only` remains the no-download browser-only test path. All packaged app files stay under the disposable lab root.

## Runtime Studio (no chat interface)

Open the native app above, or use `./lab start` and open [http://127.0.0.1:8787](http://127.0.0.1:8787) in a browser. This is a **server configuration dashboard**, not a chatbot. Switch between llama.cpp, MLX-LM and vLLM Metal, choose the model and settings, then click **Start server**. The monitor displays state, actual process RSS (not total GPU/unified memory), uptime, endpoint, supported engine metrics and logs. Stop the server to free the model. Save settings independently for each engine; changed settings while running are marked **Restart required** and apply when you stop and start. Quick profiles are starting points, not performance guarantees.

- **llama.cpp** — default API `http://127.0.0.1:8080/v1`, alias `local`. GGUF catalog with shard validation and explicit auxiliary/draft/LoRA/projector options. Controls for context, GPU offload layers, threads, logical/microbatch, Flash Attention, K/V cache, memory modes, prompt caching, concurrency, RoPE, template/reasoning, speculative decoding, sampling defaults, API port/auth and diagnostics. A model's own CLI/backend limitations still apply. Built-in llama.cpp browser chat is disabled; API chat completions remain available for external clients.
- **MLX-LM** — default API `http://127.0.0.1:8081/v1`, native alias `default_model`. Select a local compatible text-model directory with Safetensors, configuration and tokenizer, or an explicit HF repository. Controls include native generation defaults, thought-template option, output limit (not a model context cap), decode/prefill concurrency, prefill step, prompt cache and KV quantization. Quantized KV requires single-request concurrency. The pinned server does not support native API-key authentication or a universal context-window launch cap, so unavailable controls are not invented. Its native process remains loopback-only; the optional LAN inference bridge is separate (authenticated by default).
- **vLLM Metal** — default API `http://127.0.0.1:8082/v1`, alias `local`. Native Apple Silicon; local MLX/Safetensors model directory or explicitly supplied Hugging Face model. The pinned v0.35.0 plugin also offers experimental text-only **single-file GGUF** mode for selected official architecture/quant families, requiring the original matching tokenizer + configuration (local folder or HF repository). Split GGUFs, unsupported quantization families, multimodal projectors and draft sidecars must not be selected in vLLM; use llama.cpp where supported. A plausible architecture match does not prove full compatibility. Context/concurrency/batching, Metal working-set memory fraction, compute dtype, prefix caching, tool/reasoning parsers, endpoint and generated key. Offline cache mode is the default; intentionally turn it off to download a model. Paged attention and backend/quantization routing depend on the installed Metal plugin; CUDA-specific switches are not provided.

The model catalog and selected settings display **model-declared maximum context** from bounded GGUF metadata or local language-model `config.json`. Unknown or remote metadata is shown as Unknown; no capacity is inferred from tokenizer limits or RoPE factors. In llama.cpp and vLLM, **Use model max** changes only the draft context to the exact declared value when the runtime accepts it. It does not automatically save, start, cap, or alter other settings. Larger context can exhaust unified memory, and llama.cpp's context is total KV capacity shared across parallel slots. MLX-LM's default reply limit is not a context cap, so its declaration is informational only.

The official vLLM-Metal v0.35.0 [Torch pins](https://github.com/vllm-project/vllm-metal/blob/v0.35.0/vllm_metal/requirements-torch.txt) intentionally override the matching core release's older Torch dependency for MPS improvements. The installer permits only that exact single metadata mismatch, verifies all three published Torch-family pins and native imports, and retains the original dependency report. Any other dependency failure stops activation. A multi-engine installation continues other requested engines after a vLLM failure, reports failure at the end, and permits a targeted retry with `./install.sh vllm`.

![Experimental vLLM GGUF configuration using a documented model/tokenizer example saved offline, no live Metal inference](docs/vllm-studio.webp)

All three native engine services and Studio bind only to loopback. Configuration rejects arbitrary extra arguments, disallowed paths, conflicting/reserved ports, and unsupported combinations such as a larger microbatch or quantized V cache with Flash Attention disabled. Arbitrary shell tools, remote-code trust, public bind, external media access settings, unauthenticated HTTP tunnels and RPC nodes are deliberately not exposed. For your own PC, the optional authenticated inference-only LAN bridge described below uses the selected engine’s same API port. An optional authenticated SSH forward is only for the existing dashboard. For llama.cpp and vLLM, optional API keys are generated and saved in owner-private files under the lab; they are never included in status or log responses. Reveal only explicitly for a trusted local client. vLLM key auth does not cover every native endpoint and MLX-LM has no native API key; never bind native listeners directly to LAN or Internet. Logs can contain model paths and request details, while optional llama prompt caches can persist prompt data locally. The dashboard itself has no conversation/history API or database. If you upgraded from an earlier dashboard, its existing lab data is not automatically erased.
**Optional LAN inference:** Under the selected runtime’s Endpoint settings, choose your API port (for example, 1234), enable **Expose to LAN**, then save/start (restart a running model if the API port itself changes). The bridge binds the Mac’s active private physical interface on that same port, while the native model remains on 127.0.0.1. Copy the LAN endpoint and explicitly reveal the separate bearer API key from the panel. The toggle is off by default; LAN requires its own generated owner-private key by default even when native key auth is off. The optional Require LAN API key setting permits keyless access from the connected on-link private subnet plus previously approved peers; keep it enabled unless your network is trusted and isolated. With the key enabled, fresh installs restrict access to the private subnet and existing installations retain their explicit trusted peer allowlist. Only the managed model alias and inference routes are exposed, never Studio/admin/metrics; requests cannot select other model/adapter paths, and media must be embedded rather than fetched from local or remote URLs. Saving the toggle off or stopping the model closes LAN access. Quitting the app window alone keeps Studio running; use Stop server or `./lab stop`. This is plain HTTP for trusted private LANs, not public hosting; do not forward this port on a router or proxy it publicly. Only one runtime may own LAN exposure at a time.


![MLX-LM configuration in a contract fixture, not real Metal inference](docs/mlx-studio.webp)

## Control from your Windows PC

Use the same Runtime Studio UI in the Ribbon AI Lab Windows viewer through a private authenticated SSH port forward. [Follow the Mac/PC pairing and fingerprint instructions](docs/remote-access.md). Full interactive installation offers an **opt-in** Remote Login step (default No). Choose Yes only if you want your Windows PC to connect, or explicitly run `./install.sh --enable-remote-login`; use `--no-remote-login` to skip. Noninteractive runs never enable SSH without the explicit flag. The optional setup checks Apple's native single-account access policy before activation and may require a native administrator prompt; if the system prevents safe setup, it leaves existing settings untouched and guides you to Sharing. It never changes firewall/router settings. Only dashboard port 8787 is forwarded; the separate opt-in inference bridge above is not part of that SSH connection.

## Hermes clients

**Hermes Desktop** — After loading a **tool-capable** instruct GGUF in Studio, launch the native Mac app using the scoped launcher (quit with Cmd+Q):

```sh
./lab hermes-desktop
```

**Hermes Webapp** — Prefer a browser? Use the official web workspace:

```sh
./lab hermes-ui
```

This launches NousResearch's official Desktop workspace in your browser, not a clone of their interface. Its default address is `http://127.0.0.1:9120`. Start it with the command so it can issue a local, one-use login. If you need to select the provider: `./lab run hermes model` → custom OpenAI-compatible → base URL `http://127.0.0.1:8080/v1` → model `local`. If the wizard requires an API key for the local engine, enter a dummy value, not a real cloud key. For heavy coding/tool sessions, Nous recommends at least 64K context. Try a smaller tool-capable quantization before increasing the context; available memory must accommodate weights **and** the KV cache. The dashboard default is intentionally smaller for ordinary serving. To use MLX-LM instead, choose its displayed endpoint (default `http://127.0.0.1:8081/v1`) and model `default_model` for a trusted local Mac client. To use vLLM instead, manually set Hermes provider base URL to the vLLM endpoint displayed in Studio (default `http://127.0.0.1:8082/v1`), model alias `local`, and its generated key. A changed API port or model alias requires corresponding client changes.

Hermes can take actions with your macOS account’s rights; a redirected home is **data organization, not a security sandbox**. Keep its UI on loopback. Use a separate macOS account for a stronger boundary. Quit the native app with Cmd+Q before using the browser gateway; run `./lab hermes-ui stop` before switching back to native if the gateway is running. Decline prompts to add a login item or updater if you want to keep the installation contained. The native app stays in the lab, not /Applications. Use the scoped launcher instead of installing it again systemwide.

## Import from the model server

Supply your own server hostname or IP address, SMB share name, folder path relative to that share (empty selects the share root), and account name at runtime. The importer never saves these fields as defaults or accepts a password parameter. If macOS requires a password, the native prompt handles it. For resumable partial copies, enter the same share and folder details on a later run. You can also import after installation:

```sh
./lab import-models --dry-run  # connect, scan, check disk space; don't copy
./lab import-models            # password prompt; read-only source, resumable local copy
# Or point to the actual library if you mounted it in Finder yourself:
./lab import-models --mounted "/Volumes/ExampleShare/Models"
```

Every regular file is preserved under `$AI_LAB_ROOT/models/library` with its relative path, including split weights, configs, tokenizers and image models. Copying does **not** convert formats or make every engine compatible. Fully copied files are SHA-256-verified. Reruns verify matching files and resume matching partials; a conflicting destination file is reported instead of replaced. No files are removed from the server. If the source contains symlinks, duplicate case-insensitive names, or special files, import stops rather than copying a wrong target. On a shared Mac, keep the source password out of shell history and optional Keychain storage. For models added by hand, put local GGUFs in `models/gguf/` and local Safetensors/tokenizer directories in `models/library/`.

## Other engines

All installed CLIs run with the lab home and isolated caches via **`./lab run`**. One model engine at a time is a good starting point on 64 GiB. For a portable local folder rather than an internet model ID:
 
| Engine | Example | Models |
| --- | --- | --- |
| llama.cpp | Load a model from Studio | GGUF (including complete supported split sets) |
| MLX-LM | Load from Studio, or `./lab run mlx_lm.server --model "/absolute/path/to/local-mlx-model" --host 127.0.0.1 --port 8081` | Supported MLX directory with tokenizer/config, not a random GGUF |
| vLLM-Metal | Load from Studio, or `./lab run vllm serve "/absolute/path/to/supported-model" --host 127.0.0.1 --port 8082` | Matched vLLM + Metal plugin; backend/model/quantization support differs from CUDA vLLM |
| Hermes | `./lab hermes-ui` or `./lab run hermes` | Agent client using one of the local inference endpoints |

The lab does not install or manage Ollama, optional LM Studio, system-wide Python or a public HTTP tunnel. Any previously installed software and model data are left untouched; archive import still preserves every source file. CLI servers started in foreground can be stopped with Ctrl+C.

## Maintain and remove

```sh
./lab status
./lab doctor
./lab hermes-ui stop         # after quitting native Hermes (Cmd+Q)
./lab stop                   # stops only this managed Studio and its three owned inference engines
./lab update llama           # stop Studio first; new isolated native generation
./lab rollback llama         # swap to the retained previous generation
./lab uninstall "$HOME/AI-Lab"
```

For a custom root give `./lab uninstall` its exact absolute path instead. Quit Hermes and other running engines first. Uninstall requires you to type the source path and moves the **entire** root to the exact dated sibling it displays. No files are erased automatically. Restore by moving it back to its original path while stopped; reclaim space by trashing only the retired directory when satisfied. The Git checkout is separate and remains untouched.

Runtime assets stay under the root: `engines/` (installations and receipts), `bin/`, `models/`, `studio/` (settings and optional generated API keys), `data/hermes/`, `home/`, `config/`, `cache/`, `logs/`, `run/`. First installation pins the official llama.cpp b13708 build whose CLI was exercised, MLX-LM v0.32.2, and vLLM-Metal v0.35.0 (its corresponding native core wheel); explicit engine updates resolve current official stable release components. Receipts record versions, artifact hashes when available, and Python freeze data; transitive dependencies are not a cross-version bit-for-bit lockfile. The previous installed generation remains available on disk. Review receipts before relying on a newly released model/backend combination.

**Outside the folder:** Apple's CLT and OS-generated logs, OS/Metal caches as managed by macOS, browser history/cookies, macOS Launch Services/GUI preferences, Keychain, crash reports, and any GitHub or file-share credentials you intentionally save may remain. The installer does not change normal shell profiles, install startup services or erase those items. The separately and explicitly enabled macOS Remote Login setting and its service access group are system-level, outside the AI Lab folder; retiring the folder does not disable SSH. To undo it, use [Remote Login Sharing settings](docs/remote-access.md#disable-or-review-remote-login) locally. Running arbitrary tools yourself with absolute output paths can of course create files elsewhere.

## Verification and references

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

[Read the actual smoke-test results](docs/verification.md) and the [Mac first-boot checklist](tests/mac-acceptance.md). The portable test suite exercises Studio APIs, validated launch settings, process ownership, GPU-independent serving contracts, model discovery/shards, and archive import safety. Real small-model CPU inference was tested directly through the native server API; simulated vLLM and MLX serving contracts are not Metal benchmarks. The target Mac, its Metal drivers, SMB password prompt and real library are separate acceptance checks. Start with one small known-compatible model and `./lab doctor`.

Upstream: [llama.cpp HTTP server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [MLX-LM](https://github.com/ml-explore/mlx-lm) · [vLLM-Metal install](https://docs.vllm.ai/projects/vllm-metal/en/stable/installation/) · [Hermes Desktop / Webapp](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/user-guide/desktop.md) · [Hermes model providers](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/integrations/providers.md).

### Installed model catalog and idle TTL

In **Endpoint & diagnostics**, enable **On-demand model catalog**, set **Idle model TTL (minutes)** (0 disables, 1–1440 minutes), and Start server. This arms the API gateway on the same selected API port without immediately allocating model weights. When **Expose to LAN** is on, the LAN interface and Mac loopback both use that same port. The LAN bearer key is required by default. The existing local authentication option continues to apply on loopback. Both listeners track inference; listing/polling model information does not keep weights loaded. Stop server closes the gateway, cancels requests, and unloads the engine; disabling LAN closes only the LAN listener.

In the **Models** tab each compatible installed model has its own editable API alias. Aliases are unique within the runtime, case-insensitive for uniqueness; use letters, digits, dot, underscore, hyphen. The first existing selected model retains its old compatible alias, such as `local`. New models receive deterministic aliases. Stop the runtime before editing aliases. The previous global alias input is hidden; the native llama.cpp/vLLM launch uses the selected installed model's alias. Native MLX's direct API still uses `default_model`; custom aliases work in managed catalog mode.

OpenAI-compatible endpoints on the configured address and port:

- GET `/v1/models` lists installed supported model aliases (no local file paths), with loaded status, configured/active serving context length and size. Model-declared training context is provided separately as \`declared_context_length\`; clients should budget against \`context_length\`, which is the actual configured serving limit, not the training maximum.
- POST `/v1/chat/completions`, `/v1/completions`, or `/v1/embeddings` accepts a listed alias as `model` and cold-loads that model. Configure client request timeouts for up to 600 seconds on first load; subsequent inference uses normal runtime speed.
- POST `/v1/models/load` with `{"model":"model-alias","ttl":120}` explicitly loads a model. TTL override is optional, 1–86400 seconds; the model retains that TTL for subsequent inference until a new override or model switch. Inference requests also accept optional `ttl` seconds.
- POST `/v1/models/unload` with `{"model":"model-alias"}` unloads only that model's weights and keeps the gateway listening. Active requests prevent model switching and unloading (HTTP 409).

Only one model is resident per runtime; on-demand loading only accepts installed verified-compatible local IDs, never arbitrary paths or network downloads. vLLM GGUF on-demand selection is limited to the selected local GGUF with an explicitly matching local tokenizer; other supported local safetensors are available. Model-specific projector/adapter/draft/template settings are retained for the configured model only; another model uses no inherited sidecars. Cold-load errors and unknown aliases leave the gateway available. Active and queued inference is accounted across both endpoints; after an uncertain upstream interruption, automatic unload pauses until Studio Stop, avoiding a potentially unsafe interruption. TTL is measured from request completion (not catalog access). The model runtime listens on a private internal loopback port; all ordinary clients use the configured gateway port. Managed mode exposes only the supported inference/catalog API; local health and metrics remain readable.

### Per-model defaults and hardware-aware Auto Tune

Each installed, compatible model has its own private, persistent defaults for its selected runtime. In Model library, **Edit defaults** opens the settings for just that model, including context, inference/sampling, batching, cache, and local sidecar choices supported by that engine. **Save defaults** changes only that profile. **Use model** fills the ordinary server configuration with that model's profile for the next manual start. Endpoint port, LAN exposure, keys, and idle TTL are shared runtime settings, not model defaults. Model aliases are separate, so renaming an alias does not lose its profile. Existing selected local model settings migrate once; other models get independent runtime defaults. A saved profile is used for both manual local start and on-demand alias loading. Edits to a running model never interrupt it and apply on its next load.

**Auto tune** on a model card reads detected Apple Silicon unified memory, the Metal recommended working set (when available), local model/shard and selected sidecar file sizes, and bounded GGUF/HF metadata to estimate a single-sequence KV budget. Review either **Balanced** or **Max estimate**, then save the draft explicitly. The estimate accounts for an OS reserve, weight/runtime overhead, KV precision and known hybrid attention geometry, clamps to model-declared and runtime limits, and refuses a conservative all-resident fit for oversized models. Unknown geometry permits only a cautious starting profile, not a max claim. Other running software, model implementations, transient allocations and paging affect actual performance; this is not a benchmark or OOM guarantee. Auto Tune does not load weights, change the API port, or apply settings without Save. MLX-LM provides cache/batching and reply-length options rather than a hard context setting, so its context figure is advisory.

vLLM GGUF on-demand profiles require an explicitly configured matching local tokenizer; the existing native manual HF-tokenizer workflow remains available separately. Remote inference clients can choose model aliases but never read or mutate these private profile records.

### Optional LAN API authentication

LAN authentication is enabled by default, independently of local loopback authentication. For a trusted isolated network, turn off **Require LAN API key** under Endpoint / Endpoint & diagnostics, then Save. New requests from devices on the active physical private LAN subnet, plus existing explicitly approved peers, can use the same API port without a bearer token. This family mode does not allow other private subnets, VPNs or public interfaces, change forwarding, or permit access to Studio/admin endpoints. Re-enabling the key restores the original authenticated peer rule. Host and foreign-Origin restrictions remain. This is plain HTTP and is not suitable for shared/untrusted networks. Re-enable the option at any time; the previously stored owner-private key is retained. The setting does not remove or change the local runtime API key.

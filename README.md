# Ribbon AI Lab
A disposable, native Apple Silicon inference workspace. The checkout contains the software; a separate folder contains the installations, models, agent configuration, conversations and caches. No Homebrew, Docker, login item, or shell profile edit required.

![Model Studio in its real empty-library state](docs/model-studio.webp)

## New Mac: clone, install, open

Use an Apple Silicon Mac, macOS 15 or newer, a normal (non-root) Terminal and an account with read access to this private repo. If macOS prompts for Command Line Tools when you run Git, finish Apple's installer first; alternatively run `xcode-select --install`. Authenticate to GitHub with your normal SSH or HTTPS credentials, **not** your file server password.

```sh
git clone https://github.com/0x440-1me/mac-ai-lab.git
cd mac-ai-lab
./install.sh
./lab start
open http://127.0.0.1:8787
```

The full install sets up llama.cpp, Ollama CLI, MLX-LM, native vLLM-Metal and Nous Hermes with **its native macOS Desktop app and official browser workspace**. Setup asks whether to copy your server model library. Answer `y` while on your home network and enter the **SMB password in macOS Terminal**. Input is hidden; don't put it in the command or this repo. No weights are downloaded from the internet unless you explicitly choose an upstream engine action that fetches one.

Use the lab's default at `~/AI-Lab` or set a different, **empty** folder outside the checkout before running any command:

```sh
export AI_LAB_ROOT="/Volumes/Fast SSD/AI-Lab"
```

Repeat that export for future terminals using a custom location. Choose a normal local APFS filesystem (the importer uses hard links) and leave enough free space for the entire archive **plus** the runtimes. Failed installs keep diagnostic files; rerunning skips successfully installed engines. `./install.sh llama` installs only llama.cpp. `./install.sh --studio-only` is the offline/no-download UI setup; it cannot answer questions by itself.

## Your two UIs

**Ribbon Model Studio** — `./lab start` → [open Studio](http://127.0.0.1:8787). Choose a local GGUF, set its context length, and click Load. Wait for **Ready** before chatting. Open a new or saved conversation, tune temperature/output length, stop a stream, inspect logs, or unload to release memory. Token and speed figures use values actually emitted by the engine. No other server or engine is stopped automatically. The API at `http://127.0.0.1:8080/v1` exists only while a model is loaded; the served model name is `local`. A base/completion GGUF may not have a usable chat or tool template. Splits must have every shard in one directory; select shard 1 only. Projectors, MTP and known non-chat GGUFs stay in the archive but are not engine choices. A GGUF being listed is not a guarantee of backend support.

**Hermes Desktop** — After loading a **tool-capable** instruct GGUF in Studio, launch the native Mac app using the scoped launcher (quit with Cmd+Q):

```sh
./lab hermes-desktop
```

**Hermes Webapp** — Prefer a browser? Use the official web workspace:

```sh
./lab hermes-ui
```

This launches NousResearch's official Desktop workspace in your browser, not a clone of their interface. Its default address is `http://127.0.0.1:9120`. Start it with the command so it can issue a local, one-use login. If you need to select the provider: `./lab run hermes model` → custom OpenAI-compatible → base URL `http://127.0.0.1:8080/v1` → model `local`. If the wizard requires an API key for the local engine, enter a dummy value, not a real cloud key. For heavy coding/tool sessions, Nous recommends at least 64K context. Try a smaller tool-capable quantization before increasing the context; available memory must accommodate weights **and** the KV cache. The Studio default is intentionally smaller for ordinary chat.

Hermes can take actions with your macOS account’s rights; a redirected home is **data organization, not a security sandbox**. Keep its UI on loopback. Use a separate macOS account for a stronger boundary. Quit the native app with Cmd+Q before using the browser gateway; run `./lab hermes-ui stop` before switching back to native if the gateway is running. Decline prompts to add a login item or updater if you want to keep the installation contained. The native app stays in the lab, not /Applications. Use the scoped launcher instead of installing it again systemwide.

## Import from the model server

Windows `X:\\ExampleVolume\Models` corresponds to the share `smb://nas.example.invalid/ExampleShare`, directory `ExampleVolume/Models`, account `example-user`. You can also import after installation:

```sh
./lab import-models --dry-run  # connect, scan, check disk space; don't copy
./lab import-models            # password prompt; read-only source, resumable local copy
# Or point to the actual library if you mounted it in Finder yourself:
./lab import-models --mounted "/Volumes/ExampleShare/ExampleVolume/Models"
```

Every regular file is preserved under `$AI_LAB_ROOT/models/library` with its relative path, including split weights, configs, tokenizers and image models. Copying does **not** convert formats or make every engine compatible. Fully copied files are SHA-256-verified. Reruns verify matching files and resume matching partials; a conflicting destination file is reported instead of replaced. No files are removed from the server. If the source contains symlinks, duplicate case-insensitive names, or special files, import stops rather than copying a wrong target. On a shared Mac, keep the source password out of shell history and optional Keychain storage. For models added by hand, put local GGUFs in `models/gguf/`.

## Other engines

All installed CLIs run with the lab home and isolated caches via **`./lab run`**. One model engine at a time is a good starting point on 64 GiB. For a portable local folder rather than an internet model ID:
 
| Engine | Example | Models |
| --- | --- | --- |
| llama.cpp | Load a model from Studio | GGUF (including complete supported split sets) |
| Ollama | `./lab run ollama serve`; another tab: `./lab run ollama list` | Ollama's managed catalog. Use an Ollama Modelfile whose FROM refers to a compatible local GGUF, then `ollama create` inside the lab. |
| MLX-LM | `./lab run mlx_lm.server --model "/absolute/path/to/local-mlx-model" --host 127.0.0.1 --port 8081` | Supported MLX directory with tokenizer/config, not a random GGUF |
| vLLM-Metal | `./lab run vllm serve "/absolute/path/to/supported-model" --host 127.0.0.1 --port 8000` | Matched vLLM + Metal plugin; backend/model/quantization support differs from CUDA vLLM |
| Hermes | `./lab hermes-ui` or `./lab run hermes` | Agent client using one of the local inference endpoints |

The lab does not install optional LM Studio, system-wide Python, an Ollama login daemon, or an HTTP tunnel. CLI servers started in foreground can be stopped with Ctrl+C.

## Maintain and remove

```sh
./lab status
./lab doctor
./lab hermes-ui stop         # after quitting native Hermes (Cmd+Q)
./lab stop                   # stops only this managed Studio and its owned llama engine
./lab update llama           # stop Studio first; new isolated native generation
./lab rollback llama         # swap to the retained previous generation
./lab uninstall "$HOME/AI-Lab"
```

For a custom root give `./lab uninstall` its exact absolute path instead. Quit Hermes and other running engines first. Uninstall requires you to type the source path and moves the **entire** root to the exact dated sibling it displays. No files are erased automatically. Restore by moving it back to its original path while stopped; reclaim space by trashing only the retired directory when satisfied. The Git checkout is separate and remains untouched.

Runtime assets stay under the root: `engines/` (installations and receipts), `bin/`, `models/`, `studio/sessions/`, `data/hermes/`, `home/`, `config/`, `cache/`, `logs/`, `run/`. Updates resolve current official stable components and record versions, hashes when available, and Python freeze data; this is not a cross-version bit-for-bit lockfile. The previous installed generation remains available on disk. Review receipts before relying on a newly released model/backend combination.

**Outside the folder:** Apple's CLT and OS-generated logs, OS/Metal caches as managed by macOS, browser history/cookies, macOS Launch Services/GUI preferences, Keychain, crash reports, and any GitHub or file-share credentials you intentionally save may remain. The installer does not change normal shell profiles, install startup services or erase those items. Running arbitrary tools yourself with absolute output paths can of course create files elsewhere.

## Verification and references

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

[Read the actual smoke-test results](docs/verification.md) and the [Mac first-boot checklist](tests/mac-acceptance.md). The portable test suite exercises Studio APIs, process ownership, streaming, model discovery/shards, saved sessions and archive import safety. Synthetic fixture output is not a model benchmark. The target Mac, its Metal drivers, SMB password prompt and real library are separate acceptance checks. Start with one small known-compatible model and `./lab doctor`.

Upstream: [llama.cpp HTTP server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [Ollama on macOS](https://docs.ollama.com/macos) · [MLX-LM](https://github.com/ml-explore/mlx-lm) · [vLLM-Metal install](https://docs.vllm.ai/projects/vllm-metal/en/stable/installation/) · [Hermes Desktop / Webapp](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/user-guide/desktop.md) · [Hermes model providers](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/integrations/providers.md).

# Juri’s editor on a Mac mini

The complete `./install.sh` includes your separate personal editor. For the editor alone:

```sh
./install.sh --lazyvim-only
~/.local/bin/nvim
```

No AI install, Homebrew, shell-profile changes or admin rights are required for the standalone path. Install Apple’s Command Line Tools once (`xcode-select --install`). Use an ordinary native arm64 terminal. After obtaining this private AI Lab checkout, the installer downloads Juri’s public editor repository anonymously over HTTPS, regardless of how you cloned AI Lab. It requires no second GitHub sign-in, SSH key or token and will not attempt an authentication prompt for that repository. The full setup also accepts `--no-lazyvim`.

## What gets installed

* The [actual Juri configuration](https://github.com/0x440-1me/juri-nvim-setup/tree/c8e023f2dcbe340796c4aa181cfe9a1504b7c761) is cloned at the reviewed revision into `~/.config/nvim` (or your existing XDG_CONFIG_HOME). Your mappings, command center, training, language extras, notebook settings, plugin specs and lockfile come from that repo, not a LazyVim starter. There is no push to the config repo.
* Two small local portability edits affect only the fresh clone: replace the broken Linux Omarchy theme symlink with a Tokyonight base and use Juri’s **existing fallback palette** if her Omarchy theme file is absent. These appear in `git diff`. No Omarchy directories or fake state files are created. Local clipboard uses the macOS default when outside tmux/SSH.
* Official arm64 Neovim 0.13.0, Tree-sitter CLI 0.27.3, ripgrep 16.0.0, fd 10.5.2, Go 1.27.5 (Keyforge builds with Go) and Node 24.24.0 LTS (Mason’s JS tooling) are checksum-verified. They live together in `~/.local/opt/juri-lazyvim`. Apple’s compiler/make and Git come from Command Line Tools. Allow roughly 1–2 GiB before extra language servers and plugins; actual use depends on the plugins you run. [Neovim downloads](https://github.com/neovim/neovim/releases), [LazyVim requirements](https://www.lazyvim.org/).
* `~/.local/bin/nvim` is a normal user-local launcher. Its child process sees those private tools; your global PATH does not change. If `nvim` selects another copy or is not found, launch with the full path above. Optional: add `~/.local/bin` to your own PATH.
* The installer runs a locked plugin restore and a headless startup check. In your terminal try `:Juri`, `:Lazy` and `:checkhealth`. If GitHub, the plugin build, or a network fetch fails, resolve it then rerun `--lazyvim-only`. A completed profile is preserved on later runs: no checkout/reset/pull, automatic config backup or plugin update is performed.
* Existing unrelated configs, launcher paths and Neovim data are **not** deleted, renamed or overwritten. Inspect or manually back up the conflicting path before retrying. Standard XDG Neovim data, state and cache directories remain outside the disposable AI lab, including plugins and tools installed by Mason. Use a separate editor when testing experimental changes. Git upstream updates should account for the two local macOS changes.

## Optional profile features

Install a Nerd Font v3+ and select it in your terminal for the custom icons. For Jupyter/Molten, use a Kitty-compatible terminal for inline images; install ImageMagick for its `magick` CLI and a current Python 3. Then set up the profile’s expected Python host before using notebooks:

```sh
python3 -m venv "${XDG_DATA_HOME:-$HOME/.local/share}/nvim/jupyter-venv"
"${XDG_DATA_HOME:-$HOME/.local/share}/nvim/jupyter-venv/bin/python" -m pip install pynvim jupyter-client ipykernel jupytext cairosvg pillow
~/.local/bin/nvim +UpdateRemotePlugins +qa
```

Python packages, notebook kernels, language SDKs, lazygit, terminal fonts and cloud AI credentials are optional and not preinstalled. A missing programming-language runtime can limit that language’s plugin. The Juri AI keymap invokes your own `juri` or `codex` CLI; it does not install or sign in to either. See `JURI_KEYBINDS.md` in the cloned profile for the existing mappings.

The picker, installer flow, no-overwrite guards, anonymous HTTPS download, and Linux-to-macOS config adaptations are covered by tests. Native plugin builds, macOS signing behavior and Metal/editor integration still require your actual Mac.

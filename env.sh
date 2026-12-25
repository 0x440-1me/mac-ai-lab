#!/bin/bash
# Source only after the installer or labctl has validated AI_LAB_ROOT.
if [ -z "${AI_LAB_ROOT:-}" ] || [ ! -f "${AI_LAB_ROOT}/.ai-lab-owned.json" ]; then
    echo "AI Lab is not initialized; use ./install.sh first." >&2
    return 1 2>/dev/null || exit 1
fi
# Isolate supported tool homes, caches, data, temp directories and managed Python.
export AI_LAB_ROOT
# Prevent the invoking terminal’s unrelated Python venv from contaminating lab processes.
unset VIRTUAL_ENV PYTHONPATH PYTHONHOME UV_PROJECT_ENVIRONMENT
export HOME="$AI_LAB_ROOT/home"
export XDG_CACHE_HOME="$AI_LAB_ROOT/cache"
export XDG_CONFIG_HOME="$AI_LAB_ROOT/config"
export XDG_DATA_HOME="$AI_LAB_ROOT/data"
export XDG_STATE_HOME="$AI_LAB_ROOT/state"
export TMPDIR="$AI_LAB_ROOT/tmp"
export UV_CACHE_DIR="$AI_LAB_ROOT/cache/uv"
export UV_PYTHON_INSTALL_DIR="$AI_LAB_ROOT/python"
export UV_TOOL_DIR="$AI_LAB_ROOT/tools"
export UV_TOOL_BIN_DIR="$AI_LAB_ROOT/bin"
export UV_UNMANAGED_INSTALL="$AI_LAB_ROOT/bin"
export UV_NO_MODIFY_PATH=1
export UV_LINK_MODE=copy
export UV_PYTHON_PREFERENCE=only-managed
export PIP_CACHE_DIR="$AI_LAB_ROOT/cache/pip"
export PIP_CONFIG_FILE=/dev/null
export PYTHONNOUSERSITE=1
export PYTHONUSERBASE="$AI_LAB_ROOT/tools/python-user"
export PYTHONPYCACHEPREFIX="$AI_LAB_ROOT/cache/pyc"
export HF_HOME="$AI_LAB_ROOT/models/huggingface"
export HF_HUB_DISABLE_TELEMETRY=1
export HF_HUB_CACHE="$HF_HOME/hub"
export HUGGINGFACE_HUB_CACHE="$HF_HUB_CACHE"
export TRANSFORMERS_CACHE="$HF_HOME/hub"
export HF_TOKEN_PATH="$HF_HOME/token"
export TORCH_HOME="$AI_LAB_ROOT/cache/torch"
export VLLM_CACHE_ROOT="$AI_LAB_ROOT/cache/vllm"
export VLLM_CONFIG_ROOT="$AI_LAB_ROOT/config/vllm"
export OLLAMA_MODELS="$AI_LAB_ROOT/models/ollama"
export OLLAMA_HOST="127.0.0.1:11434"
export OLLAMA_NO_CLOUD=1
export HERMES_HOME="$AI_LAB_ROOT/data/hermes"
export HERMES_RUNTIME_DIR="$HERMES_HOME/tools"
export npm_config_cache="$AI_LAB_ROOT/cache/npm"
export PNPM_HOME="$AI_LAB_ROOT/tools/pnpm"
export HERMES_CONFIG_PATH="$HERMES_HOME/config.yaml"
export PATH="$AI_LAB_ROOT/bin:$PATH"

"""Accept only the documented, release-specific vLLM Metal Torch override.

The Metal v0.35.0 wheel and install.sh intentionally replace the vLLM core
0.35.0 Torch pin for upstream MPS submission improvements. Keep the original
uv pip check report. Never accept a second mismatch or incomplete package.
"""
from importlib import metadata
from pathlib import Path
import platform
import re
import sys

from packaging.requirements import Requirement
from packaging.version import Version


TAG = "v0.35.0"
PINS = {
    "torch": "2.16.0.dev20261130",
    "torchvision": "0.30.0.dev20261130",
    "torchaudio": "2.11.0.dev20261130",
}
CORE_REQUIREMENT = Requirement("torch==2.14.0; platform_machine == 'ppc64le' or platform_machine == 'riscv64' or sys_platform == 'darwin'")
# The actual macOS wheel uses platform_system, while uv normalizes this
# equivalent Darwin marker into sys_platform and reorders the OR clauses.
CORE_WHEEL_REQUIREMENT = Requirement("torch==2.14.0; platform_system == 'Darwin' or platform_machine == 'ppc64le' or platform_machine == 'riscv64'")
CORE_REQUIREMENTS = (CORE_REQUIREMENT, CORE_WHEEL_REQUIREMENT)
TORCH_INDEX = "--extra-index-url https://download.pytorch.org/whl/nightly/cpu"
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def validate_override(plugin_tag, core_tag, machine, system, versions, pins_text, core_requires, check_output):
    """Verify exact release metadata and the one allowed uv incompatibility."""
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    require((plugin_tag, core_tag, machine, system) == (TAG, TAG, "arm64", "Darwin"),
            "Torch compatibility exception is not verified for these releases/platform")
    require(versions.get("vllm-metal") == "0.35.0" and versions.get("vllm") in ("0.35.0", "0.35.0+cpu"),
            "Unexpected installed vLLM core or Metal version")
    expected_lines = {TORCH_INDEX, *(name + "==" + pin for name, pin in PINS.items())}
    actual_lines = [line.strip() for line in pins_text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    require(len(actual_lines) == len(expected_lines) and set(actual_lines) == expected_lines,
            "Installed Metal wheel does not carry the reviewed release's exact Torch override")
    require(all(Version(versions.get(name, "0")).public == pin for name, pin in PINS.items()),
            "The installed Torch family does not match the Metal wheel's complete pinned trio")
    requirements = [Requirement(req) for req in core_requires]
    require(sum(req in CORE_REQUIREMENTS for req in requirements) == 1,
            "Installed vLLM metadata does not contain the reviewed core Torch pin")

    lines = [ANSI.sub("", line).strip() for line in check_output.splitlines() if ANSI.sub("", line).strip()]
    require(lines.count("Found 1 incompatibility") == 1, "uv did not report exactly one incompatibility")
    match = None
    for line in lines:
        if (line == "Found 1 incompatibility"
                or re.fullmatch(r"Using Python .+ environment at: .+", line)
                or re.fullmatch(r"Checked [0-9]+ packages? in .+", line)):
            continue
        # uv may show the marker or only its evaluated requirement.
        issue = re.fullmatch(r"The package `vllm` requires `([^`]+)`, but `([^`]+)` is installed\.?", line)
        require(match is None and issue is not None, "uv reported an additional or unrecognized dependency failure")
        match = issue
    require(match is not None, "Missing expected core Torch dependency conflict")
    requirement = Requirement(match.group(1))
    require(requirement.name == "torch" and requirement.specifier == CORE_REQUIREMENT.specifier
            and (requirement.marker is None or any(requirement.marker == req.marker for req in CORE_REQUIREMENTS))
            and Version(match.group(2)) == Version(versions["torch"]),
            "uv's incompatibility is not the reviewed vLLM Core Torch override")


def main():
    if len(sys.argv) != 4:
        raise SystemExit("Usage: vllm_dependency_check.py METAL_TAG CORE_TAG UV_REPORT")
    plugin_tag, core_tag, report = sys.argv[1:]
    try:
        versions = {name: metadata.version(name) for name in ("vllm", "vllm-metal", *PINS)}
        plugin = metadata.distribution("vllm-metal")
        pins_path = Path(plugin.locate_file("vllm_metal/requirements-torch.txt"))
        validate_override(plugin_tag, core_tag, platform.machine(), platform.system(), versions,
                          pins_path.read_text(), metadata.requires("vllm") or [], Path(report).read_text())
        # First verify that the actual native packages load; this is not a
        # model benchmark and downloads no weights. Version CLI follows.
        import torch
        import torchvision
        import torchaudio
        import mlx.core
        import vllm
        import vllm_metal
        if not torch.backends.mps.is_built():
            raise RuntimeError("Torch was not built with the expected native MPS backend")
    except Exception as exc:
        raise SystemExit(f"engine install: vLLM Metal dependency override verification failed: {exc}") from exc
    print("Verified upstream vLLM-Metal v0.35.0's intentional native Torch override; "
          "uv reported only the known core pin conflict. Torch family, MLX, vLLM and Metal plugin imported; "
          "MPS backend built. Original dependency report retained. Native model inference is not yet verified.")


if __name__ == "__main__":
    main()

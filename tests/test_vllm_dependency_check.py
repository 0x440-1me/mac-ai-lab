import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import vllm_dependency_check as check


class NativeTorchOverride(unittest.TestCase):
    def setUp(self):
        self.versions={"vllm":"0.35.0+cpu","vllm-metal":"0.35.0",**check.PINS}
        self.pins="\n".join(["# official MPS override",check.TORCH_INDEX,*[name+"=="+pin for name,pin in check.PINS.items()]])
        self.requires=[str(check.CORE_WHEEL_REQUIREMENT),
                       "torch==2.14.0+cpu; platform_machine == 'x86_64' or platform_machine == 's390x' or platform_machine == 'aarch64'",
                       "numpy>=1.24"]
        self.report=("Using Python 3.12.13 environment at: /fixture/venv\n"
                     "Checked 328 packages in 88ms\nFound 1 incompatibility\n"
                     "The package `vllm` requires `torch==2.14.0 ; platform_machine == 'ppc64le' or platform_machine == 'riscv64' or sys_platform == 'darwin'`, "
                     "but `2.16.0.dev20261130` is installed\n")

    def check(self,**kwargs):
        args=dict(plugin_tag=check.TAG,core_tag=check.TAG,system="Darwin",machine="arm64",
                  versions=self.versions,pins_text=self.pins,core_requires=self.requires,check_output=self.report)
        args.update(kwargs)
        check.validate_override(**args)

    def test_exact_live_mac_failure_is_reviewed_intentional_override(self):
        self.check()
        plain=self.report.replace(" ; platform_machine == 'ppc64le' or platform_machine == 'riscv64' or sys_platform == 'darwin'","")
        self.check(check_output=plain)
        self.check(core_requires=[str(check.CORE_REQUIREMENT)])

    def test_additional_or_unrecognized_dependency_failure_never_ignored(self):
        for report in (self.report.replace("Found 1 incompatibility","Found 2 incompatibilities")+
                       "The package `tokenizers` requires `numpy==1`, but `2` is installed\n",
                       self.report+"The package `torch` is broken or incomplete\n",
                       self.report+"error: cannot read installed metadata\n",
                       self.report.replace("`vllm` requires","`unrelated` requires"),
                       "error: uv could not inspect packages"):
            with self.subTest(report=report), self.assertRaises(ValueError):
                self.check(check_output=report)

    def test_engine_update_or_non_apple_silicon_never_allowed(self):
        for fields in ({"plugin_tag":"v0.36.0"},{"core_tag":"v0.34.0"},{"system":"Linux"},{"machine":"x86_64"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.check(**fields)

    def test_requires_all_three_exact_torch_pins_and_reviewed_wheel_metadata(self):
        for fields in (
            {"versions":dict(self.versions,torchvision="0.29.2")},
            {"versions":dict(self.versions,torch="2.16.0")},
            {"pins_text":self.pins.replace("torchaudio==2.11.0.dev20261130","torchaudio==2.11.1")},
            {"pins_text":self.pins+"\nother-package==1"},
            {"core_requires":["torch==2.13.0"]},
            {"core_requires":["torch==2.14.0; platform_system == 'Darwin'"]},
            {"versions":dict(self.versions,vllm="0.34.0")},
            {"check_output":self.report.replace("2.16.0.dev20261130","2.16.0.dev20261201")},
        ):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.check(**fields)


if __name__=="__main__":
    unittest.main()

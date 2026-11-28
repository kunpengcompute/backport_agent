# -*- coding: utf-8 -*-
"""Offline unit tests for unified scripts/deploy.sh (openEuler 24.03 SP3 & Ubuntu 24.04)."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy.sh"


def _run_deploy(
    *args: str, os_release_content: str = ""
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    with tempfile.TemporaryDirectory() as tmp:
        if os_release_content:
            os_rel = Path(tmp) / "os-release"
            os_rel.write_text(os_release_content, encoding="utf-8")
            env["BACKPORT_OS_RELEASE_FILE"] = str(os_rel)
        else:
            env["BACKPORT_OS_RELEASE_FILE"] = str(Path(tmp) / "missing-os-release")

        return subprocess.run(
            ["bash", str(DEPLOY_SCRIPT), *args],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            check=False,
        )


OPENEULER_2403_SP3 = (
    'NAME="openEuler"\n'
    'VERSION="24.03 (LTS-SP3)"\n'
    'ID="openEuler"\n'
    'VERSION_ID="24.03"\n'
    'PRETTY_NAME="openEuler 24.03 (LTS-SP3)"\n'
)

UBUNTU_2404 = (
    'PRETTY_NAME="Ubuntu 24.04.1 LTS"\n'
    'NAME="Ubuntu"\n'
    'VERSION_ID="24.04"\n'
    'ID=ubuntu\n'
    'ID_LIKE=debian\n'
)

UNSUPPORTED_OS = (
    'NAME="CentOS Linux"\n'
    'ID="centos"\n'
    'VERSION_ID="7"\n'
    'PRETTY_NAME="CentOS Linux 7"\n'
)


class TestUnifiedDeployScript(unittest.TestCase):
    def test_bash_syntax_and_help(self) -> None:
        for script in (DEPLOY_SCRIPT, REPO_ROOT / "scripts" / "install.sh"):
            proc = subprocess.run(
                ["bash", "-n", str(script)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

        help_proc = _run_deploy("--help")
        self.assertEqual(help_proc.returncode, 0, msg=help_proc.stderr)
        self.assertIn("openeuler-24.03", help_proc.stdout)
        self.assertIn("ubuntu-24.04", help_proc.stdout)

    def test_openeuler_2403_sp3_auto_and_explicit_dry_run(self) -> None:
        proc = _run_deploy("--dry-run", os_release_content=OPENEULER_2403_SP3)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("目标系统: openeuler-24.03", proc.stdout)
        self.assertIn("dnf install -y git python3 python3-pip rpm rpm-build", proc.stdout)
        self.assertIn("golang", proc.stdout)
        self.assertIn("[excel]", proc.stdout)
        self.assertIn("git-filter-repo", proc.stdout)
        self.assertIn("native/backport-core/build.sh", proc.stdout)
        self.assertIn("ln -sfn", proc.stdout)

        # Explicit alias works even without matching /etc/os-release in --dry-run
        alias_proc = _run_deploy(
            "--os", "openeuler-24.03-sp3", "--dry-run", os_release_content=UNSUPPORTED_OS
        )
        self.assertEqual(alias_proc.returncode, 0, msg=alias_proc.stderr)
        self.assertIn("dnf install -y", alias_proc.stdout)

    def test_ubuntu_2404_auto_and_explicit_dry_run(self) -> None:
        proc = _run_deploy("--dry-run", os_release_content=UBUNTU_2404)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("目标系统: ubuntu-24.04", proc.stdout)
        self.assertIn("apt-get update", proc.stdout)
        self.assertIn(
            "apt-get install -y --no-install-recommends git python3 python3-venv python3-pip dpkg ca-certificates golang-go git-filter-repo",
            proc.stdout,
        )
        self.assertIn("[excel]", proc.stdout)
        self.assertIn("native/backport-core/build.sh", proc.stdout)

        alias_proc = _run_deploy(
            "--os=ubuntu", "--dry-run", os_release_content=UNSUPPORTED_OS
        )
        self.assertEqual(alias_proc.returncode, 0, msg=alias_proc.stderr)
        self.assertIn("apt-get install -y", alias_proc.stdout)

    def test_minimal_skip_sys_pkgs_wheel_dir_and_no_link(self) -> None:
        proc = _run_deploy(
            "--os",
            "ubuntu-24.04",
            "--mode",
            "minimal",
            "--skip-sys-pkgs",
            "--wheel-dir",
            "/opt/wheels",
            "--no-link",
            "--dry-run",
            os_release_content=UBUNTU_2404,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertNotIn("apt-get", proc.stdout)
        self.assertNotIn("[excel]", proc.stdout)
        self.assertNotIn("build.sh", proc.stdout)
        self.assertNotIn("ln -sfn", proc.stdout)
        self.assertIn("--no-index --find-links /opt/wheels --no-build-isolation", proc.stdout)

    def test_pip_index_url_and_unsupported_os_rejection(self) -> None:
        mirror = _run_deploy(
            "--os",
            "openeuler",
            "--pip-index-url",
            "https://mirror.example/simple",
            "--no-native",
            "--dry-run",
            os_release_content=OPENEULER_2403_SP3,
        )
        self.assertEqual(mirror.returncode, 0, msg=mirror.stderr)
        self.assertIn("-i https://mirror.example/simple", mirror.stdout)
        self.assertNotIn("build.sh", mirror.stdout)

        # Auto-detect rejects unsupported OS
        bad_auto = _run_deploy("--dry-run", os_release_content=UNSUPPORTED_OS)
        self.assertNotEqual(bad_auto.returncode, 0)
        self.assertIn("--os openeuler-24.03", bad_auto.stderr)

        # Invalid --os value rejected
        bad_opt = _run_deploy("--os", "freebsd", "--dry-run")
        self.assertNotEqual(bad_opt.returncode, 0)
        self.assertIn("不支持的 --os", bad_opt.stderr)

        # Only one unified deploy script should exist (no per-OS custom scripts exposed)
        self.assertFalse((REPO_ROOT / "scripts" / "deploy").exists())


if __name__ == "__main__":
    unittest.main()

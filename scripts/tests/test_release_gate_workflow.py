"""Bootstrap-Rückfall von release-gate.yml: der Schritt «Skript wählen» wird ausgeführt."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release-gate.yml"


def step_script() -> str:
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.strip() == "- name: Skript wählen")
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    body = []
    for line in lines[run + 1:]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body).replace("\\\n", " ")


class BootstrapTest(unittest.TestCase):
    def run_step(self, *, main_has_script, head_ref, head_repo="o/r", event="pull_request", pr_has_script=True):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for present, rel in ((main_has_script, "scripts/ci/release-gate.py"), (pr_has_script, "pr-head/scripts/ci/release-gate.py")):
                if present:
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_text("")
            out = root / "out"
            env = {**os.environ, "EVENT": event, "HEAD_REF": head_ref, "HEAD_REPO": head_repo, "REPO": "o/r", "GITHUB_OUTPUT": str(out)}
            proc = subprocess.run(["bash", "-c", step_script()], cwd=root, env=env, capture_output=True, text=True)
            return proc, (out.read_text() if out.exists() else "")

    def test_main_script_preferred(self):
        proc, out = self.run_step(main_has_script=True, head_ref="release/1.14-int")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("script=scripts/ci/release-gate.py", out)
        self.assertIn("bootstrap=false", out)

    def test_bootstrap_for_release_branch_same_repo(self):
        proc, out = self.run_step(main_has_script=False, head_ref="release/1.14-int")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Bootstrap: Skript aus PR, nicht aus main", proc.stdout)
        self.assertIn("bootstrap=true", out)

    def test_no_bootstrap_for_fork_or_other_branch(self):
        for kwargs in (
            {"head_ref": "release/1.14-int", "head_repo": "evil/r"},
            {"head_ref": "feat/x"},
            {"head_ref": "release/1.14-int; echo"},
            {"head_ref": "release/1.14", },
            {"head_ref": "release/1.14-int", "event": "workflow_dispatch"},
        ):
            proc, _ = self.run_step(main_has_script=False, **kwargs)
            self.assertNotEqual(proc.returncode, 0, kwargs)


if __name__ == "__main__":
    unittest.main()

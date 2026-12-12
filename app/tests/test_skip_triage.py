import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "skip-triage.sh"


def skips(labels: list[str]) -> bool:
    stdin = "".join(f"{label}\n" for label in labels)
    return subprocess.run(["sh", str(SCRIPT)], input=stdin, text=True).returncode == 0


@pytest.mark.parametrize(
    "labels",
    [["wayfinder:task", "effort:go-public"], ["wayfinder:map"], ["bug", "effort:hage-web"]],
)
def test_map_issues_skip_triage(labels):
    assert skips(labels)


@pytest.mark.parametrize("labels", [[], ["bug"], ["enhancement", "needs-info"], ["my-effort:x"]])
def test_other_issues_get_triage(labels):
    assert not skips(labels)

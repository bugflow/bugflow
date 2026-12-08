"""Tests of ``bugflow standards``: it checks a binding's
``standards.toml`` against the gnomes the binding holds, and refuses a
binding that carries a file the server makes from it (ADR 013). What
the file makes is tested in the method context."""

import io
from pathlib import Path

from bugflow.apps.command.command import run
from bugflow.apps.command.standards import run_standards

PR_GNOME = """\
agent_id: pull-request
summary: What a change says about itself
policies: CM-01, ED-01, SC-02
---
Prose.
"""

STANDARDS = """\
[repository."example/handbook"]
gnomes = ["pull-request"]
leave_out = ["SC-02"]
"""


def _binding(root: Path, standards: str = STANDARDS) -> Path:
    (root / "pull-request").mkdir()
    (root / "pull-request" / "manifest.md").write_text(PR_GNOME)
    (root / "standards.toml").write_text(standards)
    return root


def _standards(binding: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = run_standards(binding, out, err)
    return status, out.getvalue(), err.getvalue()


def test_standards_the_binding_can_meet_pass(tmp_path: Path) -> None:
    assert _standards(_binding(tmp_path)) == (0, "", "")


def test_a_file_the_server_makes_is_refused_beside_them(
    tmp_path: Path,
) -> None:
    binding = _binding(tmp_path)
    (binding / "pace-layers.toml").write_text("")

    status, _, err = _standards(binding)

    assert status == 1
    assert "pace-layers.toml: the server makes it" in err


def test_standards_the_binding_cannot_meet_are_refused(tmp_path: Path) -> None:
    status, _, err = _standards(
        _binding(tmp_path, STANDARDS.replace("SC-02", "XX-01"))
    )

    assert status == 2
    assert "leaves out XX-01" in err


def test_a_binding_without_standards_is_refused(tmp_path: Path) -> None:
    status, _, err = _standards(tmp_path)

    assert status == 2
    assert "holds no standards.toml" in err


def test_the_bugflow_command_runs_it_with_or_without_check(
    tmp_path: Path,
) -> None:
    binding = _binding(tmp_path)

    assert run(["standards", str(binding)]) == 0
    assert run(["standards", str(binding), "--check"]) == 0

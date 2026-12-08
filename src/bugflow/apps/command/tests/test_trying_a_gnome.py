"""Tests of ``bugflow try``: a gnome's policies run over their cases,
with what each run got wrong printed beside the last measurement.

The gnome is written to a temporary directory and the model is a
stand-in, so these pin what the command prints, its exit status, and
which policies it picks when none is named.
"""

import io
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from bugflow.apps.command.command import run
from bugflow.apps.command.trying import (
    changed_policies,
    read_gnome,
    run_try,
)
from bugflow.review.domain.errors import JudgeUnavailableError
from bugflow.review.domain.models.doctrine import DoctrineText
from bugflow.review.domain.models.finding import Finding
from bugflow.review.domain.models.judge_assessment import JudgeAssessment
from bugflow.review.domain.models.submission import Submission

MANIFEST = """\
agent_id: pull-request
summary: What a change says about itself
policies: ED-01, ED-04, CN-01
checks: em-dash ED-04 VOICE-21
---
Prose.
"""

DOCTRINE = """\
# Voice

**VOICE-6. Marketing register.** No praise.

**VOICE-21. Em dashes.** Use a colon.

**CANON-1. Dated ruling.** State the rule, not when it was made.
"""

POLICY = """\
policy_id: ED-01
subject: description
summary: The description is plain
model_class: medium
evidence: description
quotable_name: title or description
graded: yes
quotes_code: no
clause: VOICE-6 marketing register
---
Judge VOICE-6.
=== calibration
- 2026-09-16, a-model, two runs: 1 of 1 clean, 1 of 1 seeded.
"""

CANON = """\
policy_id: CN-01
subject: scope
summary: A rule is stated without its date
model_class: large
evidence: scope/canon
quotable_name: documents
graded: no
quotes_code: no
clause: CANON-1 dated ruling
---
Judge CANON-1.
=== calibration
Not measured.
"""

CASES = {
    "ED-01/clean-01-plain.md": "title: Add the poller\nexpect:\nwhy: Plain.\n"
    "---\nThe poller posts each change.\n",
    "ED-01/seeded-01-praise.md": "title: Add a seamless poller\n"
    "expect: VOICE-6\ngrade: fail\nwhy: Praise.\n---\nA seamless poller.\n",
    "ED-04/seeded-01-dash.md": "title: Add the poller \u2014 at last\n"
    "expect: VOICE-21\nwhy: A dash.\n---\nBody.\n",
}


def write_gnome(root: Path) -> Path:
    (root / "doctrine").mkdir(parents=True)
    (root / "policies").mkdir()
    (root / "manifest.md").write_text(MANIFEST)
    (root / "doctrine" / "01-voice.md").write_text(DOCTRINE)
    (root / "policies" / "ED-01-voice.md").write_text(POLICY)
    (root / "policies" / "CN-01-dated.md").write_text(CANON)
    for path, text in CASES.items():
        (root / "cases" / path).parent.mkdir(parents=True, exist_ok=True)
        (root / "cases" / path).write_text(text)
    return root


class Judge:
    """Reports VOICE-6 on a title that holds "seamless", at the grade it
    is given."""

    def __init__(self, grade: str = "fail") -> None:
        self.grade = grade

    @property
    def model_id(self) -> str:
        return "a-model"

    @property
    def policies(self) -> tuple[str, ...]:
        return ("ED-01",)

    @property
    def fingerprint(self) -> str:
        return "f"

    def assess(
        self, submission: Submission, doctrine: DoctrineText, policy_id: str
    ) -> JudgeAssessment:
        assert "VOICE-6" in doctrine.text
        found = (
            (
                Finding(
                    policy_id=policy_id,
                    severity="fail" if self.grade == "fail" else "warn",
                    clause="VOICE-6",
                    subject="pull request",
                    message="",
                ),
            )
            if "seamless" in submission.title
            else ()
        )
        return JudgeAssessment(findings=found, model="a-model")


class Silent(Judge):
    def assess(
        self, submission: Submission, doctrine: DoctrineText, policy_id: str
    ) -> JudgeAssessment:
        raise JudgeUnavailableError("the proxy is down")


def try_it(
    gnome: Path,
    *policies: str,
    judge: Judge | None = None,
    environ: Mapping[str, str] | None = None,
    changes: tuple[str, set[str], str] | None = None,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = run_try(
        gnome,
        policies,
        environ or {},
        out=out,
        err=err,
        judge=judge,
        changes=changes,
    )
    return status, out.getvalue(), err.getvalue()


def test_a_judge_that_answers_every_case_rightly_exits_0(
    tmp_path: Path,
) -> None:
    status, printed, _ = try_it(write_gnome(tmp_path), "ED-01", judge=Judge())
    assert status == 0
    assert printed.splitlines() == [
        "ED-01: 1 clean and 1 seeded cases, 2 runs, answered by a-model",
        "  run 1: 1 of 1 clean, 1 of 1 seeded",
        "  run 2: 1 of 1 clean, 1 of 1 seeded",
        "  last recorded: - 2026-09-16, a-model, two runs: 1 of 1 clean, "
        "1 of 1 seeded.",
    ]


def test_a_wrong_grade_is_listed_with_its_case_and_run(tmp_path: Path) -> None:
    status, printed, _ = try_it(
        write_gnome(tmp_path), "ED-01", judge=Judge(grade="warn")
    )
    assert status == 1
    assert "  run 1: 1 of 1 clean, 1 of 1 seeded, 1 grade wrong" in printed
    assert "    seeded-01-praise, run 2: grade wrong, expected fail" in printed


def test_a_checked_policy_runs_its_check_without_a_model(
    tmp_path: Path,
) -> None:
    status, printed, _ = try_it(write_gnome(tmp_path), "ED-04")
    assert status == 0
    assert printed.splitlines()[0] == (
        "ED-04: 0 clean and 1 seeded cases, 1 run, answered by the "
        "em-dash check"
    )


def test_a_policy_no_pull_request_judge_answers_is_not_tried(
    tmp_path: Path,
) -> None:
    status, printed, _ = try_it(write_gnome(tmp_path), "CN-01", judge=Judge())
    assert status == 0
    assert printed == "CN-01: not tried: no pull request judge answers it\n"


def test_a_policy_the_gnome_does_not_hold_is_refused(tmp_path: Path) -> None:
    status, _, err = try_it(write_gnome(tmp_path), "ED-09", judge=Judge())
    assert status == 2
    assert "ED-09 not among the policies of pull-request" in err


def test_a_judged_policy_needs_a_key(tmp_path: Path) -> None:
    status, _, err = try_it(write_gnome(tmp_path), "ED-01")
    assert status == 2
    assert "LITELLM_MASTER_KEY not set" in err


def test_a_judge_that_does_not_answer_exits_2(tmp_path: Path) -> None:
    status, _, err = try_it(write_gnome(tmp_path), "ED-01", judge=Silent())
    assert status == 2
    assert "the judge did not answer: the proxy is down" in err


def test_a_directory_with_no_manifest_is_refused(tmp_path: Path) -> None:
    status, _, err = try_it(tmp_path, "ED-01", judge=Judge())
    assert status == 2
    assert "holds no manifest.md or reviewer.md" in err


# Which policies a branch changed


def test_a_changed_policy_file_selects_its_policy(tmp_path: Path) -> None:
    gnome = read_gnome(write_gnome(tmp_path))
    assert changed_policies(
        gnome, gnome.agent.policies, {"policies/ED-01-voice.md"}, DOCTRINE
    ) == ("ED-01",)


def test_a_changed_case_selects_its_policy(tmp_path: Path) -> None:
    gnome = read_gnome(write_gnome(tmp_path))
    assert changed_policies(
        gnome, gnome.agent.policies, {"cases/ED-04/seeded-02-two.md"}, DOCTRINE
    ) == ("ED-04",)


def test_a_reworded_clause_selects_each_policy_that_lists_it(
    tmp_path: Path,
) -> None:
    gnome = read_gnome(write_gnome(tmp_path))
    before = DOCTRINE.replace("Use a colon.", "Use a colon or a comma.")
    assert changed_policies(
        gnome, gnome.agent.policies, {"doctrine/01-voice.md"}, before
    ) == ("ED-04",)


def test_a_changed_note_selects_each_policy_that_lists_its_clause(
    tmp_path: Path,
) -> None:
    gnome = read_gnome(write_gnome(tmp_path))
    before = DOCTRINE.replace(
        "Use a colon.", "Use a colon.\n\nNot judged: a quoted dash."
    )
    assert changed_policies(
        gnome, gnome.agent.policies, {"doctrine/01-voice.md"}, before
    ) == ("ED-04",)


def test_a_policy_that_gives_no_instructions_is_tried_with_written_ones(
    tmp_path: Path,
) -> None:
    root = write_gnome(tmp_path)
    (root / "doctrine" / "01-voice.md").write_text(
        DOCTRINE.replace("No praise.", "No praise.\n\nGrade: fail.")
    )
    (root / "policies" / "ED-01-voice.md").write_text(
        POLICY.replace("Judge VOICE-6.\n", "")
    )
    gnome = read_gnome(root)
    assert "- Grade: report each violation as fail." in (
        gnome.texts["ED-01"].instructions
    )


def test_with_nothing_changed_nothing_is_tried(tmp_path: Path) -> None:
    status, printed, _ = try_it(
        write_gnome(tmp_path),
        judge=Judge(),
        changes=("a" * 40, set(), DOCTRINE),
    )
    assert status == 0
    assert (
        printed
        == "no policy changed since aaaaaaa; name the policies to try\n"
    )


def git(directory: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True,
        capture_output=True,
    )


@pytest.mark.model(
    "Calibration",
    "Without a policy named, bugflow try tries the policies whose file or "
    "cases the branch changed, and those listing a clause whose paragraph "
    "it changed.",
)
def test_the_branch_is_compared_with_where_it_left_the_default_branch(
    tmp_path: Path,
) -> None:
    gnome = write_gnome(tmp_path)
    git(gnome, "init", "-q", "-b", "master")
    git(gnome, "add", ".")
    git(
        gnome,
        "-c",
        "user.name=A",
        "-c",
        "user.email=a@example.org",
        "commit",
        "-q",
        "-m",
        "Add the gnome",
    )
    git(gnome, "update-ref", "refs/remotes/origin/master", "HEAD")
    git(
        gnome,
        "symbolic-ref",
        "refs/remotes/origin/HEAD",
        "refs/remotes/origin/master",
    )
    doctrine = gnome / "doctrine" / "01-voice.md"
    doctrine.write_text(
        DOCTRINE.replace("No praise.", "Describe the property.")
    )
    status, printed, _ = try_it(gnome, judge=Judge())
    assert status == 0
    assert printed.splitlines()[0].startswith("changed since ")
    assert printed.splitlines()[0].endswith(": ED-01")


def test_the_command_line_reaches_the_try(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = run(["try", str(write_gnome(tmp_path)), "ED-04"], {})
    assert status == 0
    assert "answered by the em-dash check" in capsys.readouterr().out

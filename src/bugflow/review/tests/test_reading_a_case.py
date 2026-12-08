"""Tests of reading a gnome's case files: each subject's form becomes
the submission a judge is shown, and a file that is not a case is
refused, naming itself."""

from pathlib import Path

import pytest

from bugflow.review.domain.models.case import Expectation
from bugflow.review.infrastructure.case_files import load_cases, parse_case

DESCRIPTION = """\
title: Add the poller
expect: VOICE-6
grade: fail
why: "seamless" is praise with no property named.
---
This adds a seamless poller.

The poller posts each change to the ingress.
"""

COMMITS_AND_PATCHES = """\
title: Count dropped retries
expect:
why: The comment says why the retry is counted.
commit: Count dropped retries against the quota
|
| A retry the judge drops was free.
| Now it counts.
commit: Name the quota's counter
file: src/quota.py +3 -1
file: README.md +1 -0
---
A retry the judge drops now counts against the quota.
=== patch src/quota.py
@@ -41,2 +41,4 @@ class Quota:
-        if call.reached_model:
+        # A dropped retry still spent a request.
+        if call.reached_model or call.dropped:
+            self._calls += 1
"""

DOCUMENT = """\
title: A method that states its rule
expect: CANON-1 | CANON-3
why: The rule is dated.
path: methods/tickets.org
---
#+TITLE: Tickets

On 3 March we decided that tickets are not the unit of work.
"""


def test_a_description_case_is_its_title_and_body() -> None:
    case = parse_case("ED-01", "seeded-01-marketing.md", DESCRIPTION)
    assert case.name == "seeded-01-marketing"
    assert case.submission.title == "Add the poller"
    assert case.submission.body == (
        "This adds a seamless poller.\n\n"
        "The poller posts each change to the ingress."
    )
    assert case.expect == Expectation(clauses=("VOICE-6",))
    assert case.grade == "fail"
    assert not case.clean


def test_a_commit_line_carries_the_rest_of_its_message() -> None:
    case = parse_case("CM-01", "clean-01-retries.md", COMMITS_AND_PATCHES)
    first, second = case.submission.commits
    assert first.message == (
        "Count dropped retries against the quota\n\n"
        "A retry the judge drops was free.\nNow it counts."
    )
    assert second.message == "Name the quota's counter"
    assert first.sha != second.sha
    assert case.clean


def test_a_file_line_takes_its_patch_from_the_body() -> None:
    case = parse_case("ED-05", "clean-01-retries.md", COMMITS_AND_PATCHES)
    quota, readme = case.submission.files
    assert (quota.path, quota.additions, quota.deletions) == (
        "src/quota.py",
        3,
        1,
    )
    assert quota.patch is not None
    assert quota.patch.startswith("@@ -41,2 +41,4 @@")
    assert quota.patch.endswith("+            self._calls += 1")
    assert readme.patch is None
    assert case.submission.body == (
        "A retry the judge drops now counts against the quota."
    )


def test_a_document_case_is_a_file_the_pull_request_adds_whole() -> None:
    case = parse_case("CN-01", "seeded-01-dated.md", DOCUMENT)
    (document,) = case.submission.files
    assert document.path == "methods/tickets.org"
    assert document.additions == 3
    assert document.patch == (
        "@@ -0,0 +1,3 @@\n"
        "+#+TITLE: Tickets\n"
        "+\n"
        "+On 3 March we decided that tickets are not the unit of work."
    )
    assert case.expect == Expectation(
        clauses=("CANON-1", "CANON-3"), every=False
    )


def test_an_expectation_of_every_clause_needs_them_all() -> None:
    expect = Expectation.parse("GIT-4, VOICE-6")
    assert expect.met_by(["GIT-4", "VOICE-6", "VOICE-2"])
    assert not expect.met_by(["GIT-4"])


def test_an_expectation_of_either_clause_needs_one() -> None:
    expect = Expectation.parse("GIT-4 | VOICE-6")
    assert expect.met_by(["VOICE-6"])
    assert not expect.met_by(["VOICE-2"])


def test_a_clean_expectation_is_met_by_nothing() -> None:
    expect = Expectation.parse("")
    assert expect.met_by([])
    assert not expect.met_by(["VOICE-6"])


@pytest.mark.parametrize(
    ("text", "fault"),
    [
        ("title: x\nexpect:\n", "no --- line"),
        ("title: x\n---\nbody\n", "no expect line"),
        ("expect:\n---\nbody\n", "no title line"),
        ("title: x\nexpect:\nauthor: y\n---\n", "no case header line"),
        ("title: x\nexpect:\n| a line\n---\n", "before any commit"),
        ("title: x\nexpect: A, B | C\n---\n", "mixes"),
        ("title: x\nexpect:\nfile: a.py 3 1\n---\n", "is not a path"),
        (
            "title: x\nexpect:\n---\nbody\n=== patch a.py\n@@ -1 +1 @@\n",
            "no file line names",
        ),
    ],
)
def test_a_file_that_is_not_a_case_is_refused(text: str, fault: str) -> None:
    with pytest.raises(ValueError, match=fault) as raised:
        parse_case("P-01", "seeded-09-broken.md", text)
    assert str(raised.value).startswith("seeded-09-broken.md: ")


def test_the_cases_of_each_policy_are_read_in_filename_order(
    tmp_path: Path,
) -> None:
    held = tmp_path / "ED-01"
    held.mkdir()
    (held / "seeded-01-marketing.md").write_text(DESCRIPTION)
    (held / "clean-01-plain.md").write_text(
        DESCRIPTION.replace("expect: VOICE-6", "expect:")
    )
    (held / "README.md").write_text("Not a case.\n")
    cases = load_cases(tmp_path)
    assert [c.name for c in cases["ED-01"]] == [
        "clean-01-plain",
        "seeded-01-marketing",
    ]


def test_a_gnome_with_no_cases_has_none(tmp_path: Path) -> None:
    assert load_cases(tmp_path / "cases") == {}

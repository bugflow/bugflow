"""Tests of policies read from their files: the format, and what a
malformed file is told."""

from pathlib import Path

import pytest

from bugflow.method.domain.models.policy_text import HEADER_DEFAULTS
from bugflow.method.infrastructure.policy_files import (
    load_policies,
    load_policy,
    policy_source,
    source_of,
    unwrap,
)

WHOLE = """\
policy_id: P-01
subject: description
summary: A policy for the tests
model_class: medium
evidence: description
quotable_name: title or description
graded: yes
quotes_code: no
clause: RULE-1 the first clause
clause: RULE-2 the second clause
---
One paragraph, wrapped
over two lines.

- A list item, wrapped
over two lines.
- A second item.
=== calibration
Met its bar, wrapped
over two lines.
"""


def written(tmp_path: Path, text: str, name: str = "P-01-policy.md") -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def test_a_policy_file_is_a_header_instructions_and_a_calibration_note(
    tmp_path: Path,
) -> None:
    policy = load_policy(written(tmp_path, WHOLE))
    assert (policy.policy_id, policy.model_class) == ("P-01", "medium")
    assert policy.clauses == {
        "RULE-1": "the first clause",
        "RULE-2": "the second clause",
    }
    assert (policy.graded, policy.quotes_code) == (True, False)
    assert policy.calibration == "Met its bar, wrapped over two lines."


def test_wrapped_lines_are_joined_and_list_items_are_not(
    tmp_path: Path,
) -> None:
    """What the model is given is the paragraph, not the wrapping."""
    policy = load_policy(written(tmp_path, WHOLE))
    assert policy.instructions == (
        "One paragraph, wrapped over two lines.\n"
        "\n"
        "- A list item, wrapped over two lines.\n"
        "- A second item."
    )


def test_an_unwrapped_body_is_left_alone() -> None:
    assert unwrap("One line.\n\n- An item.") == "One line.\n\n- An item."


@pytest.mark.model(
    "Gnome",
    "A policy's header names its subject.",
)
@pytest.mark.model(
    "Gnome",
    "A policy's header names its model class, or its evidence gives one.",
)
@pytest.mark.model(
    "Gnome",
    "A policy's header may name a grade ceiling.",
)
@pytest.mark.parametrize(
    ("before", "after", "message"),
    [
        ("\n---\n", "\n", "no --- line"),
        ("subject: description\n", "", "no subject line"),
        ("graded: yes", "graded: sort of", "not yes or no"),
        ("model_class: medium", "mood: medium", "not a policy"),
        ("summary: A policy for the tests\n", "", "no summary line"),
        ("clause: RULE-1 the first clause", "clause: RULE-1", "an id and a"),
        ("\n=== calibration\n", "\n", "no === calibration"),
        ("subject: description", "subject: a\nsubject: b", "two subject"),
        ("graded: yes", "graded: yes\nceiling: info", "ceiling is 'info'"),
        ("evidence: description", "evidence: telepathy", "not a subject"),
        (
            "graded: yes",
            "graded: yes\nimplemented: sometimes",
            "implemented is",
        ),
    ],
)
def test_a_malformed_policy_names_its_file(
    tmp_path: Path, before: str, after: str, message: str
) -> None:
    path = written(tmp_path, WHOLE.replace(before, after))
    with pytest.raises(ValueError, match=f"P-01-policy.md: .*{message}"):
        load_policy(path)


@pytest.mark.model(
    "Gnome",
    "A policy's header names the clauses it judges by.",
)
def test_a_policy_with_no_clause_line_is_refused(tmp_path: Path) -> None:
    text = WHOLE.replace("clause: RULE-1 the first clause\n", "").replace(
        "clause: RULE-2 the second clause\n", ""
    )
    with pytest.raises(ValueError, match="no clause line"):
        load_policy(written(tmp_path, text))


def test_a_file_whose_name_does_not_open_with_its_id_is_refused(
    tmp_path: Path,
) -> None:
    """The filename is how a reader finds a policy, and how a URL names
    it."""
    path = written(tmp_path, WHOLE, name="something-else.md")
    with pytest.raises(ValueError, match="names P-01"):
        load_policy(path)


def test_two_files_may_not_claim_one_policy(tmp_path: Path) -> None:
    written(tmp_path, WHOLE)
    written(tmp_path, WHOLE, name="P-01-again.md")
    with pytest.raises(ValueError, match="P-01 twice"):
        load_policies(tmp_path)


def test_a_directory_with_no_policies_holds_none(tmp_path: Path) -> None:
    assert load_policies(tmp_path) == {}


def test_a_directory_that_is_not_there_holds_no_policy(tmp_path: Path) -> None:
    assert load_policies(tmp_path / "absent") == {}
    assert policy_source(tmp_path / "absent") == ""


def test_the_policy_source_is_every_file_down_to_its_calibration(
    tmp_path: Path,
) -> None:
    """What the model is asked, from every policy, and nothing below it.
    Hashing the calibration notes would make recording a measurement
    change the fingerprint the measurement was taken under."""
    written(tmp_path, WHOLE)
    asked, _, notes = WHOLE.partition("\n=== calibration\n")
    source = policy_source(tmp_path)
    assert source == asked
    assert notes not in source


def test_evidence_names_a_subject_or_a_pull_requests_part(
    tmp_path: Path,
) -> None:
    """A part alone names the pull request subject of that part, as the
    files written before subjects had names do."""
    assert load_policy(written(tmp_path, WHOLE)).evidence == (
        "pull-request/description"
    )
    whole = WHOLE.replace("evidence: description", "evidence: document/file")
    assert load_policy(written(tmp_path, whole)).evidence == "document/file"


def test_a_policy_is_judged_unless_it_says_a_check_answers_it(
    tmp_path: Path,
) -> None:
    judged = load_policy(written(tmp_path, WHOLE))
    assert (judged.implemented, judged.checked) == ("judge", False)
    checked = WHOLE.replace(
        "model_class: medium", "model_class: none\nimplemented: check"
    )
    policy = load_policy(written(tmp_path, checked))
    assert (policy.implemented, policy.checked) == ("check", True)


@pytest.mark.model(
    "Gnome",
    "A policy whose header names no ceiling may grade a finding fail.",
)
def test_a_policy_may_fail_unless_its_ceiling_says_otherwise(
    tmp_path: Path,
) -> None:
    assert load_policy(written(tmp_path, WHOLE)).ceiling == "fail"
    capped = WHOLE.replace("graded: yes", "graded: yes\nceiling: warn")
    assert load_policy(written(tmp_path, capped)).ceiling == "warn"


# WHOLE names the default of each field its evidence gives a default for.
DEFAULTED = (
    "model_class: medium\n",
    "quotable_name: title or description\n",
    "graded: yes\n",
    "quotes_code: no\n",
)


def without(text: str, *lines: str) -> str:
    for line in lines:
        text = text.replace(line, "")
    return text


@pytest.mark.model(
    "Gnome",
    "A policy's header names its model class, or its evidence gives one.",
)
def test_a_header_may_leave_out_what_its_evidence_gives(
    tmp_path: Path,
) -> None:
    """An editor need not know which class of model a policy needs or
    which text a quote is taken from: the evidence says."""
    named = load_policy(written(tmp_path, WHOLE))
    left_out = load_policy(written(tmp_path, without(WHOLE, *DEFAULTED)))
    assert left_out == named


def test_a_named_field_is_kept_over_the_default(tmp_path: Path) -> None:
    text = WHOLE.replace("model_class: medium", "model_class: large")
    policy = load_policy(written(tmp_path, without(text, *DEFAULTED[1:])))
    assert policy.model_class == "large"
    assert policy.quotable_name == "title or description"


def test_a_checked_policy_needs_no_model_whatever_its_evidence(
    tmp_path: Path,
) -> None:
    text = without(WHOLE, *DEFAULTED).replace(
        "evidence: description", "evidence: description\nimplemented: check"
    )
    assert load_policy(written(tmp_path, text)).model_class == "none"


@pytest.mark.parametrize("subject", sorted(HEADER_DEFAULTS))
def test_every_subject_gives_a_default_for_each_field(
    tmp_path: Path, subject: str
) -> None:
    text = without(WHOLE, *DEFAULTED).replace(
        "evidence: description", f"evidence: {subject}"
    )
    policy = load_policy(written(tmp_path, text))
    assert policy.model_class == HEADER_DEFAULTS[subject]["model_class"]
    assert policy.quotable_name == HEADER_DEFAULTS[subject]["quotable_name"]


@pytest.mark.parametrize(
    "left_out",
    [DEFAULTED[:1], DEFAULTED[1:3], DEFAULTED[3:], DEFAULTED],
    ids=["one", "two", "the last", "all"],
)
def test_leaving_out_a_default_leaves_the_fingerprint_as_it_was(
    left_out: tuple[str, ...],
) -> None:
    """A judge's fingerprint hashes the values in force. A header that
    stops naming a default asks the model the same thing, so the server
    does not judge an open pull request again for it."""
    assert source_of([without(WHOLE, *left_out)]) == source_of([WHOLE])


def test_a_header_naming_every_field_is_hashed_as_written() -> None:
    """A policy written before the defaults keeps its fingerprint, in
    whatever order its header names the fields."""
    shuffled = WHOLE.replace("graded: yes\nquotes_code: no\n", "").replace(
        "policy_id: P-01\n", "policy_id: P-01\nquotes_code: no\ngraded: yes\n"
    )
    asked = shuffled.partition("\n=== calibration\n")[0]
    assert source_of([shuffled]) == asked


def test_leaving_out_a_value_that_is_no_default_changes_it() -> None:
    large = WHOLE.replace("model_class: medium", "model_class: large")
    assert source_of([without(large, "model_class: large\n")]) != source_of(
        [large]
    )

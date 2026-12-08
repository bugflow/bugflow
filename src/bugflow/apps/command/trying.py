"""``bugflow try``: run a gnome's policies over their cases.

An editor who changes a clause or a policy asks whether the judge got
better or worse. This reads the gnome in GNOME_DIR as it stands, puts
each case of each policy to the model twice, and prints the cases each
run answered wrongly, with the measurement last written in the
policy's calibration notes beside the counts.

Without policy ids it tries the policies the branch changed: those
whose file or cases differ from where the branch left the default
branch, and those that list a clause whose paragraph differs there.

It calls the model through the proxy the worker judges through, with
``LITELLM_MASTER_KEY``, ``JUDGE_URL``, ``JUDGE_MODEL`` and the classes'
settings as the worker reads them. It needs no server and no
database, and records nothing.
"""

import subprocess
import sys
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from bugflow.apps.worker.litellm_judge import (
    DEFAULT_URL,
    RENDERED,
    LiteLLMJudge,
    model_classes_from_environment,
)
from bugflow.method.domain.errors import DoctrineNotFoundError
from bugflow.method.domain.models.doctrine import Doctrine
from bugflow.method.domain.models.policy_text import PolicyText
from bugflow.method.infrastructure.doctrine_directory import (
    DirectoryDoctrine,
    joined,
)
from bugflow.method.infrastructure.policy_files import (
    load_policies,
    policy_source,
)
from bugflow.method.infrastructure.reviewer_packages import (
    MANIFESTS,
    DomainSpecificReviewAgent,
    parse_agent,
)
from bugflow.review.domain.errors import JudgeUnavailableError
from bugflow.review.domain.models.case import CaseAnswer
from bugflow.review.domain.models.doctrine import DoctrineText
from bugflow.review.domain.models.judge_assessment import JudgeAssessment
from bugflow.review.domain.models.submission import Submission
from bugflow.review.domain.services.judge import JudgeService
from bugflow.review.dtos.try_policies import (
    PolicyTrial,
    TriedPolicy,
    TryPoliciesRequest,
)
from bugflow.review.infrastructure.case_files import load_cases
from bugflow.review.usecases.try_policies import TryPoliciesUseCase

#: The files under a binding's glossary that a glossary policy reads.
GLOSSARY_SUFFIXES = (".md", ".txt", ".org")


class TryError(Exception):
    """What stops a try before any model is asked."""


@dataclass(frozen=True)
class Gnome:
    """A gnome's directory, as a try reads it."""

    directory: Path
    agent: DomainSpecificReviewAgent
    texts: Mapping[str, PolicyText]
    doctrine: str

    @property
    def checks(self) -> dict[str, tuple[str, str]]:
        """Each checked policy's check and clause, by policy id."""
        return {c.policy_id: (c.check, c.clause) for c in self.agent.checks}

    def clauses_of(self, policy_id: str) -> tuple[str, ...]:
        """The clauses a policy judges."""
        if policy_id in self.checks:
            return (self.checks[policy_id][1],)
        text = self.texts.get(policy_id)
        return tuple(text.clauses) if text is not None else ()


def read_gnome(directory: Path) -> Gnome:
    """Raises ``TryError`` for a directory with no manifest, or with a
    manifest, a policy or a doctrine that cannot be read."""
    manifest = next(
        (directory / n for n in MANIFESTS if (directory / n).is_file()), None
    )
    if manifest is None:
        raise TryError(f"{directory} holds no {' or '.join(MANIFESTS)}")
    try:
        agent = parse_agent(manifest, manifest.read_text())
        held = DirectoryDoctrine(agent.doctrine_dir).load()
        texts = load_policies(agent.policy_dir, held)
        doctrine = held.text
    except (ValueError, DoctrineNotFoundError) as exc:
        raise TryError(str(exc)) from exc
    return Gnome(
        directory=directory, agent=agent, texts=texts, doctrine=doctrine
    )


# Which policies a branch changed


def _notes(doctrine: Doctrine, clause: str) -> str:
    try:
        return repr(doctrine.notes(clause))
    except ValueError as exc:
        return str(exc)


def _paragraphs(doctrine: str, clauses: Iterable[str]) -> dict[str, str]:
    """Each clause's paragraph and its notes for the judge, as text that
    differs when either does."""
    text = DoctrineText(text=doctrine)
    held = Doctrine(text=doctrine)
    return {
        clause: f"{text.clause(clause) or ''}\n{_notes(held, clause)}"
        for clause in clauses
    }


def changed_policies(
    gnome: Gnome,
    policy_ids: Sequence[str],
    changed_paths: Collection[str],
    doctrine_before: str,
) -> tuple[str, ...]:
    """The policies whose file or cases are among ``changed_paths``, or
    that list a clause whose paragraph or notes differ between
    ``doctrine_before`` and the gnome's doctrine now.

    ``changed_paths`` are relative to the gnome's directory.
    """
    policy_dir = gnome.agent.policy_dir.relative_to(gnome.directory)
    clauses = {c for p in policy_ids for c in gnome.clauses_of(p)}
    before = _paragraphs(doctrine_before, clauses)
    now = _paragraphs(gnome.doctrine, clauses)
    moved = {c for c in clauses if before[c] != now[c]}
    selected = []
    for policy_id in policy_ids:
        own = [
            path
            for path in changed_paths
            if (
                Path(path).parent == policy_dir
                and Path(path).name.startswith(policy_id)
            )
            or path.startswith(f"cases/{policy_id}/")
        ]
        if own or moved & set(gnome.clauses_of(policy_id)):
            selected.append(policy_id)
    return tuple(selected)


def _git(directory: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(directory), *args],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        raise TryError(
            f"git {' '.join(args)} failed in {directory}: "
            f"{done.stderr.strip()}"
        )
    return done.stdout


def branch_changes(gnome: Gnome) -> tuple[str, set[str], str]:
    """Where the branch left the default branch, the paths changed
    since, untracked files included, and the doctrine there.

    Raises ``TryError`` when git cannot say.
    """
    directory = gnome.directory
    default = _git(
        directory, "rev-parse", "--abbrev-ref", "origin/HEAD"
    ).strip()
    base = _git(directory, "merge-base", "HEAD", default).strip()
    changed = set(
        _git(directory, "diff", "--name-only", "--relative", base).split()
    )
    changed |= set(
        _git(directory, "ls-files", "--others", "--exclude-standard").split()
    )
    doctrine_dir = gnome.agent.doctrine_dir.relative_to(directory)
    names = sorted(
        name
        for name in _git(
            directory, "ls-tree", "--name-only", base, f"{doctrine_dir}/"
        ).split()
        if name.endswith(".md")
    )
    before = (
        joined(
            [
                _git(
                    directory,
                    "show",
                    f"{base}:./{doctrine_dir}/{Path(n).name}",
                )
                for n in names
            ]
        ).text
        if names
        else ""
    )
    return base, changed, before


# The judge, and what to ask it


def read_glossary(directory: Path | None) -> dict[str, str]:
    """Each glossary file under ``directory``, by its path as a
    deployment names it."""
    if directory is None:
        return {}
    return {
        f"glossary/{path.relative_to(directory).as_posix()}": path.read_text()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.suffix in GLOSSARY_SUFFIXES
    }


def judged(gnome: Gnome, policy_ids: Iterable[str]) -> tuple[str, ...]:
    """The policies a model answers: a file's, rendered, not checked."""
    return tuple(
        p
        for p in policy_ids
        if p in gnome.texts
        and p not in gnome.checks
        and gnome.texts[p].evidence in RENDERED
        and not gnome.texts[p].checked
    )


def judge_of(
    gnome: Gnome,
    policies: tuple[str, ...],
    environ: Mapping[str, str],
    glossary: Mapping[str, str],
) -> LiteLLMJudge:
    """Raises ``TryError`` without a key, and for a policy naming a
    class of model nothing defines."""
    key = environ.get("LITELLM_MASTER_KEY")
    if not key:
        raise TryError(
            "LITELLM_MASTER_KEY not set; trying calls the judge's model "
            "through the proxy"
        )
    try:
        return LiteLLMJudge(
            url=environ.get("JUDGE_URL") or DEFAULT_URL,
            key=key,
            model=environ.get("JUDGE_MODEL") or None,
            policies=policies,
            model_classes=model_classes_from_environment(environ),
            texts={p: gnome.texts[p] for p in policies},
            source=policy_source(
                gnome.agent.policy_dir, Doctrine(text=gnome.doctrine)
            ),
            glossary=glossary,
        )
    except ValueError as exc:
        raise TryError(str(exc)) from exc


class _NoModel:
    """The judge of a try that asks no model: every policy it tries is
    checked."""

    @property
    def model_id(self) -> str:
        return ""

    @property
    def policies(self) -> tuple[str, ...]:
        return ()

    @property
    def fingerprint(self) -> str:
        return ""

    def assess(
        self, submission: Submission, doctrine: DoctrineText, policy_id: str
    ) -> JudgeAssessment:
        raise AssertionError(f"{policy_id} is not judged by a model here")


# What is printed


def _counts(answers: Sequence[CaseAnswer]) -> str:
    clean = [a for a in answers if a.case.clean]
    seeded = [a for a in answers if not a.case.clean]
    parts = [
        f"{sum(a.met for a in clean)} of {len(clean)} clean",
        f"{sum(a.met for a in seeded)} of {len(seeded)} seeded",
    ]
    grades = sum(a.grade_right is False for a in answers)
    extra = sum(len(a.extra) for a in answers)
    if grades:
        parts.append(f"{grades} grade{'s' if grades > 1 else ''} wrong")
    if extra:
        parts.append(f"{extra} extra clause{'s' if extra > 1 else ''}")
    return ", ".join(parts)


def _wrongly(one: CaseAnswer) -> str:
    said = ", ".join(one.reported) or "nothing"
    if not one.met:
        expected = (
            "nothing"
            if one.case.clean
            else (", " if one.case.expect.every else " or ").join(
                one.case.expect.clauses
            )
        )
        return f"expected {expected}, reported {said}"
    faults = []
    if one.extra:
        faults.append(f"also reported {', '.join(one.extra)}")
    if one.grade_right is False:
        faults.append(f"grade wrong, expected {one.case.grade}")
    return "; ".join(faults)


def last_recorded(text: PolicyText | None) -> str:
    """The last line of a policy's calibration notes."""
    if text is None:
        return ""
    lines = [line for line in text.calibration.splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def said_of(trial: PolicyTrial, text: PolicyText | None) -> list[str]:
    """The lines that say what a policy's judge made of its cases."""
    if trial.skipped:
        return [f"{trial.policy_id}: not tried: {trial.skipped}"]
    cases = trial.runs[0] if trial.runs else ()
    if not cases:
        return [f"{trial.policy_id}: no cases"]
    clean = sum(a.case.clean for a in cases)
    lines = [
        f"{trial.policy_id}: {clean} clean and {len(cases) - clean} seeded "
        f"cases, {len(trial.runs)} run{'s' if len(trial.runs) > 1 else ''}, "
        f"answered by {trial.answered_by}"
    ]
    for number, answers in enumerate(trial.runs, 1):
        lines.append(f"  run {number}: {_counts(answers)}")
    wrong = [
        (number, one)
        for number, answers in enumerate(trial.runs, 1)
        for one in answers
        if not one.right
    ]
    if wrong:
        lines.append("  wrong:")
        lines += [
            f"    {one.case.name}, run {number}: {_wrongly(one)}"
            for number, one in wrong
        ]
    recorded = last_recorded(text)
    if recorded:
        lines.append(f"  last recorded: {recorded}")
    return lines


# The command


def run_try(
    directory: Path,
    policy_ids: Sequence[str],
    environ: Mapping[str, str],
    runs: int = 2,
    glossary: Path | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    judge: JudgeService | None = None,
    changes: tuple[str, set[str], str] | None = None,
) -> int:
    """Try the policies named, or those the branch changed, and print
    what the judge made of each case.

    Returns 0 when every case was answered rightly in every run, 1 when
    one was not, and 2 when the gnome cannot be read, a policy named is
    not the gnome's, a setting is missing, or the model does not answer.

    ``judge`` replaces the model, and ``changes`` what git says the
    branch changed, for tests.
    """
    out, err = out or sys.stdout, err or sys.stderr
    try:
        gnome = read_gnome(directory)
        held = gnome.agent.policies
        unknown = [p for p in policy_ids if p not in held]
        if unknown:
            raise TryError(
                f"{', '.join(unknown)} not among the policies of "
                f"{gnome.agent.agent_id}: {', '.join(held)}"
            )
        if not policy_ids:
            base, changed, before = changes or branch_changes(gnome)
            policy_ids = changed_policies(gnome, held, changed, before)
            if not policy_ids:
                print(
                    f"no policy changed since {base[:7]}; name the "
                    "policies to try",
                    file=out,
                )
                return 0
            print(
                f"changed since {base[:7]}: {', '.join(policy_ids)}", file=out
            )
        cases = load_cases(directory / "cases")
        models = judged(gnome, policy_ids)
        answering: JudgeService
        if judge is not None:
            answering = judge
        elif models:
            answering = judge_of(
                gnome, models, environ, read_glossary(glossary)
            )
        else:
            answering = _NoModel()
    except (TryError, ValueError) as exc:
        print(f"error: {exc}", file=err)
        return 2
    checks = gnome.checks
    request = TryPoliciesRequest(
        policies=tuple(
            TriedPolicy(
                policy_id=p,
                ceiling=gnome.texts[p].ceiling if p in gnome.texts else "fail",
                check=checks[p][0] if p in checks else None,
                check_clause=checks[p][1] if p in checks else "",
                cases=cases.get(p, ()),
            )
            for p in policy_ids
        ),
        doctrine=DoctrineText(text=gnome.doctrine),
        runs=runs,
    )
    try:
        response = TryPoliciesUseCase(answering).execute(request)
    except JudgeUnavailableError as exc:
        print(f"error: the judge did not answer: {exc}", file=err)
        return 2
    for trial in response.trials:
        for line in said_of(trial, gnome.texts.get(trial.policy_id)):
            print(line, file=out)
    every = [one for t in response.trials for run in t.runs for one in run]
    return 0 if all(one.right for one in every) else 1

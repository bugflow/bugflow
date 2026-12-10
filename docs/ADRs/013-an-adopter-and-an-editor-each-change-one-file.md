# ADR 013: An adopter and an editor each change one file

## Status

Proposed, 2026-12-08. Amended, 2026-12-09: the server reads
`standards.toml` in a deployment, makes the profiles and the pace
layers from it, and applies what the file changed since the deployment
it replaces to the settings, the allowances and the boundaries. A
deployment that carries the file and a hand-written `profiles.toml` or
`pace-layers.toml` that differs from what the file makes is refused.
Amended, 2026-12-09: a new deployment that carries either file beside
`standards.toml` is refused, and `bugflow standards` checks the file
and writes nothing. Amended, 2026-12-10: a new deployment that carries
`profiles.toml` or `pace-layers.toml` is refused whether or not
`standards.toml` is beside it, and a deployment in force that carries
either is still read. `standards.toml` stays in the binding, and a
binding without it is not refused. A shared clause keeps the grade
it has in the gnome that holds it.

## Context

Two people need to change what a server does, and neither should need
to learn how it does it.

An adopter decides what a team holds its repositories to: which gnomes
judge which repositories, how strictly, which policies are left out,
which periodic reviews run, and what they may spend. Those are policy
decisions. Today they are made in six places, each in the server's
vocabulary:

| Decision | Where it is made | Words it needs |
|---|---|---|
| Which gnome, at which commit | the binding's copy of the gnome, fetched at a pinned commit | gnome, binding, pin |
| Which policies | `profiles.toml` | reviewer id, profile, policy id |
| When reviews run | `pace-layers.toml` | process, layer, cadence, boundary, subject, runner |
| How strict, on which repository | `bugflow set` or the settings page | behaviour, tenant, qualified name |
| Whether a verdict moves the label | `governs` in the gnome's own manifest | governance |
| What a run may spend | `bugflow allow` | allowance, layer, cadence |

A periodic review of a whole repository by a gnome's doctrine needs a
reviewer of its own whose manifest names a runner. Such a reviewer is
its prose alone (the manifest, in [the policy
package](../policy-package.md)), so the doctrine it applies has to be
written into that prose by hand or by a build step, and the reviewer
needs a setting of its own on each repository. [Words](../words.md)
defines about 25 terms, and an adopter meets most of them before the
first review.

An editor holds an opinion about language or editorial policy and
wants to change a rule. The doctrine is written for them: a clause is
one paragraph of plain English. Everything around the clause is not.
A clause's name is written in the doctrine, again on each `clause`
line of the policies that judge it, again in each policy's list of the
clauses it judges, and again in its grading instructions. A policy
header carries the server's fields: `model_class`, `evidence`,
`quotable_name`, `graded`, `quotes_code`, `ceiling` and `implemented`.
The skill's `references/` copy has to be rebuilt after each edit.

One opinion is kept in several gnomes. pr-gnome's em dash rule
(VOICE-21) and garden-gnome's (PROSE-23) are the same rule under two
ids and in two wordings, as are their natural English clauses
(VOICE-30 and PROSE-39). An editor who changes one leaves the other as
it was.

An editor also cannot tell whether a change made the judge better or
worse. [What a gnome is](../gnomes.md) says that this repository has
no command that runs a calibration. `bugflow reproduce` reruns one
judgement and does not run a policy over its cases.

## Decision

Each of the two people changes one kind of file, in their own words,
and the server derives the rest.

### The adopter's file

A binding holds `standards.toml`, which records what its tenant holds
each repository to:

    [repository."ClankaOperatingSystem/pr-gnome"]
    gnomes = ["pull-request"]
    strictness = "advise"
    leave_out = ["SC-02"]
    spend_per_pull_request = "0.50 USD"

    [periodic.documents]
    gnome = "repository"
    repositories = ["ClankaOperatingSystem/pr-gnome"]
    every = "SUN 23:30"
    spend = "2 USD"

- `strictness` takes the values of a behaviour (ADR 008: "Each gnome
  is set for each repository by a behaviour and a profile"), `off`,
  `observe`, `advise` or `gate`. A gnome at `gate` decides the label.
  `governs` leaves the manifest.
- `leave_out` names the policies a repository is not judged by. The
  server makes the profile from it. `profiles.toml` is no longer
  written by hand, and a binding that carries it is refused.
- A periodic review names a gnome, the repositories it reads, when it
  runs and what it may spend. The server builds the reviewer's brief
  from the gnome's doctrine and policies, so no reviewer directory is
  written or copied, and it needs no setting of its own.
- The pull request layer, each clock layer, the boundaries and the
  allowances are made from these lines. `pace-layers.toml` is no
  longer written by hand, and a binding that carries it is refused.

A setting made on the settings page or with `bugflow set` overrides
the file for that repository until the file changes, so an operator
can still switch a gnome off at once. The page shows which settings
differ from the file.

### The editor's files

An editor changes the doctrine and the cases. Nothing else in a gnome
asks them to read a field the server needs.

A clause carries its grade and its notes for the judge, below the
rule:

    **VOICE-21. Em dashes.** Use a colon, a comma or a full stop. A
    sentence with an em dash is almost always two sentences. Write two.

    Grade: warn.
    Not judged: an em dash inside a quotation or a code span.

The server writes each policy's instructions from the clauses it
lists: the notes of each clause, its grade, and a fixed preamble for
the policy's subject. A policy file keeps its header and, where the
grouping needs one, a note for the judge about the clauses together.
Each header field takes a default from the subject, so a policy is
usually its id, its summary, its evidence and its `clause` lines. An
editor opens a policy file only to add a clause to it.

A gnome may take clauses from another gnome at a tag:

    shares: VOICE from ClankaOperatingSystem/pr-gnome at v0.4.0

The build step writes the shared clauses into `doctrine/` as a file
marked as generated, and the format test fails if the file differs
from the tag. An editor changes the shared voice in one gnome, and
each gnome that shares it takes the change by moving its tag.

`bugflow try` runs each case of the policies whose clauses changed on
the branch, twice, through a model of each policy's class, and prints
the cases each run answered wrongly beside the counts last recorded.
It reads the model's address and key from the environment, as the
worker does. A pull request that changes a clause says what `try`
reported.

### What a person no longer does by hand

A gnome's pipeline writes the skill's `references/` on merge. A
binding's pipeline opens a pull request that moves a gnome's pin when
the gnome publishes a tag.

## Consequences

An adopter needs these words: gnome, repository, strictness, leave
out, periodic review, spend. An editor needs these: clause, grade,
notes for the judge, case, `try`. [Words](../words.md) keeps the other
terms for the people who maintain a server.

The decision partly reverses ADR 008, which put behaviours in the
database because they change often. The file records what the team
decided. The database keeps an operator's override, and a difference
between the two is shown, not silently kept.

A deployment carrying `profiles.toml` or `pace-layers.toml` without
`standards.toml` was read for one release. A new deployment that
carries either is now refused, with or without `standards.toml`, and
the refusal says to record in `standards.toml` what the file said. A
deployment in force that carries either is still read, so a server
restarts on it until its binding sends another.

`standards.toml` stays in the binding, not in each judged repository.
One pull request to the binding changes a tenant's policy, and the
server trusts one repository for each tenant rather than every judged
repository's default branch.

A binding without `standards.toml` is not refused. Only a binding that
carries a retired file is. A binding of gnomes alone has no pace layer,
and each gnome has its `default` profile, which an operator sets on a
repository.

A shared clause keeps the grade it has in the gnome that holds it.
The grade is one of the clause's notes, the build step copies the
clause with its notes, and the format test fails if the copy differs
from the tag. A gnome that wants another grade for the rule writes
the rule as a clause of its own, under its own id.

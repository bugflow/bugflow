# The policy package

What a server reads when a repository of policies is deployed to it, and
what else such a repository holds for other readers. This is the
specification; the parsers in `src/bugflow/method/infrastructure/` and
`src/bugflow/apps/worker/litellm_judge.py` implement it, and a policy
repository's own tests check its files against it.
[What a gnome is](gnomes.md) explains the parts to a person who
maintains them.

A policy package is a directory. The files in it are of two kinds: a
gnome, which is one doctrine with its policies and cases and is the same
wherever it is used; and a binding, which says what the gnome applies to
on one server. A repository may hold one gnome, several, or a binding
and the gnomes it pins.

## Layout

    pace-layers.toml                  binding: the processes and when they run
    profiles.toml                     binding: named sets of each reviewer's policies
    standards.toml                    binding: what each repository is held to,
                                      from which the server makes the two files above
    glossary/**                       binding: the words documents it copies in,
                                      each a .md, .txt or .org file
    pr-comment-editor.md              binding: the instructions the editor of a
                                      review comment follows
    pr-comment-editor/examples/*.md   binding: comments the editor is shown, each
                                      good or bad, with why
    <reviewer>/manifest.md            gnome: the reviewer's id, subjects, policies, checks
    <reviewer>/periodic.md            gnome: what a periodic review naming the gnome
                                      is told after the opening of its brief; optional
    <reviewer>/doctrine/*.md          gnome: the doctrine, read in filename order
    <reviewer>/policies/*.md          gnome: one policy each
    <reviewer>/cases/<ID>/*.md        gnome: the cases of policy <ID>; not sent
    <reviewer>/skills/<skill>/        gnome: a skill a garden installs; not sent
        SKILL.md                      the skill's instructions
        references/doctrine/*.md      a copy of doctrine/
        references/policies/*.md      a copy of policies/
        scripts/                      checks a garden's lint runs, each
                                      named check-<name>

A gnome keeps its doctrine in `doctrine/` and its policies in
`policies/`. A gnome can have more than one skill, and all of its
skills use the same doctrine. The tool that installs skills (`npx
skills`) only copies the skill's own directory, so each skill carries a
copy of `doctrine/` and `policies/` in its `references/`. The copies
are made by a build step (for example `make skills`), not by hand. A
server reads `doctrine/` and `policies/` and ignores the copies. A
garden installs a skill and reads the copy in its `references/`. The
gnome's format tests compare each copy with the original and fail if
they differ.

A server reads the two binding files, the glossary files, the editor's
files and, of each reviewer, the manifest, `periodic.md`, the doctrine
and the policies. A deployment holding a file of any other path is refused. `bugflow deploy-policies
DIRECTORY` sends only the files a server reads, so a repository holds
its cases, scripts, skill instructions, notes and pipeline beside them.

Older gnomes keep their files in other places, and a server still
reads them. `reviewer.md` is read the same way as `manifest.md`. A
gnome with no `doctrine/` and exactly one skill is read from that
skill's `references/doctrine/` and `references/policies/`. A gnome with
no `doctrine/` and more than one skill is refused, because the server
cannot tell which copy is the original.

## The manifest

A header, a line of three dashes, and prose for a person, which the
server does not read:

    agent_id: narrative
    summary: What a change says about itself
    subjects: pull-request/description, pull-request/commits
    policies: CM-01, ED-01
    checks: em-dash ED-04 VOICE-21
    ---
    Prose.

- `agent_id`: the reviewer's id. The commit status on a pull request has
  this name. Required.
- `summary`: one line. Required.
- `subjects`: the subjects the reviewer's policies read, comma-separated.
  Optional; a server does not read it.
- `policies`: every policy of the reviewer, by id, comma-separated.
  Optional; absent, the reviewer is its prose alone.
- `checks`: each policy that code answers rather than a model: the
  check's name, the policy's id and the clause its findings cite, as three
  words, entries comma-separated. A policy on this line need not have a
  file. A server has a fixed set of checks, and a manifest naming one it
  lacks is refused when the server knows its checks.
- `runner`: `judge` for a reviewer that is its policies, or the name of a
  runner for an agent that checks the code out. Optional; absent,
  `judge`.
- `governs`: `yes` when the reviewer's verdict decides a pull request's
  label. Optional; absent, `yes`.
- `site`: the https address the gnome publishes its pages at, such as
  `https://clankaoperatingsystem.github.io/pr-gnome/`. A comment links
  each clause it cites to `doctrine/#<clause id>` under it. Optional;
  absent, a comment names the clause and links nothing.

A header line of any other key is a problem in `reviewer.md` and ignored
in `manifest.md`, so that a gnome may say more about itself than a
server reads.

## A policy file

A header, a line of three dashes, the instructions, a line
`=== calibration`, and the calibration notes. The filename opens with the
policy's id.

    policy_id: ED-01
    subject: description
    summary: The title and description are plain and factual
    model_class: medium
    evidence: pull-request/description
    quotable_name: title or description
    graded: yes
    quotes_code: no
    clause: VOICE-6 marketing register
    ---
    What the model is told.
    === calibration
    What measuring it has shown.

- `policy_id`, `subject`, `summary`: as the manifest's words say.
- `model_class`: the class of model the policy needs, `small`, `medium` or
  `large`; or `none` for a policy a check answers.
- `evidence`: the subject the model is shown, below. The kind alone,
  `description`, names the pull request subject of that kind.
- `quotable_name`: the name, in the server's words, of the text a finding
  may quote from. A quote from anywhere else is discarded.
- `graded`: `yes` when the model is asked a grade for each finding.
- `quotes_code`: `yes` when a quote may come from code.
- `ceiling`: the worst grade a finding may carry, `warn` or `fail`;
  absent, `fail`.
- `implemented`: `judge` or `check`; absent, `judge`. A checked policy's
  instructions are for a person: the server runs the check its manifest
  names, and the policy's `model_class` is `none`. A checked policy whose
  check the server lacks is parsed and never judged: a profile naming it
  is refused, and a default profile leaves it out.
- `clause`: one clause the policy judges, its id and the name the policy
  gives it. It repeats.

A header may leave out `model_class`, `quotable_name`, `graded` and
`quotes_code`. Each then takes the value the policy's evidence gives
it, below, and a header that names one overrides it. A checked
policy's `model_class` is `none` whatever its evidence. The values are
the ones most policies of each subject named before a header could
leave them out.

| Evidence | `model_class` | `quotable_name` | `graded` | `quotes_code` |
|---|---|---|---|---|
| `pull-request/description` | `medium` | title or description | `yes` | `no` |
| `pull-request/scope` | `medium` | title, description, commit messages or file paths | `yes` | `no` |
| `pull-request/commits` | `large` | commit summaries | `yes` | `no` |
| `pull-request/patches` | `medium` | title, description, commit messages, file paths or patches | `yes` | `yes` |
| `document/file` | `medium` | document | `yes` | `no` |
| `document/glossary` | `large` | document | `yes` | `no` |
| `scope/canon` | `large` | document | `yes` | `no` |

A judge's fingerprint hashes the values in force. A header that leaves
out a line naming the default gives the fingerprint it had with the
line, if its fields are in the order of the example above: the server
writes the line back after the field before it in that order before it
hashes the text. A header in another order gives a new fingerprint
once. A header that names every field is hashed as it is written.

The instructions are given to the model after the doctrine. Lines are
wrapped for reading; a line that does not open a list item continues the
line above. Nothing below the calibration line reaches the model, so a
measurement written down does not change the fingerprint it was taken
under.

A policy may give no instructions: the line of three dashes is followed
by the calibration line, with nothing but blank lines between them.

    policy_id: ED-07
    subject: description
    summary: The description is written plainly
    evidence: description
    clause: VOICE-21 em dashes
    clause: VOICE-24 slop vocabulary
    ---
    === calibration
    Not measured.

The server then writes its instructions from the clauses it lists: an
opening that says what the evidence is, the list of the clauses, the
rules every judge follows, and each clause's notes for the judge and
grade from the doctrine, below. A clause the doctrine does not hold, or
a graded policy's clause with no `Grade` line, refuses the deployment.
The fingerprint hashes the written instructions, so a changed note
changes it. A policy that gives instructions of its own is read and
hashed as it is written.

## Subjects

A subject names the evidence a policy reads, as `KIND/PART`. A server
renders the subjects it has code for, and a profile naming a policy
whose subject it does not render is refused; so a gnome may hold a
policy for one consumer that another skips.

| Subject | What the model is shown | What a quote must come from |
|---|---|---|
| `pull-request/description` | the title and the description | the same |
| `pull-request/commits` | each commit's message | each commit's summary |
| `pull-request/scope` | the title, the description, the commit messages and each changed file's path with its line counts | the same, without the counts |
| `pull-request/patches` | all of that and each file's patch | the same, patches included |
| `document/file` | each document the pull request changes, as the patch shows it after the change: the added and kept lines of each hunk, in order, with a line saying which parts are shown | the same |
| `document/glossary` | each document the pull request changes, as for `document/file`, then each glossary file of the deployment in force, in full, opened by a line naming its path | the changed documents |
| `scope/canon` | every document of a scope | not rendered by a pull request judge |

A document is a file whose name ends in `.org` or `.md`. For
`document/glossary`, a `.txt` file under a `docs/` directory is a
document too. A pull request that changes none has nothing for a
`document/file` or `document/glossary` policy to read, and the policy
reports nothing.

## The doctrine

A gnome judges something against a set of rules (doctrine). The
doctrine is supposed to be plain English, so that a person can read
it. The doctrine is a collection of rules (clauses), and each clause
has a name and an id. For example id: "VOICE-6", name: "Marketing
register". A finding uses the id to say which rule was broken. A
policy uses the ids to say which rules it checks.

The doctrine is written in Markdown files in `doctrine/`. Each clause
is one paragraph. The paragraph starts with the id and the name in
bold, `**VOICE-6. Marketing register.**`, and the rule follows. When a
server judges a pull request, it joins the files in filename order into
one document. It shows the model that document, then the policy's
instructions, then the evidence. The model answers with findings. Each
finding is a quote from the evidence and the id of the clause the quote
breaks. A policy may only cite the clauses listed in its header.

A clause may carry notes for the judge, in a paragraph after it and
before the next clause:

    **VOICE-21. Em dashes.** Use a colon, a comma or a full stop.

    Grade: warn.
    Not judged: an em dash inside a quotation or a code span.

Each line of the paragraph opens with `Grade:`, `Not judged:`,
`Complies:` or `Breaks:`; a line that opens with none of them continues
the note above it. `Grade` is `warn` or `fail`, the grade a violation of
the clause carries. The other notes say what the clause does not cover,
what complies with it and what breaks it. A policy that gives no
instructions is given these notes. A finding quotes the clause's own
paragraph, without its notes.

In a garden, the skill shows the same document to the agent that is
writing or tidying. The writer and the judge use the same rules.

## A case

Cases are a gnome's tests of its judge. A server does not read them; a
calibration does. A case is a header, a line of three dashes, and the
evidence in its subject's form:

    title: Retry the judge on a timeout
    expect: GIT-4
    grade: fail
    why: The body names a second change with a reason of its own.
    ---
    <the evidence>

- `title`: the pull request's title, or the case's.
- `expect`: the clause a correct judge reports. Empty in a clean case.
  `A, B` expects both; `A | B` accepts either.
- `grade`: the grade a correct judge gives, in a seeded case of a graded
  policy.
- `why`: the reason for the case's label, in one sentence. The judge is
  not shown it.

For a pull request subject the header also carries `commit` lines, each
a commit's summary with the lines after it that open with `|` the rest
of its message, and `file` lines, each a changed file's path and line
counts; the body is the description, then `=== patch <path>` blocks. For
`document/file` the header carries `path`, the document's path, and the
body is the document.

A case is named `clean-NN-name.md` when a correct judge reports nothing
and `seeded-NN-name.md` when it reports one finding.

## The binding

`pace-layers.toml` declares each process the server runs for a
repository and the layer that gives it its cadence:

    [process.evaluate-pull-request]
    subject = "pull request"
    judges = true

    [layer.pull-request]
    cadence = "event"
    processes = ["evaluate-pull-request"]
    default_boundary = "60s"

A layer's `default_boundary` is the boundary a watched repository takes
on it when the repository declares none: a settling window, such as
`60s`, for a layer an event fires, and a phase, such as `"SUN 23:30"`,
for one a clock fires. Without it, a watched repository with no
boundary on the layer stops the worker.

A process on a layer a clock fires may name a gnome in place of a
reviewer, to review the whole repository by the gnome's doctrine:

    [process.review-documents]
    subject = "range"
    gnome = "repository"
    usd = 2.0
    turns = 40

    [layer.weekly]
    cadence = "weekly"
    processes = ["review-documents"]

The server writes the review's brief: a fixed opening that says how to
read the repository and how to report, the gnome's `periodic.md` if it
has one, the gnome's doctrine, and the summary and instructions of each
of its policies. It dispatches the brief to the runner the worker names
(`REVIEW_RUNNER`), on each repository where the gnome is set above
`off`. The binding holds no reviewer directory for it, and the gnome
needs no setting of its own for it. A process that names a gnome reads
a range, names no reviewer, and runs on a layer a clock fires; a gnome
the deployment does not hold, or one with no doctrine, refuses the
deployment. An allowance for the review names the gnome where it would
name a reviewer.

`profiles.toml` names sets of each reviewer's policies, one table for
each profile under the reviewer's id:

    [profile.pr-gnome.default]
    policies = ["CM-01", "ED-01"]

    [profile.pr-gnome.strict]
    policies = ["CM-01", "CM-02", "ED-01", "ED-02"]

A profile may name only policies its own reviewer holds, with a subject
the server renders and, for a checked policy, a check the server has. A
profile's name is lower case letters, digits and hyphens. Every reviewer
has `default`: where the file does not name it, it holds every policy
of the reviewer the server answers, so a binding with no `profiles.toml`
has one profile for each reviewer.

A binding may record instead in `standards.toml` what each repository
is held to, as the decision record "An adopter and an editor each
change one file" (ADR 013) proposes, and the server makes both files
from it:

    [gnome.repository]
    leave_out = ["CN-11"]

    [repository."example/handbook"]
    gnomes = ["pull-request", "repository"]
    strictness = "advise"
    leave_out = ["SC-02"]
    spend_per_pull_request = "0.50 USD"

    [periodic.security-stocktake]
    reviewer = "security"
    repositories = ["example/handbook"]
    every = "weekly"
    at = "SUN 23:30"
    spend = "2 USD"

    [periodic.read-the-documents]
    gnome = "repository"
    every = "weekly"
    at = "SUN 23:30"

A gnome's `leave_out` takes policies out of its `default` profile. A
repository's `leave_out` makes a profile named for what it leaves out,
such as `without-sc-02`. A periodic review that names a gnome in
place of a reviewer runs on each repository where that gnome is set
above `off`, so it names no repositories and no strictness, and its
`spend` is allowed on each of those repositories, in dollars with no
limit on turns. Each repository declares its own boundary on each
clock layer that reads it.

When a deployment that carries `standards.toml` is put in force, the
server applies what the file changed since the deployment it replaces.
A setting, an allowance or a boundary the file adds or alters is
written, and one it removes is switched off, revoked or withdrawn. The
first deployment that carries the file applies all of it. A setting an
operator makes on the settings page or with `bugflow set` stands until
the file changes that repository, and the page shows the file's
setting beside each that differs. `bugflow deploy-policies` prints a
line for each change the server applied.

A deployment that carries `standards.toml` needs neither of the other
two files. One that carries either as well is refused if it differs
from what the file makes. `bugflow standards` writes both files and
prints the commands that would make the database agree, for a binding
that still carries them; `bugflow standards --check` exits 1 when
either differs. The decision record leaves open whether the file
belongs in the binding or in each repository it judges.

In a binding without `standards.toml`, which repositories a gnome
judges is not the binding's: the server's operator sets each gnome on
each repository to a behaviour and one of its profiles (ADR 008). A
deployment that drops a profile a setting judges by is refused, unless
its `standards.toml` moves that setting, as is one that gives a layer a cadence a
boundary declared on it cannot take. `declarations.toml`, which named each
repository's policies before, is refused.

## The editor

A binding may carry an editor: the instructions a model follows to
write each review comment from the server's draft, and examples of
comments. The draft is one folded line for each finding, every finding
at the same weight. The editor writes what a reviewer would have
written: the few things the author must act on, in the order they
matter, in plain words, with the passage quoted where the author needs
to find it. One editor speaks for every reviewer on a server, so it is
the binding's and not a gnome's. A binding without one posts the draft.

`pr-comment-editor.md` is a header, a line of three dashes, and the instructions:

    model_class: medium
    ---
    You edit the draft of a review comment ...

- `model_class`: the class of model that follows the instructions,
  `small`, `medium` or `large`. Required.

Each file under `pr-comment-editor/examples/` is one example: a header, a line of
three dashes, and a comment. The file is named `good-NN-name.md` for a
comment to write like and `bad-NN-name.md` for one not to, and its one
header line says why:

    why: One thing to fix, named first, with what to do about it.
    ---
    The commit changes two things; split the retry out so each can be
    reverted alone.

The examples are given to the model with the instructions, in path
order, each with its `why`, and the model is given the draft with the
pull request's title and description. They are the editor's cases:
when a comment lands badly, the comment and why go in as a bad
example, and the next comment is written against it. [What a review
says](review.md) says what the editor writes and where it is kept.

## Deployment

A deployment is one commit of the repository, sent whole through
`POST /api/policy-deployments` by `bugflow deploy-policies` from the
repository's own pipeline, or installed on the host by `bugflow
install-policies`. Every problem in it is reported at once. With
`--check` the server parses and stores nothing. `docs/deploying.md` says
how a pipeline signs in.

On a server with several tenants, each binding is one tenant's and its
pipeline passes `--tenant`; the deployment is put in force for that
tenant alone (ADR 011). The server refuses a deployment that gives a
layer a cadence another tenant's deployment in force gives it
otherwise. Two tenants may hold a reviewer of one id (ADR 012).

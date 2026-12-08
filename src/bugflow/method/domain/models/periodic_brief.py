"""The brief of a periodic review, written from a gnome.

A process on a clock may name a gnome in place of a reviewer. The
server then writes what the reviewer is asked: a fixed opening for a
review of a range, the gnome's own ``periodic.md`` if it has one, the
gnome's doctrine, and the instructions of each of its policies. No
reviewer directory is written or copied for it, and the brief follows
the gnome when the gnome changes.
"""

from collections.abc import Mapping

from bugflow.method.domain.models.doctrine import Doctrine
from bugflow.method.domain.models.policy_text import PolicyText

#: What every periodic review is told first.
OPENING = """\
You are reviewing the repository checked out here against the doctrine
that follows these instructions. Nobody is watching: what you write is
the whole of your answer, and no question you ask will be read.

The repository is checked out at the commit the last review read. The
head commit is named in the message that follows. Fetch it:

    git fetch origin <head>
    git checkout <head>

The doctrine is the standard. After it come the policies, which say how
each judgement is made and what grade each finding carries. Apply them
as a judge would, to every document in the repository that a reader
reads. A policy's instructions speak of evidence a pull request gives;
read them as applying to the files you read.

Report every passage that breaks a clause. For each, give `where` as
the file path and the heading it sits under, `quote` as the words
copied exactly from the file, `claim` as one sentence saying which
clause it breaks and why, and `kind` as the clause id. Report a passage
once, under the clause it breaks most plainly.

In the write-up, say which files carry no finding and which carry the
most. Say nothing about earlier reviews: you have not read them, and
the server compares this reading with the last."""


def periodic_brief(
    gnome: str,
    doctrine: Doctrine,
    policies: Mapping[str, PolicyText],
    own: str | None = None,
) -> str:
    """The brief for a periodic review by the gnome: the opening, the
    gnome's ``periodic.md`` text if it has one, the doctrine, then each
    policy's summary and instructions, in policy id order."""
    parts = [OPENING]
    if own and own.strip():
        parts.append(own.strip("\n"))
    parts.append(f"# The doctrine of the {gnome} gnome\n\n{doctrine.text}")
    parts.append(
        "# The policies\n\n"
        + "\n\n".join(
            f"## {policy_id}: {policy.summary}\n\n{policy.instructions}"
            for policy_id, policy in sorted(policies.items())
        )
    )
    return "\n\n".join(part.strip("\n") for part in parts) + "\n"

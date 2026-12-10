"""What the editor of a review comment is given, and what it gives
back.

A server's draft of a comment is every reviewer's part, one folded
line for each finding. The editor, whose instructions and examples the
binding holds, writes from it the comment the author reads. The draft
is kept beside what was posted, so what the editor dropped or changed
can be read later.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from bugflow.review.domain.models.judgement import JudgeExchange
from bugflow.shared.domain.models.call_record import CallRecord


@dataclass(frozen=True, kw_only=True)
class CommentDraft:
    """The draft the editor is given: the parts of the comment, without
    the markers the server reads, and the pull request's title and
    description for context."""

    text: str
    #: The reviewers whose parts the draft holds, in the draft's order.
    reviewers: tuple[str, ...]
    title: str = ""
    description: str = ""


@dataclass(frozen=True, kw_only=True)
class EditedComment:
    """What the editor wrote, the model that wrote it, and the calls
    made to write it, which the caller records."""

    text: str
    model: str | None = None
    calls: tuple[CallRecord, ...] = ()
    #: The request the editor sent and the answer it got, whole, which
    #: the caller archives as a judge's are. None where nothing was
    #: answered.
    exchange: JudgeExchange | None = None


#: What the editor answers when nothing in the draft is worth the
#: author's reading. The server posts no comment for it.
NOTHING_TO_RAISE = "Nothing to raise."


def says_nothing_to_raise(text: str) -> bool:
    """Whether the editor's answer is ``NOTHING_TO_RAISE``, read without
    regard to case, emphasis or the closing full stop."""
    plain = text.strip().strip("*_").strip().rstrip(".").strip()
    return plain.casefold() == NOTHING_TO_RAISE.rstrip(".").casefold()


def ends_with_nothing_to_raise(text: str) -> bool:
    """Whether the editor's answer closes with ``NOTHING_TO_RAISE``
    after other text, as an editor does that gives its reasons for
    dropping each point and then withdraws them all."""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return len(lines) > 1 and says_nothing_to_raise(lines[-1])


#: A link, whose letters are an address's and not the text's.
_LINK = re.compile(r"""https?://[^\s<>"')\]]+""")


def scripts(text: str) -> Counter[str]:
    """How many of the text's letters are in each script, by the
    script's name as Unicode gives it, such as ``LATIN`` or
    ``CYRILLIC``. The letters of links are not counted."""
    return Counter(
        unicodedata.name(ch, "UNKNOWN").split()[0]
        for ch in _LINK.sub(" ", text)
        if ch.isalpha()
    )


#: The least share of the draft's letters that the script of the
#: editor's answer may hold. A draft's own words are the server's, in
#: one script; the passages it quotes may be in another.
SCRIPT_SHARE = 0.25


def foreign_script(edited: str, draft: str) -> str | None:
    """The script most of the editor's answer is written in, if it
    holds less than ``SCRIPT_SHARE`` of the draft's letters, so the
    author may not be able to read it. None if the answer is in a
    script the draft is written or quotes in."""
    written = scripts(edited)
    if not written:
        return None
    ((main, _),) = written.most_common(1)
    held = scripts(draft)
    total = sum(held.values())
    if total and held[main] / total >= SCRIPT_SHARE:
        return None
    return main

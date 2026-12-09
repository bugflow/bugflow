"""``bugflow standards``: check a binding's ``standards.toml`` (ADR
013), which ``standards_file`` reads, against the gnomes the binding
holds.

The server makes each gnome's profiles and the pace layers from the
file, and applies the settings, allowances and boundaries it asks for
when its deployment is put in force. A binding carries neither
``profiles.toml`` nor ``pace-layers.toml``: the server refuses a new
deployment that carries one. The command writes nothing and changes no
database.
"""

import sys
from pathlib import Path
from typing import TextIO

from bugflow.method.infrastructure.reviewer_packages import (
    MANIFESTS,
    parse_agent,
)
from bugflow.method.infrastructure.standards_file import (
    PACE_LAYERS,
    PROFILES,
    STANDARDS,
    StandardsError,
    derive,
    parse_standards,
)

# What the binding holds


def gnome_policies(directory: Path) -> dict[str, tuple[str, ...]]:
    """Each reviewer's policies, by agent id, from the manifests in the
    directories under ``directory``."""
    held: dict[str, tuple[str, ...]] = {}
    for sub in sorted(path for path in directory.iterdir() if path.is_dir()):
        manifest = next(
            (sub / n for n in MANIFESTS if (sub / n).is_file()), None
        )
        if manifest is None:
            continue
        try:
            agent = parse_agent(manifest, manifest.read_text())
        except ValueError as exc:
            raise StandardsError(f"{sub.name}/{exc}") from exc
        held[agent.agent_id] = agent.policies
    return held


# The command


def run_standards(
    directory: Path,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Check the binding's ``standards.toml``.

    Returns 0 if the server can make what the file asks for from the
    gnomes the binding holds, 1 if the binding also carries a file the
    server makes, and 2 if ``standards.toml`` cannot be read or names
    what the binding does not hold.
    """
    err = err or sys.stderr
    source = directory / STANDARDS
    if not source.is_file():
        print(f"{directory} holds no {STANDARDS}", file=err)
        return 2
    try:
        derive(parse_standards(source.read_text()), gnome_policies(directory))
    except StandardsError as exc:
        print(exc, file=err)
        return 2
    carried = [
        name for name in (PROFILES, PACE_LAYERS) if (directory / name).exists()
    ]
    for name in carried:
        print(
            f"{name}: the server makes it from {STANDARDS}, and refuses a "
            "deployment that carries it; delete it",
            file=err,
        )
    return 1 if carried else 0

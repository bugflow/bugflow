"""Record a setting removed (ADR 008).

``gnome_setting_change`` gains ``held``: false where the change removed
the repository's setting of the gnome, which leaves it ``off``, and
true where it set one. Every row already held set one, and the column
keeps that default so a program older than the script writes rows that
are still true.

The downgrade deletes the rows of removals, which the previous release
cannot tell from a gnome set ``off``, and drops the column.
"""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"

_CHANGE = "gnome_setting_change"


def upgrade() -> None:
    op.add_column(
        _CHANGE,
        sa.Column(
            "held", sa.Boolean, nullable=False, server_default=sa.true()
        ),
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM {_CHANGE} WHERE NOT held")
    op.drop_column(_CHANGE, "held")

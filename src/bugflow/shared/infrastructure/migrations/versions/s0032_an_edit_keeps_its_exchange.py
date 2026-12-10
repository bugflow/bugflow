"""Keep the editor's request and answer.

``comment_edit`` gains ``exchange_id``: the id the editor's exchange is
archived under in ``judge_exchange``, as a judge's is. Edits recorded
before the script have none.
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"


def upgrade() -> None:
    op.add_column("comment_edit", sa.Column("exchange_id", sa.Text))


def downgrade() -> None:
    op.drop_column("comment_edit", "exchange_id")

"""Give each stocktake a tenant.

``stocktake`` gains ``tenant``, so that a layer's mark on a repository
is one tenant's, and two tenants that take stock of one repository on
layers of one name each cover the whole period since their own last
stocktake.

A stocktake already there is given the tenant that holds the policy
deployment its journal row is stamped with. One whose row has no stamp,
or whose deployment no tenant or several hold, is ``default``'s, the
tenant of a server that names none. The column keeps that default, so a
program older than the script writes rows that are still that tenant's.

The downgrade drops the column. The previous release reads every
tenant's marks as one layer's, as it did before.
"""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"

DEFAULT = "default"


def upgrade() -> None:
    op.add_column(
        "stocktake",
        sa.Column("tenant", sa.Text, nullable=False, server_default=DEFAULT),
    )
    op.execute(
        """
        UPDATE stocktake s
           SET tenant = held.tenant
          FROM stocktake_journal j
          JOIN (SELECT repository, commit, min(tenant) AS tenant
                  FROM policy_deployment
                 GROUP BY repository, commit
                HAVING count(*) = 1) held
            ON held.repository = j.policy_repository
           AND held.commit = j.policy_commit
         WHERE j.event_id = s.event_id
        """
    )


def downgrade() -> None:
    op.drop_column("stocktake", "tenant")

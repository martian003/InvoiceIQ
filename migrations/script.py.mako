"""${message}."""

import sqlalchemy as sa
from alembic import op
${imports if imports else ""}

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    """Apply forward schema changes."""
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """Reverse schema changes."""
    ${downgrades if downgrades else "pass"}


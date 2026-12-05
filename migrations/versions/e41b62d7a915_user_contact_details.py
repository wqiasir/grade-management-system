"""Add optional user contact details.

Revision ID: e41b62d7a915
Revises: c3f1a9d24b70
"""
from alembic import op
import sqlalchemy as sa

revision = "e41b62d7a915"
down_revision = "c3f1a9d24b70"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user", sa.Column("email", sa.String(length=254), nullable=True))
    op.add_column("user", sa.Column("phone", sa.String(length=32), nullable=True))


def downgrade():
    with op.batch_alter_table("user") as batch_op:
        batch_op.drop_column("phone")
        batch_op.drop_column("email")

"""Add teaching week range to courses."""
from alembic import op
import sqlalchemy as sa

revision = "d4e7a92c1380"
down_revision = "b6f0d8224791"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("course") as batch:
        batch.add_column(sa.Column("start_week", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("end_week", sa.Integer(), nullable=False, server_default="20"))
        batch.create_check_constraint("ck_course_weeks", "start_week >= 1 AND end_week <= 20 AND start_week <= end_week")


def downgrade():
    with op.batch_alter_table("course") as batch:
        batch.drop_constraint("ck_course_weeks", type_="check")
        batch.drop_column("end_week")
        batch.drop_column("start_week")

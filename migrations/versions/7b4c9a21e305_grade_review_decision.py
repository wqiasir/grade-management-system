"""保存教师对成绩复查的结论。"""
from alembic import op
import sqlalchemy as sa

revision = "7b4c9a21e305"
down_revision = "af20c8d91537"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("grade_review", sa.Column("decision", sa.String(16), nullable=True))


def downgrade():
    with op.batch_alter_table("grade_review") as batch_op:
        batch_op.drop_column("decision")

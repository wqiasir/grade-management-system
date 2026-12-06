"""保存学生成绩复查已读状态。"""
from alembic import op
import sqlalchemy as sa

revision = "af20c8d91537"
down_revision = "f15a03d4c821"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "grade_review_read",
        sa.Column("review_id", sa.Integer(), sa.ForeignKey("grade_review.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade():
    op.drop_table("grade_review_read")

"""成绩变更记录。 Revision: 9d72e04b8a11, revises e41b62d7a915."""
from alembic import op
import sqlalchemy as sa

revision = "9d72e04b8a11"
down_revision = "e41b62d7a915"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "score_change",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("enrollment_id", sa.Integer(), nullable=False),
        sa.Column("student_sno", sa.String(32), nullable=False),
        sa.Column("student_name", sa.String(64), nullable=False),
        sa.Column("exam_type", sa.String(32), nullable=False),
        sa.Column("old_score", sa.Float()),
        sa.Column("new_score", sa.Float()),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("actor_name", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_score_change_course_id", "score_change", ["course_id"])


def downgrade():
    op.drop_index("ix_score_change_course_id", table_name="score_change")
    op.drop_table("score_change")

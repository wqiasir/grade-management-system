"""保存成绩复查申请及历史快照。"""
from alembic import op
import sqlalchemy as sa

revision = "f15a03d4c821"
down_revision = "d4e7a92c1380"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "grade_review",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("course.id", ondelete="SET NULL")),
        sa.Column("student_user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="SET NULL")),
        sa.Column("pending_enrollment_id", sa.Integer(), sa.ForeignKey("enrollment.id", ondelete="RESTRICT")),
        sa.Column("course_code", sa.String(32), nullable=False),
        sa.Column("course_name", sa.String(128), nullable=False),
        sa.Column("semester", sa.String(32), nullable=False),
        sa.Column("student_sno", sa.String(32), nullable=False),
        sa.Column("student_name", sa.String(64), nullable=False),
        sa.Column("exam_type", sa.String(32), nullable=False),
        sa.Column("score_snapshot", sa.Float(), nullable=False),
        sa.Column("regular_snapshot", sa.Float()),
        sa.Column("midterm_snapshot", sa.Float()),
        sa.Column("final_snapshot", sa.Float()),
        sa.Column("weight_regular_snapshot", sa.Integer()),
        sa.Column("weight_midterm_snapshot", sa.Integer()),
        sa.Column("weight_final_snapshot", sa.Integer()),
        sa.Column("description", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("response", sa.String(1000)),
        sa.Column("handler_name", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("handled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending', 'completed')", name="ck_grade_review_status"),
        sa.CheckConstraint("(status = 'pending' AND pending_enrollment_id IS NOT NULL) OR (status = 'completed' AND pending_enrollment_id IS NULL)", name="ck_grade_review_pending"),
        sa.UniqueConstraint("pending_enrollment_id", name="uq_grade_review_pending"),
    )
    op.create_index("ix_grade_review_course_id", "grade_review", ["course_id"])
    op.create_index("ix_grade_review_student_user_id", "grade_review", ["student_user_id"])


def downgrade():
    op.drop_index("ix_grade_review_student_user_id", table_name="grade_review")
    op.drop_index("ix_grade_review_course_id", table_name="grade_review")
    op.drop_table("grade_review")

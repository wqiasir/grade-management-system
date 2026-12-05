"""Add course enrollment rules and grade publication.

Revision ID: a71c4e92b603
Revises: e41b62d7a915
"""
from alembic import op
import sqlalchemy as sa

revision = "a71c4e92b603"
down_revision = "e41b62d7a915"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("course") as batch:
        batch.add_column(sa.Column("grades_published", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("enrollment_start", sa.DateTime()))
        batch.add_column(sa.Column("enrollment_end", sa.DateTime()))
        batch.add_column(sa.Column("weekday", sa.Integer()))
        batch.add_column(sa.Column("class_start", sa.Time()))
        batch.add_column(sa.Column("class_end", sa.Time()))
        batch.add_column(sa.Column("location", sa.String(128)))
        batch.add_column(sa.Column("prerequisite_id", sa.Integer()))
        batch.create_foreign_key("fk_course_prerequisite", "course", ["prerequisite_id"], ["id"])


def downgrade():
    with op.batch_alter_table("course") as batch:
        batch.drop_constraint("fk_course_prerequisite", type_="foreignkey")
        for column in ("prerequisite_id", "location", "class_end", "class_start", "weekday", "enrollment_end", "enrollment_start", "grades_published"):
            batch.drop_column(column)

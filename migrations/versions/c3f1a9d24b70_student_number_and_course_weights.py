"""学生学号新格式（8 位）+ 课程总评成绩占比

Revision ID: c3f1a9d24b70
Revises: fba8e95c58f8
Create Date: 2026-11-19 13:05:00.000000

变更内容：
1. ``course`` 增加 ``weight_regular / weight_midterm / weight_final`` 三个占比字段，
   默认 30 / 30 / 40（合计 100%），并加 CHECK 约束保证单项 0~100、合计 100；
2. 把本地已有的旧学号 ``[4 位年份][2 位班级号][3 位序号]`` 平移为
   ``[年份后两位][01 计算机学院][2 位班级号][2 位班内序号]``，
   学生登录用户名与旧学号相同的同步更新。
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3f1a9d24b70'
down_revision = 'fba8e95c58f8'
branch_labels = None
depends_on = None

COLLEGE_CODE = "01"


def _student_number_changes(upgrade: bool):
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT s.id, s.user_id, s.sno, u.username "
            "FROM student s JOIN user u ON u.id = s.user_id"
        )
    ).fetchall()

    changes = []
    targets = set()
    for student_id, user_id, sno, username in rows:
        sno = str(sno or "")
        if upgrade and len(sno) == 9 and sno.isascii() and sno.isdigit():
            if sno[6] != "0":
                raise RuntimeError(f"学号迁移冲突：{sno} 的班内序号无法用两位表示。")
            target = f"{sno[2:4]}{COLLEGE_CODE}{sno[4:6]}{sno[7:9]}"
        elif not upgrade and len(sno) == 8 and sno.isascii() and sno.isdigit() and sno[2:4] == COLLEGE_CODE:
            target = f"20{sno[0:2]}{sno[4:6]}0{sno[6:8]}"
        else:
            continue
        if target in targets or bind.execute(
            sa.text("SELECT 1 FROM student WHERE sno = :sno AND id <> :id"),
            {"sno": target, "id": student_id},
        ).first():
            raise RuntimeError(f"学号迁移冲突：{sno} -> {target}，请先处理重复学号。")
        if username == sno and bind.execute(
            sa.text("SELECT 1 FROM user WHERE username = :username AND id <> :id"),
            {"username": target, "id": user_id},
        ).first():
            raise RuntimeError(f"学号迁移冲突：用户名 {target} 已被占用，请先处理。")
        targets.add(target)
        changes.append((student_id, user_id, sno, username, target))
    return changes


def _apply_student_number_changes(changes):
    bind = op.get_bind()
    for student_id, user_id, sno, username, target in changes:
        bind.execute(
            sa.text("UPDATE student SET sno = :sno WHERE id = :id"),
            {"sno": target, "id": student_id},
        )
        if username == sno:
            bind.execute(
                sa.text("UPDATE user SET username = :username WHERE id = :id"),
                {"username": target, "id": user_id},
            )


def upgrade():
    changes = _student_number_changes(upgrade=True)
    with op.batch_alter_table("course", schema=None) as batch_op:
        batch_op.add_column(sa.Column("weight_regular", sa.Integer(), nullable=False, server_default="30"))
        batch_op.add_column(sa.Column("weight_midterm", sa.Integer(), nullable=False, server_default="30"))
        batch_op.add_column(sa.Column("weight_final", sa.Integer(), nullable=False, server_default="40"))
        batch_op.create_check_constraint(
            "ck_course_weight_regular", "weight_regular >= 0 AND weight_regular <= 100"
        )
        batch_op.create_check_constraint(
            "ck_course_weight_midterm", "weight_midterm >= 0 AND weight_midterm <= 100"
        )
        batch_op.create_check_constraint(
            "ck_course_weight_final", "weight_final >= 0 AND weight_final <= 100"
        )
        batch_op.create_check_constraint(
            "ck_course_weight_sum", "weight_regular + weight_midterm + weight_final = 100"
        )

    _apply_student_number_changes(changes)


def downgrade():
    _apply_student_number_changes(_student_number_changes(upgrade=False))

    with op.batch_alter_table("course", schema=None) as batch_op:
        batch_op.drop_constraint("ck_course_weight_sum", type_="check")
        batch_op.drop_constraint("ck_course_weight_final", type_="check")
        batch_op.drop_constraint("ck_course_weight_midterm", type_="check")
        batch_op.drop_constraint("ck_course_weight_regular", type_="check")
        batch_op.drop_column("weight_final")
        batch_op.drop_column("weight_midterm")
        batch_op.drop_column("weight_regular")

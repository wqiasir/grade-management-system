"""统计报表蓝图（精简优化版）。"""
from __future__ import annotations

from flask import Blueprint, g, render_template
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .decorators import ROLE_LABELS, login_required, role_label, role_required
from .extensions import db
from .models import Course, Enrollment, Student, Teacher

bp = Blueprint("report", __name__, url_prefix="/report")

PASS_SCORE = 60.0
NO_COURSE_ID = -1

#: R9 分数段分布的固定分箱（左闭右开，最后一箱右闭）
SCORE_BINS: tuple[tuple[str, float, float], ...] = (
    ("<60", 0.0, 60.0),
    ("60~69", 60.0, 70.0),
    ("70~79", 70.0, 80.0),
    ("80~89", 80.0, 90.0),
    ("90~100", 90.0, 100.0001),
)


def _visible_course_ids(user) -> list[int] | None:
    """获取当前用户可见的课程 id 列表；None 表示全校不限制。"""
    if user.role == "admin":
        return None
    if user.role == "teacher" and user.teacher:
        return list(db.session.scalars(select(Course.id).where(Course.teacher_id == user.teacher.id)))
    if user.role == "student" and user.student:
        return list(db.session.scalars(select(Enrollment.course_id).where(Enrollment.student_id == user.student.id)))
    return []


def _distribution(score_values) -> list[dict]:
    """按 SCORE_BINS 分箱统计分数段人数（R9 图表数据源）。"""
    counts = [0] * len(SCORE_BINS)
    for value in score_values:
        for i, (_, low, high) in enumerate(SCORE_BINS):
            if low <= value < high:
                counts[i] += 1
                break
    return [{"label": SCORE_BINS[i][0], "count": counts[i]} for i in range(len(SCORE_BINS))]


@bp.get("/overview")
@role_required("admin", "teacher", "student")
@login_required
def overview():
    user = g.user
    visible = _visible_course_ids(user)
    scope_ids = [NO_COURSE_ID] if visible == [] else visible

    # 1. 课程列表查询
    course_stmt = select(Course).order_by(Course.semester, Course.code)
    if scope_ids is not None:
        course_stmt = course_stmt.where(Course.id.in_(scope_ids))
    courses = db.session.scalars(course_stmt).all()

    # 所有统计共用同一组选课记录和课程加权总评。
    enrollment_stmt = select(Enrollment).options(
        selectinload(Enrollment.scores), selectinload(Enrollment.student)
    ).where(Enrollment.course_id.in_([c.id for c in courses]))
    if user.role == "student":
        enrollment_stmt = enrollment_stmt.where(Enrollment.student_id == (user.student.id if user.student else -1))
    enrollments = db.session.scalars(enrollment_stmt).all()
    course_map = {course.id: course for course in courses}
    enrolled_map = {course.id: 0 for course in courses}
    values_by_course = {course.id: [] for course in courses}
    values_by_class = {}
    for enrollment in enrollments:
        enrolled_map[enrollment.course_id] += 1
        if user.role == "student" and not course_map[enrollment.course_id].grades_published:
            continue
        total = course_map[enrollment.course_id].weighted_total(
            {score.exam_type: score.score for score in enrollment.scores}
        )
        if total is not None:
            values_by_course[enrollment.course_id].append(total)
            if user.role in ("admin", "teacher"):
                values_by_class.setdefault(enrollment.student.class_name or "未分班", []).append(total)

    def stats(values):
        count = len(values)
        return {
            "graded": count,
            "average": round(sum(values) / count, 2) if count else None,
            "pass_rate": round(sum(value >= PASS_SCORE for value in values) / count * 100, 1) if count else 0.0,
        }

    course_stats = [
        {"course": course, "enrolled": enrolled_map[course.id], **stats(values_by_course[course.id])}
        for course in courses
    ]
    score_values = [value for values in values_by_course.values() for value in values]
    totals = stats(score_values)
    distribution = _distribution(score_values)
    course_chart = [
        {"label": s["course"].code, "name": s["course"].name, "average": s["average"]}
        for s in course_stats if s["average"] is not None
    ]

    class_ranking = [{"class_name": name, **stats(values)} for name, values in values_by_class.items()]
    class_ranking.sort(key=lambda r: (-r["average"], r["class_name"]))

    # 4. 人数维度统计
    if user.role == "admin":
        student_count = int(db.session.scalar(select(func.count()).select_from(Student)) or 0)
        teacher_count = int(db.session.scalar(select(func.count()).select_from(Teacher)) or 0)
    elif user.role == "teacher":
        student_count = int(db.session.scalar(
            select(func.count(func.distinct(Enrollment.student_id))).where(Enrollment.course_id.in_(scope_ids or [NO_COURSE_ID]))
        ) or 0)
        teacher_count = 1 if user.teacher else 0
    else:
        student_count = 1 if user.student else 0
        teacher_count = len({c.teacher_id for c in courses if c.teacher_id})

    summary = {
        "courses": len(courses),
        "students": student_count,
        "teachers": teacher_count,
        **totals,
        "pass_score": PASS_SCORE,
    }

    scope_hint = {
        "admin": "全校范围",
        "teacher": "仅你授课的课程",
        "student": "仅你本人的选课与成绩",
    }.get(user.role, "无可见范围")

    return render_template(
        "report/overview.html",
        summary=summary,
        course_stats=course_stats,
        scope_hint=scope_hint,
        role_label=role_label(user.role),
        role_labels=ROLE_LABELS,
        distribution=distribution,
        course_chart=course_chart,
        class_ranking=class_ranking,
    )


__all__ = ["PASS_SCORE", "SCORE_BINS", "bp"]

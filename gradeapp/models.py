"""数据模型（第 5 节，已冻结的 6 张表）。"""
from __future__ import annotations

from datetime import datetime, timezone, time
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Time,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db

ROLES: tuple[str, ...] = ("admin", "teacher", "student")
EXAM_TYPES: tuple[str, ...] = ("平时", "期中", "期末")

#: 总评成绩构成：考核类型 → 课程表字段名（教师可在课程详情页调整占比）
WEIGHT_FIELDS: dict[str, str] = {
    "平时": "weight_regular",
    "期中": "weight_midterm",
    "期末": "weight_final",
}
#: 新建课程的默认占比（合计 100%）：平时 30% + 期中 30% + 期末 40%
DEFAULT_WEIGHTS: dict[str, int] = {"平时": 30, "期中": 30, "期末": 40}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(db.Model):
    __tablename__ = "user"
    __table_args__ = (CheckConstraint("role IN ('admin', 'teacher', 'student')", name="ck_user_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    real_name: Mapped[str] = mapped_column(String(64), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(254))
    phone: Mapped[Optional[str]] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    student: Mapped[Optional["Student"]] = relationship(back_populates="user", uselist=False, cascade="all, delete-orphan")
    teacher: Mapped[Optional["Teacher"]] = relationship(back_populates="user", uselist=False, cascade="all, delete-orphan")

    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password_hash, raw_password)

    def deactivation_blocker(self, actor: Optional["User"] = None) -> Optional[str]:
        if actor is not None and actor.id == self.id:
            return "不能停用当前登录的账号。"
        if self.role == "admin":
            others = db.session.scalar(
                select(func.count()).select_from(User)
                .where(User.role == "admin", User.is_active.is_(True), User.id != self.id)
            )
            if not others:
                return "系统必须保留至少一个可用的管理员账号。"
        return None

    def __repr__(self) -> str:  # pragma: no cover
        return f"<User {self.username} ({self.role})>"


class Student(db.Model):
    __tablename__ = "student"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), unique=True, nullable=False)
    sno: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    gender: Mapped[Optional[str]] = mapped_column(String(8))
    class_name: Mapped[Optional[str]] = mapped_column(String(64))
    enroll_year: Mapped[Optional[int]] = mapped_column(Integer)

    user: Mapped["User"] = relationship(back_populates="student")
    enrollments: Mapped[list["Enrollment"]] = relationship(back_populates="student", cascade="all, delete-orphan")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Student {self.sno} {self.name}>"


class Teacher(db.Model):
    __tablename__ = "teacher"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), unique=True, nullable=False)
    tno: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(32))
    department: Mapped[Optional[str]] = mapped_column(String(64))

    user: Mapped["User"] = relationship(back_populates="teacher")
    courses: Mapped[list["Course"]] = relationship(back_populates="teacher")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Teacher {self.tno} {self.name}>"


class Course(db.Model):
    __tablename__ = "course"
    __table_args__ = (
        CheckConstraint("start_week >= 1 AND end_week <= 20 AND start_week <= end_week", name="ck_course_weeks"),
        CheckConstraint("weight_regular >= 0 AND weight_regular <= 100", name="ck_course_weight_regular"),
        CheckConstraint("weight_midterm >= 0 AND weight_midterm <= 100", name="ck_course_weight_midterm"),
        CheckConstraint("weight_final >= 0 AND weight_final <= 100", name="ck_course_weight_final"),
        CheckConstraint(
            "weight_regular + weight_midterm + weight_final = 100",
            name="ck_course_weight_sum",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    credit: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    hours: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    teacher_id: Mapped[Optional[int]] = mapped_column(ForeignKey("teacher.id"))
    semester: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    weight_regular: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default="30")
    weight_midterm: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default="30")
    weight_final: Mapped[int] = mapped_column(Integer, nullable=False, default=40, server_default="40")
    grades_published: Mapped[bool] = mapped_column(default=True, server_default="1", nullable=False)
    enrollment_start: Mapped[Optional[datetime]] = mapped_column(DateTime)
    enrollment_end: Mapped[Optional[datetime]] = mapped_column(DateTime)
    weekday: Mapped[Optional[int]] = mapped_column(Integer)
    start_week: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    end_week: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    class_start: Mapped[Optional[time]] = mapped_column(Time)
    class_end: Mapped[Optional[time]] = mapped_column(Time)
    location: Mapped[Optional[str]] = mapped_column(String(128))
    prerequisite_id: Mapped[Optional[int]] = mapped_column(ForeignKey("course.id"))

    teacher: Mapped[Optional["Teacher"]] = relationship(back_populates="courses")
    enrollments: Mapped[list["Enrollment"]] = relationship(back_populates="course", cascade="all, delete-orphan")
    prerequisite: Mapped[Optional["Course"]] = relationship(remote_side=[id])

    def schedule_overlaps(self, other: "Course") -> bool:
        return bool(
            self.semester == other.semester and self.weekday and self.weekday == other.weekday
            and self.class_start and self.class_end and other.class_start and other.class_end
            and self.class_start < other.class_end and other.class_start < self.class_end
            and (self.start_week if self.start_week is not None else 1) <= (other.end_week if other.end_week is not None else 20)
            and (other.start_week if other.start_week is not None else 1) <= (self.end_week if self.end_week is not None else 20)
        )

    @property
    def weights(self) -> dict[str, int]:
        """当前课程的总评占比：``{"平时": 30, "期中": 30, "期末": 40}``。"""
        return {exam_type: int(getattr(self, field)) for exam_type, field in WEIGHT_FIELDS.items()}

    def weight_of(self, exam_type: str) -> int:
        return int(getattr(self, WEIGHT_FIELDS[exam_type]))

    def weighted_total(self, scores_by_type: dict[str, float]) -> float | None:
        """按占比计算总评；三种考核成绩不齐时返回 ``None``（不拿缺失项当 0 分）。"""
        if any(exam_type not in scores_by_type for exam_type in EXAM_TYPES):
            return None
        total = sum(
            float(scores_by_type[exam_type]) * self.weight_of(exam_type) / 100
            for exam_type in EXAM_TYPES
        )
        return round(total, 1)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Course {self.code} {self.name}>"


class Enrollment(db.Model):
    __tablename__ = "enrollment"
    __table_args__ = (UniqueConstraint("student_id", "course_id", name="uq_enrollment_student_course"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("student.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True)
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    student: Mapped["Student"] = relationship(back_populates="enrollments")
    course: Mapped["Course"] = relationship(back_populates="enrollments")
    scores: Mapped[list["Score"]] = relationship(back_populates="enrollment", cascade="all, delete-orphan")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Enrollment student={self.student_id} course={self.course_id}>"


class Score(db.Model):
    __tablename__ = "score"
    __table_args__ = (
        UniqueConstraint("enrollment_id", "exam_type", name="uq_score_enrollment_exam_type"),
        CheckConstraint("score >= 0 AND score <= 100", name="ck_score_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollment.id", ondelete="CASCADE"), nullable=False, index=True)
    exam_type: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    updated_by: Mapped[Optional[int]] = mapped_column(ForeignKey("user.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    enrollment: Mapped["Enrollment"] = relationship(back_populates="scores")
    updated_by_user: Mapped[Optional["User"]] = relationship(foreign_keys=[updated_by])

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Score enrollment={self.enrollment_id} {self.exam_type}={self.score}>"


class ScoreChange(db.Model):
    __tablename__ = "score_change"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    enrollment_id: Mapped[int] = mapped_column(Integer, nullable=False)
    student_sno: Mapped[str] = mapped_column(String(32), nullable=False)
    student_name: Mapped[str] = mapped_column(String(64), nullable=False)
    exam_type: Mapped[str] = mapped_column(String(32), nullable=False)
    old_score: Mapped[Optional[float]] = mapped_column(Float)
    new_score: Mapped[Optional[float]] = mapped_column(Float)
    actor_id: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class GradeReview(db.Model):
    __tablename__ = "grade_review"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'completed')", name="ck_grade_review_status"),
        CheckConstraint("(status = 'pending' AND pending_enrollment_id IS NOT NULL) OR (status = 'completed' AND pending_enrollment_id IS NULL)", name="ck_grade_review_pending"),
        UniqueConstraint("pending_enrollment_id", name="uq_grade_review_pending"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[Optional[int]] = mapped_column(ForeignKey("course.id", ondelete="SET NULL"), index=True)
    student_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"), index=True)
    pending_enrollment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("enrollment.id", ondelete="RESTRICT"))
    course_code: Mapped[str] = mapped_column(String(32), nullable=False)
    course_name: Mapped[str] = mapped_column(String(128), nullable=False)
    semester: Mapped[str] = mapped_column(String(32), nullable=False)
    student_sno: Mapped[str] = mapped_column(String(32), nullable=False)
    student_name: Mapped[str] = mapped_column(String(64), nullable=False)
    exam_type: Mapped[str] = mapped_column(String(32), nullable=False)
    score_snapshot: Mapped[float] = mapped_column(Float, nullable=False)
    regular_snapshot: Mapped[Optional[float]] = mapped_column(Float)
    midterm_snapshot: Mapped[Optional[float]] = mapped_column(Float)
    final_snapshot: Mapped[Optional[float]] = mapped_column(Float)
    weight_regular_snapshot: Mapped[Optional[int]] = mapped_column(Integer)
    weight_midterm_snapshot: Mapped[Optional[int]] = mapped_column(Integer)
    weight_final_snapshot: Mapped[Optional[int]] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    decision: Mapped[Optional[str]] = mapped_column(String(16))
    response: Mapped[Optional[str]] = mapped_column(String(1000))
    handler_name: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


MODELS: tuple[type[db.Model], ...] = (User, Student, Teacher, Course, Enrollment, Score, ScoreChange, GradeReview)

__all__ = [
    "ROLES",
    "EXAM_TYPES",
    "WEIGHT_FIELDS",
    "DEFAULT_WEIGHTS",
    "MODELS",
    "User",
    "Student",
    "Teacher",
    "Course",
    "Enrollment",
    "Score",
    "ScoreChange",
    "GradeReview",
    "utcnow",
]

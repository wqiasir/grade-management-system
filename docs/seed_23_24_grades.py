# -*- coding: utf-8 -*-
"""一次性：为 2023、2024 级补充完整学生数据（基本信息 / 选课 / 成绩 / 课表）。

背景：数据库原本只有 2025、2026 级共 4 个班、100 名学生。本脚本再补
2023 级（计算机2301/2302）与 2024 级（计算机2401/2402）两个年级四个班，
每班约 25 人，补齐他们从入学到当前学期（2026-2027-1）的全部：

  - 基本信息：user 账号 + student 档案；密码 = 默认密码（姓名拼音首字母 + 学号）
  - 选课：enrollment（同年级两班共享公共课，部分专业课分班）
  - 成绩：score（仅历史学期：平时 / 期中 / 期末；当前学期只排课不出成绩）
  - 课表：course 的排课字段（周几 / 起止节次 / 起止周 / 教室）

设计对齐现有数据：学号 8 位 ``[年份2位][学院01][班号2位][序号2位]``；
排课保证全学期无教师冲突、无学生冲突。脚本幂等：目标班级已存在则整体跳过。

用法（项目根目录）：
    .venv/Scripts/python.exe docs/seed_23_24_grades.py
"""
from __future__ import annotations

import os
import random
import sys
from datetime import datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from gradeapp import create_app  # noqa: E402
from gradeapp.extensions import db  # noqa: E402
from gradeapp.models import Course, Enrollment, Score, Student, Teacher, User  # noqa: E402
from gradeapp.passwords import default_password  # noqa: E402

CURRENT_SEMESTER = "2026-2027-1"
EXAM_TYPES = ("平时", "期中", "期末")

# 每周可用时段：7 天 × 6 个两小时节次
SLOT_HOURS = (8, 10, 13, 15, 17, 19)
SLOTS = [(day, hour) for day in range(1, 8) for hour in SLOT_HOURS]
WEEK_RANGES = ((1, 20), (1, 16), (2, 17), (5, 20))

# 课程类别 -> 授课教师所属院系
CATEGORY_DEPT = {
    "computer": "计算机学院",
    "math": "理学院",
    "english": "外语学院",
    "politics": "马克思主义学院",
}

# 相对学期课程模板：k=1 大一上 … k=7 大四上。
# 每门课：(基础代码, 课程名, 学分, 学时, 类别, 是否分班)
TEMPLATE: dict[int, list[tuple[str, str, float, int, str, bool]]] = {
    1: [
        ("CS101", "程序设计基础", 3.0, 48, "computer", False),
        ("CS102", "计算机导论", 2.0, 32, "computer", False),
        ("MA101", "高等数学A(1)", 4.5, 72, "math", False),
        ("EN101", "大学英语(1)", 3.0, 48, "english", False),
        ("MK101", "思想道德与法治", 3.0, 48, "politics", False),
    ],
    2: [
        ("CS201", "面向对象程序设计", 3.5, 56, "computer", False),
        ("CS202", "数据结构", 4.0, 64, "computer", True),
        ("CS203", "离散数学", 3.5, 56, "computer", False),
        ("MA102", "高等数学A(2)", 4.5, 72, "math", False),
        ("EN102", "大学英语(2)", 3.0, 48, "english", False),
        ("MK102", "中国近现代史纲要", 2.5, 40, "politics", False),
    ],
    3: [
        ("CS301", "计算机组成原理", 4.0, 64, "computer", True),
        ("CS302", "操作系统", 4.0, 64, "computer", False),
        ("CS303", "数据库原理", 3.5, 56, "computer", False),
        ("MA201", "概率论与数理统计", 3.5, 56, "math", False),
        ("EN201", "大学英语(3)", 2.0, 32, "english", True),
        ("MK201", "马克思主义基本原理", 3.0, 48, "politics", False),
    ],
    4: [
        ("CS204", "算法设计与分析", 3.0, 48, "computer", False),
        ("CS305", "计算机网络", 3.0, 48, "computer", False),
        ("CS307", "软件工程", 3.0, 48, "computer", False),
        ("MA202", "线性代数", 3.0, 48, "math", False),
        ("MA203", "大学物理", 3.5, 56, "math", False),
        ("MK202", "形势与政策", 1.0, 16, "politics", False),
    ],
    5: [
        ("CS310", "编译原理", 3.5, 56, "computer", False),
        ("CS306", "人工智能导论", 2.5, 40, "computer", False),
        ("CS308", "Web开发技术", 2.5, 40, "computer", False),
        ("CS311", "计算机图形学", 3.0, 48, "computer", False),
        ("EN301", "专业英语", 2.0, 32, "english", False),
    ],
    6: [
        ("CS312", "机器学习", 3.0, 48, "computer", False),
        ("CS313", "大数据技术", 3.0, 48, "computer", False),
        ("CS314", "分布式系统", 3.0, 48, "computer", False),
        ("CS315", "信息安全", 2.5, 40, "computer", False),
        ("CS316", "软件项目管理", 2.5, 40, "computer", False),
    ],
    7: [
        ("CS401", "云计算技术", 2.5, 40, "computer", False),
        ("CS402", "区块链技术", 2.0, 32, "computer", False),
        ("CS403", "工程伦理", 1.5, 24, "computer", False),
        ("CS490", "毕业设计(一)", 6.0, 96, "computer", False),
        ("CS491", "专业实习", 4.0, 64, "computer", False),
    ],
}

# 年级 -> [(班级名, 人数, 学号前缀6位)]；学期数 = 入学到当前学期
CLASS_PLAN = [
    (2023, [("计算机2301", 26, "230101"), ("计算机2302", 24, "230102")], 7),
    (2024, [("计算机2401", 27, "240101"), ("计算机2402", 23, "240102")], 5),
]

SURNAMES = list("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜谢邹柏章苏潘葛范彭"
                "郎鲁韦马苗凤方俞任袁柳唐薛雷侯史陶黎贺顾毛郝龚邵万钱严武戴莫孔向汤")
GIVEN_NAMES = ["思彤", "致远", "沐阳", "建国", "紫涵", "凯文", "清妍", "梦洁", "丽娜", "梦琪", "雨欣", "思远",
               "书豪", "念慈", "家豪", "睿哲", "语嫣", "文博", "可欣", "婉婷", "嘉怡", "宇航", "嘉豪", "雅琪",
               "雪婷", "俊熙", "文静", "秋月", "依诺", "梓涵", "亦菲", "静雯", "子墨", "心怡", "浩然", "若曦",
               "泽宇", "欣怡", "博文", "雨桐", "一鸣", "芷涵", "佳琪", "楚涵", "立轩", "辰逸", "梦瑶", "子涵"]


def semester_of(enroll_year: int, k: int) -> str:
    """第 k 个相对学期（k=1 为大一上）对应学年学期字符串，如 2023-2024-1。"""
    start = enroll_year + (k - 1) // 2
    part = 1 if (k - 1) % 2 == 0 else 2
    return f"{start}-{start + 1}-{part}"


def enrolled_at_of(semester: str) -> datetime:
    """由学期字符串推定选课/开学时间。"""
    first, second, part = semester.split("-")
    if part == "1":
        return datetime(int(first), 9, 1, 12, 0, 0)
    return datetime(int(second), 2, 20, 12, 0, 0)


def gen_score(rng: random.Random) -> float:
    """模拟成绩：均值约 82、范围 55~100，贴近现有分布。"""
    value = max(55.0, min(100.0, rng.gauss(82, 9)))
    return float(round(value))


def load_teacher_pool() -> dict[str, list[int]]:
    pool: dict[str, list[int]] = {cat: [] for cat in CATEGORY_DEPT}
    for teacher in db.session.scalars(select(Teacher).order_by(Teacher.id)).all():
        for cat, dept in CATEGORY_DEPT.items():
            if teacher.department == dept:
                pool[cat].append(teacher.id)
    for cat, ids in pool.items():
        if not ids:
            raise RuntimeError(f"缺少 {cat} 类别（{CATEGORY_DEPT[cat]}）的教师")
    return pool


def load_existing_occupancy() -> dict[tuple[str, int], set[tuple[int, int]]]:
    """现有课程已占用的 (学期, 教师) -> {(周几, 起始小时)}。"""
    used: dict[tuple[str, int], set[tuple[int, int]]] = {}
    for course in db.session.scalars(select(Course)).all():
        if course.teacher_id and course.weekday and course.class_start:
            used.setdefault((course.semester, course.teacher_id), set()).add(
                (course.weekday, course.class_start.hour)
            )
    return used


def find_slot(
    semester: str,
    grade: int,
    candidates: list[int],
    order: int,
    teacher_used: dict[tuple[str, int], set[tuple[int, int]]],
    grade_used: dict[tuple[str, int], set[tuple[int, int]]],
) -> tuple[int, int, int]:
    """为一个年级某学期的课程找「教师/年级均空闲」的时段，返回 (周几, 起始小时, 教师id)。"""
    used_grade = grade_used.setdefault((semester, grade), set())
    ordered_slots = SLOTS[order % len(SLOTS):] + SLOTS[:order % len(SLOTS)]
    rotated = candidates[order % len(candidates):] + candidates[:order % len(candidates)]
    for slot in ordered_slots:
        if slot in used_grade:
            continue
        for teacher_id in rotated:
            if slot not in teacher_used.setdefault((semester, teacher_id), set()):
                used_grade.add(slot)
                teacher_used[(semester, teacher_id)].add(slot)
                return slot[0], slot[1], teacher_id
    raise RuntimeError(f"学期 {semester} 年级 {grade} 无可用排课时段")


def create_students(
    rng: random.Random, enroll_year: int, class_name: str, count: int, sno_prefix: str, used_names: set[str]
) -> list[Student]:
    students: list[Student] = []
    for index in range(1, count + 1):
        while True:
            name = rng.choice(SURNAMES) + rng.choice(GIVEN_NAMES)
            if name not in used_names:
                break
        used_names.add(name)
        sno = f"{sno_prefix}{index:02d}"
        password = default_password(name, sno)
        if password is None:
            raise RuntimeError(f"无法为 {name} 生成默认密码")
        user = User(username=sno, role="student", real_name=name)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        if rng.random() < 0.58:
            user.email = f"demo.user{user.id}@example.com"
        if rng.random() < 0.50 and user.id <= 9999:
            user.phone = f"0000000{user.id:04d}"
        student = Student(
            user_id=user.id,
            sno=sno,
            name=name,
            gender="男" if rng.random() < 0.5 else "女",
            class_name=class_name,
            enroll_year=enroll_year,
        )
        db.session.add(student)
        db.session.flush()
        students.append(student)
    return students


def main() -> None:
    app = create_app()
    with app.app_context():
        targets = [cls for _, classes, _ in CLASS_PLAN for cls, _, _ in classes]
        existing_classes = set(db.session.scalars(select(Student.class_name).distinct()).all())
        present = [c for c in targets if c in existing_classes]
        if len(present) == len(targets):
            print("目标班级均已存在，脚本此前已执行，跳过。")
            return
        if present:
            raise RuntimeError(f"检测到部分目标班级已存在：{present}，请人工核对，避免重复写入。")

        teacher_pool = load_teacher_pool()
        teacher_used = load_existing_occupancy()
        grade_used: dict[tuple[str, int], set[tuple[int, int]]] = {}
        used_names = set(db.session.scalars(select(Student.name)).all())
        existing_codes = set(db.session.scalars(select(Course.code)).all())
        admin = db.session.scalar(select(User).filter_by(username="admin"))
        admin_id = admin.id if admin else None

        rng = random.Random(20261217)
        order = 0
        summary: list[dict[str, object]] = []

        for enroll_year, classes, total_k in CLASS_PLAN:
            year_tag = enroll_year % 100
            # 1) 学生档案
            class_students: dict[str, list[Student]] = {}
            for class_name, count, sno_prefix in classes:
                class_students[class_name] = create_students(
                    rng, enroll_year, class_name, count, sno_prefix, used_names
                )
            db.session.flush()
            grade_students = [s for students in class_students.values() for s in students]
            class_names = [c for c, _, _ in classes]

            # 2) 逐学期建课、排课、选课、成绩
            for k in range(1, total_k + 1):
                semester = semester_of(enroll_year, k)
                at = enrolled_at_of(semester)
                is_current = semester == CURRENT_SEMESTER
                for base, name, credit, hours, cat, split in TEMPLATE[k]:
                    if split:
                        offerings = []
                        for cls_index, class_name in enumerate(class_names, start=1):
                            code = f"{base}-{year_tag}-{k}-{cls_index:02d}"
                            offerings.append((code, class_students[class_name], 40))
                    else:
                        code = f"{base}-{year_tag}-{k}"
                        offerings = [(code, grade_students, 60)]
                    for code, audience, capacity in offerings:
                        if code in existing_codes:
                            raise RuntimeError(f"课程代码已存在：{code}")
                        weekday, hour, teacher_id = find_slot(
                            semester, enroll_year, teacher_pool[cat], order, teacher_used, grade_used
                        )
                        start_week, end_week = WEEK_RANGES[order % len(WEEK_RANGES)]
                        course = Course(
                            code=code,
                            name=name,
                            credit=credit,
                            hours=hours,
                            teacher_id=teacher_id,
                            semester=semester,
                            capacity=capacity,
                            weekday=weekday,
                            start_week=start_week,
                            end_week=end_week,
                            class_start=time(hour, 0),
                            class_end=time(hour + 2, 0),
                            location=f"教学楼{1 + order % 4}-{101 + order % 20}",
                        )
                        db.session.add(course)
                        db.session.flush()
                        existing_codes.add(code)
                        # 选课 + 成绩
                        for student in audience:
                            enrollment = Enrollment(student_id=student.id, course_id=course.id, enrolled_at=at)
                            db.session.add(enrollment)
                            db.session.flush()
                            if not is_current:
                                for exam_type in EXAM_TYPES:
                                    db.session.add(
                                        Score(
                                            enrollment_id=enrollment.id,
                                            exam_type=exam_type,
                                            score=gen_score(rng),
                                            updated_by=admin_id,
                                        )
                                    )
                        order += 1
                db.session.commit()
                summary.append(
                    {"年级": f"{enroll_year}级", "学期": semester, "课程数": len(TEMPLATE[k]), "当前学期": is_current}
                )

            db.session.commit()

        print("生成完成，按学期汇总：")
        for row in summary:
            flag = "（当前学期·无成绩）" if row["当前学期"] else ""
            print(f"  {row['年级']:<6} {row['学期']:<12} 课程 {row['课程数']:>2} 门 {flag}")


if __name__ == "__main__":
    main()
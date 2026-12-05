"""R6 验证：选课管理（学生选课 / 退课，管理员与教师查看名单）。

覆盖计划第 7 节 R6 的完成标准：
1. **选课**：学生选上课程并落库；一次选两门（演示路径）；
2. **重复选课**：同一门课第二次被拒，不产生第二条记录；
3. **容量上限**：已满课程拒绝选课；``capacity <= 0`` 视为不限容量；
4. **退课**：学生只退自己的；管理员可退任意一条；教师不能退课（403）；
5. **已出成绩不允许退课**：学生与管理员都退不掉，选课记录保留；
6. **选课名单**：管理员/教师能看，管理员可代学生加课 / 移出课程；教师只读；
7. **页面与导航**：选课页状态（已选/已满/可选）、关键词与学期筛选、各角色导航入口。

写操作被拒时还要验证**没有副作用**（记录数不变），避免"页面提示失败但数据已经改了"。
"""

from __future__ import annotations

from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import func, select

from gradeapp.extensions import db
from gradeapp.models import Course, Enrollment, Score, Student, Teacher, User

PASSWORD = "pw-123456"


# --------------------------------------------------------------------------- #
# 辅助：造数据与登录
# --------------------------------------------------------------------------- #
def make_user(
    username: str,
    role: str,
    *,
    real_name: str | None = None,
) -> User:
    user = User(username=username, role=role, real_name=real_name or username)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.commit()
    return user


def make_student(username: str = "stu1", *, sno: str | None = None) -> Student:
    user = make_user(username, "student", real_name="学生" + username)
    student = Student(
        user_id=user.id,
        sno=sno or f"S{user.id:04d}",
        name=user.real_name,
        class_name="计算机2501",
        enroll_year=2025,
    )
    db.session.add(student)
    db.session.commit()
    return student


def make_teacher(username: str = "tea1", *, tno: str | None = None) -> Teacher:
    user = make_user(username, "teacher", real_name="教师" + username)
    teacher = Teacher(
        user_id=user.id,
        tno=tno or f"T{user.id:04d}",
        name=user.real_name,
        title="讲师",
        department="计算机学院",
    )
    db.session.add(teacher)
    db.session.commit()
    return teacher


def make_course(
    teacher: Teacher | None,
    code: str = "C001",
    *,
    name: str = "课程",
    semester: str = "2025-2026-1",
    capacity: int = 60,
) -> Course:
    course = Course(
        code=code,
        name=name,
        credit=3.0,
        hours=48,
        teacher_id=teacher.id if teacher else None,
        semester=semester,
        capacity=capacity,
    )
    db.session.add(course)
    db.session.commit()
    return course


def enroll(student: Student, course: Course, *, score: float | None = None) -> Enrollment:
    enrollment = Enrollment(student_id=student.id, course_id=course.id)
    db.session.add(enrollment)
    db.session.commit()
    if score is not None:
        db.session.add(
            Score(enrollment_id=enrollment.id, exam_type="期末", score=score)
        )
        db.session.commit()
    return enrollment


def login(client: FlaskClient, username: str, password: str = PASSWORD):
    response = client.post("/auth/login", data={"username": username, "password": password})
    assert response.status_code == 302, "登录未成功"
    return response


def enrollment_count() -> int:
    return int(db.session.scalar(select(func.count()).select_from(Enrollment)) or 0)


def enrollment_of(student: Student, course: Course) -> Enrollment | None:
    return db.session.scalar(
        select(Enrollment).where(
            Enrollment.student_id == student.id,
            Enrollment.course_id == course.id,
        )
    )


# --------------------------------------------------------------------------- #
# 选课：成功 / 重复 / 容量
# --------------------------------------------------------------------------- #
def test_student_can_enroll_and_choose_two_courses(app: Flask, client: FlaskClient):
    """演示路径：学生选 2 门课，都能在"我的课程"里看到。"""
    teacher = make_teacher()
    first = make_course(teacher, "C001", name="数据结构")
    second = make_course(teacher, "C002", name="操作系统")
    student = make_student("s1")
    login(client, student.user.username)

    for course in (first, second):
        response = client.post(
            f"/score/enroll/{course.id}",
            data={"next": "/score/enroll"},
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert "已选上课程" in response.get_data(as_text=True)

    assert enrollment_count() == 2
    assert enrollment_of(student, first) is not None
    assert enrollment_of(student, second) is not None

    html = client.get("/score/my-courses").get_data(as_text=True)
    assert "数据结构" in html
    assert "操作系统" in html
    assert "共 <strong>2</strong> 门课程" in html


def test_duplicate_enrollment_is_rejected_without_side_effect(
    app: Flask, client: FlaskClient
):
    """重复选同一门课：提示"不能重复选课"，记录数仍为 1。"""
    course = make_course(make_teacher(), "C001", name="数据结构")
    student = make_student("s1")
    enroll(student, course)
    login(client, student.user.username)

    response = client.post(
        f"/score/enroll/{course.id}", follow_redirects=True
    )

    assert response.status_code == 200
    assert "不能重复选课" in response.get_data(as_text=True)
    assert enrollment_count() == 1


def test_full_course_rejects_enrollment(app: Flask, client: FlaskClient):
    """容量上限：已选人数达到容量后，后续选课被拒且不落库。"""
    course = make_course(make_teacher(), "C001", name="只有 1 个名额", capacity=1)
    enrolled_student = make_student("s1")
    enroll(enrolled_student, course)
    late_student = make_student("s2")
    login(client, late_student.user.username)

    response = client.post(f"/score/enroll/{course.id}", follow_redirects=True)

    assert response.status_code == 200
    assert "已满" in response.get_data(as_text=True)
    assert enrollment_count() == 1
    assert enrollment_of(late_student, course) is None


def test_capacity_zero_means_unlimited(app: Flask, client: FlaskClient):
    """容量口径：``capacity <= 0`` 表示不限容量，可以被多名学生选满。"""
    course = make_course(make_teacher(), "C001", name="不限容量", capacity=0)
    first = make_student("s1")
    second = make_student("s2")

    login(client, first.user.username)
    assert client.post(f"/score/enroll/{course.id}").status_code == 302
    client.post("/auth/logout")
    login(client, second.user.username)
    assert client.post(f"/score/enroll/{course.id}").status_code == 302

    assert enrollment_count() == 2


def test_admin_can_edit_capacity_to_zero_with_enrolled_students(
    app: Flask, client: FlaskClient
):
    """R5 的"容量不得小于已选人数"只约束正数容量；0 = 不限，不应被它挡住。"""
    course = make_course(make_teacher(), "C001", capacity=2)
    enroll(make_student("s1"), course)
    enroll(make_student("s2"), course)
    login(client, make_user("admin1", "admin").username)

    response = client.post(
        f"/admin/courses/{course.id}/edit",
        data={
            "code": "C001",
            "name": "课程",
            "credit": "3",
            "hours": "48",
            "semester": "2025-2026-1",
            "capacity": "0",
            "teacher_id": "0",
        },
    )

    assert response.status_code == 302
    db.session.expire_all()
    assert db.session.get(Course, course.id).capacity == 0


def test_enroll_missing_course_is_404(app: Flask, client: FlaskClient):
    student = make_student("s1")
    login(client, student.user.username)
    assert client.post("/score/enroll/999999").status_code == 404


def test_enroll_requires_student_role(app: Flask, client: FlaskClient):
    """教师 / 管理员没有"给自己选课"的场景；未登录跳登录页。"""
    course = make_course(make_teacher(), "C001")
    admin = make_user("admin1", "admin")
    teacher = make_teacher("tea2")

    login(client, admin.username)
    assert client.post(f"/score/enroll/{course.id}").status_code == 403

    client.post("/auth/logout")
    login(client, teacher.user.username)
    assert client.post(f"/score/enroll/{course.id}").status_code == 403

    client.post("/auth/logout")
    anonymous = client.post(f"/score/enroll/{course.id}")
    assert anonymous.status_code == 302
    assert "/auth/login" in anonymous.headers["Location"]

    assert enrollment_count() == 0


def test_student_without_profile_gets_friendly_error(app: Flask, client: FlaskClient):
    """账号存在但缺学生档案：页面与选课动作都不能 500。"""
    course = make_course(make_teacher(), "C001")
    login(client, make_user("student1", "student").username)

    page = client.get("/score/enroll")
    assert page.status_code == 200
    assert "没有关联的学生档案" in page.get_data(as_text=True)

    response = client.post(f"/score/enroll/{course.id}", follow_redirects=True)
    assert response.status_code == 200
    assert "没有关联的学生档案" in response.get_data(as_text=True)
    assert enrollment_count() == 0


# --------------------------------------------------------------------------- #
# 退课：本人 / 他人 / 成绩保护
# --------------------------------------------------------------------------- #
def test_student_can_drop_own_enrollment(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001", name="可退课")
    student = make_student("s1")
    enrollment = enroll(student, course)
    login(client, student.user.username)

    response = client.post(
        f"/score/enrollments/{enrollment.id}/drop",
        data={"next": "/score/my-courses"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "已退选课程" in response.get_data(as_text=True)
    assert enrollment_count() == 0


def test_drop_is_blocked_when_score_exists(app: Flask, client: FlaskClient):
    """业务规则：已出成绩的课程不允许退课（学生与管理员都一样）。"""
    course = make_course(make_teacher(), "C001", name="已出成绩")
    student = make_student("s1")
    enrollment = enroll(student, course, score=88.0)

    login(client, student.user.username)
    student_response = client.post(
        f"/score/enrollments/{enrollment.id}/drop", follow_redirects=True
    )
    assert student_response.status_code == 200
    assert "不允许退课" in student_response.get_data(as_text=True)
    assert enrollment_count() == 1

    client.post("/auth/logout")
    login(client, make_user("admin1", "admin").username)
    admin_response = client.post(
        f"/score/enrollments/{enrollment.id}/drop", follow_redirects=True
    )
    assert admin_response.status_code == 200
    assert "不允许退课" in admin_response.get_data(as_text=True)
    assert enrollment_count() == 1


def test_student_cannot_drop_someone_elses_enrollment(app: Flask, client: FlaskClient):
    """行级校验：换一个 enrollment id 也退不了别人的课。"""
    course = make_course(make_teacher(), "C001")
    owner = make_student("s1")
    other = make_student("s2")
    enrollment = enroll(owner, course)
    login(client, other.user.username)

    response = client.post(f"/score/enrollments/{enrollment.id}/drop")

    assert response.status_code == 403
    assert "只能退选你自己的课程" in response.get_data(as_text=True)
    assert enrollment_count() == 1


def test_admin_can_drop_any_enrollment(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001")
    enrollment = enroll(make_student("s1"), course)
    login(client, make_user("admin1", "admin").username)

    response = client.post(f"/score/enrollments/{enrollment.id}/drop")

    assert response.status_code == 302
    assert enrollment_count() == 0


def test_teacher_cannot_drop_enrollment(app: Flask, client: FlaskClient):
    """权限矩阵：选课 / 退课 teacher ❌ —— 即使是自己教的课也不行。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    enrollment = enroll(make_student("s1"), course)
    login(client, teacher.user.username)

    response = client.post(f"/score/enrollments/{enrollment.id}/drop")

    assert response.status_code == 403
    assert enrollment_count() == 1


def test_drop_missing_enrollment_is_404(app: Flask, client: FlaskClient):
    login(client, make_user("admin1", "admin").username)
    assert client.post("/score/enrollments/999999/drop").status_code == 404


def test_drop_ignores_offsite_next(app: Flask, client: FlaskClient):
    """``next=//evil.com`` 不能变成开放重定向。"""
    course = make_course(make_teacher(), "C001")
    student = make_student("s1")
    enrollment = enroll(student, course)
    login(client, student.user.username)

    response = client.post(
        f"/score/enrollments/{enrollment.id}/drop",
        data={"next": "//evil.com"},
    )

    assert response.status_code == 302
    assert response.headers["Location"] == "/score/my-courses"
    assert enrollment_count() == 0


def test_post_only_actions_reject_get(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001")
    enrollment = enroll(make_student("s1"), course)
    login(client, "s1")

    assert client.get(f"/score/enroll/{course.id}").status_code == 405
    assert client.get(f"/score/enrollments/{enrollment.id}/drop").status_code == 405
    assert client.get(f"/score/courses/{course.id}/enroll").status_code in (403, 405)


# --------------------------------------------------------------------------- #
# 选课名单：管理员代选 / 移出，教师只读
# --------------------------------------------------------------------------- #
def test_admin_can_add_student_to_course(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001", name="数据结构")
    student = make_student("s1")
    login(client, make_user("admin1", "admin").username)

    response = client.post(
        f"/score/courses/{course.id}/enroll",
        data={"student_id": str(student.id)},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "已将学生" in response.get_data(as_text=True)
    assert enrollment_of(student, course) is not None


def test_roster_add_rejects_duplicate(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001")
    student = make_student("s1")
    enroll(student, course)
    login(client, make_user("admin1", "admin").username)

    response = client.post(
        f"/score/courses/{course.id}/enroll",
        data={"student_id": str(student.id)},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "不能重复添加" in response.get_data(as_text=True)
    assert enrollment_count() == 1


def test_roster_add_rejects_full_course(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001", capacity=1)
    enroll(make_student("s1"), course)
    late = make_student("s2")
    login(client, make_user("admin1", "admin").username)

    response = client.post(
        f"/score/courses/{course.id}/enroll",
        data={"student_id": str(late.id)},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "已满" in response.get_data(as_text=True)
    assert enrollment_count() == 1


def test_roster_add_requires_admin(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001")
    student = make_student("s1")

    teacher = make_teacher("tea2")
    login(client, teacher.user.username)
    assert (
        client.post(
            f"/score/courses/{course.id}/enroll",
            data={"student_id": str(student.id)},
        ).status_code
        == 403
    )

    client.post("/auth/logout")
    login(client, student.user.username)
    assert (
        client.post(
            f"/score/courses/{course.id}/enroll",
            data={"student_id": str(student.id)},
        ).status_code
        == 403
    )
    assert enrollment_count() == 0


def test_roster_add_unknown_student_is_404(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001")
    login(client, make_user("admin1", "admin").username)

    response = client.post(
        f"/score/courses/{course.id}/enroll", data={"student_id": "999999"}
    )

    assert response.status_code == 404


def test_roster_add_missing_course_is_404(app: Flask, client: FlaskClient):
    login(client, make_user("admin1", "admin").username)
    assert client.post("/score/courses/999999/enroll", data={"student_id": "1"}).status_code == 404


def test_roster_add_requires_student_selection(app: Flask, client: FlaskClient):
    """未选择学生（0 / 空值）时给出表单错误，不落库。"""
    course = make_course(make_teacher(), "C001")
    login(client, make_user("admin1", "admin").username)

    response = client.post(
        f"/score/courses/{course.id}/enroll",
        data={"student_id": "0"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "请选择要加入课程的学生" in response.get_data(as_text=True)
    assert enrollment_count() == 0


def test_duplicate_enrollment_race_falls_back_to_unique_constraint(
    app: Flask, client: FlaskClient, monkeypatch
):
    """并发重复提交：绕过视图里的存在性检查后，仍由数据库唯一约束兜底。

    这里把 ``_find_enrollment`` 临时改成"永远查不到"，模拟两个请求同时通过
    存在性检查的竞态；第二次 ``commit`` 会触发 ``IntegrityError``，视图应回滚并提示。
    """
    from gradeapp import score as score_module

    course = make_course(make_teacher(), "C001")
    student = make_student("s1")
    enroll(student, course)
    login(client, student.user.username)
    monkeypatch.setattr(score_module, "_find_enrollment", lambda *args, **kwargs: None)

    response = client.post(f"/score/enroll/{course.id}", follow_redirects=True)

    assert response.status_code == 200
    assert "不能重复选课" in response.get_data(as_text=True)
    assert enrollment_count() == 1


def test_course_detail_is_roster_page_for_admin_and_teacher(
    app: Flask, client: FlaskClient
):
    """选课名单页：管理员看到"添加学生 / 移出课程"，教师只读。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001", name="数据结构")
    student = make_student("s1")
    enrollment = enroll(student, course)

    login(client, make_user("admin1", "admin").username)
    admin_html = client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert "选课名单" in admin_html
    assert "添加学生" in admin_html
    assert "移出课程" in admin_html
    assert student.name in admin_html
    assert f"/score/enrollments/{enrollment.id}/drop" in admin_html

    client.post("/auth/logout")
    login(client, teacher.user.username)
    teacher_html = client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert "选课名单" in teacher_html
    assert "添加学生" not in teacher_html
    assert "移出课程" not in teacher_html
    assert "只读" in teacher_html


def test_student_roster_shows_only_own_drop_action(app: Flask, client: FlaskClient):
    """学生只能看到自己的选课记录。"""
    course = make_course(make_teacher(), "C001")
    me = make_student("s1")
    other = make_student("s2")
    mine = enroll(me, course)
    theirs = enroll(other, course)
    login(client, me.user.username)

    html = client.get(f"/score/courses/{course.id}").get_data(as_text=True)

    assert f"/score/enrollments/{mine.id}/drop" in html
    assert f"/score/enrollments/{theirs.id}/drop" not in html
    assert other.name not in html and other.sno not in html


def test_course_detail_hides_other_scores_and_escapes_confirmation(app: Flask):
    teacher = make_teacher()
    course = make_course(teacher, name="课程');alert(123);//")
    me, other = make_student("s1"), make_student("s2")
    other.name = "同学');alert(456);//"
    enroll(me, course, score=71)
    enroll(other, course, score=93)
    ungraded = make_student("s3")
    ungraded.name = "未评分');alert(789);//"
    enroll(ungraded, course)
    db.session.commit()

    student_client = app.test_client()
    login(student_client, "s1")
    html = student_client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert "71.0" in html and "93.0" not in html
    assert other.sno not in html and ungraded.sno not in html

    admin_client = app.test_client()
    login(admin_client, make_user("admin1", "admin").username)
    html = admin_client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert "onclick=\"return confirm('确定移出这条选课记录吗？');\"" in html
    assert "alert(789)" not in html.split('onclick=')[1].split('>')[0]


# --------------------------------------------------------------------------- #
# 选课页 / 我的课程 / 导航
# --------------------------------------------------------------------------- #
def test_enroll_page_lists_status_and_filters(app: Flask, client: FlaskClient):
    teacher = make_teacher()
    selected = make_course(teacher, "C001", name="数据结构", semester="2025-2026-1")
    available = make_course(teacher, "C002", name="操作系统", semester="2025-2026-2")
    student = make_student("s1")
    enroll(student, selected)
    login(client, student.user.username)

    html = client.get("/score/enroll").get_data(as_text=True)
    assert "数据结构" in html and "操作系统" in html
    assert "已选" in html and "可选" in html
    assert f"/score/enrollments/" in html  # 已选课程有退课入口

    filtered = client.get("/score/enroll", query_string={"q": "C002"}).get_data(as_text=True)
    assert "操作系统" in filtered
    assert "数据结构" not in filtered

    by_semester = client.get(
        "/score/enroll", query_string={"semester": "2025-2026-1"}
    ).get_data(as_text=True)
    assert "数据结构" in by_semester
    assert "操作系统" not in by_semester
    assert available.code not in by_semester


def test_full_course_is_marked_on_enroll_page(app: Flask, client: FlaskClient):
    course = make_course(make_teacher(), "C001", name="满员课", capacity=1)
    enroll(make_student("s1"), course)
    login(client, make_student("s2").user.username)

    html = client.get("/score/enroll").get_data(as_text=True)

    assert "已满" in html
    assert "名额已满" in html
    assert f"/score/enroll/{course.id}" not in html


def test_my_courses_shows_drop_state_for_student(app: Flask, client: FlaskClient):
    teacher = make_teacher()
    droppable = make_course(teacher, "C001", name="可退课")
    graded = make_course(teacher, "C002", name="已出成绩")
    student = make_student("s1")
    drop_enrollment = enroll(student, droppable)
    graded_enrollment = enroll(student, graded, score=90.0)
    login(client, student.user.username)

    html = client.get("/score/my-courses").get_data(as_text=True)

    assert "我的成绩" in html
    assert f"/score/enrollments/{drop_enrollment.id}/drop" in html
    assert f"/score/enrollments/{graded_enrollment.id}/drop" not in html
    assert "已有成绩，不可退课" in html


def test_r6_nav_entries_by_role(app: Flask):
    """学生看到「选课」，管理员看到「选课名单」，教师看不到学生选课入口。"""
    make_student("s1")
    make_teacher("t1")
    make_user("admin1", "admin")

    student_client = app.test_client()
    login(student_client, "s1")
    student_html = student_client.get("/").get_data(as_text=True)
    assert "/score/enroll" in student_html
    assert "选课" in student_html

    admin_client = app.test_client()
    login(admin_client, "admin1")
    admin_html = admin_client.get("/").get_data(as_text=True)
    assert "选课名单" in admin_html
    assert "/score/my-courses" in admin_html
    assert "/score/enroll" not in admin_html

    teacher_client = app.test_client()
    login(teacher_client, "t1")
    teacher_html = teacher_client.get("/").get_data(as_text=True)
    assert "/score/my-courses" in teacher_html
    assert "/score/enroll" not in teacher_html


# --------------------------------------------------------------------------- #
# R7 成绩录入（考核类型 / 校验 / 行级权限）
# --------------------------------------------------------------------------- #
def grades_payload(course, enrollments, exam_type: str, values: dict[int, str]) -> dict[str, str]:
    data = {"exam_type": exam_type}
    for e in enrollments:
        if e.id in values:
            data[f"score_{e.id}"] = values[e.id]
    return data


def course_enrollments(course: Course) -> list[Enrollment]:
    return list(db.session.scalars(
        select(Enrollment).where(Enrollment.course_id == course.id).order_by(Enrollment.id)
    ).all())


def test_teacher_can_batch_enter_scores(app: Flask, client: FlaskClient):
    """教师为自授课程批量录入成绩：落库、考核类型正确、updated_by 记录操作人。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001", name="数据结构")
    s1, s2 = make_student("s1"), make_student("s2")
    e1, e2 = enroll(s1, course), enroll(s2, course)
    login(client, teacher.user.username)

    response = client.post(
        f"/score/courses/{course.id}/scores",
        data=grades_payload(course, [e1, e2], "期末", {e1.id: "88.5", e2.id: "72"}),
        follow_redirects=True,
    )

    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "已保存 2 条「期末」成绩" in html
    rows = list(db.session.scalars(select(Score)).all())
    assert len(rows) == 2
    assert {r.exam_type for r in rows} == {"期末"}
    assert {r.score for r in rows} == {88.5, 72.0}
    assert {r.updated_by for r in rows} == {teacher.user_id}


def test_score_entry_supports_multiple_exam_types(app: Flask, client: FlaskClient):
    """平时 / 期中 / 期末是三条独立记录，同一类型重复保存是更新而不是新增。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    student = make_student("s1")
    e = enroll(student, course)
    login(client, teacher.user.username)

    client.post(f"/score/courses/{course.id}/scores",
                data=grades_payload(course, [e], "平时", {e.id: "90"}))
    client.post(f"/score/courses/{course.id}/scores",
                data=grades_payload(course, [e], "期中", {e.id: "80"}))
    client.post(f"/score/courses/{course.id}/scores",
                data=grades_payload(course, [e], "期末", {e.id: "85"}))
    # 同类型再次保存 → 更新
    client.post(f"/score/courses/{course.id}/scores",
                data=grades_payload(course, [e], "期末", {e.id: "92"}))

    rows = list(db.session.scalars(select(Score).where(Score.enrollment_id == e.id)).all())
    by_type = {r.exam_type: r.score for r in rows}
    assert by_type == {"平时": 90.0, "期中": 80.0, "期末": 92.0}


def test_score_entry_rejects_invalid_exam_type(app: Flask, client: FlaskClient):
    """考核类型不在 平时/期中/期末 白名单内 → 拒绝且不落库。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    e = enroll(make_student("s1"), course)
    login(client, teacher.user.username)

    response = client.post(
        f"/score/courses/{course.id}/scores",
        data=grades_payload(course, [e], "最终成绩", {e.id: "88"}),
        follow_redirects=True,
    )

    assert "考核类型不合法" in response.get_data(as_text=True)
    assert db.session.scalar(select(func.count()).select_from(Score)) == 0


def test_score_entry_validates_format_and_range(app: Flask, client: FlaskClient):
    """非数字 / 超范围的成绩被逐条拒绝并报告，同批其余有效成绩照常保存。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    s1, s2, s3, s4 = make_student("s1"), make_student("s2"), make_student("s3"), make_student("s4")
    e1, e2, e3, e4 = enroll(s1, course), enroll(s2, course), enroll(s3, course), enroll(s4, course)
    login(client, teacher.user.username)

    response = client.post(
        f"/score/courses/{course.id}/scores",
        data=grades_payload(course, [e1, e2, e3, e4],
                            "期末", {e1.id: "abc", e2.id: "120", e3.id: "88", e4.id: "100"}),
        follow_redirects=True,
    )

    html = response.get_data(as_text=True)
    assert "2 条未保存" in html
    assert "不是有效数字" in html
    assert "不在 0~100 范围内" in html
    # 有效行照常保存；0 与 100 这两个边界值合法
    saved = {r.enrollment_id: r.score for r in db.session.scalars(select(Score)).all()}
    assert saved == {e3.id: 88.0, e4.id: 100.0}


def test_score_entry_blank_field_keeps_existing_score(app: Flask, client: FlaskClient):
    """留空 = 不修改：已有成绩不会被误删。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    e = enroll(make_student("s1"), course)
    login(client, teacher.user.username)
    client.post(f"/score/courses/{course.id}/scores",
                data=grades_payload(course, [e], "期末", {e.id: "85"}))

    response = client.post(
        f"/score/courses/{course.id}/scores",
        data=grades_payload(course, [e], "期末", {e.id: ""}),
        follow_redirects=True,
    )

    assert "已保存 0 条「期末」成绩" in response.get_data(as_text=True)
    row = db.session.scalar(select(Score).where(Score.enrollment_id == e.id))
    assert row is not None and row.score == 85.0


def test_grade_entry_is_row_level_checked(app: Flask, client: FlaskClient):
    """教师只能给自己授课的课程录成绩：他人课程 403，学生 POST 403，均无副作用。"""
    owner = make_teacher("owner")
    other = make_teacher("other")
    course = make_course(owner, "C001")
    e = enroll(make_student("s1"), course)

    other_client = app.test_client()
    login(other_client, other.user.username)
    response = other_client.post(
        f"/score/courses/{course.id}/scores",
        data=grades_payload(course, [e], "期末", {e.id: "88"}),
    )
    assert response.status_code == 403

    student_client = app.test_client()
    login(student_client, "s1")
    assert student_client.post(
        f"/score/courses/{course.id}/scores",
        data=grades_payload(course, [e], "期末", {e.id: "88"}),
    ).status_code == 403

    assert db.session.scalar(select(func.count()).select_from(Score)) == 0


def test_course_detail_shows_grade_entry_panel(app: Flask, client: FlaskClient):
    """成绩录入面板：考核类型切换标签、按类型预填、其他类型成绩提示。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    e = enroll(make_student("s1"), course)
    db.session.add(Score(enrollment_id=e.id, exam_type="期末", score=85.0))
    db.session.commit()
    login(client, teacher.user.username)

    # 默认期末：预填 85
    html = client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert 'value="85.0"' in html
    assert 'name="exam_type"' in html
    assert "保存「期末」成绩" in html

    # 切到期中：输入框为空，但能看到期末 85 的提示
    html = client.get(f"/score/courses/{course.id}?exam=期中").get_data(as_text=True)
    assert "期末 85" in html
    assert "保存「期中」成绩" in html

    # 学生视角：成绩可读但无录入表单
    student_client = app.test_client()
    login(student_client, "s1")
    student_html = student_client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert "期末 85.0" in student_html
    assert 'name="exam_type"' not in student_html


def test_graded_enrollment_cannot_be_removed_after_entry(app: Flask, client: FlaskClient):
    """录入成绩后，学生退课与管理员移出都会被拒绝（成绩是退课的封锁条件）。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    student = make_student("s1")
    e = enroll(student, course)
    login(client, teacher.user.username)
    client.post(f"/score/courses/{course.id}/scores",
                data=grades_payload(course, [e], "期末", {e.id: "90"}))

    student_client = app.test_client()
    login(student_client, "s1")
    response = student_client.post(
        f"/score/enrollments/{e.id}/drop", follow_redirects=True)
    assert "已出成绩的课程不允许退课" in response.get_data(as_text=True)
    assert enrollment_of(student, course) is not None


# --------------------------------------------------------------------------- #
# R8 成绩查询（学生本人成绩单 + 管理员查任意学生）
# --------------------------------------------------------------------------- #
def test_student_sees_own_transcript_by_semester(app: Flask, client: FlaskClient):
    """我的成绩：按学期分组、各考核类型并列、只能看到自己的。"""
    teacher = make_teacher()
    c1 = make_course(teacher, "C001", name="数据结构", semester="2025-2026-1")
    c2 = make_course(teacher, "C002", name="操作系统", semester="2025-2026-2")
    me = make_student("s1")
    other = make_student("s2")
    e1 = enroll(me, c1)
    enroll(other, c2, score=59.0)  # 别人的成绩，不应出现在 s1 的成绩单里
    db.session.add(Score(enrollment_id=e1.id, exam_type="平时", score=95.0))
    db.session.add(Score(enrollment_id=e1.id, exam_type="期末", score=88.0))
    db.session.commit()
    login(client, "s1")

    html = client.get("/score/my-scores").get_data(as_text=True)

    assert "2025-2026-1" in html
    assert "数据结构" in html
    assert "平时" in html and "期末" in html
    assert "95" in html and "88" in html
    assert "未录入" in html  # 期中列没有成绩
    # 别人的课程与成绩不出现
    assert "操作系统" not in html
    assert ">59.0<" not in html


def test_student_transcript_shows_ungraded_course(app: Flask, client: FlaskClient):
    """已选未出成绩的课程也在成绩单里（课程行存在，成绩列提示未录入）。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001", name="线性代数")
    me = make_student("s1")
    enroll(me, course)
    login(client, "s1")

    html = client.get("/score/my-scores").get_data(as_text=True)

    assert "线性代数" in html
    assert '<span class="stat-num">1</span><span class="stat-label">修读课程</span>' in html
    assert '<span class="stat-num">0</span><span class="stat-label">已出成绩</span>' in html


def test_student_transcript_filter_or_empty_state(app: Flask, client: FlaskClient):
    """没有选课记录时给出空状态提示，而不是空页面或报错。"""
    make_student("s1")
    login(client, "s1")

    html = client.get("/score/my-scores").get_data(as_text=True)
    assert "还没有任何选课记录" in html


def test_student_cannot_query_others_transcript(app: Flask, client: FlaskClient):
    """学生换 student_id 查别人的成绩单 → 403（不是 404，区分权限与不存在）。"""
    make_student("s1")
    target = make_student("s2")
    login(client, "s1")

    response = client.get(f"/score/students/{target.id}/scores")
    assert response.status_code == 403


def test_admin_can_query_any_student_transcript(app: Flask, client: FlaskClient):
    """管理员查任意学生成绩单：200 + 内容正确；不存在的学生 404。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001", name="数据结构")
    target = make_student("s2")
    e = enroll(target, course, score=77.0)
    make_student("s1")
    login(client, make_user("admin1", "admin").username)

    html = client.get(f"/score/students/{target.id}/scores").get_data(as_text=True)
    assert "学生成绩单" in html
    assert "数据结构" in html and "77" in html

    assert client.get("/score/students/999999/scores").status_code == 404


def test_teacher_cannot_use_transcript_routes(app: Flask, client: FlaskClient):
    """教师不能进"我的成绩"（那是学生视角），也不能查任意学生的成绩单。"""
    make_teacher("t1")
    target = make_student("s2")
    client_app = app.test_client()
    login(client_app, "t1")

    assert client_app.get("/score/my-scores").status_code == 403
    assert client_app.get(f"/score/students/{target.id}/scores").status_code == 403


def test_my_scores_nav_entry_only_for_student(app: Flask):
    """导航：学生看到「我的成绩」，教师与管理员看不到。"""
    make_student("s1")
    make_teacher("t1")
    make_user("admin1", "admin")

    student_html = app.test_client()
    login(student_html, "s1")
    assert "/score/my-scores" in student_html.get("/").get_data(as_text=True)

    teacher_client = app.test_client()
    login(teacher_client, "t1")
    assert "/score/my-scores" not in teacher_client.get("/").get_data(as_text=True)

    admin_client = app.test_client()
    login(admin_client, "admin1")
    assert "/score/my-scores" not in admin_client.get("/").get_data(as_text=True)


# --------------------------------------------------------------------------- #
# 总评成绩构成（教师查看 / 修改平时、期中、期末占比）
# --------------------------------------------------------------------------- #
def add_scores(enrollment: Enrollment, **scores: float) -> None:
    for exam_type, value in scores.items():
        db.session.add(Score(enrollment_id=enrollment.id, exam_type=exam_type, score=value))
    db.session.commit()


def test_course_detail_shows_default_weights_and_weighted_total(app: Flask, client: FlaskClient):
    """课程详情展示默认占比（30/30/40）与按占比算出的总评。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001", name="数据结构")
    e = enroll(make_student("s1"), course)
    add_scores(e, 平时=90.0, 期中=80.0, 期末=70.0)
    login(client, teacher.user.username)

    html = client.get(f"/score/courses/{course.id}").get_data(as_text=True)

    assert course.weights == {"平时": 30, "期中": 30, "期末": 40}
    assert "总评占比" in html
    assert "平时 30% / 期中 30% / 期末 40%" in html
    assert "总评" in html
    assert "79.0" in html  # 90*0.3 + 80*0.3 + 70*0.4 = 79.0


def test_teacher_can_update_course_weights(app: Flask, client: FlaskClient):
    """教师可修改自授课程的占比；保存后总评按新占比重算。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001", name="数据结构")
    e = enroll(make_student("s1"), course)
    add_scores(e, 平时=90.0, 期中=80.0, 期末=70.0)
    login(client, teacher.user.username)

    response = client.post(
        f"/score/courses/{course.id}/weights",
        data={"weight_regular": "50", "weight_midterm": "20", "weight_final": "30"},
        follow_redirects=True,
    )

    html = response.get_data(as_text=True)
    assert "已更新" in html and "平时 50%" in html and "期中 20%" in html and "期末 30%" in html
    db.session.refresh(course)
    assert course.weights == {"平时": 50, "期中": 20, "期末": 30}
    assert "82.0" in html  # 90*0.5 + 80*0.2 + 70*0.3 = 82.0


def test_course_weights_must_sum_to_100_and_stay_in_range(app: Flask, client: FlaskClient):
    """占比校验：单项 0~100、三项合计必须 100%；非法提交不改库。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    login(client, teacher.user.username)

    response = client.post(
        f"/score/courses/{course.id}/weights",
        data={"weight_regular": "40", "weight_midterm": "40", "weight_final": "40"},
        follow_redirects=True,
    )
    assert "三项占比之和必须为 100%" in response.get_data(as_text=True)
    db.session.refresh(course)
    assert course.weights == {"平时": 30, "期中": 30, "期末": 40}

    response = client.post(
        f"/score/courses/{course.id}/weights",
        data={"weight_regular": "-10", "weight_midterm": "50", "weight_final": "60"},
        follow_redirects=True,
    )
    assert "占比需在 0~100 之间" in response.get_data(as_text=True)
    db.session.refresh(course)
    assert course.weights == {"平时": 30, "期中": 30, "期末": 40}


def test_course_weights_are_row_level_checked(app: Flask, client: FlaskClient):
    """他人课程 / 学生身份不能改占比（403），且无副作用。"""
    owner, other = make_teacher("owner"), make_teacher("other")
    course = make_course(owner, "C001")
    student = make_student("s1")
    enroll(student, course)

    other_client = app.test_client()
    login(other_client, other.user.username)
    assert other_client.post(
        f"/score/courses/{course.id}/weights",
        data={"weight_regular": "0", "weight_midterm": "0", "weight_final": "100"},
    ).status_code == 403

    student_client = app.test_client()
    login(student_client, student.user.username)
    assert student_client.post(
        f"/score/courses/{course.id}/weights",
        data={"weight_regular": "0", "weight_midterm": "0", "weight_final": "100"},
    ).status_code == 403

    db.session.refresh(course)
    assert course.weights == {"平时": 30, "期中": 30, "期末": 40}


def test_student_sees_weights_but_cannot_edit(app: Flask, client: FlaskClient):
    """学生可查看课程占比与总评，但页面不出现编辑表单。"""
    teacher = make_teacher()
    course = make_course(teacher, "C001")
    student = make_student("s1")
    e = enroll(student, course)
    add_scores(e, 平时=90.0, 期中=80.0, 期末=70.0)
    login(client, student.user.username)

    html = client.get(f"/score/courses/{course.id}").get_data(as_text=True)

    assert "平时 30%" in html and "总评" in html and "79.0" in html
    assert f"/score/courses/{course.id}/weights" not in html
    assert "保存占比" not in html


def test_transcript_shows_weighted_total_and_missing_types(app: Flask, client: FlaskClient):
    """成绩单显示每门课的总评；成绩不齐时提示缺哪一项，不拿缺失项当 0 分。"""
    teacher = make_teacher()
    complete = make_course(teacher, "C001", name="数据结构")
    incomplete = make_course(teacher, "C002", name="操作系统")
    me = make_student("s1")
    e1, e2 = enroll(me, complete), enroll(me, incomplete)
    complete.weight_regular, complete.weight_midterm, complete.weight_final = 50, 20, 30
    add_scores(e1, 平时=90.0, 期中=80.0, 期末=70.0)
    add_scores(e2, 平时=90.0, 期末=70.0)
    db.session.commit()
    login(client, "s1")

    html = client.get("/score/my-scores").get_data(as_text=True)

    assert "82.0" in html and "（50/20/30）" in html
    assert "缺 期中" in html


def test_course_weight_sum_is_enforced_by_database(app: Flask):
    """数据库 CHECK 约束兜底：合计不等于 100 的课程无法落库。"""
    from sqlalchemy.exc import IntegrityError

    course = Course(
        code="C-BAD", name="非法占比", credit=2.0, hours=32, teacher_id=None,
        semester="2025-2026-1", capacity=10,
        weight_regular=40, weight_midterm=40, weight_final=40,
    )
    db.session.add(course)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
    else:  # pragma: no cover
        raise AssertionError("非法占比未被数据库拒绝")
    assert db.session.scalar(select(Course).where(Course.code == "C-BAD")) is None


def test_student_list_links_to_transcript(app: Flask, client: FlaskClient):
    """管理员学生列表每行有「成绩单」入口，直达该生的成绩单页。"""
    target = make_student("s2")
    login(client, make_user("admin1", "admin").username)

    html = client.get("/admin/students").get_data(as_text=True)
    assert f"/score/students/{target.id}/scores" in html


def test_score_history_and_clear_permissions(app, client):
    from gradeapp.models import ScoreChange

    teacher, other = make_teacher("owner"), make_teacher("other")
    course = make_course(teacher)
    student = make_student("s1")
    enrollment = enroll(student, course)
    login(client, teacher.user.username)
    url = f"/score/courses/{course.id}/scores"
    for value in ("80", "80", "90"):
        client.post(url, data={"exam_type": "期末", f"score_{enrollment.id}": value})
    clear = f"{url}/{enrollment.id}/clear"
    other_client = app.test_client()
    login(other_client, other.user.username)
    assert other_client.post(clear, data={"exam_type": "期末"}).status_code == 403
    student_client = app.test_client()
    login(student_client, student.user.username)
    assert student_client.post(clear, data={"exam_type": "期末"}).status_code == 403
    assert "成绩变更记录" not in student_client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    assert client.post(clear, data={"exam_type": "期末"}, follow_redirects=True).status_code == 200
    assert db.session.scalar(select(Score).where(Score.enrollment_id == enrollment.id)) is None
    changes = db.session.scalars(select(ScoreChange).order_by(ScoreChange.id)).all()
    assert [(c.old_score, c.new_score) for c in changes] == [(None, 80), (80, 90), (90, None)]
    assert all(c.actor_id == teacher.user_id and c.source == "网页" for c in changes)
    client.post(clear, data={"exam_type": "期末"})
    assert db.session.scalar(select(func.count()).select_from(ScoreChange)) == 3
    assert "成绩变更记录" in client.get(f"/score/courses/{course.id}").get_data(as_text=True)

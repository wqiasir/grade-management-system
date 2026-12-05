"""个人资料展示和自助编辑。"""
import pytest

from gradeapp.extensions import db
from gradeapp.models import Student, Teacher, User


def make_user(username, role):
    user = User(username=username, role=role, real_name="原姓名")
    user.set_password("password123")
    db.session.add(user)
    db.session.flush()
    if role == "student":
        db.session.add(Student(user=user, sno="24010101", name="原姓名", class_name="计科一班", enroll_year=2024))
    elif role == "teacher":
        db.session.add(Teacher(user=user, tno="T001", name="原姓名", title="教授", department="计算机学院"))
    db.session.commit()
    return user


def login(client, username):
    return client.post("/auth/login", data={"username": username, "password": "password123"})


@pytest.mark.parametrize(("role", "details"), [
    ("admin", ("管理员", "账号信息")),
    ("student", ("学生", "24010101", "计科一班", "2024")),
    ("teacher", ("教师", "T001", "教授", "计算机学院")),
])
def test_profile_displays_role_details_and_empty_contacts(app, client, role, details):
    make_user("person", role)
    login(client, "person")
    html = client.get("/auth/profile").get_data(as_text=True)
    for text in ("原姓名", "邮箱", "联系电话", "暂无", "修改密码", *details):
        assert text in html
    assert '/auth/change-password' in html


@pytest.mark.parametrize("role", ["admin", "teacher", "student"])
def test_edit_profile_updates_only_current_user_and_syncs_name(app, client, role):
    user = make_user("person", role)
    other = make_user("other", "admin")
    login(client, "person")
    response = client.post("/auth/profile/edit", data={
        "real_name": " 新姓名 ", "email": " person@example.com ", "phone": "123456789",
        "role": "admin", "username": "other", "user_id": other.id,
    })
    assert response.headers["Location"] == "/auth/profile"
    db.session.refresh(user)
    db.session.refresh(other)
    assert (user.real_name, user.email, user.phone, user.role, user.username) == (
        "新姓名", "person@example.com", "123456789", role, "person")
    assert other.real_name == "原姓名"
    if role == "student":
        assert user.student.name == "新姓名"
    if role == "teacher":
        assert user.teacher.name == "新姓名"
    html = client.get("/auth/profile").get_data(as_text=True)
    assert "person@example.com" in html and "123456789" in html


def test_profile_validation_and_clearing_contacts(app, client):
    user = make_user("person", "student")
    login(client, "person")
    response = client.post("/auth/profile/edit", data={"real_name": " ", "email": "bad", "phone": "abc"})
    html = response.get_data(as_text=True)
    assert "请输入姓名" in html and "请输入有效的邮箱地址" in html and "请输入有效的联系电话" in html
    assert user.real_name == "原姓名"
    user.email, user.phone = "old@example.com", "123"
    db.session.commit()
    client.post("/auth/profile/edit", data={"real_name": "原姓名", "email": "", "phone": ""})
    assert user.email is None and user.phone is None


def test_profile_handles_missing_role_record(app, client):
    user = User(username="no-record", role="teacher", real_name="测试")
    user.set_password("password123")
    db.session.add(user)
    db.session.commit()
    login(client, "no-record")
    assert "暂无" in client.get("/auth/profile").get_data(as_text=True)
    assert client.post("/auth/profile/edit", data={"real_name": "新姓名"}).status_code == 302


@pytest.mark.parametrize("path", ["/auth/profile", "/auth/profile/edit"])
def test_profile_requires_login(client, path):
    assert "/auth/login" in client.get(path).headers["Location"]
    if path.endswith("edit"):
        assert "/auth/login" in client.post(path).headers["Location"]

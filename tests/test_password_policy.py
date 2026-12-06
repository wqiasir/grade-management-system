import pytest
from sqlalchemy import select

from gradeapp.extensions import db
from gradeapp.models import User
from gradeapp.passwords import default_password, valid_password


@pytest.mark.parametrize(("password", "valid"), [
    ("abcde12", False), ("abcdef12", True), ("abcdefghijklmno1", True),
    ("abcdefghijklmnop1", False), ("abcdefgh", False), ("12345678", False),
    ("ABCdefgh", True), ("1234567!", True), ("abcdefgh!", True),
    ("abcdefgh ", False),
])
def test_password_rules(password, valid):
    assert valid_password(password) is valid


def test_default_password_uses_each_character():
    assert default_password("欧阳娜娜", "25010204") == "oynn25010204"
    assert default_password("张三", "12345", suffix="#") == "zs12345#"
    assert default_password("张三", "1234567890123", suffix="#") == "zs1234567890123#"
    assert default_password("张三", "12345678901234", suffix="#") is None
    assert default_password("张三", "1") is None
    assert default_password("张三", "123456789012345") is None
    assert default_password("张·三", "25010204") is None


@pytest.mark.parametrize(("url", "data", "username"), [
    ("/admin/students/create", {"sno": "25010204", "name": "张·三", "enroll_year": "2025"}, "25010204"),
    ("/admin/teachers/create", {"tno": "1", "name": "张三"}, "1"),
    ("/admin/teachers/create", {"tno": "123456789012345", "name": "张三"}, "123456789012345"),
])
def test_invalid_default_requires_manual_password(app, client, url, data, username):
    admin = User(username="admin", real_name="管理员", role="admin", is_active=True)
    admin.set_password("admin123")
    db.session.add(admin)
    db.session.commit()
    client.post("/auth/login", data={"username": "admin", "password": "admin123"})
    response = client.post(url, data=data)
    assert "请管理员手动指定" in response.get_data(as_text=True)
    assert db.session.scalar(select(User).where(User.username == username)) is None
    response = client.post(url, data={**data, "password": "Valid123"})
    assert response.status_code == 302
    assert db.session.scalar(select(User).where(User.username == username)).check_password("Valid123")

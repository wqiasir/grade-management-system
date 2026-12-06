"""认证蓝图（精简修复版）：登录 / 登出 / 会话保持。"""
from __future__ import annotations

import hashlib
from typing import Optional
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf import FlaskForm
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from wtforms import PasswordField, StringField, SubmitField, validators

from .decorators import login_required
from .extensions import db
from .models import User
from .passwords import validate_password

bp = Blueprint("auth", __name__, url_prefix="/auth")

TOKEN_SALT = "gradeapp-auth-token"
TOKEN_MAX_AGE = 60 * 60 * 24 * 7
ROLE_LABELS: dict[str, str] = {"admin": "管理员", "teacher": "教师", "student": "学生"}


# --------------------------------------------------------------------------- #
# 表单定义
# --------------------------------------------------------------------------- #
class LoginForm(FlaskForm):
    username = StringField("用户名", [validators.DataRequired("请输入用户名"), validators.Length(max=64)])
    password = PasswordField("口令", [validators.DataRequired("请输入口令")])
    submit = SubmitField("登录")

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.user: Optional[User] = None

    def validate_username(self, field: StringField) -> None:
        """严格校验：用户名、密码及账号激活状态。"""
        username = (field.data or "").strip()
        password = self.password.data or ""

        user = db.session.scalar(select(User).filter_by(username=username))
        
        # 统一提示，防止暴露出哪个账号存在
        if user is None or not user.check_password(password):
            self.username.errors.append("用户名或口令错误，请重新输入。")
            return
        
        if not user.is_active:
            self.username.errors.append("该账号已被停用，请联系管理员。")
            return

        # 校验全部通过，绑定 user
        self.user = user


class LogoutForm(FlaskForm):
    """仅用于在模板中生成 CSRF 令牌的空表单。"""


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("原密码", [validators.DataRequired("请输入原密码")])
    new_password = PasswordField("新密码", [
        validators.DataRequired("请输入新密码"),
        validate_password,
    ])
    confirm_password = PasswordField("确认新密码", [
        validators.DataRequired("请再次输入新密码"),
        validators.EqualTo("new_password", message="两次输入的新密码不一致"),
    ])

    def validate_current_password(self, field: PasswordField) -> None:
        if not g.user.check_password(field.data or ""):
            raise validators.ValidationError("原密码错误")


class ProfileForm(FlaskForm):
    real_name = StringField("姓名", [validators.DataRequired("请输入姓名"), validators.Length(max=64)], filters=[lambda value: value.strip() if value else ""])
    email = StringField("邮箱", [validators.Optional(), validators.Length(max=254), validators.Regexp(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", message="请输入有效的邮箱地址")], filters=[lambda value: value.strip() if value else ""])
    phone = StringField("联系电话", [validators.Optional(), validators.Length(max=32), validators.Regexp(r"^[0-9+()\-\s]+$", message="请输入有效的联系电话")], filters=[lambda value: value.strip() if value else ""])


# --------------------------------------------------------------------------- #
# 会话指纹与签名工具
# --------------------------------------------------------------------------- #
def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=TOKEN_SALT)


def _password_fingerprint(user: User) -> str:
    return hashlib.sha256((user.password_hash or "").encode("utf-8")).hexdigest()[:16]


def generate_session_token(user: User) -> str:
    return _serializer().dumps([user.id, _password_fingerprint(user)])


def verify_session_token(token: str, user: User) -> bool:
    try:
        payload = _serializer().loads(token, max_age=TOKEN_MAX_AGE)
        return (
            isinstance(payload, list)
            and len(payload) == 2
            and payload[0] == user.id
            and payload[1] == _password_fingerprint(user)
        )
    except (BadSignature, SignatureExpired):
        return False


# --------------------------------------------------------------------------- #
# 请求钩子与上下文
# --------------------------------------------------------------------------- #
@bp.before_app_request
def load_logged_in_user() -> None:
    user_id = session.get("user_id")
    if user_id is None:
        g.user = None
        return

    user = db.session.get(User, user_id)
    token = session.get("_token", "")

    if not user or not user.is_active or not token or not verify_session_token(token, user):
        session.clear()
        g.user = None
    else:
        g.user = user


@bp.app_context_processor
def inject_auth_helpers() -> dict[str, object]:
    return {"role_labels": ROLE_LABELS, "logout_form": LogoutForm()}


# --------------------------------------------------------------------------- #
# 视图函数
# --------------------------------------------------------------------------- #
@bp.route("/login", methods=("GET", "POST"))
def login():
    if g.get("user") is not None:
        return redirect(url_for("index"))

    form = LoginForm()
    if form.validate_on_submit():
        user = form.user
        assert user is not None
        session.clear()
        session["user_id"] = user.id
        session["_token"] = generate_session_token(user)
        session.permanent = True
        flash(f"欢迎回来，{user.real_name}！", "success")
        return redirect(_safe_next() or url_for("index"))

    if form.is_submitted():
        flash("登录失败，请检查下方提示。", "error")

    return render_template("auth/login.html", form=form)


@bp.get("/profile")
@login_required
def profile():
    return render_template("auth/profile.html")


@bp.route("/profile/edit", methods=("GET", "POST"))
@login_required
def edit_profile():
    form = ProfileForm(obj=g.user)
    if form.validate_on_submit():
        g.user.real_name = form.real_name.data
        g.user.email = form.email.data or None
        g.user.phone = form.phone.data or None
        if g.user.role == "student" and g.user.student:
            g.user.student.name = g.user.real_name
        elif g.user.role == "teacher" and g.user.teacher:
            g.user.teacher.name = g.user.real_name
        db.session.commit()
        flash("个人信息已更新。", "success")
        return redirect(url_for("auth.profile"))
    return render_template("auth/profile_edit.html", form=form)


@bp.route("/change-password", methods=("GET", "POST"))
@login_required
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        g.user.set_password(form.new_password.data)
        db.session.commit()
        session.clear()
        flash("密码修改成功，请使用新密码重新登录。", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/change_password.html", form=form)


@bp.post("/logout")
@login_required
def logout():
    session.clear()
    flash("已安全退出登录。", "success")
    return redirect(url_for("auth.login"))


def _safe_next() -> Optional[str]:
    """只接受站内相对地址，防止用 ``?next=//evil.com`` 做开放重定向。"""
    target = request.args.get("next", "")
    return target if _is_safe_next(target) else None


def _is_safe_next(target: str) -> bool:
    """``?next=`` 白名单判定：仅站内相对路径（``/`` 开头、无 scheme/netloc/反斜杠）。"""
    parts = urlsplit(target)
    return (
        bool(target)
        and not parts.scheme
        and not parts.netloc
        and target.startswith("/")
        and "\\" not in target
    )


__all__ = ["bp", "LoginForm", "LogoutForm", "ROLE_LABELS", "generate_session_token", "verify_session_token"]

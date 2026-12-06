"""密码规则及账号默认密码。"""
from pypinyin import lazy_pinyin
from wtforms.validators import ValidationError

PASSWORD_ERROR = "密码须为8到16个字符，且包含数字、大写字母、小写字母、特殊字符中的至少两类。"


def valid_password(password: str) -> bool:
    categories = (
        any("0" <= c <= "9" for c in password),
        any("A" <= c <= "Z" for c in password),
        any("a" <= c <= "z" for c in password),
        any(not c.isalnum() and not c.isspace() for c in password),
    )
    return 8 <= len(password) <= 16 and sum(categories) >= 2


def validate_password(form, field) -> None:
    if not valid_password(field.data or ""):
        raise ValidationError(PASSWORD_ERROR)


def default_password(name: str, number: str, suffix: str = "") -> str | None:
    initials = []
    for char in name:
        syllable = lazy_pinyin(char, errors=lambda _: [""])[0]
        if not syllable or not ("a" <= syllable[0] <= "z"):
            return None
        initials.append(syllable[0])
    password = "".join(initials) + number + suffix
    return password if valid_password(password) else None

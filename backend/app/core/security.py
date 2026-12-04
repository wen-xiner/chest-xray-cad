"""密码哈希与令牌签发。

密码用标准库 PBKDF2-HMAC-SHA256，不引入 passlib：
passlib 1.7.4 与 bcrypt 4.x 存在已知兼容问题（读取 __about__ 报错），
而标准库实现零依赖、格式可控，满足「不可逆加密存储」的要求。

存储格式：pbkdf2_sha256$<迭代次数>$<salt_hex>$<hash_hex>
把迭代次数写进哈希串，将来提高强度时可平滑迁移，老哈希仍可校验。
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.core.config import settings

_ALGORITHM = "pbkdf2_sha256"
_ITERATIONS = 600_000  # OWASP 对 PBKDF2-HMAC-SHA256 的建议下限
_SALT_BYTES = 16
_HASH_BYTES = 32


def hash_password(password: str) -> str:
    """生成不可逆的密码摘要。"""
    if not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS, _HASH_BYTES)
    return f"{_ALGORITHM}${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码。格式非法或算法不匹配时返回 False，不抛异常。"""
    try:
        algorithm, iterations_s, salt_hex, digest_hex = stored.split("$")
        if algorithm != _ALGORITHM:
            return False
        iterations = int(iterations_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, AttributeError):
        return False

    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, len(expected)
    )
    return hmac.compare_digest(actual, expected)


def needs_rehash(stored: str) -> bool:
    """判断旧哈希是否需要按当前强度重算。"""
    try:
        algorithm, iterations_s, _, _ = stored.split("$")
    except ValueError:
        return True
    return algorithm != _ALGORITHM or int(iterations_s) < _ITERATIONS


def create_access_token(subject: str | int, extra: dict[str, Any] | None = None) -> str:
    """签发访问令牌，sub 存用户主键。"""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(subject),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
        "type": "access",
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def decode_token(token: str) -> dict[str, Any]:
    """解析令牌，失败时抛 jwt.PyJWTError，由调用方转为 401。"""
    return jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])

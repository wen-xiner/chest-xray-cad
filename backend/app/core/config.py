"""应用配置。

所有配置项均可由环境变量覆盖，默认值面向本地开发。
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- 应用 ----
    app_name: str = "chest-xray-cad"
    app_env: str = "dev"
    debug: bool = True
    api_v1_prefix: str = "/api/v1"

    # ---- 数据库 ----
    database_url: str = "sqlite:///./storage/dev.db"
    # SQL 回显单独开关：DEBUG 打开时不希望日志被 SQL 淹没
    sql_echo: bool = False

    # ---- 认证 ----
    # 占位值仅用于本地开发；长度不足 32 字节时 PyJWT 会对 HS256 报警，
    # 因此默认串本身长度合规，靠 is_insecure_secret 判断是否仍在用占位值。
    secret_key: str = "dev-only-placeholder-secret-key-please-change-before-deploy"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 120

    # ---- 存储 ----
    storage_root: Path = Path("./storage")

    # ---- 推理 ----
    model_root: Path = Path("./storage/models")
    inference_device: str = "cpu"
    default_confidence_threshold: float = 0.5

    # ---- 上传 ----
    max_upload_mb: int = 200
    allowed_image_suffixes: str = ".dcm,.dicom"

    # ---- 报告 ----
    # 影像科常规双签：审核医师不能与报告医师是同一人
    enforce_double_sign: bool = True

    # ---- 跨域 ----
    # 前后端分离部署、或从局域网其他设备直连后端时需要。
    # 走 vite 代理时是同源请求，用不到；这里放开到内网私有网段的任意端口，
    # 属于科研原型的便利设定，正式对外部署应改为显式白名单。
    cors_allow_origin_regex: str = (
        r"^http://("
        r"localhost|127\.0\.0\.1"
        r"|192\.168\.\d{1,3}\.\d{1,3}"
        r"|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
        r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
        r")(:\d+)?$"
    )

    @property
    def images_dir(self) -> Path:
        return self.storage_root / "images"

    @property
    def cache_dir(self) -> Path:
        return self.storage_root / "cache"

    @property
    def allowed_suffixes(self) -> set[str]:
        return {s.strip().lower() for s in self.allowed_image_suffixes.split(",") if s.strip()}

    @property
    def is_insecure_secret(self) -> bool:
        """密钥是否仍是占位值或短于 HS256 的建议长度。"""
        key = self.secret_key
        return (
            len(key.encode("utf-8")) < 32
            or "placeholder" in key
            or "change-me" in key
            or key.startswith("dev-only")
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

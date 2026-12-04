"""测试包的统一配置。

必须在任何 app.* 模块导入之前设置环境变量：
config 模块在导入时就会实例化 Settings 并缓存，引擎也在 session 导入时创建，
晚了就改不动了。因此这段代码放在包的 __init__ 里，靠"导入 tests 子模块时
必然先执行包初始化"这一顺序保证生效。
"""

from __future__ import annotations

import os
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent

os.environ["DATABASE_URL"] = f"sqlite:///{(_TESTS_DIR / 'test.db').as_posix()}"
os.environ["STORAGE_ROOT"] = (_TESTS_DIR / "storage").as_posix()
os.environ["SQL_ECHO"] = "false"
os.environ["APP_ENV"] = "test"
os.environ.setdefault("INITIAL_ADMIN_PASSWORD", "Admin@12345")

TEST_DB = _TESTS_DIR / "test.db"
TEST_STORAGE = _TESTS_DIR / "storage"
SAMPLE_DIR = _TESTS_DIR / "_samples"

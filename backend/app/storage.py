"""本地对象存储（ADR-04 起步版）。

- 按 sha256 内容寻址：同内容只占一份磁盘（hash 去重）；
- 但业务行（DocumentVersion）独立存在——去重不共享权限；
- object_key 不暴露给客户端，文件名只作元数据。
"""
import hashlib
from pathlib import Path

from app.config import settings


def _root() -> Path:
    # backend/var/storage；生产换 S3 兼容存储时保持接口不变
    root = Path("./var/storage")
    root.mkdir(parents=True, exist_ok=True)
    return root


def save(content: bytes) -> tuple[str, str, int]:
    """存入字节流，返回 (object_key, sha256, size_bytes)。"""
    sha = hashlib.sha256(content).hexdigest()
    key = f"{sha[:2]}/{sha}"
    path = _root() / key
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():  # 内容寻址：已存在即同内容，跳过写入
        path.write_bytes(content)
    return key, sha, len(content)


def open_object(object_key: str) -> bytes:
    path = _root() / object_key
    if not path.exists():
        raise FileNotFoundError(object_key)
    return path.read_bytes()

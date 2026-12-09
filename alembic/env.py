"""Alembic 迁移入口。

迁移命令通过 ``P0_DATABASE_URL`` 获取目标数据库；不把连接串写入
``alembic.ini``，避免密码进入代码或日志。导入全部 ORM 模型后，
``target_metadata`` 才能支持自动生成迁移和 schema 差异检查。
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app.config import get_settings
from app.db import models  # noqa: F401  # 注册所有 ORM 模型
from app.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
_CHECKPOINTER_TABLES = {
    "checkpoint_migrations",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
}


def include_object(object_, name: str, type_: str, reflected: bool, compare_to) -> bool:
    """Leave LangGraph's runtime checkpoint schema under the checkpointer's ownership."""
    table_name = (
        name if type_ == "table" else getattr(getattr(object_, "table", None), "name", None)
    )
    return table_name not in _CHECKPOINTER_TABLES


def database_url() -> str:
    """读取并校验迁移目标 URL，只允许项目约定的 psycopg 驱动。"""

    url = os.getenv("P0_DATABASE_URL") or get_settings().p0_database_url
    if not url:
        raise RuntimeError("P0_DATABASE_URL is required for Alembic migrations")
    if not url.startswith("postgresql+psycopg://"):
        raise ValueError("P0_DATABASE_URL must use the postgresql+psycopg:// driver")
    return url


def run_migrations_offline() -> None:
    """生成不连接数据库的 SQL，供审查或发布前检查使用。"""

    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """连接目标数据库执行迁移。每次命令使用短生命周期连接池。"""

    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = database_url().replace("%", "%%")
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

# P0 PostgreSQL 准备

## 范围

本步骤只说明 P0 阶段使用的 PostgreSQL，不修改现有 Qdrant 服务，也不负责 Redis、Keycloak 和对象存储的业务接入；这些基础设施由 `docker-compose.p0.yml` 的其他服务定义独立管理。

PostgreSQL 是 P0 的权威业务数据库，计划用于保存用户、会话、消息、任务、任务事件、资产元数据、记忆元数据和 outbox 事件。独立容器、持久化卷、SQLAlchemy 模型和 Alembic 初始迁移已建立；Agent 主流程仍使用现有 SQLite checkpoint、Qdrant 和本地资产存储。

## 设计约束

- 使用独立的 `docker-compose.p0.yml`，不改动当前 `docker-compose.yml`。
- 使用命名卷 `imggen_agent_p0_postgres_data`，避免数据库数据落入代码目录。
- PostgreSQL 18 将数据保存在版本化子目录；命名卷挂载到容器内的 `/var/lib/postgresql`，不要改挂到旧版默认路径 `/var/lib/postgresql/data`。
- 主机只绑定 `127.0.0.1:5433`，避免暴露到局域网，也避开常见的本机 PostgreSQL 5432 端口冲突。
- `.env.p0` 只保存在本地，不提交真实密码。
- 暂不使用 `docker compose down -v`，避免误删数据库卷。

## 准备环境文件

先进入 agent 目录并复制模板：

```powershell
cd D:\ImgGen\agent
Copy-Item .env.p0.example .env.p0
notepad .env.p0
```

至少修改 `P0_POSTGRES_PASSWORD`。`P0_DATABASE_URL` 中的密码必须同步；如果密码包含 `@`、`:`、`/`、`#` 或空格，需要先按 URL 规则编码。`.env.p0` 已被 Git 忽略。

## 检查 Compose 配置

启动前先做不连接 Docker 守护进程的静态检查：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml config
```

命令没有报错并输出解析后的 `postgres` 服务时，说明环境变量和 Compose 文件格式正确。

## 启动 PostgreSQL

请先启动 Docker Desktop，并确认使用 Linux containers。然后执行：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml up -d postgres
docker compose --env-file .env.p0 -f docker-compose.p0.yml ps
```

`ps` 中应看到 `postgres` 为 `Up`，健康检查完成后显示 `healthy`。也可以直接检查数据库是否接受连接：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml exec postgres pg_isready -U imggen_agent -d imggen_agent
```

预期输出包含 `accepting connections`。`imggen_agent` 用户和数据库名称来自 `.env.p0`，如果你修改了它们，请同步替换命令参数。

## 停止服务

停止容器但保留数据库卷：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml stop postgres
docker compose --env-file .env.p0 -f docker-compose.p0.yml down
```

不要在当前阶段执行 `docker compose down -v`，除非明确要清空 P0 数据库。

## 运行 schema 迁移

在 `imggen-agent` Conda 环境中安装项目依赖后，将本地连接串导入当前 PowerShell 进程并执行 Alembic。连接串只从 `.env.p0` 读取，不应粘贴到命令历史或提交到仓库：

```powershell
$line = Get-Content .env.p0 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
$env:P0_DATABASE_URL = $line.Substring('P0_DATABASE_URL='.Length)
try {
    conda run -n imggen-agent alembic upgrade head
} finally {
    Remove-Item Env:P0_DATABASE_URL -ErrorAction SilentlyContinue
}
```

检查当前迁移版本及待迁移差异：

```powershell
conda run -n imggen-agent alembic current
```

schema 包含用户与 OIDC 身份、会话/消息、任务/事件、资产和记忆元数据、事务 outbox。W5 已接入 PostgreSQL 会话/任务 repository 与 API、owner 校验、幂等命令和 Worker 状态写入；W6 新迁移 `42f19a8c6d31` 在 assets 增加安全文件名、软删除时间和生命周期索引。应用该迁移后，预期 head 为 `42f19a8c6d31`。W6 资产/记忆业务 API 与对象生命周期代码已实现；数据库迁移及实时集成验收按 [W6 验收文档](w6-acceptance.md) 完成。不要在未确认和备份前对现有数据库执行迁移、降级或清理。

需要审查回滚内容时，只生成 SQL，不要对包含业务数据的库直接执行 downgrade：

```powershell
conda run -n imggen-agent alembic downgrade head:base --sql
```

现有 Qdrant 向量、SQLite checkpoint 和资产文件均不属于此迁移；不会把它们自动搬入 PostgreSQL。

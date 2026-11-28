# DSH 最小使用入口

这份说明专门给 DSH 使用。DSH 不需要把整个开发便携包当成可安装工具箱，也不要套用 Claude、Codex、Pi 或 Hermes 的项目钩子。

## 先读什么

只需要按这个顺序：

1. 本文件：确认 DSH 的边界和模块选择。
2. 目标项目的 `docs/project/OVERVIEW.md`：了解项目目标和完成条件。
3. 目标项目的 `docs/project/DEVELOPMENT.md`：了解真实的运行、测试和交付约定。
4. 目标项目的 `docs/project/TASKS.md`：了解当前任务顺序和验收条件。
5. Git 管理目录里的 `agent-suite-project/WORK.md`：了解上次进度、已验证结果、阻塞和下一步。

如果目标项目不是 Git 仓库，只读项目现有说明；不要为了使用本包擅自初始化、提交或改造项目。

## 先盘点 DSH 已有技能

在便携包目录运行只读盘点：

```powershell
python .\devsuite.py inventory
```

盘点优先读取 `DSH_PROFILE_DIR\skills`；未设置该环境变量时，读取 `%USERPROFILE%\.dsh\skills`。只有目录内存在 `SKILL.md` 的同名技能才会标为“已存在”，可以跳过重复项。它不读取或修改配置，也不检查其他客户端。

盘点范围不包括 DSH 应用自带技能和已启用插件；因此“未发现”不等于 DSH 没有同类能力。技能正文只按当前任务需要读取，不要默认安装整包技能。

## 按任务选择模块

| 模块 | DSH 是否需要 | 用途 |
|---|---|---|
| 项目说明、开发约定、任务清单、工作记忆 | 必需 | 让 Agent 知道目标、规矩、当前进度和下一步 |
| `skills/plan` | 按需 | 任务较大、需要先拆计划时才读 |
| `skills/systematic-debugging` | 按需 | 排查 Bug 或测试失败时才读 |
| `skills/senior-engineer-autopilot` | 按需 | 需要架构判断、风险审查或复杂交付时才读 |
| `skills/github-*` | 按需 | 只有涉及 GitHub 登录、仓库或 PR 时才读 |
| `project/project-memory.py` | 仅辅助 | DSH 没有通用项目钩子；可用它只读查看或预览项目资料 |
| `sync-suite.py` | 不需要 | 这是其他客户端的安装和配置工具；不要在 DSH 中运行 |
| `project/project_adapters.py` | 不需要 | Claude/Codex/Pi 的项目钩子适配器，DSH 不使用 |
| `bridge/lantai_mcp_bridge.py` | 默认不需要 | 只有确认 DSH 的 MCP 配置格式并单独完成授权后才考虑；当前包不提供 DSH MCP 适配 |
| Claude/Codex/Pi/Hermes 接入 | 不需要 | 不要登记、不安装、不修改这些客户端的配置 |

## 给 DSH 的直接提示

把仓库链接发给 DSH 后，使用下面这段话：

> 这是一个开发便携包。你现在是 DSH，不要读取或安装整套模块。请只阅读 `docs/DSH-最小使用.md`，再按其中顺序读取目标项目的项目说明、开发约定、任务清单和工作记忆。根据当前任务按需选择 `plan`、`systematic-debugging`、`senior-engineer-autopilot` 或 `github-*` 技能。不要运行 `sync-suite.py`，不要使用 Claude/Codex/Pi/Hermes 钩子，不要修改 DSH 配置，不要连接兰台。先用中文告诉我你实际读取了哪些资料、判断需要哪些模块，以及下一步计划。

## 进度收口

DSH 每完成一段实质工作、验证一次结果、遇到阻塞或准备暂停时，应更新目标项目的 `TASKS.md` 和 Git 管理目录里的 `WORK.md`。只写已核实事实，区分已完成、已验证、待验证、阻塞和下一步；不要记录聊天全文、密钥或未授权的外部操作。

## 当前限制

本包不会自动让 DSH 发现技能，也不会自动修改 DSH 配置。DSH 的原生技能、MCP 和项目接入机制必须先由 DSH 官方文档或当前安装的 `dsh-doc` 核实；不要根据其他客户端的配置格式猜测。

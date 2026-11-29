# 项目资料、接入与工作记忆

项目资料准备和客户端接入是独立动作。安装 MCP 或 Skills 不触发任何项目写入；接入后的启动路径只读资料，首次启动也不创建骨架。

使用 Python 3.11+ 和 Git。目标须已经位于 Git 工作目录内；本工具不执行 `git init`。以下命令在便携包根目录运行。

## 明确范围后先预览

```powershell
$tool = '.\project\project-memory.py'
$repo = 'D:\Projects\demo'
python $tool status --project $repo
python $tool context --project $repo
$p = python $tool prepare --project $repo | ConvertFrom-Json
$p | ConvertTo-Json -Depth 30
# 核对预览后：
python $tool prepare --project $repo --apply --plan-id $p.plan_id
```

不带 `--apply` 零写入。预览指纹绑定本次内容、范围和已有状态；漂移会拒绝写入。所选目录可以是仓库子目录，`project` 与 `git_root` 分开报告。资料只写所选范围，上层至 Git 根的规则列为继承来源，不能在未读规则时随意生成默认资料。

工具优先识别已有 README、开发说明、任务及规则文档。只有没有未审阅资料和扫描缺口时，才提出缺少的 `docs/project/` 骨架及阅读入口。深度或数量上限、不可读、链接等情况明确列为未覆盖，不当作缺失。骨架不等于业务目标和运行命令已核实。

## 资料在自定义位置时

由助手查阅项目资料和代码，提供本地审阅 JSON；工具只检查来源与补丁一致性，不替助手证明语义。示意结构：

```json
{
  "schema": 1,
  "project": "D:\\Projects\\demo",
  "sources": {"README.md": "文件的SHA256", "src/app.py": "文件的SHA256"},
  "roles": {"overview": ["README.md"], "development": [], "tasks": [], "rules": []},
  "inherited_rules": {},
  "patches": [],
  "pending": ["业务验收条件仍需确认"],
  "conflicts": []
}
```

实际填写真实 SHA256，不能照搬占位值。`sources` 可含补丁引用的代码，角色引用只能指向已列来源。`inherited_rules` 填预览给出的上层规则绝对路径到实际 SHA256 的映射；父规则变动后需重新审阅。显式映射中未选的角色不会被强行补成另一份文档。

需要修改已有资料时，`patches` 中每项包含：

```json
{
  "path": "README.md",
  "before_sha256": "修改前文件的SHA256；新文件用null",
  "text": "完整候选正文",
  "sources": [{"path": "src/app.py", "sha256": "来源文件的SHA256", "lines": [1, 5]}]
}
```

来源行号、哈希和目标原文都必须匹配。只接受项目 Markdown 资料补丁，不改代码或客户端配置，不凭代码反推用户业务决定。存在冲突时先确认处理；疑似秘密不显示正文、不写入。

```powershell
$review = 'D:\Reviews\demo-review.json'
$p = python $tool prepare --project $repo --review $review | ConvertFrom-Json
$p | ConvertTo-Json -Depth 30
python $tool prepare --project $repo --review $review --apply --plan-id $p.plan_id
```

阅读映射保存在本工作树 Git 元数据中，内容变化标过期；`context_verified` 始终不因生成骨架或映射而变成真。逐文件准备失败会报告已成功部分和剩余项。重试重新盘点，保留独立成功，已有用户后改内容不会被原样覆盖。

## 接入一个客户端配置

```powershell
$profile = 'D:\AgentProfiles\claude'
$p = python $tool enroll --project $repo --client claude --profile $profile --runtime-dir 'D:\AgentSuiteRuntime' | ConvertFrom-Json
$p | ConvertTo-Json -Depth 30
python $tool enroll --project $repo --client claude --profile $profile --runtime-dir 'D:\AgentSuiteRuntime' --apply --plan-id $p.plan_id
```

`--profile` 选的是客户端配置目录，不能据此声称当前宿主正在用它。稳定模式复制公开程序、技能及支持文件到按内容版本划分的目录，校验清单和读回哈希；解释器及必要的 Python 依赖须位于包外并长期保留。包内虚拟环境不会复制，使用它执行稳定接入会被拒绝。

明确希望引用原包时，用 `--portable-reference` 替代 `--runtime-dir`，并承担保留原包及解释器路径的要求。

| 客户端 | 接入方式与边界 |
| --- | --- |
| Claude Code | 项目本地 SessionStart，配置实例不匹配则不提供上下文 |
| Codex | 项目本地钩子；宿主版本能力与批准需单独核实 |
| Pi | 项目扩展；须由支持该扩展格式的宿主发现和信任 |
| Hermes | 显式 `launch-hermes --project <目录> --profile <配置目录>`，仅为本次子进程设置上下文和配置目录 |
| DSH / WorkBuddy / ZCode | 不写项目钩子；用 `status` / `context` 找真实资料入口并手动阅读 |

Hermes 的旧 `--prepare-only` 现在仅显示上下文，不创建资料、不启动进程。已经运行的其他 Hermes 会话不会因此切换项目。

原生钩子的子目录隔离尚无充分证据，因此子项目暂用资料准备、手动阅读或 Hermes 显式入口。同客户端第二配置会共用项目钩子时拒绝写入，不伪装成实例隔离。不同客户端可登记到同一项目，共用资料但分别停用。

已被 Git 跟踪的钩子文件、冲突条目或不能保护本机绝对路径的忽略规则会阻断接入。不要强制覆盖。配置内部失败尽量回退本次变更，备份路径在回执中；若检测到并发修改，不覆盖他人编辑，会明确要求核对。

旧版无配置实例的登记仅作历史显示，不自动激活。只有核实来源后才使用 `--migrate-legacy`，它也不会绕过冲突保护。

## 任务分别记账

`WORK.md` 是有长度限制的历史交接笔记，不是聊天全文。独立任务通过 `task-update` 分开记录，避免多个智能体争用一个“当前任务”。输入示例：

```json
{
  "schema": 1, "task_id": "feature-a", "expected_revision": 0,
  "goal": "本轮明确的目标", "state": "planned", "owner": "负责的智能体",
  "acceptance": ["可观察的验收条件"], "next": "接下来先检查什么", "evidence": []
}
```

`state` 接受 `planned`、`in_progress`、`paused`、`blocked`、`completed`。新任务预期版本为 0，以后用 `tasks` 返回的实际 `revision`。版本冲突拒绝覆盖。

```powershell
python $tool tasks --project $repo
$record = 'D:\Reviews\task.json'
$p = python $tool task-update --project $repo --record $record | ConvertFrom-Json
python $tool task-update --project $repo --record $record --apply --plan-id $p.plan_id
```

历史记录不授予权限，`tasks` 不选择或自动恢复任何任务。分支、检出及业务目标改变时，由助手重新核对适用性。

## 验证与停用

`verify --project ... --client ... --profile ...` 先预览，再用 `--apply --plan-id ...` 保存本地验证证据。它只检查运行副本完整性和钩子哈希，不启动 MCP、不做握手、不调用模型。`evidence --project ...` 保留历次结果，配置、分支、资料、运行文件等相关条件改变后标过期。

`disable --project ... --client ... --profile ...` 同样先预览再确认，只停止这一配置与项目之后的读取。资料、其他登记、工作记忆、共享组件和已写钩子都保留；当前会话已经载入的上下文须结束会话才能清除。

私有状态位于 `status` 返回的 Git 元数据路径，子项目与其他 worktree 各自隔离，不随普通代码提交上传。本地不等于不会外发：客户端把资料作为模型上下文时，所用模型服务仍可能收到它。不要记密钥和禁止出机的内容。

本版测试不证明真实宿主信任、发现、会话加载、MCP 业务连通或模型遵循 Skill；这些状态应逐项验收。

# DSH 最小使用入口

DSH 使用自己的配置和项目规则入口。本包提供独立的只读盘点，按所选配置和显式选定的智能体预设核对 MCP、技能来源和规则候选，不套用其他客户端的配置或项目钩子，不写入 DSH。

## 先盘点选定配置

```powershell
python .\devsuite.py inventory --client dsh
$profile = Join-Path $env:USERPROFILE '.dsh\profiles\desktop'
python .\devsuite.py inventory --client dsh --profile $profile --project 'D:\Projects\demo'
python .\devsuite.py inventory --client dsh --profile $profile --dsh-preset standard --project 'D:\Projects\demo'
```

第一条命令只列候选，不擅选 `desktop`。第二条明确选择桌面配置，返回宿主范围和预设候选；第三条再显式观察 `standard` 预设。这些只是示例，须换成本次要检查的配置、预设 ID 和项目。DSH 主目录默认是 `~/.dsh`，也可由 `DSH_HOME` 指定；具体配置位于其 `profiles/<name>`。主目录和具体配置不是一回事，`DSH_PROFILE_DIR` 不是本版采用的官方入口。

菜单第 1 项支持 DSH 配置候选；选定具体配置后可填写预设 ID 和项目目录，两项均可留空。盘点不会运行 `dsh`、配置转储、插件、技能或 MCP，也不读取凭据文件。选择某个配置或预设不能证明当前会话正在使用它。

桌面组合包可以禁用宿主层的文件系统技能和项目规则读取，再在每个智能体预设中声明这些能力。只看宿主层会漏掉预设里的能力；所以未指定 `--dsh-preset` 时不擅选预设，也不把宿主层禁用解释成整个桌面不可用。明确选择后，先完成宿主补丁组合，再追加该预设的独立观察视图。重复、禁用、缺失或动态声明的预设会保留未知。

工具从 PATH 中的 DSH 启动文件位置寻找已安装的运行时，只读包清单；无法确认时会说明未覆盖。也可明确给出已安装的 DSH 包根目录：

```powershell
python .\devsuite.py inventory --client dsh --profile $profile --project 'D:\Projects\demo' --dsh-runtime 'D:\Tools\dsh\node_modules\@deepseek-ai\dsh'
```

这里只选择观察来源，不安装或启动运行时；命令行运行时也不等于桌面当前使用的运行时。解析 YAML 需要已有环境中的 PyYAML，依赖未准备时不会自动下载。

## 盘点分别说明什么

- 配置：按所选 profile 的 `package.json` 读取 bundle 声明，依次观察 bundle、profile 和 DSH home 的补丁层；不把生成用的空 `cordis.yml` 当完整配置。
- 预设：列出静态注册的预设 ID、启用状态和来源。只有显式、唯一且静态可读的预设才追加组件视图；输出区分宿主和所选预设，活动会话仍为未知。
- MCP：识别 DSH 原生的独立 MCP 插件行及禁用状态。输出名称、来源和指纹，隐藏命令、参数、环境值、服务地址及动态表达式。声明不代表连接成功。
- 技能：观察已声明的文件系统 provider，区分项目 `.dsh/skills`、项目 `.agents/skills`、自定义目录、用户 DSH 技能、共享用户技能及显式 bundled 根。共享根默认是 `~/.agents/skills`，可由 `DSH_AGENTS_HOME` 指定。
- 读取规则：列出原生规则 loader 的设置与规则文件候选。默认项目基础文件是 `AGENTS.md`、`CLAUDE.md`，随后是 `AGENTS.local.md`、`CLAUDE.local.md`；同一目录多个文件都可能加载，不能只看第一个。

DSH 文件系统技能发现只看根目录下的 `<目录>/SKILL.md` 和平铺 `.md`，不递归寻找分类子目录。技能名和描述须来自有效的 YAML 头部，不能把任意同名目录当作可发现的技能。静态候选、内容同源、优先级、实际发现和当前会话加载分别报告；自定义目录的相对路径按启动工作目录解释，缺少项目范围时不能猜。

同名技能仅代表名称一致，不能据此跳过来源和内容核对。报告中的 `conflict` 表示与包内技能内容不一致，不代表本机版本损坏或不能运行；保留已有版本，审查差异后再决定是否另行替换，不能据此自动重装。以工具返回的来源、内容哈希、冲突及限制为准；未发现不能扩大成整个 DSH 没有这种能力。

静态盘点不执行 JavaScript 表达式，不复现插件内部动态注册、启动参数额外补丁、宿主权限、版本兼容判定和运行时覆盖。第三方插件自带的技能不能因为包目录存在就算启用。这些限制保留在报告中，未知项不能用于自动补装。

MCP 声明指纹用于比较惰性解析后的配置；动态表达式会统一替换为未知标记，因此指纹不检测表达式原文的变化，也不证明表达式求值结果相同。配置文件自身的哈希另列在读取证据中。

## 再看项目已有资料

项目资料的查看和准备已移到 [project-init](https://github.com/JIUSHIQINGSHAN/project-init)。在 project-init 文件夹里运行：

```powershell
python .\source\projectinit.py status --project 'D:\Projects\demo'
python .\source\projectinit.py context --project 'D:\Projects\demo'
```

按实际返回的阅读入口依次了解目标、开发约定、任务、规则和工作记忆，不假定都在 `docs/project/`。子目录须先读上层继承规则，包括两个 `.local.md` 入口。历史笔记是资料，暂停或完成的任务不自动恢复。

本包和 project-init 都不自动新建第二套 DSH 规则、不登记额外自动启动钩子。已有规则可以指向项目资料，但是否确实进入当前会话仍须由 DSH 的宿主证据验证。

需要准备资料时，用 project-init 单独预览 `prepare`，由助手先查代码和文档，再给出有来源的阅读映射或候选补丁，格式见 project-init 的 README。用户确认具体预览后才带 `--apply --plan-id` 写入。安装 Skills 或打开项目不会隐式创建资料。

非 Git 项目只读已有说明，不为此擅自 `git init`。自定义资料、未覆盖路径或规则冲突未查清前，不新建同义骨架。

## 按任务读技能

复杂交付可读 `senior-engineer-autopilot`；排错读 `systematic-debugging`；拆计划读 `plan`；涉及 GitHub 再读相应 `github-*`。不要把整包技能默认全部加载或安装。Matt 与 MWG 是 `repositories.json` 中的仓库引用，不是已安装技能。

给 DSH 的提示可以是：

> 先阅读本文件，按本次选定配置列出预设候选；明确本次要观察的预设后，再盘点已知技能和 MCP。从目标项目的实际入口读取资料，分别说明来源相符、内容不同、未知、明确缺失和未验证的部分。保留本机已有版本；仅处理本轮选择的范围，不修改 DSH 配置，不连接 MCP，不套用其他客户端的项目钩子。准备资料也要先预览，不自动恢复历史任务。

有实质进展后分别记录已修改、已验证、待验证和下一步；任务更新使用预期版本，不覆盖其他智能体进度。不记录聊天全文、凭据或未授权外部操作。

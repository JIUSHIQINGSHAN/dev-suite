# 开发便携包：客户端组件盘点与技能

本包负责客户端这一侧：盘点所选客户端配置里已有的组件，再按需补齐六项基础技能或兰台 MCP。已经装过 MCP 或 Skills 的客户端不必重复安装。

项目那一侧（准备项目资料、接入客户端读取入口、工作记忆、任务与验证）已拆到单独的仓库 [project-init](https://github.com/JIUSHIQINGSHAN/project-init)，两边可以分开使用，运行时互不依赖。

这是本地实施版。随包旧 HTML 仅保留作历史资源示意，命令和行为以本文件为准。旧版客户端实测记录不作为本版的宿主验收结果。

## 最简单的入口

Windows 双击 `开发包.cmd`，按数字选择：1 快速检查哪些模块已经存在，2 选择并补齐技能。写入操作先显示预览，输入 `y` 才执行；取消不写入。菜单会要求选择客户端配置目录和稳定运行目录，不猜测当前会话使用哪套配置。

命令行总入口为 `devsuite.cmd` 或 `python .\devsuite.py`。需要 Python 3.11+。工具不自动下载依赖、启动 MCP、联网或开始业务开发。

## 先盘点，不重复安装

在解包目录运行，把路径换成本次实际选择的目录：

```powershell
python .\devsuite.py inventory
python .\devsuite.py inventory --client claude --profile 'D:\AgentProfiles\claude' --project 'D:\Projects\demo'
```

不指定客户端或配置时只展示选择入口，不默认 DSH。同名不代表同源；盘点会区分来源相符、冲突、未知和明确缺失。配置声明、是否启用、当前会话加载和业务验证分别报告，文件存在不等于可用。

适配器各有能力边界：

| 客户端 | 组件范围 |
| --- | --- |
| Claude Code | 明确配置目录中的 MCP、Skills 及可识别插件证据 |
| Codex | MCP；用户 Skills 位于共享 `~/.agents/skills`，不是各配置私有目录 |
| Pi | Skills；MCP 写入需核对本机原生插件格式 |
| Hermes | 明确配置目录中的 MCP、Skills |
| DSH | 独立只读盘点：多配置及预设候选、静态补丁、MCP 声明及多来源技能；区分宿主和显式预设的原生规则候选，见 `docs/DSH-最小使用.md` |
| WorkBuddy / ZCode | 未核实范围标未知；不猜测配置，不写入 |

Codex 的共享技能不能伪装成某一配置实例私有安装，因此 `--profile` 模式会拒绝这类技能写入。原生插件和当前会话有效覆盖仍可能未完全覆盖，查看盘点返回的限制。

DSH 的 `--profile` 指具体的 `DSH_HOME/profiles/<name>` 配置目录，省略时只列候选。选定配置后会列出预设，显式使用 `--dsh-preset <预设ID>` 才观察该预设里的技能和规则；宿主层禁用不等于整个桌面不可用。共享技能默认来自 `~/.agents/skills`；文件系统技能只发现直接子级或平铺 Markdown，不递归搜索分类目录。可用 `--project` 核对项目范围、`--dsh-runtime` 明确已安装的运行时观察来源，均只读。同名技能内容不同也不能自动覆盖。动态插件注册、启动时覆盖和真实会话加载保留未知，不能据此自动补装。

## 项目资料与接入

准备项目资料、接入客户端读取入口（Claude Code 和 Codex 的项目钩子、Pi 的项目扩展、Hermes 的显式启动器）、工作记忆、任务与验证都在 [project-init](https://github.com/JIUSHIQINGSHAN/project-init)。拆分前写在项目 `.git/agent-suite-project/` 里的记录，目录名和格式都没变，用 project-init 照常读取。

本包的 `inventory --project` 只读核对项目范围的组件覆盖关系，不准备资料，也不写项目钩子。

## 按需补齐某个组件

例如只补一个 Claude Skill，不默认安装整包。客户端安装命令必须用 `--skill` / `--mcp` 点名组件；确实需要选定类别的全部资源时显式使用 `--all-components`，不能与单项选择混用。`--only` 进一步限定类别：

```powershell
$profile = 'D:\AgentProfiles\claude'
$flags = @('--target', 'claude', '--profile', $profile, '--only', 'skills', '--skill', 'systematic-debugging', '--link-mode', 'junction', '--runtime-dir', 'D:\AgentSuiteRuntime')
$preview = python .\sync-suite.py @flags --dry-run | ConvertFrom-Json
$preview | ConvertTo-Json -Depth 30
python .\sync-suite.py @flags --plan-id $preview.plan_id
```

稳定模式（`--runtime-dir`）把公开运行文件复制到按内容版本划分的目录；该目录要放在包外并长期保留。也可显式选择 `--portable-reference` 直接引用本包，移动或删除本包后会失效。预览后源或目标改变必须重新预览，不能复用旧指纹。

Linux/macOS 使用 `python3` 和 `--link-mode symlink`。MCP 另外选择 `--only mcp --mcp lantai`，显式提供 `--values` 文件里的包外持久 Python 路径；桥侧真实配置须安全单独交付，本公开包不包含它。某些依赖没有被纳入公开稳定副本时，工具会拒绝稳定安装，不能把配置写成一个不存在的路径。不要把凭据、登录态或真实 conf 加回公开包。

TOML/YAML 格式需要 `requirements.txt` 中的解析依赖，可在已有独立环境用 uv 准备；下载依赖是单独的联网行为，不属于默认盘点。来源不同或用户改过的组件不会按同名自动覆盖；修复与替换需单独明确指定并重新预览。

## 包内资源与重新打包

包内有六项辅助技能、兰台 stdio 桥程序和客户端适配器。Matt / Modern Web Guidance 仅保留 `repositories.json` 中的 fork、分支及当时核对提交，不自动 clone、pull 或安装远程正文。引用提交是历史基点，不宣称始终最新。

构建一个未存在的新 ZIP：

```powershell
python .\sync-suite.py --target server --values .\values.server.example.json --output .\dev-suite-local-new.zip --dry-run
python .\sync-suite.py --target server --values .\values.server.example.json --output .\dev-suite-local-new.zip
```

`server` 在这里表示生成 ZIP，不连接服务器。默认不含秘密。`bundle-index.json` 索引复制资源的 SHA256，README、打包程序、依赖、清单和示例等生成/附加文件不全在该索引内；索引数量不等于 ZIP 文件数。重打包后须重新核对索引和实际解压运行结果。

本版验收覆盖隔离环境中的本地 CLI、文件完整性和失败保护。真实客户端信任、加载、MCP 握手、业务调用、模型遵循技能的效果仍需分别验证。

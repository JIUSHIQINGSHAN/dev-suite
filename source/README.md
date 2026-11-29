# 开发便携包：客户端适配与项目初始化

本版把三件事分开：盘点和补齐所选组件、准备项目资料、接入客户端读取入口。已经装过 MCP 或 Skills 的客户端，可以只做项目资料准备；已有项目资料也应原位复用。

这是本地实施版。随包旧 HTML 仅保留作历史资源示意，命令和行为以本文件及 `project/README.md` 为准。旧版客户端实测记录不作为本版的宿主验收结果。

## 最简单的入口

Windows 双击 `开发包.cmd`，按数字选择。写入操作先显示预览，输入 `y` 才执行；取消不写入。菜单会要求选择客户端配置目录和稳定运行目录，不猜测当前会话使用哪套配置。

命令行总入口为 `devsuite.cmd` 或 `python .\devsuite.py`。需要 Python 3.11+；项目操作还需要已存在的 Git 工作目录。工具不执行 `git init`，不自动下载依赖、启动 MCP、联网或开始业务开发。

## 先盘点，不重复安装

在解包目录运行，把路径换成本次实际选择的目录：

```powershell
python .\devsuite.py inventory
python .\devsuite.py inventory --client claude --profile 'D:\AgentProfiles\claude' --project 'D:\Projects\demo'
python .\devsuite.py status --project 'D:\Projects\demo'
```

不指定客户端或配置时只展示选择入口，不默认 DSH。同名不代表同源；盘点会区分来源相符、冲突、未知和明确缺失。配置声明、是否启用、当前会话加载和业务验证分别报告，文件存在不等于可用。

适配器各有能力边界：

| 客户端 | 组件范围 | 项目读取入口 |
| --- | --- | --- |
| Claude Code | 明确配置目录中的 MCP、Skills 及可识别插件证据 | 项目本地 SessionStart 钩子 |
| Codex | MCP；用户 Skills 位于共享 `~/.agents/skills`，不是各配置私有目录 | 项目本地钩子，仍需宿主支持和批准 |
| Pi | Skills；MCP 写入需核对本机原生插件格式 | 项目扩展，仍需宿主信任 |
| Hermes | 明确配置目录中的 MCP、Skills | 显式启动器，只给本次子进程附上下文 |
| DSH | 独立只读盘点：多配置及预设候选、静态补丁、MCP 声明及多来源技能 | 区分宿主和显式预设的原生规则候选，不安装重复钩子；见 `docs/DSH-最小使用.md` |
| WorkBuddy / ZCode | 未核实范围标未知 | 不猜测配置，不写入 |

Codex 的共享技能不能伪装成某一配置实例私有安装，因此 `--profile` 模式会拒绝这类技能写入。原生插件和当前会话有效覆盖仍可能未完全覆盖，查看盘点返回的限制。

DSH 的 `--profile` 指具体的 `DSH_HOME/profiles/<name>` 配置目录，省略时只列候选。选定配置后会列出预设，显式使用 `--dsh-preset <预设ID>` 才观察该预设里的技能和规则；宿主层禁用不等于整个桌面不可用。共享技能默认来自 `~/.agents/skills`；文件系统技能只发现直接子级或平铺 Markdown，不递归搜索分类目录。可用 `--project` 核对项目范围、`--dsh-runtime` 明确已安装的运行时观察来源，均只读。同名技能内容不同也不能自动覆盖。动态插件注册、启动时覆盖和真实会话加载保留未知，不能据此自动补装。

## 只准备这个项目的资料

```powershell
$repo = 'D:\Projects\demo'
$preview = python .\devsuite.py prepare --project $repo | ConvertFrom-Json
$preview | ConvertTo-Json -Depth 30
# 核对上面的范围与内容；确认后执行：
python .\devsuite.py prepare --project $repo --apply --plan-id $preview.plan_id
```

已有 README、开发说明、任务文档优先复用。只有资料缺失且没有未审阅候选、未覆盖目录或上层规则时，才预览缺少的骨架；骨架仍标待补充，不代表上下文已核实。自定义位置、冲突和继承规则需要助手先查来源，提供有哈希的阅读映射与候选补丁，格式见 `project/README.md`。

所选项目目录与 Git 根分别保留。子目录只写本范围，另一个 Git worktree 有独立账本。非 Git 项目不会被擅自建仓。

## 另行接入客户端

接入不安装组件，不补项目资料。稳定模式复制公开运行文件到内容版本目录；Python 解释器及其依赖必须位于包外、保持可用，不能依赖将被清理的包内虚拟环境。

```powershell
$profile = 'D:\AgentProfiles\claude'
$preview = python .\devsuite.py enroll --project $repo --client claude --profile $profile --runtime-dir 'D:\AgentSuiteRuntime' | ConvertFrom-Json
$preview | ConvertTo-Json -Depth 30
python .\devsuite.py enroll --project $repo --client claude --profile $profile --runtime-dir 'D:\AgentSuiteRuntime' --apply --plan-id $preview.plan_id
```

也可显式选择 `--portable-reference` 替代 `--runtime-dir`，但便携目录和解释器都必须保留，移动或删除会失效。预览后源或目标改变必须重新预览，不能复用旧指纹。

启动钩子只读资料，缺什么就报告什么。宿主信任、发现和当前会话加载由客户端决定，登记成功不代表这些环节已通过。原生钩子的子项目隔离、同客户端多配置共用同一项目钩子等未证实的情形会拒绝写入，仍可手动读取或用 Hermes 显式项目入口。

## 按需补齐某个组件

例如只补一个 Claude Skill，不默认安装整包。客户端安装命令必须用 `--skill` / `--mcp` 点名组件；确实需要选定类别的全部资源时显式使用 `--all-components`，不能与单项选择混用。`--only` 进一步限定类别：

```powershell
$flags = @('--target', 'claude', '--profile', $profile, '--only', 'skills', '--skill', 'systematic-debugging', '--link-mode', 'junction', '--runtime-dir', 'D:\AgentSuiteRuntime')
$preview = python .\sync-suite.py @flags --dry-run | ConvertFrom-Json
$preview | ConvertTo-Json -Depth 30
python .\sync-suite.py @flags --plan-id $preview.plan_id
```

Linux/macOS 使用 `python3` 和 `--link-mode symlink`。MCP 另外选择 `--only mcp --mcp lantai`，显式提供 `--values` 文件里的包外持久 Python 路径；桥侧真实配置须安全单独交付，本公开包不包含它。某些依赖没有被纳入公开稳定副本时，工具会拒绝稳定安装，不能把配置写成一个不存在的路径。不要把凭据、登录态或真实 conf 加回公开包。

TOML/YAML 格式需要 `requirements.txt` 中的解析依赖，可在已有独立环境用 uv 准备；下载依赖是单独的联网行为，不属于默认盘点。来源不同或用户改过的组件不会按同名自动覆盖；修复与替换需单独明确指定并重新预览。

## 任务、证据与停用

```powershell
python .\devsuite.py tasks --project $repo
python .\devsuite.py evidence --project $repo
python .\devsuite.py verify --project $repo --client claude --profile $profile
python .\devsuite.py disable --project $repo --client claude --profile $profile
```

后两项默认仅预览，写入须加 `--apply --plan-id <本次预览指纹>`。`verify` 只校验本地运行文件和钩子哈希，记录所选条件；不启动 MCP，不进行协议握手或业务调用。配置、分支、资料等条件改变后历史证据标为过期，保留原记录。任务分别存档，更新带预期版本，历史任务不会自动恢复。

停用只断开所选“客户端配置实例 + 项目”的后续读取，保留其他客户端、项目资料和共享组件。已经进入会话的上下文不能撤回，需结束旧会话。

## 包内资源与重新打包

包内有六项辅助技能、兰台 stdio 桥程序、适配器和项目工具。Matt / Modern Web Guidance 仅保留 `repositories.json` 中的 fork、分支及当时核对提交，不自动 clone、pull 或安装远程正文。引用提交是历史基点，不宣称始终最新。

构建一个未存在的新 ZIP：

```powershell
python .\sync-suite.py --target server --values .\values.server.example.json --output .\dev-suite-local-new.zip --dry-run
python .\sync-suite.py --target server --values .\values.server.example.json --output .\dev-suite-local-new.zip
```

`server` 在这里表示生成 ZIP，不连接服务器。默认不含秘密。`bundle-index.json` 索引复制资源的 SHA256，README、打包程序、依赖、清单和示例等生成/附加文件不全在该索引内；索引数量不等于 ZIP 文件数。重打包后须重新核对索引和实际解压运行结果。

本版验收覆盖隔离环境中的本地 CLI、文件完整性和失败保护。真实客户端信任、加载、MCP 握手、业务调用、模型遵循技能的效果仍需分别验证。

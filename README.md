# 开发套件 · 仓库引用版

面向 AI 编程客户端的轻量便携开发套件。当前交付：**2026-11-21 仓库引用版**；迁移工具核心版本为 **1.2.0**。

## 下载

- [下载便携包 ZIP](dist/dev-suite-1.2-references-20261121.zip)
- [SHA256 校验文件](dist/SHA256SUMS.txt)

解压后，用浏览器双击包内的 **开始.html**。页面包含资源总览、可搜索的用途目录和项目记忆交互图解，离线可看。

## 内容与边界

| 资源 | 交付方式 |
|---|---|
| 六项辅助技能 | 正文和支持文件随包携带 |
| Matt 技能库 | 仅保留个人 fork 地址与核对提交，不重复打包 27 项正文 |
| MWG 网页指导 | 仅保留个人 fork 地址与核对提交，不重复打包两项入口及指南 |
| 迁移工具、兰台桥、项目初始化 | 程序与使用说明继续保留 |
| 凭据与登录态 | 不包含真实 Token、桥侧 conf 或 SSH 密钥 |

两个引用仓库：

- Matt：https://github.com/JIUSHIQINGSHAN/mattpocock-skills
- MWG：https://github.com/JIUSHIQINGSHAN/modern-web-guidance

本次包内记录的核对基点分别是 `abeeaf95660ba9e8b7c753eb38f441ca707a8823` 和 `64a6d708f5a43f2cd3fde5d4d7db3905ba1bdf65`，详见包内 repositories.json。

**这是仓库引用版，不是完整离线技能合集。** 访问 Matt、MWG 正文需要网络或已有本地副本；仓库 URL 不会自动注册为客户端技能。本包不会自动 clone、pull、运行 npx 或上传项目资料。

## 基本使用

需要 Python 3.11+；项目初始化还需要 Git。先读包内 README，按实际客户端预览配置，再确认应用。只安装六项辅助技能的预览示例：

```powershell
python sync-suite.py --target claude --only skills --dry-run
```

Windows 可在核对后选择 junction；其他平台沿用符号链接。兰台 MCP 的真实配置由持有人单独安全设置，再验证真实连接。项目初始化需逐仓库显式接入，已有规则保留，客户端信任不绕过。ZCode 钩子不包含在本套件中。

## 本次验收

- 26 个包内文件、20 项资源索引、六项随包技能。
- 54 项回归测试通过。
- 临时 profile 安装、重复执行不变、项目文档保留和解包后重新打包均通过。
- 包文件大小 124,388 字节，比前一完整包缩小 43.7%。

SHA256：

```text
a21176f8b7ffa95a26db36a1692c9e67b27e8fbe9462627b93b4114cf5c04ab9
```

源仓库的许可与来源按各自原声明保留；本下载仓库不为其他资源重新授权。

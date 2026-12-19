# 信息监控台 · Info Monitor

**在一个 Windows 窗口里看抖音开播、录直播、追 B 站更新和 X 推文。** 可以只启用一个来源，也可以点「全部启动」，在「全部日志」中查看每个来源的进度。B 站和 X 的新内容会发到你指定的飞书群。

Windows desktop app for Douyin live recording, Bilibili creator updates and X (Twitter) monitoring with Feishu bot notifications. Built with Python, Tkinter, Streamlink and Playwright.

| 来源 | 输入 | 监控结果 |
| --- | --- | --- |
| 抖音直播 | 直播间地址、房间号或主播主页 | 开播自动录制，按主播和日期保存 TS 文件，可选清晰度和分段时长 |
| B 站更新 | UP 主 MID、空间链接或图文链接 | 按账号选择视频、专栏和图文，支持批量添加、飞书卡片通知 |
| X 推文 | 用户名或数字用户 ID | 按时间推送新推文，可包含回复和转推，卡片附原文链接及可用的媒体链接 |

## 快速开始

1. 安装 [Python for Windows](https://www.python.org/downloads/windows/) 64 位版，建议 3.11–3.13，保留安装器的 Python Launcher 和 Tcl/Tk 组件。
2. [下载源码 ZIP](https://github.com/dabai1314166-dot/info-monitor/archive/refs/heads/main.zip) 并解压，双击 **`run.bat`**。首次启动会创建虚拟环境并联网安装依赖。
3. 在对应来源的「来源与设置」里填好信息并保存。只需配置你要用的来源，未配置的会自动跳过。

也可以用 PowerShell 启动：

```powershell
git clone https://github.com/dabai1314166-dot/info-monitor.git
cd info-monitor
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## 第一次怎么用

### 抖音直播自动录制

填写主播名和链接，勾选「启用监控」，设置录制目录、清晰度和分段分钟数，然后点「添加主播」。已有主播调整画质或分段时，选中后点「更新选中」。建议先用默认的 `best` 和直播间分享链接。

点「检查一次」只查询开播状态，**点「开始监控」才会自动录制**。用「打开目录」查看录像。若主页链接找不到直播流，换成开播时的直播间地址。分段切换及断线重连时可能有间隔，请预留磁盘空间。

### B 站和 X 的飞书推送

在飞书群中添加[自定义机器人](https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot)，将 Webhook 填入对应页面。启用了签名校验时，填入同一机器人的签名密钥。两个来源可以使用同一个群，也可以分开发送。

- **B 站**：填写 MID 或空间链接后点「添加/更新」。也可批量粘贴，每行一个账号。单条图文链接填在 Opus 栏，点「读取链接」。选择要监控的内容类型，点「保存配置」。默认使用 HTTP；若内容需要登录，可选 `browser` 模式，安装 Chrome，首次保留浏览器窗口并在专用资料夹中登录。按需要增加「浏览器等待秒」。
- **X**：准备具备用户查询和时间线读取权限的 [X API](https://docs.x.com/) Bearer Token。名单每行一个，格式如 `@example | 示例备注` 或 `id:123456`。点「保存配置」。API 可能收费，有访问配额和频率限制。也可通过环境变量 `X_BEARER_TOKEN`、`FEISHU_WEBHOOK_URL`、`FEISHU_SECRET` 提供 X 页凭据。

| 按钮 | 是否发飞书 | 是否更新已读 |
| --- | --- | --- |
| 预览不推送 | 否，只在日志查看候选内容 | 否 |
| 初始化已读 | 否，跳过本次读到的内容 | 是 |
| 检查一次 / 开始监控 | 首次为新账号建立已读记录，之后推送新内容 | 推送成功后记录；失败项未标记成功 |

**「全部检查一次」会触发真实推送**，试用请先选「预览不推送」。建议从 300 秒的检查间隔开始。轮询有时间差；B 站每次读取的条数有限，间隔过长可能漏掉更新。修改配置前先停止对应来源。关闭主窗口会停止后台任务。

## 数据与隐私

点「打开数据目录」，默认位置是 `%LOCALAPPDATA%\InfoMonitor`。源码版和自己打包的 EXE 共用此目录。可设置 `INFO_MONITOR_HOME` 指向其他独立目录。

| 子目录 | 保存的内容 |
| --- | --- |
| `douyin` | `config.yaml` 和默认录像目录 `recordings` |
| `bilibili` | `config.json`、已读记录 `state.json`、浏览器资料 |
| `x` | `config.json` 和已读记录 `state.json` |

配置文件是本地明文，输入框遮挡不等于加密。**请勿公开配置、浏览器资料、录像和原始日志**。提交问题前请遮盖链接中的参数、个人账号、Cookie、Webhook 和 API 密钥。备份或迁移前先停止监控，再复制完整数据目录；自定义的外部录像目录需另行备份。

## 开发、测试与打包

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -b
.\build.ps1
```

测试使用临时配置和模拟回执，不向真实群发消息。安装 FFmpeg 并将 `ffmpeg` 和 `ffprobe` 加入 PATH 后，还会在本机生成 HLS 测试流并验证录制文件。打包脚本使用 PyInstaller，产物是 **`dist\信息监控台.exe`**，不包含个人配置和录像。浏览器模式仍需本机安装对应浏览器。

`main.py` 是唯一应用入口。`dashboard.py` 管理窗口、任务和日志，`content_tools/` 共享数据路径、进程管理、原子写入和飞书回执检查。各来源在独立后台进程运行，一个来源异常时其余来源可继续工作。

本项目与各平台无隶属关系。请遵守平台条款和当地法律，仅录制或转发有权使用的内容。平台接口、登录要求或配额变化可能影响可用性。

# astrbot_plugin_github_release

订阅 GitHub 仓库的 Release 更新，定时轮询并在新版本发布时把更新日志推送到对应会话。

## 功能特性

- 通过指令订阅任意 GitHub 仓库的 Release（如 `/gh-release eventhorizonsky/AniLinkService`）
- 首次订阅时自动发送当前最新的 Release 并记录订阅状态
- 按可配置的周期定时轮询（默认 30 分钟），发现新 Release 后向订阅的会话推送更新日志
- 一个仓库可被多个会话同时订阅，各自独立推送
- 支持配置 GitHub Token 提高 API 限流、自定义 API 镜像地址
- 支持查看/取消订阅

## 安装

将本插件目录放入 AstrBot 的 `data/plugins/` 目录下，然后在 AstrBot WebUI 的插件管理中启用即可。

## 指令用法

| 指令 | 说明 |
| --- | --- |
| `/gh-release <owner>/<repo>` | 订阅仓库 Release，例如 `/gh-release eventhorizonsky/AniLinkService` |
| `/gh-release subscribe <owner>/<repo>` | 同上（显式 subscribe 写法） |
| `/gh-release list` | 查看本会话已订阅的仓库 |
| `/gh-release cancel <owner>/<repo>` | 取消订阅指定仓库 |
| `/gh-release help` | 显示帮助 |

## 配置项

在 AstrBot WebUI 的插件配置页面可编辑：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `enable_poll` | `true` | 是否启用定时轮询推送 |
| `poll_send_mode` | `markdown` | 定时推送的消息发送格式：`markdown`（以 Markdown 标记发送，渲染与否由 AstrBot 核心/平台决定）；`plain`（转换为纯文本发送）；`image`（渲染为图片发送，需 AstrBot 文转图服务，失败自动回退纯文本） |
| `t2i_template` | `card` | 文转图渲染模板（`image` 模式）：`card`（插件内置的卡片式模板，仅本插件使用，默认）；留空跟随 AstrBot 全局模板；`base` / `astrbot_powershell` / `astrbot_vitepress` 为 AstrBot 内置模板；也可在 `data/t2i_templates/` 放置自定义模板后填写模板名 |
| `poll_interval` | `1800` | 轮询间隔（秒），最小 60 秒 |
| `github_token` | 空 | GitHub Personal Access Token（可选）。未填写时按 IP 限流 60 次/小时，填写后提升至 5000 次/小时，建议填写（仅需 repo 读取权限） |
| `include_prerelease` | `false` | 是否接收预发布（Pre-release）版本的更新。GitHub 的 `/releases/latest` 默认不含预发布，开启后预发布版本也会触发推送 |
| `api_base` | `https://api.github.com` | GitHub API 镜像地址，可改为代理/镜像（与 `http_proxy` 二选一，均填写时优先使用代理） |
| `http_proxy` | 空 | HTTP 代理地址，例如 `http://127.0.0.1:7890`（与 `api_base` 二选一，均填写时优先使用本项；留空则使用系统环境变量代理或直连） |
| `request_timeout` | `15` | 请求超时时间（秒） |
| `max_body_length` | `1500` | Release 更新日志最大发送长度（字符），超长部分截断 |

## 实现说明

- 使用 GitHub Releases API：`GET /repos/{owner}/{repo}/releases/latest`（开启 `include_prerelease` 后改用 `GET /releases?per_page=5` 并挑选最新非草稿 Release，以包含预发布版本）
- 订阅数据通过 AstrBot 插件 KV 存储持久化，卸载/更新插件不会丢失
- 网络请求使用 `aiohttp`（异步），不会阻塞 AstrBot 事件循环
- 访问 GitHub 受限时，可在插件配置中选择使用镜像地址（`api_base`）或 HTTP 代理（`http_proxy`），二选一即可；未配置代理时仍支持通过环境变量（`HTTP_PROXY` / `HTTPS_PROXY`）走代理
- 更新日志以原始 Markdown 发送，是否渲染取决于平台支持：QQ 官方平台（`qq_official`）的被动回复会自动渲染 Markdown；主动推送的 Markdown 渲染依赖 AstrBot 核心对 `send_by_session` 的修复（见 [AstrBot issue](https://github.com/AstrBotDevs/AstrBot/issues)）。可通过配置项 `poll_send_mode` 选择定时推送使用 `markdown`、`plain`（纯文本）或 `image`（文转图渲染）发送

## 相关链接

- [AstrBot 仓库](https://github.com/AstrBotDevs/AstrBot)
- [AstrBot 插件开发文档](https://docs.astrbot.app/dev/star/plugin-new.html)

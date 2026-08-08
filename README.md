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
| `body_format` | `plain` | Release 更新日志发送格式：`plain`（Markdown 转纯文本，兼容所有平台，推荐）；`markdown`（保留原文，QQ 官方平台以 markdown 消息主动发送并渲染，其余平台自动回退纯文本） |
| `poll_interval` | `1800` | 轮询间隔（秒），最小 60 秒 |
| `github_token` | 空 | GitHub Personal Access Token（可选）。未填写时按 IP 限流 60 次/小时，填写后提升至 5000 次/小时，建议填写（仅需 repo 读取权限） |
| `api_base` | `https://api.github.com` | GitHub API 镜像地址，可改为代理/镜像（与 `http_proxy` 二选一，均填写时优先使用代理） |
| `http_proxy` | 空 | HTTP 代理地址，例如 `http://127.0.0.1:7890`（与 `api_base` 二选一，均填写时优先使用本项；留空则使用系统环境变量代理或直连） |
| `request_timeout` | `15` | 请求超时时间（秒） |
| `max_body_length` | `1500` | Release 更新日志最大发送长度（字符），超长部分截断 |

## 实现说明

- 使用 GitHub Releases API：`GET /repos/{owner}/{repo}/releases/latest`
- 订阅数据通过 AstrBot 插件 KV 存储持久化，卸载/更新插件不会丢失
- 网络请求使用 `aiohttp`（异步），不会阻塞 AstrBot 事件循环
- 访问 GitHub 受限时，可在插件配置中选择使用镜像地址（`api_base`）或 HTTP 代理（`http_proxy`），二选一即可；未配置代理时仍支持通过环境变量（`HTTP_PROXY` / `HTTPS_PROXY`）走代理
- `body_format=markdown` 时，QQ 官方平台（qqofficial）的主动推送会调用 botpy API 直接发送 markdown 消息渲染（AstrBot 的 `send_by_session` 对 qqofficial 仅支持纯文本）；其他平台自动回退为纯文本
- `body_format=plain`（默认）时，GitHub Release 的 Markdown 更新日志会被转换为纯文本发送，兼容所有平台

## 相关链接

- [AstrBot 仓库](https://github.com/AstrBotDevs/AstrBot)
- [AstrBot 插件开发文档](https://docs.astrbot.app/dev/star/plugin-new.html)

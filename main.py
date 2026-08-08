"""GitHub Release 订阅插件。

通过指令订阅指定 GitHub 仓库的 Release，插件按可配置的周期轮询，
发现新 Release 时向订阅的会话推送更新日志；首次订阅时发送当前最新 Release 并记录。
"""

from __future__ import annotations

import asyncio
import random
import re
from typing import Any

import aiohttp

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Plain
from astrbot.api.platform import MessageType
from astrbot.api.star import Context, Star, register

SUBS_KEY = "github_release_subscriptions"
REPO_RE = re.compile(r"^[\w.\-]+/[\w.\-]+$")
DEFAULT_API_BASE = "https://api.github.com"
USER_AGENT = "astrbot-plugin-github-release"
MARKDOWN_PLATFORMS = ("qqofficial",)


class GitHubReleaseError(Exception):
    """GitHub API 请求相关的错误。"""


class NoReleaseError(GitHubReleaseError):
    """仓库不存在或没有任何 Release。"""


@register(
    "astrbot_plugin_github_release",
    "YourName",
    "订阅 GitHub 仓库 Release 更新，定时轮询并在新版本发布时推送更新日志到对应会话。",
    "1.0.0",
)
class GitHubReleasePlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self._session: aiohttp.ClientSession | None = None
        self._poll_task: asyncio.Task | None = None
        self._subs: dict[str, dict[str, Any]] = {}

    async def initialize(self):
        """插件激活时加载订阅数据并启动轮询任务。"""
        self._session = aiohttp.ClientSession(trust_env=True)
        loaded = await self.get_kv_data(SUBS_KEY, {})
        self._subs = loaded or {}
        logger.info(f"GitHub Release 插件已加载，共 {len(self._subs)} 个订阅仓库")
        if self.config.get("enable_poll", True):
            self._poll_task = asyncio.create_task(self._poll_loop())
            logger.info(
                f"GitHub Release 轮询任务已启动，间隔 {self._poll_interval()} 秒",
            )

    async def terminate(self):
        """插件卸载/停用时取消轮询任务并保存数据。"""
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None
        if self._session:
            await self._session.close()
            self._session = None
        await self._save_subs()

    # ------------------------------------------------------------------
    # 配置辅助
    # ------------------------------------------------------------------

    def _poll_interval(self) -> int:
        try:
            return max(60, int(self.config.get("poll_interval", 1800)))
        except (TypeError, ValueError):
            return 1800

    def _api_base(self) -> str:
        base = str(self.config.get("api_base", DEFAULT_API_BASE) or "").strip()
        return base.rstrip("/") or DEFAULT_API_BASE

    def _http_proxy(self) -> str | None:
        proxy = str(self.config.get("http_proxy", "") or "").strip()
        return proxy or None

    def _github_token(self) -> str:
        return str(self.config.get("github_token", "") or "").strip()

    def _request_timeout(self) -> aiohttp.ClientTimeout:
        try:
            total = max(5, int(self.config.get("request_timeout", 15)))
        except (TypeError, ValueError):
            total = 15
        return aiohttp.ClientTimeout(total=total)

    def _max_body_length(self) -> int:
        try:
            return max(200, int(self.config.get("max_body_length", 1500)))
        except (TypeError, ValueError):
            return 1500

    def _body_format(self) -> str:
        fmt = str(self.config.get("body_format", "auto") or "auto").strip().lower()
        return fmt if fmt in ("auto", "plain", "markdown") else "auto"

    def _body_allow_markdown(self, platform_name: str = "") -> bool:
        """根据配置与目标平台判断更新日志是否以 Markdown 原文发送。

        - plain: 始终转纯文本。
        - markdown: 始终保留 Markdown 原文。
        - auto: 仅对原生支持 Markdown 的平台（如 QQ 官方）保留 Markdown，其余转纯文本。
        """
        fmt = self._body_format()
        if fmt == "plain":
            return False
        if fmt == "markdown":
            return True
        return platform_name in MARKDOWN_PLATFORMS

    @staticmethod
    def _platform_name_from_umo(umo: str) -> str:
        try:
            from astrbot.core.platform.astr_message_event import MessageSesion

            return MessageSesion.from_str(umo).platform_id
        except Exception:
            return ""

    # ------------------------------------------------------------------
    # GitHub API
    # ------------------------------------------------------------------

    def _release_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        token = self._github_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _fetch_latest_release(self, repo: str) -> dict[str, Any]:
        """获取指定仓库最新的 Release 数据。

        Raises:
            NoReleaseError: 仓库不存在或没有任何 Release。
            GitHubReleaseError: 其他 API 错误，如限流。
        """
        if self._session is None:
            raise GitHubReleaseError("HTTP 客户端尚未初始化")
        url = f"{self._api_base()}/repos/{repo}/releases/latest"
        async with self._session.get(
            url,
            headers=self._release_headers(),
            timeout=self._request_timeout(),
            proxy=self._http_proxy(),
        ) as resp:
            if resp.status == 404:
                raise NoReleaseError(f"仓库 {repo} 不存在或没有任何 Release。")
            if resp.status == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
                raise GitHubReleaseError(
                    "GitHub API 请求超出限流，请稍后再试，或在插件配置中填写 github_token。",
                )
            if resp.status >= 400:
                raise GitHubReleaseError(f"GitHub API 请求失败: HTTP {resp.status}")
            return await resp.json()

    # ------------------------------------------------------------------
    # 消息构建与发送
    # ------------------------------------------------------------------

    @staticmethod
    def _md_to_plain(text: str) -> str:
        """将 Markdown 转换为易读的纯文本，保证在不支持 Markdown 的平台上显示干净。"""
        lines = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if re.fullmatch(r"[-*_]{3,}", line):
                continue
            if re.fullmatch(r"\|[\s:\-|]+\|", line):
                continue
            line = re.sub(r"^#{1,6}\s*", "", line)
            line = re.sub(r"^>\s?", "", line)
            line = re.sub(r"^[-*+]\s+", "", line)
            line = re.sub(r"^\d+\.\s+", "", line)
            line = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", line)
            line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
            line = re.sub(r"`([^`]*)`", r"\1", line)
            line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
            line = re.sub(r"__([^_]+)__", r"\1", line)
            line = re.sub(r"\*([^*\n]+)\*", r"\1", line)
            line = re.sub(r"_([^_\n]+)_", r"\1", line)
            line = re.sub(r"~~([^~]+)~~", r"\1", line)
            lines.append(line)
        return "\n".join(lines)

    def _format_release(
        self,
        repo: str,
        release: dict[str, Any],
        prefix: str = "GitHub Release 更新",
        allow_markdown: bool | None = None,
    ) -> str:
        if allow_markdown is None:
            allow_markdown = self._body_allow_markdown()
        tag = release.get("tag_name") or "unknown"
        name = release.get("name") or tag
        published = release.get("published_at") or ""
        url = release.get(
            "html_url",
            f"https://github.com/{repo}/releases/tag/{tag}",
        )
        body = (release.get("body") or "").strip()
        if not allow_markdown and body:
            body = self._md_to_plain(body)
        max_len = self._max_body_length()
        if len(body) > max_len:
            body = body[:max_len] + "\n...(内容过长已截断)"

        lines = [
            f"{prefix} | {repo}",
            f"版本: {name}" + (f" ({tag})" if tag != name else ""),
        ]
        if published:
            lines.append(f"发布时间: {published.replace('T', ' ').replace('Z', '')}")
        if body:
            lines.append("")
            lines.append(body)
        lines.append("")
        lines.append(f"链接: {url}")
        return "\n".join(lines)

    async def _send_text(self, umo: str, text: str) -> None:
        """发送文本到指定会话。目标平台支持 Markdown 时优先以 markdown 消息发送。"""
        platform_name = self._platform_name_from_umo(umo)
        if self._body_allow_markdown(platform_name):
            if await self._try_send_markdown(umo, text):
                return
            # 回退为纯文本，避免在只支持纯文本的平台露出原始 markdown 语法
            text = self._md_to_plain(text)
        await self._send_plain(umo, text)

    async def _send_plain(self, umo: str, text: str) -> None:
        try:
            chain = MessageChain([Plain(text)])
            chain.use_markdown(False)
            await self.context.send_message(umo, chain)
        except Exception as e:
            logger.error(f"向会话 {umo} 发送消息失败: {e}")

    async def _try_send_markdown(self, umo: str, text: str) -> bool:
        """针对原生支持 markdown 的平台（如 QQ 官方）走 botpy 主动发送 markdown 消息。

        AstrBot 的 context.send_message 走 send_by_session，其 qqofficial 实现只发送纯文本并
        忽略 use_markdown_ 标记，因此这里直接调用 botpy API 发送 markdown，失败则回退纯文本。
        """
        try:
            from astrbot.core.platform.astr_message_event import MessageSesion

            session = MessageSesion.from_str(umo)
        except Exception:
            return False
        if session.platform_id not in MARKDOWN_PLATFORMS:
            return False
        platform = self.context.get_platform_inst(session.platform_id)
        if platform is None:
            return False
        try:
            if getattr(platform.meta(), "name", "") != "qqofficial":
                return False
        except Exception:
            return False
        client = getattr(platform, "client", None)
        api = getattr(client, "api", None)
        if api is None:
            return False
        try:
            from botpy.types.message import MarkdownPayload

            markdown = MarkdownPayload(content=text)
            if session.message_type == MessageType.GROUP_MESSAGE:
                await api.post_group_message(
                    group_openid=session.session_id,
                    msg_type=2,
                    markdown=markdown,
                    msg_seq=random.randint(1, 10000),
                )
            elif session.message_type == MessageType.FRIEND_MESSAGE:
                await api.post_c2c_message(
                    openid=session.session_id,
                    msg_type=2,
                    markdown=markdown,
                    msg_seq=random.randint(1, 10000),
                )
            else:
                return False
            return True
        except Exception as e:
            logger.warning(f"qqofficial markdown 主动发送失败，回退纯文本: {e}")
            return False

    async def _save_subs(self) -> None:
        try:
            await self.put_kv_data(SUBS_KEY, self._subs)
        except Exception as e:
            logger.error(f"保存订阅数据失败: {e}")

    # ------------------------------------------------------------------
    # 轮询
    # ------------------------------------------------------------------

    async def _poll_loop(self) -> None:
        while True:
            try:
                await self._poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"GitHub Release 轮询出错: {e}")
            try:
                await asyncio.sleep(self._poll_interval())
            except asyncio.CancelledError:
                raise

    async def _poll_once(self) -> None:
        changed = False
        for repo in list(self._subs.keys()):
            try:
                release = await self._fetch_latest_release(repo)
            except NoReleaseError:
                logger.info(f"仓库 {repo} 目前没有 Release，跳过")
                continue
            except GitHubReleaseError as e:
                logger.warning(f"检查 {repo} 失败: {e}")
                continue

            entry = self._subs.get(repo)
            if entry is None:
                continue
            last_id = entry.get("last_release_id")
            if last_id is None:
                # 历史数据缺少记录，直接初始化，避免升级后误推送
                entry["last_release_id"] = release.get("id")
                entry["last_release_tag"] = release.get("tag_name")
                changed = True
            elif release.get("id") != last_id:
                entry["last_release_id"] = release.get("id")
                entry["last_release_tag"] = release.get("tag_name")
                changed = True
                for umo in list(entry.get("subscribers", [])):
                    allow_md = self._body_allow_markdown(
                        self._platform_name_from_umo(umo),
                    )
                    text = self._format_release(
                        repo,
                        release,
                        allow_markdown=allow_md,
                    )
                    await self._send_text(umo, text)
                    await asyncio.sleep(0.5)
            else:
                logger.info(f"仓库 {repo} 无新 Release，跳过")
            await asyncio.sleep(1)
        if changed:
            await self._save_subs()

    # ------------------------------------------------------------------
    # 指令
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_args(event: AstrMessageEvent) -> str:
        """从消息文本中提取指令名之后的参数。"""
        parts = event.get_message_str().strip().split()
        for i, part in enumerate(parts):
            if part.lstrip("/") == "gh-release":
                return " ".join(parts[i + 1 :]).strip()
        return ""

    @staticmethod
    def _help_text() -> str:
        return "\n".join(
            [
                "GitHub Release 订阅插件",
                "用法:",
                "  /gh-release <owner>/<repo>  订阅仓库 Release，例如 /gh-release eventhorizonsky/AniLinkService",
                "  /gh-release subscribe <owner>/<repo>  同上",
                "  /gh-release list  查看本会话已订阅的仓库",
                "  /gh-release cancel <owner>/<repo>  取消订阅",
                "  /gh-release help  显示本帮助",
            ],
        )

    def _list_text(self, event: AstrMessageEvent) -> str:
        umo = event.unified_msg_origin
        mine = [
            repo
            for repo, entry in self._subs.items()
            if umo in entry.get("subscribers", [])
        ]
        if not mine:
            return "本会话尚未订阅任何仓库。使用 /gh-release <owner>/<repo> 订阅。"
        lines = ["本会话订阅的仓库:"]
        for repo in mine:
            entry = self._subs[repo]
            lines.append(
                f"- {repo} (最新: {entry.get('last_release_tag') or 'unknown'})"
            )
        return "\n".join(lines)

    @filter.command("gh-release")
    async def gh_release(self, event: AstrMessageEvent):
        """订阅 GitHub 仓库的 Release 更新，新版本发布时自动推送更新日志。"""
        words = [w for w in self._parse_args(event).split() if w]
        if not words:
            yield event.plain_result(self._help_text())
            return

        first = words[0].lower()
        if first in ("help", "帮助", "-h"):
            yield event.plain_result(self._help_text())
            return
        if first == "list":
            yield event.plain_result(self._list_text(event))
            return
        if first in ("cancel", "unsubscribe", "取消", "退订"):
            if len(words) < 2:
                yield event.plain_result("用法: /gh-release cancel <owner>/<repo>")
                return
            repo = words[1].lower()
            removed = await self._unsubscribe(event, repo)
            if removed:
                yield event.plain_result(f"已取消订阅 {repo}")
            else:
                yield event.plain_result(f"未找到订阅: {repo}，或本会话未订阅该仓库。")
            return

        repo_str = words[1] if first in ("subscribe", "订阅") else first
        repo = repo_str.strip().lower()
        if not REPO_RE.match(repo):
            yield event.plain_result(
                f"仓库格式无效: {repo_str}。正确格式为 owner/repo，例如 eventhorizonsky/AniLinkService",
            )
            return

        try:
            release = await self._fetch_latest_release(repo)
        except NoReleaseError as e:
            yield event.plain_result(str(e))
            return
        except GitHubReleaseError as e:
            yield event.plain_result(f"订阅失败: {e}")
            return

        umo = event.unified_msg_origin
        entry = self._subs.setdefault(
            repo,
            {
                "last_release_id": None,
                "last_release_tag": None,
                "subscribers": [],
            },
        )
        is_new_chat = umo not in entry["subscribers"]
        if is_new_chat:
            entry["subscribers"].append(umo)
        if entry.get("last_release_id") is None:
            entry["last_release_id"] = release.get("id")
            entry["last_release_tag"] = release.get("tag_name")
        await self._save_subs()

        if is_new_chat:
            yield event.plain_result(
                f"已订阅 GitHub 仓库 {repo}，有新 Release 将自动推送到本会话。首次订阅，当前最新 Release:",
            )
            yield event.plain_result(
                self._format_release(
                    repo,
                    release,
                    prefix="最新 Release",
                    allow_markdown=self._body_allow_markdown(
                        event.get_platform_name(),
                    ),
                ),
            )
        else:
            yield event.plain_result(f"本会话已订阅过仓库 {repo}，无需重复订阅。")

    async def _unsubscribe(self, event: AstrMessageEvent, repo: str) -> bool:
        entry = self._subs.get(repo)
        if not entry:
            return False
        umo = event.unified_msg_origin
        subscribers = entry.get("subscribers", [])
        if umo in subscribers:
            subscribers.remove(umo)
        if not subscribers:
            del self._subs[repo]
        await self._save_subs()
        return True

import logging
from typing import TYPE_CHECKING, List, Optional, Sequence

import discord

from StellariaPact.share.StellariaPactBot import StellariaPactBot
from StellariaPact.share.StringUtils import StringUtils

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


class DiscordUtils:
    """
    提供 Discord API 相关的静态工具方法。
    """

    @staticmethod
    async def fetch_channel(
        bot: StellariaPactBot, channel_id: int
    ) -> discord.TextChannel | discord.ForumChannel | discord.Thread:
        """
        获取一个频道对象，优先使用缓存，支持文本、论坛频道和帖子(Thread)
        """
        channel = bot.get_channel(channel_id)
        if not channel:
            try:
                channel = await bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden) as e:
                raise RuntimeError(f"无法获取ID为 {channel_id} 的频道。") from e

        if not isinstance(channel, (discord.TextChannel, discord.ForumChannel, discord.Thread)):
            raise RuntimeError(f"ID 为 {channel_id} 的频道不是一个可发送消息的频道或论坛。")
        return channel

    @staticmethod
    async def fetch_thread(bot: StellariaPactBot, thread_id: int) -> Optional[discord.Thread]:
        """
        获取一个帖子对象，优先使用缓存

        Args:
            bot: Bot 实例
            thread_id: 要获取的帖子的 ID

        Returns:
            获取到的帖子对象，如果未找到则返回 None
        """
        thread = bot.get_channel(thread_id)
        if isinstance(thread, discord.Thread):
            return thread
        try:
            thread = await bot.fetch_channel(thread_id)
            if isinstance(thread, discord.Thread):
                return thread
            return None
        except (discord.NotFound, discord.Forbidden):
            logger.warning(f"无法获取ID为 {thread_id} 的帖子。")
            return None

    @staticmethod
    def calculate_new_tags(
        current_tags: Sequence[discord.ForumTag],
        forum_tags: Sequence[discord.ForumTag],
        config: dict,
        target_tag_name: str,
    ) -> Optional[List[discord.ForumTag]]:
        """
        计算帖子的新标签列表

        Args:
            current_tags: 帖子当前的标签列表。
            forum_tags: 论坛频道所有可用的标签列表。
            config: 包含标签ID和状态标签键列表的配置字典。
            target_tag_name: 要添加的目标标签在 config 中的键名。

        Returns:
            计算出的新标签列表，如果无需更改则返回 None
        """
        # 获取目标标签对象
        target_tag_id_str = config.get("tags", {}).get(target_tag_name)
        if not target_tag_id_str:
            logger.warning(f"未在 config.json 中配置 '{target_tag_name}' 标签ID。")
            return None

        target_tag_id = int(target_tag_id_str)
        target_tag = next((t for t in forum_tags if t.id == target_tag_id), None)

        if not target_tag:
            logger.error(
                f"配置错误：在论坛的可用标签中，找不到 config.json 中为 "
                f"'{target_tag_name}' 配置的 ID ({target_tag_id})。"
                f"请检查您的 config.json 文件和服务器标签设置。"
            )
            return None

        # 从配置中获取要移除的状态标签键列表
        status_tag_keys = config.get("status_tag_keys", [])
        if not status_tag_keys:
            logger.warning("未在 config.json 中配置 'status_tag_keys'。")
            # 即使没有配置 status_tag_keys，也继续执行，只是不移除任何标签

        status_tag_ids = {
            int(config.get("tags", {}).get(key))
            for key in status_tag_keys
            if config.get("tags", {}).get(key)
        }

        # 移除所有状态标签，然后添加目标标签
        new_tags = [t for t in current_tags if t.id not in status_tag_ids]
        if target_tag not in new_tags:
            new_tags.append(target_tag)

        # 如果标签列表没有变化，则返回 None
        if set(t.id for t in new_tags) == set(t.id for t in current_tags):
            return None

        return new_tags

    @staticmethod
    async def send_private_panel(
        bot: "StellariaPactBot",
        interaction: discord.Interaction,
        embed: discord.Embed,
        view: discord.ui.View,
    ):
        """
        尝试通过私信发送一个面板，如果失败则回退到临时的私密消息。
        """
        try:
            # 尝试发送私信
            message = await bot.api_scheduler.submit(
                interaction.user.send(embed=embed, view=view), priority=1
            )
            # 如果视图有关联的 message 属性，则进行设置
            if hasattr(view, "message"):
                view.message = message  # type: ignore

        except discord.Forbidden:
            # 私信被屏蔽，回退到发送私密消息
            message = await bot.api_scheduler.submit(
                interaction.followup.send(embed=embed, view=view, ephemeral=True, wait=True),
                priority=1,
            )
            if hasattr(view, "message"):
                view.message = message  # type: ignore
        except Exception as e:
            # 处理其他可能的异常
            logger.error(f"发送私密面板时发生未知错误: {e}", exc_info=True)
            if interaction.response.is_done():
                await bot.api_scheduler.submit(
                    interaction.followup.send("发送管理面板时出错，请重试。", ephemeral=True),
                    priority=1,
                )
            else:
                await bot.api_scheduler.submit(
                    interaction.response.send_message(
                        "发送管理面板时出错，请重试。", ephemeral=True
                    ),
                    priority=1,
                )

    @staticmethod
    def determine_target_thread_id(interaction: discord.Interaction, proposal_link: str) -> int:
        """从交互上下文或链接中解析出目标帖子ID。

        Args:
            interaction (discord.Interaction): 当前的交互对象。
            proposal_link (str): 用户提供的提案链接。

        Raises:
            ValueError: 如果链接格式不正确或在没有链接的情况下不在帖子内使用。

        Returns:
            int: 解析出的帖子ID。
        """
        if proposal_link:
            thread_id = StringUtils.extract_thread_id_from_url(proposal_link)
            if not thread_id:
                raise ValueError("提供的链接格式不正确，无法识别帖子ID。")
            return thread_id
        elif isinstance(interaction.channel, discord.Thread):
            return interaction.channel.id
        else:
            raise ValueError("此命令必须在提案帖子内使用，或通过“提案链接”参数指定目标帖子。")

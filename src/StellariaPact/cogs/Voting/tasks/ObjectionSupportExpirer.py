import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone

from discord.ext import commands, tasks

from StellariaPact.share import StellariaPactBot, UnitOfWork
from StellariaPact.share.enums import ConfirmationStatus

logger = logging.getLogger(__name__)


class ObjectionSupportExpirer(commands.Cog):
    """每小时作废超过 3 天仍未凑齐附议的异议会话。"""

    def __init__(self, bot: StellariaPactBot):
        self.bot = bot
        self.expire_stale_objection_support.start()

    def cog_unload(self):
        self.expire_stale_objection_support.cancel()

    @tasks.loop(hours=1)
    async def expire_stale_objection_support(self):
        """单次扫描失败只记录，不中断后续循环。"""
        cutoff = datetime.now(timezone.utc) - timedelta(days=3)
        try:
            async with UnitOfWork(self.bot.db_handler) as uow:
                expired = await uow.confirmation_session.get_expired_pending_objection_support(
                    cutoff
                )
                for session in expired:
                    session.status = ConfirmationStatus.CANCELED
                    uow.session.add(session)
                await uow.commit()
        except Exception:
            logger.exception("作废过期异议附议会话失败")
            return
        if expired:
            logger.info("已作废 %d 条超过 3 天的异议附议会话", len(expired))

    @expire_stale_objection_support.before_loop
    async def before_expire_stale_objection_support(self):
        await self.bot.wait_until_ready()
        # 错开其它定时任务的启动时间
        await asyncio.sleep(random.randint(0, 60))

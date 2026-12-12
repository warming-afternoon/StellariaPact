from datetime import datetime, timezone

from StellariaPact.cogs.Voting.views.VoteEmbedBuilder import VoteEmbedBuilder
from StellariaPact.dto.vote_session import OptionResult, VoteDetailDto


def build_details(count: int) -> VoteDetailDto:
    """构造带大量异议选项的投票详情，验证面板字段截断。"""
    options = [
        OptionResult(
            option_id=index,
            creator_id=1,
            choice_index=index,
            choice_text=f"异议 {index}",
            approve_votes=0,
            reject_votes=0,
            total_votes=0,
            is_active=True,
            created_at=datetime.now(timezone.utc),
        )
        for index in range(1, count + 1)
    ]
    return VoteDetailDto.model_construct(
        guild_id=1,
        context_thread_id=2,
        objection_id=None,
        voting_channel_message_id=None,
        is_anonymous=False,
        realtime_flag=True,
        notify_flag=False,
        end_time=None,
        context_message_id=2,
        status=1,
        total_choices=count,
        max_choices_per_user=1,
        ui_style=1,
        description=None,
        options=[],
        normal_options=[],
        objection_options=options,
        voters=[],
    )


def test_vote_panel_caps_objection_fields():
    """异议超过 20 条时面板应截断并提示，避免超过 Embed 25 字段上限。"""
    embeds = VoteEmbedBuilder.create_vote_panel_embed_v2("测试提案", build_details(30))
    objection_embed = next(embed for embed in embeds if embed.title == "异议投票")
    assert len(objection_embed.fields) <= 25
    assert objection_embed.fields[-1].name == "另有 10 条异议未显示"


def test_paginated_manage_embed_caps_fields():
    """私密分页面板也不能超过 Embed 字段上限。"""
    options = build_details(30).objection_options
    embed = VoteEmbedBuilder.build_paginated_manage_embed(
        "https://discord.com/channels/1/2", 1, options, True
    )
    assert len(embed.fields) <= 25
    assert any("另有" in field.name for field in embed.fields)


def test_paginated_manage_embed_inactive_options_respect_limit():
    """realtime=False 但含已结束选项时，每条仍占 4 字段，不能溢出。"""
    options = build_details(10).objection_options
    for index, option in enumerate(options):
        option.is_active = index >= 3
    embed = VoteEmbedBuilder.build_paginated_manage_embed(
        "https://discord.com/channels/1/2", 1, options, False
    )
    assert len(embed.fields) <= 25


def test_paginated_manage_embed_slices_by_page():
    """传入 items_per_page 时只渲染当前页，并在页脚显示页码。"""
    options = build_details(10).objection_options
    embed = VoteEmbedBuilder.build_paginated_manage_embed(
        "https://discord.com/channels/1/2",
        1,
        options,
        False,
        page=1,
        items_per_page=4,
    )
    names = [field.name for field in embed.fields]
    assert any("异议 5" in name for name in names)
    assert not any("异议 1" in name for name in names)
    assert embed.footer.text == "第 2/3 页 · 共 10 条"

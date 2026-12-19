from datetime import datetime, timezone
from types import SimpleNamespace

from StellariaPact.cogs.Voting.views.VoteEmbedBuilder import VoteEmbedBuilder
from StellariaPact.dto.vote_session import OptionResult, VoteDetailDto, VoterInfo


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


def test_empty_vote_panels_hide_totals_before_and_after_closing():
    """没有选项时，讨论帖和投票区面板在结算前后都不展示总票数。"""
    details = build_details(0)
    details.max_choices_per_user = 999999
    proposal = SimpleNamespace(title="测试", content="正文")
    link = "https://discord.com/channels/1/2/3"
    for status in (1, 0):
        details.status = status
        for embeds in (
            VoteEmbedBuilder.create_vote_panel_embed_v2("测试", details),
            VoteEmbedBuilder.build_voting_channel_embed(proposal, details, link),
        ):
            normal = next(embed for embed in embeds if embed.title == "普通投票")
            assert normal.description == "暂无选项"
            assert not normal.fields


def test_only_objections_do_not_appear_as_normal_votes():
    """仅有异议时，扁平列表和会话合计都不能充当普通票。"""
    details = build_details(1)
    details.options = details.objection_options.copy()
    option = details.objection_options[0]
    option.approve_votes = option.total_votes = 1
    details.total_approve_votes = details.total_votes = 1
    details.voters = [VoterInfo(user_id=42, choice=1, option_type=1, choice_index=1)]
    link = "https://discord.com/channels/1/2/3"
    results = VoteEmbedBuilder.build_vote_result_embeds("测试", details, link)
    assert len(results) == 1
    assert "异议投票已结束" in results[0].title
    assert link in results[0].description
    assert results[0].fields[1].value == "1"
    names = VoteEmbedBuilder.build_voter_list_embeds_from_details(details)
    assert len(names) == 1 and "异议 1" in names[0].title

    proposal = SimpleNamespace(title="测试", content="正文")
    for embeds in (
        VoteEmbedBuilder.create_vote_panel_embed_v2("测试", details),
        VoteEmbedBuilder.build_voting_channel_embed(proposal, details, link),
    ):
        normal = next(embed for embed in embeds if embed.title == "普通投票")
        assert not any(field.name.startswith("总") for field in normal.fields)
        assert "赞成异议: 1" in embeds[-1].fields[0].value


def test_results_separate_same_index_and_keep_legacy_options():
    """同序号的两类选项独立展示，未分类的旧普通票仍能结算。"""
    details = build_details(1)
    normal = details.objection_options[0].model_copy(update={"choice_text": "普通方案"})
    details.normal_options = [normal]
    details.options = [normal, *details.objection_options]
    for style in (1, 2):
        details.ui_style = style
        regular, objection = VoteEmbedBuilder.build_vote_result_embeds("测试", details)
        assert "普通方案" in str(regular.to_dict())
        assert "异议 1" not in str(regular.to_dict())
        assert "普通方案" not in str(objection.to_dict())

    legacy = build_details(0)
    legacy.options = [normal]
    results = VoteEmbedBuilder.build_vote_result_embeds("测试", legacy)
    assert len(results) == 1 and "普通方案" in results[0].fields[0].name


def test_objection_results_keep_all_options_across_pages():
    """主投票结束时，较多异议也能按完整选项分页。"""
    details = build_details(13)
    details.options = details.objection_options.copy()
    results = VoteEmbedBuilder.build_vote_result_embeds("测试", details)
    assert [len(embed.fields) for embed in results] == [24, 24, 4]
    assert [field.name for embed in results for field in embed.fields[::4]] == [
        f"**异议 {i} : 异议 {i}**" for i in range(1, 14)
    ]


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

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from test_intake_executors import bot, draft, edit, submit  # noqa: F401

from StellariaPact.cogs.Intake.IntakeCategories import DEFAULT_CATEGORIES, categories_from_config
from StellariaPact.cogs.Intake.views.ExecutorPicker import ExecutorPicker
from StellariaPact.share.ProposalContentFormatter import ProposalContentFormatter
from StellariaPact.share.UnitOfWork import UnitOfWork


def test_categories_from_config():
    assert categories_from_config(None) == list(DEFAULT_CATEGORIES)
    assert categories_from_config({"intake_categories": []}) == list(DEFAULT_CATEGORIES)
    assert categories_from_config({"intake_categories": "x"}) == list(DEFAULT_CATEGORIES)
    assert categories_from_config({"intake_categories": [" a ", "", "b", "a"]}) == ["a", "b"]
    assert len(categories_from_config({"intake_categories": [str(i) for i in range(40)]})) == 25


@pytest.mark.asyncio
async def test_picker_requires_category(bot):  # noqa: F811
    async with UnitOfWork(bot.db_handler) as uow:
        departments = await uow.intake.departments(7)
        view = ExecutorPicker(draft(category="不存在"), departments, categories=["甲", "乙"])
    assert view.dto.category is None
    assert [o.value for o in view.category_picker.options] == ["甲", "乙"]
    interaction = MagicMock(user=SimpleNamespace(id=10), guild_id=7)
    interaction.response = AsyncMock()
    with patch("StellariaPact.share.auth.RoleGuard.RoleGuard.hasRoles", return_value=True):
        await view.submit.callback(interaction)
    interaction.client.dispatch.assert_not_called()
    assert "分类" in interaction.response.send_message.call_args.args[0]

    with patch.object(type(view.category_picker), "values", property(lambda s: ["乙"])):
        await view.pick_category(interaction)
    assert view.dto.category == "乙"
    interaction.response = AsyncMock()
    with patch("StellariaPact.share.auth.RoleGuard.RoleGuard.hasRoles", return_value=True):
        await view.submit.callback(interaction)
    assert interaction.client.dispatch.call_args.args[-1].category == "乙"


@pytest.mark.asyncio
async def test_category_saved_shown_and_kept_on_edit(bot):  # noqa: F811
    row = await submit(bot, draft(category="活动和赛事"))
    assert row.category == "活动和赛事"
    body = ProposalContentFormatter.format_review_body(row, 0)
    assert "🗂️ **分类：** 活动和赛事" in body
    edited = await edit(bot, draft(title="新标题", category=None))
    assert edited.category == "活动和赛事"
    edited = await edit(bot, draft(category="其他运营事务", executor_revision=1))
    assert edited.category == "其他运营事务"


@pytest.mark.asyncio
async def test_old_intake_without_category_has_no_label(bot):  # noqa: F811
    row = await submit(bot)
    assert row.category is None
    assert "分类" not in ProposalContentFormatter.format_review_body(row, 0)


def test_migration_adds_and_drops_category(tmp_path):
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE proposal_intake "
                "(id INTEGER PRIMARY KEY, executor TEXT, status INTEGER)"
            )
        )
        connection.execute(text("INSERT INTO proposal_intake VALUES (1, '旧执行人', 0)"))
    command.stamp(config, "b9c1e3f5a7d2")
    command.upgrade(config, "d8f0a2c4e6b8")
    with engine.connect() as connection:
        row = connection.execute(text("SELECT executor, category FROM proposal_intake")).one()
        assert tuple(row) == ("旧执行人", None)
    command.downgrade(config, "cae142f780ad")
    with engine.connect() as connection:
        cols = {c["name"] for c in inspect(connection).get_columns("proposal_intake")}
        assert "category" not in cols and "executors" in cols
    engine.dispose()

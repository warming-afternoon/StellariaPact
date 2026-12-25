"""提案分类。可在 config.json 顶层 intake_categories 覆盖。"""

DEFAULT_CATEGORIES: tuple[str, ...] = (
    "bot 和工具功能",
    "社区规则、处罚标准、制度",
    "频道、版面、身份组调整",
    "活动和赛事",
    "创作资源、教程、索引",
    "其他运营事务",
)


def categories_from_config(config: dict | None) -> list[str]:
    """读配置里的分类列表，没写或写错时用默认六类。最多 25 个（下拉框上限）。"""
    raw = (config or {}).get("intake_categories")
    if isinstance(raw, list):
        cats = [str(c).strip()[:100] for c in raw if str(c).strip()]
        if cats:
            return list(dict.fromkeys(cats))[:25]
    return list(DEFAULT_CATEGORIES)

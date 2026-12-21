"""
执行人盖章：提交草案时选出的执行人（成员或身份组）逐个确认后，草案才能被管理组批准。

存储格式（ProposalIntake.executor_targets，JSON 文本）::

    [{"type": "user", "id": 123, "status": "confirmed", "by": 123},
     {"type": "role", "id": 456, "status": "pending", "by": null}]

- type: user（指定成员，只能本人确认）/ role（身份组，组里任何一人确认即可，相当于负责人盖章）
- status: pending 待确认 / confirmed 已确认 / rejected 已拒绝
- 提案人自己是执行人时自动确认；什么都不选时，执行人就是提案人本人。
- 旧草案没有这个字段（None），不受盖章限制。
"""

from __future__ import annotations

import json
from typing import Iterable, Optional

PENDING = "pending"
CONFIRMED = "confirmed"
REJECTED = "rejected"

TYPE_USER = "user"
TYPE_ROLE = "role"

MAX_USERS = 10
MAX_ROLES = 5

# 提案分类（社区提案区改革方案的六类）。可在 config.json 的 intake_categories 覆盖。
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
        cats = [str(c).strip() for c in raw if str(c).strip()]
        if cats:
            return cats[:25]
    return list(DEFAULT_CATEGORIES)


def loads(raw: Optional[str]) -> Optional[list[dict]]:
    """读出执行人列表；旧草案（None/空）返回 None，表示不启用盖章。"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    out: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        typ = item.get("type")
        try:
            tid = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if typ not in (TYPE_USER, TYPE_ROLE):
            continue
        status = item.get("status")
        if status not in (PENDING, CONFIRMED, REJECTED):
            status = PENDING
        by = item.get("by")
        out.append({"type": typ, "id": tid, "status": status, "by": int(by) if by else None})
    return out


def dumps(targets: list[dict]) -> str:
    return json.dumps(targets, ensure_ascii=False)


def build_targets(
    author_id: int, user_ids: Iterable[int], role_ids: Iterable[int]
) -> list[dict]:
    """按选择生成执行人列表。提案人本人自动确认；一个都没选时执行人就是提案人。"""
    targets: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for uid in user_ids:
        key = (TYPE_USER, int(uid))
        if key in seen:
            continue
        seen.add(key)
        mine = int(uid) == author_id
        targets.append({
            "type": TYPE_USER,
            "id": int(uid),
            "status": CONFIRMED if mine else PENDING,
            "by": author_id if mine else None,
        })
    for rid in role_ids:
        key = (TYPE_ROLE, int(rid))
        if key in seen:
            continue
        seen.add(key)
        targets.append({"type": TYPE_ROLE, "id": int(rid), "status": PENDING, "by": None})
    if not targets:
        targets.append({"type": TYPE_USER, "id": author_id, "status": CONFIRMED, "by": author_id})
    return targets


def replace_targets(
    old: list[dict] | None, author_id: int, user_ids: Iterable[int], role_ids: Iterable[int]
) -> list[dict]:
    """重新选执行人：还在名单里的保留原确认结果，新加的待确认；被拒绝的重新选上会回到待确认。"""
    fresh = build_targets(author_id, user_ids, role_ids)
    prev = {(t["type"], t["id"]): t for t in (old or [])}
    out = []
    for t in fresh:
        p = prev.get((t["type"], t["id"]))
        if p and p["status"] == CONFIRMED:
            out.append(dict(p))
        else:
            out.append(t)
    return out


def respond(
    targets: list[dict], user_id: int, role_ids: Iterable[int], accept: bool
) -> list[dict]:
    """
    执行人点「确认」或「拒绝」。返回被这次操作改到的条目（空列表＝这个人不是执行人）。
    已经确认过的条目可以改成拒绝（反悔），也可以重新确认。
    """
    roles = {int(r) for r in role_ids}
    changed = []
    for t in targets:
        mine = (t["type"] == TYPE_USER and t["id"] == user_id) or (
            t["type"] == TYPE_ROLE and t["id"] in roles
        )
        if not mine:
            continue
        t["status"] = CONFIRMED if accept else REJECTED
        t["by"] = user_id
        changed.append(t)
    return changed


def all_confirmed(targets: list[dict] | None) -> bool:
    """旧草案（None）视为不需要盖章。"""
    if targets is None:
        return True
    return bool(targets) and all(t["status"] == CONFIRMED for t in targets)


def mention(t: dict) -> str:
    return f"<@{t['id']}>" if t["type"] == TYPE_USER else f"<@&{t['id']}>"


_ICON = {PENDING: "⏳ 待确认", CONFIRMED: "✅ 已确认", REJECTED: "❌ 已拒绝"}


def panel_text(targets: list[dict], author_id: int) -> str:
    """审核帖里执行人确认面板的正文。"""
    lines = ["✍️ **执行人盖章**", ""]
    for t in targets:
        line = f"- {mention(t)}：{_ICON[t['status']]}"
        if t["type"] == TYPE_ROLE and t["status"] != PENDING and t.get("by"):
            line += f"（<@{t['by']}>）"
        lines.append(line)
    lines.append("")
    if all_confirmed(targets):
        lines.append("全部执行人已确认，等待管理组审核。")
    else:
        lines.append(
            "列出的执行人请点下面的按钮确认或拒绝：确认表示愿意在提案通过后承担方案里写的工作。"
            "身份组由组里任意一人代表确认。全部确认后管理组才能批准这份草案。"
        )
        if any(t["status"] == REJECTED for t in targets):
            lines.append(
                f"有执行人拒绝了。<@{author_id}> 可以点「修改执行人」另找人，"
                "或用「修改提案」调整方案；这不算草案被否决。"
            )
    return "\n".join(lines)

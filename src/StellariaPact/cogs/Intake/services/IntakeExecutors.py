from __future__ import annotations

from StellariaPact.cogs.Intake.dto.IntakeSubmissionDto import IntakeSubmissionDto
from StellariaPact.dto.IntakeExecutor import IntakeExecutor
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.models import ProposalIntake
from StellariaPact.share import BusinessRuleError
from StellariaPact.share.enums import IntakeStatus, LogOperationType, ProposalStatus
from StellariaPact.share.UnitOfWork import UnitOfWork


async def assign_executors(
    uow: UnitOfWork, dto: IntakeSubmissionDto, previous: ProposalIntake | None = None
) -> list[IntakeExecutor]:
    """只信任选中的 ID，确认权限和既有回执一律从数据库重建。"""
    if previous and (dto.guild_id != previous.guild_id or dto.is_special != previous.is_special):
        raise BusinessRuleError("草案所属社区或类型不匹配。")
    users = list(dict.fromkeys(dto.user_ids))
    roles = list(dict.fromkeys(dto.role_ids))
    if not users and not roles:
        raise BusinessRuleError("请至少选择一名执行人或一个执行部门。")
    targets = [IntakeExecutor(kind="user", target_id=uid) for uid in users]
    if roles:
        configs = {d.role_id: d for d in await uow.intake.departments(dto.guild_id)}
        for rid in roles:
            dep = configs.get(rid)
            if not dep:
                raise BusinessRuleError("执行部门已移除，请重新选择。")
            targets.append(
                IntakeExecutor(kind="role", target_id=rid, confirm_role_id=dep.confirm_role_id)
            )
    # 正式讨论阶段沿用原执行人文本及其 100 字上限。
    if len(executor_text(targets)) > 100:
        raise BusinessRuleError("执行人标记合计超过 100 字，请减少人数或选择执行部门。")

    saved = {}
    if previous and (previous.motion, previous.implementation) == (dto.motion, dto.implementation):
        saved = {x.key: x for x in ProposalIntakeDto.model_validate(previous).executors or []}
    for i, target in enumerate(targets):
        old = saved.get(target.key)
        if old and old.confirm_role_id == target.confirm_role_id and old.confirmed_by:
            targets[i] = old
        elif (
            target.kind == "user"
            and target.target_id == dto.author_id
            and (not previous or dto.author_id == previous.author_id)
        ):
            targets[i] = target.model_copy(update={"confirmed_by": dto.author_id})
    return targets


def executor_text(targets: list[IntakeExecutor]) -> str:
    return "、".join(x.mention for x in targets)


def intake_status(targets: list[IntakeExecutor]) -> IntakeStatus:
    if not targets:
        raise BusinessRuleError("请先选择执行人。")
    if any(x.declined_by for x in targets):
        return IntakeStatus.MODIFICATION_REQUIRED
    if all(x.confirmed_by for x in targets):
        return IntakeStatus.PENDING_REVIEW
    return IntakeStatus.PENDING_EXECUTORS


async def check_capacity(uow: UnitOfWork, intake: ProposalIntake) -> None:
    """在写事务内检查目标队列，特别是最后一人确认和修改后重新入队。"""
    if intake.is_special:
        return
    if intake.status == IntakeStatus.PENDING_EXECUTORS:
        if await uow.intake.has_waiting_intake(intake):
            raise BusinessRuleError("你已有待执行人确认的草案，请先处理或撤回原帖。")
        return
    if intake.status != IntakeStatus.PENDING_REVIEW:
        return
    other = await uow.intake.get_all_pending_intakes()
    # 新记录在建帖期间也要占位。无帖子、无执行人快照的历史孤立记录不计入。
    occupied = {
        ("thread", x.review_thread_id) if x.review_thread_id else ("new", x.id)
        for x in other
        if not x.is_special
        and x.guild_id == intake.guild_id
        and x.id != intake.id
        and (x.review_thread_id or x.executors)
    }
    if len(occupied) >= 5:
        raise BusinessRuleError("待审核名额已满，本次操作未保存，请在有空位后重试。")
    discussions = await uow.proposal.get_proposals_by_status(ProposalStatus.DISCUSSION)
    if sum(not x.is_special for x in discussions) >= 3:
        raise BusinessRuleError("讨论名额已满，本次操作未保存，请在有空位后重试。")


async def answer_executor(
    uow: UnitOfWork,
    *,
    intake_id: int,
    guild_id: int,
    thread_id: int,
    revision: int,
    actor_id: int,
    roles: set[int],
    key: str,
    accept: bool,
    operator_name: str = "",
    operator_display_name: str = "",
) -> ProposalIntakeDto:
    """校验帖子、版本、当前身份和确认目标，再原子记录本次答复。"""
    intake = await uow.intake.lock_for_edit(intake_id, revision)
    if intake.guild_id != guild_id or intake.review_thread_id != thread_id:
        raise BusinessRuleError("确认面板与草案不匹配。")
    action = "executor_confirm" if accept else "executor_decline"
    if key == "withdraw":
        if intake.author_id != actor_id or intake.status not in (
            IntakeStatus.PENDING_EXECUTORS,
            IntakeStatus.MODIFICATION_REQUIRED,
        ):
            raise BusinessRuleError("只有提案人可撤回待确认或需修改的草案。")
        intake.status = IntakeStatus.WITHDRAWN
        action = "author_withdraw"
    else:
        if intake.status != IntakeStatus.PENDING_EXECUTORS:
            raise BusinessRuleError("草案已不在待执行人确认阶段。")
        targets = ProposalIntakeDto.model_validate(intake).executors or []
        item = next((x for x in targets if x.key == key), None)
        if not item or not item.can_answer(actor_id, roles):
            raise BusinessRuleError("你无权代表此执行人，或该项已有答复。")
        if item.kind == "role":
            departments = await uow.intake.departments(guild_id)
            if not any(
                d.role_id == item.target_id and d.confirm_role_id == item.confirm_role_id
                for d in departments
            ):
                raise BusinessRuleError("部门配置已变更，请提案人重新选择执行人。")
        field = "confirmed_by" if accept else "declined_by"
        targets[targets.index(item)] = item.model_copy(update={field: actor_id})
        intake.executors = [x.model_dump() for x in targets]
        intake.status = intake_status(targets)
        if intake.status == IntakeStatus.PENDING_REVIEW:
            if await uow.global_proposal_punishment.is_proposal_violation_restricted(
                intake.author_id
            ):
                raise BusinessRuleError("提案人当前受限，暂不能进入预审。")
            await check_capacity(uow, intake)
        if not accept:
            intake.review_comment = f"{item.mention} 未承接，请修改执行安排后重新提交。"
    await uow.intake.update_intake(intake)
    await uow.operation_log.log_operation(
        operator_id=actor_id,
        operator_name=operator_name,
        operator_display_name=operator_display_name,
        op_type=LogOperationType.INTAKE,
        action=action,
        target_type="intake",
        target_id=intake_id,
        guild_id=guild_id,
        detail=f"版本 {revision}，目标 {key}",
    )
    return ProposalIntakeDto.model_validate(intake)

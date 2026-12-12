from types import SimpleNamespace

from StellariaPact.share.auth.RoleGuard import RoleGuard


def test_invalid_role_config_value_is_skipped():
    """非法身份组 ID 不应抛异常，按未配置处理。"""
    member = SimpleNamespace(roles=[SimpleNamespace(id=1)])
    assert RoleGuard._check_roles(member, {"stewards": " "}, ("stewards",)) is False

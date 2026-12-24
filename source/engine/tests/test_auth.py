"""Sign-in checks: granted scopes, fresh sign-in, and what tick reports (no network)."""

from types import SimpleNamespace

import pytest

from colabkeeper import auth, cli
from colabkeeper.errors import EngineError, NotSignedIn

FULL = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/colaboratory",
    "https://www.googleapis.com/auth/drive.file",
]
# What Google grants when the consent page's checkboxes are left unticked.
BASIC = ["https://www.googleapis.com/auth/userinfo.email", "https://www.googleapis.com/auth/userinfo.profile", "openid"]


def fake_session(scopes):
    return SimpleNamespace(credentials=SimpleNamespace(scopes=scopes))


def test_missing_scopes():
    assert auth.missing_scopes(FULL) == []
    assert auth.missing_scopes(BASIC) == [auth.COLAB_SCOPE]
    assert auth.missing_scopes("openid email https://www.googleapis.com/auth/colaboratory") == []
    assert auth.missing_scopes(["https://www.googleapis.com/auth/colaboratory"]) == [auth.EMAIL_SCOPE]
    assert auth.missing_scopes(None) == [] and auth.missing_scopes([]) == []  # unknown: don't block


def test_session_refuses_token_without_colab_permission(monkeypatch):
    monkeypatch.setattr(auth.cli_auth, "get_credentials", lambda: fake_session(BASIC))
    with pytest.raises(NotSignedIn) as info:
        auth.session()
    assert info.value.code == "scopes" and "全选" in info.value.hint
    monkeypatch.setattr(auth.cli_auth, "get_credentials", lambda: fake_session(FULL))
    assert auth.session().credentials.scopes == FULL


@pytest.fixture
def flow(monkeypatch):
    """Records keychain clears and sign-in runs; the sign-in grants ``flow.grant``."""
    state = SimpleNamespace(calls=[], grant=FULL)

    def clear():
        state.calls.append("clear")
        return True

    def get_credentials():
        state.calls.append("sign-in")
        return fake_session(state.grant)

    monkeypatch.setattr(auth.cli_auth, "clear_oauth_token", clear)
    monkeypatch.setattr(auth.cli_auth, "get_credentials", get_credentials)
    monkeypatch.setattr(auth, "email", lambda sess: "me@example.com")
    return state


def test_login_always_starts_from_a_cleared_token(flow):
    # A saved token would otherwise be handed back without showing Google's page.
    assert auth.login(lambda event: None) == {"email": "me@example.com"}
    assert flow.calls == ["clear", "sign-in"]


def test_login_without_colab_permission_fails_and_drops_the_token(flow):
    flow.grant = BASIC
    with pytest.raises(EngineError) as info:
        auth.login(lambda event: None)
    assert info.value.code == "login_scopes"
    assert flow.calls == ["clear", "sign-in", "clear"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("COLABKEEPER_HOME", str(tmp_path))
    return tmp_path


def test_tick_reports_missing_permission_as_sign_in_needed(home, monkeypatch):
    def refuse():
        raise NotSignedIn(auth.SCOPES_MESSAGE, auth.SCOPES_HINT, code="scopes")

    monkeypatch.setattr("colabkeeper.auth.session", refuse)
    out = cli.cmd_tick({}, [])
    assert out["signed_in"] is False
    assert (out["reason_code"], out["reason"], out["reason_hint"]) == ("scopes", auth.SCOPES_MESSAGE, auth.SCOPES_HINT)


def test_tick_turns_colab_401_into_sign_in_needed(home, monkeypatch):
    class RefusingApi:
        def __init__(self, sess=None):
            pass

        def ccu(self):
            raise EngineError("auth", "Colab 不接受现在的登录凭据（HTTP 401）。", "重新授权")

    monkeypatch.setattr("colabkeeper.auth.session", lambda: object())
    monkeypatch.setattr("colabkeeper.api.Api", RefusingApi)
    out = cli.cmd_tick({}, [])
    assert out["signed_in"] is False and out["reason_code"] == "rejected" and "401" in out["reason"]


def test_tick_still_raises_other_failures(home, monkeypatch):
    class DownApi:
        def __init__(self, sess=None):
            pass

        def ccu(self):
            raise EngineError("network", "连不上 Colab。")

    monkeypatch.setattr("colabkeeper.auth.session", lambda: object())
    monkeypatch.setattr("colabkeeper.api.Api", DownApi)
    with pytest.raises(EngineError) as info:
        cli.cmd_tick({}, [])
    assert info.value.code == "network"

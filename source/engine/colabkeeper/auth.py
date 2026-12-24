"""Google sign-in through the official google-colab-cli library.

Sign-in is delegated to ``colab_cli.auth.get_credentials``: the library opens
Google's consent page, the user pastes the code Google shows, and the library
stores the token in the macOS keychain. The `colab` command uses the same
entry, so signing in here also signs in the command line tool.

Google's consent page lists the requested permissions as checkboxes. If they
are left unticked, the library still saves the token -- with only
openid/profile/email -- and every Colab call then answers 401. So the engine
checks the granted scopes itself, after sign-in and before each use.
"""

from __future__ import annotations

import logging
import re
import sys

import keyring
from colab_cli import auth as cli_auth
from google.auth.transport.requests import AuthorizedSession

from .errors import EngineError, NotSignedIn

USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
URL_RE = re.compile(r"https://accounts\.google\.com/\S+")

COLAB_SCOPE = "https://www.googleapis.com/auth/colaboratory"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
# The session backend (colab.research.google.com/tun/m) answers 401 without
# both of these (see colab-cli's SKILL.md). Each maps to the spellings Google
# may use for it in a token's scope list.
REQUIRED_SCOPES = {COLAB_SCOPE: {COLAB_SCOPE}, EMAIL_SCOPE: {EMAIL_SCOPE, "email"}}

SCOPES_MESSAGE = "登录时没有授予 Colab 权限，所以读不到计算单元。"
SCOPES_HINT = "点「登录谷歌账号」重新授权：在谷歌授权页勾选「全选」，再点「继续」。"


def missing_scopes(scopes) -> list[str]:
    """Required scopes absent from a granted list. Empty when the list is unknown."""
    if not scopes:
        return []
    granted = set(scopes.split() if isinstance(scopes, str) else scopes)
    return [name for name, spellings in REQUIRED_SCOPES.items() if not spellings & granted]


class _Capture(logging.Handler):
    """Collects the library's warnings (it logs, then swallows, refresh errors)."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _has_saved_token() -> bool:
    try:
        return bool(keyring.get_password(cli_auth.KEYRING_SERVICE_NAME, cli_auth.KEYRING_USERNAME))
    except Exception:
        return False


def session() -> AuthorizedSession:
    """An authorized session from the stored token. Never waits for input.

    The engine reads its payload to EOF before running a command, so when the
    library would need to ask for a sign-in code, ``input()`` hits EOF. The
    library asks both when there is no token and when refreshing a saved one
    failed, so tell those apart: a network hiccup must not look like a logout.
    """
    capture = _Capture()
    lib_log = logging.getLogger(cli_auth.__name__)
    lib_log.addHandler(capture)
    try:
        sess = cli_auth.get_credentials()
    except (EOFError, SystemExit) as e:
        text = " ".join(capture.messages)
        if "invalid_grant" in text or "revoked" in text.lower():
            raise NotSignedIn(
                "登录已失效，可能是在谷歌账号里撤销了授权。", "点「登录谷歌账号」重新登录。", code="revoked"
            ) from e
        if _has_saved_token():
            raise EngineError("auth_refresh", "刷新登录状态失败，可能是网络问题。", "稍后会自动重试。") from e
        raise NotSignedIn() from e
    except FileNotFoundError as e:
        raise EngineError("oauth_config", "找不到 colab-cli 的登录配置。", "重新安装运行环境。") from e
    finally:
        lib_log.removeHandler(capture)
    if missing_scopes(getattr(sess.credentials, "scopes", None)):
        raise NotSignedIn(SCOPES_MESSAGE, SCOPES_HINT, code="scopes")
    return sess


def email(sess: AuthorizedSession) -> str | None:
    try:
        resp = sess.get(USERINFO, timeout=15)
        if resp.ok:
            return resp.json().get("email")
    except Exception:
        pass
    return None


class _Relay:
    """Wraps stderr during sign-in and forwards the consent URL to the app."""

    def __init__(self, target, emit):
        self.target = target
        self.emit = emit
        self.sent = False

    def write(self, text: str) -> int:
        if not self.sent:
            match = URL_RE.search(text)
            if match:
                self.sent = True
                self.emit({"type": "auth_url", "url": match.group(0)})
        if "Enter the authorization code" in text:
            self.emit({"type": "need_code"})
        return self.target.write(text)

    def flush(self) -> None:
        self.target.flush()

    def __getattr__(self, name):
        return getattr(self.target, name)


def login(emit) -> dict:
    """Run the library's sign-in from scratch; the app sends the pasted code on stdin.

    The saved token is cleared first: the library would otherwise hand it back
    without asking, and the app only offers sign-in when that token is missing,
    expired, short of the Colab permission or refused by Colab.
    """
    try:
        cli_auth.clear_oauth_token()
    except Exception as e:
        raise EngineError(
            "keychain",
            f"清除旧的登录信息失败：{e}",
            "在「钥匙串访问」里删除名为 google-colab-cli 的项目后再试。",
        ) from e
    original = sys.stderr
    relay = _Relay(original, emit)
    sys.stderr = relay
    stdout = sys.stdout
    sys.stdout = relay  # input() prints its prompt to stdout
    try:
        sess = cli_auth.get_credentials()
    except EOFError as e:
        raise EngineError("login_cancelled", "已取消登录。") from e
    except Exception as e:
        text = str(e)
        if "invalid_grant" in text or "Malformed" in text:
            raise EngineError("login_code", "授权码无效或已过期。", "重新点「登录」，复制网页上新的授权码。") from e
        raise EngineError("login", f"登录失败：{text}") from e
    finally:
        sys.stderr = original
        sys.stdout = stdout
    if missing_scopes(getattr(sess.credentials, "scopes", None)):
        # A token without the Colab permission is useless to the app and to
        # the `colab` command; drop it so the next attempt starts clean.
        try:
            cli_auth.clear_oauth_token()
        except Exception:
            pass
        raise EngineError(
            "login_scopes",
            "谷歌授权页上没有勾选 Colab 权限，登录没有完成。",
            "再点一次「登录谷歌账号」，在授权页勾选「全选」后再点「继续」。",
        )
    return {"email": email(sess)}


def logout() -> bool:
    try:
        return cli_auth.clear_oauth_token()
    except Exception as e:
        raise EngineError("keychain", f"清除登录信息失败：{e}") from e

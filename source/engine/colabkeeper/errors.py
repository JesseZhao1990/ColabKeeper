"""Errors the engine reports to the app as structured JSON."""


class EngineError(Exception):
    """A failure with a stable code, a user-facing message and an optional hint."""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "hint": self.hint}


class NotSignedIn(EngineError):
    """No usable Google sign-in. The app shows its sign-in page with this reason.

    ``code`` tells the cases apart: ``signed_out`` (never signed in or signed
    out), ``revoked``, ``scopes`` (signed in without the Colab permission) and
    ``rejected`` (Colab answered 401 to the saved sign-in).
    """

    def __init__(
        self,
        message: str = "还没有登录谷歌账号。",
        hint: str = "点「登录谷歌账号」。",
        code: str = "signed_out",
    ):
        super().__init__(code, message, hint)

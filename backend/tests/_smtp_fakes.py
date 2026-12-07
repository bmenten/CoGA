"""An SMTP server that records instead of sending, for the tests of the outgoing mail.

``FakeSmtp`` stands in for ``smtplib.SMTP`` (patch ``outgoing_mail.smtplib.SMTP`` with it).
It keeps what it was asked in class-level lists, because the code under test makes the
instance itself: ``sent`` holds the messages, ``calls`` the connect, STARTTLS, login and send
steps in order. A test empties both lists before it starts.
"""

from __future__ import annotations

from typing import Any


class FakeSmtp:
    sent: list[Any] = []
    calls: list[tuple[str, Any]] = []

    def __init__(self, host: str, port: int = 0, timeout: float | None = None) -> None:
        FakeSmtp.calls.append(("connect", (host, port, timeout)))

    def __enter__(self) -> "FakeSmtp":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def starttls(self, context: Any = None) -> None:
        FakeSmtp.calls.append(("starttls", context is not None))

    def login(self, user: str, password: str) -> None:
        FakeSmtp.calls.append(("login", user))

    def send_message(self, message: Any) -> None:
        FakeSmtp.calls.append(("send", message["To"]))
        FakeSmtp.sent.append(message)

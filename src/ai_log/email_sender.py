"""Gmail SMTP 발송기.

.env에 GMAIL_USER / GMAIL_APP_PASSWORD / EMAIL_TO 필요.
GMAIL_APP_PASSWORD는 Google 계정 2FA 활성 후 https://myaccount.google.com/apppasswords 에서 발급.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage


class EmailConfigError(RuntimeError):
    pass


def _require(key: str) -> str:
    val = os.environ.get(key, "").strip()
    if not val:
        raise EmailConfigError(
            f".env에 {key} 가 비어있습니다. .env.example 참고 후 채워주세요."
        )
    return val


def send_email(*, subject: str, html_body: str, text_fallback: str = "") -> None:
    user = _require("GMAIL_USER")
    password = _require("GMAIL_APP_PASSWORD")
    to_addr = os.environ.get("EMAIL_TO", "").strip() or user

    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(text_fallback or "이 이메일은 HTML로 보세요.")
    msg.add_alternative(html_body, subtype="html")

    ctx = ssl.create_default_context()
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ctx)
        smtp.login(user, password)
        smtp.send_message(msg)

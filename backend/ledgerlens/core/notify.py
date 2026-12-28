"""Notification channels behind small interfaces: mail (file sink, SMTP or log) and Teams (log).

Locally `MAIL_BACKEND=file` writes one `.eml` file per message to `MAIL_FILE_PATH`; with Docker
Compose `MAIL_BACKEND=smtp` sends to Mailpit. The Teams adapter only logs until a webhook
connector exists. Logs never contain message bodies or subjects (they may name contracts).
"""

from __future__ import annotations

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Protocol

from ledgerlens.core.config import Settings, resolve_path
from ledgerlens.core.ids import new_id
from ledgerlens.core.logging import get_logger

log = get_logger("core.notify")


@dataclass(frozen=True)
class MailMessage:
    to: tuple[str, ...]
    subject: str
    text: str


class MailSender(Protocol):
    name: str

    def send(self, message: MailMessage) -> str:
        """Send and return a message id."""
        ...


class TeamsSender(Protocol):
    name: str

    def post(self, title: str, text: str) -> str: ...


def _email(message: MailMessage, sender: str) -> EmailMessage:
    email = EmailMessage()
    email["From"] = sender
    email["To"] = ", ".join(message.to)
    email["Subject"] = message.subject
    email["Message-ID"] = make_msgid(domain="ledgerlens.local")
    email.set_content(message.text)
    return email


class FileMailSender:
    name = "file"

    def __init__(self, directory: Path, sender: str) -> None:
        self.directory = directory
        self.sender = sender

    def send(self, message: MailMessage) -> str:
        email = _email(message, self.sender)
        self.directory.mkdir(parents=True, exist_ok=True)
        message_id = str(email["Message-ID"])
        path = self.directory / f"{new_id()}.eml"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(bytes(email))
        tmp.replace(path)
        log.info("mail_written", recipients=len(message.to), file=path.name)
        return message_id


class SmtpMailSender:
    name = "smtp"

    def __init__(self, host: str, port: int, sender: str, timeout: float = 10.0) -> None:
        self.host, self.port, self.sender, self.timeout = host, port, sender, timeout

    def send(self, message: MailMessage) -> str:
        email = _email(message, self.sender)
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            smtp.send_message(email)
        log.info("mail_sent", recipients=len(message.to))
        return str(email["Message-ID"])


class LogMailSender:
    name = "log"

    def send(self, message: MailMessage) -> str:
        message_id = f"<{new_id()}@ledgerlens.local>"
        log.info("mail_logged", recipients=len(message.to), message_id=message_id)
        return message_id


class LogTeamsSender:
    name = "teams-log"

    def post(self, title: str, text: str) -> str:
        message_id = str(new_id())
        log.info("teams_message_logged", message_id=message_id, length=len(text))
        return message_id


def build_mail_sender(settings: Settings) -> MailSender:
    if settings.mail_backend == "smtp":
        return SmtpMailSender(settings.mail_smtp_host, settings.mail_smtp_port, settings.mail_from)
    if settings.mail_backend == "log":
        return LogMailSender()
    return FileMailSender(resolve_path(settings.mail_file_path), settings.mail_from)


def build_teams_sender(settings: Settings) -> TeamsSender:
    return LogTeamsSender()


__all__ = [
    "FileMailSender",
    "LogMailSender",
    "LogTeamsSender",
    "MailMessage",
    "MailSender",
    "SmtpMailSender",
    "TeamsSender",
    "build_mail_sender",
    "build_teams_sender",
]

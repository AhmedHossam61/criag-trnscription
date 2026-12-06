"""
Email from the site, sent through a Gmail account of yours with an App Password:

    .env   GMAIL_ADDRESS=you@gmail.com
           GMAIL_APP_PASSWORD=abcd efgh ijkl mnop

An App Password is made at https://myaccount.google.com/apppasswords (the account
needs 2-Step Verification); it can only send and read mail, and taking it away
there stops it. Both are read again for each email, so adding them needs no
restart. Without them the site still keeps the tasks; it just sends nothing.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

from ..llm.keys import read_dotenv
from ..paths import ENV_FILE

HOST, PORT = "smtp.gmail.com", 465
TIMEOUT_S = 20
APP_PASSWORD_LEN = 16       # Google's App Passwords: four groups of four letters, spaces left out


class MailError(RuntimeError):
    pass


class Mailer:
    def __init__(self, env_file=ENV_FILE, connect=None):
        self.env_file = env_file
        # how it reaches Gmail; the tests hand in a stand-in
        self.connect = connect or (lambda: smtplib.SMTP_SSL(HOST, PORT, timeout=TIMEOUT_S))

    def _account(self) -> tuple[str, str]:
        found = read_dotenv(self.env_file)
        address = os.environ.get("GMAIL_ADDRESS") or found.get("GMAIL_ADDRESS", "")
        password = os.environ.get("GMAIL_APP_PASSWORD") or found.get("GMAIL_APP_PASSWORD", "")
        return address.strip(), password.replace(" ", "").strip()

    @property
    def sender(self) -> str:
        return self._account()[0]

    def ready(self) -> bool:
        return all(self._account())

    def send(self, to: str, subject: str, text: str, from_name: str = "") -> None:
        """One plain email. MailError says why it didn't go, in words for the page."""
        address, password = self._account()
        if not (address and password):
            raise MailError("no Gmail set up to send from: GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env")
        if len(password) != APP_PASSWORD_LEN:       # Gmail just hangs up on anything else, which says nothing
            raise MailError(f"GMAIL_APP_PASSWORD in .env has {len(password)} letters, and an App Password has "
                            f"{APP_PASSWORD_LEN} (not your Gmail password): make one at myaccount.google.com/apppasswords")
        message = EmailMessage()
        message["From"] = formataddr((from_name, address)) if from_name else address
        message["To"] = to
        message["Subject"] = subject
        message.set_content(text)
        try:
            with self.connect() as smtp:
                smtp.login(address, password)
                smtp.send_message(message)
        except smtplib.SMTPAuthenticationError as exc:
            raise MailError("Gmail refused the sign-in: check GMAIL_ADDRESS and the App Password in .env") from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise MailError(f"Gmail refused the address {to}") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise MailError(f"couldn't reach Gmail ({type(exc).__name__}: {str(exc)[:120]})") from exc

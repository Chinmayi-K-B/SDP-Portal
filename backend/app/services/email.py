import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)
memory_messages: list[dict] = []


def send_otp(destination: str, code: str, purpose: str = "login") -> None:
    backend = settings.otp_email_backend.lower()
    if backend == "memory":
        memory_messages.append({"destination": destination, "code": code, "purpose": purpose})
        return
    if backend == "console":
        if settings.payment_mode.lower() != "sandbox":
            raise RuntimeError("Console email backend is refused outside sandbox payment mode.")
        logger.warning("OTP CONSOLE EMAIL to %s (purpose=%s): %s", destination, purpose, code)
        return
    if backend != "smtp":
        raise RuntimeError("Unknown OTP email backend.")

    message = EmailMessage()
    message["To"] = destination
    message["Subject"] = "Your SDP Portal verification code"
    message.set_content(f"Your verification code is {code}. It expires in {settings.otp_valid_minutes} minutes.")
    if settings.smtp_security == "ssl":
        smtp = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port)
    else:
        smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port)
    with smtp:
        smtp.ehlo()
        if settings.smtp_security == "starttls":
            smtp.starttls()
            smtp.ehlo()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password or "")
        smtp.send_message(message)

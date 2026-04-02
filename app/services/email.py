from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import settings


class EmailService:
    def __init__(self) -> None:
        self.settings = settings

    def is_configured(self) -> bool:
        return self.settings.smtp_enabled

    def send_password_reset_email(self, to_email: str, recipient_name: str, otp_code: str) -> None:
        if not self.is_configured():
            raise RuntimeError("SMTP has not been configured.")

        message = EmailMessage()
        message["From"] = f"{self.settings.smtp_from_name} <{self.settings.smtp_from_email}>"
        message["To"] = to_email
        message["Subject"] = "Ma OTP dat lai mat khau - SecureVision"

        text_body = (
            f"Xin chao {recipient_name or to_email},\n\n"
            "He thong vua nhan yeu cau dat lai mat khau cho tai khoan cua ban.\n"
            f"Ma OTP cua ban la: {otp_code}\n"
            f"Ma co hieu luc trong {self.settings.password_reset_expire_minutes} phut.\n\n"
            "Neu ban khong yeu cau thao tac nay, hay bo qua email nay.\n"
        )
        html_body = f"""
        <html>
            <body style=\"font-family: Arial, sans-serif; line-height: 1.6; color: #111827;\">
                <p>Xin chao <strong>{recipient_name or to_email}</strong>,</p>
                <p>He thong vua nhan yeu cau dat lai mat khau cho tai khoan cua ban.</p>
                <p>Nhap ma OTP ben duoi vao man hinh quen mat khau de tiep tuc.</p>
                <p style=\"margin: 20px 0;\">
                    <span style=\"display: inline-block; padding: 12px 18px; border-radius: 10px; background: #ecfeff; color: #155e75; font-size: 28px; font-weight: 700; letter-spacing: 6px;\">{otp_code}</span>
                </p>
                <p>Ma co hieu luc trong <strong>{self.settings.password_reset_expire_minutes} phut</strong>.</p>
                <p>Neu ban khong yeu cau thao tac nay, hay bo qua email nay.</p>
            </body>
        </html>
        """

        message.set_content(text_body)
        message.add_alternative(html_body, subtype="html")
        self._deliver(message)

    def _deliver(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=20) as smtp:
            if self.settings.smtp_use_tls:
                smtp.starttls(context=context)
            smtp.login(self.settings.smtp_username, self.settings.smtp_password)
            smtp.send_message(message)

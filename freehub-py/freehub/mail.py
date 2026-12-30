"""UserMailer: account and password emails.

Delivery is configured with MAIL_TRANSPORT:
  "log" (default)  - print to the app log, nothing is sent
  "sendmail"       - pipe to SENDMAIL_PATH (the legacy production setup)
  "smtp"           - SMTP_HOST/SMTP_PORT/SMTP_USER/SMTP_PASSWORD/SMTP_STARTTLS
"""
import smtplib
import subprocess
from email.message import EmailMessage
from email.utils import formatdate

from flask import current_app


def _deliver(to, subject, body):
    cfg = current_app.config
    msg = EmailMessage()
    msg["From"] = cfg["MAIL_FROM"]
    msg["To"] = to
    msg["Subject"] = "Freehub: " + subject
    msg["Date"] = formatdate(localtime=False)
    msg.set_content(body)
    transport = cfg["MAIL_TRANSPORT"]
    try:
        if transport == "sendmail":
            subprocess.run([cfg["SENDMAIL_PATH"], "-i", "-t"], input=msg.as_bytes(), check=True)
        elif transport == "smtp":
            with smtplib.SMTP(cfg["SMTP_HOST"], int(cfg["SMTP_PORT"])) as s:
                if cfg["SMTP_STARTTLS"]:
                    s.starttls()
                if cfg["SMTP_USER"]:
                    s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                s.send_message(msg)
        else:
            current_app.logger.info("Email (not sent, MAIL_TRANSPORT=log):\n%s", msg.as_string())
    except Exception:  # mail failures must not break the request, as in the original
        current_app.logger.exception("Failed to send email to %s", to)


def _site():
    return current_app.config["SITE_URL"].rstrip("/")


def signup_notification(user, password):
    _deliver(user.email, "Please activate your new account",
             f"Your account has been created.\n\n"
             f"    Username: {user.login}\n"
             f"    Password: {password}\n\n"
             f"Visit this url to activate your account:\n\n"
             f"  {_site()}/activate/{user.activation_code}\n")


def activation(user):
    _deliver(user.email, "Your account has been activated!",
             f"{user.login}, welcome to Freehub!\n\nYour account has been activated.\n\n{_site()}\n")


def forgot_password(user):
    _deliver(user.email, "Password reset request",
             f"Request to reset password received for:\n\n"
             f"  Login: {user.login}\n"
             f"  Email: {user.email}\n\n"
             f"Visit this url to choose a new password:\n\n"
             f"  {_site()}/reset/{user.reset_code}\n\n"
             f"(Your password will remain the same if no action is taken.)\n")


def reset_password(user):
    _deliver(user.email, "Your password has been reset",
             f"Password reset successfully for:\n\n"
             f"  Login: {user.login}\n"
             f"  Email: {user.email}\n")

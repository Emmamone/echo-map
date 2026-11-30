# -*- coding: utf-8 -*-
"""新投稿邮件提醒（可选功能）。

不配置 SMTP_HOST / NOTIFY_EMAIL 时完全静默，不影响投稿流程。
邮件在后台线程发送，发送失败只记录日志，绝不会让用户提交失败。
"""

import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formataddr

import config


def notify_new_submission(record):
    if not (config.SMTP_HOST and config.NOTIFY_EMAIL):
        return
    thread = threading.Thread(target=_send, args=(record,), daemon=True)
    thread.start()


def _subject_text(value, limit=80):
    """去掉换行，避免邮件头注入，并限制长度。"""
    return " ".join(str(value or "").splitlines()).strip()[:limit]


def _send(record):
    try:
        admin_url = f"{config.SITE_BASE_URL}/admin?status=pending" if config.SITE_BASE_URL else ""
        lines = [
            "心迹回声收到一条新投稿。",
            "",
            f"投稿编号：{record['id']}",
            f"人物姓名：{record['person_name']}",
            f"转折事件：{record['event_title']}",
            f"发生时间：{record['event_time']}",
            f"发生地点：{record['location']}",
            f"投稿人：{record.get('contributor_name') or '匿名'}",
            f"联系方式：{record.get('contributor_contact') or '未填写'}",
            f"提交时间：{record['created_at']}",
            "",
            "故事概要：",
            record["summary"],
        ]
        if record.get("source"):
            lines.extend(["", "参考资料：", record["source"]])
        if admin_url:
            lines.extend(["", f"进入后台审核：{admin_url}"])
        lines.extend(["", "— 心迹回声投稿系统"])

        message = EmailMessage()
        message["Subject"] = (
            f"[心迹回声] 新投稿：{_subject_text(record['person_name'])} · {_subject_text(record['event_title'])}"
        )
        message["From"] = formataddr(("心迹回声", config.MAIL_FROM or config.SMTP_USER or "noreply@localhost"))
        message["To"] = config.NOTIFY_EMAIL
        message.set_content("\n".join(lines))

        if config.SMTP_SSL:
            server = smtplib.SMTP_SSL(
                config.SMTP_HOST,
                config.SMTP_PORT,
                timeout=15,
                context=ssl.create_default_context(),
            )
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15)
        try:
            if config.SMTP_STARTTLS and not config.SMTP_SSL:
                server.starttls(context=ssl.create_default_context())
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(message)
        finally:
            try:
                server.quit()
            except Exception:
                pass
    except Exception as exc:  # noqa: BLE001 - 提醒失败不应影响主流程
        print(f"[notify] 新投稿邮件发送失败：{exc}")

"""
Alert notifications via email and Slack.
"""

import asyncio
import logging
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

import httpx

log = logging.getLogger(__name__)


async def send_alert(config: dict, subject: str, message: str) -> None:
    """Send alert via configured channels."""
    
    tasks = []
    
    # Email
    email_config = config.get("email", {})
    if email_config.get("enabled"):
        tasks.append(send_email(email_config, subject, message))
    
    # Slack
    slack_config = config.get("slack", {})
    if slack_config.get("enabled"):
        tasks.append(send_slack(slack_config, subject, message))
    
    if tasks:
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                log.error(f"Alert failed: {result}")


async def send_email(config: dict, subject: str, message: str) -> None:
    """Send email alert."""
    
    msg = MIMEMultipart()
    msg["From"] = config["from"]
    msg["To"] = ", ".join(config["to"])
    msg["Subject"] = subject
    
    body = f"""
Sortly Inventory Sync Alert
============================

{message}

---
This is an automated message from the ROWriter → Sortly sync system.
    """
    
    msg.attach(MIMEText(body, "plain"))
    
    def _send():
        with smtplib.SMTP(config["smtp_host"], config["smtp_port"]) as server:
            server.starttls()
            server.login(config["username"], config["password"])
            server.send_message(msg)
    
    await asyncio.to_thread(_send)
    log.info(f"Email alert sent to {config['to']}")


async def send_slack(config: dict, subject: str, message: str) -> None:
    """Send Slack webhook alert."""
    
    webhook_url = config["webhook_url"]
    
    # Determine emoji based on subject
    emoji = "✅" if "completed" in subject.lower() else "❌"
    
    payload = {
        "text": f"{emoji} *{subject}*",
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": subject,
                    "emoji": True
                }
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"```{message}```"
                }
            }
        ]
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(webhook_url, json=payload)
        response.raise_for_status()
    
    log.info("Slack alert sent")


async def send_teams(config: dict, subject: str, message: str) -> None:
    """Send Microsoft Teams webhook alert (optional)."""
    
    webhook_url = config.get("webhook_url")
    if not webhook_url:
        return
    
    # Teams adaptive card format
    payload = {
        "@type": "MessageCard",
        "@context": "http://schema.org/extensions",
        "summary": subject,
        "themeColor": "0076D7" if "completed" in subject.lower() else "FF0000",
        "title": subject,
        "sections": [
            {
                "activityTitle": "Sortly Inventory Sync",
                "text": message
            }
        ]
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(webhook_url, json=payload)
        response.raise_for_status()
    
    log.info("Teams alert sent")

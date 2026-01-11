# Alerts Configuration

Set up notifications for sync success and failure.

## Slack Alerts (Recommended)

### Step 1: Create Slack Webhook

1. Go to [api.slack.com/apps](https://api.slack.com/apps)
2. Click "Create New App" → "From scratch"
3. Name it "Sortly Sync" and select your workspace
4. Go to "Incoming Webhooks" → Enable
5. Click "Add New Webhook to Workspace"
6. Select the channel for alerts
7. Copy the webhook URL

### Step 2: Configure

Add to `config/.env`:
```bash
SLACK_WEBHOOK_URL=your-slack-webhook-url-here
```

### Step 3: Test

```bash
docker-compose exec app python -c "
from alerts import send_slack_alert
import asyncio

asyncio.run(send_slack_alert(
    'https://hooks.slack.com/services/YOUR/WEBHOOK/URL',
    'Test Alert',
    'This is a test message from Sortly Sync'
))
print('Sent!')
"
```

### Alert Examples

**Success:**
```
✅ Sortly Sync Completed
━━━━━━━━━━━━━━━━━━━━━━━
Stores: 22/22 successful
Items updated: 127
Duration: 14m 7s
```

**Failure:**
```
❌ Sortly Sync Failed
━━━━━━━━━━━━━━━━━━━━━━━
Stores failed: 2
• Atlantic City: Database file not found
• Cherry Hill: Connection timeout

20/22 stores completed successfully
```

---

## Email Alerts

### Step 1: Get SMTP Credentials

**Gmail:**
1. Enable 2-factor authentication
2. Go to [Google App Passwords](https://myaccount.google.com/apppasswords)
3. Generate a new app password for "Mail"

**Other providers:**
- Use your SMTP server settings
- May need to enable "less secure apps" or app passwords

### Step 2: Configure

Add to `config/.env`:
```bash
SMTP_USERNAME=your-email@gmail.com
SMTP_PASSWORD=your-app-password
```

Add to `config/config.json`:
```json
{
  "alerts": {
    "email": {
      "enabled": true,
      "smtp_host": "smtp.gmail.com",
      "smtp_port": 587,
      "username": "${SMTP_USERNAME}",
      "password": "${SMTP_PASSWORD}",
      "from": "sortly-sync@yourcompany.com",
      "to": ["admin@yourcompany.com", "ops@yourcompany.com"]
    }
  }
}
```

### Step 3: Test

```bash
docker-compose exec app python -c "
from alerts import send_email_alert
import asyncio

asyncio.run(send_email_alert(
    {
        'smtp_host': 'smtp.gmail.com',
        'smtp_port': 587,
        'username': 'your-email@gmail.com',
        'password': 'your-app-password',
        'from': 'your-email@gmail.com',
        'to': ['recipient@example.com']
    },
    'Test Alert',
    'This is a test message from Sortly Sync'
))
print('Sent!')
"
```

---

## Alert Options

In `config/config.json`:

```json
{
  "alerts": {
    "slack": {
      "enabled": true,
      "webhook_url": "${SLACK_WEBHOOK_URL}"
    },
    "email": {
      "enabled": true,
      "smtp_host": "smtp.gmail.com",
      "smtp_port": 587,
      "username": "${SMTP_USERNAME}",
      "password": "${SMTP_PASSWORD}",
      "from": "sync@yourcompany.com",
      "to": ["admin@yourcompany.com"]
    },
    "notify_on_success": false
  }
}
```

| Option | Default | Description |
|--------|---------|-------------|
| `enabled` | `false` | Enable/disable this alert type |
| `notify_on_success` | `false` | Send alerts even when sync succeeds |

---

## Health Monitor Alerts

The health monitor sends alerts for:

- No successful sync in 26+ hours
- Store with 3+ consecutive failures
- Sync appears stuck (running for 3+ hours)

These use the same Slack/email configuration automatically.

To adjust alert thresholds, edit `app/healthcheck.py`.

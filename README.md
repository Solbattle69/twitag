# Twitter AI Posting Agent

An autonomous AI-powered Twitter/X posting agent that drafts tweets using Claude (Anthropic), emails them to you for approval, and posts automatically when you click **Approve**. It runs on a configurable schedule (default: every 8 hours), stores all drafts and post history in a local SQLite database, and uses HMAC-signed approval links so no one else can trigger posts.

---

## Prerequisites

- **Python 3.11+**
- **Anthropic API key** (Claude access)
- **X/Twitter Developer account** — Free tier is sufficient (OAuth 1.0a, Read+Write app permissions required)
- **Gmail account** with 2-Factor Authentication enabled and a Gmail App Password

---

## Quick Start

```bash
# 1. Clone the repository
git clone <your-repo-url> twitter-agent
cd twitter-agent

# 2. Create and activate a virtual environment
python -m venv venv
source venv/bin/activate        # Linux/macOS
# venv\Scripts\activate         # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy and fill in the environment file
cp .env.example .env
nano .env   # or use your editor of choice

# 5. Customise your brand voice (optional)
nano brand_voice.txt

# 6. Run the agent
python main.py
```

On first run the agent immediately generates a draft tweet and emails it to you. Check your inbox, click **Approve**, and watch it post live.

---

## Getting Each Credential

### Anthropic API Key
1. Go to [console.anthropic.com](https://console.anthropic.com) → **API Keys**
2. Click **Create Key**, give it a name, copy the key
3. Paste as `ANTHROPIC_API_KEY` in your `.env`

### X / Twitter API Keys (OAuth 1.0a, Read+Write)
1. Go to [developer.x.com](https://developer.x.com) → **Developer Portal**
2. Create a **Project** and an **App** inside it
3. In the App settings → **User authentication settings** → set **App permissions** to **Read and Write** → Save
   > ⚠️ **Critical:** You must set Read+Write permissions *before* generating the Access Token/Secret. Tokens generated under Read-only permissions cannot post tweets.
4. Go to the **Keys and Tokens** tab:
   - Copy **API Key** → `TWITTER_API_KEY`
   - Copy **API Key Secret** → `TWITTER_API_SECRET`
   - Click **Generate** under Access Token and Secret
   - Copy **Access Token** → `TWITTER_ACCESS_TOKEN`
   - Copy **Access Token Secret** → `TWITTER_ACCESS_TOKEN_SECRET`
5. Regenerate Access Token/Secret if you changed permissions after initial generation

### Gmail App Password
1. Enable 2-Factor Authentication at [myaccount.google.com/security](https://myaccount.google.com/security)
2. Go to [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)
3. Create an App Password (select **Mail** + **Other**, name it "Twitter Agent")
4. Copy the 16-character password → `SMTP_PASSWORD`
5. Your Gmail address → `SMTP_USER` and `APPROVAL_EMAIL`

---

## Configuration Reference

| Variable | Description | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | Anthropic API key | **Required** |
| `TWITTER_API_KEY` | X/Twitter API Key (consumer key) | **Required** |
| `TWITTER_API_SECRET` | X/Twitter API Key Secret | **Required** |
| `TWITTER_ACCESS_TOKEN` | OAuth 1.0a access token | **Required** |
| `TWITTER_ACCESS_TOKEN_SECRET` | OAuth 1.0a access token secret | **Required** |
| `SMTP_HOST` | SMTP server hostname | `smtp.gmail.com` |
| `SMTP_PORT` | SMTP port (STARTTLS) | `587` |
| `SMTP_USER` | SMTP sender email address | **Required** |
| `SMTP_PASSWORD` | SMTP password / App Password | **Required** |
| `APPROVAL_EMAIL` | Where to send approval emails | **Required** |
| `WEBHOOK_HOST` | Webhook server bind address | `0.0.0.0` |
| `WEBHOOK_PORT` | Webhook server port | `8642` |
| `WEBHOOK_PUBLIC_URL` | Public base URL for approval links | `http://localhost:8642` |
| `APPROVAL_SECRET` | Random secret for HMAC token signing | **Required** |
| `POST_SCHEDULE_HOURS` | Hours between tweet generation cycles | `8` |
| `APPROVAL_TIMEOUT_HOURS` | Hours before unanswered drafts expire | `6` |
| `BRAND_VOICE_FILE` | Path to brand voice guidelines file | `brand_voice.txt` |
| `MAX_TWEET_LENGTH` | Maximum characters per tweet | `280` |
| `REDRAFT_ON_REJECT` | Auto-generate a new draft on rejection | `false` |

---

## Customising Your Brand Voice

Edit `brand_voice.txt` to define your tone, topics, audience, style, and example tweets. The entire file is injected into Claude's system prompt on every generation cycle.

```
TONE: Casual and direct. Think "senior dev talking to a peer."
TOPICS: Open source, web development, developer tools
AUDIENCE: Software engineers and technical leads
STYLE: Opinionated, occasionally sarcastic, never self-promotional
AVOID: Marketing speak, buzzwords, excessive enthusiasm
```

The more specific and example-rich your brand voice file, the more consistent Claude's output will be.

---

## Deployment

### Local (development)
```bash
python main.py
```
The agent runs in the foreground. Use `Ctrl+C` to stop. Approval links use `http://localhost:8642`, so you must approve from the same machine or port-forward.

### VPS with systemd (recommended for production)
```ini
# /etc/systemd/system/twitter-agent.service
[Unit]
Description=Twitter AI Posting Agent
After=network.target

[Service]
Type=simple
User=youruser
WorkingDirectory=/home/youruser/twitter-agent
EnvironmentFile=/home/youruser/twitter-agent/.env
ExecStart=/home/youruser/twitter-agent/venv/bin/python main.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl enable --now twitter-agent
sudo journalctl -u twitter-agent -f
```

### Docker
```bash
cp .env.example .env
# fill in .env
docker compose up -d
docker compose logs -f
```

---

## Webhook / Approval Links in Production

Approval emails contain links to your webhook server. For these to work when you're not on the same machine:

- **VPS with a domain:** Set `WEBHOOK_PUBLIC_URL=https://yourdomain.com:8642` (or reverse-proxy with nginx on port 443)
- **ngrok (quick option):** Run `ngrok http 8642`, copy the `https://xxxx.ngrok.io` URL, set `WEBHOOK_PUBLIC_URL` to that URL
- **Tailscale:** Set `WEBHOOK_PUBLIC_URL` to your Tailscale device URL for private access from anywhere

> Approval links are HMAC-signed and single-use — safe to share over email.

---

## Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `Missing required environment variables` | `.env` file not filled in | Copy `.env.example`, fill all values |
| `Twitter API 403 Forbidden` | App has Read-only permissions | Set Read+Write in dev portal, regenerate Access Token |
| `Twitter API 401 Unauthorized` | Wrong keys or keys from a different app | Double-check all 4 Twitter credentials |
| `SMTP authentication failed` | Wrong App Password or 2FA not enabled | Enable 2FA first, then generate a fresh App Password |
| `Anthropic API key verification failed` | Invalid or expired key | Generate a new key at console.anthropic.com |
| Approval email link doesn't work | `WEBHOOK_PUBLIC_URL` points to localhost | Use ngrok or a VPS with a real domain |
| `Tweet too long` after 3 retries | Claude ignored the length constraint | Try making `brand_voice.txt` more concise, or lower `MAX_TWEET_LENGTH` temporarily |
| Agent generates duplicate tweets | `MAX_TWEET_LENGTH` set very short | Increase limit; dedup context is already injected via last 20 posted tweets |

---

## Project Structure

```
twitter-agent/
├── .env.example         # Environment variable template
├── .gitignore
├── README.md
├── requirements.txt
├── docker-compose.yml
├── Dockerfile
├── brand_voice.txt      # Customise your brand voice here
├── config.py            # Env var loading and validation
├── database.py          # SQLite persistence layer
├── token_manager.py     # HMAC token generation/validation
├── agent.py             # Claude API tweet generation
├── email_sender.py      # HTML approval email via SMTP
├── twitter_client.py    # Tweepy v2 Twitter client
├── webhook_server.py    # FastAPI approve/reject endpoints
└── main.py              # Entry point + scheduler
```

---

## Security Notes

- Approval tokens are HMAC-SHA256 signed with your `APPROVAL_SECRET` — set it to a long random string
- Tokens are effectively single-use: the DB status changes from `pending` on first use, making any repeat click show "already used"
- API keys are masked in all log output (first 8 characters only)
- The `.gitignore` excludes `.env` and `tweets.db` from version control

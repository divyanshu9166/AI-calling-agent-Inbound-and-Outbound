# Flora AI Voice Agent

An AI-powered inbound voice agent for **Flora**, a flower boutique. Built with the LiveKit Agents framework, it answers phone calls via Twilio SIP, holds natural conversations, and logs every call to Airtable.

## Architecture

```
Caller → Twilio → SIP Trunk → LiveKit Cloud → This Agent
                                                  ├─ Deepgram (STT)
                                                  ├─ OpenAI (LLM)
                                                  ├─ ElevenLabs (TTS)
                                                  └─ Airtable (logging)
```

The entire STT → LLM → TTS pipeline is **fully streaming** — the agent begins speaking as soon as the first tokens arrive from the LLM, not after the full response is generated.

---

## Environment Variables

Copy `.env.example` to `.env` and fill in your values:

| Variable | What it is | Where to get it |
|---|---|---|
| `LIVEKIT_URL` | Your LiveKit Cloud project WebSocket URL | [LiveKit Cloud Dashboard](https://cloud.livekit.io) → Project Settings |
| `LIVEKIT_API_KEY` | LiveKit API key for authentication | Same dashboard → Project Settings → Keys |
| `LIVEKIT_API_SECRET` | LiveKit API secret (keep this private!) | Same as above |
| `DEEPGRAM_API_KEY` | Deepgram API key for speech-to-text | [Deepgram Console](https://console.deepgram.com) → API Keys |
| `OPENAI_API_KEY` | OpenAI API key for the conversational LLM | [OpenAI Platform](https://platform.openai.com/api-keys) |
| `ELEVENLABS_API_KEY` | ElevenLabs API key for text-to-speech | [ElevenLabs](https://elevenlabs.io) → Profile → API Keys |
| `ELEVENLABS_VOICE_ID` | Voice ID from ElevenLabs voice library | ElevenLabs → Voices → select a voice → copy ID |
| `AIRTABLE_PAT` | Airtable Personal Access Token | [Airtable Tokens](https://airtable.com/create/tokens) |
| `AIRTABLE_BASE_ID` | The ID of your Airtable base | Open your base → Help → API docs → find base ID (starts with `app`) |
| `AIRTABLE_TABLE_NAME` | Name of the table for call logs | Default: `call_logs` |
| `MAX_CALL_DURATION_SECONDS` | Safety limit for max call length | Default: `600` (10 minutes) |

---

## Setup Checklist

### 1. LiveKit Cloud
- [ ] Create an account at [cloud.livekit.io](https://cloud.livekit.io)
- [ ] Create a new project
- [ ] Copy the **URL**, **API Key**, and **API Secret** into `.env`
- [ ] In the project, set up a **SIP Inbound Trunk** — you'll need this to connect Twilio

### 2. Deepgram
- [ ] Create an account at [console.deepgram.com](https://console.deepgram.com)
- [ ] Generate an API key with speech-to-text permissions
- [ ] Copy the key into `.env`

### 3. OpenAI
- [ ] Create an account at [platform.openai.com](https://platform.openai.com)
- [ ] Generate an API key
- [ ] Ensure you have billing set up and access to `gpt-4o-mini`
- [ ] Copy the key into `.env`

### 4. ElevenLabs
- [ ] Create an account at [elevenlabs.io](https://elevenlabs.io)
- [ ] Generate an API key from your profile
- [ ] Pick a voice from the voice library and copy its Voice ID
- [ ] Copy both into `.env`

### 5. Twilio SIP Setup
- [ ] Create a Twilio account at [twilio.com](https://www.twilio.com)
- [ ] Buy a phone number (this is the number callers will dial)
- [ ] Create an **Elastic SIP Trunk** in Twilio
- [ ] Set the trunk's **Origination URI** to point to your LiveKit Cloud SIP endpoint (found in LiveKit dashboard under SIP configuration)
- [ ] Configure the phone number to route calls to your SIP trunk
- [ ] Test by calling the Twilio number — it should ring through to LiveKit

### 6. Airtable
- [ ] Create an Airtable account
- [ ] Create a new base and add a table called `call_logs`
- [ ] Add these fields to the table:
  - `caller_number` — Single line text
  - `duration_seconds` — Number
  - `transcript` — Long text
  - `created_at` — Date (with time)
- [ ] Generate a Personal Access Token with read/write access to this base
- [ ] Copy the PAT and Base ID into `.env`

---

## Running Locally

```bash
# 1. Create a virtual environment
python -m venv venv
source venv/bin/activate   # On Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy and fill in environment variables
cp .env.example .env
# Edit .env with your real API keys

# 4. Run the agent in development mode
python agent.py dev
```

## Running in Production (VPS)

```bash
# Start the agent as a long-running process
python agent.py start
```

For production, use the systemd service file for automatic restart on crash/reboot. See the Deployment section below.

---

## Deployment on VPS (systemd)

Create `/etc/systemd/system/flora-agent.service`:

```ini
[Unit]
Description=Flora AI Voice Agent
After=network.target

[Service]
Type=simple
User=flora
WorkingDirectory=/home/flora/agent
ExecStart=/home/flora/agent/venv/bin/python agent.py start
Restart=always
RestartSec=5
EnvironmentFile=/home/flora/agent/.env

[Install]
WantedBy=multi-user.target
```

Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable flora-agent    # Start on boot
sudo systemctl start flora-agent     # Start now
```

### Useful commands

| Action | Command |
|---|---|
| Check if running | `sudo systemctl status flora-agent` |
| View live logs | `sudo journalctl -u flora-agent -f` |
| Restart | `sudo systemctl restart flora-agent` |
| Stop | `sudo systemctl stop flora-agent` |

---

## How It Works

1. A caller dials your Twilio phone number
2. Twilio routes the call via SIP trunk to LiveKit Cloud
3. LiveKit Cloud assigns the call to this agent
4. The agent greets the caller as "Rosie" from Flora
5. **Deepgram** transcribes the caller's speech in real-time (streaming)
6. **OpenAI** generates a conversational response (streaming)
7. **ElevenLabs** converts the response to speech (streaming)
8. The caller hears the response with minimal latency
9. When the call ends, the full transcript, duration, and caller number are logged to **Airtable**

The entire pipeline is streaming end-to-end — the agent starts speaking as soon as the first LLM tokens arrive, not after the full response is generated.

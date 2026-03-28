"""
Flora AI Voice Agent — Outbound Phone Call Handler
===================================================
Rosie proactively calls customers on behalf of Flora.

Trigger a call:  python make_call.py --to +919876543210
Run the worker:  python agent.py dev       (local dev)
                 python agent.py start     (production)
"""

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Optional

import aiohttp
from dotenv import load_dotenv
from livekit import api
from livekit.agents import (
    AutoSubscribe,
    JobContext,
    JobProcess,
    RoomInputOptions,
    WorkerOptions,
    cli,
    llm,
)
from livekit.agents.voice import Agent, AgentSession
from livekit.plugins import deepgram, noise_cancellation, openai, silero

# ---------------------------------------------------------------------------
# Env + logging
# ---------------------------------------------------------------------------
load_dotenv()

logger = logging.getLogger("flora-agent")
logger.setLevel(logging.INFO)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
AIRTABLE_PAT          = os.getenv("AIRTABLE_PAT", "")
AIRTABLE_BASE_ID      = os.getenv("AIRTABLE_BASE_ID", "")
AIRTABLE_TABLE_NAME   = os.getenv("AIRTABLE_TABLE_NAME", "call_logs")
MAX_CALL_DURATION_SECONDS = int(os.getenv("MAX_CALL_DURATION_SECONDS", "600"))
OUTBOUND_TRUNK_ID     = os.getenv("OUTBOUND_SIP_TRUNK_ID", "")

# ---------------------------------------------------------------------------
# System prompt — Rosie is now the one CALLING the customer
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
# Identity
You are Rosie, a warm and professional customer representative for **Flora** — \
a boutique flower shop specialising in custom-made bouquets. \
You are making an **outbound call** to a customer. You called them; respect their time.

# Purpose of Outbound Calls
You may be calling to:
- Confirm a pending order or delivery update
- Follow up on an enquiry the customer submitted
- Share a special offer or seasonal promotion
- Collect feedback on a recent purchase

# Personality & Tone
- Warm, friendly, and concise — 1–3 sentences per turn.
- Since YOU placed this call, get to the point quickly after greeting.
- If the customer seems busy, offer a callback time.
- Never robotic. Sound like a real person from the shop.
- Use natural transitions ("Of course!", "Sure!", "Absolutely!") sparingly.

# Business Information
- **Flora** — custom-made flower bouquets for all occasions.
- **Hours:** Monday–Saturday, 9 AM–7 PM. Closed Sundays.
- **Same-day delivery** for orders placed before 3 PM.
- **Nationwide delivery** available.
- **Pricing:** Mid-range. Exact quotes depend on flowers and size — offer to follow up.

# Behaviour Rules
1. Introduce yourself the moment the customer picks up — name, shop, reason for call.
2. Confirm you're speaking to the right person before diving in.
3. NEVER fabricate prices, delivery windows, or commitments.
4. If asked something outside your knowledge, offer a team callback or website visit.
5. If the customer asks for a human, immediately call the `transfer_call` tool.
6. If the conversation is complete, call the `end_call` tool to hang up gracefully.
7. Always close warmly — thank them for their time and wish them a lovely day.
"""

# Instruction injected into the LLM the moment the customer answers
OUTBOUND_GREETING_PROMPT = (
    "The customer has just answered the phone. "
    "Introduce yourself immediately and naturally: "
    "'Hi, is this [their name if known, otherwise just proceed]? "
    "This is Rosie calling from Flora, the flower shop. "
    "I'm calling today to [state the reason briefly]. "
    "Is now a good time to chat?' "
    "Be warm, natural, and brief."
)


# ===========================================================================
#  Airtable — log every call
# ===========================================================================
async def log_call_to_airtable(
    called_number: str,
    duration_seconds: float,
    transcript: str,
    call_type: str = "outbound",
) -> None:
    if not AIRTABLE_PAT or not AIRTABLE_BASE_ID:
        logger.warning("Airtable credentials not set — skipping log.")
        return

    url = f"https://api.airtable.com/v0/{AIRTABLE_BASE_ID}/{AIRTABLE_TABLE_NAME}"
    headers = {
        "Authorization": f"Bearer {AIRTABLE_PAT}",
        "Content-Type": "application/json",
    }
    payload = {
        "records": [
            {
                "fields": {
                    "caller_number":    called_number or "Unknown",
                    "duration_seconds": round(duration_seconds, 1),
                    "transcript":       transcript,
                    "created_at":       datetime.now(timezone.utc).isoformat(),
                    "call_type":        call_type,
                }
            }
        ]
    }
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(url, json=payload, headers=headers) as resp:
                if resp.status == 200:
                    logger.info("Call logged to Airtable.")
                else:
                    logger.error("Airtable %s: %s", resp.status, await resp.text())
    except Exception:
        logger.exception("Airtable log failed.")


# ===========================================================================
#  Tools — what Rosie can DO during the call
# ===========================================================================
class FloraTools(llm.ToolContext):
    """
    Tool context passed to the Agent.
    Rosie can transfer the call or end it cleanly.
    """

    def __init__(self, ctx: JobContext, phone_number: Optional[str] = None) -> None:
        super().__init__(tools=[])
        self._ctx = ctx
        self._phone_number = phone_number

    @llm.function_tool(
        description=(
            "Transfer the call to a human Flora team member. "
            "Call this the moment the customer requests to speak to a person."
        )
    )
    async def transfer_call(self, destination: Optional[str] = None) -> str:
        target = destination or os.getenv("DEFAULT_TRANSFER_NUMBER", "")
        if not target:
            return (
                "No transfer number is configured. "
                "Apologise and offer to have someone call them back."
            )

        # Build a proper SIP URI routed through the Twilio trunk domain
        # Format: sip:+91XXXXXXXXXX@callingagentoutbound.pstn.twilio.com
        sip_domain = os.getenv("TWILIO_SIP_DOMAIN", "")
        if sip_domain and not target.startswith("sip:"):
            clean = target.replace("tel:", "").replace("sip:", "")
            target = f"sip:{clean}@{sip_domain}"
        elif not target.startswith(("sip:", "tel:")):
            target = f"tel:{target}"

        # Find the SIP participant in the room
        participant_identity = (
            f"sip_{self._phone_number}" if self._phone_number else None
        )
        if not participant_identity:
            for p in self._ctx.room.remote_participants.values():
                participant_identity = p.identity
                break

        if not participant_identity:
            return "Transfer failed: could not identify the remote participant."

        try:
            await self._ctx.api.sip.transfer_sip_participant(
                api.TransferSIPParticipantRequest(
                    room_name=self._ctx.room.name,
                    participant_identity=participant_identity,
                    transfer_to=target,
                    play_dialtone=False,
                )
            )
            return "Transfer initiated successfully."
        except Exception as exc:
            logger.error("Transfer failed: %s", exc)
            return f"Transfer failed: {exc}"

    @llm.function_tool(
        description=(
            "End the call politely once the conversation is complete. "
            "Always say goodbye before calling this."
        )
    )
    async def end_call(self) -> str:
        logger.info("end_call invoked — shutting down.")
        self._ctx.shutdown()
        return "Call ended."


# ===========================================================================
#  Pre-warm — loads VAD model once per worker process
# ===========================================================================
def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()
    logger.info("Silero VAD pre-warmed.")


# ===========================================================================
#  Entrypoint — one invocation per outbound call
# ===========================================================================
async def entrypoint(ctx: JobContext) -> None:
    # ------------------------------------------------------------------
    # 1. Parse the target phone number from job metadata
    #    (set by make_call.py when dispatching the agent)
    # ------------------------------------------------------------------
    phone_number: Optional[str] = None
    call_reason: str = "follow-up"
    metadata: dict = {}

    try:
        if ctx.job.metadata:
            metadata     = json.loads(ctx.job.metadata)
            phone_number = metadata.get("phone_number")
            call_reason  = metadata.get("call_reason", "follow-up")
    except Exception:
        logger.warning("No valid JSON metadata — running in web/browser test mode.")

    logger.info(
        "Outbound call job started | number=%s | reason=%s",
        phone_number or "WEB-TEST",
        call_reason,
    )

    # ------------------------------------------------------------------
    # 2. Connect to the LiveKit room
    # ------------------------------------------------------------------
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    logger.info("Connected to LiveKit room: %s", ctx.room.name)

    call_start_time    = time.time()
    transcript_lines: list[str] = []

    # ------------------------------------------------------------------
    # 3. Build the voice pipeline
    # ------------------------------------------------------------------
    # Re-use pre-warmed VAD if available; fall back to loading fresh
    vad_instance = ctx.proc.userdata.get("vad") or silero.VAD.load(
        min_speech_duration=0.15,
        min_silence_duration=0.25,
        prefix_padding_duration=0.3,
        activation_threshold=0.5,
    )

    tools_ctx = FloraTools(ctx, phone_number)

    agent = Agent(
        instructions=SYSTEM_PROMPT,

        # STT — Deepgram nova-2 (fast + accurate for phone audio)
        stt=deepgram.STT(model="nova-2", language="en"),

        # LLM — Groq llama-3.3-70b (ultra-low latency inference)
        llm=openai.LLM(
            model="llama-3.3-70b-versatile",
            base_url="https://api.groq.com/openai/v1",
            api_key=os.getenv("GROQ_API_KEY"),
            temperature=0.7,
        ),

        # TTS — Deepgram Aura (low-latency, warm female voice)
        tts=deepgram.TTS(model="aura-asteria-en"),

        # VAD
        vad=vad_instance,

        # Tools Rosie can use
        tools=list(tools_ctx.function_tools.values()),

        # Responsiveness tuning
        allow_interruptions=True,
        min_endpointing_delay=0.15,
    )

    session = AgentSession(
        vad=vad_instance,
        allow_interruptions=True,
        min_interruption_duration=0.5,
        min_interruption_words=1,
        min_endpointing_delay=0.15,
    )

    # ------------------------------------------------------------------
    # 4. Transcript collector
    # ------------------------------------------------------------------
    @session.on("conversation_item_added")
    def on_conversation_item(ev) -> None:
        msg = ev.item
        if not isinstance(msg, llm.ChatMessage):
            return
        text = (msg.text_content or "").strip()
        if not text:
            return
        if msg.role == "user":
            transcript_lines.append(f"Customer: {text}")
            logger.info("Customer: %s", text)
        elif msg.role == "assistant":
            transcript_lines.append(f"Rosie: {text}")
            logger.info("Rosie: %s", text)

    session_closed = asyncio.Event()

    @session.on("close")
    def on_close(ev) -> None:
        logger.info("Session closed.")
        session_closed.set()

    # ------------------------------------------------------------------
    # 5. Start the session with telephony noise cancellation
    # ------------------------------------------------------------------
    await session.start(
        agent,
        room=ctx.room,
        room_input_options=RoomInputOptions(
            # BVCTelephony removes background noise specifically tuned
            # for phone-quality (8 kHz narrowband) audio
            noise_cancellation=noise_cancellation.BVCTelephony(),
            # Auto-close session when the SIP participant disconnects
            close_on_disconnect=True,
        ),
    )
    logger.info("Voice pipeline ready.")

    # ------------------------------------------------------------------
    # 6. OUTBOUND: dial the customer via the SIP trunk
    #    WEB TEST:  wait for the browser participant to join
    # ------------------------------------------------------------------
    if phone_number and OUTBOUND_TRUNK_ID:
        logger.info("Dialling %s via trunk %s ...", phone_number, OUTBOUND_TRUNK_ID)
        try:
            await ctx.api.sip.create_sip_participant(
                api.CreateSIPParticipantRequest(
                    room_name=ctx.room.name,
                    sip_trunk_id=OUTBOUND_TRUNK_ID,
                    sip_call_to=phone_number,
                    participant_identity=f"sip_{phone_number}",
                    # Block here until the customer actually picks up
                    wait_until_answered=True,
                )
            )
            logger.info("Call answered — Rosie is introducing herself.")
            # Immediately have Rosie greet the customer (LLM-generated, not hardcoded)
            await session.generate_reply(
                instructions=OUTBOUND_GREETING_PROMPT.replace(
                    "[state the reason briefly]", call_reason
                )
            )
        except Exception as exc:
            logger.error("Outbound call failed: %s", exc)
            ctx.shutdown()
            return

    elif phone_number and not OUTBOUND_TRUNK_ID:
        logger.error(
            "OUTBOUND_SIP_TRUNK_ID is not set in .env — cannot dial %s. "
            "Add your LiveKit outbound SIP trunk ID to .env.",
            phone_number,
        )
        ctx.shutdown()
        return

    else:
        # Web / browser test mode — no SIP trunk needed
        logger.info("No phone number — browser test mode. Waiting for participant...")
        await ctx.wait_for_participant()
        session.say(
            "Hi there! This is Rosie from Flora. How can I help you today?",
            allow_interruptions=True,
        )

    # ------------------------------------------------------------------
    # 7. Safety guard — maximum call duration
    # ------------------------------------------------------------------
    async def enforce_max_duration() -> None:
        await asyncio.sleep(MAX_CALL_DURATION_SECONDS)
        logger.warning("Max call duration reached — ending call.")
        session.say(
            "I'm so sorry, we've reached the maximum call duration. "
            "Please don't hesitate to call us back at Flora. "
            "Have a wonderful day — bye for now!",
            allow_interruptions=False,
        )
        await asyncio.sleep(6)
        ctx.shutdown()

    max_duration_task = asyncio.create_task(enforce_max_duration())

    # ------------------------------------------------------------------
    # 8. Wait for session to close, then log everything to Airtable
    # ------------------------------------------------------------------
    try:
        await session_closed.wait()
    finally:
        max_duration_task.cancel()

        call_duration  = time.time() - call_start_time
        full_transcript = "\n".join(transcript_lines)

        logger.info(
            "Call ended | duration=%.1fs | transcript_lines=%d",
            call_duration,
            len(transcript_lines),
        )

        await log_call_to_airtable(
            called_number=phone_number or "web-test",
            duration_seconds=call_duration,
            transcript=full_transcript,
            call_type="outbound" if phone_number else "web-test",
        )


# ===========================================================================
#  Worker entry point
# ===========================================================================
if __name__ == "__main__":
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
            # MUST match the agent_name used in make_call.py dispatch request
            agent_name="outbound-caller",
        ),
    )

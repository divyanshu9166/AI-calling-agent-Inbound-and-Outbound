"""
Flora Outbound Call Trigger
============================
Dispatches the Flora AI agent to call a phone number.

Usage:
  python make_call.py --to +919876543210
  python make_call.py --to +919876543210 --reason "order confirmation for bouquet order #123"
"""

import argparse
import asyncio
import json
import os
import random

from dotenv import load_dotenv
from livekit import api

load_dotenv()


async def main() -> None:
    parser = argparse.ArgumentParser(description="Trigger a Flora outbound call.")
    parser.add_argument(
        "--to",
        required=True,
        help="Phone number to call — must include country code (e.g. +919876543210)",
    )
    parser.add_argument(
        "--reason",
        default="follow-up from Flora",
        help="Why Rosie is calling (injected into her greeting prompt)",
    )
    args = parser.parse_args()

    phone_number = args.to.strip()
    if not phone_number.startswith("+"):
        print("ERROR: Phone number must start with '+' and include country code.")
        print("       Example: +919876543210 for India")
        return

    lk_url    = os.getenv("LIVEKIT_URL")
    lk_key    = os.getenv("LIVEKIT_API_KEY")
    lk_secret = os.getenv("LIVEKIT_API_SECRET")

    if not all([lk_url, lk_key, lk_secret]):
        print("ERROR: LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET not set in .env")
        return

    lk_api = api.LiveKitAPI(url=lk_url, api_key=lk_key, api_secret=lk_secret)

    # Unique room per call — keeps calls isolated
    room_name = f"flora-call-{phone_number.replace('+', '')}-{random.randint(1000, 9999)}"
    metadata  = json.dumps({
        "phone_number": phone_number,
        "call_reason":  args.reason,
    })

    print(f"\nInitiating outbound call ...")
    print(f"  To:     {phone_number}")
    print(f"  Reason: {args.reason}")
    print(f"  Room:   {room_name}\n")

    try:
        dispatch = await lk_api.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(
                agent_name="outbound-caller",   # must match WorkerOptions agent_name in agent.py
                room=room_name,
                metadata=metadata,
            )
        )
        print(f"Call dispatched successfully!")
        print(f"  Dispatch ID: {dispatch.id}")
        print(f"  Rosie will now call {phone_number}.")
    except Exception as exc:
        print(f"Failed to dispatch call: {exc}")
    finally:
        await lk_api.aclose()


if __name__ == "__main__":
    asyncio.run(main())

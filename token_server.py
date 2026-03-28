"""
Tiny HTTP server that serves the test page and issues LiveKit tokens.
Run:  python token_server.py
Then open:  http://localhost:8099
"""

import json
import os
import uuid
from http.server import HTTPServer, SimpleHTTPRequestHandler

from dotenv import load_dotenv
from livekit import api

load_dotenv()


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/token":
            room_name = f"call-{uuid.uuid4().hex[:8]}"
            token = (
                api.AccessToken(
                    os.getenv("LIVEKIT_API_KEY"),
                    os.getenv("LIVEKIT_API_SECRET"),
                )
                .with_identity("test-caller")
                .with_name("Test Caller")
                .with_grants(
                    api.VideoGrants(
                        room_join=True,
                        room=room_name,
                        room_create=True,
                        agent=False,
                    )
                )
                .with_room_config(
                    api.RoomConfiguration(
                        agents=[
                            api.RoomAgentDispatch(
                                agent_name="",
                                metadata="",
                            )
                        ],
                    )
                )
                .to_jwt()
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({"token": token, "url": os.getenv("LIVEKIT_URL")}).encode())
        elif self.path == "/" or self.path == "":
            self.path = "/test_call.html"
            return super().do_GET()
        else:
            return super().do_GET()


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", 8099), Handler)
    print("Token server running at http://localhost:8099")
    print("Open that URL in your browser to test the agent!")
    server.serve_forever()

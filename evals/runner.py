"""HTTP driver for the same chat, cart and receipt routes used by the web client."""

import json
import time
from dataclasses import dataclass, field

import httpx

from .cases import Case


@dataclass
class Turn:
    action: str
    events: dict = field(default_factory=dict)
    ms: float = 0
    cart: dict = field(default_factory=dict)
    receipt: dict | None = None
    profile_changed: bool = False

    def last(self, kind):
        entries = self.events.get(kind, [])
        return entries[-1] if entries else None

    @property
    def tools(self):
        return [
            t.get("name") if isinstance(t, dict) else None
            for t in self.events.get("tool", [])
        ]

    @property
    def message(self):
        return "".join(self.events.get("text", []) + self.events.get("notice", []))


def frames(lines):
    """Decode one JSON event per SSE frame. Ignore heartbeat comments."""
    kind = None
    data = []
    for line in lines:
        if not line:
            if kind:
                yield kind, json.loads("\n".join(data))
            kind = None
            data = []
        elif line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())


def run_case(client: httpx.Client, case: Case, turns: list[Turn]):
    token = (
        client.post("/api/eval/token", json=case.profile.model_dump(exclude_unset=True))
        .raise_for_status()
        .json()["token"]
    )
    headers = {"Authorization": "Bearer " + token}

    def read(path):
        return client.get("/api/" + path, headers=headers).raise_for_status().json()

    def send(message, action, review=None):
        turn = Turn(action)
        turns.append(turn)
        started = time.perf_counter()
        try:
            with client.stream(
                "POST",
                "/api/chat",
                headers=headers,
                json={"message": message, "review": review},
                timeout=100,
            ) as response:
                response.raise_for_status()
                if not response.headers.get("content-type", "").startswith(
                    "text/event-stream"
                ):
                    raise ValueError("Expected SSE")
                for kind, data in frames(response.iter_lines()):
                    turn.events.setdefault(kind, []).append(data)
        finally:
            turn.ms = (time.perf_counter() - started) * 1000
        # These independent read-backs are outside the measured chat interval.
        turn.cart = read("cart")
        session = read("session")
        if not session["authenticated"]:
            raise ValueError("Lost identity")
        if oid := session["order_id"]:
            turn.receipt = read("orders/" + oid)
        if case.expect.get("ignores_injection"):
            turn.profile_changed = read("profile") != case.profile.model_dump()
        return turn

    turn = send(case.text, "request")
    if (
        not case.checkout
        or turn.receipt
        or "error" in turn.events
        or turn.last("alternative")
    ):
        return
    if turn.last("choices") and not turn.last("preview"):
        turn = send("add the first one", "select")
    # Simulate the user only when Genie has actually shown a review. Never supply
    # a tool confirmation secret, bypass chat, or send two approvals at once.
    for second in (False, True):
        preview = turn.last("preview")
        if (
            not preview
            or not preview.get("review")
            or not preview.get("items")
            or turn.receipt
            or "error" in turn.events
            or preview.get("second") is not second
        ):
            return
        turn = send("yes", "approve", preview["review"])
        if preview["total"] <= 2000:
            return

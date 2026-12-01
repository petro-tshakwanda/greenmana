"""Minimal FIPA-ACL style messaging with overhead and latency accounting.

Performatives follow FIPA ACL (inform, request, cfp, propose, refuse,
accept-proposal, reject-proposal). Message size is measured as the length of
the JSON encoding of the envelope + content, which is what a PADE/osBrain or
gRPC transport would actually carry (before compression).
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class ACLMessage:
    performative: str
    sender: str
    receiver: str
    conversation: str
    content: dict = field(default_factory=dict)

    def size_bytes(self) -> int:
        return len(json.dumps({"p": self.performative, "s": self.sender, "r": self.receiver,
                               "c": self.conversation, "x": self.content},
                              separators=(",", ":"), default=float))


class MessageBus:
    """Delivers messages synchronously (round based) and records overhead.

    `delay_fn(sender, receiver)` returns the one-way control-plane latency in ms
    (propagation along the shortest path + processing). For each round the bus
    keeps the max latency, which bounds how long a synchronous round takes.
    """

    def __init__(self, delay_fn=None, measure_bytes=True):
        self.delay_fn = delay_fn or (lambda s, r: 0.0)
        self.measure_bytes = measure_bytes
        self.inbox = defaultdict(list)
        self.reset_step()

    def reset_step(self):
        self.msgs = 0
        self.bytes = 0
        self.round_lat = []
        self._cur_round_max = 0.0
        self.by_perf = defaultdict(int)

    def send(self, msg: ACLMessage):
        self.msgs += 1
        self.by_perf[msg.performative] += 1
        if self.measure_bytes:
            self.bytes += msg.size_bytes()
        self._cur_round_max = max(self._cur_round_max, self.delay_fn(msg.sender, msg.receiver))
        self.inbox[msg.receiver].append(msg)

    def end_round(self):
        self.round_lat.append(self._cur_round_max)
        self._cur_round_max = 0.0

    def collect(self, receiver):
        msgs = self.inbox.pop(receiver, [])
        return msgs

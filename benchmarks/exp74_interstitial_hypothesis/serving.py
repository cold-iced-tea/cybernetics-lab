"""Serial Exp 74 Agent over the bounded broker's private llama.cpp connection."""
import http.client
import json
import math
import time

from . import run_exp74 as exp


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


class Agent:
    def __init__(self, broker, lease, rate, journal):
        self.broker, self.lease = broker, lease
        self.rate, self.journal = rate, journal
        self.pending = None

    def post(self, path, payload):
        sock = self.broker.connect(self.lease, timeout=120)
        conn = http.client.HTTPConnection("localhost")
        conn.sock = sock
        try:
            conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                check(response.status == 200, "serving HTTP error")
                raw = response.read(1_048_577)
                check(len(raw) <= 1_048_576, "oversize response")
            self.broker._time_left(self.lease)
            with self.broker.lock:
                self.broker.last_proxy = time.monotonic()
            return json.loads(raw)
        finally:
            conn.close()
            self.broker.unregister(self.lease, sock)

    def tokenize(self, request):
        self.pending = None
        detail = dict(hop=request.hop, repair=request.rejected is not None,
                      request_digest=exp._digest(request.messages))
        try:
            rendered = self.post("/apply-template", {"messages": request.messages})["prompt"]
            check(isinstance(rendered, str) and rendered.strip(), "missing template")
            tokens = self.post("/tokenize", dict(content=rendered, add_special=True,
                                                 parse_special=True))["tokens"]
            check(isinstance(tokens, list) and tokens and all(type(t) is int for t in tokens),
                  "bad token count")
            count = len(tokens)
        except Exception as error:
            self.journal(dict(detail, failure="context_tokenizer_error", cu_micros=None))
            raise ValueError("context tokenizer error") from error
        detail["context_prompt_tokens"] = count
        if count + exp.DECODING["max_completion_tokens"] > exp.DECODING["max_context_tokens"]:
            self.journal(dict(detail, failure="context_fit_error", cu_micros=0))
        else:
            self.pending = (request, detail)
        return count

    def __call__(self, request):
        check(self.pending and self.pending[0] is request, "missing context check")
        _, detail = self.pending
        self.pending = None
        decode = request.decoding
        decode.pop("max_context_tokens")
        decode["max_tokens"] = decode.pop("max_completion_tokens")
        self.journal(dict(detail, state="dispatch"))
        start = time.monotonic()
        try:
            doc = self.post("/v1/chat/completions", dict(model=self.lease.model,
                            messages=request.messages, stream=False, **decode))
            elapsed = time.monotonic() - start
            usage = doc["usage"]
            choice, = doc["choices"]
            finish = choice["finish_reason"]
            receipt = exp.ServingReceipt(
                choice["message"]["content"], usage.get("prompt_tokens"), usage.get("completion_tokens"),
                (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                round(elapsed * 1000), math.ceil(elapsed * self.rate * 1_000_000 / 3600),
                finish_reason=finish, failure="truncation_error" if doc.get("truncated") else None)
        except Exception as error:
            receipt = exp.ServingReceipt(None, None, None, None,
                round((time.monotonic() - start) * 1000), None,
                "timeout" if isinstance(error, TimeoutError) else "transport_error")
        self.journal(dict(detail, state="received", receipt=exp.asdict(receipt)))
        return receipt

#!/usr/bin/env python3
"""A stand-in for one vLLM replica, so that lab.py runs without a GPU, vLLM or a model.

It takes the vLLM options that lab.py uses, answers /health, and streams a made-up answer. Like the replicas in the
near-full-load runs, it runs --max-num-seqs requests at once and lets the others wait. With --max-num-queued-reqs it
refuses new requests with a 503 above that many running or waiting.

It is good for testing the gateway in front of it. It says nothing about vLLM. Uses only the standard library.
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

p = argparse.ArgumentParser()
p.add_argument("command", choices=("serve",))
p.add_argument("model")
p.add_argument("--served-model-name", default="m")
p.add_argument("--host", default="127.0.0.1")
p.add_argument("--port", type=int, required=True)
p.add_argument("--max-num-seqs", type=int, default=256)
p.add_argument("--max-num-queued-reqs", type=int)
p.add_argument("--token-seconds", type=float, default=0.035)
a, _ = p.parse_known_args()  # the other vLLM options mean nothing here

slots = threading.Semaphore(a.max_num_seqs)
lock = threading.Lock()
here = 0  # requests running or waiting


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404, {})

    def do_POST(self):
        global here
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with lock:
            full = a.max_num_queued_reqs is not None and here >= a.max_num_queued_reqs
            here += not full
        if full:
            self.reply(503, {"error": {"message": "too many requests are waiting", "type": "ServiceUnavailableError", "code": 503}})
            return
        try:
            with slots:
                self.stream(body.get("max_tokens") or 20)
        except (BrokenPipeError, ConnectionResetError):  # the client went away
            pass
        finally:
            with lock:
                here -= 1

    def stream(self, tokens):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()  # HTTP/1.0, so the end of the connection is the end of the answer
        started = time.monotonic()
        for n in range(1, tokens + 1):
            time.sleep(max(0, started + n * a.token_seconds - time.monotonic()))
            self.event({"delta": {"role": "assistant", "content": f"{n}\n"}, "finish_reason": "length" if n == tokens else None})
        self.wfile.write(b"data: [DONE]\n\n")

    def event(self, choice):
        chunk = {"id": "standin", "object": "chat.completion.chunk", "created": int(time.time()), "model": a.served_model_name,
                 "choices": [{"index": 0, **choice}]}
        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


if __name__ == "__main__":
    Server((a.host, a.port), Handler).serve_forever()

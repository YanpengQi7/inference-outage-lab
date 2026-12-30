#!/usr/bin/env python3
"""A stand-in for one vLLM replica, so that lab.py runs without a GPU, vLLM or a model.

It takes the vLLM options that lab.py uses, answers /health, and streams a made-up answer. Like vLLM it has two processes:
an API server, and an "EngineCore" that makes the tokens. The API server sends status 200 before the first token exists, so a
frozen engine looks the way it did in the recordings of real servers: /health says 200, and a request gets a 200 and no tokens.

/health_generate asks the engine for one token first, so it gets no answer when the engine is frozen.

It runs --max-num-seqs requests at once and lets the others wait. With --max-num-queued-reqs it refuses new requests with a
503 above that many running or waiting.

It is good for testing the gateway in front of it. It says nothing about vLLM. Uses only the standard library.
"""
import argparse
import json
import os
import re
import select
import socket
import socketserver
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Copy for the stall tests. Differences from the original: /render answers 200 with token ids, digits are separate tokens,
# --token-seconds, --prefill-seconds, --slow-file (while this file exists, everything takes --slow-factor times as long), and
# requests without "stream" are logged and cancelled like the others.


def engine(slots, token_seconds, prefill_seconds, slow_file, slow_factor):
    """Answers a connection that sends a number with one byte per token."""
    free = threading.Semaphore(slots)

    class Request(socketserver.StreamRequestHandler):
        def handle(self):
            tokens = int(self.rfile.readline())
            with free:
                due = time.monotonic()
                try:
                    for n in range(tokens):
                        step = token_seconds + (prefill_seconds if n == 0 else 0)
                        due += step * (slow_factor if slow_file and os.path.exists(slow_file) else 1)
                        time.sleep(max(0, due - time.monotonic()))
                        self.wfile.write(b".")
                except OSError:  # the API server gave up on this request
                    pass

    class Engine(socketserver.ThreadingTCPServer):
        daemon_threads = True
        request_queue_size = 2048

    server = Engine(("127.0.0.1", 0), Request)
    print(server.server_address[1], flush=True)
    server.serve_forever()


def api(a):
    core = subprocess.Popen([sys.executable, __file__, "EngineCore", str(a.max_num_seqs), str(a.token_seconds),
                             str(a.prefill_seconds), a.slow_file, str(a.slow_factor)], stdout=subprocess.PIPE, text=True)
    engine_port = int(core.stdout.readline())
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

        def client_left(self):
            return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)

        def generate(self, tokens):
            """Give the number of new tokens each time some are there. Like vLLM, wait for the engine as long as the client does."""
            while True:
                try:  # a frozen engine accepts no more connections once its queue is full (128 on macOS)
                    core_socket = socket.create_connection(("127.0.0.1", engine_port), timeout=1)
                    break
                except OSError:
                    if self.client_left():
                        raise
            with core_socket:
                core_socket.settimeout(None)
                core_socket.sendall(f"{tokens}\n".encode())
                while True:
                    if core_socket in select.select([core_socket, self.connection], [], [])[0]:
                        data = core_socket.recv(64)
                        if not data:
                            return
                        yield len(data)
                    elif self.client_left():
                        raise ConnectionAbortedError

        def do_GET(self):
            if self.path == "/health_generate":
                sum(self.generate(1))
            if self.path == "/v1/models":
                self.reply(200, {"object": "list", "data": [{"id": a.served_model_name, "object": "model"}]})
            else:
                self.reply(200 if self.path in ("/health", "/health_generate") else 404, {})

        def do_POST(self):
            nonlocal here
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/tokenize" or self.path.endswith("/render"):  # vllm-router asks before it picks a replica
                words = " ".join(str(m["content"]) for m in body.get("messages", [])) or str(body.get("prompt"))
                tokens = [zlib.crc32(w.encode()) % 100_000 for w in re.findall(r"\d|[^\d\s]+", words)]
                if self.path.endswith("/render"):
                    return self.reply(200, {"token_ids": tokens})
                return self.reply(200, {"count": len(tokens), "max_model_len": 2048, "tokens": tokens})
            if self.path == "/v1/completions" and not body.get("stream"):  # the idle worker canary of vllm-router sends these
                print(f"{time.time():.3f} canary", flush=True)
                try:
                    n = sum(self.generate(body.get("max_tokens") or 1))
                    self.reply(200, {"id": "standin", "object": "text_completion", "created": int(time.time()),
                                     "model": a.served_model_name, "choices": [{"index": 0, "text": "1", "finish_reason": "length"}],
                                     "usage": {"prompt_tokens": 1, "completion_tokens": n, "total_tokens": n + 1}})
                except OSError:
                    pass
                return
            if self.path != "/v1/chat/completions":
                return self.reply(404, {"detail": "Not Found"})
            print(f"{time.time():.3f} request", flush=True)
            with lock:
                full = a.max_num_queued_reqs is not None and here >= a.max_num_queued_reqs
                here += not full
            if full:
                self.reply(503, {"error": {"message": "too many requests are waiting", "type": "ServiceUnavailableError",
                                           "code": 503}})
                return
            try:
                if body.get("stream"):
                    self.stream(body.get("max_tokens") or 20)
                else:
                    sum(self.generate(body.get("max_tokens") or 20))
                    self.reply(200, {"id": "standin", "object": "chat.completion", "created": int(time.time()),
                                     "model": a.served_model_name, "choices": [{"index": 0, "finish_reason": "length",
                                                                                "message": {"role": "assistant", "content": "1"}}]})
            except OSError:  # the client went away
                pass
            finally:
                with lock:
                    here -= 1

        def stream(self, tokens):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()  # HTTP/1.0, so the end of the connection is the end of the answer
            n = 0
            for new in self.generate(tokens):
                for _ in range(new):
                    n += 1
                    self.event({"delta": {"role": "assistant", "content": f"{n}\n"},
                                "finish_reason": "length" if n == tokens else None})
            self.wfile.write(b"data: [DONE]\n\n")

        def event(self, choice):
            chunk = {"id": "standin", "object": "chat.completion.chunk", "created": int(time.time()),
                     "model": a.served_model_name, "choices": [{"index": 0, **choice}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 2048

    Server((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    if sys.argv[1:2] == ["EngineCore"]:
        engine(int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), sys.argv[5], float(sys.argv[6]))
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=("serve",))
    p.add_argument("model")
    p.add_argument("--served-model-name", default="m")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--max-num-seqs", type=int, default=256)
    p.add_argument("--max-num-queued-reqs", type=int)
    p.add_argument("--token-seconds", type=float, default=0.035)
    p.add_argument("--prefill-seconds", type=float, default=0)
    p.add_argument("--slow-file", default="")
    p.add_argument("--slow-factor", type=float, default=10)
    api(p.parse_known_args()[0])  # the other vLLM options mean nothing here

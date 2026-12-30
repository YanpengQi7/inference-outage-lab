"""Send streaming chat requests at a fixed rate and record what each client saw.

python load.py --url http://127.0.0.1:4000 --rate 4 --seconds 60 --out run.jsonl
Uses only the standard library.
"""
import argparse
import http.client
import json
import os
import threading
import time
import urllib.parse


def one(url, key, model, max_tokens, timeout, started, n, prompt_words=0, system_words=0, stream=True):
    u = urllib.parse.urlparse(url)
    row = {"n": n, "sent": round(time.time() - started, 3), "status": 0, "tokens": 0, "ttft": None, "max_gap": 0.0}
    t0 = last = time.time()
    finish = None
    done = False
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    try:
        body = {
            "model": model, "stream": stream, "max_tokens": max_tokens, "ignore_eos": True,
            "messages": [*([{"role": "system", "content": "word " * system_words}] if system_words else []),
                         {"role": "user", "content": f"Request {n}. " + "word " * prompt_words + "Count up from 1, one number per line."}],
        }
        conn.request("POST", "/v1/chat/completions", json.dumps(body),
                     {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        r = conn.getresponse()
        row["status"] = r.status
        if r.status != 200:
            row["error"] = r.read(300).decode(errors="replace")
        if r.status == 200 and not stream:  # the whole answer is the first thing the user sees
            finish = json.loads(r.read())["choices"][0]["finish_reason"]
            row["ttft"], row["tokens"], done = round(time.time() - t0, 3), 1, True
        for raw in r if r.status == 200 and stream else ():
            line = raw.decode().strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                break
            event = json.loads(data)
            if "error" in event:
                row["error"] = json.dumps(event["error"])[:300]
                break
            choice = (event.get("choices") or [{}])[0]
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                now = time.time()
                if row["ttft"] is None:
                    row["ttft"] = round(now - t0, 3)
                else:
                    row["max_gap"] = round(max(row["max_gap"], now - last), 3)
                last = now
                row["tokens"] += 1
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        conn.close()
    row["seconds"] = round(time.time() - t0, 3)
    # "cut" is a stream that started and then ended without a finish reason: the user saw half an answer.
    # An answer without a token is a failure, even if the gateway ends it as if all was well.
    if finish and done and row["tokens"] and "error" not in row:
        row["result"] = "ok"
    elif row["tokens"]:
        row["result"] = "cut"
    else:
        row["result"] = "failed"
    return row


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--key", default="none")
    p.add_argument("--model", default="m")
    p.add_argument("--rate", type=float, default=4)
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--max-tokens", type=int, default=100)
    p.add_argument("--prompt-words", type=int, default=0, help="make every prompt longer by this many words")
    p.add_argument("--system-words", type=int, default=0, help="start every prompt with the same system prompt of this many words")
    p.add_argument("--timeout", type=float, default=30)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    rows, lock, threads = [], threading.Lock(), []
    started = time.time()

    def run(n):
        row = one(a.url, a.key, a.model, a.max_tokens, a.timeout, started, n, a.prompt_words, a.system_words)
        with lock:
            rows.append(row)

    # Open loop: requests keep arriving on schedule even when the server is slow, like real users.
    for n in range(int(a.rate * a.seconds)):
        time.sleep(max(0, started + n / a.rate - time.time()))
        t = threading.Thread(target=run, args=(n,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    with open(a.out, "w") as f:
        # not the key, and not the folder: both can be private
        settings = {k: v for k, v in vars(a).items() if k != "key"}
        f.write(json.dumps({"started": started, **settings, "out": os.path.basename(a.out)}) + "\n")
        for row in sorted(rows, key=lambda r: r["n"]):
            f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()

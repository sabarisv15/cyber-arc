"""Minimal OpenAI-compatible chat-completions server for plugin E2E tests.

First turn: asks for the `shell` tool with the command in $FAKE_SHELL_COMMAND.
Later turns: answers with the tool output it received, so the test can see what the model sees.
Every request body is appended to requests.jsonl.
"""
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = os.environ.get("FAKE_LLM_LOG", "/tmp/e2e/requests.jsonl")

def chunk(delta, finish=None):
    return {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "created": int(time.time()), "model": "fake",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "google/gemma-4-31B-it", "object": "model"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        req = json.loads(raw or b"{}")
        with open(LOG, "a") as f: f.write(json.dumps(req) + "\n")
        msgs = req.get("messages", [])
        last_user = max([i for i, m in enumerate(msgs) if m.get("role") == "user"] or [0])
        tool_msgs = [m for m in msgs[last_user:] if m.get("role") == "tool"]
        tools = [t["function"]["name"] for t in req.get("tools", []) if t.get("type") == "function"]
        if not tools:  # title generation and other tool-less helper calls
            chunks = [chunk({"role": "assistant", "content": "E2E"}), chunk({}, "stop")]
        elif not tool_msgs:
            name = os.environ.get("FAKE_TOOL") or ("shell" if "shell" in tools else "bash")
            args = os.environ.get("FAKE_ARGS") or json.dumps({"command": os.environ["FAKE_SHELL_COMMAND"]})
            chunks = [chunk({"role": "assistant", "content": None, "tool_calls": [{"index": 0, "id": "call_e2e_1", "type": "function", "function": {"name": name, "arguments": args}}]}),
                      chunk({}, "tool_calls")]
        else:
            content = tool_msgs[-1].get("content")
            text = content if isinstance(content, str) else json.dumps(content)
            chunks = [chunk({"role": "assistant", "content": "TOOL-RESULT-BEGIN\n" + text + "\nTOOL-RESULT-END"}), chunk({}, "stop")]
        if req.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Connection", "close"); self.end_headers()
            for c in chunks: self.wfile.write(b"data: " + json.dumps(c).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush(); self.close_connection = True
        else:
            d = chunks[0]["choices"][0]["delta"]
            body = json.dumps({"id": "x", "object": "chat.completion", "model": "fake", "choices": [{"index": 0, "message": d, "finish_reason": chunks[-1]["choices"][0]["finish_reason"]}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()

"""The model client's live path, against a stand-in server on this machine.

Every other test uses the mock, which never opens a connection, so this is
the only place the streamed reply is read.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from spotlight import llm


def event(**delta) -> str:
    return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": None}]}) + "\n\n"


def end(reason: str = "stop") -> str:
    return "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": reason}]}) + "\n\ndata: [DONE]\n\n"


@pytest.fixture()
def server(monkeypatch):
    """`replies` is what the server will answer, in order, as (status, body);
    `asked` is what it was sent."""
    replies, asked = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append({"body": json.loads(self.rfile.read(int(self.headers["Content-Length"]))), "key": self.headers["Authorization"]})
            status, body = replies.pop(0)
            self.send_response(status)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("SPOTLIGHT_LLM_BASE_URL", f"http://127.0.0.1:{httpd.server_port}/v1/")
    monkeypatch.setenv("SPOTLIGHT_LLM_API_KEY", "a-key")
    monkeypatch.setattr(llm, "RETRY_WAIT", 0)
    yield replies, asked
    httpd.shutdown()
    httpd.server_close()


def test_the_answer_is_what_the_model_wrote_without_its_thinking(server):
    replies, asked = server
    usage = 'data: {"choices": [], "usage": {"completion_tokens": 9}}\n\n'
    replies.append((200, event(role="assistant") + event(reasoning="Let me think about ZEBRA.") + usage + event(content='{"ok": ') + ": keep-alive\n\n" + event(content="true}") + end()))
    assert llm.chat("be brief", "say ok") == '{"ok": true}'
    sent = asked[0]["body"]
    assert sent["stream"] is True and sent["model"] == "GLM-5.3-thinking-high" and sent["max_tokens"] == llm.MAX_TOKENS
    assert [m["role"] for m in sent["messages"]] == ["system", "user"] and asked[0]["key"] == "Bearer a-key"


def test_a_reply_that_ran_out_of_room_or_was_cut_off_is_an_error_not_half_an_answer(server):
    replies, _ = server
    replies.append((200, event(content='{"finding": "half a sen') + end("length")))
    with pytest.raises(RuntimeError, match="ran out of room"):
        llm.chat("s", "u")
    replies.append((200, event(content='{"finding": "half a sen')))  # the connection closed before the model finished
    with pytest.raises(RuntimeError, match="cut off"):
        llm.chat("s", "u")
    replies.append((200, event(content="one") + 'data: {"error": {"code": "replica_unavailable"}}\n\n'))
    with pytest.raises(RuntimeError, match="stopped part way"):
        llm.chat("s", "u")
    replies.append((200, "data: this is not JSON\n\n"))
    with pytest.raises(RuntimeError, match="not in the expected shape"):
        llm.chat("s", "u")


def test_a_busy_server_is_asked_once_more_and_a_refusal_is_not(server):
    replies, asked = server
    replies += [(503, '{"error": {"code": "queue_timeout"}}'), (200, event(content="after waiting") + end())]
    assert llm.chat("s", "u") == "after waiting" and len(asked) == 2
    replies += [(429, "{}"), (429, "{}")]
    with pytest.raises(RuntimeError, match="answered 429"):
        llm.chat("s", "u")
    assert len(asked) == 4
    replies += [(413, "{}"), (200, event(content="never asked for") + end())]
    with pytest.raises(RuntimeError, match="answered 413"):
        llm.chat("s", "u")
    assert len(asked) == 5 and len(replies) == 1


def test_the_timeout_is_for_the_whole_call(server, monkeypatch):
    replies, asked = server
    monkeypatch.setenv("SPOTLIGHT_LLM_TIMEOUT", "0")
    with pytest.raises(RuntimeError, match="took too long"):
        llm.chat("s", "u")
    assert asked == []


def test_a_server_that_is_not_there_is_said_plainly(monkeypatch):
    monkeypatch.setenv("SPOTLIGHT_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    with pytest.raises(RuntimeError, match="could not be reached"):
        llm.chat("s", "u")


def test_a_listener_hears_how_far_the_call_has_got(server):
    replies, _ = server
    replies.append((200, event(reasoning="12345") + event(reasoning="678") + event(content="ab") + event(content="cde") + end()))
    heard = []
    llm.listener.tell = lambda stage, count=0: heard.append((stage, count))
    try:
        assert llm.chat("s", "u") == "abcde"
    finally:
        llm.listener.tell = None
    assert heard[0] == ("queued", 0) and ("thinking", 8) in heard and heard[-1] == ("writing", 5)

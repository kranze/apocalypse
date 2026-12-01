"""Kanal-Prototyp (#80): Node-Kanal-Server mit Fake-Sitzung (MCP-Client per stdio) und ChannelClient.

Keine echte Claude-Sitzung, keine API-Aufrufe. Der Node-Server wird als Unterprozess gestartet; der Test
spielt die Claude-Code-Seite (initialize, tools/list, Notification lesen, tools/call reply).
"""
import json
import queue
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from app.llm.channel import ChannelClient, ChannelError, ChannelTimeout

CHAN = Path(__file__).resolve().parent.parent / "tools" / "channel"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(
    NODE is None or not (CHAN / "node_modules").exists(), reason="node oder npm install fehlt")

PLAN_TOOL = {"name": "submit_plan", "description": "Plan",
             "input_schema": {"type": "object", "required": ["understanding", "steps"],
                              "properties": {"understanding": {"type": "string"},
                                             "steps": {"type": "array", "items": {
                                                 "type": "object", "required": ["prim"],
                                                 "properties": {"prim": {"type": "string",
                                                                         "enum": ["goto", "take"]}}}}}}}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeSession:
    """Spielt Claude Code: MCP-Client ueber stdio zum Kanal-Server."""

    def __init__(self, env_extra=None):
        import os
        self.port = _free_port()
        env = dict(os.environ, CHANNEL_PORT=str(self.port), **(env_extra or {}))
        self.proc = subprocess.Popen([NODE, "server.mjs"], cwd=CHAN, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding="utf-8")
        self.q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self._id = 0
        init = self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "fake-claude", "version": "0"}})
        self.init = init
        self.notify("notifications/initialized")
        self.url = f"http://127.0.0.1:{self.port}"
        for _ in range(100):   # HTTP bereit?
            try:
                urllib.request.urlopen(self.url + "/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.05)

    def _pump(self):
        for line in self.proc.stdout:
            line = line.strip()
            if line:
                self.q.put(json.loads(line))

    def _send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    def call(self, method, params, timeout=10):
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            m = self.q.get(timeout=timeout)
            if m.get("id") == rid:
                return m
            self.q.put(m) if "id" not in m and m.get("method") != "notifications/claude/channel" else None

    def next_channel(self, timeout=10):
        while True:
            m = self.q.get(timeout=timeout)
            if m.get("method") == "notifications/claude/channel":
                return m["params"]

    def reply(self, **args):
        r = self.call("tools/call", {"name": "reply", "arguments": args})
        return r["result"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


@pytest.fixture
def sess():
    s = FakeSession()
    yield s
    s.close()


def _post_async(url, payload):
    out = {}

    def run():
        req = urllib.request.Request(url + "/request", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out["status"], out["body"] = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            out["status"], out["body"] = e.code, json.loads(e.read())

    t = threading.Thread(target=run)
    t.start()
    return t, out


@needs_node
def test_protocol_capability_instructions_and_tool(sess):
    caps = sess.init["result"]["capabilities"]
    assert caps["experimental"]["claude/channel"] == {}
    assert "tools" in caps
    assert "reply" in sess.init["result"]["instructions"]
    tools = sess.call("tools/list", {})["result"]["tools"]
    assert [t["name"] for t in tools] == ["reply"]
    health = json.loads(urllib.request.urlopen(sess.url + "/health").read())
    assert health["session_connected"] is True and health["pending"] == 0


@needs_node
def test_request_notification_reply_response(sess):
    t, out = _post_async(sess.url, {"id": "r1", "system": [{"type": "text", "text": "Du planst."}],
                                    "messages": [{"role": "user", "content": "geh zur Tuer"}],
                                    "tools": [PLAN_TOOL], "tool_choice": {"type": "auto"}, "max_tokens": 100})
    note = sess.next_channel()
    assert note["meta"]["request_id"] == "r1" and note["meta"]["kind"] == "tool"
    assert all(k.replace("_", "").isalnum() for k in note["meta"])      # nur Buchstaben/Ziffern/_
    assert "Du planst." in note["content"] and "geh zur Tuer" in note["content"]
    assert "submit_plan" in note["content"]
    res = sess.reply(id="r1", tool_name="submit_plan",
                     input={"understanding": "Tuer", "steps": [{"prim": "goto"}]})
    assert not res.get("isError")
    t.join(10)
    assert out["status"] == 200
    assert out["body"]["tool_name"] == "submit_plan"
    assert out["body"]["input"]["steps"][0]["prim"] == "goto"


@needs_node
def test_schema_error_is_returned_to_claude_and_can_be_corrected(sess):
    t, out = _post_async(sess.url, {"id": "r2", "messages": [{"role": "user", "content": "x"}],
                                    "tools": [PLAN_TOOL]})
    sess.next_channel()
    bad = sess.reply(id="r2", tool_name="submit_plan", input={"steps": [{"prim": "fly"}]})
    assert bad["isError"] is True
    msg = bad["content"][0]["text"]
    assert "understanding" in msg and "enum" in msg
    assert t.is_alive()                                      # HTTP wartet weiter
    unknown = sess.reply(id="r2", tool_name="nope", input={})
    assert unknown["isError"] is True
    ok = sess.reply(id="r2", tool_name="submit_plan", input={"understanding": "u", "steps": []})
    assert not ok.get("isError")
    t.join(10)
    assert out["status"] == 200
    h = json.loads(urllib.request.urlopen(sess.url + "/health").read())
    assert h["schema_errors"] == 1


@needs_node
def test_text_only_reply_and_tool_choice_enforced(sess):
    t, out = _post_async(sess.url, {"id": "r3", "messages": [{"role": "user", "content": "erzaehl"}]})
    sess.next_channel()
    assert sess.reply(id="r3")["isError"] is True            # leer
    sess.reply(id="r3", text="Der Wind weht.")
    t.join(10)
    assert out["body"]["text"] == "Der Wind weht." and out["body"]["tool_name"] is None
    t, out = _post_async(sess.url, {"id": "r4", "messages": [{"role": "user", "content": "x"}],
                                    "tools": [PLAN_TOOL], "tool_choice": {"type": "any"}})
    sess.next_channel()
    assert sess.reply(id="r4", text="nur Text")["isError"] is True
    sess.reply(id="r4", tool_name="submit_plan", input={"understanding": "u", "steps": []})
    t.join(10)
    assert out["status"] == 200


@needs_node
def test_timeout_and_late_reply(sess):
    t, out = _post_async(sess.url, {"id": "r5", "messages": [{"role": "user", "content": "x"}],
                                    "timeout_s": 0.4})
    sess.next_channel()
    t.join(10)
    assert out["status"] == 504 and out["body"]["error"] == "timeout"
    late = sess.reply(id="r5", text="zu spaet")
    assert late["isError"] is True
    h = json.loads(urllib.request.urlopen(sess.url + "/health").read())
    assert h["timeouts"] == 1 and h["pending"] == 0


@needs_node
def test_needs_clear_counter():
    s = FakeSession({"CHANNEL_CLEAR_AFTER": "2"})
    try:
        for i in range(2):
            t, _ = _post_async(s.url, {"id": f"c{i}", "messages": [{"role": "user", "content": "x"}]})
            s.next_channel()
            s.reply(id=f"c{i}", text="ok")
            t.join(10)
        h = json.loads(urllib.request.urlopen(s.url + "/health").read())
        assert h["since_clear"] == 2 and h["needs_clear"] is True
    finally:
        s.close()


@needs_node
def test_http_errors_without_session_and_bad_body():
    # Server ohne initialize-Handshake: keine Sitzung -> 503
    import os
    port = _free_port()
    p = subprocess.Popen([NODE, "server.mjs"], cwd=CHAN, env=dict(os.environ, CHANNEL_PORT=str(port)),
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.05)
        c = ChannelClient(url, timeout_s=5)
        with pytest.raises(ChannelError) as ei:
            c.messages.create(model="m", messages=[{"role": "user", "content": "x"}])
        assert ei.value.status_code == 503
        req = urllib.request.Request(url + "/request", data=b"{kaputt", method="POST")
        with pytest.raises(urllib.error.HTTPError) as he:
            urllib.request.urlopen(req)
        assert he.value.code == 400
    finally:
        p.stdin.close()
        p.kill()


@needs_node
def test_channel_client_end_to_end_with_followup_tool_loop(sess):
    client = ChannelClient(sess.url, timeout_s=20)
    got = {}

    def ask(key, **kw):
        try:
            got[key] = client.messages.create(**kw)
        except Exception as e:     # pragma: no cover
            got[key] = e

    t = threading.Thread(target=ask, args=("a",), kwargs=dict(
        model="x", max_tokens=300, system=[{"type": "text", "text": "S", "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": "plane"}], tools=[PLAN_TOOL], tool_choice={"type": "auto"},
        output_config={"effort": "medium"}))
    t.start()
    n = sess.next_channel()
    sess.reply(id=n["meta"]["request_id"], tool_name="submit_plan", input={"understanding": "u", "steps": []})
    t.join(10)
    r1 = got["a"]
    assert r1.stop_reason == "tool_use" and r1.content[0].type == "tool_use"
    assert r1.content[0].name == "submit_plan" and r1.content[0].input == {"understanding": "u", "steps": []}
    assert r1.usage.input_tokens > 0 and r1.usage.output_tokens > 0
    assert r1.usage.cache_read_input_tokens == 0

    # Folgeanfrage: ganze Nachrichtenliste inkl. eigenem tool_use-Block und tool_result
    followup = [{"role": "user", "content": "plane"},
                {"role": "assistant", "content": r1.content},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": r1.content[0].id,
                                              "content": "abgelehnt: Schritt fehlt"}]}]
    t = threading.Thread(target=ask, args=("b",), kwargs=dict(model="x", messages=followup, tools=[PLAN_TOOL]))
    t.start()
    n = sess.next_channel()
    assert "abgelehnt: Schritt fehlt" in n["content"] and "submit_plan" in n["content"]
    sess.reply(id=n["meta"]["request_id"], text="Verstanden.")
    t.join(10)
    r2 = got["b"]
    assert r2.stop_reason == "end_turn" and r2.content[0].type == "text" and r2.content[0].text == "Verstanden."


@needs_node
def test_channel_client_timeout_raises(sess):
    client = ChannelClient(sess.url, timeout_s=0.5)
    with pytest.raises(ChannelTimeout):
        client.messages.create(model="x", messages=[{"role": "user", "content": "x"}])


def test_channel_client_unreachable_and_response_shape():
    c = ChannelClient("http://127.0.0.1:1", timeout_s=1)
    with pytest.raises(ChannelError):
        c.messages.create(model="x", messages=[{"role": "user", "content": "x"}])
    r = ChannelClient._to_response({"text": "hi", "tool_name": "t", "input": {"a": 1}}, "sys",
                                   [{"role": "user", "content": "q"}], [], "abc")
    assert [b.type for b in r.content] == ["text", "tool_use"]
    assert r.content[0].text == "hi" and r.content[1].input == {"a": 1}
    for attr in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        assert isinstance(getattr(r.usage, attr), int)
    assert r.stop_reason == "tool_use"


def test_get_planner_channel_wires_client_without_api_key():
    from proto.housesim.intent import ClaudePlanner, get_planner
    p = get_planner("channel")
    assert isinstance(p, ClaudePlanner) and isinstance(p.client, ChannelClient)

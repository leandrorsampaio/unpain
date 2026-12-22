"""The Model Context Protocol over stdin and stdout, for the tools in pipeline/assistant.py.

Written by hand because it is small: one JSON message per line, five methods, no dependency to pin
and bundle. It speaks two generations of the protocol. Since 2026-07-28 every request names its own
version in `_meta` and there is no handshake; clients before that open with `initialize`.

It opens no port. Whoever can start this program can already read the files it reads, so the
access setting is about what an *assistant* gets, not a lock against a person at this computer.
"""
import json
import sys
import traceback

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_META = "io.modelcontextprotocol/"
CACHE = {"ttlMs": 300000, "cacheScope": "private"}


class ProtocolError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.error = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data


class Server:
    def __init__(self, assistant, version):
        self.assistant = assistant
        self.info = {"name": "unpain", "title": "UnPAIN", "version": version}
        self.client = ""

    def _text(self, value):
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def call(self, params, client):
        name = params.get("name")
        if name not in self.assistant.TOOLS:
            raise ProtocolError(-32602, "Unknown tool: %s" % name)
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            raise ProtocolError(-32602, "arguments must be an object")
        failed = False
        try:
            answer = self.assistant.call(name, arguments, source=client)
        except self.assistant.ToolError as exc:
            answer, failed = str(exc), True
        except Exception as exc:                # noqa: BLE001 - one bad question must not end the server
            traceback.print_exc(file=sys.stderr)
            # The type and no more: a message can hold a path or a row of the ledger.
            answer, failed = ("UnPAIN could not answer (%s). Settings, Data, Data health check may show why."
                              % type(exc).__name__), True
        return {"content": [{"type": "text", "text": self._text(answer)}], "isError": failed}

    def answer(self, method, params):
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        version = meta.get(_META + "protocolVersion")
        modern = version is not None
        if modern and version != MODERN:
            raise ProtocolError(-32022, "Unsupported protocol version",
                                {"supported": [MODERN, *LEGACY], "requested": version})
        if (modern or method == "server/discover") and \
                not (modern and isinstance(meta.get(_META + "clientCapabilities"), dict)):
            raise ProtocolError(-32602, "_meta must hold %sprotocolVersion and %sclientCapabilities" % (_META, _META))
        client = meta.get(_META + "clientInfo") if modern else None
        client = str(client.get("title") or client.get("name") or "") if isinstance(client, dict) else self.client

        if method == "server/discover":
            result = dict(CACHE, supportedVersions=[MODERN, *LEGACY], capabilities={"tools": {}},
                          instructions=self.assistant.INSTRUCTIONS)
        elif method == "initialize" and not modern:
            asked = params.get("protocolVersion")
            info = params.get("clientInfo")
            if isinstance(info, dict):
                self.client = str(info.get("title") or info.get("name") or "")
            result = {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}},
                      "serverInfo": self.info, "instructions": self.assistant.INSTRUCTIONS}
        elif method == "ping" and not modern:
            result = {}
        elif method == "tools/list":
            result = dict(CACHE if modern else {}, tools=self.assistant.catalogue())
        elif method == "tools/call":
            result = self.call(params, client)
        else:
            raise ProtocolError(-32601, "Method not found: %s" % method)
        if modern:
            result.update(resultType="complete", _meta={_META + "serverInfo": self.info})
        return result

    def handle(self, message):
        """The reply to one message, or None for a notification (or a reply to us)."""
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            if isinstance(message, dict) and ("result" in message or "error" in message):
                return None
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if "id" not in message:
            return None
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        params = message.get("params")
        try:
            if params is not None and not isinstance(params, dict):
                raise ProtocolError(-32602, "params must be an object")
            reply["result"] = self.answer(message["method"], params or {})
        except ProtocolError as exc:
            reply["error"] = exc.error
        return reply

    def line(self, raw):
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if isinstance(message, list) and message:       # batches exist in 2025-03-26 only
            return [r for r in map(self.handle, message) if r is not None] or None
        return self.handle(message)


def serve(version="source"):
    """Answer until the client closes our input. Returns the exit code."""
    source, out = sys.stdin.buffer, sys.stdout.buffer
    # One stray print() in any module would corrupt the stream, so print() goes elsewhere.
    sys.stdout = sys.stderr
    from . import assistant, fx
    fx.stay_offline()
    server = Server(assistant, version)
    try:
        for raw in source:
            if not raw.strip():
                continue
            reply = server.line(raw)
            if reply is not None:
                out.write(json.dumps(reply, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
                out.flush()
    except (KeyboardInterrupt, BrokenPipeError):         # how a client says goodbye
        pass
    return 0

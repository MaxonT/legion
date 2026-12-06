"""A path-secret gate in front of local vLLM servers, for an HF Job exposed with --expose-public.

The jobs proxy drops `Authorization` (docs/open-models.md, "Keys and the jobs proxy"), so vLLM's
own --api-key cannot see a key. This gate takes it from the path instead:
`/<SECRET>/<name>/v1/models` (GET) and `/<SECRET>/<name>/v1/chat/completions` (POST) go to the
local server `<name>` (ROUTES); anything else (another path, vLLM's admin or metrics routes, no or
a wrong secret) is 404 with no detail. The secret is SHIM_SECRET (from the job's --secrets), new for every server start; the
spec's `inference.urls` is `https://<job>--8000.hf.jobs/<SECRET>/<name>/v1`, held in the run's
env only. Answers stream through (chunked), so SSE works. Standard library only.

    SHIM_SECRET=... SHIM_ROUTES=base=8001,sft=8002 python3 auth_shim.py   # listens on :8000
"""

import hmac
import http.client
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET = os.environ.pop("SHIM_SECRET", "")
if len(SECRET) < 32:
    sys.exit("auth_shim: SHIM_SECRET must be at least 32 characters")
ROUTES = dict(p.split("=", 1) for p in os.environ.get("SHIM_ROUTES", "base=8001").split(","))
PORT = int(os.environ.get("SHIM_PORT", "8000"))
# only the OpenAI routes legion calls: no vLLM admin, metrics, tokenize or load routes
ALLOWED = {("GET", "v1/models"), ("POST", "v1/chat/completions")}
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-authenticate", "host", "content-length"}


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # never log paths: they hold the secret
        sys.stderr.write(f"auth_shim: {self.command} {getattr(self, '_route', '-')} "
                         f"{str(args[1])[:3] if len(args) > 1 else ''}\n")

    def _deny(self):
        self._route = "denied"
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _forward(self):
        parts = self.path.split("/", 3)  # ['', secret, name, rest]
        if (len(parts) < 4 or not hmac.compare_digest(parts[1].encode(), SECRET.encode())
                or parts[2] not in ROUTES
                or (self.command, parts[3].split("?", 1)[0].rstrip("/")) not in ALLOWED):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            return self._deny()
        self._route = parts[2]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        conn = http.client.HTTPConnection("127.0.0.1", int(ROUTES[parts[2]]), timeout=1800)
        try:
            conn.request(self.command, "/" + parts[3], body=body, headers=headers)
            r = conn.getresponse()
        except OSError:
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            while chunk := r.read1(65536):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass
        finally:
            conn.close()

    do_GET = do_POST = _forward


if __name__ == "__main__":
    ThreadingHTTPServer.daemon_threads = True
    print(f"auth_shim: on :{PORT}, routes {sorted(ROUTES)}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Gate).serve_forever()

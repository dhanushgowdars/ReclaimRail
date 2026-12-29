"""The only way into the demo from this computer, and no way out of it.

The network of the demo has no way outside, so nothing in it can open a port for the browser. This
forwards a few fixed ports to fixed processes and nothing else. Two things are added on the way:

- The browser is told to load nothing from anywhere else. A page of the product would otherwise get
  Razorpay's real script.
- Every page shows SIMULATED. The product cannot know that this is no Razorpay, and says "Test
  Mode".

Usage: DEMO_DOORS="3000=web:3000,8000=api:8000" python -m demo.door [HOST]
"""

import os
import sys
import threading
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LARGEST = 1024 * 1024
ONLY_FROM_HERE = "default-src 'self' 'unsafe-inline' data: blob:; form-action 'self'"
LABEL = b"""<style>html::after{content:"SIMULATED. No real Razorpay, money or customer.";
position:fixed;z-index:2147483647;left:0;right:0;bottom:0;padding:6px;background:#8a1c1c;color:#fff;
font:700 14px/1.3 sans-serif;text-align:center;pointer-events:none}</style>"""
# These belong to one connection and not to the message.
NOT_PASSED_ON = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade"}


def door(target: str) -> type[BaseHTTPRequestHandler]:
    class Door(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            """No access log: the addresses of customers are secrets."""

        def forward(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > LARGEST:
                return self.send_error(413)
            body = self.rfile.read(length)
            connection = HTTPConnection(target, timeout=60)
            try:
                connection.putrequest(
                    self.command, self.path, skip_host=True, skip_accept_encoding=True
                )
                for name, value in self.headers.items():
                    # Without compression, because the label is added to the text of a page.
                    if name.lower() not in NOT_PASSED_ON | {"accept-encoding"}:
                        connection.putheader(name, value)
                connection.putheader("Content-Length", str(len(body)))
                connection.endheaders(body)
                answer = connection.getresponse()
                content = answer.read()
            except (OSError, HTTPException):
                return self.send_error(502, "This part of the demo does not answer")
            finally:
                connection.close()
            self.send_response_only(answer.status, answer.reason)
            for name, value in answer.getheaders():
                if name.lower() not in NOT_PASSED_ON:
                    self.send_header(name, value)
            self.send_header("Content-Security-Policy", ONLY_FROM_HERE)
            if self.command != "HEAD":
                if answer.getheader("Content-Type", "").startswith("text/html"):
                    content += LABEL
                self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return None

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = forward

    return Door


def main() -> None:
    host = (sys.argv[1:] or ["127.0.0.1"])[0]
    for each in os.environ["DEMO_DOORS"].split(","):
        port, _, target = each.strip().partition("=")
        server = ThreadingHTTPServer((host, int(port)), door(target))
        threading.Thread(target=server.serve_forever).start()
        print(f"{host}:{port} leads to {target}", flush=True)


if __name__ == "__main__":
    main()

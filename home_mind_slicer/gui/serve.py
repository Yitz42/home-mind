"""noVNC's pages and the VNC socket on port 6080 (websockify), plus /screen, which sizes the virtual screen.

Only requests that came through Home Assistant's ingress may reach the screen: the socket checks with
ingress_only.IngressOnly, and /screen checks the same header. The pages themselves hold nothing private.

    GET  /screen              {"w": 1920, "h": 1080}
    POST /screen?w=824&h=1700  switches the screen, answers the size in use"""
import json
import logging
import sys
from urllib.parse import parse_qs, urlsplit

from websockify import websocketproxy

sys.path.insert(0, "/gui")
import screen  # noqa: E402
from ingress_only import IngressOnly, from_ingress  # noqa: E402


class Handler(websocketproxy.ProxyRequestHandler):
    def _screen(self, change):
        if not from_ingress(self.headers):
            self.send_error(403, "Open the slicer from Home Assistant")
            return
        try:
            q = parse_qs(urlsplit(self.path).query)
            if change:
                size = screen.resize(q["w"][0], q["h"][0])
            else:
                size = screen.current()
            body = json.dumps({"w": size[0], "h": size[1]} if size else {"error": "no screen"}).encode()
            code = 200 if size else 503
        except (KeyError, ValueError, IndexError):
            body, code = json.dumps({"error": "w and h, as whole numbers"}).encode(), 400
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlsplit(self.path).path == "/screen":
            return self._screen(False)
        return super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path == "/screen":
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(min(n, 4096))
            return self._screen(True)
        self.send_error(405)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    websocketproxy.WebSocketProxy(RequestHandlerClass=Handler, listen_host="", listen_port=6080,
                                  target_host="localhost", target_port=5900, web="/opt/novnc-web", file_only=True,
                                  auth_plugin=IngressOnly()).start_server()


if __name__ == "__main__":
    main()

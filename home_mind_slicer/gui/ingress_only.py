"""websockify plugin: only connections that came through Home Assistant's ingress may reach the VNC screen.

The Supervisor's ingress proxy adds X-Ingress-Path to every request it forwards, websockets included. Other apps on
the internal network reach port 6080 directly, without it, and are turned away. The VNC server itself only listens
on localhost and has no password, so this is the gate."""
from websockify.auth_plugins import AuthenticationError


def from_ingress(headers):
    return (headers.get("X-Ingress-Path") or "").startswith("/api/hassio_ingress/")


class IngressOnly:
    def __init__(self, src=None):
        self.src = src

    def authenticate(self, headers, target_host, target_port):
        if not from_ingress(headers):
            raise AuthenticationError(response_code=403, response_msg="Open the slicer from Home Assistant")

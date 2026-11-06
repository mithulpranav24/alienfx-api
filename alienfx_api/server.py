"""Local REST API over the keyboard lighting controller.

Stdlib only. Binds to 127.0.0.1 by default, because this writes to hardware and
has no business being reachable from the network.
"""

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .controller import Controller, NoDeviceError
from .keymap import ColorError, format_color, parse_color

MAX_BODY = 1 << 20


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "alienfx-api/0.1"
    controller = None
    auth_token = None
    verbose = False

    # --- plumbing ---

    def log_message(self, fmt, *args):
        if self.verbose:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _reply(self, status, payload):
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ApiError(413, "request body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ApiError(400, "body is not valid JSON: %s" % exc)
        if not isinstance(data, dict):
            raise ApiError(400, "body must be a JSON object")
        return data

    def _check_auth(self):
        if not self.auth_token:
            return
        header = self.headers.get("Authorization", "")
        presented = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if presented != self.auth_token:
            raise ApiError(401, "missing or incorrect bearer token")

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        try:
            if route != "/health":
                self._check_auth()
            handler = ROUTES.get((method, route))
            if handler is None:
                allowed = sorted({m for (m, r) in ROUTES if r == route})
                if allowed:
                    raise ApiError(405, "%s not allowed on %s (try %s)"
                                   % (method, route, ", ".join(allowed)))
                raise ApiError(404, "no such endpoint: %s" % route)
            body = self._read_json() if method in ("POST", "PUT") else {}
            status, payload = handler(self, body, query)
            self._reply(status, payload)
        except ApiError as exc:
            self._reply(exc.status, {"ok": False, "error": exc.message})
        except (ColorError, ValueError) as exc:
            self._reply(400, {"ok": False, "error": str(exc)})
        except KeyError as exc:
            self._reply(404, {"ok": False, "error": "unknown key name: %s" % exc})
        except NoDeviceError as exc:
            self._reply(503, {"ok": False, "error": str(exc)})
        except OSError as exc:
            self._reply(503, {"ok": False, "error": "device write failed: %s" % exc})

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")


# --- endpoints ---

def _require(body, field):
    if field not in body:
        raise ApiError(400, "missing required field %r" % field)
    return body[field]


def _colors_from(body):
    """Pull a {key: colour} mapping out of 'keys', or build one from 'color'."""
    if "keys" in body:
        keys = body["keys"]
        if not isinstance(keys, dict):
            raise ApiError(400, "'keys' must be an object of {key: colour}")
        if not keys:
            raise ApiError(400, "'keys' is empty")
        return keys
    raise ApiError(400, "provide 'keys' as an object of {key name: colour}")


def ep_health(handler, body, query):
    return 200, {"ok": True, "service": "alienfx-api", "version": "0.1.0"}


def ep_device(handler, body, query):
    return 200, {"ok": True, "device": handler.controller.describe()}


def ep_state(handler, body, query):
    return 200, {"ok": True, "keys": handler.controller.snapshot()}


def ep_keys_list(handler, body, query):
    keymap = handler.controller.keymap
    return 200, {
        "ok": True,
        "verified": keymap.verified,
        "count": keymap.light_count,
        "grid": keymap.grid,
        "keys": {name: keymap.keys[name] for name in keymap.names()},
        "zones": keymap.zones,
        "aliases": keymap.aliases,
    }


def ep_zones(handler, body, query):
    items = body.get("zones")
    if not isinstance(items, dict) or not items:
        raise ApiError(400, "provide 'zones' as an object of {zone name: colour}")
    handler.controller.set_zones(items)
    return 200, {"ok": True, "set": len(items)}


def ep_set(handler, body, query):
    colors = _colors_from(body)
    handler.controller.set_keys(colors)
    return 200, {"ok": True, "set": len(colors)}


def ep_all(handler, body, query):
    rgb = parse_color(_require(body, "color"))
    handler.controller.set_all(rgb)
    return 200, {"ok": True, "color": format_color(rgb)}


def ep_off(handler, body, query):
    handler.controller.clear()
    return 200, {"ok": True}


def ep_refresh(handler, body, query):
    handler.controller.refresh()
    return 200, {"ok": True}


def ep_brightness(handler, body, query):
    value = _require(body, "value")
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, "'value' must be an integer 0-255")
    handler.controller.set_brightness(value)
    return 200, {"ok": True, "brightness": value}


def ep_effect(handler, body, query):
    effect = _require(body, "effect")
    tempo = int(body.get("tempo", 200))
    colors = [parse_color(c) for c in body.get("colors", [])]
    handler.controller.set_effect(effect, tempo, colors)
    return 200, {"ok": True, "effect": effect, "tempo": tempo,
                 "colors": [format_color(c) for c in colors]}


def ep_probe(handler, body, query):
    index = _require(body, "index")
    try:
        index = int(index)
    except (TypeError, ValueError):
        raise ApiError(400, "'index' must be an integer")
    color = parse_color(body.get("color", "white"))
    rest = parse_color(body.get("rest", "off"))
    handler.controller.probe(index, color, rest)
    name = handler.controller.keymap.index_to_name.get(index)
    return 200, {"ok": True, "index": index, "expected_key": name,
                 "color": format_color(color)}


ROUTES = {
    ("GET", "/health"): ep_health,
    ("GET", "/device"): ep_device,
    ("GET", "/state"): ep_state,
    ("GET", "/keys"): ep_keys_list,
    ("POST", "/set"): ep_set,
    ("POST", "/all"): ep_all,
    ("POST", "/off"): ep_off,
    ("POST", "/refresh"): ep_refresh,
    ("POST", "/brightness"): ep_brightness,
    ("POST", "/effect"): ep_effect,
    ("POST", "/probe"): ep_probe,
    ("POST", "/zones"): ep_zones,
}


def build_server(host="127.0.0.1", port=8787, token=None, keymap=None,
                 verbose=False, controller=None):
    ctl = controller or Controller(keymap_path=keymap)

    class BoundHandler(Handler):
        pass

    BoundHandler.controller = ctl
    BoundHandler.auth_token = token
    BoundHandler.verbose = verbose

    httpd = ThreadingHTTPServer((host, port), BoundHandler)
    httpd.daemon_threads = True
    return httpd, ctl


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="alienfx-api",
        description="Local REST API for Alienware per-key keyboard lighting.")
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address (default: 127.0.0.1, loopback only)")
    parser.add_argument("--port", type=int, default=8787, help="bind port (default: 8787)")
    parser.add_argument("--token", default=None,
                        help="require this bearer token on every endpoint but /health")
    parser.add_argument("--keymap", default=None, help="path to a keymap.json")
    parser.add_argument("-v", "--verbose", action="store_true", help="log requests")
    args = parser.parse_args(argv)

    try:
        httpd, ctl = build_server(args.host, args.port, args.token,
                                  args.keymap, args.verbose)
    except NoDeviceError as exc:
        sys.stderr.write("error: %s\n" % exc)
        return 2
    except OSError as exc:
        sys.stderr.write("error: cannot open the light device: %s\n" % exc)
        return 2

    info = ctl.describe()
    # Flushed, so the banner still appears when stdout is redirected to a file.
    print("alienfx-api listening on http://%s:%d" % (args.host, args.port), flush=True)
    print("keyboard: %s (APIv%d, %d lights, %d named keys%s)"
          % (info["keyboard"]["product"], info["keyboard"]["api_version"],
             info["light_count"], info["keymap"]["named_keys"],
             "" if info["keymap"]["verified"] else ", keymap UNVERIFIED"), flush=True)
    if args.host not in ("127.0.0.1", "localhost"):
        print("warning: bound to a non-loopback address; anyone who can reach it "
              "can drive your lighting")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        httpd.server_close()
        ctl.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

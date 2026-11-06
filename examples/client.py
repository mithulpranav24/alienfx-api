"""Example client for alienfx-api, using nothing but the standard library.

Run the server first:

    python -m alienfx_api.server --token devtoken

then:

    python examples/client.py devtoken
"""

import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8787"


class AlienFX:
    def __init__(self, base=BASE, token=None):
        self.base = base.rstrip("/")
        self.token = token

    def _call(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self.token:
            request.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            raise RuntimeError("%s %s -> %d %s"
                               % (method, path, exc.code, exc.read().decode())) from None

    # --- the handful of calls you actually need ---

    def keys(self):
        return self._call("GET", "/keys")

    def state(self):
        return self._call("GET", "/state")["keys"]

    def set(self, mapping):
        return self._call("POST", "/set", {"keys": mapping})

    def all(self, color):
        return self._call("POST", "/all", {"color": color})

    def off(self):
        return self._call("POST", "/off")

    def brightness(self, value):
        return self._call("POST", "/brightness", {"value": value})

    def effect(self, name, tempo=200, colors=()):
        return self._call("POST", "/effect",
                          {"effect": name, "tempo": tempo, "colors": list(colors)})

    def zones(self, mapping):
        return self._call("POST", "/zones", {"zones": mapping})


def hsv(hue):
    """Tiny HSV->hex helper so the demos stay dependency free."""
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(hue % 1.0, 1.0, 1.0)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def demo_static(fx):
    """A practical layout: WASD and the number row picked out."""
    print("static layout")
    fx.off()
    layout = {"W": "red", "A": "red", "S": "red", "D": "red",
              "Space": "#202020", "Esc": "orange", "Enter": "green"}
    for key in "1234567890":
        layout[key] = "#003366"
    for key in ("Shift", "Ctrl", "Alt", "Tab"):
        layout[key] = "#101010"
    fx.set(layout)


def demo_wave(fx, seconds=6.0):
    """A hue wave that uses each key's real grid position."""
    print("grid wave (%.0fs)" % seconds)
    keys = fx.keys()["keys"]
    positioned = {name: info for name, info in keys.items() if "x" in info}
    width = fx.keys()["grid"].get("width", 18)
    start = time.time()
    while time.time() - start < seconds:
        phase = (time.time() - start) * 0.6
        frame = {name: hsv(phase + info["x"] / float(width))
                 for name, info in positioned.items()}
        fx.set(frame)
        time.sleep(0.04)


def demo_zones(fx):
    print("chassis zones")
    try:
        fx.zones({"Power": "#00ff80", "haptic": "#ff0040", "back": "#4000ff"})
    except RuntimeError as exc:
        print("  skipped:", exc)


def main():
    token = sys.argv[1] if len(sys.argv) > 1 else None
    fx = AlienFX(token=token)

    info = fx.keys()
    print("%d named keys, grid %sx%s"
          % (info["count"], info["grid"].get("width"), info["grid"].get("height")))

    fx.brightness(255)
    demo_static(fx)
    time.sleep(2)
    demo_wave(fx)
    demo_zones(fx)
    print("done; current state has %d keys" % len(fx.state()))


if __name__ == "__main__":
    main()

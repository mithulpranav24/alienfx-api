"""Key name to light index mapping, colour parsing, and keymap generation.

The authoritative mapping comes from AlienFX Tools' own probed Current.csv; see
afxcsv.py. build_from_mapping() converts it into the keymap.json this package
reads, so the names, indices and grid coordinates are the hardware's, not a
guess at a layout.
"""

import json
import os

from . import afxcsv

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "keymap.json")


class ColorError(ValueError):
    pass


NAMED_COLORS = {
    "off": (0, 0, 0),
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "cyan": (0, 255, 255),
    "magenta": (255, 0, 255),
    "orange": (255, 110, 0),
    "purple": (150, 0, 255),
    "pink": (255, 70, 150),
    "teal": (0, 200, 160),
    "lime": (160, 255, 0),
}

# Convenience names for keys whose canonical name comes from the CSV.
EXTRA_ALIASES = {
    "escape": "ESC",
    "esc": "ESC",
    "grave": "`",
    "tilde": "`",
    "backtick": "`",
    "minus": "-",
    "dash": "-",
    "equal": "=",
    "equals": "=",
    "lbracket": "[",
    "rbracket": "]",
    "backslash": "\\",
    "semicolon": ";",
    "quote": "'",
    "apostrophe": "'",
    "comma": ",",
    "period": ".",
    "dot": ".",
    "slash": "/",
    "return": "Enter",
    "caps": "Caps Lock",
    "capslock": "Caps Lock",
    "shift": "Shift",
    "lshift": "Shift",
    "leftshift": "Shift",
    "rshift": "Right shift",
    "rightshift": "Right shift",
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "lctrl": "Ctrl",
    "leftctrl": "Ctrl",
    "rctrl": "Right Ctrl",
    "rightctrl": "Right Ctrl",
    "alt": "Alt",
    "lalt": "Alt",
    "leftalt": "Alt",
    "ralt": "Right Alt",
    "rightalt": "Right Alt",
    "win": "Left Windows",
    "lwin": "Left Windows",
    "super": "Left Windows",
    "windows": "Left Windows",
    "meta": "Left Windows",
    "spacebar": "Space",
    "del": "Delete",
    "pgup": "Page Up",
    "pgdn": "Page Down",
    "pagedown": "Page Down",
    "volup": "Vol up",
    "voldown": "Vol down",
    "volumeup": "Vol up",
    "volumedown": "Vol down",
    "micmute": "Mic Mute",
    "winlock": "Win lock",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
}


def parse_color(value):
    """Accept '#rrggbb', 'rrggbb', '#rgb', [r,g,b], or a colour name."""
    if isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise ColorError("colour arrays need exactly 3 components, got %d" % len(value))
        try:
            rgb = tuple(int(c) for c in value)
        except (TypeError, ValueError):
            raise ColorError("colour components must be integers: %r" % (value,))
        for component in rgb:
            if not 0 <= component <= 255:
                raise ColorError("colour components must be 0-255, got %r" % (value,))
        return rgb

    if not isinstance(value, str):
        raise ColorError("cannot read a colour from %r" % (value,))

    text = value.strip().lower()
    if text in NAMED_COLORS:
        return NAMED_COLORS[text]
    hexpart = text[1:] if text.startswith("#") else text
    if len(hexpart) == 3:
        hexpart = "".join(c * 2 for c in hexpart)
    if len(hexpart) != 6:
        raise ColorError("%r is not a colour name or hex value" % value)
    try:
        packed = int(hexpart, 16)
    except ValueError:
        raise ColorError("%r is not a colour name or hex value" % value)
    return ((packed >> 16) & 0xFF, (packed >> 8) & 0xFF, packed & 0xFF)


def format_color(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


def _normalise(name):
    return str(name).strip().lower()


def _despace(name):
    return _normalise(name).replace(" ", "").replace("_", "")


def build_from_mapping(mapping, grid_id=0):
    """Turn a parsed AlienFX Tools mapping into keymap.json data."""
    keyboard = mapping.keyboard()
    if keyboard is None:
        raise afxcsv.MappingError(
            "no per-key keyboard device (vid 0d62) in that mapping file")
    grid = mapping.grids.get(grid_id)

    def light_entry(light):
        entry = {"index": light.light_id}
        if light.vk:
            entry["vk"] = light.vk
        if grid and light.cells:
            cells = [grid.position(pos) for _, pos in light.cells]
            entry["x"], entry["y"] = cells[0]
            if len(cells) > 1:
                entry["cells"] = [list(c) for c in cells]
        if light.flags:
            entry["flags"] = light.flags
        return entry

    keys = {light.name: light_entry(light) for light in keyboard.lights}

    zones = {}
    chassis = mapping.chassis()
    if chassis:
        zones = {light.name: {"index": light.light_id} for light in chassis.lights}

    data = {
        "_comment": [
            "Generated from AlienFX Tools' probed mapping; regenerate with",
            "'python -m alienfx_api.cli import-mapping'.",
            "'keys' are on the per-key keyboard, 'zones' on the chassis controller.",
            "'index' is the light id sent to the hardware; x/y are grid cells.",
        ],
        "verified": True,
        "source": None,
        "system": mapping.system,
        "device": {"vid": keyboard.vid, "pid": keyboard.pid, "name": keyboard.name},
        "light_count": max(light.light_id for light in keyboard.lights) + 1,
        "keys": keys,
        "aliases": dict(EXTRA_ALIASES),
    }
    if grid:
        data["grid"] = {"width": grid.width, "height": grid.height, "name": grid.name}
    if chassis:
        data["chassis"] = {"vid": chassis.vid, "pid": chassis.pid,
                           "name": chassis.name, "zones": zones}
    return data


class KeyMap:
    """Key names and grid geometry, backed by a JSON file."""

    def __init__(self, path=DEFAULT_PATH):
        self.path = path
        self.load()

    def load(self):
        with open(self.path, encoding="utf-8") as handle:
            data = json.load(handle)
        self.data = data
        self.verified = bool(data.get("verified", False))
        self.system = data.get("system")
        self.device = data.get("device", {})
        self.grid = data.get("grid", {})
        self.keys = data.get("keys", {})
        self.chassis = data.get("chassis", {})
        self.zones = self.chassis.get("zones", {})
        self.aliases = {_normalise(k): v for k, v in data.get("aliases", {}).items()}
        # The panel addresses more light ids than there are keys, because the
        # ids are laid out per physical row with gaps. "All off" must cover the
        # full span or stale colour is left behind in the gaps.
        self.total_lights = int(data.get("light_count", 136))
        self._rebuild()

    def _rebuild(self):
        self.name_to_index = {}
        self.index_to_name = {}
        for name, entry in self.keys.items():
            index = int(entry["index"])
            self.name_to_index[_normalise(name)] = index
            self.name_to_index.setdefault(_despace(name), index)
            self.index_to_name[index] = name
        self.zone_name_to_index = {}
        for name, entry in self.zones.items():
            self.zone_name_to_index[_normalise(name)] = int(entry["index"])
            self.zone_name_to_index.setdefault(_despace(name), int(entry["index"]))
        self.light_count = len(self.keys)

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp, self.path)

    def resolve(self, name):
        """Key name, alias, or a raw index, to a keyboard light index.

        Names are matched before anything numeric, because the number keys are
        literally named "1".."0". Treating a bare digit as a light index first
        silently sends their colour to lights 1..0, which are ESC and F1-F9.
        Use the "#21" form, or a real int, to address a light index directly.
        """
        if isinstance(name, int):
            return name
        text = str(name).strip()
        lowered = _normalise(text)
        if lowered in self.name_to_index:
            return self.name_to_index[lowered]
        if text.startswith("#") and text[1:].isdigit():
            return int(text[1:])
        if lowered in self.name_to_index:
            return self.name_to_index[lowered]
        despaced = _despace(text)
        if despaced in self.name_to_index:
            return self.name_to_index[despaced]
        if lowered in self.aliases:
            target = _normalise(self.aliases[lowered])
            if target in self.name_to_index:
                return self.name_to_index[target]
        if despaced in self.aliases:
            target = _normalise(self.aliases[despaced])
            if target in self.name_to_index:
                return self.name_to_index[target]
        if text.isdigit():
            # Last resort: no key is called this, so treat it as a light index.
            return int(text)
        raise KeyError(name)

    def resolve_zone(self, name):
        lowered = _normalise(name)
        if lowered in self.zone_name_to_index:
            return self.zone_name_to_index[lowered]
        despaced = _despace(name)
        if despaced in self.zone_name_to_index:
            return self.zone_name_to_index[despaced]
        raise KeyError(name)

    def names(self):
        return [self.index_to_name[i] for i in sorted(self.index_to_name)]

    def set_name(self, index, name):
        """Rename (or, with name None, drop) whatever key sits at an index."""
        existing = self.index_to_name.get(index)
        entry = dict(self.keys.get(existing, {})) if existing else {}
        entry["index"] = index
        if existing is not None:
            self.keys.pop(existing, None)
        if name:
            self.keys[name] = entry
        self.data["keys"] = self.keys
        self._rebuild()
        return True

    def entry(self, name):
        return self.keys.get(self.index_to_name.get(self.resolve(name), ""), {})

    def position(self, name):
        """(x, y) grid cell of a key, or None if it has no grid position."""
        info = self.entry(name)
        if "x" in info and "y" in info:
            return (info["x"], info["y"])
        return None

    def keys_in_row(self, y):
        return [n for n in self.names()
                if self.keys[n].get("y") == y]

    def resolve_mapping(self, items):
        """{name or index: colour} to {index: (r, g, b)}, raising on bad names."""
        resolved = {}
        unknown = []
        for key, value in items.items():
            try:
                index = self.resolve(key)
            except KeyError:
                unknown.append(key)
                continue
            resolved[index] = parse_color(value)
        if unknown:
            raise KeyError(", ".join(str(u) for u in unknown))
        return resolved

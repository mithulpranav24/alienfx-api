"""Stateful lighting controller: a host-side frame buffer over the raw device.

The hardware has no readback, so the current colour of each key is tracked here.
That is what makes partial updates ("just turn F5 red") behave the way callers
expect instead of blanking everything else.
"""

import threading

from . import device as device_mod
from .keymap import KeyMap, format_color, parse_color


class NoDeviceError(RuntimeError):
    pass


class Controller:
    def __init__(self, keymap_path=None, light_count=None):
        self.keymap = KeyMap(keymap_path) if keymap_path else KeyMap()
        self.lock = threading.RLock()
        self.keyboard, self.extras = device_mod.open_devices()
        if self.keyboard is None:
            raise NoDeviceError(
                "no APIv5 keyboard light controller found. Expected a Dell/Darfon "
                "HID interface (vid 0d62, usage 0xcc). Is this an Alienware machine "
                "with per-key lighting, and is the HID driver active?")
        self.light_count = light_count or self.keymap.total_lights
        self.frame = {i: (0, 0, 0) for i in range(self.light_count)}
        self.brightness = 255

    def close(self):
        with self.lock:
            if self.keyboard:
                self.keyboard.close()
            for extra in self.extras:
                extra.close()

    # --- introspection ---

    def describe(self):
        with self.lock:
            return {
                "keyboard": self.keyboard.describe(),
                "other_devices": [d.describe() for d in self.extras],
                "light_count": self.light_count,
                "brightness": self.brightness,
                "keymap": {
                    "path": self.keymap.path,
                    "source": self.keymap.data.get("source"),
                    "verified": self.keymap.verified,
                    "named_keys": self.keymap.light_count,
                    "grid": self.keymap.grid,
                    "zones": sorted(self.keymap.zones),
                },
            }

    def snapshot(self):
        """Current frame, keyed by key name where one is known."""
        with self.lock:
            out = {}
            for index in sorted(self.frame):
                name = self.keymap.index_to_name.get(index, str(index))
                out[name] = format_color(self.frame[index])
            return out

    # --- writing ---

    def _push(self, indices):
        """Send the given indices from the frame buffer to the device."""
        colors = {i: self.frame[i] for i in indices if i in self.frame}
        if not colors:
            return True
        return self.keyboard.apply(colors)

    def set_indices(self, colors, push=True):
        """colors: {index: (r, g, b)}. Unlisted keys keep their colour."""
        with self.lock:
            for index, rgb in colors.items():
                if not 0 <= index < 256:
                    raise ValueError("light index %r out of range 0-255" % index)
                self.frame[index] = rgb
            if push:
                return self._push(list(colors))
            return True

    def set_keys(self, items):
        """items: {key name or index: colour}. Raises KeyError on unknown names."""
        resolved = self.keymap.resolve_mapping(items)
        return self.set_indices(resolved)

    def set_zones(self, items):
        """items: {zone name: colour} on the chassis controller (not the keys)."""
        if not self.extras:
            raise NoDeviceError("no chassis light controller is present")
        device = self.extras[0]
        resolved = {}
        unknown = []
        for name, value in items.items():
            try:
                resolved[self.keymap.resolve_zone(name)] = parse_color(value)
            except KeyError:
                unknown.append(name)
        if unknown:
            raise KeyError(", ".join(str(u) for u in unknown))
        return device.apply(resolved)

    def set_all(self, rgb):
        with self.lock:
            for index in self.frame:
                self.frame[index] = rgb
            return self._push(list(self.frame))

    def clear(self):
        return self.set_all((0, 0, 0))

    def refresh(self):
        """Re-send the whole frame, e.g. after something else overwrote it."""
        with self.lock:
            return self._push(list(self.frame))

    def set_brightness(self, value):
        with self.lock:
            if not 0 <= value <= 255:
                raise ValueError("brightness must be 0-255, got %r" % value)
            self.brightness = value
            ok = self.keyboard.set_brightness(value)
            self.refresh()
            return ok

    def set_effect(self, effect, tempo=200, colors=()):
        """Hand control to a hardware effect; the keyboard runs it unaided."""
        with self.lock:
            if isinstance(effect, str):
                key = effect.strip().lower()
                if key not in device_mod.V5_EFFECTS:
                    raise ValueError("unknown effect %r; available: %s"
                                     % (effect, ", ".join(sorted(device_mod.V5_EFFECTS))))
                effect_type = device_mod.V5_EFFECTS[key]
            else:
                effect_type = int(effect)
            return self.keyboard.set_effect(effect_type, tempo, colors)

    def probe(self, index, color=(255, 255, 255), rest=(0, 0, 0)):
        """Light exactly one index, blanking the rest. Used to identify keys."""
        with self.lock:
            colors = {i: rest for i in range(self.light_count)}
            colors[index] = color
            return self.keyboard.apply(colors)

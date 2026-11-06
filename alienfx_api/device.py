"""AlienFX light device protocols, ported from T-Troll's AlienFX_SDK.

Only the two API versions present on an Alienware m16 R2 are implemented:

  APIv5 - Dell/Darfon keyboard light controller (vid 0d62, usage 0xcc on page
          0xff89, 64-byte feature reports). Lights are addressed individually by
          index, 15 per report, which is what makes per-key colour possible.
  APIv4 - Alienware AW-ELC chassis controller (vid 187c, 34-byte output
          reports): logo, vents, touchpad and similar zones.

Reference: AlienFX-SDK/AlienFX_SDK/AlienFX_SDK.cpp and alienfx-controls.h.
"""

import os
import threading
import time

from .winhid import HidHandle, enumerate_hid

API_V4 = 4
API_V5 = 5

# buffer[0] of every report, per API version (SDK: reportIDList)
REPORT_ID = {API_V4: 0x02, API_V5: 0xCC}

# APIv5 commands, as (offset-1 payload) matching the SDK's byte arrays
_V5_RESET = (0x94,)
_V5_STATUS = (0x93,)
_V5_COLOR_SET = (0x8C, 0x02)
_V5_LOOP = (0x8C, 0x13)
_V5_UPDATE = (0x8B, 0x01, 0xFF)
_V5_BRIGHTNESS = (0x83, 0x38, 0x9C)
_V5_EFFECT = (0x80, 0x02, 0x07, 0x00, 0x00, 0x01, 0x01, 0x01)

_V5_WAIT_UPDATE = 0x80

# APIv4 commands
_V4_CONTROL = (0x03, 0x21, 0x00, 0x03, 0xFF, 0xFF)
_V4_SET_ONE_COLOR = (0x03, 0x27)

# APIv5 global hardware effects (SDK: setglobal effect types)
V5_EFFECTS = {
    "off": 0,
    "breathing": 2,
    "wave": 3,
    "dualwave": 4,
    "pulse": 8,
    "mixedpulse": 9,
    "nightrider": 10,
    "laser": 11,
}


class DeviceError(RuntimeError):
    pass


def _payload(command, mods, length):
    """Build a report: command bytes at offset 1, then (offset, bytes) mods."""
    buf = bytearray(length)
    buf[1:1 + len(command)] = bytes(command)
    for offset, values in mods:
        buf[offset:offset + len(values)] = bytes(values)
    return buf


class LightDevice:
    """Base class: an open light controller."""

    version = None

    def __init__(self, interface):
        self.interface = interface
        self.handle = HidHandle(interface)
        self.lock = threading.RLock()
        self._in_set = False

    @property
    def report_id(self):
        return REPORT_ID[self.version]

    @property
    def length(self):
        raise NotImplementedError

    def close(self):
        self.handle.close()

    def describe(self):
        info = self.interface.describe()
        info["api_version"] = self.version
        info["report_length"] = self.length
        info["max_lights"] = self.max_lights
        return info

    def _send(self, command, mods=()):
        buf = _payload(command, mods, self.length)
        buf[0] = self.report_id
        return self._transmit(buf)

    def _transmit(self, buf):
        raise NotImplementedError

    # --- subclasses implement ---
    def reset(self):
        raise NotImplementedError

    def set_lights(self, colors):
        raise NotImplementedError

    def update(self):
        raise NotImplementedError

    def apply(self, colors):
        """Set a mapping of {light index: (r, g, b)} and push it to the panel."""
        with self.lock:
            self.reset()
            self.set_lights(colors)
            return self.update()


class DeviceV5(LightDevice):
    """Dell/Darfon per-key keyboard controller."""

    version = API_V5
    # 64-byte report, 4 header bytes, 4 bytes per light block.
    max_lights = 255
    # Seconds to pause between consecutive colour reports. The SDK sends them
    # back to back; raise ALIENFX_REPORT_DELAY if a frame ever lands partially.
    report_delay = float(os.environ.get("ALIENFX_REPORT_DELAY", "0"))

    @property
    def length(self):
        return self.interface.feature_len or 64

    @property
    def lights_per_report(self):
        return (self.length - 4) // 4

    def _transmit(self, buf):
        return self.handle.set_feature(buf, self.length)

    def status(self):
        with self.lock:
            self._send(_V5_STATUS)
            data = self.handle.get_feature(self.report_id, self.length)
            return data[2] if data else None

    def is_ready(self):
        return self.status() != _V5_WAIT_UPDATE

    def reset(self):
        with self.lock:
            self._in_set = self._send(_V5_RESET)
            self.status()
            return self._in_set

    def _write_chunk(self, items):
        """Send up to lights_per_report (index, rgb) pairs as one colour report."""
        mods = []
        for slot, (index, rgb) in enumerate(items):
            r, g, b = rgb
            # The wire format is 1-based (SDK: AddV5DataBlock).
            mods.append((4 + slot * 4, (index + 1, r, g, b)))
        if not self._send(_V5_COLOR_SET, mods):
            raise DeviceError("colour report rejected by device")
        return self._send(_V5_LOOP)

    def set_lights(self, colors):
        """colors: {index: (r, g, b)}. Indices are 0-based, as in alienfx-cli.

        This is the single-report path; apply() handles frames that need more
        lights than fit in one report.
        """
        with self.lock:
            items = sorted(colors.items())
            if len(items) > self.lights_per_report:
                raise DeviceError(
                    "%d lights exceeds the %d that fit in one report; use apply()"
                    % (len(items), self.lights_per_report))
            return self._write_chunk(items)

    def plan_chunks(self, colors):
        """Split {index: rgb} into one report's worth of lights at a time."""
        items = sorted(colors.items())
        per = self.lights_per_report
        return [items[start:start + per] for start in range(0, len(items), per)]

    def apply(self, colors):
        """Set {index: (r, g, b)} and push the whole frame in one cycle.

        Matches the SDK's SetMultiAction: one reset, as many colour reports as
        the frame needs, then a single update.
        """
        with self.lock:
            chunks = self.plan_chunks(colors)
            if not chunks:
                return True
            self.reset()
            for number, chunk in enumerate(chunks):
                if number and self.report_delay:
                    time.sleep(self.report_delay)
                self._write_chunk(chunk)
            return self.update()

    def update(self):
        with self.lock:
            if not self._in_set:
                return True
            ok = self._send(_V5_UPDATE)
            self._in_set = not ok
            return ok

    def set_brightness(self, value):
        with self.lock:
            if self._in_set:
                self.update()
            self.reset()
            return self._send(_V5_BRIGHTNESS, [(4, (value & 0xFF,))])

    def set_effect(self, effect_type, tempo=200, colors=()):
        """Hardware effect, run by the keyboard itself with no host traffic."""
        with self.lock:
            if self._in_set:
                self.update()
            self.reset()
            if not effect_type:
                self._send(_V5_EFFECT, [(2, (1, 0xFE))])
            else:
                c1 = colors[0] if len(colors) > 0 else (0, 0, 0)
                c2 = colors[1] if len(colors) > 1 else (0, 0, 0)
                # No colours means spectrum mode, which the SDK encodes as 3.
                count = len(colors) if colors else 3
                self._send(_V5_EFFECT, [
                    (2, (effect_type, tempo & 0xFF)),
                    (9, (count - 1,) + tuple(c1) + tuple(c2)),
                ])
            self._in_set = True
            return self.update()


class DeviceV4(LightDevice):
    """Alienware AW-ELC chassis zone controller."""

    version = API_V4
    max_lights = 23

    @property
    def length(self):
        return self.interface.output_len or 34

    def _transmit(self, buf):
        return self.handle.set_output_report(buf, self.length)

    def status(self):
        with self.lock:
            data = self.handle.get_input_report(self.report_id, self.length)
            return data[2] if data else None

    def reset(self):
        with self.lock:
            self._send(_V4_CONTROL, [(4, (4,))])
            self._in_set = self._send(_V4_CONTROL, [(4, (1,))])
            return self._in_set

    def set_lights(self, colors):
        with self.lock:
            ok = True
            for index, (r, g, b) in sorted(colors.items()):
                ok = self._send(_V4_SET_ONE_COLOR,
                                [(3, (r, g, b, 0, 1, index & 0xFF))]) and ok
            return ok

    def update(self):
        with self.lock:
            if not self._in_set:
                return True
            ok = self._send(_V4_CONTROL)
            self._in_set = not ok
            return ok


def detect(interfaces=None):
    """Find supported AlienFX light controllers.

    Version detection follows AlienFXProbeDevice in the SDK: Darfon interfaces
    exposing usage 0xcc with no output report are APIv5, and Alienware
    interfaces are keyed off their output report length.
    """
    if interfaces is None:
        interfaces = enumerate_hid()
    found = []
    for iface in interfaces:
        if iface.vid == 0x0D62 and iface.usage == 0xCC and not iface.output_len:
            found.append((API_V5, iface))
        elif iface.vid == 0x187C and iface.output_len == 34:
            found.append((API_V4, iface))
    return found


def open_devices(prefer=None):
    """Open every detected light controller. Returns (keyboard, others)."""
    keyboard = None
    others = []
    for version, iface in detect():
        if prefer and iface.dev_id != prefer:
            continue
        cls = DeviceV5 if version == API_V5 else DeviceV4
        try:
            device = cls(iface)
        except OSError:
            continue
        if version == API_V5 and keyboard is None:
            keyboard = device
        else:
            others.append(device)
    return keyboard, others

"""Reader for AlienFX Tools' mapping CSV files.

alienfx-gui writes the light mapping it probed to
%LOCALAPPDATA%\\AlienFX Tools\\Current.csv, with the shipped device database in
Mappings\\devices.csv. Both use the same line format, where every field is
wrapped in single quotes and separated by "','":

    '3','<system name>'                     a system/profile heading
    '2','<grid id>','<width>','<height>','<name>'    a physical light grid
    '0','<vid>','<pid>','<name>'            a device
    '1','<light id>','<data>','<name>'[,'<grid id>','<grid pos>']...   a light

'light id' is the index the hardware expects. 'data' packs the light flags in
the low word and the Windows virtual-key code in the high word. Grid positions
are cell numbers in a row-major grid, so x = pos % width and y = pos // width;
wide keys such as Space list several cells.

The writer does not escape quotes inside a field, so the apostrophe key is
written as ''' rather than ''''. Splitting on the "','" separator still yields
the right field count, and the stray quote is cleaned up afterwards - which is
why this cannot just use the csv module.
"""

import os

WINDOWS_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
DEFAULT_DIR = os.path.join(WINDOWS_LOCALAPPDATA, "AlienFX Tools")
CURRENT_CSV = os.path.join(DEFAULT_DIR, "Current.csv")
DEVICES_CSV = os.path.join(DEFAULT_DIR, "Mappings", "devices.csv")

SEPARATOR = "','"


class MappingError(RuntimeError):
    pass


def split_fields(line):
    """Split one quoted-and-comma-separated line into its fields."""
    text = line.strip()
    if not text:
        return []
    if text.startswith("'"):
        text = text[1:]
    if text.endswith("'"):
        text = text[:-1]
    fields = text.split(SEPARATOR)
    # A field made only of quotes is the unescaped apostrophe key.
    return [("'" if f and set(f) == {"'"} else f) for f in fields]


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class Light:
    def __init__(self, light_id, data, name, cells):
        self.light_id = light_id
        self.data = data
        self.name = name
        self.cells = cells  # list of (grid_id, position)

    @property
    def flags(self):
        return self.data & 0xFFFF

    @property
    def vk(self):
        """Windows virtual-key code, or 0 if the light is not a key."""
        return (self.data >> 16) & 0xFFFF

    def __repr__(self):
        return "<Light %d %r vk=%#x>" % (self.light_id, self.name, self.vk)


class Device:
    def __init__(self, vid, pid, name):
        self.vid = vid
        self.pid = pid
        self.name = name
        self.lights = []

    @property
    def dev_id(self):
        return "%04x:%04x" % (self.vid, self.pid)

    def __repr__(self):
        return "<Device %s %r %d lights>" % (self.dev_id, self.name, len(self.lights))


class Grid:
    def __init__(self, grid_id, width, height, name):
        self.grid_id = grid_id
        self.width = width
        self.height = height
        self.name = name

    def position(self, cell):
        return (cell % self.width, cell // self.width)


class Mapping:
    def __init__(self):
        self.system = None
        self.grids = {}
        self.devices = []

    def device_by_id(self, vid, pid):
        for device in self.devices:
            if device.vid == vid and device.pid == pid:
                return device
        return None

    def keyboard(self):
        """The per-key keyboard device, i.e. the Dell/Darfon APIv5 controller."""
        for device in self.devices:
            if device.vid == 0x0D62:
                return device
        return None

    def chassis(self):
        """The Alienware zone controller (logo, touchpad, power button)."""
        for device in self.devices:
            if device.vid == 0x187C:
                return device
        return None


def parse(path):
    """Parse a Current.csv or devices.csv into a Mapping."""
    if not os.path.exists(path):
        raise MappingError("mapping file not found: %s" % path)
    mapping = Mapping()
    current = None
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            fields = split_fields(raw)
            if len(fields) < 2:
                continue
            kind = fields[0]
            if kind == "3":
                if mapping.system is None:
                    mapping.system = fields[1]
            elif kind == "2" and len(fields) >= 5:
                grid = Grid(_to_int(fields[1]), _to_int(fields[2]),
                            _to_int(fields[3]), fields[4])
                mapping.grids[grid.grid_id] = grid
            elif kind == "0" and len(fields) >= 4:
                current = Device(_to_int(fields[1]), _to_int(fields[2]), fields[3])
                mapping.devices.append(current)
            elif kind == "1" and len(fields) >= 4 and current is not None:
                cells = []
                rest = fields[4:]
                for i in range(0, len(rest) - 1, 2):
                    cells.append((_to_int(rest[i]), _to_int(rest[i + 1])))
                current.lights.append(
                    Light(_to_int(fields[1]), _to_int(fields[2]), fields[3], cells))
    if not mapping.devices:
        raise MappingError("no devices found in %s" % path)
    return mapping


def find_mapping_file(explicit=None):
    """Locate the user's probed mapping, preferring Current.csv."""
    for candidate in (explicit, CURRENT_CSV, DEVICES_CSV):
        if candidate and os.path.exists(candidate):
            return candidate
    return None

"""Command line access to the same controller the HTTP API uses.

Useful on its own, and the way to build a correct keymap: 'probe --learn' lights
one key at a time and records what you tell it.
"""

import argparse
import sys
import time

from . import afxcsv
from . import device as device_mod
from .controller import Controller, NoDeviceError
from .keymap import (DEFAULT_PATH, KeyMap, build_from_mapping, format_color,
                     parse_color)


def _controller(args):
    return Controller(keymap_path=getattr(args, "keymap", None))


def cmd_devices(args):
    found = device_mod.detect()
    if not found:
        print("no AlienFX light controllers found")
        return 1
    for version, iface in found:
        role = "keyboard (per-key)" if version == device_mod.API_V5 else "chassis zones"
        print("APIv%d  %s  %s" % (version, iface.dev_id, role))
        print("    product:   %s %s" % (iface.manufacturer, iface.product))
        print("    usage:     %#06x on page %#06x" % (iface.usage, iface.usage_page))
        print("    reports:   in=%d out=%d feature=%d"
              % (iface.input_len, iface.output_len, iface.feature_len))
    return 0


def cmd_set(args):
    ctl = _controller(args)
    try:
        items = {}
        for pair in args.assignment:
            if "=" not in pair:
                print("error: expected key=colour, got %r" % pair, file=sys.stderr)
                return 2
            name, _, color = pair.partition("=")
            items[name.strip()] = color.strip()
        try:
            ctl.set_keys(items)
        except KeyError as exc:
            print("error: unknown key name: %s" % exc, file=sys.stderr)
            print("hint: 'cli keys' lists known names; raw indices also work",
                  file=sys.stderr)
            return 1
        for name, color in items.items():
            print("%s -> %s" % (name, color))
        return 0
    finally:
        ctl.close()


def cmd_zone(args):
    ctl = _controller(args)
    try:
        items = {}
        for pair in args.assignment:
            name, _, color = pair.partition("=")
            items[name.strip()] = color.strip()
        try:
            ctl.set_zones(items)
        except KeyError as exc:
            print("error: unknown zone: %s" % exc, file=sys.stderr)
            print("hint: known zones are %s"
                  % ", ".join(sorted(ctl.keymap.zones)), file=sys.stderr)
            return 1
        for name, color in items.items():
            print("%s -> %s" % (name, color))
        return 0
    finally:
        ctl.close()


def cmd_all(args):
    ctl = _controller(args)
    try:
        rgb = parse_color(args.color)
        ctl.set_all(rgb)
        print("all keys -> %s" % format_color(rgb))
        return 0
    finally:
        ctl.close()


def cmd_off(args):
    ctl = _controller(args)
    try:
        ctl.clear()
        print("lights off")
        return 0
    finally:
        ctl.close()


def cmd_brightness(args):
    ctl = _controller(args)
    try:
        ctl.set_brightness(args.value)
        print("brightness -> %d" % args.value)
        return 0
    finally:
        ctl.close()


def cmd_effect(args):
    ctl = _controller(args)
    try:
        colors = [parse_color(c) for c in args.color or []]
        ctl.set_effect(args.effect, args.tempo, colors)
        print("effect -> %s (tempo %d)" % (args.effect, args.tempo))
        return 0
    finally:
        ctl.close()


def cmd_keys(args):
    keymap = KeyMap(args.keymap) if args.keymap else KeyMap()
    print("keymap: %s" % keymap.path)
    if keymap.data.get("source"):
        print("source: %s" % keymap.data["source"])
    print("device: %s (%04x:%04x)" % (keymap.device.get("name", "?"),
                                      keymap.device.get("vid", 0),
                                      keymap.device.get("pid", 0)))
    print("status: %s, %d named keys over %d light ids\n"
          % ("verified" if keymap.verified else "UNVERIFIED",
             keymap.light_count, keymap.total_lights))

    height = keymap.grid.get("height", 0)
    placed = set()
    for row in range(height):
        names = sorted(keymap.keys_in_row(row),
                       key=lambda n: keymap.keys[n].get("x", 0))
        if not names:
            continue
        cells = []
        for name in names:
            cells.append("%s:%d" % (name, keymap.keys[name]["index"]))
            placed.add(name)
        print("  row %d  %s" % (row, "  ".join(cells)))

    loose = [n for n in keymap.names() if n not in placed]
    if loose:
        print("\n  no grid position: %s"
              % ", ".join("%s:%d" % (n, keymap.keys[n]["index"]) for n in loose))
    if keymap.zones:
        print("\n  chassis zones (%s): %s"
              % (keymap.chassis.get("name", "?"),
                 ", ".join("%s:%d" % (n, v["index"]) for n, v in keymap.zones.items())))
    return 0


def cmd_import(args):
    """Rebuild keymap.json from AlienFX Tools' own probed mapping."""
    import json

    source = afxcsv.find_mapping_file(args.source)
    if not source:
        print("error: no mapping file found. Run alienfx-gui (or 'alienfx-cli probe') "
              "once so it writes %s" % afxcsv.CURRENT_CSV, file=sys.stderr)
        return 1
    try:
        mapping = afxcsv.parse(source)
        data = build_from_mapping(mapping)
    except afxcsv.MappingError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    data["source"] = source
    target = args.keymap or DEFAULT_PATH
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    print("imported %d keys from %s" % (len(data["keys"]), source))
    print("wrote %s" % target)
    return 0


def cmd_bands(args):
    """Paint contiguous index ranges in distinct colours, to read off the layout."""
    ctl = _controller(args)
    try:
        palette = ["red", "green", "blue", "yellow", "magenta",
                   "cyan", "white", "orange", "purple", "lime"]
        colors = {}
        print("band size %d over indices 0-%d:" % (args.size, args.count - 1))
        for index in range(args.count):
            band = index // args.size
            name = palette[band % len(palette)]
            colors[index] = parse_color(name)
        for band in range((args.count + args.size - 1) // args.size):
            low = band * args.size
            high = min(low + args.size, args.count) - 1
            print("  %-8s indices %3d-%3d" % (palette[band % len(palette)], low, high))
        ctl.set_indices(colors)
        return 0
    finally:
        ctl.close()


def cmd_probe(args):
    ctl = _controller(args)
    try:
        if not args.learn:
            ctl.probe(args.index, parse_color(args.color), parse_color(args.rest))
            expected = ctl.keymap.index_to_name.get(args.index, "(unnamed)")
            print("index %d lit %s; keymap says this should be %r"
                  % (args.index, args.color, expected))
            return 0

        keymap = ctl.keymap
        start, end = args.index, args.index + args.learn_count - 1
        end = min(end, ctl.light_count - 1)
        print("Interactive keymap probe, indices %d-%d." % (start, end))
        print("One key lights up at a time. Type the key's name and press Enter.")
        print("  Enter alone  keep the current name")
        print("  -            mark the index as having no key")
        print("  q            stop and save\n")
        changed = 0
        for index in range(start, end + 1):
            ctl.probe(index, parse_color(args.color), parse_color(args.rest))
            current = keymap.index_to_name.get(index, "")
            try:
                answer = input("index %3d (currently %-11s) > "
                               % (index, current or "unnamed")).strip()
            except (EOFError, KeyboardInterrupt):
                print("\ninterrupted")
                break
            if answer.lower() == "q":
                break
            if not answer:
                continue
            keymap.set_name(index, None if answer == "-" else answer)
            changed += 1
        if changed:
            keymap.save()
            print("\nsaved %d change(s) to %s" % (changed, keymap.path))
            print("set \"verified\": true in that file once the whole map is right")
        else:
            print("\nno changes")
        return 0
    finally:
        ctl.close()


def cmd_demo(args):
    """Prove per-key addressing: a hue gradient, then a running highlight."""
    ctl = _controller(args)
    try:
        import colorsys
        count = ctl.light_count
        gradient = {}
        for index in range(count):
            r, g, b = colorsys.hsv_to_rgb(index / float(count), 1.0, 1.0)
            gradient[index] = (int(r * 255), int(g * 255), int(b * 255))
        print("hue gradient across %d lights" % count)
        ctl.set_indices(gradient)
        time.sleep(1.5)
        print("running highlight")
        for index in range(count):
            ctl.set_indices({index: (255, 255, 255)})
            time.sleep(0.02)
            ctl.set_indices({index: gradient[index]})
        return 0
    finally:
        ctl.close()


def build_parser():
    parser = argparse.ArgumentParser(
        prog="alienfx-api-cli",
        description="Control Alienware per-key keyboard lighting from the shell.")
    parser.add_argument("--keymap", default=None, help="path to a keymap.json")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("devices", help="list detected light controllers").set_defaults(
        func=cmd_devices)

    p = sub.add_parser("set", help="set individual keys, e.g. set A=red W=#00ff00")
    p.add_argument("assignment", nargs="+", metavar="KEY=COLOUR")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("zone", help="set chassis zones, e.g. zone Power=red")
    p.add_argument("assignment", nargs="+", metavar="ZONE=COLOUR")
    p.set_defaults(func=cmd_zone)

    p = sub.add_parser("all", help="set every key to one colour")
    p.add_argument("color")
    p.set_defaults(func=cmd_all)

    sub.add_parser("off", help="turn all keys off").set_defaults(func=cmd_off)

    p = sub.add_parser("brightness", help="set hardware brightness (0-255)")
    p.add_argument("value", type=int)
    p.set_defaults(func=cmd_brightness)

    p = sub.add_parser("effect", help="run a built-in hardware effect")
    p.add_argument("effect", choices=sorted(device_mod.V5_EFFECTS))
    p.add_argument("--tempo", type=int, default=200)
    p.add_argument("--color", action="append", help="effect colour (repeatable)")
    p.set_defaults(func=cmd_effect)

    sub.add_parser("keys", help="print the keymap").set_defaults(func=cmd_keys)

    p = sub.add_parser("import-mapping",
                       help="rebuild keymap.json from AlienFX Tools' probed CSV")
    p.add_argument("--source", default=None,
                   help="path to Current.csv or devices.csv")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("bands", help="paint index ranges in blocks of colour")
    p.add_argument("--size", type=int, default=15, help="indices per band")
    p.add_argument("--count", type=int, default=136, help="how many indices to paint")
    p.set_defaults(func=cmd_bands)

    p = sub.add_parser("probe", help="light one index, or walk them to build a keymap")
    p.add_argument("index", type=int, nargs="?", default=0)
    p.add_argument("--learn", action="store_true",
                   help="walk indices and record the key names you type")
    p.add_argument("--learn-count", type=int, default=256,
                   help="how many indices to walk in learn mode")
    p.add_argument("--color", default="white", help="colour for the probed key")
    p.add_argument("--rest", default="off", help="colour for every other key")
    p.set_defaults(func=cmd_probe)

    sub.add_parser("demo", help="gradient and running-highlight demo").set_defaults(
        func=cmd_demo)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except NoDeviceError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    except OSError as exc:
        print("error: device access failed: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

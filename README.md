# alienfx-api

A local HTTP API (and matching CLI) for setting **per-key colours** on an
Alienware keyboard, built on the protocol used by
[alienfx-tools](https://github.com/T-Troll/alienfx-tools).

Pure Python, standard library only. No compiler, no driver, no service, and
AWCC does not need to be installed or running.

Verified working on an **Alienware m16 R2** (US layout, per-key RGB).

```bash
# turn the WASD cluster red and Escape blue
curl -X POST http://127.0.0.1:8787/set \
     -H 'Content-Type: application/json' \
     -d '{"keys": {"W":"red","A":"red","S":"red","D":"red","Esc":"#0000ff"}}'
```

## How it works

Two light controllers show up as USB HID devices:

| Device | VID:PID | API | What it drives |
|---|---|---|---|
| Dell/Darfon keyboard | `0d62:d2b1` | AlienFX **APIv5** | every key, individually |
| Alienware AW-ELC | `187c:0551` | AlienFX **APIv4** | chassis zones: alien head, touchpad, power button |

APIv5 takes 64-byte HID *feature* reports. A colour report carries up to 15
light blocks of `(light id + 1, r, g, b)`, bracketed by a reset and an update.
`alienfx_api/device.py` implements that directly; `winhid.py` is a small ctypes
binding over `setupapi`/`hid.dll`. The protocol is ported from
`AlienFX-SDK/AlienFX_SDK/AlienFX_SDK.cpp` in this repo.

### Where the key mapping comes from

Light ids are not sequential across the keyboard — they are banked per physical
row with gaps (`ESC`=0, `1`=21, `Q`=42, `A`=62, `Space`=106, `Right`=135), and
the mapping is model specific. Rather than guess it, this reads the mapping
**alienfx-gui already probed on your machine**:

```
%LOCALAPPDATA%\AlienFX Tools\Current.csv
```

`import-mapping` converts it into `keymap.json`, giving real key names, light
ids, Windows virtual-key codes, and each key's cell in the keyboard's 18x8
physical grid. Regenerate it any time:

```bash
python -m alienfx_api.cli import-mapping
```

If that file does not exist, run `alienfx-gui` (or `alienfx-cli probe`) once so
it writes one, or build the map by hand with `probe --learn` (below).

## Install

Nothing to build. Python 3.8+ on Windows:

```bash
cd alienfx-api
python -m alienfx_api.cli devices      # confirm the hardware is found
```

## HTTP API

```bash
python -m alienfx_api.server                      # 127.0.0.1:8787
python -m alienfx_api.server --token mytoken      # require a bearer token
python -m alienfx_api.server --port 9000 -v
```

It binds to loopback only by default. `--token` adds
`Authorization: Bearer <token>` on every endpoint except `/health`.

| Method | Endpoint | Body | Does |
|---|---|---|---|
| GET | `/health` | | liveness, no auth |
| GET | `/device` | | detected controllers, light count, keymap info |
| GET | `/keys` | | every key with its light id, grid x/y and VK code |
| GET | `/state` | | the current colour of each key |
| POST | `/set` | `{"keys":{"A":"red"}}` | set individual keys; others keep their colour |
| POST | `/all` | `{"color":"#ff0000"}` | set every key |
| POST | `/off` | | all keys off |
| POST | `/refresh` | | re-send the frame, e.g. after something overwrote it |
| POST | `/brightness` | `{"value":255}` | hardware brightness, 0-255 |
| POST | `/effect` | `{"effect":"nightrider","colors":["#f00"]}` | hand over to a built-in hardware effect |
| POST | `/zones` | `{"zones":{"Power":"red"}}` | chassis lights |
| POST | `/probe` | `{"index":62}` | light one light id, everything else off |

**Colours** may be `"#rrggbb"`, `"#rgb"`, `"rrggbb"`, `[r, g, b]`, or a name:
`red green blue yellow cyan magenta orange purple pink teal lime white off`.

**Key names** come from the mapping and are case-insensitive, with aliases:
`esc`, `capslock`, `ctrl`, `lshift`, `rshift`, `win`, `space`, `pgup`,
`volup`, `arrowup`, and the literal symbol keys (`` ` ``, `-`, `=`, `[`, `,`, `/`).
`GET /keys` lists them all.

> The number keys are named `"1"`..`"0"`. Those are **names**, not indices — the
> `1` key is light id 21. To address a light id directly, use `"#21"` or a JSON
> integer.

Errors come back as `{"ok": false, "error": "..."}` with a sensible status:
400 bad colour/body, 404 unknown key, 401 bad token, 503 device trouble.

### Hardware effects

`/effect` hands the panel to its own firmware, which then runs unattended with
no host traffic: `off`, `breathing`, `wave`, `dualwave`, `pulse`, `mixedpulse`,
`nightrider`, `laser`. Send `/refresh` or any `/set` to take back per-key
control.

## CLI

```bash
python -m alienfx_api.cli devices                  # what was detected
python -m alienfx_api.cli keys                     # print the keymap by row
python -m alienfx_api.cli set W=red A=red Esc=#00f # set keys
python -m alienfx_api.cli set 1=red 0=blue         # number keys, by name
python -m alienfx_api.cli all '#101010'            # whole keyboard
python -m alienfx_api.cli off
python -m alienfx_api.cli brightness 200
python -m alienfx_api.cli effect nightrider --color red
python -m alienfx_api.cli zone Power=red haptic=green
python -m alienfx_api.cli demo                     # gradient + running highlight
```

## Example client

`examples/client.py` is a dependency-free client with a static layout demo and
a hue wave driven by each key's real grid position:

```bash
python -m alienfx_api.server --token devtoken &
python examples/client.py devtoken
```

Roughly 25 full-keyboard frames per second is comfortable over HTTP; the device
write itself is about 25 ms for all 85 keys.

## Building a keymap by hand

Only needed if `Current.csv` is missing or wrong for your model.

```bash
python -m alienfx_api.cli probe 62          # light one id, see which key it is
python -m alienfx_api.cli bands --size 15   # paint id ranges in colour blocks
python -m alienfx_api.cli probe --learn     # walk every id, type names, saves
```

`probe --learn` lights one id at a time and writes what you type into
`keymap.json` (Enter keeps the current name, `-` marks an id with no key, `q`
saves and quits).

## Notes and limits

- **alienfx-gui will fight you.** If it is running with an effect configured, it
  keeps rewriting the keyboard and your colours will be overwritten or appear
  only on the keys its effect does not touch. Close it first.
- Writes are fire-and-forget: the controller has no colour readback, so current
  state is tracked host-side. `GET /state` reports what this process last sent,
  which is wrong if something else wrote to the panel in the meantime.
- Light ids with no key behind them (the gaps between row banks) are addressable
  and simply do nothing visible.
- `--host 0.0.0.0` is accepted but prints a warning: anyone who can reach the
  port can drive your lighting. Use `--token` if you do that.
- Alienware ACPI lighting (`API_ACPI` in the SDK) is not implemented; this
  covers the USB HID controllers only.

## Layout

```
alienfx_api/
  winhid.py      ctypes bindings for Windows HID
  device.py      APIv5 / APIv4 protocol
  afxcsv.py      parser for AlienFX Tools' mapping CSV
  keymap.py      key names, aliases, colours, keymap generation
  controller.py  frame buffer and the operations the API exposes
  server.py      the HTTP API
  cli.py         the command line
keymap.json      generated mapping for this machine
examples/client.py
```

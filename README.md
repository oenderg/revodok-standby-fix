# revodok-standby-fix

A firmware patch for the **UGREEN Revodok Pro 2111** USB-C dock (model CM886, P/N 55766) that stops it from
waking a DisplayPort monitor out of standby about once a minute while the computer is asleep or unplugged.

The project contains no UGREEN or Realtek firmware. The tool reads the dock's own firmware, builds the patched
image from that dump, and only builds it if the dump is exactly the stock firmware it was developed on.

## The problem

With the computer asleep or disconnected, the dock keeps its DisplayPort output to the monitor running with an
idle pattern instead of switching it off. Some monitors (here a Samsung Odyssey OLED G8) go to standby, see the
link still active, and wake up again: "no signal, standby in 60 s", standby, wake, repeat, all night.

The patch makes the dock "park" its DP output while it has no video source: lanes off, and the monitor's
wake-up pulses ignored. When the computer sends video again, the dock unparks and continues as stock. While
video is running, the patch does nothing. Details: [docs/FINDINGS.md](docs/FINDINGS.md).

## Tested setup

| | |
|---|---|
| Dock | UGREEN Revodok Pro 2111, model CM886, P/N 55766 (one unit) |
| Stock firmware (whole 2 MiB flash) | sha256 `56ab0680d4af9df954428e5ce735393aa209d4e6caf1449372efa787233ef984` |
| Patched image built from it | sha256 `a80184d15d3293cd46d3958a1e94f1db6b679c9367d17e0a07c3915fdf5a583a` |
| Flash chip | JEDEC ID `c4 60 15`, 2 MiB |
| Host | macOS on Apple silicon (private IOAVService API, as in switch2-hub-patcher) |
| Computer and monitor | MacBook Pro (M2 Pro), Samsung Odyssey OLED G8 G85SB over DP at 3440x1440 @ 175 Hz |

Other firmware versions, dock revisions and monitors are untested. A dump with a different sha256 is rejected
by `build`.

## Requirements

- Python 3.9 or newer (standard library only).
- The dock connected to the Mac by USB-C, with a monitor on the dock's DP port: the tool reaches the dock's
  Realtek chip over that DP link.

## Usage

All commands run from the repository folder. The monitor may blink when a command starts and ends.

| Command | What it does |
|---|---|
| `python3 -m revodok dump revodok-stock.bin` | Read-only. Reads the whole flash twice (about 6 minutes each) and saves it if both reads match. |
| `python3 -m revodok build revodok-stock.bin revodok-patched.bin` | Offline. Builds the patched image; writes it only if it is byte-for-byte the tested image. |
| `python3 -m revodok check revodok-patched.bin` | Offline. Identifies the image and runs the patch's machine code in a small 8051 emulator through 13 cases. |
| `python3 -m revodok flash revodok-stock.bin revodok-patched.bin --check-only` | Read-only. Checks the chip ID, the protection bits and that the sectors to change are stock. |
| `caffeinate -dims python3 -m revodok flash revodok-stock.bin revodok-patched.bin --yes-flash` | Writes the patch: about 10 s of writing, then about 6 minutes re-reading the whole chip. |
| `caffeinate -dims python3 -m revodok flash revodok-patched.bin revodok-stock.bin --yes-flash` | Writes the stock firmware back (undo). |

How `flash` works:

- Only the two 4 KiB sectors that differ are rewritten. When patching, the new code goes in first and the
  3-byte hook last; when undoing, the hook sector goes first.
- Each sector is erased, programmed and read back, up to three times. At the end the whole chip is re-read and
  compared with the target image.
- If a sector can't be written, the tool writes the original content back into it. If that fails too, it exits
  without leaving programming mode (no MCU reset into incomplete code), and the same command with `--resume`
  continues from there.
- The dump is the only copy of the stock firmware the tool can write back.

## Behaviour after patching (tested 2026-12-17)

| Situation | Result |
|---|---|
| Display asleep, 3+ min | no loop; wakes normally |
| Mac unplugged, 4 min | no loop |
| Mac plugged back in | picture after about 5-7 s |
| Dock power cycle | starts normally |
| Refresh rate change 175 <-> 120 Hz | one blink, as with stock |

The research scripts in `research/` read the firmware's debug interface; reading it while the dock carried video
twice made the dock drop its link until it was power-cycled (see [docs/FINDINGS.md](docs/FINDINGS.md)). The
tool itself only uses the flash programming interface, which worked with the display on.

As of December 2026, UGREEN publishes no firmware updates for this dock.

## Layout

```text
revodok/            the tool: patch builder (patch.py), stub emulator (emu.py), CLI (__main__.py)
revodok/vendor/     unmodified copies of the RTD ISP, I2C and debug-interface modules from switch2-hub-patcher (MIT)
research/           experiment scripts used to find and rehearse the fix (live register reads/writes)
docs/FINDINGS.md    what was found and how it was tested
tests/              offline tests (python3 -m unittest discover -s tests)
```

## Credits

- [doublegate/switch2-hub-patcher](https://github.com/doublegate/switch2-hub-patcher) (MIT, Michał Kopeć and
  contributors): the Realtek ISP port of flashrom's `realtek_mst_i2c_spi`, the macOS IOAVService I2C transport
  and the decoding of the firmware debug interface at 0x35.
- Register names from Realtek's RTD2172 register database, as published with
  [roufsweb/portable-display](https://github.com/roufsweb/portable-display) (not included here).
- radare2 and Ghidra for the disassembly.

Not affiliated with UGREEN, Realtek or Samsung. All trademarks belong to their owners.

## License

MIT, see [LICENSE](LICENSE). The files in `revodok/vendor/` are MIT-licensed by their authors, see
[revodok/vendor/LICENSE-switch2-hub-patcher](revodok/vendor/LICENSE-switch2-hub-patcher).

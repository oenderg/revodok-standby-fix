# Findings: why the Revodok Pro 2111 keeps waking the monitor

Everything here was found on one dock (UGREEN Revodok Pro 2111, model CM886, P/N 55766) with a Samsung
Odyssey OLED G8 (G85SB, 3440x1440 @ 175 Hz over DP) and a MacBook Pro (M2 Pro), in December 2026. Register
and address names are from the firmware dump of that dock. Other docks, firmware versions and monitors are
untested.

## Symptom

With the Mac asleep or unplugged, the monitor shows "no signal, standby in 60 s", goes to standby, and wakes
again about every 60-85 s, forever, unless it is switched off by hand.

Isolation (Mac unplugged throughout):

- DP cable pulled from the dock, left in the monitor: the loop stops. Plugged back into the dock: it starts again.
- Dock powered with nothing but DP connected (no USB devices): it still loops.
- The monitor's Auto Source Switch+ off: still loops. So it is the dock.

## Chips (seen from macOS, without opening the dock)

- USB-PD: Fresco Logic / Parade FL7102 (PD identity 0x1D5C:0x7102).
- USB: Genesys hubs 05e3:0625 + 05e3:0610, Realtek RTL8153 Ethernet.
- DP: a Realtek DP branch device (DPCD OUI 00e04c, device id "Dp1.4"), RTD2142 family: 8051 MCU, 2 MiB SPI
  flash (JEDEC c4 60 15, status 0x00 = no block protection), Keil C51 code banking (6 banks of 64 KiB, the
  first 8 KiB common to all banks), one firmware copy (no A/B fallback).
- The Realtek answers on the DP AUX I2C bus at 0x4A (ISP, flash access) and 0x35 (firmware debug interface),
  reachable from macOS through the private IOAVService API, the same way doublegate/switch2-hub-patcher talks
  to the RTD2142 in the Cable Matters hub.

## Cause

Register names below follow Realtek's RTD2172 register database (same layout on this chip).

| Address | Name | Meaning here |
|---|---|---|
| `BB00` | DP_PHY_CTRL | [7:4] lanes routed to the analog PHY, [3:2] lane count (11 = 4 lanes) |
| `BB01` | DPTX_ML_PAT_SEL | [7:4] main-link pattern: 0 idle, 1-3 training, 4 video |
| `BB70` | (TX HPD control) | bit 7 = HPD detection on, bit 2 = debounced HPD level |
| `BB71`/`BB72`/`BB7C` | | HPD interrupt flags / enable / state |
| XDATA `E78C` | | DP-TX state machine: bits 2:0 state (3 = link up), bit 3 = "action pending", 5:4 = HPD event |
| XDATA `E75A` | | source state (0 = no source, 1 = video) |

Logged live during display sleep (read-only, over the debug interface):

- With no source, the dock does **not** stop its DP output. It keeps the link to the monitor trained and sends
  the idle pattern on all 4 lanes (`BB00 = 0xFC`, `BB01 = 0x00`, TX state 3).
- The monitor goes to standby, then raises an HPD pulse about every 85 s; each time the dock retrains the
  link (state 3 -> 1 -> retrain -> 3, usually in pairs about 12 s apart) and the monitor wakes up with
  "no signal". That is the loop.
- Turning only the dock's HPD detection off (`BB70 &= 0x7F`) does not help: the monitor still wakes up.
- Turning the lanes off **and** HPD detection off (`BB00 &= 0x0F`, `BB70 &= 0x7F`) stops the loop
  (in every run: the first test, a normal/off/normal series and three park rehearsals). Lanes off alone can't be held from outside: the next HPD pulse makes the firmware
  retrain and switch them back on.

Dead ends on the way: a quick MCU soft reset (end of an ISP session) and repeating a full firmware dump did not
change anything; quiet runs on the first evening turned out to have other causes.

## Firmware structure (bank 3, the DP output)

- `7401` DP-TX state machine, called every main-loop pass via the common-area trampoline at `0379`.
  State 0 = check HPD, 1 = link reset (`FAC5`), 2 = training (`ACAC`), 3 = link up (`680F`), 4 = full reset.
- `FC0E` set_tx_state(R7): `E78C = (E78C & 0xF8) | R7`, then sets bit 3 (the handlers only act when it is set).
- `FC1F` set_source_state(R7): `E75A = R7` and flags the change for `680F`.
- `680F` (state 3) switches on the source state: no source -> `2422` (idle pattern, `BB01 = 0x01`), video ->
  `6B24` (`BB01 = 0x42`). After training, `D679` also parks on the idle pattern when there is no source.
- `A087` and nearby: HPD event handling; an IRQ-HPD pulse moves the TX to state 1 (retrain).
- No code writes `BB00[7:4]` with a fixed value; the lane bits are restored as a side effect of retraining.
- Bank 3 is erased (0xFF) from `FEE6` to the end: room for the stub.
- No checksum or signature over the image (the same chip family is patched without one in
  switch2-hub-patcher).

Banking: the trampolines at `06xx`/`07xx` load the target into DPTR and jump to a stub at
`0157`/`017B`/`019F`/`01B1` (bank 0/2/4/5; banks 1/3 alike), which writes the bank number to XDATA `FFFF`.

## The patch

See `revodok/patch.py`. While the link is up and there is no source, the stub "parks" the output (lanes off,
HPD detection off). When the source comes back, or the TX leaves state 3 for any reason, it unparks
(restores the lanes for the current lane count and HPD detection) and lets the firmware carry on. It does
not force a retrain: an early experiment that wrote state 1 without the action flag left the state machine
idling in state 1.

## Tests (2026-12-17)

Before flashing, with volatile register writes (scripts in `research/`):

- Park during display sleep: monitor stays in standby.
- Unpark when the Mac's display wakes: picture back after a short delay, no blinks.
- Mac unplugged and re-plugged while parked: the dock still announces the monitor to the Mac (no deadlock).

After flashing (no debug reads during the tests):

| Test | Result |
|---|---|
| Display sleep, 3+ min | no loop; wakes normally |
| Mac unplugged 4 min | no loop |
| Mac re-plugged | picture after about 5-7 s by itself |
| Dock power cycle | comes up clean |
| 175 <-> 120 Hz change | one blink, like stock |

Wake time compared with stock: about the same, judged by eye.

## Lessons

- **Debug-interface reads during video:** while the dock carried video or a source was coming up, reads over
  the 0x35 interface failed (the firmware was busy) and, twice, the dock then dropped its link every few
  seconds until it was power-cycled. One failed re-plug test after flashing was caused by this, not by the
  patch.
- Debug reads can be stale. The research scripts read twice with about 15 ms settle and check the self-test
  byte (`FF23 = 0x6A`) before using a value, and don't compute writes from unvalidated reads.
- The ISP interface (0x4A) was fine with the display on: two full dumps and the flash worked; the monitor
  kept its picture during the flash.

## Open questions

- What source states 2 and 3 mean exactly (the patch treats them as "source present").
- Other firmware versions, other Revodok models, other monitors.

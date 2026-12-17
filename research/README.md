# Research scripts

The experiments used to find and rehearse the fix. The tool in `revodok/` doesn't use them.

They read the Realtek firmware's debug interface (I2C 0x35) continuously, and some make volatile register
writes (RAM and registers only, not flash; a power cycle clears them). In testing, reading that interface while
the dock carried video, or while a source was coming up, twice made the dock drop its link to the computer
every few seconds until it was power-cycled. With the display asleep, the reads worked.

| Script | What it does | Writes? |
|---|---|---|
| `rtdwatch.py SECONDS [--sleep-display N] [--addrs A,B,...] [--log FILE]` | logs every change of the DP-TX HPD/AUX registers (or the given addresses); optionally puts the display to sleep first | no |
| `series_test.py LOG [PHASE_S] [--lanes-only]` | one display sleep in three phases: normal / lanes + HPD detection off / normal | yes, restored |
| `rehearse_patch2.py LOG [SETTLE] [MAX_WAIT]` | parks the output like the patch, waits for the Mac's display to wake (seen on the Mac via `waitwake`), unparks | yes, restored |
| `rehearse_patch3.py LOG [SETTLE] [DEADLOCK_S]` | parks, then watches the Mac being unplugged and re-plugged; reports a deadlock if no display comes back | yes, restored |
| `waitwake.swift` | tiny helper: blocks until the Mac's displays wake (`swiftc -O -o research/waitwake research/waitwake.swift`) | no |

They run from the repository root, e.g. `python3 research/rtdwatch.py 190 --sleep-display 5`.

Useful addresses: `BB00` DP_PHY_CTRL, `BB01` main-link pattern, `BB70`-`BB7C` TX HPD block, XDATA `E78C`
TX state, `E75A` source state. See [../docs/FINDINGS.md](../docs/FINDINGS.md).

"""Alternating series during one display sleep: A normal (5 min) -> B lanes+HPD off (5 min) -> C normal (5 min).
Logs HPD/state changes (monitor wakes show up as HPD low/high in A and C). Restores BB00/BB70 before C
and again at the end. Volatile register writes only. usage: python3 research/series_test.py LOG [PHASE_SECONDS] [--lanes-only]
--lanes-only: phase B turns off only the main-link lanes (BB00), HPD detect (BB70) stays on."""
import sys, time, subprocess, datetime, os
logp = sys.argv[1]
LANES_ONLY = '--lanes-only' in sys.argv
args = [a for a in sys.argv if a != '--lanes-only']
P = float(args[2]) if len(args) > 2 else 300
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from revodok.vendor import i2c, rtddbg
logf = open(logp, 'a')
def out(m):
    l = f'{datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]} {m}'; print(l, flush=True); logf.write(l + '\n'); logf.flush()
WATCH = [0xBB70, 0xBB71, 0xBB7C, 0xBB00, 0xBB01, 0xE78C, 0xE75A]
st = {'s': None, 'wrote': False}
def sess():
    if st['s'] is None:
        s = rtddbg.DebugSession(i2c.MacAVI2C(0, address=rtddbg.DEBUG_ADDR), settle=0.015).__enter__(); s.self_check(); st['s'] = s
    return st['s']
def drop():
    try:
        if st['s']: st['s'].__exit__(None, None, None)
    except Exception: pass
    st['s'] = None
def stable(a):
    v = sess().read(a)
    for _ in range(5):
        w = sess().read(a)
        if w == v: return v
        v = w
    raise OSError(f'unstable {a:04X}')
def setbits(reg, bits, on, tries=60):
    for _ in range(tries):
        try:
            sess().self_check()  # FF23 must read 0x6A, else the firmware is busy and reads are garbage
            v = stable(reg)
            if reg == 0xBB00 and (v & 0x0F) != 0x0C: raise OSError(f'BB00 read {v:#04x} looks like garbage, not writing')
            sess().self_check()
            want = (v | bits) if on else (v & ~bits)
            if v == want: return v
            sess()._write_byte(reg, want); st['wrote'] = True; time.sleep(0.05); v2 = stable(reg)
            if (v2 & bits) == (bits if on else 0): out(f'{reg:04X} {v:#04x} -> {v2:#04x}'); return v2
        except Exception: drop(); time.sleep(0.5)
    out(f'!!! could not set {reg:04X} bits {bits:#04x} {"on" if on else "off"}'); return None
class Abort(Exception): pass
def watch(until, phase, hold_off=False):
    prev = {}; fails = 0
    while time.time() < until:
        try:
            cur = {a: stable(a) for a in WATCH}; fails = 0
            video = cur[0xE75A] == 0x01 and cur[0xBB01] == 0x42  # source present AND video pattern on the output
            if video and prev.get(0xE75A) == 0x01 and prev.get(0xBB01) == 0x42 and time.time() > t0 + 20:
                raise Abort('display woke (video on the output, 2 reads in a row), stopping reads')
            ch = [f'{a:04X}:' + (f'{prev[a]:#04x}' if a in prev else '--') + f'->{cur[a]:#04x}' for a in WATCH if prev.get(a) != cur[a]]
            if ch: out(f'[{phase}] ' + ' '.join(ch))
            prev = cur
            if hold_off and ((cur[0xBB70] & 0x80 and not LANES_ONLY) or cur[0xBB00] & 0xF0):
                out(f'[{phase}] firmware re-enabled, clearing again')
                if not LANES_ONLY: setbits(0xBB70, 0x80, False)
                setbits(0xBB00, 0xF0, False)
        except Abort: raise
        except Exception as e:
            fails += 1; out(f'[{phase}] read failed ({fails}): {e}'); drop(); time.sleep(0.5)
            if fails >= 10: raise Abort('10 failed reads in a row, stopping')
t0 = time.time()
try:
    subprocess.run(['pmset', 'displaysleepnow']); out(f'--- display sleep; phases of {P:.0f} s')
    out('=== PHASE A (normal) until ' + datetime.datetime.fromtimestamp(t0 + P).strftime('%H:%M:%S'))
    watch(t0 + P, 'A')
    out('=== PHASE B (' + ('lanes OFF only' if LANES_ONLY else 'lanes + HPD detect OFF') + ') until ' + datetime.datetime.fromtimestamp(t0 + 2 * P).strftime('%H:%M:%S'))
    if not LANES_ONLY: setbits(0xBB70, 0x80, False)
    setbits(0xBB00, 0xF0, False)
    watch(t0 + 2 * P, 'B', hold_off=True)
    out('=== restore before C'); setbits(0xBB00, 0xF0, True); setbits(0xBB70, 0x80, True)
    out('=== PHASE C (normal) until ' + datetime.datetime.fromtimestamp(t0 + 3 * P).strftime('%H:%M:%S'))
    watch(t0 + 3 * P, 'C')
except Abort as e:
    out(f'!!! ABORT: {e}')
finally:
    if st['wrote']:
        out('--- final restore'); setbits(0xBB00, 0xF0, True, tries=10); setbits(0xBB70, 0x80, True, tries=10)
    else: out('--- nothing was written, no restore needed')
    drop(); out('--- done')

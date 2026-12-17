"""Rehearsal 2 of the planned firmware patch (volatile register writes only), closer to the patch's timing.
1. Display sleep, wait SETTLE s, park with validated reads/writes: BB70 bit7 off, BB00 &= 0x0F.
   Remember the original BB00/BB70 and E78C. Then stop all dock traffic (no polling while parked).
2. Wait for the Mac's display to wake, detected on the Mac (./waitwake, CGDisplayIsAsleep), not via the dock.
3. Unpark at once with two blind writes, no reads in between: BB00 = orig, BB70 = orig. No forced retrain:
   writing E78C = 1 in rehearsal 1 left the TX state machine stuck in state 1 (its handler only runs on an HPD event).
4. One second later, check with validated reads that the writes took (retry the writes if not), then exit.
usage: python3 research/rehearse_patch2.py LOG [SETTLE] [MAX_WAIT]"""
import sys, time, subprocess, datetime, os
logp = sys.argv[1]
SETTLE = float(sys.argv[2]) if len(sys.argv) > 2 else 15
MAX_WAIT = float(sys.argv[3]) if len(sys.argv) > 3 else 900
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from revodok.vendor import i2c, rtddbg
logf = open(logp, 'a')
def out(m):
    l = f'{datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]} {m}'; print(l, flush=True); logf.write(l + '\n'); logf.flush()
st = {'s': None}
def sess():
    if st['s'] is None:
        s = rtddbg.DebugSession(i2c.MacAVI2C(0, address=rtddbg.DEBUG_ADDR), settle=0.015).__enter__(); s.self_check(); st['s'] = s
    return st['s']
def drop():
    try:
        if st['s']: st['s'].__exit__(None, None, None)
    except Exception: pass
    st['s'] = None
def vread(a):
    s = sess(); s.self_check(); v = s.read(a)
    for _ in range(5):
        w = s.read(a)
        if w == v: break
        v = w
    else: raise OSError(f'unstable {a:04X}')
    s.self_check(); return v
def try_(f, tries=20):
    for _ in range(tries):
        try: return f()
        except Exception as e: out(f'retry: {e}'); drop(); time.sleep(0.5)
    raise RuntimeError('gave up after retries')
orig = {}
def park():
    b70, b00, e78c = vread(0xBB70), vread(0xBB00), vread(0xE78C)
    if (b00 & 0x0F) != 0x0C or not (b70 & 0x80) or (e78c & 7) != 3:
        raise OSError(f'unexpected state BB00 {b00:#04x} BB70 {b70:#04x} E78C {e78c:#04x}, not parking')
    orig.update(BB00=b00, BB70=b70, E78C=e78c)
    sess()._write_byte(0xBB70, b70 & 0x7F); sess()._write_byte(0xBB00, b00 & 0x0F); time.sleep(0.05)
    got = (vread(0xBB70), vread(0xBB00)); out(f'parked: BB70 {b70:#04x}->{got[0]:#04x}, BB00 {b00:#04x}->{got[1]:#04x} (E78C {e78c:#04x})')
    if got != (b70 & 0x7F, b00 & 0x0F): raise OSError('park did not take')
def unpark_blind():
    s = sess()
    s._write_byte(0xBB00, orig['BB00']); s._write_byte(0xBB70, orig['BB70'])
def check():
    b00, b70 = vread(0xBB00), vread(0xBB70)
    out(f'check: BB00 {b00:#04x}, BB70 {b70:#04x}')
    return (b00 & 0xF0) == 0xF0 and (b70 & 0x80)
subprocess.run(['pmset', 'displaysleepnow']); out(f'--- display sleep; parking in {SETTLE:.0f} s')
time.sleep(SETTLE)
try:
    try_(park)
    sess()  # keep the debug session open but idle, so the unpark writes go out without a handshake
    out('=== PARKED; no dock traffic now, waiting for the Mac display to wake (detected on the Mac)')
    try:
        subprocess.run([os.path.join(here, 'waitwake')], timeout=MAX_WAIT, check=True, capture_output=True)
        out('=== Mac display woke: unparking (2 blind writes)')
        try:
            unpark_blind(); out('unpark writes sent')
        except Exception as e:
            out(f'unpark write failed: {e}; retrying with a fresh session'); drop(); try_(unpark_blind)
    except subprocess.TimeoutExpired:
        out('--- no wake within MAX_WAIT; restoring (no retrain)')
        try_(lambda: (sess()._write_byte(0xBB00, orig['BB00']), sess()._write_byte(0xBB70, orig['BB70'])))
    time.sleep(1.0)
    for i in range(3):
        try:
            if try_(check, tries=10): out('=== unpark confirmed'); break
            out('unpark not in place, writing again'); try_(unpark_blind)
        except Exception as e: out(f'check failed: {e}')
        time.sleep(1.0)
finally:
    drop(); out('--- done (debug mode exited)')

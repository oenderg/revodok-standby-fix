"""Rehearsal 3 of the planned patch: Mac unplugged and re-plugged while the dock is parked (volatile writes only).
1. Display sleep, wait SETTLE s, park (validated): BB70 bit7 off, BB00 &= 0x0F. Then no dock traffic.
2. Log USB (dock hub, Genesys 0x05e3) and the external display service (IOAVService) as the user unplugs and re-plugs.
3. As soon as the display service is back (the dock announced a display to the freshly connected Mac),
   unpark the way the patch would: BB00 = orig, BB70 = orig, then verify.
   If the dock's USB is back but no display service shows up within DEADLOCK_S, report a deadlock
   (the volatile writes are cleared by a dock power cycle).
usage: python3 research/rehearse_patch3.py LOG [SETTLE] [DEADLOCK_S]"""
import sys, time, subprocess, datetime, os
logp = sys.argv[1]
SETTLE = float(sys.argv[2]) if len(sys.argv) > 2 else 15
DEADLOCK_S = float(sys.argv[3]) if len(sys.argv) > 3 else 60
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
def dock_usb():
    r = subprocess.run(['ioreg', '-p', 'IOUSB', '-l', '-w0'], capture_output=True, text=True).stdout
    return '"idVendor" = 1507' in r
def av_service():
    try: i2c.MacAVI2C(0, address=rtddbg.DEBUG_ADDR); return True
    except OSError: return False
orig = {}
def park():
    b70, b00, e78c = vread(0xBB70), vread(0xBB00), vread(0xE78C)
    if (b00 & 0x0F) != 0x0C or not (b70 & 0x80) or (e78c & 7) != 3:
        raise OSError(f'unexpected state BB00 {b00:#04x} BB70 {b70:#04x} E78C {e78c:#04x}, not parking')
    orig.update(BB00=b00, BB70=b70)
    sess()._write_byte(0xBB70, b70 & 0x7F); sess()._write_byte(0xBB00, b00 & 0x0F); time.sleep(0.05)
    got = (vread(0xBB70), vread(0xBB00)); out(f'parked: BB70 {b70:#04x}->{got[0]:#04x}, BB00 {b00:#04x}->{got[1]:#04x}')
    if got != (b70 & 0x7F, b00 & 0x0F): raise OSError('park did not take')
def unpark():
    s = sess(); s._write_byte(0xBB00, orig['BB00']); s._write_byte(0xBB70, orig['BB70'])
def check():
    b00, b70 = vread(0xBB00), vread(0xBB70); out(f'check: BB00 {b00:#04x}, BB70 {b70:#04x}')
    return b00 == orig['BB00'] and b70 == orig['BB70']
subprocess.run(['pmset', 'displaysleepnow']); out(f'--- display sleep; parking in {SETTLE:.0f} s')
time.sleep(SETTLE)
try:
    try_(park); drop()
    out('=== PARKED; no dock traffic. Waiting for the Mac to be unplugged (USB + display service gone)')
    usb, av = True, True; t_usb_back = None; phase = 'wait-unplug'
    while True:
        u, a = dock_usb(), av_service()
        if (u, a) != (usb, av): out(f'dock USB {"present" if u else "gone"}, display service {"present" if a else "gone"}')
        usb, av = u, a
        if phase == 'wait-unplug' and not u and not a:
            phase = 'wait-replug'; out('=== unplugged; waiting for the re-plug')
        elif phase == 'wait-replug' and u:
            if t_usb_back is None: t_usb_back = time.time(); out('=== dock USB back')
            if a:
                out(f'=== display service back {time.time() - t_usb_back:.1f} s after USB: the dock announced a display while parked')
                break
            if time.time() - t_usb_back > DEADLOCK_S:
                out(f'!!! DEADLOCK: dock USB back for {DEADLOCK_S:.0f} s but no display service (parked dock announces no display)'); sys.exit(2)
        time.sleep(0.3)
    try_(unpark); out('unpark writes sent')
    time.sleep(1.0)
    for i in range(3):
        try:
            if try_(check, tries=10): out('=== unpark confirmed'); break
            out('unpark not in place, writing again'); try_(unpark)
        except Exception as e: out(f'check failed: {e}')
        time.sleep(1.0)
finally:
    drop(); out('--- done (debug mode exited)')

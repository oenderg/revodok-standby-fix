"""Read-only logger for the Revodok's Realtek DP hub over the 0x35 debug interface.

Polls the DP output's HPD block (BB70-BB7C) and AUX block (BDA0-BDB2) and prints every
change with a timestamp. Uses only the read-only DebugSession (bundled copy from doublegate/switch2-hub-patcher).
Optional: --sleep-display N puts the Mac's display to sleep after N s.

usage: python3 research/rtdwatch.py SECONDS [--sleep-display N] [--log FILE]
"""
import sys, time, subprocess, datetime, os
seconds = float(sys.argv[1])
sleep_after = float(sys.argv[sys.argv.index('--sleep-display') + 1]) if '--sleep-display' in sys.argv else None
logf = open(sys.argv[sys.argv.index('--log') + 1], 'a') if '--log' in sys.argv else None
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from revodok.vendor import i2c, rtddbg

ADDRS = list(range(0xBB70, 0xBB7D)) + list(range(0xBDA0, 0xBDB3))
if '--addrs' in sys.argv:  # comma-separated hex list
    ADDRS = [int(x, 16) for x in sys.argv[sys.argv.index('--addrs') + 1].split(',')]
elif '--fast' in sys.argv:  # key registers only, ~1 s per pass
    ADDRS = [0xBB70, 0xBB71, 0xBB7A, 0xBB7B, 0xBB7C, 0xBDA2, 0xBDA4, 0xBDA5, 0xBDA6, 0xBDA7, 0xBDA9, 0xBDAD, 0xBDAE, 0xBDB1]
def out(msg):
    line = f'{datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]} {msg}'
    print(line, flush=True)
    if logf: logf.write(line + '\n'); logf.flush()

start = time.time(); slept = False; prev = {}; session = None; t = None; fails = 0
while time.time() - start < seconds:
    if sleep_after is not None and not slept and time.time() - start >= sleep_after:
        subprocess.run(['pmset', 'displaysleepnow']); slept = True; out('--- display sleep requested')
    try:
        if session is None:
            t = i2c.MacAVI2C(0, address=rtddbg.DEBUG_ADDR)
            session = rtddbg.DebugSession(t, settle=0.015).__enter__(); session.self_check()
            if fails: out(f'--- reconnected after {fails} failed attempts'); fails = 0
        cur = {}
        for a in ADDRS:  # accept a value only when two consecutive reads agree (stale replies)
            v1 = session.read(a)
            for _ in range(4):
                v2 = session.read(a)
                if v2 == v1: break
                v1 = v2
            cur[a] = v1
        changed = [f'{a:04X}:' + (f'{prev[a]:#04x}' if a in prev else '--') + f'->{cur[a]:#04x}' for a in ADDRS if prev.get(a) != cur[a]]
        if changed: out(' '.join(changed))
        prev = cur
    except Exception as e:
        fails += 1
        if fails in (1, 10) or fails % 100 == 0: out(f'--- read failed ({fails}): {e}')
        try:
            if session: session.__exit__(None, None, None)
        except Exception: pass
        session = None
        time.sleep(0.5)
if session: session.__exit__(None, None, None)
out('--- done')

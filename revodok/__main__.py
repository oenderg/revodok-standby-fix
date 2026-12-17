"""revodok-standby-fix command line.

  python3 -m revodok probe                       read-only: flash ID and status over ISP
  python3 -m revodok dump OUT.bin                read-only: two whole-chip reads that must match
  python3 -m revodok build STOCK.bin OUT.bin     offline: build the patched image from your stock dump
  python3 -m revodok check IMAGE.bin             offline: identify an image, emulate the stub if patched
  python3 -m revodok flash CURRENT.bin TARGET.bin --check-only | --yes-flash [--resume]
        move the chip from CURRENT to TARGET (stock -> patched, or patched -> stock to undo the patch)

ISP runs over the DP AUX channel of the dock's video connection: on macOS (Apple silicon) through IOAVService,
with the Revodok connected to the Mac and a monitor on the dock's DP port. See README.md before flashing.
"""
import argparse
import os
import sys
import time

from . import emu, patch
from .vendor import i2c, rtdisp

CHIP_ID = bytes.fromhex('c46015')  # the 2 MiB SPI flash in the tested dock
STATUS_PROTECT = 0x9C  # SRP0 + BP2..BP0


def log(m):
    print(time.strftime('%H:%M:%S'), m, flush=True)


def isp_session():
    # Leave GPIO 88 alone: switch2-hub-patcher drives it as the flash write-protect pin on its board;
    # the wiring on the Revodok is unknown, and with status 0x00 (no block protection) WP# doesn't matter.
    rtdisp.RealtekISP.gpio88 = lambda self, value: None
    t = i2c.MacAVI2C(0, address=rtdisp.ISP_ADDR)
    log(f'transport {t.name}')
    return rtdisp.RealtekISP(t, log=log, reset_mcu=True)


def check_chip(isp):
    ident, status = isp.rdid(), isp.status()
    log(f'flash ID {ident.hex()}, status {status:#04x}')
    if ident != CHIP_ID:
        raise SystemExit(f'unexpected flash ID {ident.hex()} (expected {CHIP_ID.hex()}); stopping')
    if status & STATUS_PROTECT:
        raise SystemExit('flash block protection is set; stopping')


def cmd_probe(_a):
    with isp_session() as isp:
        check_chip(isp)
        head = isp.read(0, 64)
        log('first 64 bytes: ' + head.hex(' '))
    log('left ISP (MCU reset)')


def cmd_dump(a):
    if os.path.exists(a.out):
        raise SystemExit(f'{a.out} exists; not overwriting')
    with isp_session() as isp:
        check_chip(isp)
        reads = []
        for n in (1, 2):
            t0, last = time.time(), [0]

            def prog(done, n=n, t0=t0, last=last):
                if done - last[0] >= patch.FLASH_SIZE // 10 or done == patch.FLASH_SIZE:
                    last[0] = done
                    log(f'read {n}: {done * 100 // patch.FLASH_SIZE}% ({time.time() - t0:.0f} s)')
            reads.append(isp.read_range(0, patch.FLASH_SIZE, prog))
        if reads[0] != reads[1]:
            raise SystemExit('the two reads differ; not saving (try again)')
    with open(a.out, 'xb') as f:
        f.write(reads[0])
    sha = patch.sha256(reads[0])
    log(f'saved {a.out}, sha256 {sha} ({patch.KNOWN.get(sha, "UNKNOWN firmware: the patch does not support it")})')


def cmd_build(a):
    stock = open(a.stock, 'rb').read()
    try:
        out = patch.apply(stock)
    except ValueError as e:
        raise SystemExit(str(e))
    if patch.sha256(out) != patch.PATCHED_SHA256:
        raise SystemExit(f'output {patch.sha256(out)} is not the tested image; not saving')
    with open(a.out, 'xb') as f:
        f.write(out)
    secs = patch.changed_sectors(stock, out)
    print(f'wrote {a.out}: sha256 {patch.sha256(out)} (park patch v3, the tested image)')
    print(f'{sum(1 for i in range(len(out)) if out[i] != stock[i])} bytes changed, in sectors '
          + ', '.join(f'{s:#07x}' for s in secs))


def cmd_check(a):
    img = open(a.image, 'rb').read()
    sha = patch.sha256(img)
    print(f'{a.image}: sha256 {sha} -> {patch.KNOWN.get(sha, "unknown")}')
    bank = img[patch.BANK_BASE:patch.BANK_BASE + 0x10000] if sha == patch.PATCHED_SHA256 else emu.synthetic_bank()
    print('emulating the stub from ' + ('this image' if sha == patch.PATCHED_SHA256 else 'a synthetic bank'))
    bad = 0
    for ok, desc, x, r in emu.check(bank):
        bad += not ok
        print(f'  {"ok  " if ok else "FAIL"} {desc:36s} BB70 {x[emu.BB70]:#04x}->{r[emu.BB70]:#04x}  '
              f'BB00 {x[emu.BB00]:#04x}->{r[emu.BB00]:#04x}')
    print('all cases pass' if not bad else f'{bad} case(s) FAILED')
    sys.exit(1 if bad else 0)


def write_sector(isp, s, data, attempts=3):
    for n in range(1, attempts + 1):
        isp.erase_sector(s)
        isp.program(s, data)
        got = isp.read(s, patch.SECTOR)
        if got == data:
            log(f'  {s:#07x} written and verified (attempt {n})')
            return True
        log(f'  {s:#07x} verify FAILED, {sum(1 for x, y in zip(got, data) if x != y)} bytes differ (attempt {n})')
    return False


def cmd_flash(a):
    if not a.check_only and not a.yes_flash:
        raise SystemExit('add --check-only (read-only dry run) or --yes-flash')
    cur, tgt = open(a.current, 'rb').read(), open(a.target, 'rb').read()
    for img, role in ((cur, 'CURRENT'), (tgt, 'TARGET')):
        if len(img) != patch.FLASH_SIZE or patch.sha256(img) not in patch.KNOWN:
            raise SystemExit(f'{role} is not a known image (stock or park patch v3)')
    secs = patch.changed_sectors(cur, tgt)
    if not secs:
        raise SystemExit('CURRENT and TARGET are identical; nothing to do')
    hook_sector = (patch.BANK_BASE + patch.HOOK) // patch.SECTOR * patch.SECTOR
    to_patched = patch.sha256(tgt) == patch.PATCHED_SHA256
    # Patching: stub sector first (unused by stock code), hook last. Undoing: hook first, then the stub.
    order = sorted(secs, key=lambda s: (s == hook_sector) if to_patched else (s != hook_sector))
    log(f'{patch.KNOWN[patch.sha256(cur)]} -> {patch.KNOWN[patch.sha256(tgt)]}; sectors in order: '
        + ', '.join(f'{s:#07x}' for s in order))
    with isp_session() as isp:
        check_chip(isp)
        todo = []
        for s in order:
            live = isp.read(s, patch.SECTOR)
            if live == tgt[s:s + patch.SECTOR]:
                log(f'  {s:#07x} already holds the target, skipping')
            elif live == cur[s:s + patch.SECTOR]:
                todo.append(s)
            elif a.resume:
                log(f'  {s:#07x} is neither CURRENT nor TARGET (interrupted write?), --resume: rewriting')
                todo.append(s)
            else:
                raise SystemExit(f'sector {s:#07x} on the chip is neither CURRENT nor TARGET; nothing written '
                                 '(use --resume after a failed run)')
        log('pre-check ok; sectors to write: ' + (', '.join(f'{s:#07x}' for s in todo) or 'none'))
        if a.check_only:
            log('check-only: nothing written')
        else:
            log('writing now - do not unplug or power off anything')
            for s in todo:
                if not write_sector(isp, s, tgt[s:s + patch.SECTOR]):
                    log(f'!!! could not write {s:#07x}; putting the CURRENT content back')
                    if not write_sector(isp, s, cur[s:s + patch.SECTOR], attempts=5):
                        log(f'!!! {s:#07x} is neither CURRENT nor TARGET. Staying in ISP (no MCU reset). '
                            'DO NOT power-cycle the dock; run the same command again with --resume.')
                        os._exit(3)
                    raise SystemExit(f'{s:#07x} restored; the change was not installed')
            log('re-reading the whole chip (about 6 min)...')
            last = [0]

            def prog(done):
                if done - last[0] >= patch.FLASH_SIZE // 10 or done == patch.FLASH_SIZE:
                    last[0] = done
                    log(f'  re-read {done * 100 // patch.FLASH_SIZE}%')
            final = isp.read_range(0, patch.FLASH_SIZE, prog)
            if final != tgt:
                bad = [i for i in range(len(final)) if final[i] != tgt[i]]
                log(f'!!! re-read differs from TARGET in {len(bad)} bytes (first {bad[0]:#07x}). Staying in ISP. '
                    'DO NOT power-cycle; run the same command again with --resume.')
                os._exit(3)
            log(f'whole chip matches TARGET ({patch.sha256(final)})')
    log('left ISP (MCU reset)' + ('' if a.check_only else ': the new firmware is running'))


def main(argv=None):
    p = argparse.ArgumentParser(prog='python3 -m revodok', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('probe').set_defaults(fn=cmd_probe)
    d = sub.add_parser('dump'); d.add_argument('out'); d.set_defaults(fn=cmd_dump)
    b = sub.add_parser('build'); b.add_argument('stock'); b.add_argument('out'); b.set_defaults(fn=cmd_build)
    c = sub.add_parser('check'); c.add_argument('image'); c.set_defaults(fn=cmd_check)
    f = sub.add_parser('flash')
    f.add_argument('current'); f.add_argument('target')
    f.add_argument('--check-only', action='store_true'); f.add_argument('--yes-flash', action='store_true')
    f.add_argument('--resume', action='store_true')
    f.set_defaults(fn=cmd_flash)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == '__main__':
    main()

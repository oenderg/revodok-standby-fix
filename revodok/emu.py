"""Minimal 8051 emulator for the stub: only the opcodes the stub uses. Runs the stub's machine code against
a dict of XDATA/register values and returns the values afterwards. Used by the tests and by `check`."""
from . import patch

E78C, E75A, BB70, BB00 = 0xE78C, 0xE75A, 0xBB70, 0xBB00


def run(code, xdata, org=patch.STUB, limit=200):
    """`code` is a 64 KiB bank image (code space as the MCU sees it while bank 3 is mapped)."""
    x = dict(xdata)
    a = b = dptr = 0
    pc = org
    for _ in range(limit):
        op = code[pc]

        def rel(off):
            return pc + off + ((code[pc + off - 1] ^ 0x80) - 0x80)

        if op == 0x90:
            dptr = code[pc + 1] << 8 | code[pc + 2]; pc += 3
        elif op == 0xE0:
            a = x.get(dptr, 0); pc += 1
        elif op == 0xF0:
            x[dptr] = a; pc += 1
        elif op == 0x54:
            a &= code[pc + 1]; pc += 2
        elif op == 0x44:
            a |= code[pc + 1]; pc += 2
        elif op == 0x64:
            a ^= code[pc + 1]; pc += 2
        elif op == 0x45 and code[pc + 1] == 0xF0:
            a |= b; pc += 2
        elif op == 0xF5 and code[pc + 1] == 0xF0:
            b = a; pc += 2
        elif op == 0xE5 and code[pc + 1] == 0xF0:
            a = b; pc += 2
        elif op == 0x03:
            a = ((a >> 1) | (a << 7)) & 0xFF; pc += 1
        elif op == 0x93:
            a = code[(a + dptr) & 0xFFFF]; pc += 1
        elif op == 0x20 and code[pc + 1] == 0xE7:
            pc = rel(3) if a & 0x80 else pc + 3
        elif op == 0x60:
            pc = rel(2) if a == 0 else pc + 2
        elif op == 0x70:
            pc = rel(2) if a != 0 else pc + 2
        elif op == 0x80:
            pc = rel(2)
        elif op == 0x02:
            target = code[pc + 1] << 8 | code[pc + 2]
            if target != patch.RESUME or dptr != 0xDE6D:
                raise AssertionError(f'stub left to {target:#06x} with DPTR {dptr:#06x}')
            return x
        else:
            raise ValueError(f'unsupported opcode {op:#04x} at {pc:#06x}')
    raise RuntimeError('stub did not finish')


# (description, inputs, expected BB70, expected BB00)
CASES = [
    ('link up, video', {E78C: 0x03, BB70: 0xAC, BB00: 0xFC, E75A: 1}, 0xAC, 0xFC),
    ('link up, no source -> park', {E78C: 0x03, BB70: 0xAC, BB00: 0xFC, E75A: 0}, 0x2C, 0x0C),
    ('parked, still no source', {E78C: 0x03, BB70: 0x2C, BB00: 0x0C, E75A: 0}, 0x2C, 0x0C),
    ('parked, source back -> unpark', {E78C: 0x03, BB70: 0x2C, BB00: 0x0C, E75A: 1}, 0xAC, 0xFC),
    ('parked, source state 2 -> unpark', {E78C: 0x03, BB70: 0x2C, BB00: 0x0C, E75A: 2}, 0xAC, 0xFC),
    ('parked, left state 3 -> unpark', {E78C: 0x01, BB70: 0x2C, BB00: 0x0C, E75A: 0}, 0xAC, 0xFC),
    ('parked, 2-lane link -> unpark', {E78C: 0x03, BB70: 0x2C, BB00: 0x08, E75A: 1}, 0xAC, 0x38),
    ('parked, 1-lane link -> unpark', {E78C: 0x03, BB70: 0x2C, BB00: 0x04, E75A: 1}, 0xAC, 0x14),
    ('power-on: all zero, state 0', {E78C: 0x00, BB70: 0x00, BB00: 0x00, E75A: 0}, 0x00, 0x00),
    ('state 0, HPD detect off, no lanes', {E78C: 0x00, BB70: 0x28, BB00: 0x00, E75A: 0}, 0x28, 0x00),
    ('training (state 2), no source', {E78C: 0x02, BB70: 0xAC, BB00: 0xFC, E75A: 0}, 0xAC, 0xFC),
    ('upper bits of E78C ignored', {E78C: 0x0B, BB70: 0xAC, BB00: 0xFC, E75A: 0}, 0x2C, 0x0C),
    ('other BB00 bits kept on park', {E78C: 0x03, BB70: 0xAC, BB00: 0xFE, E75A: 0}, 0x2C, 0x0E),
]


def check(bank_code):
    """Run all CASES; returns a list of (ok, description, inputs, result)."""
    results = []
    for desc, x, want70, want00 in CASES:
        r = run(bank_code, x)
        ok = r[BB70] == want70 and r[BB00] == want00 and r[E78C] == x[E78C] and r[E75A] == x[E75A]
        results.append((ok, desc, x, r))
    return results


def synthetic_bank():
    """A 64 KiB bank with the stub at STUB and nothing else (no vendor code), for offline tests."""
    code = bytearray(b'\xFF' * 0x10000)
    stub, _ = patch.assemble()
    code[patch.STUB:patch.STUB + len(stub)] = stub
    return bytes(code)

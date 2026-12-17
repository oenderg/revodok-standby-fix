"""The "park the DP output while there is no source" patch for the UGREEN Revodok Pro 2111 (CM886).

Patch v3, bank 3 of the Realtek DP branch firmware (2 MiB SPI flash, Keil C51 code banking, 64 KiB per bank):

  hook  7401  mov dptr,#0xDE6D  ->  ljmp 0xFF00
        (7401 is the DP-TX state machine, entered on every main-loop pass in every TX state)
  stub  FF00  state = XDATA[E78C] & 7                       (TX state, 3 = link up)
              parked = BB70.7 == 0 and BB00[7:4] == 0 and BB00[3:2] != 0
              if parked and (state != 3 or XDATA[E75A] != 0):    unpark
                  BB00 = (BB00 & 0x0F) | lane mask for BB00[3:2]  (1/2/4 lanes -> 0x10/0x30/0xF0)
                  BB70 |= 0x80                                    (HPD detection back on)
              elif not parked and state == 3 and XDATA[E75A] == 0: park
                  BB70 &= 0x7F                                    (ignore the monitor's HPD pulses)
                  BB00 &= 0x0F                                    (lanes off: stop the idle pattern)
              mov dptr,#0xDE6D ; ljmp 0x7404                      (the replaced instruction, then back)

XDATA[E75A] is the firmware's source state (0 = no source). BB00 is DP_PHY_CTRL (lanes routed to the analog
PHY, lane count), BB70 is the TX HPD control (bit 7 = HPD detection enable). The stub only uses A, B, DPTR
and flags. See docs/FINDINGS.md for how this was found and tested.
"""
import hashlib

FLASH_SIZE = 0x200000
SECTOR = 0x1000

# The only firmware this was developed and tested on (dump of a CM886 / P/N 55766 bought in Nov 2026).
STOCK_SHA256 = '56ab0680d4af9df954428e5ce735393aa209d4e6caf1449372efa787233ef984'
# Output of build() on that dump; flashed and tested on 2026-12-17.
PATCHED_SHA256 = 'a80184d15d3293cd46d3958a1e94f1db6b679c9367d17e0a07c3915fdf5a583a'
KNOWN = {STOCK_SHA256: 'stock', PATCHED_SHA256: 'park patch v3'}

BANK = 3
BANK_BASE = BANK * 0x10000
HOOK = 0x7401
HOOK_ORIG = bytes([0x90, 0xDE, 0x6D])  # mov dptr,#0xDE6D
RESUME = 0x7404
STUB = 0xFF00  # bank 3 is erased (0xFF) from FEE6 to the end; leave a margin

PROGRAM = [
    ('mov_dptr', 0xE78C), ('movx_a_dptr',), ('anl_a', 0x07), ('mov_b_a',),          # B = TX state
    ('mov_dptr', 0xBB70), ('movx_a_dptr',), ('jb_acc7', 'notparked'),
    # "parked by us" = HPD detect off AND lanes off AND a lane count set; after power-on and in TX state 0
    # the lane count is 0, so the firmware's own states never match
    ('mov_dptr', 0xBB00), ('movx_a_dptr',), ('anl_a', 0xF0), ('jnz', 'notparked'),
    ('movx_a_dptr',), ('anl_a', 0x0C), ('jz', 'notparked'),
    # parked: unpark if the link left state 3 or a source is back
    ('mov_a_b',), ('xrl_a', 0x03), ('jnz', 'unpark'),
    ('mov_dptr', 0xE75A), ('movx_a_dptr',), ('jz', 'done'),
    ('label', 'unpark'),
    ('mov_dptr', 0xBB00), ('movx_a_dptr',), ('rr_a',), ('rr_a',), ('anl_a', 0x03),
    ('mov_dptr', 'lanemask'), ('movc_a_dptr',), ('mov_b_a',),
    ('mov_dptr', 0xBB00), ('movx_a_dptr',), ('anl_a', 0x0F), ('orl_a_b',), ('movx_dptr_a',),
    ('mov_dptr', 0xBB70), ('movx_a_dptr',), ('orl_a', 0x80), ('movx_dptr_a',),
    ('sjmp', 'done'),
    ('label', 'notparked'),
    # park only with the link up (state 3) and no source
    ('mov_a_b',), ('xrl_a', 0x03), ('jnz', 'done'),
    ('mov_dptr', 0xE75A), ('movx_a_dptr',), ('jnz', 'done'),
    ('mov_dptr', 0xBB70), ('movx_a_dptr',), ('anl_a', 0x7F), ('movx_dptr_a',),
    ('mov_dptr', 0xBB00), ('movx_a_dptr',), ('anl_a', 0x0F), ('movx_dptr_a',),
    ('label', 'done'),
    ('mov_dptr', 0xDE6D),   # the instruction the hook replaced
    ('ljmp', RESUME),
    ('label', 'lanemask'),
    ('db', [0xF0, 0x10, 0x30, 0xF0]),  # lane_num 00 (reserved -> all), 01 = 1 lane, 10 = 2 lanes, 11 = 4 lanes
]

_SIZE = {'mov_dptr': 3, 'movx_a_dptr': 1, 'movx_dptr_a': 1, 'jb_acc7': 3, 'jz': 2, 'jnz': 2, 'sjmp': 2,
         'rr_a': 1, 'anl_a': 2, 'orl_a': 2, 'xrl_a': 2, 'mov_a_b': 2, 'movc_a_dptr': 1, 'mov_b_a': 2,
         'orl_a_b': 2, 'ljmp': 3, 'label': 0}


def assemble(org=STUB, program=PROGRAM):
    """Tiny two-pass assembler for the handful of 8051 instructions the stub uses. Returns (bytes, labels)."""
    labels, pc = {}, org
    for ins in program:
        if ins[0] == 'label':
            labels[ins[1]] = pc
        pc += len(ins[1]) if ins[0] == 'db' else _SIZE[ins[0]]
    out, pc = bytearray(), org

    def rel(target, next_pc):
        d = labels[target] - next_pc
        if not -128 <= d <= 127:
            raise ValueError('relative jump out of range')
        return d & 0xFF

    for ins in program:
        op = ins[0]
        if op == 'label':
            continue
        if op == 'db':
            b = bytes(ins[1])
        elif op == 'mov_dptr':
            v = labels[ins[1]] if isinstance(ins[1], str) else ins[1]
            b = bytes([0x90, v >> 8, v & 0xFF])
        elif op == 'movx_a_dptr':
            b = b'\xE0'
        elif op == 'movx_dptr_a':
            b = b'\xF0'
        elif op == 'movc_a_dptr':
            b = b'\x93'
        elif op == 'rr_a':
            b = b'\x03'
        elif op == 'anl_a':
            b = bytes([0x54, ins[1]])
        elif op == 'orl_a':
            b = bytes([0x44, ins[1]])
        elif op == 'xrl_a':
            b = bytes([0x64, ins[1]])
        elif op == 'mov_b_a':
            b = b'\xF5\xF0'  # mov B, A
        elif op == 'mov_a_b':
            b = b'\xE5\xF0'  # mov A, B
        elif op == 'orl_a_b':
            b = b'\x45\xF0'  # orl A, B
        elif op == 'jb_acc7':
            b = bytes([0x20, 0xE7, rel(ins[1], pc + 3)])  # jb ACC.7
        elif op == 'jz':
            b = bytes([0x60, rel(ins[1], pc + 2)])
        elif op == 'jnz':
            b = bytes([0x70, rel(ins[1], pc + 2)])
        elif op == 'sjmp':
            b = bytes([0x80, rel(ins[1], pc + 2)])
        elif op == 'ljmp':
            b = bytes([0x02, ins[1] >> 8, ins[1] & 0xFF])
        else:
            raise ValueError(op)
        out += b
        pc += len(b)
    return bytes(out), labels


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def apply(image, check_hash=True):
    """Return the patched copy of `image` (bytes). Refuses unless the input is the known stock image (when
    check_hash), the hook bytes match and the stub area is erased."""
    img = bytearray(image)
    if len(img) != FLASH_SIZE:
        raise ValueError(f'image is {len(img)} bytes, expected {FLASH_SIZE}')
    if check_hash and sha256(img) != STOCK_SHA256:
        raise ValueError(f'not the supported stock firmware (sha256 {sha256(img)}); refusing to patch')
    stub, _ = assemble()
    h, s = BANK_BASE + HOOK, BANK_BASE + STUB
    if bytes(img[h:h + 3]) != HOOK_ORIG:
        raise ValueError(f'hook bytes at {h:#07x} are {bytes(img[h:h + 3]).hex()}, expected {HOOK_ORIG.hex()}')
    if any(x != 0xFF for x in img[s:s + len(stub)]):
        raise ValueError('stub area is not erased')
    if STUB + len(stub) > 0x10000:
        raise ValueError('stub does not fit in the bank')
    img[h:h + 3] = bytes([0x02, STUB >> 8, STUB & 0xFF])  # ljmp STUB
    img[s:s + len(stub)] = stub
    return bytes(img)


def changed_sectors(a, b):
    if len(a) != len(b):
        raise ValueError('images differ in size')
    return sorted({i // SECTOR * SECTOR for i in range(len(a)) if a[i] != b[i]})

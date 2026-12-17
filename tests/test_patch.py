"""Offline tests. No vendor firmware needed: they use synthetic images. The dump-gated test runs only when
REVODOK_STOCK_DUMP points at your own stock dump."""
import os
import unittest

from revodok import emu, patch


def synthetic_image():
    img = bytearray(b'\x00' * patch.FLASH_SIZE)
    h = patch.BANK_BASE + patch.HOOK
    img[h:h + 3] = patch.HOOK_ORIG
    s = patch.BANK_BASE + 0xFEE6
    img[s:patch.BANK_BASE + 0x10000] = b'\xFF' * (0x10000 - 0xFEE6)
    return bytes(img)


class TestStub(unittest.TestCase):
    def test_assembles_to_known_size(self):
        stub, labels = patch.assemble()
        self.assertEqual(len(stub), 108)
        self.assertEqual(labels['done'] + 6, labels['lanemask'])  # mov dptr + ljmp just before the table
        self.assertEqual(stub[-7:-4], bytes([0x02, 0x74, 0x04]))  # ljmp RESUME

    def test_emulated_cases(self):
        for ok, desc, x, r in emu.check(emu.synthetic_bank()):
            with self.subTest(desc):
                self.assertTrue(ok, f'{desc}: in {x}, out {r}')


class TestApply(unittest.TestCase):
    def test_apply_synthetic(self):
        img = synthetic_image()
        out = patch.apply(img, check_hash=False)
        h, s = patch.BANK_BASE + patch.HOOK, patch.BANK_BASE + patch.STUB
        self.assertEqual(out[h:h + 3], bytes([0x02, 0xFF, 0x00]))
        stub, _ = patch.assemble()
        self.assertEqual(out[s:s + len(stub)], stub)
        self.assertEqual(patch.changed_sectors(img, out), [0x37000, 0x3F000])
        results = emu.check(out[patch.BANK_BASE:patch.BANK_BASE + 0x10000])
        self.assertTrue(all(ok for ok, *_ in results))

    def test_refuses_unknown_firmware(self):
        with self.assertRaises(ValueError):
            patch.apply(synthetic_image())  # hash check on

    def test_refuses_wrong_hook_bytes(self):
        img = bytearray(synthetic_image())
        img[patch.BANK_BASE + patch.HOOK] = 0x12
        with self.assertRaises(ValueError):
            patch.apply(bytes(img), check_hash=False)

    def test_refuses_used_stub_area(self):
        img = bytearray(synthetic_image())
        img[patch.BANK_BASE + patch.STUB + 10] = 0x00
        with self.assertRaises(ValueError):
            patch.apply(bytes(img), check_hash=False)


@unittest.skipUnless(os.environ.get('REVODOK_STOCK_DUMP'), 'set REVODOK_STOCK_DUMP to your stock dump')
class TestRealDump(unittest.TestCase):
    def test_build_matches_tested_image(self):
        stock = open(os.environ['REVODOK_STOCK_DUMP'], 'rb').read()
        self.assertEqual(patch.sha256(stock), patch.STOCK_SHA256)
        out = patch.apply(stock)
        self.assertEqual(patch.sha256(out), patch.PATCHED_SHA256)


if __name__ == '__main__':
    unittest.main()

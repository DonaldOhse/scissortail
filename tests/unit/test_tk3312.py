"""Test the TK-3312 driver with made-up data"""
import os
import struct
import tempfile

from chirp import directory
from chirp import errors
from chirp.drivers import tk3312
from tests.unit import base


def xor(data, key):
    return bytes(b ^ key for b in data)


def make_image(password=False):
    img = bytearray(b'\xff' * tk3312.MEM_SIZE)
    img[0x1640:0x1647] = b'TK-3312'
    if password:
        img[0x13B0:0x13B3] = b'123'
    channels = [
        # zone, channel, rx, tx, rxtone, txtone, flags, name
        (1, 1, 45050000, 45550000, 1000, 1000, b'\xc0\x31\0\0', b'RPT'),
        (1, 3, 45510000, 45510000, 0xFFFF, 0x2813, b'\0\x21\0\0', b'SIMPLEX'),
        (2, 1, 46255000, None, 0xA813, 0xFFFF, b'\0\x31\0\0', b'RXONLY'),
        (2, 2, 46255000, 46255000, 0xFFFF, 0xFFFF, b'\0\x11\0\0', b'ODD')]
    for i, (zone, ch, rx, tx, rxt, txt, flags, name) in enumerate(channels):
        img[0x2680 + i * 4:0x2684 + i * 4] = bytes([zone, ch, 0, i])

        def freq(val):
            if val is None:
                return b'\xff' * 4
            return bytes.fromhex('%08i' % val)[::-1]

        img[0x2C70 + i * 32:0x2C90 + i * 32] = (
            bytes([ch, zone]) + freq(rx) + freq(tx) + b'\x02\x02' +
            struct.pack('<HH', rxt, txt) + flags +
            name.ljust(8, b'\xff') + b'\x00\x0f\xff\xff')
    img[0x5440:0x5444] = b'WORK'
    return bytes(img)


class FakeRadio:
    def __init__(self, image):
        self.image = image
        self.out = b''
        self.key = None
        self.done = False
        self.commands = set()

    def write(self, data):
        if data == b'PROGRAM':
            self.out += b'\x16\x06'
        elif data == b'\x02':
            self.out += b'P3312@p\xff' + b'TK-3312'.ljust(32, b'\xff')
        elif self.key is None:
            assert data[1:] == b'\x06'
            self.key = data[0] ^ 0xAB
            self.out += b'\x06'
        else:
            data = xor(data, self.key)
            self.commands.add(data[:1])
            if data == b'E':
                self.done = True
                self.out += b'\x06'
            elif data == b'\x06':
                self.out += xor(data, self.key)
            elif data == b'P':
                self.out += xor(b'V2.38.00\0\0', self.key)
            else:
                cmd, addr, size = struct.unpack('>cHB', data)
                assert cmd == b'R'
                self.out += xor(b'W' + data[1:] +
                                self.image[addr:addr + size], self.key)

    def read(self, count):
        data, self.out = self.out[:count], self.out[count:]
        return data


class TestTK3312(base.BaseTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        directory.import_drivers()

    def _download(self, image):
        radio = tk3312.KenwoodTK3312Radio(None)
        radio.pipe = FakeRadio(image)
        radio.status_fn = lambda s: None
        radio.sync_in()
        return radio

    def _check(self, radio):
        zones = radio.get_sub_devices()
        self.assertEqual(['Zone 1 (WORK)', 'Zone 2'],
                         [z.VARIANT for z in zones])
        mem = zones[0].get_memory(1)
        self.assertEqual((450500000, '+', 5000000, 'TSQL', 100.0, 'RPT', '',
                          'FM'),
                         (mem.freq, mem.duplex, mem.offset, mem.tmode,
                          mem.ctone, mem.name, mem.skip, mem.mode))
        self.assertEqual('High', str(mem.power))
        self.assertTrue(zones[0].get_memory(2).empty)
        mem = zones[0].get_memory(3)
        self.assertEqual(('', 'Cross', 'DTCS->', 23, 'S'),
                         (mem.duplex, mem.tmode, mem.cross_mode, mem.dtcs,
                          mem.skip))
        mem = zones[1].get_memory(1)
        self.assertEqual(('off', '->DTCS', 23, 'NR'),
                         (mem.duplex, mem.cross_mode, mem.rx_dtcs,
                          mem.dtcs_polarity))
        self.assertIn('Check', zones[1].get_memory(2).comment)

    def test_download(self):
        image = make_image()
        radio = self._download(image)
        self.assertEqual(image, radio._mmap.get_packed())
        self.assertTrue(radio.pipe.done)
        self.assertEqual({b'P', b'R', b'\x06', b'E'}, radio.pipe.commands)
        self._check(radio)

    def test_password(self):
        with self.assertRaisesRegex(errors.RadioError, 'password'):
            self._download(make_image(password=True))

    def test_dat_and_img_files(self):
        with tempfile.TemporaryDirectory() as d:
            fn = os.path.join(d, 'test.dat')
            with open(fn, 'wb') as f:
                f.write(b'KPG134D\xff\xff\xff\xffV2.32TK3312'.ljust(
                    0x40, b'\xff') + bytes([0xFF ^ 0x38]) +
                    xor(make_image()[:tk3312.DAT_IMAGE_SIZE], 0x38))
            radio = directory.get_radio_by_image(fn)
            self.assertIsInstance(radio, tk3312.KenwoodTK3312Radio)
            self._check(radio)
            fn = os.path.join(d, 'test.img')
            radio.save(fn)
            self._check(directory.get_radio_by_image(fn))

    def test_no_changes(self):
        radio = self._download(make_image())
        zone = radio.get_sub_devices()[0]
        self.assertRaises(errors.RadioError, zone.set_memory,
                          zone.get_memory(1))
        self.assertRaises(errors.RadioError, radio.sync_out)

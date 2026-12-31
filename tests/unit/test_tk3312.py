"""Test the TK-3312 driver with made-up data"""
import os
import struct
import tempfile
from unittest import mock

from chirp import directory
from chirp import errors
from chirp.drivers import tk3312
from tests.unit import base


def xor(data, key):
    return bytes(b ^ key for b in data)


def make_image(password=False):
    img = bytearray(b'\xff' * tk3312.MEM_SIZE)
    img[0x1640:0x1647] = b'TK-3312'
    img[0x1650:0x1658] = b'00000000'
    img[0x2560:0x2570] = bytes(16)
    img[0x2560] = 0b1101
    img[0x4D00:0x4D04] = bytes([3, 0, 2, 3])
    img[0x2580:0x2585] = bytes([6, 1, 1, 2, 1])
    img[0x2A70:0x2B70] = b'\x00\x01' * 128
    img[0x2A70:0x2A74] = b'\x02\xc9\x02\x81'
    for i in range(128):
        img[0x2C70 + i * 32:0x2C90 + i * 32] = tk3312.EMPTY_RECORD
    if password:
        img[0x13B0:0x13B3] = b'123'
    channels = [
        # zone, channel, rx, tx, rxtone, txtone, flags, name
        (1, 1, 45050000, 45550000, 1000, 1000, b'\xc0\x31\0\0', b'RPT'),
        (1, 3, 45510000, 45510000, 0xFFFF, 0x2813, b'\0\x21\0\0', b'SIMPLEX'),
        (2, 1, 46255000, None, 0xA813, 0xFFFF, b'\0\x31\0\0', b'RXONLY'),
        (2, 2, 46255000, 46255000, 0xFFFF, 0xFFFF, b'\0\x10\0\0', b'LOWNAR')]
    for i, (zone, ch, rx, tx, rxt, txt, flags, name) in enumerate(channels):
        img[0x2680 + i * 4:0x2684 + i * 4] = bytes([zone, ch, zone - 1, i])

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
        self.image = bytearray(image)
        self.out = b''
        self.key = None
        self.done = False
        self.commands = set()
        self.sessions = 0
        self.writes = 0
        self.fail_at = None
        self.asleep = 0

    def reset_input_buffer(self):
        self.out = b''

    def write(self, data):
        if data == b'PROGRAM':
            if self.asleep:
                self.asleep -= 1
                return
            self.sessions += 1
            self.key = None
            self.done = False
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
                if not self.done:
                    self.out += b'\x06'
                    self.asleep = 3
                self.done = True
            elif data[:1] == b'Y':
                addr, size = struct.unpack('>HB', data[1:4])
                assert len(data) == size + 5
                assert sum(data[4:-1]) % 256 == data[-1]
                self.writes += 1
                if self.writes == self.fail_at:
                    return
                self.image[addr:addr + size] = data[4:-1]
                self.out += xor(b'\x06', self.key)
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
        mem = zones[1].get_memory(2)
        self.assertEqual(('NFM', 'Low'), (mem.mode, str(mem.power)))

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

    def _edited(self):
        radio = self._download(make_image())
        zone = radio.get_sub_devices()[0]
        mem = zone.get_memory(3)
        mem.name = 'EDITED'
        mem.mode = 'NFM'
        mem.power = tk3312.POWER_LEVELS[1]
        mem.tmode = 'DTCS'
        mem.dtcs = 411
        mem.dtcs_polarity = 'RR'
        zone.set_memory(mem)
        return radio

    def _upload(self, radio, image, **attrs):
        """Upload to a radio holding image. Returns it, and the backup"""
        radio.pipe = FakeRadio(image)
        for k, v in attrs.items():
            setattr(radio.pipe, k, v)
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(tk3312.platform, 'get_platform') as p, \
                    mock.patch.object(tk3312.time, 'sleep'):
                p.return_value.config_file.return_value = d
                try:
                    radio.sync_out()
                finally:
                    self.backups = [
                        directory.get_radio_by_image(
                            os.path.join(d, f))._mmap.get_packed()
                        for f in os.listdir(d)]
        return radio.pipe

    def test_edit(self):
        radio = self._edited()
        mem = radio.get_sub_devices()[0].get_memory(3)
        self.assertEqual(('EDITED', 'NFM', 'Low', 'DTCS', 411, 'RR', 'S'),
                         (mem.name, mem.mode, str(mem.power), mem.tmode,
                          mem.dtcs, mem.dtcs_polarity, mem.skip))
        raw = radio._mmap.get_packed()
        self.assertEqual('09a909a90000', raw[0x2C9C:0x2CA2].hex())

    def test_resave_changes_nothing(self):
        radio = self._download(make_image())
        for zone in radio.get_sub_devices():
            for n in range(1, 5):
                mem = zone.get_memory(n)
                if not mem.empty:
                    zone.set_memory(mem)
        self.assertEqual(make_image(), radio._mmap.get_packed())

    def test_add_and_delete(self):
        radio = self._download(make_image())
        zone = radio.get_sub_devices()[0]
        mem = zone.get_memory(1)
        mem.number = 2
        mem.name = 'NEW'
        zone.set_memory(mem)
        raw = radio._mmap.get_packed()
        self.assertEqual('01010000' '01020004' '01030001' '02010102'
                         '02020103' 'ffffffff', raw[0x2680:0x2698].hex())
        self.assertEqual('03c90281', raw[0x2A70:0x2A74].hex())
        self.assertEqual(0b11011, raw[0x2560])
        self.assertEqual('0400010304ff', raw[0x4D00:0x4D06].hex())
        # The settings refer to this one
        self.assertRaises(errors.RadioError, zone._delete, 1)
        mem = zone.get_memory(2)
        mem.empty = True
        zone.set_memory(mem)
        self.assertEqual(make_image(), radio._mmap.get_packed())
        mem = zone.get_memory(3)
        mem.empty = True
        zone.set_memory(mem)
        self.assertEqual('02010101' '02020102',
                         radio._mmap.get_packed()[0x2684:0x268C].hex())
        self.assertEqual('RXONLY',
                         radio.get_sub_devices()[1].get_memory(1).name)

    def test_validate(self):
        zone = self._download(make_image()).get_sub_devices()[0]
        mem = zone.get_memory(1)
        self.assertEqual([], zone.validate_memory(mem))
        mem.freq = 450505000
        self.assertTrue(zone.validate_memory(mem))
        mem.freq = 462562500
        self.assertEqual([], zone.validate_memory(mem))
        mem.freq = 518000000
        self.assertTrue(zone.validate_memory(mem))

    def test_upload(self):
        radio = self._edited()
        want = radio._mmap.get_packed()
        fake = self._upload(radio, make_image())
        self.assertEqual(want, bytes(fake.image))
        self.assertEqual(3, fake.sessions)
        self.assertEqual([make_image()], self.backups)

    def test_upload_leaves_gaps_alone(self):
        radio = self._edited()
        radio._mmap[0x1100] = b'\x00'
        fake = self._upload(radio, make_image())
        self.assertEqual(0xFF, fake.image[0x1100])

    def test_upload_wrong_radio(self):
        other = bytearray(make_image())
        other[0x1650] = 0x39
        with self.assertRaisesRegex(errors.RadioError, 'different radio'):
            self._upload(self._edited(), other)
        self.assertEqual([], self.backups)

    def test_upload_password(self):
        radio = self._edited()
        with self.assertRaisesRegex(errors.RadioError, 'password'):
            self._upload(radio, make_image(password=True))
        self.assertEqual(0, radio.pipe.writes)

    def test_upload_interrupted(self):
        with self.assertRaisesRegex(errors.RadioError, 'partway'):
            self._upload(self._edited(), make_image(), fail_at=100)
        self.assertEqual([make_image()], self.backups)

    def test_upload_no_reconnect(self):
        radio = self._edited()
        real = FakeRadio.write

        def write(self, data):
            real(self, data)
            if self.done:
                self.asleep = 99

        with mock.patch.object(FakeRadio, 'write', write):
            with self.assertRaisesRegex(errors.RadioError,
                                        'Nothing was written'):
                self._upload(radio, make_image())
        self.assertEqual(0, radio.pipe.writes)

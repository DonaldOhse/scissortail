# This file is part of Scissortail Radio Programmer, a fork of CHIRP.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
"""Kenwood TK-3312 (KPG-134D). Download only for now.

Worked out from a recording of the serial traffic of a TK-3312 K.
"""
import logging
import struct

from chirp import bitwise
from chirp import chirp_common
from chirp import directory
from chirp import errors
from chirp import memmap

LOG = logging.getLogger(__name__)

MEM_FORMAT = """
#seekto 0x1640;
char model[12];

#seekto 0x2680;
struct {
  u8 zone;
  u8 channel;
  u8 zone_index;
  u8 record;
} index[128];

#seekto 0x2C70;
struct {
  u8 channel;
  u8 zone;
  lbcd rxfreq[4];
  lbcd txfreq[4];
  u8 unknown0A;
  u8 unknown0B;
  ul16 rxtone;
  ul16 txtone;
  u8 opt_signaling:2,  // 0b11 is MDC-1200, 0b00 is none
     unknown10:6;
  u8 unknown11_1:3,
     scan_add:1,
     unknown11_2:4;
  u8 unknown12[2];
  char name[8];
  u8 unknown1C[4];
} memory[128];

#seekto 0x5440;
struct {
  char name[8];
} zones[128];
"""

ACK = b'\x06'
MEM_SIZE = 0x6400
BLOCK_SIZE = 0x80
DAT_HEADER_SIZE = 0x41
DAT_IMAGE_SIZE = 0x63E0
PASSWORD_ADDR = 0x13B0

# After the greeting, both sides XOR everything with a key that the PC picks.
# The PC announces it XORed with this value. Any key works; this one was seen
# in use, so stick to it.
KEY_MAGIC = 0xAB
KEY = 0xEA

POWER_LEVELS = [chirp_common.PowerLevel('High', watts=5)]


def _xor(data, key):
    return bytes(b ^ key for b in data)


class _Link:
    def __init__(self, pipe):
        self.pipe = pipe

    def send(self, data):
        self.pipe.write(_xor(data, KEY))

    def read(self, count):
        data = self.pipe.read(count)
        if len(data) != count:
            raise errors.RadioError('Radio stopped responding')
        return _xor(data, KEY)

    def confirm(self):
        self.send(ACK)
        if self.read(1) != ACK:
            raise errors.RadioError('Radio did not confirm the last block')

    def read_block(self, addr, size):
        request = struct.pack('>HB', addr, size)
        self.send(b'R' + request)
        if self.read(4) != b'W' + request:
            raise errors.RadioError('Unexpected reply at %04x' % addr)
        data = self.read(size)
        self.confirm()
        return data


def do_ident(radio):
    pipe = radio.pipe
    pipe.baudrate = 9600
    pipe.stopbits = 2
    pipe.parity = 'N'
    pipe.timeout = 1
    pipe.write(b'PROGRAM')
    ack = pipe.read(1)
    if not ack:
        raise errors.RadioNoResponse()
    if ack != b'\x16':
        raise errors.RadioError('Radio refused program mode')
    pipe.baudrate = 19200
    if pipe.read(1) != ACK:
        raise errors.RadioError('Radio refused program mode')
    pipe.write(b'\x02')
    ident = pipe.read(40)
    LOG.debug('Radio ident is %r', ident[:22])
    if len(ident) != 40:
        raise errors.RadioError('Radio did not identify itself')
    if not ident.startswith(radio._model):
        raise errors.RadioError('Unsupported radio model %r' % ident[:5])
    pipe.write(bytes([KEY ^ KEY_MAGIC]) + ACK)
    if pipe.read(1) != ACK:
        raise errors.RadioError('Radio refused to start the transfer')

    link = _Link(pipe)
    link.send(b'P')
    LOG.debug('Radio firmware is %r', link.read(10))
    link.confirm()
    return link


def do_download(radio):
    link = do_ident(radio)
    try:
        for addr in (PASSWORD_ADDR, PASSWORD_ADDR + 0x20):
            if link.read_block(addr, 0x20) != b'\xff' * 0x20:
                raise errors.RadioError(
                    'This radio is protected by a password. Remove the '
                    'password with the Kenwood software first.')
        data = b''
        status = chirp_common.Status()
        status.msg = 'Cloning from radio'
        status.max = MEM_SIZE
        for addr in range(0, MEM_SIZE, BLOCK_SIZE):
            data += link.read_block(addr, BLOCK_SIZE)
            status.cur = len(data)
            radio.status_fn(status)
    finally:
        # The radio answers this one without scrambling it
        link.send(b'E')
        radio.pipe.read(1)
    return data


@directory.register
class KenwoodTK3312Radio(chirp_common.CloneModeRadio):
    """Kenwood TK-3312"""
    VENDOR = 'Kenwood'
    MODEL = 'TK-3312'
    BAUD_RATE = 9600
    FORMATS = [directory.register_format('Kenwood KPG-134D', '*.dat')]
    # K is rated for 450-520 and K2 for 400-470, but radios are found
    # programmed below their rated range
    VALID_BANDS = [(400000000, 520000000)]
    _model = b'P3312'
    _zone = None

    @classmethod
    def get_prompts(cls):
        rp = chirp_common.RadioPrompts()
        rp.experimental = (
            'This driver is new and can only download from the radio. '
            'Uploading is not supported yet.')
        return rp

    @classmethod
    def match_model(cls, filedata, filename):
        return (filename.lower().endswith('.dat') and
                filedata.startswith(b'KPG134D') and
                filedata[0x10:0x16] == b'TK3312')

    def sync_in(self):
        try:
            data = do_download(self)
        except errors.RadioError:
            raise
        except Exception as e:
            LOG.exception('Download failed')
            raise errors.RadioError('Failed to communicate with radio: %s' % e)
        self._mmap = memmap.MemoryMapBytes(data)
        self.process_mmap()

    def sync_out(self):
        raise errors.RadioError(
            'Uploading to the %s is not supported yet' % self.MODEL)

    def load_mmap(self, filename):
        if not filename.lower().endswith('.dat'):
            return super().load_mmap(filename)
        with open(filename, 'rb') as f:
            raw = f.read()
        image = _xor(raw[DAT_HEADER_SIZE:], raw[0x40] ^ 0xFF)
        if (len(image) != DAT_IMAGE_SIZE or
                image[0x1640:0x1647] != b'TK-3312'):
            raise errors.ImageDetectFailed('Unsupported KPG-134D file')
        self._mmap = memmap.MemoryMapBytes(image.ljust(MEM_SIZE, b'\xff'))
        self.process_mmap()

    def save_mmap(self, filename):
        if filename.lower().endswith('.dat'):
            raise errors.RadioError('Saving KPG-134D files is not supported')
        super().save_mmap(filename)

    def process_mmap(self):
        self._memobj = bitwise.parse(MEM_FORMAT, self._mmap)

    def get_features(self):
        rf = chirp_common.RadioFeatures()
        rf.has_sub_devices = self._zone is None
        rf.memory_bounds = (1, 128)
        rf.valid_bands = self.VALID_BANDS
        rf.valid_modes = ['FM', 'NFM']
        rf.valid_duplexes = ['', '-', '+', 'split', 'off']
        rf.valid_tmodes = ['', 'Tone', 'TSQL', 'DTCS', 'Cross']
        rf.valid_cross_modes = list(chirp_common.CROSS_MODES)
        rf.valid_name_length = 8
        rf.valid_skips = ['', 'S']
        rf.valid_power_levels = POWER_LEVELS
        rf.has_comment = True
        rf.valid_characters = chirp_common.CHARSET_ASCII
        rf.has_name = True
        rf.has_cross = True
        rf.has_rx_dtcs = True
        rf.has_bank = False
        rf.has_ctone = True
        rf.has_settings = False
        rf.has_tuning_step = False
        return rf

    def _used(self):
        return [i for i in self._memobj.index if 1 <= i.zone <= 128 and
                i.record < 128]

    def get_sub_devices(self):
        zones = sorted({int(i.zone) for i in self._used()})
        return [KenwoodTK3312Zone(self, z) for z in zones]

    @staticmethod
    def _decode_tone(raw):
        """Returns (mode, value, polarity)"""
        raw = int(raw)
        if raw == 0xFFFF:
            return '', None, None
        if raw & 0x2800 == 0x2800:
            return ('DTCS', int('%o' % (raw & 0x1FF)),
                    'R' if raw & 0x8000 else 'N')
        return 'Tone', raw / 10.0, None

    def get_raw_memory(self, number):
        record = self._find(number)
        return '' if record is None else repr(record)

    def _find(self, number):
        for i in self._used():
            if i.zone == self._zone and i.channel == number:
                return self._memobj.memory[int(i.record)]
        return None

    def get_memory(self, number):
        mem = chirp_common.Memory()
        mem.number = number
        record = self._find(number)
        if record is None:
            mem.empty = True
            return mem
        mem.freq = int(record.rxfreq) * 10
        if record.txfreq[0].get_raw() == b'\xff':
            mem.duplex = 'off'
        else:
            chirp_common.split_to_offset(mem, mem.freq,
                                         int(record.txfreq) * 10)
        chirp_common.split_tone_decode(
            mem, self._decode_tone(record.txtone),
            self._decode_tone(record.rxtone))
        mem.name = ''.join(chr(c) for c in record.name.get_raw()
                           if c != 0xFF).rstrip()
        mem.skip = '' if record.scan_add else 'S'
        # Only wide, high power channels have been seen so far. These bits
        # are set on all of them.
        if (record.unknown11_1, record.unknown11_2 & 0x01) == (1, 1):
            mem.mode = 'FM'
            mem.power = POWER_LEVELS[0]
        else:
            mem.comment = 'Check power and wide/narrow in KPG-134D'
        mem.immutable = [
            'freq', 'duplex', 'offset', 'name', 'tmode', 'rtone', 'ctone',
            'dtcs', 'rx_dtcs', 'dtcs_polarity', 'cross_mode', 'mode',
            'power', 'skip', 'tuning_step', 'comment', 'empty']
        return mem

    def set_memory(self, mem):
        raise errors.RadioError(
            'Editing the %s is not supported yet' % self.MODEL)


class KenwoodTK3312Zone(KenwoodTK3312Radio):
    """One zone of a TK-3312"""

    def __init__(self, parent, zone):
        super().__init__(None)
        self._parent = parent
        self._zone = zone
        self._memobj = parent._memobj
        name = ''.join(chr(c) for c in
                       parent._memobj.zones[zone - 1].name.get_raw()
                       if c != 0xFF).strip()
        self.VARIANT = 'Zone %i%s' % (
            zone, '' if name in ('', str(zone)) else ' (%s)' % name)

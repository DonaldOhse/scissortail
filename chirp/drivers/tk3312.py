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
"""Kenwood TK-3312 (KPG-134D)

Worked out from a recording of the serial traffic of a TK-3312 K.
"""
import datetime
import logging
import os
import struct
import time

from chirp import bitwise
from chirp import chirp_common
from chirp import directory
from chirp import errors
from chirp import memmap
from chirp import platform

LOG = logging.getLogger(__name__)

MEM_FORMAT = """
#seekto 0x2560;
lbit scan_bits[128];  // by position in index

#seekto 0x2580;
struct {
  u8 unknown;
  struct {
    u8 zone;
    u8 channel;
  } channels[2];
} special;

#seekto 0x2680;
struct {
  u8 zone;
  u8 channel;
  u8 zone_index;
  u8 record;
} index[128];

#seekto 0x2A70;
struct {
  u8 count;
  u8 unknown;
} zoneinfo[128];  // by zone_index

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
  u8 unknown11_1:2,
     wide:1,
     scan_add:1,
     unknown11_2:3,
     highpower:1;
  u8 unknown12[2];
  char name[8];
  u8 unknown1C[4];
} memory[128];

#seekto 0x4D00;
struct {
  u8 count;
  u8 position[128];  // in index
} scanlist;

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
# Model, serial number and ident
IDENTITY = slice(0x1640, 0x1668)
# What the Kenwood software writes. The gaps hold things like the identity
# and what looks like tuning data, so stay out of them.
WRITE_RANGES = [(0x0040, 0x1040), (0x1190, 0x1210), (0x1340, 0x1640),
                (0x1660, 0x1680), (0x1690, 0x16C0), (0x16C0, 0x4BB0),
                (0x4C00, 0x63E0)]
WRITE_SIZE = 0x40
EMPTY_RECORD = (b'\xff' * 16 + b'\x00\x31\x00\x00' + b'\xff' * 8 +
                b'\x00\x0f\xff\xff')

# After the greeting, both sides XOR everything with a key that the PC picks.
# The PC announces it XORed with this value. Any key works; this one was seen
# in use, so stick to it.
KEY_MAGIC = 0xAB
KEY = 0xEA

POWER_LEVELS = [chirp_common.PowerLevel('High', watts=5),
                chirp_common.PowerLevel('Low', watts=1)]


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

    def write_block(self, addr, data):
        self.send(b'Y' + struct.pack('>HB', addr, len(data)) + data +
                  bytes([sum(data) % 256]))
        if self.read(1) != ACK:
            raise errors.RadioError('Radio refused data at %04x' % addr)

    def close(self):
        # The radio answers the first one without scrambling it
        self.send(b'E')
        self.pipe.read(1)
        self.send(b'E')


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


def _status(radio, msg, cur, maximum):
    status = chirp_common.Status()
    status.msg = msg
    status.cur = cur
    status.max = maximum
    radio.status_fn(status)


def do_download(radio, link=None, msg='Cloning from radio'):
    link = link or do_ident(radio)
    try:
        for addr in (PASSWORD_ADDR, PASSWORD_ADDR + 0x20):
            if link.read_block(addr, 0x20) != b'\xff' * 0x20:
                raise errors.RadioError(
                    'This radio is protected by a password. Remove the '
                    'password with the Kenwood software first.')
        data = b''
        for addr in range(0, MEM_SIZE, BLOCK_SIZE):
            data += link.read_block(addr, BLOCK_SIZE)
            _status(radio, msg, len(data), MEM_SIZE)
    finally:
        link.close()
    return data


def _reconnect(radio, msg):
    """Start another session. The radio needs time to leave the last one"""
    for attempt in range(15):
        _status(radio, msg, attempt, 15)
        time.sleep(1)
        radio.pipe.reset_input_buffer()
        try:
            return do_ident(radio)
        except errors.RadioError as e:
            LOG.debug('Radio is not ready yet: %s', e)
    return None


def _save_backup(radio, data):
    path = platform.get_platform().config_file('backups')
    os.makedirs(path, exist_ok=True)
    path = os.path.join(path, '%s_%s_before_upload_%s.img' % (
        radio.VENDOR, radio.MODEL,
        datetime.datetime.now().strftime('%Y%m%dT%H%M%S')))
    backup = KenwoodTK3312Radio(None)
    backup._mmap = memmap.MemoryMapBytes(data)
    backup.save(path)
    LOG.info('Saved the contents of the radio to %s', path)
    return path


def write_blocks(image):
    for start, end in WRITE_RANGES:
        for addr in range(start, end, WRITE_SIZE):
            yield addr, image[addr:min(addr + WRITE_SIZE, end)]


def do_upload(radio):
    image = radio._mmap.get_packed()

    # Make sure we can talk to this radio, and that it is the right one,
    # before changing anything.
    before = do_download(radio, msg='Backing up the radio')
    if before[IDENTITY] != image[IDENTITY]:
        raise errors.RadioError(
            'This file came from a different radio. Nothing was written.')
    backup = _save_backup(radio, before)

    link = _reconnect(radio, 'Waiting for the radio')
    if link is None:
        raise errors.RadioError(
            'The radio did not reconnect. Nothing was written. Turn it off '
            'and on, and try again.')
    blocks = list(write_blocks(image))
    try:
        for i, (addr, data) in enumerate(blocks):
            link.write_block(addr, data)
            _status(radio, 'Cloning to radio', i + 1, len(blocks))
        link.close()
    except Exception as e:
        LOG.exception('Upload failed')
        raise errors.RadioError(
            'The upload stopped partway (%s). Turn the radio off and on, '
            'then upload again. The previous contents are in %s' % (
                e, backup))

    link = _reconnect(radio, 'Waiting for the radio')
    if link is None:
        raise errors.RadioError(
            'Everything was written, but the radio did not reconnect to '
            'check it. Turn it off and on, then download to check.')
    after = do_download(radio, link, 'Checking the upload')
    for addr, data in blocks:
        if after[addr:addr + len(data)] != data:
            raise errors.RadioError(
                'The radio does not match what was sent (at %04x). Upload '
                'again. The previous contents are in %s' % (addr, backup))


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
            'This driver is new. It backs up the radio before each upload '
            'and checks it afterward, but keep your own backup from the '
            'Kenwood software too. Do not unplug the cable or cancel during '
            'an upload.')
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
        try:
            do_upload(self)
        except errors.RadioError:
            raise
        except Exception as e:
            LOG.exception('Upload failed')
            raise errors.RadioError('Failed to communicate with radio: %s' % e)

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
        rf.valid_duplexes = ['', '-', '+', 'split']
        rf.valid_tmodes = ['', 'Tone', 'TSQL', 'DTCS', 'Cross']
        rf.valid_cross_modes = list(chirp_common.CROSS_MODES)
        rf.valid_name_length = 8
        rf.valid_skips = ['', 'S']
        rf.valid_power_levels = POWER_LEVELS
        rf.valid_characters = chirp_common.CHARSET_UPPER_NUMERIC + '-'
        rf.has_name = True
        rf.has_cross = True
        rf.has_rx_dtcs = True
        rf.has_bank = False
        rf.has_ctone = True
        rf.has_settings = False
        rf.has_tuning_step = False
        # validate_memory() narrows this to multiples of 12.5 kHz
        rf.valid_tuning_steps = [5.0, 12.5]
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
        mem.mode = 'FM' if record.wide else 'NFM'
        mem.power = POWER_LEVELS[0 if record.highpower else 1]
        if self._is_special(number):
            mem.immutable = ['empty']
        return mem

    def _is_special(self, number):
        # Something in the settings refers to these channels
        return any(c.zone == self._zone and c.channel == number
                   for c in self._memobj.special.channels)

    def validate_memory(self, mem):
        msgs = super().validate_memory(mem)
        if not mem.empty:
            tx = mem.freq
            if mem.duplex == 'split':
                tx = mem.offset
            elif mem.duplex in ('+', '-'):
                tx += int(mem.duplex + '1') * mem.offset
            if mem.freq % 12500 or tx % 12500:
                msgs.append(chirp_common.ValidationError(
                    'Frequencies must be a multiple of 12.5 kHz'))
            if not any(lo <= tx < hi for lo, hi in self.VALID_BANDS):
                msgs.append(chirp_common.ValidationError(
                    'Transmit frequency is out of range'))
        return msgs

    @staticmethod
    def _encode_tone(mode, value, polarity):
        if mode == 'Tone':
            return int(round(value * 10))
        if mode == 'DTCS':
            return ((0xA800 if polarity == 'R' else 0x2800) |
                    int(str(value), 8))
        return 0xFFFF

    def _records(self):
        return [m for m in self._memobj.memory if m.channel != 0xFF]

    def _rebuild(self):
        """Make the radio's lists agree with the channel records"""
        mo = self._memobj
        zone_index = {int(i.zone): int(i.zone_index) for i in self._used()}
        records = sorted((int(m.zone), int(m.channel), n)
                         for n, m in enumerate(self._records()))
        mo.index.fill_raw(b'\xff')
        for pos in range(len(mo.scan_bits)):
            mo.scan_bits[pos] = 0
        for i in zone_index.values():
            mo.zoneinfo[i].count = 0
        scan = []
        for pos, (zone, channel, n) in enumerate(records):
            entry = mo.index[pos]
            entry.zone = zone
            entry.channel = channel
            entry.zone_index = zone_index[zone]
            entry.record = n
            mo.zoneinfo[zone_index[zone]].count += 1
            if mo.memory[n].scan_add:
                mo.scan_bits[pos] = 1
                scan.append(pos)
        mo.scanlist.fill_raw(b'\xff')
        mo.scanlist.count = len(scan)
        for i, pos in enumerate(scan):
            mo.scanlist.position[i] = pos

    def _delete(self, number):
        if self._find(number) is None:
            return
        if self._is_special(number):
            raise errors.RadioError(
                'The radio settings use this channel, so it can be changed '
                'but not deleted')
        if sum(1 for i in self._used() if i.zone == self._zone) == 1:
            raise errors.RadioError(
                'The last channel in a zone cannot be deleted')
        # Close the gap, since the radio keeps the records together
        raw = [m.get_raw() for m in self._records()
               if not (m.zone == self._zone and m.channel == number)]
        for i, m in enumerate(self._memobj.memory):
            m.set_raw(raw[i] if i < len(raw) else EMPTY_RECORD)

    def _need_scan(self, number):
        others = [m for m in self._records() if m.scan_add and
                  not (m.zone == self._zone and m.channel == number)]
        if not others:
            raise errors.RadioError(
                'At least one channel must stay in the scan list')

    def set_memory(self, mem):
        if self._zone is None:
            raise errors.RadioError('Channels must be edited in a zone')
        if mem.empty or mem.skip == 'S':
            self._need_scan(mem.number)
        if mem.empty:
            self._delete(mem.number)
            self._rebuild()
            return
        record = self._find(mem.number)
        if record is None:
            count = len(self._records())
            if count >= 128:
                raise errors.RadioError('The radio is full (128 channels)')
            record = self._memobj.memory[count]
            record.set_raw(EMPTY_RECORD)
            record.channel = mem.number
            record.zone = self._zone
            record.unknown0A = 2
            record.unknown0B = 2
        tx = mem.freq
        if mem.duplex == 'split':
            tx = mem.offset
        elif mem.duplex in ('+', '-'):
            tx += int(mem.duplex + '1') * mem.offset
        if mem.duplex != 'off':
            record.txfreq = tx // 10
        else:
            record.txfreq.fill_raw(b'\xff')
        record.rxfreq = mem.freq // 10
        txtone, rxtone = chirp_common.split_tone_encode(mem)
        record.txtone = self._encode_tone(*txtone)
        record.rxtone = self._encode_tone(*rxtone)
        record.name.set_raw(mem.name.rstrip()[:8].encode('ascii').ljust(
            8, b'\xff'))
        record.wide = mem.mode == 'FM'
        record.highpower = mem.power in (None, POWER_LEVELS[0])
        record.scan_add = mem.skip != 'S'
        self._rebuild()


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

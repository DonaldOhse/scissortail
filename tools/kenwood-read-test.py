#!/usr/bin/env python3
"""Read-only capture tool for Kenwood two-way radios (Scissortail project).

Asks the radio to identify itself and to send its memory, using the same
read commands as the existing Scissortail/CHIRP Kenwood drivers. It never
sends a write command. It saves one .zip to send back for driver work.

  python3 kenwood-read-test.py                 list serial ports
  python3 kenwood-read-test.py /dev/ttyUSB0    read the radio

License: GPL version 3 or later.
"""
import datetime
import struct
import sys
import time
import zipfile

ACK = b'\x06'
MAX_BLOCKS = 0x100


class Stop(Exception):
    pass


class Link:
    """Serial port that logs everything and removes cable echo"""
    # Everything we send starts with one of these. W, X and Z would write.
    ALLOWED = (b'PROGRAM', b'P', b'R', b'E', b'\x02', ACK)

    def __init__(self, port):
        self.port = port
        self.echo = False
        self.log = []

    def note(self, text):
        self.log.append('-- ' + text)

    def setup(self, baud, parity):
        self.port.baudrate = baud
        self.port.parity = parity
        self.note('%i baud, parity %s' % (baud, parity))

    def send(self, data):
        if not data.startswith(self.ALLOWED):
            raise Stop('Refusing to send an unexpected command')
        self.raw_send(data)

    def raw_send(self, data):
        self.port.write(data)
        self.log.append('PC    > ' + data.hex(' '))
        if self.echo:
            self.port.read(len(data))

    def read(self, count):
        data = self.port.read(count)
        self.log.append('RADIO < ' + (data.hex(' ') or '(nothing)'))
        return data


def handshake(link, parity):
    """Enter program mode. Returns (ident, fast) or None if no answer"""
    link.setup(9600, parity)
    link.port.reset_input_buffer()
    link.echo = False
    link.send(b'PROGRAM')
    answer = link.read(1)
    if answer == b'P':
        link.note('cable echoes what we send')
        link.read(6)
        link.echo = True
        answer = link.read(1)
    fast = answer == b'\x16'
    if fast:
        link.setup(19200, parity)
        answer = link.read(1)
    if answer != ACK:
        return None
    link.send(b'\x02')
    ident = link.read(8)
    link.send(ACK)
    if len(ident) != 8 or link.read(1) != ACK:
        return None
    return ident, fast


def acknowledge(link):
    link.send(ACK)
    if link.read(1) != ACK:
        raise Stop('radio did not confirm the last block')


def read_blocks(link, progress):
    """Read 256-byte blocks by number. Returns None if not supported"""
    out = b''
    for block in range(MAX_BLOCKS):
        link.send(b'R' + struct.pack('>H', block))
        kind = link.read(1)
        if not kind and not block:
            return None
        if kind == b'Z':
            # A blank block: one fill byte (or checksum) follows
            fill = link.read(1)
            if len(fill) != 1:
                raise Stop('incomplete blank block %02x' % block)
            chunk = b'\xff' * 256 if fill == b'\0' else fill * 256
        elif kind == b'W':
            chunk = link.read(256)
            check = link.read(1)
            if len(chunk) != 256 or len(check) != 1:
                raise Stop('incomplete block %02x' % block)
            if sum(chunk) % 256 != check[0]:
                raise Stop('bad checksum in block %02x' % block)
        else:
            link.note('radio stopped answering at block %02x' % block)
            break
        out += chunk
        acknowledge(link)
        progress(len(out))
    return out


def read_small(link, progress):
    """Read 8 bytes at a time by address, finishing the pending request"""
    out = b''
    for addr in range(0, 0x8000, 8):
        if addr:
            link.send(b'R' + struct.pack('>HB', addr, 8))
        else:
            # The radio already has "R 00 00" and is waiting for a length
            link.raw_send(b'\x08')
        head = link.read(4)
        if head != b'W' + struct.pack('>HB', addr, 8):
            link.note('radio stopped answering at %04x' % addr)
            break
        chunk = link.read(8)
        if len(chunk) != 8:
            raise Stop('incomplete data at %04x' % addr)
        out += chunk
        acknowledge(link)
        progress(len(out))
    return out


def capture(link, progress=lambda n: None):
    """Returns (ident, data, problem)"""
    found = None
    for parity in ('N', 'E'):
        for _try in range(2):
            found = handshake(link, parity)
            if found:
                break
            time.sleep(0.5)
        if found:
            break
    if not found:
        return b'', b'', 'The radio did not answer.'
    ident, fast = found
    data, problem = b'', ''
    try:
        if parity == 'N' and not fast:
            link.send(b'P')
            if link.read(10):
                acknowledge(link)
        data = read_blocks(link, progress)
        if data is None:
            data = read_small(link, progress)
        if not data:
            problem = 'The radio identified itself but sent no memory.'
    except Stop as e:
        problem = 'Stopped early: %s.' % e
    finally:
        link.send(b'E')
        link.read(1)
    return ident, data or b'', problem


def main():
    try:
        import serial
        from serial.tools import list_ports
    except ImportError:
        sys.exit('This needs pyserial: sudo apt install python3-serial')
    if len(sys.argv) != 2:
        print(__doc__)
        print('Serial ports on this computer:')
        for p in list_ports.comports():
            if p.vid:
                print('  %s  %s' % (p.device, p.description))
        return
    try:
        port = serial.Serial(sys.argv[1], 9600, stopbits=2, timeout=1,
                             write_timeout=2)
    except (serial.SerialException, OSError) as e:
        sys.exit('Could not open %s: %s' % (sys.argv[1], e))
    link = Link(port)
    print('Reading (nothing is written to the radio)...')

    def progress(count):
        print('\r  %i bytes' % count, end='', flush=True)

    try:
        ident, data, problem = capture(link, progress)
    except (serial.SerialException, OSError) as e:
        ident, data, problem = b'', b'', 'Cable problem: %s' % e
    port.close()
    print()
    if ident:
        text = ''.join(chr(c) if 32 <= c < 127 else '.' for c in ident)
        print('Radio says it is: %s  (%s)' % (text, ident.hex(' ')))
    print(problem or 'Read finished: %i bytes.' % len(data))
    name = 'kenwood-read-%s.zip' % (
        datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
    with zipfile.ZipFile(name, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('log.txt', 'ident %s\n%s\n%s\n' % (
            ident.hex(' '), problem, '\n'.join(link.log)))
        z.writestr('memory.bin', data)
    print('Saved %s. Turn the radio off and on again.' % name)


if __name__ == '__main__':
    main()

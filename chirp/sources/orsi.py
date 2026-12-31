# This file is part of Scissortail Radio Programmer, a fork of CHIRP.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Operational repeaters coordinated by the Oklahoma Repeater Society"""
import csv
import logging
import math

import requests
import wx

from chirp import chirp_common
from chirp.sources import base
from chirp.sources import repeaterbook

_ = wx.GetTranslation
LOG = logging.getLogger(__name__)

URL = 'https://w5dro.com/repeater_coord/export.php'
OPERATIONAL = 'OPERATIONAL'
DISTRICTS = ['NE', 'NW', 'OKC', 'SE', 'SW', 'TUL']

# How the list names modes, and what we call them. Whatever is not here
# (such as ATV) is not something a voice radio can use.
MODES = {
    'FM': 'FM',
    'REPEATER': 'FM',
    'DMR': 'DMR',
    'D-STAR': 'DV',
    'DSTAR': 'DV',
    'FUSION': 'DN',
    'P-25': 'P25',
    'P25': 'P25',
    'NXDN': 'NXDN',
}


def get_modes(row):
    """Return the modes of a repeater, in the order they are listed"""
    names = row.get('mixed_mode_types') or row.get('type') or ''
    modes = []
    for name in names.upper().split(','):
        mode = MODES.get(name.strip())
        if mode and mode not in modes:
            modes.append(mode)
    return modes


def get_tone(row, key):
    """Return a CTCSS tone, or None if missing or not one we can use"""
    try:
        tone = float(row.get(key) or 0)
    except ValueError:
        tone = 0
    return tone if tone in chirp_common.TONES else None


def set_tones(mem, row):
    """Set the access tone. Returns False if there is one we can't use"""
    kind = (row.get('tone_type') or '').strip().upper()
    if kind == 'CARRIER':
        return True
    if kind == 'DCS':
        try:
            code = int(row.get('dcs_code') or 0)
        except ValueError:
            code = 0
        if code not in chirp_common.ALL_DTCS_CODES:
            return False
        # Transmit it only. The list doesn't say if the repeater sends it.
        chirp_common.split_tone_decode(
            mem, ('DTCS', code, 'N'), ('', None, None))
        return True
    tx = get_tone(row, 'pl_tone')
    rx = get_tone(row, 'tsq_tone')
    chirp_common.split_tone_decode(
        mem, ('Tone', tx, None) if tx else ('', None, None),
        ('Tone', rx, None) if rx else ('', None, None))
    return bool(tx) or not (row.get('pl_tone') or '').strip()


def row_to_memory(row, analog_only=False):
    """Return a memory for a row, or None if it is not usable"""
    if (row.get('status') or '').strip().upper() != OPERATIONAL:
        return None
    modes = get_modes(row)
    if not modes or (analog_only and 'FM' not in modes):
        return None

    mem = chirp_common.Memory()
    mem.freq = chirp_common.parse_freq(row['output_freq'].strip())
    notes = []
    input_freq = (row.get('input_freq') or '').strip()
    if input_freq and float(input_freq):
        chirp_common.split_to_offset(
            mem, mem.freq, chirp_common.parse_freq(input_freq))
    else:
        mem.duplex = 'off'
        notes.append('input not listed')

    # Nearly every radio can use FM, so prefer it on mixed repeaters
    mem.mode = 'FM' if 'FM' in modes else modes[0]
    if mem.mode == 'FM' and not set_tones(mem, row):
        notes.append('check access tone')
    if len(modes) > 1:
        notes.append('/'.join(modes))
    if 'DMR' in modes and (row.get('dmr_color_code') or '').strip():
        notes.append('CC%s' % row['dmr_color_code'].strip())
    if 'P25' in modes and (row.get('p25_nac') or '').strip():
        notes.append('NAC %s' % row['p25_nac'].strip())
    mem.name = (row.get('callsign') or '').strip()
    place = ', '.join(
        x for x in ((row.get('city') or '').strip(),
                    (row.get('county') or '').strip().title()) if x)
    mem.comment = ' '.join([place] + notes).strip()
    return mem


class ORSI(base.NetworkResultRadio):
    VENDOR = 'ORSI'

    def get_label(self):
        return 'ORSI'

    def _distance(self, row, params):
        """Distance in km, or infinity if the location is not known"""
        try:
            lat, lon = float(row['latitude']), float(row['longitude'])
        except (KeyError, TypeError, ValueError):
            return math.inf
        if not lat and not lon:
            return math.inf
        return repeaterbook.distance(
            float(params['lat']), float(params['lon']), lat, lon)

    def do_fetch(self, status, params):
        status.send_status(_('Querying'), 10)
        try:
            r = requests.get(URL, params={'status': OPERATIONAL},
                             headers=base.HEADERS, timeout=base.TIMEOUT)
            r.raise_for_status()
        except requests.exceptions.RequestException as e:
            LOG.error('Failed to query ORSI: %s', e)
            status.send_fail(_('Unable to query'))
            return
        status.send_status(_('Parsing'), 60)
        rows = csv.DictReader(
            r.content.decode('utf-8-sig', errors='replace').splitlines())
        if 'output_freq' not in (rows.fieldnames or []):
            LOG.error('Unexpected ORSI columns: %s', rows.fieldnames)
            status.send_fail(_('Failed to parse result'))
            return

        located = bool(params.get('lat') and params.get('lon'))
        results = []
        for row in rows:
            if params.get('district') and params['district'] != (
                    row.get('district') or '').strip().upper():
                continue
            try:
                mem = row_to_memory(row, params.get('analog_only'))
            except Exception as e:
                LOG.warning('Skipping ORSI repeater %s %s: %s',
                            row.get('callsign'), row.get('output_freq'), e)
                continue
            if mem is None:
                continue
            dist = self._distance(row, params) if located else 0
            if located and params.get('dist') and (
                    dist > float(params['dist'])):
                continue
            results.append((dist, mem.freq, mem.name, mem))
        if not results:
            status.send_fail(_('No results'))
            return

        results.sort(key=lambda x: x[:3])
        self._memories = [x[3] for x in results]
        for i, mem in enumerate(self._memories):
            mem.number = i
        LOG.debug('Found %i operational ORSI repeaters', len(results))
        status.send_end()

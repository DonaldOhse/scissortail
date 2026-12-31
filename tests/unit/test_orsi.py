import sys
from unittest import mock

import requests

sys.modules.setdefault('wx', mock.MagicMock())

from chirp.sources import orsi  # noqa
from tests.unit import base  # noqa

COLUMNS = ('district,type,mixed_mode,mixed_mode_types,status,output_freq,'
           'input_freq,callsign,county,city,pl_tone,tone_type,dcs_code,'
           'tsq_tone,dmr_color_code,p25_nac,latitude,longitude')
# Made-up repeaters
ROWS = """
OKC,REPEATER,0,FM,OPERATIONAL,146.7000,146.1000,N0AAA,OKLAHOMA,Edmond,100.0,CTCSS,,,,,35.6,-97.5
OKC,DMR,0,DMR,OPERATIONAL,443.0250,448.0250,N0BBB,OKLAHOMA,Edmond,,DMR,,,7,,35.7,-97.5
NW,REPEATER,1,"FM,FUSION",OPERATIONAL,442.2000,447.2000,N0CCC,WOODWARD,Woodward,,DCS,023,,,,36.4,-99.4
NE,REPEATER,0,,OPERATIONAL,147.3300,147.9300,N0DDD,MUSKOGEE,Muskogee,88.5,TSQ,,88.5,,,35.7,-95.4
TUL,ATV,0,,OPERATIONAL,913.2500,434.0000,N0EEE,TULSA,Tulsa,,CARRIER,,,,,36.1,-95.9
TUL,REPEATER,0,FM,DEAD,145.1100,144.5100,N0FFF,TULSA,Tulsa,88.5,CTCSS,,,,,36.1,-95.9
SW,REPEATER,1,"FM,P-25",OPERATIONAL,444.9500,449.9500,N0GGG,CADDO,Anadarko,,CARRIER,,,,293,,
SE,REPEATER,0,FM,OPERATIONAL,145.2100,,N0HHH,PITTSBURG,Daisy,99.9,CTCSS,,,,,34.6,-95.7
SE,REPEATER,0,FM,OPERATIONAL,bad,,N0III,PITTSBURG,Daisy,,,,,,,34.6,-95.7
""".strip()  # noqa


class TestORSI(base.BaseTest):
    def fetch(self, content=None, **params):
        status = mock.MagicMock()
        radio = orsi.ORSI()
        with mock.patch.object(requests, 'get') as get:
            get.return_value.content = (
                content or COLUMNS + '\r\n' + ROWS).encode()
            radio.do_fetch(status, params)
        self.assertEqual({'status': 'OPERATIONAL'},
                         get.call_args.kwargs['params'])
        return radio._memories, status

    def test_all(self):
        mems, status = self.fetch()
        status.send_end.assert_called_once()
        # No ATV, dead, or broken entries. Sorted by frequency.
        self.assertEqual(['N0HHH', 'N0AAA', 'N0DDD', 'N0CCC', 'N0BBB',
                          'N0GGG'], [m.name for m in mems])
        self.assertEqual(list(range(6)), [m.number for m in mems])
        m = {m.name: m for m in mems}
        a = m['N0AAA']
        self.assertEqual((146700000, '-', 600000, 'FM', 'Tone', 100.0,
                          'Edmond, Oklahoma'),
                         (a.freq, a.duplex, a.offset, a.mode, a.tmode,
                          a.rtone, a.comment))
        self.assertEqual(('DMR', '', 'Edmond, Oklahoma CC7'),
                         (m['N0BBB'].mode, m['N0BBB'].tmode,
                          m['N0BBB'].comment))
        self.assertEqual(('FM', 'Cross', 'DTCS->', 23),
                         (m['N0CCC'].mode, m['N0CCC'].tmode,
                          m['N0CCC'].cross_mode, m['N0CCC'].dtcs))
        self.assertIn('FM/DN', m['N0CCC'].comment)
        self.assertEqual(('TSQL', 88.5), (m['N0DDD'].tmode, m['N0DDD'].ctone))
        self.assertEqual('', m['N0GGG'].tmode)
        self.assertIn('NAC 293', m['N0GGG'].comment)
        self.assertEqual('off', m['N0HHH'].duplex)
        self.assertIn('check access tone', m['N0HHH'].comment)

    def test_filters(self):
        mems, _ = self.fetch(analog_only=True)
        self.assertNotIn('N0BBB', [m.name for m in mems])
        mems, _ = self.fetch(district='OKC')
        self.assertEqual(['N0AAA', 'N0BBB'], [m.name for m in mems])

    def test_distance(self):
        mems, _ = self.fetch(lat='35.47', lon='-97.52')
        self.assertEqual(['N0AAA', 'N0BBB'], [m.name for m in mems[:2]])
        # The one without a location is last
        self.assertEqual('N0GGG', mems[-1].name)
        mems, _ = self.fetch(lat='35.47', lon='-97.52', dist=50)
        self.assertEqual(['N0AAA', 'N0BBB'], [m.name for m in mems])

    def test_failures(self):
        _, status = self.fetch(content='<html>Not found</html>')
        status.send_fail.assert_called_once()
        _, status = self.fetch(district='XX')
        status.send_fail.assert_called_once()
        status = mock.MagicMock()
        with mock.patch.object(requests, 'get', side_effect=(
                requests.exceptions.ConnectionError)):
            orsi.ORSI().do_fetch(status, {})
        status.send_fail.assert_called_once()

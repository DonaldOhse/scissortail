"""Regression tests for bugs fixed in Scissortail"""
import json
import os
import queue
import sys
import tempfile
from unittest import mock

import requests

sys.modules.setdefault('wx', mock.MagicMock())

from chirp import directory  # noqa
from chirp import errors  # noqa
from chirp.drivers import baofeng_uv3r  # noqa
from chirp.drivers import generic_csv  # noqa
from chirp.sources import repeaterbook  # noqa
from chirp.wxui import radiothread  # noqa
from tests.unit import base  # noqa


class TestJobOrder(base.BaseTest):
    def test_writes_first_and_in_order(self):
        for reads in range(1, 40):
            q = queue.PriorityQueue()
            for i in range(reads):
                q.put(radiothread.RadioJob(None, 'get_memory', [i], {}))
            for i in range(reads // 2):
                q.get()
            for i in range(5):
                q.put(radiothread.RadioJob(None, 'set_memory', [i], {}))
                q.put(radiothread.RadioJob(None, 'get_memory', [i], {}))
            jobs = [q.get() for _i in range(q.qsize())]
            self.assertEqual(
                [('set_memory', i) for i in range(5)],
                [(j.fn, j.args[0]) for j in jobs[:5]])
            rest = [j.jobnumber for j in jobs[5:]]
            self.assertEqual(sorted(rest), rest)


class TestFixedGMRSDuplex(base.BaseTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        directory.import_drivers()

    IMAGES = ['RB17A', 'RB26', 'RT76', 'RB23']

    def _radio(self, model):
        path = os.path.join(os.path.dirname(__file__), '..', 'images',
                            'Retevis_%s.img' % model)
        return directory.get_radio_by_image(path)

    def _raw(self, radio, number):
        if radio.MODEL == 'RB17A':
            return radio._memobj.himems[number - 17]
        return radio._memobj.memory[number - 1]

    def test_repeater_channel_stored_simplex(self):
        for model in self.IMAGES:
            with self.subTest(model=model):
                radio = self._radio(model)
                raw = self._raw(radio, 23)
                raw.txfreq.set_value(int(raw.rxfreq))
                mem = radio.get_memory(23)
                self.assertEqual(('+', 5000000), (mem.duplex, mem.offset))
                radio.set_memory(mem)
                self.assertEqual(int(raw.rxfreq) + 500000, int(raw.txfreq))

    def test_transmit_inhibit_is_preserved(self):
        for model in self.IMAGES:
            for number in (17, 23):
                with self.subTest(model=model, number=number):
                    radio = self._radio(model)
                    raw = self._raw(radio, number)
                    raw.txfreq.fill_raw(b'\xFF')
                    mem = radio.get_memory(number)
                    self.assertEqual('off', mem.duplex)
                    radio.set_memory(mem)
                    self.assertEqual(b'\xFF' * 4, raw.txfreq.get_raw())


class TestRepeaterBook(base.BaseTest):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        plat = mock.MagicMock()
        plat.config_file.side_effect = lambda n: os.path.join(self.tmp, n)
        p = mock.patch.object(repeaterbook.chirp_platform, 'get_platform',
                              return_value=plat)
        p.start()
        self.addCleanup(p.stop)
        self.params = {
            'country': 'United States', 'state': 'Oklahoma', 'service': '',
            'lat': '', 'lon': '', 'dist': '', 'openonly': False,
            'cached': False}

    def test_offline_without_cache(self):
        status = mock.MagicMock()
        with mock.patch.object(requests, 'get') as get:
            get.side_effect = requests.exceptions.ConnectionError('offline')
            repeaterbook.RepeaterBook().do_fetch(status, self.params)
        status.send_fail.assert_called_once()
        status.send_end.assert_not_called()
        self.assertTrue(get.call_args.kwargs['timeout'])

    def test_download_interrupted(self):
        status = mock.MagicMock()
        with mock.patch.object(requests, 'get') as get:
            get.return_value.status_code = 200
            get.return_value.iter_content.side_effect = (
                requests.exceptions.ConnectionError('dropped'))
            repeaterbook.RepeaterBook().do_fetch(status, self.params)
        status.send_fail.assert_called_once()

    def test_missing_coordinates_sort_last(self):
        def item(call, lat, lon):
            return {'Rptr ID': call, 'Callsign': call, 'Frequency': '146.7',
                    'Input Freq': '146.1', 'PL': '', 'TSQ': '', 'DMR': 'No',
                    'D-Star': 'No', 'System Fusion': 'No',
                    'FM Analog': 'Yes', 'Region': '', 'Nearest City': '',
                    'Use': 'OPEN', 'Landmark': '',
                    'Operational Status': 'On-air', 'Lat': lat, 'Long': lon}
        os.mkdir(os.path.join(self.tmp, 'repeaterbook'))
        with open(os.path.join(self.tmp, 'repeaterbook',
                               'rb-united_states-oklahoma.json'), 'w') as f:
            json.dump({'count': 3, 'results': [
                item('NONE', '', ''), item('FAR', '36.9', '-94.9'),
                item('NEAR', '35.47', '-97.52')]}, f)
        self.params.update(lat='35.46', lon='-97.51')
        radio = repeaterbook.RepeaterBook()
        radio.do_fetch(mock.MagicMock(), self.params)
        self.assertEqual(['NEAR', 'FAR', 'NONE'],
                         [m.name for m in radio._memories])


class TestErrorMessages(base.BaseTest):
    def test_uv3r_no_response(self):
        err = errors.RadioError('Radio did not send identification')
        with mock.patch.object(baofeng_uv3r, '_uv3r_prep', side_effect=err), \
                mock.patch.object(baofeng_uv3r.time, 'sleep'):
            self.assertRaisesRegex(errors.RadioError, 'did not send',
                                   baofeng_uv3r.uv3r_prep, None)

    def test_csv_no_location(self):
        radio = generic_csv.CSVRadio(None)
        radio._load(iter(['Location,Name,Frequency\n',
                          ',REPEATER,146.520000\n',
                          '2,OK,146.550000\n']))
        self.assertEqual(['Line 2: Invalid Location field'], radio.errors)

"""Tests that need a real wxPython and a display. Run on their own:

    xvfb-run python3 tests/gui/test_clone_dialog.py
"""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

# Importing the application redirects stdout and stderr to its log
RESULTS = os.fdopen(os.dup(2), 'w')

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import wx  # noqa
import wx.lib.newevent  # noqa
import wx.lib.scrolledpanel  # noqa
import wx.lib.sized_controls  # noqa

APP = wx.App()

from chirp import platform  # noqa
platform.get_platform(tempfile.mkdtemp())
from chirp import directory  # noqa
directory.import_drivers()
from chirp.wxui import clone  # noqa


def fake_port(device, description):
    return types.SimpleNamespace(
        device=device, name=os.path.basename(device), description=description,
        manufacturer=None, product=description, hwid='USB', vid=1, pid=2,
        serial_number=None, location=None, interface=None)


class TestFirstDownload(unittest.TestCase):
    """The user has never picked a radio, so nothing is remembered"""
    PORTS = [fake_port('/dev/ttyUSB0', 'USB Serial'),
             fake_port('/dev/ttyUSB1', 'Other Serial')]

    def setUp(self):
        self.errors = []
        p = mock.patch.object(sys, 'excepthook',
                              lambda *a: self.errors.append(a[1]))
        p.start()
        self.addCleanup(p.stop)
        for key in ('last_vendor', 'last_model', 'last_port',
                    'recent_models'):
            if clone.CONF.is_defined(key, 'state'):
                clone.CONF.remove_option(key, 'state')
        self.make_dialog(self.PORTS)

    def make_dialog(self, ports):
        with mock.patch.object(clone.list_ports, 'comports',
                               return_value=ports):
            self.dialog = clone.ChirpDownloadDialog(None)
        self.addCleanup(self.dialog.Destroy)
        self.okay = self.dialog.FindWindowById(wx.ID_OK)

    def choose(self, box, index):
        box.SetSelection(index)
        event = wx.CommandEvent(wx.wxEVT_COMBOBOX, box.GetId())
        event.SetEventObject(box)
        event.SetString(box.GetStringSelection())
        box.GetEventHandler().ProcessEvent(event)

    def choose_vendor(self, vendor):
        box = self.dialog._vendor
        self.choose(box, box.GetItems().index(vendor))

    def test_port_before_model(self):
        self.choose(self.dialog._port, 1)
        self.assertEqual([], self.errors)
        self.assertFalse(self.okay.IsEnabled())
        self.assertEqual('/dev/ttyUSB1',
                         clone.CONF.get('last_port', 'state'))
        self.assertFalse(clone.CONF.get('last_model', 'state'))
        self.assertFalse(clone.CONF.get('recent_models', 'state'))

    def test_okay_needs_model(self):
        self.assertFalse(self.okay.IsEnabled())
        self.choose_vendor('Icom')
        self.assertEqual([], self.errors)
        self.assertTrue(self.okay.IsEnabled())
        self.assertTrue(clone.CONF.get('last_model', 'state'))

    def test_port_then_model(self):
        self.choose(self.dialog._port, 1)
        self.choose_vendor('Icom')
        self.assertEqual([], self.errors)
        self.assertTrue(self.okay.IsEnabled())
        self.assertEqual('/dev/ttyUSB1', self.dialog.get_selected_port())

    def test_first_port_is_preselected(self):
        self.assertEqual('/dev/ttyUSB0', self.dialog.get_selected_port())

    def test_remembered_radio(self):
        self.choose_vendor('Icom')
        self.choose(self.dialog._port, 1)
        model = clone.CONF.get('last_model', 'state')
        self.make_dialog(self.PORTS)
        self.assertEqual([], self.errors)
        self.assertTrue(self.okay.IsEnabled())
        self.assertEqual('Icom', self.dialog._vendor.GetStringSelection())
        self.assertEqual(model, clone.CONF.get('last_model', 'state'))
        self.assertEqual('/dev/ttyUSB1', self.dialog.get_selected_port())

    def test_upload_dialog(self):
        radio = directory.get_radio_by_image(os.path.join(
            os.path.dirname(__file__), '..', 'images', 'Retevis_RB26.img'))
        with mock.patch.object(clone.list_ports, 'comports',
                               return_value=self.PORTS):
            dialog = clone.ChirpUploadDialog(radio, None)
        self.addCleanup(dialog.Destroy)
        self.assertTrue(dialog.FindWindowById(wx.ID_OK).IsEnabled())
        self.choose(dialog._port, 1)
        self.assertEqual([], self.errors)
        self.assertTrue(dialog.FindWindowById(wx.ID_OK).IsEnabled())

    def test_okay_needs_port(self):
        self.make_dialog([])
        self.choose_vendor('Icom')
        self.assertEqual([], self.errors)
        self.assertFalse(self.okay.IsEnabled())


if __name__ == '__main__':
    unittest.main(testRunner=unittest.TextTestRunner(stream=RESULTS))

# Copyright 2022 Dan Smith <chirp@f.danplanet.com>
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
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

import functools
import logging
import requests
import threading
import platform

try:
    import wx
except ImportError:
    wx = None

from chirp import CHIRP_VERSION
from chirp.sources import base
from chirp.wxui import config

CONF = config.get()
LOG = logging.getLogger(__name__)
logging.getLogger('urllib3.connectionpool').setLevel(logging.INFO)
SESSION = None
DISABLED = False
SEM = threading.Semaphore(2)


def get_environment():
    if wx:
        wx_ver = wx.version()
    else:
        wx_ver = 'None'
    return ' // '.join(['Python/%s' % platform.python_version(),
                        '%s/%s' % (platform.system(),
                                   platform.platform()),
                        'CHIRP/%s' % CHIRP_VERSION,
                        'wx/%s' % wx_ver])


class ReportThread(threading.Thread):
    def __init__(self, fn):
        self.__fn = fn
        super(ReportThread, self).__init__()

    def run(self):
        global DISABLED

        try:
            self.__fn()
        except Exception as e:
            LOG.info('Disabling reporting because %s' % e)
            DISABLED = True
        finally:
            SEM.release()


def ensure_session():
    global SESSION
    if SESSION is None:
        SESSION = requests.Session()
        SESSION.headers = {
            'User-Agent': base.HEADERS['User-Agent'],
        }
        for k, v in SESSION.headers.items():
            base.HEADERS[k] = v


def with_session(fn):

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if DISABLED:
            return

        if not SEM.acquire(False):
            return

        ensure_session()

        t = ReportThread(functools.partial(fn, SESSION, *args, **kwargs))
        t.start()

    return wrapper


def report_model(rclass, op):
    """Scissortail does not collect or send usage information"""

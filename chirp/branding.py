# This file is part of Scissortail Radio Programmer, a fork of CHIRP.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Everything that makes this build Scissortail rather than CHIRP.

Keep fork identity here so merges from upstream stay easy. CHIRP_VERSION in
chirp/__init__.py is still the upstream version we are based on.
"""

APP_NAME = 'Scissortail'
APP_FULL_NAME = 'Scissortail Radio Programmer'
APP_VERSION = '0.1.0~test6'
MODIFIED_NOTICE = ('Modified from CHIRP 20261225 by the Scissortail project, '
                   'December 2026')

# Where users report bugs. The menu item is hidden until this is set.
BUG_URL = 'https://github.com/DonaldOhse/scissortail/issues'

# RadioReference issues keys per application. The menu item is hidden until
# Scissortail has its own.
RADIOREFERENCE_KEY = ''


def rebrand(text):
    """Use our name in (translated) user interface text.

    This lets us keep using the upstream translations. Text that is really
    about the CHIRP project or its website is left alone.
    """
    if 'chirpmyradio' in text.lower() or 'CHIRP website' in text:
        return text
    return text.replace('CHIRP', APP_NAME)


def install_translation(wx):
    """Make wx.GetTranslation() return rebranded text"""
    original = wx.GetTranslation

    def translate(*args, **kwargs):
        return rebrand(original(*args, **kwargs))

    wx.GetTranslation = translate

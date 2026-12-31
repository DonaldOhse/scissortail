# Scissortail Radio Programmer

Free, open-source software for programming amateur and two-way radios.

Scissortail is a fork of [CHIRP](https://www.chirpmyradio.com) by Dan Smith
and the CHIRP contributors, who wrote nearly all of this code. Scissortail is
not affiliated with or supported by the CHIRP project, so please don't report
Scissortail bugs there. Report them in
[Scissortail's issues](https://github.com/DonaldOhse/scissortail/issues) instead.

Modified from CHIRP 20261225 by the Scissortail project, December 2026.

- License: GPL version 3, see `COPYING`
- Based on: CHIRP 20261225 (git tag `upstream-20261225`)
- Fork identity (name, version, links): `chirp/branding.py`
- Build the Debian/Ubuntu package: `packaging/build-deb.sh`

The Python package is still called `chirp` to keep upstream merges simple.
Settings are kept in `~/.scissortail`, separate from CHIRP.

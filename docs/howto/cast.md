# How to show an image, video or music on the TV

`qn85ctl cast` uses the TV's built-in media renderer (DLNA, port 9197), the
same service phones use for "cast to TV". The TV shows the media **full
screen in its own player**, with no browser frame.

```bash
qn85ctl cast show robot.jpeg                         # a local file
qn85ctl cast show holiday.mp4                        # local video (streams while qn85ctl runs)
qn85ctl cast show "https://example.com/photo.jpg"    # a URL: the TV fetches it itself
qn85ctl cast status                                  # what the TV's player is doing
qn85ctl cast stop                                    # stop the player
```

Press **Back** or **Home** on the remote to leave the picture.

## Local files

qn85ctl briefly serves **that one file** from your computer:

- only on your private LAN address;
- at a random secret path; nothing else is reachable;
- with byte ranges, so videos can seek.

Then it tells the TV to play it. Before contacting the TV, it fetches the file
from itself over the LAN to make sure the TV will be able to reach it.

- **Images:** once the TV has fetched the image, serving stops and the image
  stays on screen. Use `--keep-serving` to keep the file available.
- **Video and audio:** they stream from your computer, so keep qn85ctl running
  and press Ctrl+C to stop.

**macOS firewall:** the TV must be able to connect to your computer.

- **If the Python running qn85ctl is blocked:** some builds (e.g. pyenv's) can't
  get a firewall rule at all. qn85ctl then serves the file through **Apple's
  `/usr/bin/python3`** instead, which macOS usually allows.
  - The same safeguards apply: one file, a secret path, your LAN address only.
  - It's a separate small script
    (`cast/helper_server.py`, standard library only).
  - qn85ctl only uses it when Apple's Command Line Tools are installed.
    Otherwise running it would pop an install dialog.
- **If that's blocked too,** qn85ctl reports *"Connections to this computer are being dropped"*, allow
incoming connections for the Python running qn85ctl. `qn85ctl doctor` prints
the exact commands. See [troubleshooting](../troubleshooting.md).

## URLs

For `http(s)` links, qn85ctl works out the media type from the server's
`Content-Type` header (links like Google image URLs have no file extension) or
the extension. Pass `--mime image/jpeg` if it guesses wrong.

- **Images are relayed by default.** qn85ctl downloads the image (up to 50 MB,
  into a temporary folder that's deleted afterwards) and serves it to the TV
  over plain LAN http, like a local file. The TV's own downloader fails on many
  real-world image links: https links with query strings give `ERROR_OCCURRED`
  after about 8 s on the QN85B. Use `--direct` to let the TV fetch the link
  itself.
- **Video and audio go direct by default:** the TV streams them from the
  internet without anything being downloaded to your computer. qn85ctl waits
  out `TRANSITIONING` and reports `ERROR_OCCURRED` if the TV can't load the
  link. Use `--relay` to download and serve it from your computer instead.

A photo that is showing is never reported as `PLAYING`; it counts as sent when
the TV has fetched it.

## Formats

JPEG, PNG and MP4 (H.264/H.265) are the safe choices. Support for other
formats depends on the TV's player. Web pages aren't media; this command only
accepts `image/*`, `video/*` and `audio/*`.

Verified on the reference QN85B: a local JPEG was fetched by the TV and shown
full screen.

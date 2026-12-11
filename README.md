<p align="center"><img src="spotdiff/assets/SpotDiff.png" width="220" alt="SpotDiff icon"></p>

# SpotDiff

Drop in the old and new OMF/AAF from editorial. SpotDiff shows what was added, moved, trimmed, changed level or removed. Then it spots those clips into the open Pro Tools session: new tracks, exact source in/out, handles kept in the file, and a marker at each change.

## Install

```bash
cd ~/Downloads && unzip -o SpotDiff.zip && bash SpotDiff/install.sh && open ~/Applications/SpotDiff.app
```

It needs Python 3.9 or later (`xcode-select --install` provides it). It downloads its packages once and runs offline after that.

## Use

1. Drop the cut you've been mixing on **Old cut** and the new turnover on **New cut**. You can also drop both files at once; the older file becomes the old cut. SpotDiff compares them straight away.
2. Click a count (Added, Moved...) to filter the list. Hover a row or a bar to see that clip's change on the map.
3. Tick the clips you want. Added, moved and trimmed clips are ticked by default.
4. Click **Spot to Pro Tools**. This needs Pro Tools **2025.6+** with your session open. Each source track gets a new `DIFF <track>` track.
   With an older Pro Tools, use **Export → Timestamped WAVs**. Import the WAVs and spot them to their original time stamp.

**Spot not at the cut's timecode in your session?** Say several spots share one session, and this one starts at a marker at 03:00:00:00. Click the placement button next to Export (it reads *Cut timecode*) and choose **Manual position**, then type where this spot starts in your session. Or choose **On a session marker** and pick one of the session's markers. SpotDiff lines up the cut's first frame of action (01:00:00:00, or whatever you type) with that point. Everything shifts by the same amount, clips and markers alike. If the line-up would put anything before the session start, it stops before touching the session.

CLI:

```bash
spotdiff old.omf new.aaf                       # print the change list
spotdiff old.omf new.aaf --csv changes.csv     # save it
spotdiff old.omf new.aaf --wavs ~/Desktop/chg  # one BWF per change
spotdiff old.omf new.aaf --spot                # straight into Pro Tools
spotdiff old.omf new.aaf --spot --to-marker "Spot 3"            # cut's 01:00:00:00 onto a marker
spotdiff old.omf new.aaf --spot --line-up 01:00:00:00 --to 03:00:00:00
```

## How it decides what changed

Each clip is traced back to its original source (tape/import mob), so consolidated or renamed media still matches. If an exporter renumbers sources, SpotDiff falls back to the clip and file names and the source timecode. A clip in the new cut that plays the same part of the same source as a clip in the old cut is the same clip:

- **Moved**: its sync point shifted.
- **Trimmed**: its source in or out changed.
- **Level**: only its clip gain changed.
- **Added / Removed**: it has no match in the other cut.

When a re-export re-consolidates the media, IDs and offsets no longer line up. SpotDiff then finds each clip's actual samples inside the other cut's media to get the exact offset. This still works when the handle length changed, when one export is 16-bit and the other 24-bit, or when the two exports resampled the audio a little differently.

Moves under half a frame are ignored, since that's rounding between exporters. Change this with `--tolerance-ms`.

## Troubleshooting

- The app logs errors to `~/Library/Logs/SpotDiff/spotdiff.log`.
- To see everything SpotDiff read from two files (one clip per line, no audio):

```bash
spotdiff --dump old.omf new.aaf > ~/Desktop/spotdiff-debug.txt
```

## Formats

- **OMF 2.0**, embedded or linked media, in both the older and newer container layouts, including files over 4 GB. Clips wrapped in nested scopes (as in Media 100 and Premiere mix-prep OMFs) are read. OMF 1 isn't read.
- **AAF**, embedded or linked media. Avid, Pro Tools and Premiere layouts are handled.
- Spotting and WAV export read WAV, BWF, RF64, AIFF and AIFC (PCM or float). Linked MXF still diffs, but its clips are skipped when spotting.

## Security audit

All third-party code was reviewed before use:

- **pyaaf2**: vendored, pure Python, MIT. It has no network or process calls.
- **pywebview**: its HTTP server binds to 127.0.0.1 only, and it has no telemetry.
- **grpcio**: Google's gRPC. It talks only to Pro Tools on localhost:31416.
- **bottle, proxy_tools**: small, pure Python. bottle's reloader (the only part that starts a subprocess) isn't used.
- **The UI**: 87 npm packages, installed with `--ignore-scripts`. `npm audit` found 0 issues, and no package has install hooks. The UI is compiled to static files, so the Mac doesn't need Node.
- **PTSL**: called with a hand-written 60-line encoder instead of Avid's generated code. Command IDs and field names come from Avid's PTSL 2025.10 proto.

## Develop

```bash
python3 tests/test_spotdiff.py                         # readers, diff, WAVs, fake Pro Tools
cd ui && npm ci --ignore-scripts && npx vite build     # rebuild spotdiff/web
python3 tests/make_icon.py                             # icons from art/SpotDiff-logo.png
```

## Credits

Design follows [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky (CC BY 4.0). Components are in the style of [shadcn/ui](https://ui.shadcn.com) (MIT), with NumberTicker and BorderBeam adapted from [Magic UI](https://magicui.design) (MIT). AAF reading uses [pyaaf2](https://github.com/markreidvfx/pyaaf2) by Mark Reid (MIT). The OMF reader was written from the OMF 2.0 spec, with the open Omfoo reader and Ardour's omftool as references.

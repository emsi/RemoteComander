# RemoteComander

## Quick start

[**Download RemoteComander.pyz**](https://github.com/emsi/RemoteComander/releases/latest/download/RemoteComander.pyz)
from the [latest release](https://github.com/emsi/RemoteComander/releases/latest)
to copy files and whole folders between Linux and your ZX Spectrum Next.

Open a Linux terminal in the download directory and run `chmod +x RemoteComander.pyz` once.

Make sure you can reach the AlpineNext web panel on the Pi Zero accelerator.
On the Next, start `.spiserv` from NextBASIC and leave it running.
In the Linux terminal, replace `<AlpineNext_IP>`, including the brackets, with the Pi’s IP address.

```sh
./RemoteComander.pyz --host <AlpineNext_IP>
```

Enter your AlpineNext dashboard password when prompted. Use a trusted LAN
because the connection uses unencrypted HTTP. The left pane opens the
current directory and the right pane opens `C:/` on the Next.

You need Python 3.11+ with curses and a UTF-8 terminal at least 80 × 24.
The launcher has no pip dependencies. To try it without a Next, run
[`./RemoteComander.pyz --demo`](#try-a-whole-directory).

## Two panes, one keyboard

RemoteComander uses the two-pane layout of Norton Commander and the number
keys of [Calm Commander](https://shrek128.itch.io/calmcommander).
Choose a destination in one pane, switch to the other with **Tab** and press
**5** to copy the highlighted file or folder. Press **D** to change Next drives.

![RemoteComander in demo mode with MyGame selected on Linux and C:/Games open in the Next pane](docs/images/remotecomander.png)

<details>
<summary>Watch a 25-second demo of copying a folder and checking its subfolders</summary>

![Keyboard walkthrough showing the copy prompt, transfer progress and the files inside C:/Games/MyGame/Levels](docs/images/copy-folder.gif)

The screenshot and recording use the offline demo with extra sample files.
The recording pauses at each step so you can follow the keys.

</details>

## Try a whole directory

To practice with temporary files on both sides, start the offline demo.

```sh
./RemoteComander.pyz --demo
```

1. Press **2**, **End**, **Enter** to open `C:/Games`.
2. Press **1** to return to the highlighted local directory `MyGame`. Leave
   the cursor on the directory itself.
3. Press **5** and review the source, destination, entry count and size. Press
   **Y** to copy. Open `C:/Games/MyGame` in the right pane to see the result.
4. Press **D**, type **D** and press **Enter** to browse the second drive.
   Press **Q** to exit. Demo files on both sides are temporary.

For several selections, mark each with **Space** before pressing **5**.
To download a directory, choose the local destination first, then highlight
the directory on the Next and press **5**.

## Compatibility

| Setup | What to expect |
| --- | --- |
| Linux | Tested on x86-64 Ubuntu 24.04 with Python 3.12 and ncurses 6.4. The `.pyz` requires Python 3.11 or later with curses. |
| ZX Spectrum Next | A user reported a successful multi-file upload on a KS3 Issue 5 Next with a Pi Zero accelerator. Other board revisions are unverified. |
| Pi and Next software | The Pi must be reachable over the LAN. RemoteComander targets the AlpineNext 0.5.8 web panel, which talks to SPIServe on the Next over SPI. |
| Offline demo | Runs on Linux using temporary folders for both panes. No Pi, Next or network connection required. |
| Other systems | Native Windows is unsupported. WSL, macOS and BSD are untested. |

## Connection options and troubleshooting

RemoteComander keeps the dashboard password in memory and uses no SSH.
Avoid simultaneous operations from the browser’s Files tab. Check the right
pane before writing and press **D** to change drives. For a first transfer,
try copying a small directory to the Next and back into a fresh local folder.

The defaults are port 8080, user `root`, the current local directory and
`C:/`. Override them with `--port`, `--user`, `--local` and `--drive`
(e.g. `D` or `D:/Games`). The socket timeout is 60 seconds for connections,
sending and ordinary requests. Upload and download replies allow 300 seconds
of inactivity because the Pi can be busy with the card. Use `--timeout 120`
to apply a single limit in seconds to all socket operations. Without
`--host` or `--demo`, the left pane is **live** and the right pane starts
disconnected. Press **2** to connect or **N** to change Pi.

The first requests fetch a CSRF cookie and list a drive. A timeout such as
`No STX received` means the file server did not reply as expected. Check
`.spiserv` and the selected drive, then press **2** and **R**. **P** offers
the web panel's explicit server check. Confirming it may load SPIServe into
Next RAM if the ping fails. Use it only when that is safe. Browsing never
invokes this action.

## Keys

| Keys | Action |
| --- | --- |
| 1 / 2 / Tab | Local / Next / switch panes |
| Arrows, Home, End, PgUp, PgDn | Move the cursor |
| Enter / Backspace | Open directory or view file / parent |
| D / G / S | Choose Next drive / go to path / find by prefix |
| Space or Insert | Mark and advance |
| + / - / * | Mark by wildcard / unmark by wildcard / invert |
| 3 / 4 | View text or hex / edit UTF-8 text |
| 5 / 6 | Copy / move to opposite pane |
| 7 / 8 / 9 | Make directory / delete / rename |
| 0 / H / Q | Menu / help / quit |
| N / R / P | Connect / refresh / check or start SPIServe |
| Ctrl+U / Esc | Clear input / cancel dialog or request a stop between steps |

**4** edits a temporary copy with `VISUAL`, `EDITOR` or `vi`, in that order.
Use an editor that waits until you close the file. Saving to the original
location requires confirmation. **8** permanently removes the selection after
confirmation. There is no trash folder.

## Transfer behaviour and limits

- Copies include hidden files, nested directories and empty entries. Existing
  directories merge. Extra destination files stay in place.
- When transferring several files, the first **Copy** or **Move** dialog
  counts existing and new files, including files in subdirectories. If any
  exist, press **A** to overwrite all matches, **S** to skip all matches,
  or **Y** to decide individually. **N** or **Esc** cancels before any
  files are written. New files still transfer with Skip All.
- In the individual **File already exists** dialog, press **O** to overwrite
  one file, **S** to skip one or **Esc** to stop. **A Overwrite All** and
  **N Skip All** apply to this and remaining conflicts. The next transfer
  asks again.
- The manager checks the tree before writing. Links, special files, incompatible
  names and ambiguous case matches can stop a transfer. Each request uses a
  full Next path such as `D:/Games/MyGame/game.bas`.
- **5 Copy** writes directly to the chosen filename. Overwrite writes in
  place. Copy does not rename, stage, back up, retry or download a second
  copy. It checks the Pi's result and size. An interrupted write can leave
  a partial file under the chosen name, including after an overwrite.
- The first bar measures the transfer between Linux and the Pi. After sending
  a file, RemoteComander shows **Waiting for write confirmation** with a
  moving indicator and a timer. The Pi reports only the final result of the
  SD-card write. The indicator shows that the request is pending.
- **Confirmed** counts whole files in bytes. During an upload the total
  advances when the Pi confirms each file. During a download it advances
  after the local write completes.
- One worker handles Pi requests in sequence. The terminal stays responsive.
  **Esc** requests a stop between steps. A pending request can still finish
  or time out. Files are buffered individually in memory.
- On error, read the failed step and any Pi reply. If there was a timeout,
  wait until the Pi is idle, then press **2** and **R** to inspect the Next
  directory. A failed transfer leaves completed files and any partial file
  in place. Retry a copy only when ready to overwrite that destination.
- A move rechecks both copies before source deletion begins. Any skip keeps
  all sources. Stopping during deletion can leave some sources already
  removed. Completed changes remain after cancellation or failure.
- **4 Edit** still stages editor saves. A failed save or an interrupted
  copy from an earlier version may leave `RCxxxxxx.TMP` or `RCxxxxxx.BAK`.
  Inspect those files before deleting or renaming them.
- Copying preserves file contents and structure. New Linux files start with
  private permissions. Replacements retain ordinary local permission bits.
  Timestamps, ownership, ACLs and other filesystem metadata are outside scope.

## Development and verification

Read the [specification](SPECIFICATION.md) for the controls, protocol references
and hardware acceptance plan.
The tests use disposable directories, a loopback HTTP server and a real curses
session in a private tmux server. The terminal tests skip if tmux is absent.
They do not contact a Pi.

```sh
python3 -B -m unittest discover -v
```

### Build a single-file launcher

Run this command at the repository root to package the application modules
and the license. The resulting `RemoteComander.pyz` can be used from any
directory on a Linux host with Python and curses.

```sh
python3 - <<'PY'
import zipapp
zipapp.create_archive(
    ".", "RemoteComander.pyz", interpreter="/usr/bin/env python3",
    main="remotecomander.__main__:main",
    filter=lambda path: path.as_posix() == "LICENSE" or (
        path.parent.as_posix() == "remotecomander" and path.suffix == ".py"
    ),
)
PY
./RemoteComander.pyz --demo
```

## License

RemoteComander is distributed under the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE).
Its SPDX identifier is `LicenseRef-MITNC-1.0`.

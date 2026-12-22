# RemoteComander · version 1 specification

RemoteComander is a keyboard-operated file manager for a Linux terminal. Its left
pane browses the Linux filesystem. Its right pane browses the drives of a ZX
Spectrum Next running SPIServe. The Pi Zero accelerator relays file operations
over SPI through the AlpineNext web interface.

The primary task is to select a local project directory, select a destination
on C: or D: and copy the whole directory with one command. The same operation
in the other direction backs up a directory from the Next.

## Screen and navigation

The default screen has two bordered panels of equal height, directory paths,
a highlighted active pane, separate cursors, marks, file sizes and totals, a
status line and a numbered command strip. Directories precede files. Names
sort case-insensitively. The full current name is available even if clipped
in the list. Resizing preserves both pane positions. A small terminal shows
a resize hint. The target minimum is 80 columns by 24 rows.

The digit keys follow [Calm Commander](https://shrek128.itch.io/calmcommander).
The left and right locations remain independent. No function key is required.

| Key | Action |
| --- | --- |
| 1 / 2 | Focus Local / Next |
| Tab | Switch panes |
| Up / Down, PgUp / PgDn, Home / End | Move the active cursor |
| Enter | Open a directory or view a file |
| Backspace / Delete | Go to parent, reselect the child just left |
| Space / Insert | Toggle a mark and advance |
| + / - / * | Mark by wildcard, unmark by wildcard, invert marks |
| S | Find a name by prefix |
| G | Go to a directory on the focused side |
| D | Select a Next drive by letter from either pane |
| 3 | View the focused file as text or hexadecimal |
| 4 | Edit the focused text file using a local editor, confirm saving |
| 5 | Copy marks or the focused item to the opposite pane |
| 6 | Move using verified copy followed by source deletion |
| 7 | Create a directory |
| 8 | Delete marks or the focused item after confirmation |
| 9 | Rename the focused item without replacing another |
| 0 | Command menu |
| R | Refresh the active directory or retry a connection |
| H / ? | Show the key guide |
| Q | Quit |
| Escape | Cancel the current dialog or request cancellation between transfer steps |

Digits are literal input inside a text field. The parent row cannot be marked,
copied or removed. Hidden local entries remain visible. Dot directories and
files are included in tree copies. Symlinks and special files are never followed
as part of a recursive operation. Enter does not execute programs.

## Connection and drives

* Use Python 3.11+ and the standard library, including curses. Support a
  local start directory, an initial Next path and a configurable Pi host,
  port and user. Prompt for a masked password. Keep it in memory only.
* Use HTTP Basic and the dashboard's CSRF cookie and matching query field.
  HTTP is unencrypted. Use a trusted LAN. Do not start SSH, UART, a daemon
  or a background synchronizer.
* The user starts `.spiserv` on the Next. Browsing uses the SPI Files CGI.
  Do not call its `status` action automatically. AlpineNext 0.5.8 may stage
  server code in Next RAM when its ping fails. Offer that action explicitly
  with an explanation and confirmation.
* Use absolute drive-qualified paths such as `D:/Games/Level 1` for every
  operation, regardless of the server's working directory. Opening a drive
  lists its root. Only change the visible location after a successful listing.
  If a drive is absent or unreadable, keep the old directory and explain the
  failure. Do not substitute C: for an unavailable D:.
* No hard-coded machine address. With no connection, local browsing and
  local operations remain usable. A demo mode models C: and D: in disposable
  directories without network access.
* Target the [AlpineNext 0.5.8 distribution](https://www.specnext.com/latestdistro/).
  The public image's `/opt/controlpanel-cgi/cgi-bin/spifs` defines the requests.
  The [KS3 drive notes](https://www.retrorealm.org/articles/alpinenext-spi-and-sd-card-access)
  describe why using absolute paths matters for the secondary drive.

## Data handling

1. Show source, destination and operation before a transfer. Recurse into
   selected directories, preserving the top-level names, empty directories
   and binary data. Merge matching directories. Never prune extra files.
2. Reject invalid Next names, traversal components, ambiguous case collisions
   and file/directory conflicts. Treat a failed listing as a failure, never
   as an empty destination. Recheck the selected objects before changes.
3. For multiple files, show existing and new file counts at confirmation.
   If any files exist, offer **A** Overwrite All, **S** Skip All and **Y**
   Ask Each before any write. **N** and **Esc** cancel the transfer here.
   For an individual conflict offer **O** Overwrite, **A** Overwrite All,
   **S** Skip, **N** Skip All and **Esc** Cancel. Bulk choices apply to this and
   subsequent file conflicts in the current copy or move, including
   subdirectories. Reset the choice on completion, cancellation or error.
   Skip All still transfers new files. Copy directly to the requested
   filename in either direction. On overwrite, write in place.
   Keep completed and partial files after errors. No temporary names,
   automatic backups, renames, read-back downloads or retries for Copy.
   Check the returned status and size. Empty downloads use the listing
   because the 0.5.8 binary endpoint rejects zero-byte results.
4. Keep Pi HTTP work on a single worker thread. Draw a progress dialog with
   source, destination, entry count, current step, byte counts and elapsed
   time. Show a percentage for measurable network transfers. While waiting
   for the Pi to confirm a card write, replace the file percentage with
   an animated indicator and elapsed wait time. Advance the confirmed total
   only after a successful write. Keep input and resizing responsive while
   waiting. Report the failed operation, path,
   any server error and the known byte counts. After a timeout, show the
   error immediately and leave the next remote refresh to the operator.
5. For moves, retain sources until all copies have succeeded. On skips,
   cancellation or failed verification, do not start deleting sources.
   Confirm recursive deletion with the target and item count. Failures
   during deletion must be visible. Other clients should not modify a tree
   under transfer.
6. Serialize SPIServe requests. Show errors without exiting the manager,
   including a useful hint when the server is absent. Never log credentials.
   No changes to the Pi installation or Next firmware are required.

## Acceptance

- Prove pane switching, ordinary digit commands, marking, navigation, resizing
  and quitting in a real terminal or a pseudo-terminal.
- Exercise C: and D: with different contents and a missing drive. Test the HTTP
  contract against a local fixture including authentication, CSRF, absolute
  paths, binary bodies, empty files, failures and explicit server start.
- Round-trip a marked directory tree containing nested folders, spaces, empty
  entries and binary data. Test conflicts, cancellation, failure recovery,
  source retention, rename and deletion. Check the HTTP request sequence
  for a direct overwrite and simulate a Pi that writes only part of the file
  before timing out. Check that the progress dialog updates during the wait.
- Qualify real hardware separately. Explain the planned requests first. With
  permission, verify read-only C: and D: listings, then use a dedicated test
  directory for a round trip and compare the bytes. Do not report the physical
  checks as passed on the strength of the local tests.

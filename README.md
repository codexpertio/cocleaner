# CoCleaner

Free up disk space on **Ubuntu** and **Windows**. CoCleaner shows you caches,
temp files and leftovers, and removes only what you approve.

> Independent open source project. Not affiliated with Canonical, Microsoft or
> the makers of CCleaner.

<p>
  <img src="docs/screenshots/overview.png" width="49%" alt="Overview page showing how much space can be freed and the largest items, on Ubuntu">
  <img src="docs/screenshots/windows-overview.png" width="49%" alt="Overview page showing how much space can be freed and the largest items, on Windows">
</p>

*Ubuntu on the left, Windows on the right.*

## What it does

The same app, with the same pages, on both systems:

| | Ubuntu | Windows |
|---|---|---|
| **Your files** | Browser and app caches, thumbnails, Trash | Browser and app caches, thumbnails, temp files, crash reports, Recycle Bin |
| **Developer caches** | pip, npm, Yarn, Composer, Playwright, Docker and more | The same, and NuGet |
| **System** | APT and snap caches, old snaps, logs, temp files, crash reports | Windows Update downloads, old logs, temp files, crash reports, replaced updates |
| **Leftovers** | Data of removed apps, old kernel folders, broken launchers, installers | Data of removed apps, broken shortcuts, installers |
| **Uninstall** | APT, Snap, Flatpak, AppImage, with their data | Desktop and Store apps, with their data |
| **Memory** | See what uses it, close apps, clear swap, drop cache, low memory alert | The same, except clear swap, which Windows does not have |
| **History and command line** | Yes | Yes |

On Windows, CoCleaner does not clean the registry, on purpose: that frees almost
nothing and can break Windows.

## Install

Download the file for your system from the
[Releases page](https://github.com/codexpertio/cocleaner/releases).

### Ubuntu 22.04 or later

In a terminal, go to the download folder and run:

```bash
sudo apt install ./cocleaner_*_all.deb
```

Then open **CoCleaner** from the app menu.

### Windows 10 or 11 (64-bit)

Download and open the `CoCleaner-Setup` file, then open **CoCleaner** from the
Start menu.

The file is not signed, so Windows may show "Windows protected your PC". If you
downloaded it from the Releases page above, choose **More info → Run anyway**.

### Updates

CoCleaner tells you when a new version is out. Click
**Update** in the bar at the top and approve it. The app checks the download,
installs it and opens again.

It asks GitHub once a day and sends nothing about you. To stop that, turn off
**Preferences → Check for updates**. You can still look yourself with
**menu → Check for Updates**.

## Use

### Clean up

<p>
  <img src="docs/screenshots/clean.png" width="49%" alt="Clean page with safe items ticked and others marked for review, on Ubuntu">
  <img src="docs/screenshots/windows-clean.png" width="49%" alt="Clean page with safe items ticked and others marked for review, on Windows">
</p>

1. Open **Clean**. The app scans first and changes nothing.
2. Click the arrow on a row to see exactly what is in it.
3. Tick what you want to remove, then click **Clean…** and confirm.

Your password is asked only when system files are selected.

| Label | Meaning |
|---|---|
| Safe | Ticked for you. Ubuntu or the app makes it again when needed |
| Review | Not ticked. Look inside first |
| Expert | Hidden until you turn on **Preferences → Show Expert items** |
| Sign-out | May sign you out of some apps |

### Uninstall an app

<p>
  <img src="docs/screenshots/uninstall.png" width="49%" alt="Uninstall page listing an app, its package and its data, on Ubuntu">
  <img src="docs/screenshots/windows-uninstall.png" width="49%" alt="Uninstall page listing an app, its package and its data, on Windows">
</p>

1. Open **Uninstall** and pick an app.
2. Check the packages and app data listed. Untick any data you want to keep.
3. Click **Uninstall…** and choose whether app data goes to Trash or is deleted.
4. On Windows, the app's own uninstaller opens. Follow its steps. CoCleaner
   removes the data only after the app is gone.

Apps that the system itself depends on cannot be removed.

### Free memory

Open **Memory** and click **Close** next to an app. Save your work first.

A low "free" figure is normal: the system uses spare memory to keep recent files
ready. Look at "available" instead.

## Before you delete: sign-outs and lost data

| Action | What happens to your logins |
|---|---|
| Clean browser cache | You stay signed in. Cookies and passwords are not touched |
| Clean other app caches | Some apps may ask you to sign in again |
| Clean data of removed apps | Saved logins of those apps are removed |
| Uninstall an app with its data | You are signed out. Its logins and settings are removed |

- **Uninstalling a browser with its data signs you out of every website in it.**
  Bookmarks and passwords that are not synced go too. Turn on sync or export
  them first.
- **Removing a Snap app always deletes its data permanently**, even if you want
  to keep it. This includes Firefox, which is a Snap on Ubuntu by default.
- "Trash" means the Recycle Bin on Windows.
- Caches and system files are deleted permanently. App data goes to Trash unless
  you choose otherwise, so you can restore it until you empty the Trash.
- **Removing a Microsoft Store app always deletes its data permanently.**
- To protect a folder, add it under **Preferences → Folders never to touch**.

## Command line

Commands that remove things only show what they would do until you add `--apply`.

| Command | What it does |
|---|---|
| `cocleaner scan --details` | List everything that can be cleaned |
| `sudo cocleaner clean --apply` | Remove everything marked Safe |
| `cocleaner clean dev-caches --item pip --apply` | Remove one item |
| `cocleaner apps` | List installed apps |
| `cocleaner uninstall NAME --apply` | Remove an app and its data |
| `cocleaner uninstall NAME --keep-data --apply` | Remove an app, keep its data |
| `cocleaner memory` | Show what uses memory |
| `cocleaner history` | Show what was removed |
| `cocleaner update --apply` | Install the newest version |
| `sudo cocleaner --user NAME scan` | Scan another user's home |

On Windows, use `"C:\Program Files\CoCleaner\cocleaner-cli.exe"` instead of
`cocleaner`, without `sudo`. Windows asks for approval when it is needed.

See `cocleaner --help` for the rest.

## Problems

- **"Software update is running":** wait for the update to finish, then try again.
- **A browser cache cannot be ticked:** close the browser, then click the scan button.
- **An app "runs as another user":** it was started with `sudo`. Close it yourself.
- **Disk space did not change:** empty the Trash.

Found a bug? [Open an issue](https://github.com/codexpertio/cocleaner/issues)
with your Ubuntu or Windows version, what you did, and the message you saw. Check the text
for private folder names before posting.

## Remove CoCleaner

**Windows:** uninstall CoCleaner in Windows Settings, then delete the folder
`%LOCALAPPDATA%\CoCleaner`, which holds your preferences and history.

**Ubuntu:**

```bash
sudo apt purge cocleaner
rm -rf ~/.config/cocleaner ~/.local/state/cocleaner
rm -f ~/.config/autostart/cocleaner-monitor.desktop
```

The last two lines remove your preferences, history and memory alert.

## Build it yourself

```bash
git clone https://github.com/codexpertio/cocleaner.git
cd cocleaner
packaging/build-deb.sh
sudo apt install ./dist/cocleaner_*_all.deb
```

On Windows, install [Inno Setup 6](https://jrsoftware.org/isinfo.php) and
[MSYS2](https://www.msys2.org). Then, in the MSYS2 UCRT64 terminal:

```bash
pacman -S --needed git mingw-w64-ucrt-x86_64-{gtk4,libadwaita,python-gobject,pyinstaller}
packaging/windows/build.sh
```

## Contribute

Pull requests are welcome. Please run the tests first. They use a temporary fake
system and never touch your files:

```bash
python3 -m unittest
```

Try changes that remove system files in a virtual machine or container.

| Folder | Contents |
|---|---|
| `cocleaner/core` | Scanning, sizes, safety checks, removal |
| `cocleaner/rules`, `leftovers` | What can be cleaned |
| `cocleaner/apps` | Finding and uninstalling apps |
| `cocleaner/memory` | Memory use, closing apps |
| `cocleaner/helper` | The only part that runs as root |
| `cocleaner/gui`, `cli` | Window and command line, for both systems |
| `cocleaner/platform.py` | Picks the Ubuntu or the Windows code |
| `cocleaner/windows` | Windows rules, apps, memory and helper |

The window runs as you, never as root or administrator. System changes go through
a small helper that needs your approval (`pkexec` on Ubuntu, the administrator
prompt on Windows). It scans again by itself and refuses anything it did not
find. Design notes: [PLAN.md](PLAN.md) and [UI.md](UI.md).

## License

[GNU General Public License v3.0](LICENSE). It comes with no warranty.

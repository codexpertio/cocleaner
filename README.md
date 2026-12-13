# CoCleaner

Free up disk space on **Ubuntu** and **Windows**. CoCleaner shows you caches,
temp files and leftovers, and removes only what you approve.

> Independent open source project. Not affiliated with Canonical, Microsoft or
> the makers of CCleaner.

![Overview page showing how much space can be freed and the largest items](docs/screenshots/overview.png)

## What it does

| | Ubuntu | Windows |
|---|---|---|
| Browser cache, temp files, crash reports | Yes | Yes |
| Developer caches (pip, npm, Playwright and more) | Yes | Yes |
| Trash or Recycle Bin, downloaded installers | Yes | Yes |
| History of everything removed | Yes | Yes |
| System files: logs, APT cache, old snaps, old kernels | Yes | Not yet |
| Uninstall apps together with their data | Yes | Yes, except Store apps |
| See and free memory | Yes | Not yet |
| Command line | Yes | Not yet |

The Windows version is new. It only touches your own files and never needs
administrator rights itself; an app's own uninstaller may ask for them. It does not clean the registry, on purpose: that frees
almost nothing and can break Windows.

## Install

Download the file for your system from the
[Releases page](https://github.com/codexpertio/cocleaner/releases).

### Ubuntu 24.04 or later

In a terminal, go to the download folder and run:

```bash
sudo apt install ./cocleaner_1.0.0_all.deb
```

Then open **CoCleaner** from the app menu. To update, install the newer file
the same way.

### Windows 10 or 11 (64-bit)

Open `CoCleaner-1.0.0.exe`. There is nothing to install.

The file is not signed, so Windows may show "Windows protected your PC". If you
downloaded it from the Releases page above, choose **More info → Run anyway**.

## Use on Windows

1. Open CoCleaner. It scans first and changes nothing.
2. Open a row to see what is in it, and tick what you want to remove.
3. Click **Clean…** and confirm.

Close your browser first to clean its cache. Files that a program is using are
left alone. Installers go to the Recycle Bin; everything else is deleted
permanently.

To uninstall an app, open the **Uninstall** tab, pick the app and click
**Uninstall…**. The app's own uninstaller opens; follow its steps. Then CoCleaner
shows the data the app left behind. What you leave ticked goes to the Recycle Bin.

## Use on Ubuntu

### Clean up

![Clean page with safe items ticked and others marked for review](docs/screenshots/clean.png)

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

![Uninstall page listing an app, its package and its data](docs/screenshots/uninstall.png)

1. Open **Uninstall** and pick an app.
2. Check the packages and app data listed. Untick any data you want to keep.
3. Click **Uninstall…** and choose whether app data goes to Trash or is deleted.

Apps that Ubuntu itself depends on cannot be removed.

### Free memory

Open **Memory** and click **Close** next to an app. Save your work first.

A low "free" figure is normal: Ubuntu uses spare memory to keep recent files
ready. Look at "available" instead.

## Before you delete: sign-outs and lost data

On Windows, cleaning does not remove logins. Removing an app's data after
uninstalling it does: you are signed out of that app and lose its settings. The
rest of this section is about Ubuntu.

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
- Caches and system files are deleted permanently. App data goes to Trash unless
  you choose otherwise, so you can restore it until you empty the Trash.
- To protect a folder, add it under **Preferences → Folders never to touch**.

## Command line (Ubuntu)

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
| `sudo cocleaner --user NAME scan` | Scan another user's home |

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

**Windows:** delete the `.exe` and the folder `%LOCALAPPDATA%\CoCleaner`.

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
sudo apt install ./dist/cocleaner_1.0.0_all.deb
```

On Windows, with Python 3.12:

```powershell
pip install pyinstaller
packaging\windows\build.ps1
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
| `cocleaner/gui`, `cli` | Ubuntu window and command line |
| `cocleaner/windows` | The Windows version |

On Ubuntu, the window runs as you, never as root. System changes go through a small helper
started with `pkexec`. It scans again by itself and refuses anything it did not
find. Design notes: [PLAN.md](PLAN.md) and [UI.md](UI.md).

## License

[GNU General Public License v3.0](LICENSE). It comes with no warranty.

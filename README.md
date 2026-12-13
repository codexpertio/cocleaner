# Ubuntu Cleaner

A desktop app that frees disk space on Ubuntu, uninstalls apps together with
their data, and shows what is using your memory.

Nothing is removed until you have seen it and approved it.

> Independent open source project. Not affiliated with or endorsed by Canonical.

![Overview page showing how much space can be freed and the largest items](docs/screenshots/overview.png)

## Features

- **Clean:** browser and app caches, developer caches (pip, npm, Playwright and
  more), thumbnails, Trash, APT cache, old logs, temp files, old snap revisions
- **Leftovers:** settings of removed packages, old kernel folders, broken
  launchers, data of apps you no longer have, downloaded installers
- **Uninstall:** APT, Snap, Flatpak and AppImage apps, with the data they leave behind
- **Memory:** see which apps use RAM and close them
- **History:** a log of everything that was removed

## Requirements

Ubuntu 24.04 or later. The installer adds anything else it needs.

## Install

1. Download `ubuntu-cleaner_1.0.1_all.deb` from the
   [Releases page](https://github.com/mukto90/ubuntu-cleaner/releases).
2. Open a terminal in the download folder and run:

   ```bash
   sudo apt install ./ubuntu-cleaner_1.0.1_all.deb
   ```

3. Open **Ubuntu Cleaner** from the app menu.

To update, install the newer file the same way. No release there yet? See
[Build it yourself](#build-it-yourself).

## Use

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

## Command line

Commands that remove things only show what they would do until you add `--apply`.

| Command | What it does |
|---|---|
| `ubuntu-cleaner scan --details` | List everything that can be cleaned |
| `sudo ubuntu-cleaner clean --apply` | Remove everything marked Safe |
| `ubuntu-cleaner clean dev-caches --item pip --apply` | Remove one item |
| `ubuntu-cleaner apps` | List installed apps |
| `ubuntu-cleaner uninstall NAME --apply` | Remove an app and its data |
| `ubuntu-cleaner uninstall NAME --keep-data --apply` | Remove an app, keep its data |
| `ubuntu-cleaner memory` | Show what uses memory |
| `ubuntu-cleaner history` | Show what was removed |
| `sudo ubuntu-cleaner --user NAME scan` | Scan another user's home |

See `ubuntu-cleaner --help` for the rest.

## Problems

- **"Software update is running":** wait for the update to finish, then try again.
- **A browser cache cannot be ticked:** close the browser, then click the scan button.
- **An app "runs as another user":** it was started with `sudo`. Close it yourself.
- **Disk space did not change:** empty the Trash.

Found a bug? [Open an issue](https://github.com/mukto90/ubuntu-cleaner/issues)
with your Ubuntu version, what you did, and the message you saw. Check the text
for private folder names before posting.

## Remove Ubuntu Cleaner

```bash
sudo apt purge ubuntu-cleaner
rm -rf ~/.config/ubuntu-cleaner ~/.local/state/ubuntu-cleaner
rm -f ~/.config/autostart/ubuntu-cleaner-monitor.desktop
```

The last two lines remove your preferences, history and memory alert.

## Build it yourself

```bash
git clone https://github.com/mukto90/ubuntu-cleaner.git
cd ubuntu-cleaner
packaging/build-deb.sh
sudo apt install ./dist/ubuntu-cleaner_1.0.1_all.deb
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
| `ubuntu_cleaner/core` | Scanning, sizes, safety checks, removal |
| `ubuntu_cleaner/rules`, `leftovers` | What can be cleaned |
| `ubuntu_cleaner/apps` | Finding and uninstalling apps |
| `ubuntu_cleaner/memory` | Memory use, closing apps |
| `ubuntu_cleaner/helper` | The only part that runs as root |
| `ubuntu_cleaner/gui`, `cli` | Window and command line |

The window runs as you, never as root. System changes go through a small helper
started with `pkexec`. It scans again by itself and refuses anything it did not
find. Design notes: [PLAN.md](PLAN.md) and [UI.md](UI.md).

## License

[GNU General Public License v3.0](LICENSE). It comes with no warranty.

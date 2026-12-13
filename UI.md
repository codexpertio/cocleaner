# CoCleaner: UI Plan

Companion to [PLAN.md](PLAN.md). Sizes in the wireframes are samples.

## 1. Principles

1. **Show before doing.** Every delete or removal has a review step.
2. **Plain sizes.** Each item shows what it frees. Totals update as boxes are ticked.
3. **Safe is the default.** Only Safe items start ticked.
4. **Native.** Standard libadwaita widgets, following the system light or dark style.
5. **Never freeze.** Scans and removals run in the background and can be cancelled. A step that cannot be stopped safely (a package removal) says so.

## 2. Window

- Default 1000 × 700, minimum 360 wide.
- Sidebar on the left, page on the right. Below about 700 px the sidebar folds away (`AdwBreakpoint`).
- Header bar: page title, rescan button, menu (Preferences, Keyboard Shortcuts, About).

| Sidebar page | Job |
|---|---|
| Overview | What can be freed, at a glance |
| Clean | Review and delete junk |
| Uninstall | Remove apps with their data |
| Memory | See and free RAM |
| History | What was done, and when |

## 3. Screens

### 3.1 Overview

```
┌──────────────┬──────────────────────────────────────────────────┐
│ Ubuntu       │  Overview                               ⟳    ☰   │
│ Cleaner      ├──────────────────────────────────────────────────┤
│              │                                                  │
│ ● Overview   │   680 MB safe to clean            [ Review ]     │
│   Clean      │   13 GB more needs your review                   │
│   Uninstall  │                                                  │
│   Memory     │   Disk    ███████████████░░░░░░░   used / total  │
│   History    │   Memory  ███████████░░░░░░░░░░░   8.1 / 15 GB   │
│              │                                                  │
│              │   Largest items                                  │
│              │   ┌──────────────────────────────────────────┐   │
│              │   │ pip cache                      6.3 GB  › │   │
│              │   │ Sublime Text cache             4.9 GB  › │   │
│              │   │ Playwright browsers            1.5 GB  › │   │
│              │   └──────────────────────────────────────────┘   │
└──────────────┴──────────────────────────────────────────────────┘
```

- Scanning starts when the app opens. Nothing is deleted from this page.
- **Review** opens Clean. A row opens Clean scrolled to that item.

### 3.2 Clean

```
│  Clean                                                  ⟳    ☰   │
├──────────────────────────────────────────────────────────────────┤
│  System                                                          │
│  [✓] APT package cache            Safe       119 MB         ⌄    │
│  [✓] Journal logs                 Safe      ~550 MB         ⌄    │
│  [ ] Package leftovers (55)       Review         —          ⌄    │
│                                                                  │
│  Leftovers                                                       │
│  [ ] Old kernel modules (12)      Review      33 MB         ⌄    │
│  [ ] Broken service links         Expert       —            ⌄    │
│                                                                  │
│  Your files                                                      │
│  [✓] Thumbnails                   Safe        11 MB         ⌄    │
│  [ ] Trash                        Review     106 MB         ⌄    │
│                                                                  │
│  Developer caches                                                │
│  [ ] pip                          Review     6.3 GB         ⌄    │
│  [ ] Playwright                   Review     1.5 GB         ⌄    │
├──────────────────────────────────────────────────────────────────┤
│  3 selected · 680 MB          Needs password        [ Clean… ]   │
└──────────────────────────────────────────────────────────────────┘
```

- Each row is an `AdwExpanderRow`. Expanding it lists paths, sizes, a per-item tick and "Open folder".
- Subtitle under each title says what happens if it is deleted, for example "pip will download packages again".
- Risk is a text label plus colour, never colour alone.
- Anything that can end logins carries a "Sign-out" label, and the confirm dialog repeats it.
- Expert items appear only after enabling them in Preferences.
- The Leftovers group lists every residual file type in PLAN.md. Each entry says what it came from, for example "left by removed package cups".
- A running browser shows "Close Firefox to clean this" with the box disabled.
- The bottom bar stays visible. **Clean…** is disabled when nothing is ticked.

**Confirm**

```
        ┌──────────────────────────────────────────┐
        │  Clean 3 items?                          │
        │  680 MB will be deleted permanently.     │
        │                                          │
        │            [ Cancel ]  [ Delete 680 MB ] │
        └──────────────────────────────────────────┘
```

Then the password prompt (only if a ticked item needs root), a progress view naming the current item, and a result view: freed space, skipped items with the reason, link to History.

### 3.3 Uninstall

```
│  Uninstall                                              ⟳    ☰   │
├───────────────────────────┬──────────────────────────────────────┤
│ [ 🔍 Search apps        ] │  Sublime Text                        │
│ All  APT  Snap  Flatpak   │  4215 · APT                          │
│ Sort: Size ▾              │                                      │
│                           │  Will be removed                     │
│ ▸ Google Chrome    APT    │  [✓] Package sublime-text    68 MB   │
│ ▸ Sublime Text     APT ◀  │                                      │
│ ▸ Firefox          Snap   │  App data                            │
│ ▸ Postman          Snap   │  [✓] ~/.cache/sublime-text  4.9 GB   │
│                           │  [✓] ~/.config/sublime-text 204 KB   │
│                           │                                      │
│                           │  ⚠ Settings and licence are in       │
│                           │    ~/.config/sublime-text            │
│                           │                                      │
│                           │              [ Uninstall… ]          │
└───────────────────────────┴──────────────────────────────────────┘
```

- `AdwNavigationSplitView`: on a narrow window the list and detail become two pages.
- Exact matches are ticked. Partial matches sit under "Might belong to this app", unticked. Shared folders are locked with a reason.
- The warning line appears whenever a config folder is selected.
- **Leftovers** is a filter in the same list: data from apps already removed. It shows the same items as the Leftovers group in Clean.
- After removal, the result view lists anything of that app still on disk, with a tick box per item.

**Confirm**

```
   ┌────────────────────────────────────────────────┐
   │  Uninstall Sublime Text?                       │
   │  1 package and 2 folders.                      │
   │                                                │
   │  (•) Move app data to Trash                    │
   │  ( ) Delete app data permanently               │
   │                                                │
   │  Sublime Text is running. Save your work,      │
   │  it will be closed.                            │
   │                  [ Cancel ]  [ Uninstall ]     │
   └────────────────────────────────────────────────┘
```

- If other packages would be removed too, they are listed here by name.
- If a protected package is affected, the dialog only explains why and offers Close.
- With "Move to Trash", the result screen says space is freed after Trash is emptied.

### 3.4 Memory

```
│  Memory                                                      ☰   │
├──────────────────────────────────────────────────────────────────┤
│  RAM   ███████████░░░░░░░░░   8.1 GB used · 7.3 GB available     │
│  Swap  ░░░░░░░░░░░░░░░░░░░░   under 1 MB of 4 GB                 │
│                                                                  │
│  Apps                                                            │
│  Chrome                                      4.2 GB   [ Close ]  │
│  Sublime Text                                2.2 GB   [ Close ]  │
│  MySQL                        System         0.4 GB        🔒    │
│  GNOME Shell                  System         0.2 GB        🔒    │
│                                                                  │
│  ▸ Advanced                                                      │
│      Clear swap                                    [ Run… ]      │
│      Drop file cache                               [ Run… ]      │
│      Frees cached files from RAM. Does not speed up the system.   │
└──────────────────────────────────────────────────────────────────┘
```

- Updates every 2 seconds. The list does not reorder while the pointer is over it, so **Close** cannot jump under a click.
- **Close** asks first. **Force quit** is offered only if the app has not exited after a few seconds.
- **Advanced** shows only when Expert items are enabled.

### 3.5 History

A list grouped by day: action, items, space freed, result. A row expands to the full log. "Export log" saves it as text. Items moved to Trash have "Open Trash".

### 3.6 Preferences

| Setting | Default |
|---|---|
| Show Expert items | Off |
| Temp files older than | 7 days |
| Keep journal logs up to | 200 MB |
| Low memory alert | Off |
| Folders never to touch | Empty list, user adds |

## 4. States

| State | What shows |
|---|---|
| Scanning | Spinner per row, sizes fill in as they arrive |
| Nothing to clean | `AdwStatusPage`: "Nothing to clean" |
| Scan failed for one item | That row shows the reason, the others still work |
| Password cancelled | Toast: "Cancelled. Nothing was changed." |
| APT busy (another update running) | Banner: "Software update is running. Try again when it finishes." |
| Partly failed | Result view lists what was done and what was not |

## 5. Look

- libadwaita 1.5.0, as installed on 24.04. It covers every widget named here.
  On 22.04 (libadwaita 1.1), `gui/compat.py` stands in for the missing ones.
- Accent: libadwaita 1.5 has no system accent API, so check on a real build whether Ubuntu's orange is applied and set it in CSS if not.
- Symbolic icons from the system theme.
- Destructive buttons use the `destructive-action` style and name the action ("Delete 680 MB", not "OK").

## 6. Keyboard and accessibility

| Key | Action |
|---|---|
| `F5`, `Ctrl+R` | Rescan |
| `Ctrl+F` | Search apps |
| `Alt+1` to `Alt+5` | Switch page |
| `Esc` | Close dialog |
| `Ctrl+Q` | Quit |

- Everything works without a mouse.
- Every icon button has a label for screen readers.
- The default button in a destructive dialog is **Cancel**.

## 7. Build order (inside milestone M6)

1. Window, sidebar and empty pages.
2. Clean page with the confirm, progress and result views.
3. Uninstall page.
4. Memory page.
5. Overview, History, Preferences.
6. Narrow layout, keyboard and screen reader pass.

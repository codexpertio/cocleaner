# PyInstaller recipe. Run from the project folder through build.sh.
import os

root = os.getcwd()
a = Analysis(
    [f"{root}/packaging/windows/run.py"],
    pathex=[root],
    datas=[(f"{root}/packaging/cocleaner.svg", "icons")],
    hiddenimports=["cocleaner.gui.app", "gi.repository.Adw"],
    excludes=["tkinter", "pytest", "setuptools"],
    hooksconfig={
        "gi": {
            "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "GdkPixbuf": "2.0"},
            "icons": ["Adwaita"], "themes": [], "languages": ["en"],
        }
    },
)
a.datas = [d for d in a.datas if "/cursors/" not in d[0].replace("\\", "/")]
pyz = PYZ(a.pure)
icon = f"{root}/packaging/windows/cocleaner.ico"
window = EXE(pyz, a.scripts, exclude_binaries=True, name="CoCleaner", console=False, icon=icon)
terminal = EXE(pyz, a.scripts, exclude_binaries=True, name="cocleaner-cli", console=True, icon=icon)
COLLECT(window, terminal, a.binaries, a.datas, name="CoCleaner")

import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk
def go(app):
    b = Adw.StatusPage(title="CoCleaner trial", icon_name="edit-clear-all-symbolic", description=f"GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()} Adw {Adw.VERSION_S}")
    v = Adw.ToolbarView(content=b); v.add_top_bar(Adw.HeaderBar())
    w = Adw.ApplicationWindow(application=app, default_width=900, default_height=600, content=v); w.present()
a = Adw.Application(application_id="io.github.mukto90.trial"); a.connect("activate", go); a.run([])

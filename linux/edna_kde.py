"""Edna's window for KDE Plasma, drawn with Kirigami. The layout is edna_kde.qml; edna.py does all the work and opens this."""
import os
import queue
import signal
import sys

from gi.repository import Gio, GLib
from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

APP_ID = 'com.retrovoxelgames.edna'
HERE = os.path.dirname(os.path.realpath(__file__))


class Backend(QObject):
    """What the QML can see and press. Qt and GLib share one main loop here, so edna.py's callbacks arrive safely."""
    changed = Signal()
    codeWanted = Signal(str, bool)
    presented = Signal()

    def __init__(self, edna):
        super().__init__()
        self.edna = edna
        s = edna.load_settings()
        self._host = s.get('host', '')
        self._quality = s.get('quality') if s.get('quality') in edna.QUALITIES else next(iter(edna.QUALITIES))
        self._sound, self._tv_only = s.get('sound', True), s.get('tv_only', True)
        self.share = self.answer = None
        self.state, self.text = 'idle', ''
        self.tvs = {}
        self.finder = edna.Finder(self.found, self.gone)
        GLib.timeout_add_seconds(1, self.tick)

    def _set(self, name, value):
        if getattr(self, name) != value:
            setattr(self, name, value)
            self.changed.emit()

    host = Property(str, lambda self: self._host, lambda self, v: self._set('_host', v), notify=changed)
    quality = Property(str, lambda self: self._quality, lambda self, v: self._set('_quality', v), notify=changed)
    sound = Property(bool, lambda self: self._sound, lambda self, v: self._set('_sound', v), notify=changed)
    tvOnly = Property(bool, lambda self: self._tv_only, lambda self, v: self._set('_tv_only', v), notify=changed)
    idle = Property(bool, lambda self: self.state == 'idle', notify=changed)
    qualities = Property('QStringList', lambda self: list(self.edna.QUALITIES), constant=True)

    @Property(str, notify=changed)
    def status(self):
        if self.state == 'live' and self.share and self.share.link:
            late = self.share.link.shown or self.share.link.decoded
            return self.text + (f', {late:.0f} ms behind' if late else '')
        if self.state != 'idle' or self.text:
            return self.text
        name = next((n for n, a in self.tvs.items() if a == self._host.strip()), None)
        return f'{name} is ready.' if name else 'Open Edna on the TV.'

    @Property(QUrl, notify=changed)
    def folder(self):
        """Where the last video came from."""
        folder = self.edna.load_settings().get('folder')
        return QUrl.fromLocalFile(folder) if folder and os.path.isdir(folder) else QUrl()

    def found(self, name, address):
        self.tvs[name] = address
        if self.state == 'idle' and self._host not in self.tvs.values():
            self._host = address
        self.changed.emit()

    def gone(self, name):
        self.tvs.pop(name, None)
        self.changed.emit()

    def tick(self):
        if self.state == 'live':
            self.changed.emit()
        return True

    def share_changed(self, state, text):
        self.state, self.text = state, text
        if state == 'idle':
            self.share = None
        self.changed.emit()

    @Slot()
    def start(self, file=None):
        if self.share or not self._host.strip():
            return
        self.edna.save_settings(quality=self._quality, sound=self._sound, tv_only=self._tv_only)
        self.share = self.edna.Share(self._host.strip(), self._quality, self._sound, self._tv_only,
                                     changed=self.share_changed, file=file, ask_code=self.ask_code)

    @Slot(QUrl)
    def play(self, url):
        path = url.toLocalFile()
        if not path:
            self.share_changed('idle', 'That file is not on this computer.')
            return
        self.edna.save_settings(folder=os.path.dirname(path))
        self.start(path)

    @Slot()
    def stop(self):
        if self.share:
            self.share.stop()

    def ask_code(self, tv, wrong):
        """Called from the connecting thread, which waits here for the answer."""
        self.answer = queue.Queue()
        self.codeWanted.emit(tv, wrong)
        return self.answer.get()

    @Slot(str)
    def giveCode(self, code):
        """An empty code means the person cancelled."""
        if self.answer:
            self.answer.put(code or None)
            self.answer = None


class Words(QObject):
    """KDE's text box asks for its translator by name, which only C++ programs get. It has nothing to say in our window."""
    @Slot(str, str, str, int, int, result=str)
    def i18ndc(self, _domain, _context, _text, now, most):
        return f'{now}/{most}'


def run(edna):
    # Opening Edna again brings the open window forward, as it does on GNOME.
    single = Gio.Application(application_id=APP_ID)
    single.register(None)
    if single.get_is_remote():
        single.activate()
        return 0

    if 'QT_QUICK_CONTROLS_STYLE' not in os.environ:
        QQuickStyle.setStyle('org.kde.desktop')
    app = QApplication(sys.argv[:1])
    app.setApplicationName('edna-cast')
    app.setApplicationDisplayName('Edna')
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(QIcon.fromTheme(APP_ID, QIcon(os.path.join(HERE, 'edna.png'))))

    backend = Backend(edna)
    words = Words()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextObject(words)
    engine.setInitialProperties({'edna': backend})
    engine.load(QUrl.fromLocalFile(os.path.join(HERE, 'edna_kde.qml')))
    if not engine.rootObjects():
        raise ImportError("Kirigami or one of its parts isn't installed")
    single.connect('activate', lambda _: backend.presented.emit())
    app.aboutToQuit.connect(backend.stop)

    def leave():
        app.quit()
        return False
    for s in (signal.SIGINT, signal.SIGTERM):
        edna.on_signal(GLib.PRIORITY_HIGH, s, leave)
    code = app.exec()
    del engine  # before the backend its bindings look at
    return code

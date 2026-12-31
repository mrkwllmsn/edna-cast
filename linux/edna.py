#!/usr/bin/python3
"""Edna for Linux: puts a window or a screen on the TV that has the Edna app open.

The desktop's own share dialog picks the window or screen, PipeWire delivers it, NVENC (or x264) compresses it, and one TCP
connection carries picture and sound to the TV. The computer calls the TV, so no firewall port has to be opened here.
Packets are described in tv/app/src/main/java/com/retrovoxelgames/edna/Wire.java: change both ends together.
"""
import argparse
import base64
import collections
import hashlib
import hmac
import json
import os
import queue
import secrets
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

import gi
gi.require_version('Gst', '1.0')
gi.require_version('GstVideo', '1.0')
from cryptography.exceptions import InvalidKey, UnsupportedAlgorithm  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from gi.repository import Gio, GLib, Gst, GstVideo  # noqa: E402
try:
    gi.require_version('GLibUnix', '2.0')
    from gi.repository import GLibUnix
    on_signal = GLibUnix.signal_add
except (ValueError, ImportError, AttributeError):  # Ubuntu 24.04
    on_signal = GLib.unix_signal_add

PORT = 7979
VERSION = 2
HEADER = struct.Struct('>BqI')
CONFIG, VIDEO, AUDIO, BYE, PING, DECODED, SHOWN, KEYFRAME, PAIR = b'CVABPRDKU'
RATE = 48000
SETTINGS = os.path.join(GLib.get_user_config_dir(), 'edna.json')

QUALITIES = {  # name: width, height, frames a second, kilobits a second
    'Best picture': (1920, 1080, 60, 20000),
    'Weak Wi-Fi': (1280, 720, 60, 6000),
}


def now_us():
    return time.monotonic_ns() // 1000


def log(*words):
    print(time.strftime('%H:%M:%S'), *words, file=sys.stderr, flush=True)


def load_settings():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    s = {**load_settings(), **changes}
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    # Only for this user's eyes: it holds the keys to paired TVs.
    part = SETTINGS + '.part'
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
        json.dump(s, f, indent=1)
    os.replace(part, SETTINGS)


class Problem(Exception):
    """Something to tell the person in plain words."""


# ---------------------------------------------------------------- link to the TV

class Link:
    """The connection. Sound and control go ahead of pictures; pictures that pile up are dropped, not queued."""

    def __init__(self, host, port=PORT, ask_code=lambda tv, wrong: None):
        try:
            self.sock = socket.create_connection((host, port), timeout=4)
        except OSError as e:
            raise Problem(f"No answer from {host}. Is Edna open on the TV?") from e
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Little unsent data in the kernel, so a slow network shows up in our own queue where we can act on it.
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NOTSENT_LOWAT, 32 * 1024)
        self.reader = self.sock.makefile('rb')
        try:
            hello = json.loads(self.reader.readline(4096))
            if hello.get('app') != 'edna':
                raise ValueError
        except (OSError, ValueError, AttributeError) as e:
            self.sock.close()
            raise Problem(f"{host} answered, but it isn't Edna.") from e
        if hello.get('busy'):
            self.sock.close()
            raise Problem(f"{hello['name']} is already showing another computer.")
        if hello.get('v') != VERSION:
            self.sock.close()
            raise Problem("The TV has a different version of Edna. Install the matching one with scripts/tv.sh install.")
        self.name = hello['name']
        try:
            self._pair(hello, ask_code)
        except (OSError, EOFError, ValueError, KeyError, TypeError, InvalidKey, UnsupportedAlgorithm) as e:
            self.sock.close()
            raise Problem(f'{self.name} hung up before letting this computer in. Try again.') from e
        except Problem:
            self.sock.close()
            raise
        self.sock.settimeout(6)
        self.urgent, self.pictures = collections.deque(), collections.deque()
        self.wake = threading.Condition()
        self.open = True
        self.on_keyframe = self.on_lost = lambda: None
        self.rtt = self.decoded = self.shown = None  # milliseconds
        self.sent_bytes = 0
        for work in (self._write, self._read, self._ping):
            threading.Thread(target=work, daemon=True).start()

    def _swap(self, **say):
        """One JSON packet each way, before the TV has let us in."""
        data = json.dumps(say).encode()
        self.sock.sendall(HEADER.pack(PAIR, 0, len(data)) + data)
        head = self.reader.read(HEADER.size)
        if len(head) < HEADER.size:
            raise EOFError
        kind, _, length = HEADER.unpack(head)
        if kind != PAIR or length > 4096:
            raise ValueError('not a pairing packet')
        reply = json.loads(self.reader.read(length))
        if 'locked' in reply:
            raise Problem(f"Too many wrong codes. Try again in {reply['locked']} seconds.")
        return reply

    def _pair(self, hello, ask_code):
        """Shows the TV we have been here before, or pairs with the code on its screen. See Pairing.java."""
        def mac(key, *parts):
            return hmac.new(key, '|'.join(parts).encode(), hashlib.sha256).hexdigest()

        def check(reply, expected):
            # An impostor posing as the TV must not be sent this computer's screen.
            if not hmac.compare_digest(str(reply.get('mac')), expected):
                raise Problem(f"This doesn't seem to be the real {self.name}, so nothing was sent to it.")

        settings = load_settings()
        me = settings.get('id')
        if not me:
            me = secrets.token_hex(16)
            save_settings(id=me)
        tv, tv_nonce, nonce = hello['id'], hello['nonce'], secrets.token_hex(16)
        intro = {'id': me, 'nonce': nonce, 'computer': socket.gethostname()}
        key = settings.get('tvs', {}).get(tv)
        if key:
            key = bytes.fromhex(key)
            intro['mac'] = mac(key, 'pc', tv, tv_nonce, me, nonce)
        reply = self._swap(**intro)
        if reply.get('ok'):
            check(reply, mac(key or secrets.token_bytes(32), 'tv', tv, tv_nonce, me, nonce))
            return

        mine = ec.generate_private_key(ec.SECP256R1())
        my_public = base64.b64encode(mine.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
        shared = mine.exchange(ec.ECDH(), serialization.load_der_public_key(base64.b64decode(reply['pub'])))
        talk = '|'.join((tv, tv_nonce, me, nonce, reply['pub'], my_public))
        shared = hashlib.sha256(shared + talk.encode()).digest()
        data = json.dumps({'pub': my_public}).encode()
        self.sock.sendall(HEADER.pack(PAIR, 0, len(data)) + data)
        wrong = False
        while True:
            code = ask_code(self.name, wrong)
            if code is None:
                raise Problem('')
            code = ''.join(c for c in code if c.isdigit())
            reply = self._swap(proof=mac(shared, 'pc', code, talk))
            if reply.get('ok'):
                check(reply, mac(shared, 'tv', code, talk))
                save_settings(tvs={**load_settings().get('tvs', {}), tv: mac(shared, 'remember', talk)})
                return
            wrong = True

    def send(self, kind, payload=b'', pts=0):
        with self.wake:
            (self.pictures if kind == VIDEO else self.urgent).append((kind, pts, payload))
            self.wake.notify()

    def waiting(self):
        with self.wake:
            return sum(len(p[2]) for p in self.pictures)

    def drop_pictures(self):
        with self.wake:
            self.pictures.clear()

    def _write(self):
        try:
            while True:
                with self.wake:
                    while not (self.urgent or self.pictures):
                        if not self.open:
                            return
                        self.wake.wait()
                    kind, pts, payload = (self.urgent or self.pictures).popleft()
                self.sock.sendall(HEADER.pack(kind, pts, len(payload)) + payload)
                self.sent_bytes += len(payload)
        except OSError:
            self._lost()

    def _read(self):
        try:
            while True:
                head = self.reader.read(HEADER.size)
                if len(head) < HEADER.size:
                    break
                kind, pts, length = HEADER.unpack(head)
                if length:
                    self.reader.read(length)
                age = (now_us() - pts) / 1000
                if kind == PING:
                    self.rtt = age
                elif kind == DECODED:
                    self.decoded = age
                elif kind == SHOWN:
                    self.shown = age
                elif kind == KEYFRAME:
                    self.on_keyframe()
        except (OSError, ValueError):
            pass
        self._lost()

    def _ping(self):
        while self.open:
            self.send(PING, pts=now_us())
            time.sleep(1)

    def _lost(self):
        if self.open:
            self.open = False
            with self.wake:
                self.wake.notify_all()
            self.on_lost()

    def close(self):
        if self.open:
            self.drop_pictures()
            self.send(BYE)
            self.open = False
            deadline = time.monotonic() + 0.5
            while self.urgent and time.monotonic() < deadline:
                time.sleep(0.01)
        try:
            self.sock.shutdown(socket.SHUT_WR)
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- picking what to share

class Picker:
    """The desktop's share dialog (the ScreenCast portal). Calls done(fd, node, is_window) or failed(message or None if cancelled)."""
    NAME, PATH = 'org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop'
    SCREEN, WINDOW = 1, 2
    CURSOR_IN_PICTURE = 2

    def __init__(self, done, failed, closed):
        self.done, self.failed, self.closed = done, failed, closed
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.session = None
        self.count = 0
        self._call('CreateSession', '(a{sv})', [], {'session_handle_token': GLib.Variant('s', self._token())},
                   self._created)

    def _token(self):
        self.count += 1
        return f'edna_{os.getpid()}_{id(self)}_{self.count}'

    def _call(self, method, signature, args, options, then):
        token = self._token()
        me = self.bus.get_unique_name()[1:].replace('.', '_')
        path = f'{self.PATH}/request/{me}/{token}'
        sub = None

        def answered(_bus, _sender, _path, _iface, _signal, params):
            self.bus.signal_unsubscribe(sub)
            code, results = params.unpack()
            if code == 0:
                then(results)
            else:
                self.failed(None if code == 1 else "The desktop couldn't share that.")

        sub = self.bus.signal_subscribe(self.NAME, 'org.freedesktop.portal.Request', 'Response', path, None,
                                        Gio.DBusSignalFlags.NONE, answered)
        options['handle_token'] = GLib.Variant('s', token)
        try:
            self.bus.call_sync(self.NAME, self.PATH, 'org.freedesktop.portal.ScreenCast', method,
                               GLib.Variant(signature, (*args, options)), None, Gio.DBusCallFlags.NONE, -1, None)
        except GLib.Error as e:
            self.bus.signal_unsubscribe(sub)
            self.failed(f'The share dialog would not open: {e.message}')

    def _created(self, results):
        self.session = results['session_handle']
        self.closed_sub = self.bus.signal_subscribe(
            self.NAME, 'org.freedesktop.portal.Session', 'Closed', self.session, None, Gio.DBusSignalFlags.NONE,
            lambda *_: self.closed())
        self._call('SelectSources', '(oa{sv})', [self.session], {
            'types': GLib.Variant('u', self.SCREEN | self.WINDOW),
            'multiple': GLib.Variant('b', False),
            'cursor_mode': GLib.Variant('u', self.CURSOR_IN_PICTURE),
        }, lambda _: self._call('Start', '(osa{sv})', [self.session, ''], {}, self._started))

    def _started(self, results):
        node, about = results['streams'][0]
        reply, fds = self.bus.call_with_unix_fd_list_sync(
            self.NAME, self.PATH, 'org.freedesktop.portal.ScreenCast', 'OpenPipeWireRemote',
            GLib.Variant('(oa{sv})', (self.session, {})), GLib.VariantType('(h)'), Gio.DBusCallFlags.NONE, -1, None, None)
        self.done(fds.get(reply.unpack()[0]), node, about.get('source_type') == self.WINDOW)

    def close(self):
        if self.session:
            self.bus.signal_unsubscribe(self.closed_sub)
            self.bus.call(self.NAME, self.session, 'org.freedesktop.portal.Session', 'Close', None, None,
                          Gio.DBusCallFlags.NONE, -1, None, None)
            self.session = None


# ---------------------------------------------------------------- capture and compression

def pactl(*args):
    return subprocess.run(['pactl', *args], capture_output=True, text=True).stdout.strip()


class Hush:
    """Mutes the computer's own output while its sound plays on the TV. What the TV gets is taken before the mute."""

    def __init__(self, sink):
        self.sink = None
        if pactl('get-sink-mute', sink).endswith('no'):
            self.sink = sink
            save_settings(muted=sink)  # so the next start can undo it if we are killed
            pactl('set-sink-mute', sink, '1')

    def undo(self):
        if self.sink:
            pactl('set-sink-mute', self.sink, '0')
            save_settings(muted=None)
            self.sink = None

    @staticmethod
    def clean_up():
        sink = load_settings().get('muted')
        if sink:
            pactl('set-sink-mute', sink, '0')
            save_settings(muted=None)


class Cast:
    """Turns a source into packets on a Link. source is a GStreamer description of where raw video comes from.
    With a file, source is its video and FILE_SOUND its sound; otherwise the sound is what this computer is playing."""

    def __init__(self, link, source, quality, sound=True, tv_only=False, ended=lambda why: None, file=None):
        self.link, self.ended = link, ended
        self.w, self.h, self.fps, self.top_kbps = QUALITIES[quality]
        self.kbps = self.top_kbps
        self.hush = None
        self.need_key = False
        self.captured = self.frames = self.skips = 0
        self.due = 0
        self.last_trouble = time.monotonic()

        raw = f'video/x-raw,format=NV12,width={self.w},height={self.h},pixel-aspect-ratio=1/1,colorimetry=bt709'
        if Gst.ElementFactory.find('nvh264enc'):
            encoder = (f'nvh264enc name=enc preset=p3 tune=ultra-low-latency zerolatency=true rc-mode=cbr bframes=0 '
                       f'gop-size=-1 bitrate={self.kbps} vbv-buffer-size={self.kbps * 3 // self.fps}')
        else:
            encoder = (f'x264enc name=enc tune=zerolatency speed-preset=veryfast bframes=0 key-int-max=600 '
                       f'bitrate={self.kbps} vbv-buf-capacity=60')
        text = (f'{source} ! queue max-size-buffers=2 max-size-bytes=0 max-size-time=0 leaky=downstream '
                f'! videoconvertscale add-borders=true n-threads=4 ! {raw} '
                f'! {encoder} ! video/x-h264,profile=high ! h264parse config-interval=-1 '
                f'! video/x-h264,stream-format=byte-stream,alignment=au '
                f'! appsink name=video sync=false emit-signals=true max-buffers=8')
        if sound:
            sink = pactl('get-default-sink')
            heard = FILE_SOUND if file else (f'pulsesrc device="{sink}.monitor" client-name=Edna '
                                             f'buffer-time=60000 latency-time=10000')
            text += (f' {heard} ! audioconvert ! audioresample ! audio/x-raw,format=S16LE,rate={RATE},channels=2,layout=interleaved '
                     f'! appsink name=audio sync=false emit-signals=true max-buffers=50 drop=true')
            if tv_only and not file:
                self.hush = Hush(sink)

        self.pipe = Gst.parse_launch(text)
        if file:
            self.pipe.get_by_name('file').set_property('location', file)
        self.enc = self.pipe.get_by_name('enc')
        src = self.pipe.get_by_name('src')
        if src:
            src.get_static_pad('src').add_probe(Gst.PadProbeType.BUFFER, self._capture)
        self.pipe.get_by_name('video').connect('new-sample', self._video)
        if sound:
            self.pipe.get_by_name('audio').connect('new-sample', self._audio)
        bus = self.pipe.get_bus()
        bus.add_signal_watch()
        bus.connect('message', self._message)

        link.on_keyframe = self.keyframe
        link.send(CONFIG, json.dumps({
            'codec': 'video/avc', 'w': self.w, 'h': self.h, 'fps': self.fps,
            'rate': RATE if sound else 0}).encode())
        self.pipe.set_state(Gst.State.PLAYING)

    def _capture(self, _pad, _info):
        self.captured += 1
        # GNOME sends every refresh of a 144 Hz monitor, stamped without a frame rate, which videorate lets through.
        now = time.monotonic()
        if now < self.due - 0.002:
            return Gst.PadProbeReturn.DROP
        self.due = max(self.due + 1 / self.fps, now - 1 / self.fps)
        return Gst.PadProbeReturn.OK

    def _stamp(self, sample):
        """When this sample was captured, on now_us()'s clock."""
        clock = self.pipe.get_clock()
        # Through the segment, because encoders shift their timestamps by a constant.
        ran = sample.get_segment().to_running_time(Gst.Format.TIME, sample.get_buffer().pts)
        if clock is None or ran == Gst.CLOCK_TIME_NONE:
            return now_us()
        age = clock.get_time() - self.pipe.get_base_time() - ran
        return now_us() - max(0, age) // 1000

    def _video(self, sink):
        sample = sink.emit('pull-sample')
        buf = sample.get_buffer()
        key = not buf.has_flags(Gst.BufferFlags.DELTA_UNIT)
        if self.need_key and not key:
            return Gst.FlowReturn.OK
        # Over a fifth of a second waiting: the network can't keep up. Skip to a fresh picture at a lower bitrate.
        if self.link.waiting() > self.kbps * 1000 / 8 / 5 and not key:
            self.link.drop_pictures()
            self.skips += 1
            self._set_kbps(max(self.top_kbps // 6, self.kbps * 3 // 4))
            self.last_trouble = time.monotonic()
            self.keyframe()
            return Gst.FlowReturn.OK
        self.need_key = False
        self.frames += 1
        self.link.send(VIDEO, buf.extract_dup(0, buf.get_size()), self._stamp(sample))
        if self.kbps < self.top_kbps and time.monotonic() - self.last_trouble > 10:
            self._set_kbps(min(self.top_kbps, self.kbps * 5 // 4))
            self.last_trouble = time.monotonic()
        return Gst.FlowReturn.OK

    def _set_kbps(self, kbps):
        if kbps != self.kbps:
            log(f'bitrate {self.kbps} -> {kbps} kbit/s')
            self.kbps = kbps
            GLib.idle_add(lambda: self.enc.set_property('bitrate', kbps) and False)

    def _audio(self, sink):
        sample = sink.emit('pull-sample')
        buf = sample.get_buffer()
        self.link.send(AUDIO, buf.extract_dup(0, buf.get_size()), self._stamp(sample))
        return Gst.FlowReturn.OK

    def keyframe(self):
        self.need_key = True
        self.enc.get_static_pad('src').send_event(
            GstVideo.video_event_new_upstream_force_key_unit(Gst.CLOCK_TIME_NONE, True, 0))

    def _message(self, _bus, msg):
        if msg.type == Gst.MessageType.EOS:
            self.ended(None)
        elif msg.type == Gst.MessageType.ERROR:
            error, detail = msg.parse_error()
            log('pipeline:', error.message, detail)
            self.ended(f'Sharing stopped: {error.message}')

    def stop(self):
        self.link.on_keyframe = lambda: None
        self.pipe.get_bus().remove_signal_watch()
        self.pipe.set_state(Gst.State.NULL)
        if self.hush:
            self.hush.undo()


# The capture is unpacked by OpenGL without needing a window of its own.
os.environ.setdefault('GST_GL_PLATFORM', 'egl')
os.environ.setdefault('GST_GL_WINDOW', 'surfaceless')


def portal_source(fd, node, on_gpu):
    """The desktop's picture of the window or screen. Taken as graphics memory, as OBS does. Asked for ordinary memory instead,
    GNOME stops sending pictures of a fullscreen game while the pointer is hidden; that is only for when the first fails."""
    # keepalive: a still window sends no frames, so repeat the last one to let the picture sharpen up.
    source = f'pipewiresrc name=src fd={fd} path={node} do-timestamp=true keepalive-time=100 '
    # GNOME says "any rate up to the monitor's"; the encoder needs the real one to share out its bits.
    rate = ' ! capssetter caps=video/x-raw,framerate=60/1'
    if on_gpu:
        return source + ('! video/x-raw(memory:DMABuf) ! glupload ! glcolorconvert ! gldownload '
                         # Pinned, or it passes graphics memory on and the picture comes out blank.
                         '! video/x-raw,format=BGRA' + rate)
    return source + '! video/x-raw,max-framerate=60/1' + rate


# Played at its own speed: without the sync the decoder would race ahead.
FILE_SOURCE = 'filesrc name=file ! decodebin name=d d. ! queue ! identity sync=true ! videorate drop-only=true max-rate=60'
FILE_SOUND = 'd. ! queue max-size-time=3000000000 ! identity sync=true'

# Small enough to be drawn at a full 60 frames a second; a source that can't keep up looks like growing delay.
TEST_SOURCE = ('videotestsrc is-live=true pattern=ball motion=sweep background-color=0xff203050 '
               '! video/x-raw,format=BGRx,width=1280,height=720,framerate=60/1 '
               '! timeoverlay font-desc="Sans 48"')


# ---------------------------------------------------------------- finding the TV

class Finder:
    """Watches for TVs through avahi. found(name, address) and gone(name) are called on the main loop."""
    AVAHI, SERVICE = 'org.freedesktop.Avahi', '_edna-cast._tcp'

    def __init__(self, found, gone):
        self.found, self.gone = found, gone
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
            # Subscribed before the browser exists, because avahi starts announcing at once.
            self.bus.signal_subscribe(self.AVAHI, f'{self.AVAHI}.ServiceBrowser', None, None, None,
                                      Gio.DBusSignalFlags.NONE, self._signal)
            self._ask('ServiceBrowserNew', '(iissu)', (-1, 0, self.SERVICE, 'local', 0), lambda _: None)
        except GLib.Error as e:
            log('avahi:', e.message)

    def _ask(self, method, signature, args, then):
        def answered(bus, result):
            try:
                then(bus.call_finish(result).unpack())
            except GLib.Error as e:
                log(f'avahi {method}:', e.message)
        self.bus.call(self.AVAHI, '/', f'{self.AVAHI}.Server', method, GLib.Variant(signature, args), None,
                      Gio.DBusCallFlags.NONE, 8000, None, answered)

    def _signal(self, _bus, _sender, _path, _iface, name, params):
        if name == 'ItemNew':
            iface, proto, service, kind, domain, _flags = params.unpack()
            if kind == self.SERVICE:
                self._ask('ResolveService', '(iisssiu)', (iface, proto, service, kind, domain, 0, 0),
                          lambda r: self.found(service, r[7]))
        elif name == 'ItemRemove':
            _iface, _proto, service, kind, *_ = params.unpack()
            if kind == self.SERVICE:
                self.gone(service)


# ---------------------------------------------------------------- one share, start to finish

class Share:
    """Connects, asks what to share, casts. Everything here runs on the main loop except the connecting."""

    def __init__(self, host, quality, sound, tv_only, test=False, port=PORT, changed=lambda state, text: None,
                 file=None, ask_code=lambda tv, wrong: None):
        self.args = quality, sound, tv_only
        self.host, self.port, self.test, self.changed, self.file = host, port, test, changed, file
        self.ask_code = ask_code
        self.link = self.picker = self.cast = None
        self.over = False
        self.noted = 0, 0
        self.plan_b = None
        changed('busy', 'Calling the TV…')
        threading.Thread(target=self._connect, daemon=True).start()

    def _connect(self):
        try:
            link = Link(self.host, self.port, self.ask_code)
        except Problem as e:
            GLib.idle_add(self.stop, str(e))
            return
        GLib.idle_add(self._connected, link)

    def _connected(self, link):
        if self.over:
            link.close()
            return
        self.link = link
        link.on_lost = lambda: GLib.idle_add(self.stop, 'The TV hung up.')
        if self.test:
            self._cast(TEST_SOURCE)
        elif self.file:
            self._cast(FILE_SOURCE, os.path.basename(self.file))
        else:
            save_settings(host=self.host)
            self.changed('busy', 'Pick a window or a screen.')
            self.picker = Picker(self._picked, self.stop,
                                 lambda: self.stop('That window or screen has gone.'))

    def _picked(self, fd, node, is_window):
        log('sharing', 'one window' if is_window else 'a whole screen')
        # A covered window stops redrawing, so a game opened over it looks like a frozen picture on the TV.
        what = 'one window. Share the screen to show anything else' if is_window else 'whole screen'
        self.plan_b = portal_source(fd, node, False), what
        self._cast(portal_source(fd, node, True), what)
        GLib.timeout_add_seconds(5, self._note)

    def _ended(self, why):
        if self.plan_b and not (self.cast and self.cast.frames):
            log('capturing on the graphics card failed, using plain copies:', why)
            plan, self.plan_b = self.plan_b, None
            if self.cast:
                self.cast.stop()
                self.cast = None
            self._cast(*plan)
        else:
            self.stop(why)

    def _note(self):
        if self.over or not self.cast:
            return False
        c = self.cast
        log(f'{(c.captured - self.noted[0]) / 5:.0f} fps captured, {(c.frames - self.noted[1]) / 5:.0f} sent, '
            f'{c.skips} skips, shown {self.link.shown or 0:.0f} ms')
        self.noted = c.captured, c.frames
        return True

    def _cast(self, source, what=''):
        if self.over:
            return
        quality, sound, tv_only = self.args
        try:
            self.cast = Cast(self.link, source, quality, sound, tv_only, self._ended, self.file)
        except GLib.Error as e:
            self._ended(f"Couldn't start the picture: {e.message}")
            return
        self.changed('live', f'On {self.link.name}' + (f': {what}' if what else ''))

    def stop(self, why=None):
        if self.over:
            return
        self.over = True
        for part, end in ((self.cast, 'stop'), (self.picker, 'close'), (self.link, 'close')):
            if part:
                getattr(part, end)()
        self.changed('idle', why or '')


# ---------------------------------------------------------------- terminal

def run_cli(a):
    loop = GLib.MainLoop()
    result = {}

    def changed(state, text):
        if text:
            log(text)
        if state == 'idle':
            result['why'] = text
            loop.quit()

    def ask_code(tv, wrong):
        try:
            return input(('Wrong code. ' if wrong else '') + f'Code shown on {tv}: ')
        except EOFError:
            pass
        text = ('Wrong code. ' if wrong else '') + f'Type the code shown on {tv}.'
        ask = ['kdialog', '--title', 'Edna', '--inputbox', text] if on_kde() else ['zenity', '--entry', '--title=Edna', '--text=' + text]
        try:  # started by something other than a person at a terminal
            box = subprocess.run(ask, capture_output=True, text=True)
        except OSError:
            return None
        return box.stdout if box.returncode == 0 else None

    def start(host):
        share = Share(host, a.quality, not a.no_sound, a.tv_only, a.test, a.port, changed, a.play, ask_code)

        def stop():
            share.stop()
            return False
        for s in (signal.SIGINT, signal.SIGTERM):
            on_signal(GLib.PRIORITY_HIGH, s, stop)
        if a.seconds:
            GLib.timeout_add_seconds(a.seconds, stop)
        last = [0, 0]

        def stats():
            c, k = share.cast, share.link
            if c and not share.over:
                ms = ' '.join(f'{n} {v:.0f}ms' for n, v in (('network', k.rtt), ('decoded', k.decoded), ('shown', k.shown))
                              if v is not None)
                log(f'{(c.frames - last[0]) / 2:.0f} fps, {(k.sent_bytes - last[1]) * 8 / 2e6:.1f} Mbit/s, '
                    f'{c.skips} skips, {ms}')
                last[:] = c.frames, k.sent_bytes
            return not share.over
        GLib.timeout_add_seconds(2, stats)

    if a.tv:
        start(a.tv)
    else:
        log('Looking for a TV with Edna open…')
        seen = []

        def found(name, address):
            if not seen:
                seen.append(name)
                log(f'Found {name} at {address}')
                start(address)
        finder = Finder(found, lambda name: None)  # noqa: F841 keep it alive

        def give_up():
            if not seen:
                log('No TV found. Open Edna on it, or give its address with --tv.')
                result['why'] = 'no tv'
                loop.quit()
        GLib.timeout_add_seconds(15, give_up)
    loop.run()
    return 1 if result.get('why') else 0


# ---------------------------------------------------------------- window

def on_kde():
    return 'KDE' in os.environ.get('XDG_CURRENT_DESKTOP', '').split(':')


def run_window():
    """The window that suits the desktop, or the other one if that is all that's installed."""
    for window in (run_kde, run_gnome) if on_kde() else (run_gnome, run_kde):
        try:
            return window()
        except ImportError as e:
            log(f'{window.__name__}:', e)
    log("Neither GNOME's libadwaita nor KDE's Kirigami could be loaded. The README lists what to install.")
    return 1


def run_kde():
    import edna_kde
    return edna_kde.run(sys.modules[__name__])


def run_gnome():
    try:
        gi.require_version('Gtk', '4.0')
        gi.require_version('Adw', '1')
    except ValueError as e:
        raise ImportError(e) from e
    from gi.repository import Adw, Gtk

    class Window(Adw.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title='Edna', default_width=420, resizable=False)
            s = load_settings()
            self.share = None
            self.tvs = {}

            page = Adw.PreferencesGroup()
            self.tv = Adw.EntryRow(title='TV address', text=s.get('host', ''))
            self.tv.connect('changed', lambda *_: self.refresh())
            page.add(self.tv)
            self.quality = Adw.ComboRow(title='Quality', model=Gtk.StringList.new(list(QUALITIES)))
            if s.get('quality') in QUALITIES:
                self.quality.set_selected(list(QUALITIES).index(s['quality']))
            page.add(self.quality)
            self.sound = Adw.SwitchRow(title='Send sound', active=s.get('sound', True))
            page.add(self.sound)
            self.tv_only = Adw.SwitchRow(title='Mute this computer while sharing', active=s.get('tv_only', True))
            self.sound.bind_property('active', self.tv_only, 'sensitive', 2)
            page.add(self.tv_only)

            self.status = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
            self.button = Gtk.Button(halign=Gtk.Align.CENTER)
            self.button.add_css_class('pill')
            self.button.connect('clicked', self.pressed)
            self.play = Gtk.Button(label='Play a video file', halign=Gtk.Align.CENTER)
            self.play.add_css_class('pill')
            self.play.connect('clicked', self.choose_file)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                          margin_top=12, margin_bottom=24, margin_start=18, margin_end=18)
            for w in (page, self.status, self.button, self.play):
                box.append(w)
            view = Adw.ToolbarView(content=box)
            view.add_top_bar(Adw.HeaderBar())
            self.set_content(view)

            self.state, self.text = 'idle', ''
            self.finder = Finder(self.found, self.gone)
            self.refresh()
            self.connect('close-request', self.closing)
            GLib.timeout_add_seconds(1, self.tick)

        def found(self, name, address):
            self.tvs[name] = address
            if self.state == 'idle' and self.tv.get_text() not in self.tvs.values():
                self.tv.set_text(address)
            self.refresh()

        def gone(self, name):
            self.tvs.pop(name, None)
            self.refresh()

        def refresh(self):
            idle = self.state == 'idle'
            for row in (self.tv, self.quality, self.sound):
                row.set_sensitive(idle)
            self.tv_only.set_sensitive(idle and self.sound.get_active())
            host = self.tv.get_text().strip()
            name = next((n for n, a in self.tvs.items() if a == host), None)
            text = self.text
            if idle and not text:
                text = f'{name} is ready.' if name else 'Open Edna on the TV.'
            self.status.set_text(text)
            self.button.set_label('Share a window or screen' if idle else 'Stop')
            self.button.set_sensitive(bool(host) or not idle)
            self.play.set_visible(idle)
            self.play.set_sensitive(bool(host))
            for css, on in (('suggested-action', idle), ('destructive-action', not idle)):
                (self.button.add_css_class if on else self.button.remove_css_class)(css)

        def changed(self, state, text):
            self.state, self.text = state, text
            if state == 'idle':
                self.share = None
            self.refresh()

        def pressed(self, _button):
            if self.share:
                self.share.stop()
            else:
                self.start()

        def choose_file(self, _button):
            videos = Gtk.FileFilter(name='Videos')
            videos.add_mime_type('video/*')
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(videos)
            dialog = Gtk.FileDialog(title='Play on the TV', filters=filters)
            folder = load_settings().get('folder')
            if folder and os.path.isdir(folder):
                dialog.set_initial_folder(Gio.File.new_for_path(folder))
            dialog.open(self, None, self.file_chosen)

        def file_chosen(self, dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return  # closed without choosing
            if not path:
                self.changed('idle', 'That file is not on this computer.')
            elif not self.share:
                save_settings(folder=os.path.dirname(path))
                self.start(path)

        def start(self, file=None):
            quality = list(QUALITIES)[self.quality.get_selected()]
            sound, tv_only = self.sound.get_active(), self.tv_only.get_active()
            save_settings(quality=quality, sound=sound, tv_only=tv_only)
            self.share = Share(self.tv.get_text().strip(), quality, sound, tv_only, changed=self.changed,
                               file=file, ask_code=self.ask_code)

        def ask_code(self, tv, wrong):
            """Called from the connecting thread, which waits here for the answer."""
            answer = queue.Queue()
            GLib.idle_add(self.show_code_dialog, tv, wrong, answer)
            return answer.get()

        def show_code_dialog(self, tv, wrong, answer):
            entry = Gtk.Entry(input_purpose=Gtk.InputPurpose.DIGITS, max_length=7, activates_default=True,
                              halign=Gtk.Align.CENTER, width_chars=9, xalign=0.5)
            entry.add_css_class('title-1')
            dialog = Adw.AlertDialog(
                heading="That code wasn't right" if wrong else f'Type the code on {tv}',
                body='Check the TV and try again.' if wrong else 'You only do this once. The TV will remember this computer.',
                extra_child=entry, default_response='pair', close_response='cancel')
            dialog.add_response('cancel', 'Cancel')
            dialog.add_response('pair', 'Pair')
            dialog.set_response_appearance('pair', Adw.ResponseAppearance.SUGGESTED)

            def digits():
                return sum(c.isdigit() for c in entry.get_text())
            entry.connect('changed', lambda _: dialog.set_response_enabled('pair', digits() == 6))
            dialog.set_response_enabled('pair', False)
            dialog.connect('response', lambda _, r: answer.put(entry.get_text() if r == 'pair' else None))
            dialog.present(self)
            entry.grab_focus()
            return False

        def tick(self):
            if self.state == 'live' and self.share:
                late = self.share.link.shown or self.share.link.decoded
                self.status.set_text(self.text + (f', {late:.0f} ms behind' if late else ''))
            return True

        def closing(self, *_):
            if self.share:
                self.share.stop()
            return False

    app = Adw.Application(application_id='com.retrovoxelgames.edna')
    app.connect('activate', lambda a: (a.get_active_window() or Window(a)).present())

    def leave():
        w = app.get_active_window()
        if w:
            w.close()
        app.quit()
        return False
    for s in (signal.SIGINT, signal.SIGTERM):
        on_signal(GLib.PRIORITY_HIGH, s, leave)
    return app.run(None)


def main():
    p = argparse.ArgumentParser(description='Put a window or a screen on the TV. With no options, opens the Edna window.')
    p.add_argument('--cli', action='store_true', help='share from the terminal, printing speed and delay')
    p.add_argument('--tv', help='address of the TV (found by itself if left out)')
    p.add_argument('--port', type=int, default=PORT)
    p.add_argument('--quality', choices=QUALITIES, default='Best picture')
    p.add_argument('--no-sound', action='store_true')
    p.add_argument('--tv-only', action='store_true', help='mute this computer while sharing')
    p.add_argument('--test', action='store_true', help='send a moving test picture instead of asking what to share')
    p.add_argument('--play', metavar='FILE', help='play a video file on the TV')
    p.add_argument('--seconds', type=int, help='stop after this long')
    a = p.parse_args()
    if a.play:
        a.play = os.path.abspath(a.play)
        if not os.path.isfile(a.play):
            p.error(f'no such file: {a.play}')
    Gst.init(None)
    Hush.clean_up()
    return run_cli(a) if a.cli or a.test or a.play else run_window()


if __name__ == '__main__':
    sys.exit(main())

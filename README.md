# Edna

<img src="docs/robot.webp" align="right" width="300" alt="A smiling robot with a television for a head, on a purple and orange nebula">

**Cast your Linux desktop to a Fire TV.**

It's on your computer, and your sofa is in front of the TV. Edna, the robot with a telly for a head, carries it across:
films, photos, web pages, games, or your whole desktop, sound and all.

No account and no cloud. Open it on the TV, open it on the computer, pick what to show.

## Using it

1. Open Edna on the TV, where the robot waits for you.
2. Open Edna on the computer. It finds the TV by itself; if it can't, type the address shown on the TV.
3. Press **Share a window or screen** and choose one, or **Play a video file**.

The first time, the TV shows a six-digit code to type on the computer. After that they remember each other. To undo
that, press Menu on the remote while the TV is waiting: it forgets every computer.

**Stop** on the computer ends it, and so does Back on the remote.

- **Playing a game?** Share the whole screen. If you share one window and open a game over it, the TV keeps showing the
  window, which stops redrawing once it's covered.
- **Play a video file** sends the file itself, so the rest of your desktop stays private. There is play and stop, but no
  pause or skipping yet.
- **Mute this computer while sharing** stops you hearing everything twice.
- **Weak Wi-Fi** under Quality sends a smaller 720p picture.

## What you need

- **A Fire TV or Android TV** with Android 7.1 or later, on the same network as the computer.
- **Ubuntu 24.04 or later, with GNOME on Wayland.** Other distributions with GNOME, PipeWire and a recent GStreamer may work.
- **An Nvidia graphics card, ideally.** Without one the processor does the encoding, with x264, which
  works it a good deal harder.

## Installing

### On the computer

Download [edna-cast.deb](https://github.com/mrkwllmsn/edna-cast/releases/latest/download/edna-cast.deb), then in the folder it
went to:

```sh
sudo apt install ./edna-cast.deb
```

Edna is then in your app list. In a terminal it's `edna-cast`, and `sudo apt remove edna-cast` takes it off again.

<details>
<summary>Running it from the source instead</summary>

```sh
sudo apt install python3-gi python3-cryptography gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 \
  gstreamer1.0-pipewire gstreamer1.0-gl gstreamer1.0-x gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav pulseaudio-utils
git clone https://github.com/mrkwllmsn/edna-cast.git
cd edna-cast
linux/install.sh
```

That adds Edna to your app list too. It runs from the folder you cloned, so keep the folder.

</details>

### On the TV

Download [edna.apk](https://github.com/mrkwllmsn/edna-cast/releases/latest/download/edna.apk) on the computer, then send it
over with `adb` (`sudo apt install adb`):

1. Put the TV in developer mode. On a Fire TV, go to Settings, My Fire TV, About, and press the select button on the TV's
   name seven times. It tells you when you're a developer.
   Other Android TVs have their own way in, so if yours looks different, search for its model and "developer mode".
2. Go back one screen, open Developer options, which has now appeared, and turn on ADB debugging.
3. Install it, using your TV's own address, which is in its network settings. The TV asks you to allow the computer the
   first time.

   ```sh
   adb connect 192.168.1.50:5555
   adb install edna.apk
   ```
4. Turn ADB debugging off again if you don't use it for anything else.

Edna is then among the TV's apps.

### Building the TV app yourself

You need `adb`, a JDK (17 to 21) and the Android SDK with platform 36, and the TV in developer mode with ADB debugging on, as
above.

```sh
TV_IP=192.168.1.50 scripts/tv.sh install
```

The address is remembered, so next time `scripts/tv.sh install` is enough. A copy you build is signed with your own key, so
uninstall the downloaded one first.

## Is it private?

- The TV listens only while Edna is open on it, and only shows computers that have been paired.
- The computer checks it is talking to the TV it paired with before it sends anything.
- **The picture and sound are not encrypted.** Someone already on your Wi-Fi with the right tools could watch. Someone able
  to intercept and change traffic during the pairing itself could also get in. Use it on a home network you trust.
- Your TV's manufacturer is very likely sending screenshots back to home base and analysing everything you watch anyway,
  so no... but Edna isn't spying on you. You can check the source and see that.

## How it works

GNOME's share dialog → PipeWire → GStreamer (scaled to 1080p, up to 60 frames a second, H.264) → one TCP connection →
Android's MediaCodec, straight onto the screen. Sound is plain 48 kHz PCM.
Picture and sound play together, about a tenth of a second after they leave the computer.

- **The computer calls the TV** on port 7979, so the computer's firewall needs no opening. The TV announces itself over
  mDNS as `_edna-cast._tcp`.
- **The screen is taken as graphics memory, as OBS does.** When it was asked for as ordinary memory, the picture of a
  fullscreen game froze whenever the pointer was hidden, such as when playing with a gamepad. That way is kept only for
  when the first can't start.
- **When the network falls behind,** waiting pictures are thrown away, the bitrate drops and a fresh keyframe is sent.
  The bitrate climbs back after 10 quiet seconds.
- **Pairing** is an ECDH exchange that gives both ends a key, and the code proves it was made with this TV. After that
  each side proves it has the key at every connection. Three wrong codes lock new pairings for 30 seconds, doubling up
  to 10 minutes. The computer keeps its keys in `~/.config/edna.json`.
- **"Mute this computer"** mutes the output device; the TV's copy is taken before the mute. If Edna is killed, the
  next start unmutes.
- **Sound follows the output device** that was the default when sharing began. If you switch, stop and share again.

| Where | What |
|---|---|
| `linux/edna.py` | The whole computer side |
| `tv/` | The TV app, in plain Java with no libraries |
| `tv/…/Wire.java`, `Pairing.java` | What the two say to each other: change both ends together |
| `scripts/` | Building the TV app, making its pictures, and a stand-in TV for testing |

## Testing without the sofa

```sh
linux/edna.py --test --seconds 20     # a moving test picture, printing frames a second and delay
linux/edna.py --cli                   # the same figures for a real window or screen
linux/edna.py --play film.mp4         # a video file, from the terminal
```

`shown` is the time from capture to the TV's screen. To test the computer's side with no TV at all:

```sh
scripts/fake_tv.py /tmp/out --port 7990  # its pairing code is 123456
linux/edna.py --test --tv 127.0.0.1 --port 7990 --seconds 10
```

Add `--mbit 5` to the stand-in to act like bad Wi-Fi, or `--impostor` to make it fail its own proof.

## Credits

The code was written with Claude Opus 5.6, in [Claude Code](https://claude.com/claude-code).

Thanks to [OBS Studio](https://obsproject.com). Fullscreen games froze on the TV until Edna captured the screen the way OBS
does.

Edna's picture and video were made with Google Gemini.

Edna is not made or endorsed by Amazon. Fire TV is their trademark.

The code is under the [MIT licence](LICENSE).

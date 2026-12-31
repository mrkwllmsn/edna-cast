#!/usr/bin/env python3
"""Turns art/tv_man.mp4 (Gemini) into the TV's waiting screen: res/raw/waiting.mp4 and its still, drawable-nodpi/waiting.jpg.

The clip opens with a zoom-out and never returns to where it began, so it is played forwards and then backwards, turning
round at moments when he is almost still. He is moved to the right, and the left fades to the background colour for the
words. No sound."""
import os
import subprocess
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'art/tv_man.mp4')
RES = os.path.join(ROOT, 'tv/app/src/main/res')
W, H, FPS = 1280, 720, 24
NIGHT = np.array([0x1b, 0x14, 0x24], np.float32)
SHIFT = 270          # how far right he moves
FADE = 400, 640      # dark up to here for the words, full picture from here
START, END = (52, 90), (200, 238)  # after the zoom-out; near the end

raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', SRC, '-vf', f'scale={W}:{H}:flags=lanczos', '-f', 'rawvideo',
                      '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
film = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
small = film[:, ::4, ::4].astype(np.float32)
change = np.abs(small[1:] - small[:-1]).mean((1, 2, 3))
calm = np.convolve(change, np.ones(5) / 5, 'same')
first, last = (lo + int(np.argmin(calm[lo:hi])) for lo, hi in (START, END))
print(f'frames {first} to {last}; change there {calm[first]:.2f} and {calm[last]:.2f}, typical {np.median(calm):.2f}')
order = [*range(first, last + 1), *range(last - 1, first, -1)]

x = np.clip((np.arange(SHIFT, W) - FADE[0]) / (FADE[1] - FADE[0]), 0, 1)
alpha = (x * x * (3 - 2 * x))[None, :, None].astype(np.float32)


def screen(i):
    out = np.empty((H, W, 3), np.float32)
    out[:] = NIGHT
    out[:, SHIFT:] = NIGHT + (film[i][:, :W - SHIFT] - NIGHT) * alpha
    return np.clip(out + 0.5, 0, 255).astype(np.uint8).tobytes()


os.makedirs(f'{RES}/raw', exist_ok=True)
enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS),
                        '-i', '-', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p', '-c:v', 'libx264',
                        '-preset', 'slow', '-crf', '21', '-profile:v', 'high', '-colorspace', 'bt709', '-color_primaries', 'bt709',
                        '-color_trc', 'bt709', '-movflags', '+faststart', f'{RES}/raw/waiting.mp4'], stdin=subprocess.PIPE)
done = {}
for i in order:
    if i not in done:
        done[i] = screen(i)
    enc.stdin.write(done[i])
enc.stdin.close()
assert enc.wait() == 0
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', f'{RES}/raw/waiting.mp4', '-frames:v', '1', '-q:v', '3',
                f'{RES}/drawable-nodpi/waiting.jpg'], check=True)
print(f'{len(order) / FPS:.1f} seconds, {os.path.getsize(f"{RES}/raw/waiting.mp4") / 1e6:.1f} MB')

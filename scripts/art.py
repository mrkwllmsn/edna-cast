#!/usr/bin/env python3
"""Cuts art/robot.png (SpaceMadness portrait robots_a_09) into the TV app's icon and launcher banner,
and the Linux app's icon. The waiting screen is made by waiting_video.py."""
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, 'tv/app/src/main/res')
robot = Image.open(os.path.join(ROOT, 'art/robot.png')).convert('RGB')


def save(im, path):
    path = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    im.save(path, optimize=True)


for folder, px in {'mipmap-xhdpi': 96, 'mipmap-xxhdpi': 144}.items():
    save(robot.resize((px, px), Image.LANCZOS), f'{RES}/{folder}/ic_launcher.png')
save(robot.resize((256, 256), Image.LANCZOS), 'linux/edna.png')

# Banner: robot on the right, its own nebula stretched and softened behind the name on the left.
W, H = 1280, 720
right = robot.resize((H, H), Image.LANCZOS)
back = robot.crop((0, 0, 60, 490)).resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(70))
banner = Image.blend(back, Image.new('RGB', (W, H), '#1b1424'), 0.45)
edge = Image.new('L', (H, H), 255)
d = ImageDraw.Draw(edge)
for x in range(200):
    d.line([(x, 0), (x, H)], fill=round(255 * x / 200))
banner.paste(right, (W - H, 0), edge)
font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 168)
ImageDraw.Draw(banner).text((50, H // 2), 'Edna', font=font, fill='#f4eefa', anchor='lm')
for folder, size in {'drawable': (320, 180), 'drawable-xhdpi': (640, 360)}.items():
    save(banner.resize(size, Image.LANCZOS), f'{RES}/{folder}/banner.png')

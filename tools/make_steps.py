#!/usr/bin/env python3
"""工程の写真の縮小版を作る（写真の面のパラパラ漫画と、詳細の本で使う）

index.html の <script type="application/json" id="steps"> にある各工程の src（元の写真）から、
  assets/steps/640/<id>.jpg   … ホームの写真の面用（幅 640px まで）
  assets/steps/1280/<id>.jpg  … 詳細ページの本用（幅 1280px まで）
を作る。元の写真は変えない。透明な部分のある画像（PNG）は白地にする。写真に入っている撮影情報は持ち越さない。

使い方：python3 -I tools/make_steps.py          （元の写真より古い・まだない縮小版だけ作る）
        python3 -I tools/make_steps.py --all    （全部作り直す）
"""
import json
import os
import re
import sys

from PIL import Image, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZES = {640: 82, 1280: 84}   # 幅の上限 → JPEG の画質


def main():
    redo = '--all' in sys.argv
    html_path = next((a for a in sys.argv[1:] if not a.startswith('--')), os.path.join(ROOT, 'index.html'))
    html = open(html_path, encoding='utf-8').read()
    m = re.search(r'<script type="application/json" id="steps">(.*?)</script>', html, re.S)
    if not m:
        sys.exit('index.html に <script type="application/json" id="steps"> が見つからない')
    steps = json.loads(m.group(1))
    made = skipped = 0
    missing = []
    for slug, items in steps.items():
        for s in items:
            src = os.path.normpath(os.path.join(ROOT, s['src']))
            if not src.startswith(ROOT + os.sep) or not os.path.isfile(src):
                missing.append(f"{slug}/{s['id']}: {s['src']}")
                continue
            for width, quality in SIZES.items():
                out = os.path.join(ROOT, 'assets', 'steps', str(width), s['id'] + '.jpg')
                if not redo and os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(src):
                    skipped += 1
                    continue
                im = ImageOps.exif_transpose(Image.open(src))
                if im.mode in ('RGBA', 'LA', 'P'):
                    im = im.convert('RGBA')
                    bg = Image.new('RGB', im.size, (255, 255, 255))
                    bg.paste(im, mask=im.split()[-1])
                    im = bg
                im = im.convert('RGB')
                if im.width > width:
                    im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                im.save(out, quality=quality, optimize=True, progressive=True)
                made += 1
    print(f'作った：{made}　そのまま：{skipped}')
    if missing:
        print('元の写真が見つからない：\n  ' + '\n  '.join(missing))
        sys.exit(1)


if __name__ == '__main__':
    main()

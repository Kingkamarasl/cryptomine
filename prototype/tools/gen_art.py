#!/usr/bin/env python3
"""Generate SVG placeholder photography for CryptoMine assets.
Stands in for real facility/hardware photographs until actual images are
exported into public/assets under the same base filenames."""
import os, random

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'public', 'assets')
os.makedirs(OUT, exist_ok=True)

def facility_svg(name, seed, hue):
    rnd = random.Random(seed)
    rows = ''
    for r in range(6):
        y = 150 + r * 42
        x0, x1 = 40 + r * 8, 760 - r * 8
        led = ''
        n = int((x1 - x0) / 26)
        for i in range(n):
            lit = rnd.random() > 0.15
            col = '#2ecc8f' if lit else '#ff5d6c'
            blink = '<animate attributeName="opacity" values="1;0.2;1" dur="%.1fs" repeatCount="indefinite"/>' % rnd.uniform(0.8, 2.4) if (lit and rnd.random() > 0.7) else ''
            led += '<rect x="%d" y="%d" width="3" height="3" fill="%s">%s</rect>' % (x0 + i * 26, y + 14, col, blink)
        rows += ('<g><rect x="%d" y="%d" width="%d" height="30" rx="3" fill="#141b2b" stroke="#2a3a5c"/>'
                 '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#1d2942"/>'
                 '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#1d2942"/>%s</g>') % (
                 x0, y, x1 - x0, x0, y + 10, x1, y + 10, x0, y + 20, x1, y + 20, led)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450">
<defs>
 <linearGradient id="bg{hue}" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="hsl({hue},45%,16%)"/><stop offset="1" stop-color="hsl({hue},50%,7%)"/>
 </linearGradient>
 <radialGradient id="glow{hue}" cx="0.5" cy="0.2"><stop offset="0" stop-color="hsl({hue},70%,45%)" stop-opacity="0.5"/><stop offset="1" stop-opacity="0"/></radialGradient>
</defs>
<rect width="800" height="450" fill="url(#bg{hue})"/>
<rect width="800" height="450" fill="url(#glow{hue})"/>
<path d="M0 90 L400 20 L800 90 M60 90 L60 140 M200 74 L200 140 M400 20 L400 140 M600 74 L600 140 M740 90 L740 140" stroke="#22304e" stroke-width="5" fill="none"/>
{rows}
<rect x="0" y="404" width="800" height="46" fill="#0a0e17"/>
<ellipse cx="400" cy="415" rx="330" ry="10" fill="hsl({hue},60%,30%)" opacity="0.25"/>
<text x="24" y="432" font-family="monospace" font-size="14" fill="#7d8db0">{name} &#8212; site photograph placeholder (replace with on-site export)</text>
</svg>'''

def miner_svg(model, seed, hydro=False):
    rnd = random.Random(seed)
    fans = ''
    for fi in range(3):
        cx = 190 + fi * 210
        blades = ''
        for b in range(5):
            q1 = 28 * rnd.uniform(.7, 1.1)
            blades += '<path d="M%d 150 q %.1f -18 10 -46 q -20 12 -38 46 z" fill="#33415e" transform="rotate(%d %d 150)"/>' % (cx, q1, b * 72, cx)
        fans += ('<circle cx="%d" cy="150" r="62" fill="#0c1220" stroke="#31405f" stroke-width="4"/>'
                 '<g>%s<animateTransform attributeName="transform" type="rotate" from="0 %d 150" to="360 %d 150" dur="%ss" repeatCount="indefinite"/></g>'
                 '<circle cx="%d" cy="150" r="9" fill="#4a5b7d"/>') % (cx, blades, cx, cx, '0.7' if hydro else '1.1', cx)
    pipes = ''
    if hydro:
        pipes = ('<path d="M40 300 H760" stroke="#2e7dd7" stroke-width="10" fill="none" opacity=".8"/>'
                 '<path d="M40 320 H760" stroke="#1c5aa0" stroke-width="10" fill="none" opacity=".8"/>'
                 '<circle cx="120" cy="310" r="10" fill="#4f8cff"/><circle cx="680" cy="310" r="10" fill="#4f8cff"/>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450">
<defs><linearGradient id="m{seed.__hash__() % 997}" x1="0" y1="0" x2="0" y2="1">
 <stop offset="0" stop-color="#20293f"/><stop offset="1" stop-color="#121828"/></linearGradient></defs>
<rect width="800" height="450" fill="#0d1322"/>
<rect x="60" y="60" width="680" height="190" rx="14" fill="#1a2338" stroke="#38486b" stroke-width="3"/>
<rect x="60" y="60" width="680" height="26" rx="13" fill="#2a3a5c"/>
{fans}
<rect x="90" y="270" width="180" height="60" rx="8" fill="#182238" stroke="#38486b"/>
<text x="112" y="306" font-family="monospace" font-size="17" fill="#2ecc8f">HASH OK</text>
<polyline points="300,320 320,290 340,310 360,280 380,300 400,270 420,295 440,275 460,300" stroke="#f7931a" stroke-width="3" fill="none"/>
{pipes}
<rect x="0" y="380" width="800" height="70" fill="#0a0e17"/>
<text x="24" y="420" font-family="monospace" font-size="14" fill="#7d8db0">{model} &#8212; hardware photograph placeholder (replace with unit photo export)</text>
</svg>'''

facilities = [
    ('facility-yyb', 'Yingbao Hydro Park · Hall B rack rows', 210),
    ('facility-is', 'Reykjanes Geo Campus · immersion bays', 175),
    ('facility-ua', 'Odessa Steppe Yard · container block 3', 250),
]
for fn, label, hue in facilities:
    open(os.path.join(OUT, fn + '.svg'), 'w').write(facility_svg(label, fn, hue))

miners = [
    ('miner-s21pro', 'Bitmain Antminer S21 Pro', False),
    ('miner-s21hydro', 'Bitmain Antminer S21 Hydro', True),
    ('miner-m60s', 'MicroBT WhatsMiner M60S+', False),
    ('miner-ks3l', 'Gekkoscience IceRiver KS3L', False),
]
for fn, label, hydro in miners:
    open(os.path.join(OUT, fn + '.svg'), 'w').write(miner_svg(label, fn, hydro))

print('generated:', sorted(os.listdir(OUT)))

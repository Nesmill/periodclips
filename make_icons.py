"""Draw the ClipStudio app icons (PNG, with alpha) for the web app manifest.

The mark is a vertical 9:16 clip frame with a play triangle and a small
recording dot, in the app's lime/olive palette. Drawn at 4x and downsampled
for clean anti-aliased edges. Run: .venv/Scripts/python.exe make_icons.py
"""
import pathlib
import cv2
import numpy as np

OUT = pathlib.Path(__file__).resolve().parent / 'static' / 'icons'
BG = (15, 17, 16, 255)          # #10110f in BGRA
TILE = (23, 27, 25, 255)        # #191b17
LIME = (151, 241, 215, 255)     # #d7f197
WARM = (133, 209, 255, 255)     # #ffd185


def rounded(img, x0, y0, x1, y1, r, color, thickness=-1):
    if thickness < 0:
        cv2.rectangle(img, (x0 + r, y0), (x1 - r, y1), color, -1, cv2.LINE_AA)
        cv2.rectangle(img, (x0, y0 + r), (x1, y1 - r), color, -1, cv2.LINE_AA)
        for cx, cy in ((x0 + r, y0 + r), (x1 - r, y0 + r), (x0 + r, y1 - r), (x1 - r, y1 - r)):
            cv2.circle(img, (cx, cy), r, color, -1, cv2.LINE_AA)
        return
    t = thickness
    rounded(img, x0, y0, x1, y1, r, color)
    rounded(img, x0 + t, y0 + t, x1 - t, y1 - t, max(1, r - t), (0, 0, 0, 0))


def mark(size, scale, background, full_bleed, stroke=0.034):
    S = size * 4
    img = np.zeros((S, S, 4), np.uint8)
    if full_bleed:
        img[:] = background
    else:
        rounded(img, 0, 0, S - 1, S - 1, int(S * 0.22), background)
    # 9:16 clip frame, sized to the safe zone; nudged down-left so frame + dot read as centred
    h = S * 0.60 * scale
    w = h * 9 / 16
    cx, cy = S / 2 - w * 0.07, S / 2 + h * 0.035
    x0, y0, x1, y1 = int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)
    c = cx
    layer = np.zeros_like(img)
    rounded(layer, x0, y0, x1, y1, int(w * 0.16), LIME, thickness=int(S * stroke * scale))
    # play triangle
    tw = w * 0.46
    pts = np.array([[c - tw * 0.38, cy - tw * 0.55], [c - tw * 0.38, cy + tw * 0.55], [c + tw * 0.62, cy]], np.int32)
    cv2.fillPoly(layer, [pts], LIME, cv2.LINE_AA)
    # recording dot riding the frame's top-right corner
    cv2.circle(layer, (int(x1), int(y0)), int(S * 0.072 * scale), background, -1, cv2.LINE_AA)
    cv2.circle(layer, (int(x1), int(y0)), int(S * 0.048 * scale), WARM, -1, cv2.LINE_AA)
    alpha = layer[:, :, 3:4].astype(np.float32) / 255
    img = (layer.astype(np.float32) * alpha + img.astype(np.float32) * (1 - alpha))
    img[:, :, 3] = np.maximum(img[:, :, 3], layer[:, :, 3])
    return cv2.resize(img.astype(np.uint8), (size, size), interpolation=cv2.INTER_AREA)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        cv2.imwrite(str(OUT / f'icon-{size}.png'), mark(size, 1.0, TILE, False))
    # maskable: full-bleed background; the mark stays inside the 80% safe circle
    cv2.imwrite(str(OUT / 'maskable-512.png'), mark(512, 0.82, TILE, True))
    cv2.imwrite(str(OUT / 'favicon-32.png'), mark(32, 1.2, TILE, False, stroke=0.06))
    print('icons written to', OUT)


if __name__ == '__main__':
    main()

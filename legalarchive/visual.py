"""Local, geometry-only inspection. QR payloads are never decoded."""
from .matching import Region, VISUAL_RULES


def detect_shapes(page):
    import cv2
    import numpy as np
    import pymupdf as pdf
    cv2.setNumThreads(1)
    scale = min(3, 1600/max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False)
    image = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width, 3)
    results = []

    def add(points, name, margin):
        x, y, w, h = cv2.boundingRect(np.asarray(points, dtype=np.float32))
        pad = max(4, max(w, h)*margin)
        box = (pdf.Rect(x-pad, y-pad, x+w+pad, y+h+pad) / scale) & page.rect
        if not box.is_empty:
            results.append(Region(page.number, tuple(box), name))

    qr = cv2.QRCodeDetector()
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    ok, codes = qr.detectMulti(gray)
    if not ok:
        ok, codes = qr.detect(gray)
    if ok:
        for points in codes:
            add(points, VISUAL_RULES[0], .14)

    # Join broken red outlines and test for round, oval and rectangular stamp contours.
    hsv = cv2.cvtColor(image, cv2.COLOR_RGB2HSV)
    red = cv2.inRange(hsv, (0, 56, 70), (12, 255, 255)) | cv2.inRange(
        hsv, (166, 56, 70), (179, 255, 255))
    k = max(3, int(2*scale) | 1)
    mask = cv2.morphologyEx(red, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k,k)))
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (23*scale <= min(w,h) and max(w,h) <= 220*scale and .5 <= w/h <= 2):
            continue
        fill = cv2.countNonZero(red[y:y+h, x:x+w]) / (w*h)
        if .018 < fill < .82 and cv2.contourArea(contour)/(w*h) > .42:
            add(contour, VISUAL_RULES[1], .09)
    return results

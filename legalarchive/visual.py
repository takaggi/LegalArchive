"""Geometry-only image inspection. Neither QR payloads nor biometric templates are extracted."""
import pymupdf as pdf
from .matching import Region, VISUAL_RULES


def stamps(rgb, scale, add):
    import cv2
    import numpy as np
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    red = cv2.inRange(hsv, (0, 42, 55), (14, 255, 255)) | cv2.inRange(
        hsv, (164, 42, 55), (179, 255, 255))
    if not cv2.countNonZero(red):
        return
    # Bridge broken arcs at two scales. Dilate only for grouping; measure original ink.
    small = max(3, int(scale*2)|1)
    big = int(10*scale)|1
    mask = cv2.morphologyEx(red, cv2.MORPH_CLOSE,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (small, small)))
    linked = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (big,big)))
    H,W = mask.shape
    for c in cv2.findContours(linked, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(c)
        if max(w,h)<24*scale:
            continue
        u,v,w,h = cv2.boundingRect(red[y:y+h,x:x+w])
        x,y = x+u,y+v
        edge = min(x,y,W-x-w,H-y-h) <= 5*scale
        if max(w,h)<20*scale or min(w,h)<(3 if edge else 16)*scale:
            continue
        ink=red[y:y+h,x:x+w]
        fill=cv2.countNonZero(ink)/(w*h)
        if not edge and (min(w,h)/max(w,h)<.40 or fill<.012):
            continue
        if fill > .91:
            continue
        if not edge and max(w,h)<84*scale and fill>.19 and ridged(ink):
            add((x,y,w,h),"指纹",.13,"红色纹理")
        elif edge or cv2.contourArea(c)>.31*w*h:
            add((x,y,w,h),"印章",.14 if edge else .10,
                "页边红色轮廓" if edge else "红色轮廓", edge)


def ridged(crop):
    import numpy as np
    # Repeated transitions across the centre suggest an ink impression.
    def crossings(a):
        n=len(a)
        return np.median(np.count_nonzero(np.diff(a[n//3:2*n//3],axis=1),axis=1))
    return max(crossings(crop),crossings(crop.T))>=10


def signatures(gray, scale, add, obstacles):
    import cv2
    ink=cv2.threshold(gray,137,255,cv2.THRESH_BINARY_INV)[1]
    k=int(1.4*scale)|1
    ink=cv2.morphologyEx(ink,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(k,k)))
    for c in cv2.findContours(ink,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h=cv2.boundingRect(c)
        a,b=sorted((w/scale,h/scale))
        if a<14 or a>87 or b<30 or b>207:
            continue
        rect=pdf.Rect(x,y,x+w,y+h)
        if any((rect & ob).get_area() > .3*rect.get_area() for ob in obstacles):
            continue
        crop=ink[y:y+h,x:x+w]
        density=cv2.countNonZero(crop)/(w*h)
        if b<76 and b/a<1.7 and .24<density<.78 and ridged(crop):
            add((x,y,w,h),"指纹",.12,"灰度纹理")
        elif (1.45<b/a<6.5 and .025<density<.46 and
              cv2.contourArea(c)<.56*w*h and cv2.arcLength(c,True)>3*max(w,h)):
            add((x,y,w,h),"手写签名",.11,"连笔轮廓")


def qr_proposals(gray, add):
    """Check for nested finder squares without reading a QR payload."""
    import cv2
    import numpy as np
    qr = cv2.QRCodeDetector()
    ok, codes = qr.detectMulti(gray)
    if not ok:
        ok, codes = qr.detect(gray)
    if not ok:
        return
    for points in codes:
        x,y,w,h = cv2.boundingRect(np.asarray(points, dtype=np.float32))
        crop = gray[max(0,y-6):y+h+6,max(0,x-6):x+w+6]
        if not crop.size:
            continue
        mask = cv2.threshold(crop,0,255,cv2.THRESH_BINARY_INV|cv2.THRESH_OTSU)[1]
        contours, tree = cv2.findContours(mask,cv2.RETR_TREE,cv2.CHAIN_APPROX_SIMPLE)
        count = 0
        if tree is not None:
            for i,(_,_,child,_) in enumerate(tree[0]):
                if child < 0 or tree[0][child][2] < 0:
                    continue
                _,_,a,b = cv2.boundingRect(contours[i])
                if .55 < a/b < 1.8 and min(a,b)>min(w,h)*.035:
                    count += 1
        add((x,y,w,h), "二维码", .14, "QR 定位" if count >= 2 else "QR 定位图案不足")


def detect_shapes(page):
    import cv2
    import numpy as np
    cv2.setNumThreads(1)
    scale = min(3, 1600/max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False)
    image = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width, 3)
    results, obstacles = [], []

    def add(bounds, name, margin, method, edge=False):
        x,y,w,h = bounds
        pad = max(4, max(w, h)*margin)
        r = pdf.Rect(x-pad, y-pad, x+w+pad, y+h+pad)
        if edge:
            if x < 5*scale:
                r.x0=0
            if y < 5*scale:
                r.y0=0
            if pix.width-x-w < 5*scale:
                r.x1=pix.width
            if pix.height-y-h < 5*scale:
                r.y1=pix.height
        box = (r / scale) & page.rect
        if not box.is_empty:
            results.append(Region(page.number, tuple(box), name, method))
            obstacles.append(r)

    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    qr_proposals(gray,add)
    stamps(image,scale,add)
    signatures(gray,scale,add,obstacles)
    # A clipped ring can expose the inner emblem as another exterior contour.
    return [r for r in results if r.label!="印章" or not any(
        other.label=="印章" and other.box!=r.box and pdf.Rect(other.box).contains(pdf.Rect(r.box))
        and not other.large(page.rect) for other in results)]

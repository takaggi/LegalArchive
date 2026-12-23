"""Only creates/opens the synthetic fixture below. No text or image logs."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import time
import threading
import subprocess
import psutil
import pymupdf as pdf
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from legalarchive import worker
from legalarchive.matching import RULES, VISUAL_RULES
from legalarchive.localocr import offline

PATH = ROOT / ".cache" / "fixture71.pdf"
T = Counter()
C = Counter()


def sample(i):
    d = pdf.open()
    p = d.new_page(width=595,height=842)
    truth = []
    def line(pos, text, kind=None, offset=0, size=16):
        x,y = pos
        p.insert_text(pos, text, fontsize=size, fontname="china-s")
        if kind:
            truth.append((kind, pdf.Rect(x+offset*size,y-size*.85,x+len(text)*size-1,y+1)))
    line((48,65),"模拟材料第%02d页"%(i+1))
    line((48,112),"上海星河科技有限公司","公司全称")
    line((48,150),"经办人：林星河","人名",4)
    line((48,188),"联系电话：",None)
    phone = "1380000%04d"%i
    p.insert_text((145,188),phone,fontsize=16)
    truth.append(("手机号", pdf.Rect(145,175,241,189)))
    for j in range(4+i%4):
        line((48,240+j*31),"本页为虚构材料，仅用于本地程序性能测试。请核对页面排版。",size=14)
    if i%5==0:
        m=cv2.QRCodeEncoder_create().encode("SAMPLE")
        code=cv2.resize(m,(400,400),interpolation=cv2.INTER_NEAREST)
        p.insert_image((55,465,135,545),stream=cv2.imencode(".png",code)[1].tobytes())
        truth.append(("二维码",pdf.Rect(61,471,129,539)))
    if i%3!=1:
        x= (599 if i%2 else -4) if i%3==2 else 415
        y=569+i%5*4
        red=(.88,.1,.12)
        if i%4==0:
            for a in range(0,360,45):
                t=np.deg2rad(np.arange(a,a+37))
                p.draw_polyline(list(zip(x+51*np.cos(t), y+51*np.sin(t))),color=red,width=2)
        else:
            p.draw_circle((x,y),51,color=red,width=2)
        p.draw_circle((x,y),16,color=red,width=1.5)
        p.insert_text((x-22,y+6),"模拟章",fontsize=14,fontname="china-s",color=red)
        truth.append(("印章",pdf.Rect(x-52,y-52,x+52,y+52)&p.rect))
    if i%4==0:
        line((48,695),"签名：")
        p.draw_polyline([(105,690),(130,666),(114,705),(151,683),(143,670),(155,703),
                         (166,666),(144,691),(183,680),(160,699),(212,692)],width=1.6)
        truth.append(("手写签名",pdf.Rect(104,665,213,706)))
    if i%5==1:
        for r in range(3,21,2):
            p.draw_oval((250-r,691-r*1.3,250+r,691+r*1.3),color=(.86,.22,.2),width=.85)
        truth.append(("指纹",pdf.Rect(230,665,270,717)))
    return d,truth


def generate():
    refs=[]
    with pdf.open() as out:
        for i in range(71):
            d,labels=sample(i)
            if i%4 in (0,1):
                out.insert_pdf(d)
            else:
                p=out.new_page(width=595,height=842)
                pix=d[0].get_pixmap(matrix=pdf.Matrix(2,2))
                p.insert_image(p.rect,stream=pix.tobytes("png"))
                if i%4==3:
                    p.insert_text((60,800),"混排测试",fontname="china-s",fontsize=15)
            d.close()
            page=out[-1]
            page.set_rotation((i//4%4)*90)
            refs.append([(k,b*page.rotation_matrix) for k,b in labels])
        if not PATH.exists():
            out.save(PATH,deflate=True,no_new_id=True)
    return refs


def timed(key, fn):
    def call(*a,**kw):
        start=time.perf_counter()
        try:
            return fn(*a,**kw)
        finally:
            T[key]+=time.perf_counter()-start
            C[key]+=1
    return call


def instrument():
    old=worker.create
    def create(*a,**kw):
        obj=old(*a,**kw)
        from paddlex.inference.models.base.predictor.base_predictor import BasePredictor
        orig=BasePredictor.__call__
        def inner(self,*args,**kwargs):
            name="det" if "TextDet" in type(self).__name__ else "rec"
            result=timed(name,lambda:list(orig(self,*args,**kwargs)))()
            return iter(result)
        BasePredictor.__call__=inner
        return obj
    worker.create=timed("load",create)
    worker.native_rows=timed("extract",worker.native_rows)
    worker.detect_shapes=timed("visual",worker.detect_shapes)
    pdf.Page.get_pixmap=timed("render",pdf.Page.get_pixmap)
    qr=cv2.QRCodeDetector
    class QR:
        def __init__(self):
            self.q=qr()
            self.detect=timed("qr",self.q.detect)
            self.detectMulti=timed("qr",self.q.detectMulti)
    cv2.QRCodeDetector=QR
    from legalarchive import visual
    for key in ("stamps","signatures","qr_proposals"):
        if hasattr(visual,key):
            setattr(visual,key,timed(key,getattr(visual,key)))
    orig=worker.detect_shapes
    def visual_time(*a,**kw):
        before=T["render"]
        result=orig(*a,**kw)
        T["visual_render"]+=T["render"]-before
        return result
    worker.detect_shapes=visual_time


def gpu_usage():
    return int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.used",
            "--format=csv,noheader,nounits"],creationflags=0x08000000).splitlines()[0])


def main():
    offline()
    refs=generate() if not PATH.exists() else []
    with pdf.open(PATH) as doc:
        if not refs:
            for i,page in enumerate(doc):
                d,labels=sample(i)
                refs.append([(k,b*page.rotation_matrix) for k,b in labels])
                d.close()
        instrument()
        proc=psutil.Process()
        gpu0=gpu_usage()
        peak=[0,gpu0]
        stop=threading.Event()
        def monitor():
            while not stop.wait(.5):
                peak[0]=max(peak[0],proc.memory_info().rss//2**20)
                peak[1]=max(peak[1],gpu_usage())
        thread=threading.Thread(target=monitor,daemon=True)
        thread.start()
        session=worker.Session()
        total,matched,extra=Counter(),Counter(),Counter()
        warnings = 0
        start=time.perf_counter()
        for i,page in enumerate(doc):
            boxes,src=session.page(page,"auto",["未出现的关键词"],list(RULES)+list(VISUAL_RULES),lambda s:None)
            remaining=list(boxes)
            for name,b in refs[i]:
                total[name]+=1
                for r in remaining:
                    a=pdf.Rect(r.box)
                    if r.label==name and (a&b).get_area()>=.90*b.get_area() and a.get_area()<=3*b.get_area():
                        matched[name]+=1
                        remaining.remove(r)
                        break
            extra.update(r.label for r in remaining)
            warnings += sum(r.large(page.rect) for r in boxes)
            if i%8==7:
                pdf.TOOLS.store_shrink(75)
                print(i+1,round(time.perf_counter()-start,2),dict(C),flush=True)
        elapsed=time.perf_counter()-start
        stop.set()
        thread.join()
        if "stamps" not in T:
            T["stamps"]=T["visual"]-T["visual_render"]-T["qr"]
        counts=dict(C)
        t={k:round(v,3) for k,v in T.items()}
        repeat=time.perf_counter()
        for page in doc:
            session.page(page,"auto",["其他缺失词"],list(RULES)+list(VISUAL_RULES),lambda s:None)
        info=dict(wall=round(elapsed,3),times=t,calls=counts,ram=peak[0],vram=[gpu0,peak[1]],
                  pages=len(session.cache),expected=total,hit=matched,extra=extra,
                  repeat=round(time.perf_counter()-repeat,3),extra_calls=C["det"]-counts.get("det",0),
                  sha=hashlib.sha256(PATH.read_bytes()).hexdigest())
        info["backend"]=getattr(session.model,"legal_device","cpu")
        info["warnings"]=warnings
        if info["backend"].startswith("gpu"):
            import paddle
            info["gpu_allocated_mib"]=paddle.device.cuda.max_memory_allocated()//2**20
            info["gpu_reserved_mib"]=paddle.device.cuda.max_memory_reserved()//2**20
        print(json.dumps(info),flush=True)
        (ROOT/".cache"/("bench71-"+sys.argv[1]+".json")).write_text(json.dumps(info),encoding="utf8")

if __name__=="__main__":
    main()

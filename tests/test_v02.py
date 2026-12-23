from pathlib import Path
import subprocess
import json
import sys
import pymupdf as pdf
from legalarchive.matching import detect, normalize
from legalarchive.engine import export


def test_visual_order():
    with pdf.open() as doc:
        p = doc.new_page()
        for i in [2, 3, 0, 1]:
            p.insert_text((50+20*i, 100), "有限公司"[i], fontname="china-s", fontsize=20)
        assert "".join(p.get_text().split()) == "公司有限"
        hits = detect(p, ["有\u200b限\ufeff公 司"], [])
        assert len(hits) == 1 and hits[0].box[0] == 48 and hits[0].box[2] == 132
        p.insert_text((50, 160), "ＡＢＣ有　限\n公 司", fontname="china-s", fontsize=20)
        assert len(detect(p, ["abc有限公司"], [])) == 2
        assert normalize("Ａ\u2060Ｂ\xadＣ") == "abc"


def make_demo(path):
    with pdf.open() as doc:
        for i, angle in enumerate([0, 0, 90, 180, 270, 0]):
            page = doc.new_page(width=480, height=240)
            page.insert_text((40, 80), "原告：上海星河科技有限公司", fontname="china-s", fontsize=22)
            page.insert_text((40, 140), "（2025）京0101民初123号", fontname="china-s", fontsize=20)
            if i:
                pix = page.get_pixmap(matrix=pdf.Matrix(3,3))
                page.set_contents(page.get_contents()[0])
                doc.update_stream(page.get_contents()[0], b"")
                page.insert_image(page.rect, pixmap=pix)
                if i >= 2:
                    page.insert_text((32, 205), "文字层有误" if i == 5 else "可搜索文字",
                                     fontname="china-s", render_mode=3 if i == 5 else 0)
            page.set_rotation(angle)
        doc.save(path, deflate=True, garbage=4)


def test_offline_modes(tmp_path):
    from legalarchive.matching import Region
    sample = tmp_path / "中文混合测试.pdf"
    make_demo(sample)
    stat = sample.stat()
    req = dict(path=str(sample), stamp=[stat.st_size, stat.st_mtime_ns],
               keywords=["有限公司"], enabled=[], mode="text")
    jobs = [req, dict(req, mode="auto"), dict(req, mode="ocr", keywords=["上海星河科技有限公司"],
                                              enabled=["公司全称", "案号"])]
    out = subprocess.run([sys.executable, "-E", "-s", "-m", "legalarchive.worker"],
                         input=b"".join(json.dumps(job).encode()+b"\n" for job in jobs),
                         capture_output=True, check=True, timeout=180)
    events = [json.loads(l) for l in out.stdout.splitlines()]
    assert not [e for e in events if e[0] == "error"]
    pages = [e for e in events if e[0] == "page"]
    assert len(pages) == 18
    assert [len(e[3]) for e in pages[:6]] == [1,0,0,0,0,0]
    assert all("缓存" in e[2] for e in pages[13:])
    marks = []
    with pdf.open(sample) as doc:
        for _, i, source, boxes in pages[6:12]:
            assert len(boxes) == 1, (i, source, boxes)
            b = pdf.Rect(boxes[0][0]) * doc[i].derotation_matrix
            assert 215 < b.x0 < 244 and b.x1 >= 325 and b.y0 < 64 and b.y1 > 80, (i, b)
            marks.append(Region(i, tuple(boxes[0][0])))
        for _, i, source, boxes in pages[12:]:
            assert set(b[1] for b in boxes) >= {"案号", "关键词"}, (i, boxes)
        dest = tmp_path / "out.pdf"
        export(doc, dest, marks)
        with pdf.open(dest) as result:
            for i, page in enumerate(result):
                raw = pdf.Pixmap(result, page.get_images()[0][0])
                sensitive = pdf.Rect(238,60,326,83)*doc[i].rotation_matrix*pdf.Matrix(3,3)
                assert raw.color_count(clip=sensitive.irect) == 1, i
                assert not page.get_text()


def test_legal_patterns():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 70), "被告：北京虚构科技有限公司", fontname="china-s", fontsize=16)
        page.insert_text((45, 130), "（２０２４）沪０１民终１２３号", fontname="china-s", fontsize=16)
        hits = detect(page, [], ["公司全称", "案号"])
        assert {r.label for r in hits} == {"公司全称", "案号"}
        assert hits[0].box[0] == 45+16*3-2


def test_duplicate_paint_and_crop():
    with pdf.open() as doc:
        p = doc.new_page()
        for i, ch in enumerate("有限公司"):
            for shift in (0, .3):
                p.insert_text((100 + 20*i + shift, 170), ch, fontname="china-s", fontsize=20)
        p.set_cropbox(pdf.Rect(50, 50, 440, 700))
        for angle in (0, 90, 180, 270):
            p.set_rotation(angle)
            hits = detect(p, ["有限公司"], [])
            assert len(hits) == 1
            b = pdf.Rect(hits[0].box)*p.derotation_matrix
            assert b.contains(pdf.Rect(50, 100, 130, 120))

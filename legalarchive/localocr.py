"""Offline-only PaddleOCR adapter. Import and initialize only in a dedicated process."""
from pathlib import Path
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / ".cache" / "models"
GPU_ROOT = ROOT / ".cache" / "gpu"
DLL_HANDLES = []


def setup_device():
    if os.environ.get("LEGALARCHIVE_DEVICE") == "cpu" or not (GPU_ROOT / "paddle").is_dir():
        return "cpu"
    if sys.platform != "win32":
        return "cpu"
    bins = list((GPU_ROOT/"nvidia").glob("*/bin")) + [GPU_ROOT/"paddle"/"libs"]
    if not any((b/"cudnn64_9.dll").exists() for b in bins):
        return "cpu"
    for path in bins:
        if path.is_dir():
            DLL_HANDLES.append(os.add_dll_directory(str(path)))
    os.environ["PATH"] = os.pathsep.join(map(str,bins)) + os.pathsep + os.environ["PATH"]
    os.environ["FLAGS_allocator_strategy"] = "auto_growth"
    sys.path.insert(0, str(GPU_ROOT))
    import paddle
    if paddle.is_compiled_with_cuda() and paddle.device.cuda.device_count():
        return "gpu:0"
    return "cpu"


def offline():
    home = ROOT / ".cache" / "runtime"
    home.mkdir(parents=True, exist_ok=True)
    os.environ.update(PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
                      PADDLE_PDX_CACHE_HOME=str(home / "pdx"), PADDLE_HOME=str(home / "paddle"),
                      USERPROFILE=str(home), HOME=str(home), HF_HOME=str(home / "hf"),
                      HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      MODELSCOPE_CACHE=str(home / "modelscope"), OMP_NUM_THREADS="1",
                      GLOG_minloglevel="3", TEMP=str(home), TMP=str(home))

    def deny_network(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise PermissionError("Offline OCR")
    sys.addaudithook(deny_network)


def create(device=None):
    device = device or setup_device()
    params = {}
    for suffix, kind in (("det", "detection"), ("rec", "recognition")):
        name = "PP-OCRv5_mobile_" + suffix
        model = MODELS / (name + "_infer")
        for ext in ("json", "pdiparams", "yml"):
            if not (model / ("inference." + ext)).is_file():
                raise FileNotFoundError("Missing local OCR model")
        params["text_" + kind + "_model_dir"] = str(model)
        params["text_" + kind + "_model_name"] = name
    from paddleocr import PaddleOCR
    model = PaddleOCR(**params, device=device, cpu_threads=4, enable_mkldnn=False,
                     text_recognition_batch_size=12 if device.startswith("gpu") else 6,
                     use_doc_orientation_classify=False, use_doc_unwarping=False,
                     use_textline_orientation=False, return_word_box=True,
                     text_det_limit_type="max", text_det_limit_side_len=1440,
                     text_rec_score_thresh=0.15)
    model.legal_device = device
    return model


def read_page(model, page):
    """Return unrotated coordinates, just like rawdict. Never write a raster to disk."""
    import numpy as np
    import pymupdf as pdf
    from .matching import normalize

    def recognize(angle):
        scale = min(3.0, 1664 / max(page.rect.width, page.rect.height))
        transform = pdf.Matrix(scale, scale).prerotate(angle)
        matrix = page.derotation_matrix * transform
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        img = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(pix.height, pix.width, 3)
        result = model.predict(img[:, :, ::-1].copy())[0]

        def coords(box):
            r = pdf.Rect(*map(float, box))
            return tuple((r + (pix.x, pix.y, pix.x, pix.y)) * ~transform)

        rows = []
        for i, text in enumerate(result["rec_texts"]):
            tokens = result["text_word"][i]
            boxes = result["text_word_boxes"][i]
            line = result["rec_boxes"][i]
            confidence = float(result["rec_scores"][i])
            if (len(tokens) == len(boxes) and normalize("".join(tokens)) == normalize(text)
                    and all(b[2] > b[0] and b[3] > b[1] for b in boxes)
                    and line[2]-line[0] > line[3]-line[1]):
                row = []
                for j, (token, box) in enumerate(zip(tokens, boxes)):
                    x0 = min(line[0], box[0]) if not j else box[0]
                    x1 = max(line[2], box[2]) if j == len(tokens)-1 else box[2]
                    row.append((token, coords((x0, line[1], x1, line[3])), confidence))
                rows.append(row)
            elif text:
                rows.append([(text, coords(line), confidence)])
        scores = list(zip(result["rec_texts"], result["rec_scores"]))
        total = sum(len(t) for t, _ in scores)
        quality = sum(len(t)*float(s)**3 for t, s in scores)
        vertical = sum(b[3]-b[1] > 2*(b[2]-b[0]) for b in result["rec_boxes"])
        upright = total and quality / total > .68 and vertical*2 < len(scores)
        return rows, quality, upright

    # Undo PDF rotation first. Only retry a low-confidence or vertical bitmap.
    best, score = [], -1
    for angle in dict.fromkeys((0, page.rotation, 180, 90, 270)):
        rows, quality, confident = recognize(angle)
        if quality > score:
            best, score = rows, quality
        if confident:
            break
    return best

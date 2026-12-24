"""Isolated export. Only the render thread touches MuPDF, including its global cache."""
import json
from pathlib import Path
import sys
from threading import Event, Thread


def send(status):
    print(f"export:{status}", flush=True)


def work(job, stopped):
    def check():
        if stopped.is_set():
            raise InterruptedError

    def verify_source():
        stat = source.stat()
        if [stat.st_size, stat.st_mtime_ns] != job["stamp"]:
            raise SourceChanged

    try:
        from .engine import pdf, Region, rebuild
        source = Path(job["source"])
        check()
        verify_source()
        marks = [Region(i, tuple(box)) for i, box in job["regions"]]
        with pdf.open(source) as doc:
            if len(doc) != job["pages"] or not doc.is_pdf or doc.needs_pass:
                raise SourceChanged
            with Path(job["staged"]).open("xb") as stream:
                send("opened")
                rebuild(doc, stream, marks, send, check)
        check()
        verify_source()
        send("ready")
    except InterruptedError:
        send("cancelled")
    except SourceChanged:
        send("changed")
    except OSError:
        send("io")
    except Exception:
        send("failed")


class SourceChanged(Exception):
    pass


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.readline())
    stop = Event()
    thread = Thread(target=work, args=(request, stop))
    thread.start()
    # The parent closes stdin on cancel, on shutdown or after the terminal reply.
    sys.stdin.buffer.read(1)
    stop.set()
    thread.join()

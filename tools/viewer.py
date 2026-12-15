"""Fullscreen live view on the Pi's own screen (for demos).

Reads the annotated MJPEG stream from the running service (boxes + names are
already drawn), so it does not need the camera itself.

    DISPLAY=:0 .venv/bin/python tools/viewer.py      # q or Esc to quit
"""
import sys
import time
import urllib.request

import cv2
import numpy as np

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/stream"
WIN = "seccam"


def frames(url):
    while True:
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                buf = b""
                while True:
                    chunk = r.read(4096)
                    if not chunk:
                        break
                    buf += chunk
                    a = buf.find(b"\xff\xd8")
                    b = buf.find(b"\xff\xd9", a + 2)
                    if a != -1 and b != -1:
                        jpg, buf = buf[a:b + 2], buf[b + 2:]
                        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                        if img is not None:
                            yield img
        except Exception as e:  # service restarting etc.
            print(f"[viewer] {e}; retrying", flush=True)
            time.sleep(1)


def main():
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    cv2.setWindowProperty(WIN, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    for img in frames(URL):
        cv2.imshow(WIN, img)
        if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
            break
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()

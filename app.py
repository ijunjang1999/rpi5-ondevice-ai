#!/usr/bin/env python3
"""Raspberry Pi 5 smart security camera.

  motion (MOG2) -> person detection (SSD-MobileNet v1 int8 TFLite) -> face recognition (YuNet + SFace)
  -> event snapshot/clip/CSV, browser live view, Telegram alerts.

Usage:  ./run.sh            (headless, open http://<Pi IP>:8000)
        ./run.sh --show     (also show an OpenCV window on the Pi desktop)
        ./run.sh --enroll   (only register known/ faces and print the result)
"""
import argparse
import signal
import time

import cv2

from seccam import config as C
from seccam import draw, web
from seccam.detectors import Camera, FaceID, MotionDetector, PersonDetector
from seccam.events import EventManager
from seccam.notify import Telegram
from seccam.presence import Presence


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", help="config.json path")
    ap.add_argument("--show", action="store_true", help="show OpenCV window (q to quit)")
    ap.add_argument("--enroll", action="store_true", help="register known/ faces and exit")
    args = ap.parse_args()
    cfg = C.load(args.config)

    fc = cfg["face"]
    faceid = FaceID(C.resolve(fc["detector"]), C.resolve(fc["recognizer"]),
                    fc["det_score"], fc["match_threshold"], fc["min_face_px"])
    report = faceid.enroll(C.resolve(fc["known_dir"]))
    print(f"[enroll] {report or 'no known faces (put photos in known/<name>/)'}", flush=True)
    if args.enroll:
        return

    pc = cfg["person"]
    person = PersonDetector(C.resolve(pc["model"]), pc["score"], pc["threads"])
    motion = MotionDetector(cfg["motion"]["min_area_ratio"])
    tg_cfg = cfg["telegram"]
    tg = Telegram(tg_cfg["token"], tg_cfg["chat_id"], tg_cfg["enabled"])
    pr_cfg = cfg["presence"]
    cfg["event"]["presence_notifies"] = pr_cfg["enabled"] and pr_cfg["notify"]
    events = EventManager(C.resolve(cfg["storage"]["dir"]), cfg["event"], tg, tg_cfg)
    presence = Presence(events.dir / "presence.csv", pr_cfg, tg) if pr_cfg["enabled"] else None
    cam = Camera(**cfg["camera"])

    state = web.LiveState()
    if cfg["web"]["enabled"]:
        web.start(state, events, presence, cfg["web"]["host"], cfg["web"]["port"])
    q = [cv2.IMWRITE_JPEG_QUALITY, cfg["web"]["jpeg_quality"]]

    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    mc = cfg["motion"]
    fps, t_prev, active_until, last_scan = 0.0, time.time(), 0.0, 0.0
    ms = {}  # smoothed per-stage latency shown on the video (MOG2 / SSD / YuNet / SFace)

    def _ms(key, v):
        ms[key] = v if key not in ms else 0.8 * ms[key] + 0.2 * v
    print("[main] running - Ctrl+C to stop", flush=True)
    try:
        while not stop:
            frame = cam.read()
            if frame is None:
                print("[main] no frame from camera", flush=True)
                continue
            now = time.time()
            t0 = time.perf_counter()
            moving, _ = motion(frame)
            _ms("MOG2", (time.perf_counter() - t0) * 1000)
            if moving:
                active_until = now + mc["active_sec"]

            persons, faces = [], []
            if now < active_until or events.ev is not None or now - last_scan >= mc["scan_every_sec"]:
                last_scan = now
                t0 = time.perf_counter()
                persons = person(frame)
                _ms("SSD", (time.perf_counter() - t0) * 1000)
                if persons or moving:
                    faces = faceid(frame)
                    _ms("YuNet", faceid.t_det)
                    for t in faceid.t_emb:
                        _ms("SFace", t)
                if persons or faces:
                    active_until = now + mc["active_sec"]

            dt = now - t_prev
            t_prev = now
            fps = 0.9 * fps + 0.1 * (1.0 / dt) if fps and dt > 0 else (1.0 / dt if dt > 0 else 0.0)

            status = {"fps": fps, "motion": moving, "rec": events.recording, "persons": len(persons),
                      "faces": [{"name": n, "score": round(s, 2)} for _, n, s in faces if n != "?"],
                      "ms": {k: round(v, 1) for k, v in ms.items()}}
            draw.annotate(frame, persons, faces, status)
            events.update(frame, persons, faces, now, fps)
            if presence is not None:
                presence.update([n for _, n, _ in faces if n not in (None, "?")], len(persons), now)
            status["rec"] = events.recording
            state.publish(cv2.imencode(".jpg", frame, q)[1].tobytes(), status)

            if args.show:
                cv2.imshow("seccam", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    except KeyboardInterrupt:
        pass
    finally:
        events.close()
        if presence is not None:
            presence.close_all()
        cam.release()
        cv2.destroyAllWindows()
        print("[main] stopped", flush=True)


if __name__ == "__main__":
    main()

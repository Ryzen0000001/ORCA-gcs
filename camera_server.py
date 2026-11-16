#!/usr/bin/env python3
"""Optional Jetson MJPEG server. Use only on a trusted isolated LAN."""
import argparse
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import cv2
except ImportError as exc:
    raise SystemExit('Install OpenCV on Jetson: sudo apt install python3-opencv') from exc

class Camera:
    def __init__(self, device, width, height, fps, quality):
        self.cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
        if not self.cap.isOpened():
            raise RuntimeError(f'Camera unavailable: {device}')
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_FPS, fps)
        self.quality = quality
        self.last = None
        self.lock = threading.Lock()
        self.running = True
        threading.Thread(target=self.capture, daemon=True).start()

    def capture(self):
        while self.running:
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.1)
                continue
            ok, data = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
            if ok:
                with self.lock:
                    self.last = data.tobytes()
        self.cap.release()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ('/', '/stream.mjpg'):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            while True:
                with self.server.camera.lock:
                    jpg = self.server.camera.last
                if jpg:
                    self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ' +
                                     str(len(jpg)).encode() + b'\r\n\r\n' + jpg + b'\r\n')
                time.sleep(0.07)
        except (ConnectionError, OSError, BrokenPipeError):
            pass

    def log_message(self, fmt, *args):
        return

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--device', default='/dev/video0')
    p.add_argument('--host', default='0.0.0.0')
    p.add_argument('--port', type=int, default=8081)
    p.add_argument('--width', type=int, default=640)
    p.add_argument('--height', type=int, default=480)
    p.add_argument('--fps', type=int, default=15)
    p.add_argument('--quality', type=int, default=65)
    args = p.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.camera = Camera(args.device, args.width, args.height, args.fps, args.quality)
    print(f'Camera: http://<jetson-ip>:{args.port}/stream.mjpg', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.camera.running = False
        server.server_close()

if __name__ == '__main__':
    main()

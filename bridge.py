#!/usr/bin/env python3
"""ORCA V4 web GCS bridge (jalan di laptop, tanpa ROS 2): WebSocket browser <-> TCP jetson_server.py."""
import argparse
import asyncio
import contextlib
import json
import threading
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

NEUTRAL = {'forward': 1500, 'lateral': 1500, 'throttle': 1500, 'yaw': 1500}
FIELDS = {'start': ('node',), 'stop': ('node',), 'manual_release': (), 'manual': ('arm_mode', *NEUTRAL)}


class Link:
    """Satu-satunya klien TCP ke jetson_server.py (server itu hanya melayani 1 klien)."""

    def __init__(self, host, port):
        self.host, self.port = host, port
        self.writer, self.up, self.err, self.task = None, False, None, None
        self.clients = set()

    def start(self):
        if self.task:
            self.task.cancel()
        self.task = asyncio.create_task(self.run())

    async def broadcast(self, msg):
        for ws in list(self.clients):
            try:
                await ws.send_json(msg)
            except Exception:
                self.clients.discard(ws)

    async def set_up(self, up):
        if up != self.up:
            self.up = up
            await self.broadcast({'type': 'link', 'connected': up})

    async def run(self):
        while True:
            w = None
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 2)
                self.writer, self.err = w, None
                await self.set_up(True)
                while line := await asyncio.wait_for(r.readline(), 3):  # 3 dtk tanpa data = putus
                    with contextlib.suppress(ValueError):
                        await self.broadcast(json.loads(line))
            except (OSError, ValueError, asyncio.TimeoutError) as e:
                msg = f'Connection: {e or "timeout"}'
                if msg != self.err:  # jangan banjiri log saat retry
                    self.err = msg
                    await self.broadcast({'type': 'ack', 'ok': False, 'message': msg})
            finally:
                self.writer = None
                if w:
                    w.close()
                await self.set_up(False)
            await asyncio.sleep(2)

    async def send(self, obj):
        if not self.writer:
            return False
        try:
            self.writer.write((json.dumps(obj, separators=(',', ':')) + '\n').encode())
            await self.writer.drain()
            return True
        except OSError:
            return False

    async def failsafe(self):
        """Browser terakhir keluar: DISARM + netral (setara menutup GUI Tkinter lama)."""
        await self.send({'action': 'manual', 'arm_mode': 'disarm', **NEUTRAL})
        await self.send({'action': 'manual_release'})


def create_app(jetson_host, jetson_port, camera_port, origins):
    link = Link(jetson_host, jetson_port)

    @contextlib.asynccontextmanager
    async def lifespan(_):
        link.start()
        yield
        link.task.cancel()

    app = FastAPI(lifespan=lifespan)

    async def handle(text, ws):
        try:
            req = json.loads(text)
            action = req['action']
            if action == 'connect':
                link.host, link.port = str(req['host']).strip(), int(req['port'])
                link.start()
                await ws.send_json({'type': 'ack', 'ok': True, 'message': f'Menghubungkan ke {link.host}:{link.port}'})
            elif action in FIELDS:  # hanya field yang dikenal yang diteruskan; jawaban datang dari Jetson
                if not await link.send({k: req[k] for k in ('action', *FIELDS[action]) if k in req}):
                    raise ValueError('Jetson offline')
            else:
                raise ValueError('Invalid action')
        except (ValueError, KeyError, TypeError) as e:
            await ws.send_json({'type': 'ack', 'ok': False, 'message': str(e)})

    @app.websocket('/ws')
    async def ws_endpoint(ws: WebSocket):
        if ws.headers.get('origin') not in (None, *origins):  # tolak halaman web lain ke localhost
            await ws.close(1008)
            return
        await ws.accept()
        link.clients.add(ws)
        await ws.send_json({'type': 'hello', 'host': link.host, 'port': link.port,
                            'camera_port': camera_port, 'connected': link.up})
        try:
            while True:
                await handle(await ws.receive_text(), ws)
        except WebSocketDisconnect:
            pass
        finally:
            link.clients.discard(ws)
            if not link.clients:
                await link.failsafe()

    app.mount('/', StaticFiles(directory=Path(__file__).parent / 'static', html=True))
    return app


def main():
    a = argparse.ArgumentParser()
    a.add_argument('--jetson-host', default='192.168.55.100')
    a.add_argument('--jetson-port', type=int, default=5000)
    a.add_argument('--camera-port', type=int, default=8081)
    a.add_argument('--port', type=int, default=8000)
    args = a.parse_args()
    origins = {f'http://{h}:{args.port}' for h in ('localhost', '127.0.0.1')}
    threading.Timer(1.5, webbrowser.open, [f'http://localhost:{args.port}']).start()
    uvicorn.run(create_app(args.jetson_host, args.jetson_port, args.camera_port, origins),
                host='127.0.0.1', port=args.port, log_level='warning')


if __name__ == '__main__':
    main()

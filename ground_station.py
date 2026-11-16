#!/usr/bin/env python3
"""ORCA V4 desktop GCS (stdlib only; laptop does not need ROS 2)."""
import json
import queue
import socket
import threading
import time
import webbrowser
import tkinter as tk
from tkinter import ttk

NODES = ['depth', 'attitude', 'proximity', 'bridge', 'final', 'qualification']
KEYS = {'w': ('forward', 1700), 's': ('forward', 1300),
        'a': ('lateral', 1300), 'd': ('lateral', 1700),
        'Up': ('throttle', 1700), 'Down': ('throttle', 1300),
        'Left': ('yaw', 1300), 'Right': ('yaw', 1700)}

class GCS:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title('ORCA V4 | Ground Control Station')
        self.root.geometry('1150x790')
        self.root.configure(bg='#0d1828')
        self.events = queue.Queue()
        self.tx = queue.Queue(maxsize=300)
        self.stop = threading.Event()
        self.link = False
        self.manual_enabled = False
        self.held = set()
        self.arm_state = 'disarm'  # persistent intent while manual mode is active
        self.hostname = tk.StringVar(value='192.168.55.100')
        self.port = tk.IntVar(value=5000)
        self.status = tk.StringVar(value='DISCONNECTED')
        self.metrics = {name: tk.StringVar(value='—') for name in ('depth', 'pressure', 'roll', 'pitch', 'yaw', 'proximity', 'mission', 'sensor_age')}
        self.proc_vars = {k: tk.StringVar(value='OFF') for k in NODES}
        self.last_telemetry = 0
        self.current_host = '192.168.55.100'
        self.current_port = 5000
        self.build()
        self.root.bind_all('<KeyPress>', self.key_down)
        self.root.bind_all('<KeyRelease>', self.key_up)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(60, self.pump)
        self.root.after(100, self.manual_tick)
        threading.Thread(target=self.network, daemon=True).start()

    def build(self):
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TFrame', background='#0d1828')
        style.configure('TLabel', background='#0d1828', foreground='#e6edf8', font=('Arial', 11))
        style.configure('Heading.TLabel', font=('Arial', 22, 'bold'), foreground='#4dd4ff')
        style.configure('TLabelframe', background='#0d1828', foreground='#4dd4ff')
        style.configure('TLabelframe.Label', background='#0d1828', foreground='#4dd4ff', font=('Arial', 12, 'bold'))
        style.configure('TButton', font=('Arial', 10, 'bold'), padding=6)
        frame = ttk.Frame(self.root, padding=18)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='ORCA V4   /   GROUND CONTROL STATION', style='Heading.TLabel').pack(anchor='w')
        connection = ttk.Frame(frame)
        connection.pack(fill='x', pady=(15, 12))
        ttk.Label(connection, text='JETSON IP').pack(side='left')
        ttk.Entry(connection, textvariable=self.hostname, width=19).pack(side='left', padx=10)
        ttk.Label(connection, text='PORT').pack(side='left')
        ttk.Entry(connection, textvariable=self.port, width=8).pack(side='left', padx=10)
        ttk.Label(connection, textvariable=self.status).pack(side='left', padx=14)
        panels = ttk.Frame(frame)
        panels.pack(fill='both', expand=True)
        left = ttk.Frame(panels)
        right = ttk.Frame(panels)
        left.pack(side='left', fill='both', expand=True, padx=(0, 9))
        right.pack(side='left', fill='both', expand=True, padx=(9, 0))
        sensors = ttk.LabelFrame(left, text='LIVE TELEMETRY', padding=14)
        sensors.pack(fill='x', pady=(0, 12))
        for name in self.metrics:
            row = ttk.Frame(sensors)
            row.pack(fill='x', pady=5)
            ttk.Label(row, text=name.upper().replace('_', ' '), width=17).pack(side='left')
            ttk.Label(row, textvariable=self.metrics[name], font=('Arial', 13, 'bold')).pack(side='left')
        launch = ttk.LabelFrame(left, text='SENSOR & BRIDGE MANAGEMENT', padding=14)
        launch.pack(fill='x')
        for key in ('depth', 'attitude', 'proximity', 'bridge'):
            self.node_row(launch, key)
        missions = ttk.LabelFrame(right, text='MISSION CONTROL', padding=14)
        missions.pack(fill='x', pady=(0, 12))
        for key in ('final', 'qualification'):
            self.node_row(missions, key)
        manual = ttk.LabelFrame(right, text='MANUAL KEYBOARD CONTROL', padding=14)
        manual.pack(fill='x', pady=(0, 12))
        self.manual_button = ttk.Button(manual, text='ENABLE MANUAL', command=self.toggle_manual)
        self.manual_button.pack(fill='x', pady=5)
        ttk.Label(manual, text='W/S: Forward | A/D: Lateral\n↑/↓: Throttle | ←/→: Yaw\nRelease key: neutral (1500 PWM)').pack(anchor='w', pady=5)
        ttk.Button(manual, text='REQUEST ARM', command=self.request_arm).pack(fill='x', pady=4)
        ttk.Button(manual, text='DISARM / NEUTRAL', command=self.request_disarm).pack(fill='x', pady=4)
        ttk.Label(manual, text='ARM is a request, not confirmation from Pixhawk.').pack(anchor='w')
        camera = ttk.LabelFrame(right, text='LIVE CAMERA / exploreHD', padding=10)
        camera.pack(fill='x', pady=(0, 12))
        ttk.Label(camera, text='Video MJPEG independent: port 8081').pack(anchor='w')
        ttk.Button(camera, text='OPEN LIVE CAMERA IN BROWSER', command=self.open_camera).pack(fill='x', pady=5)
        logframe = ttk.LabelFrame(right, text='SYSTEM LOG', padding=10)
        logframe.pack(fill='both', expand=True)
        self.logs = tk.Text(logframe, height=10, bg='#13243b', fg='#cfe9f8', insertbackground='white', state='disabled')
        self.logs.pack(fill='both', expand=True)
        self.log('Ground station ready. Connect Jetson on the same network.')

    def open_camera(self):
        host = self.hostname.get().strip()
        if host:
            webbrowser.open(f'http://{host}:8081/stream.mjpg')
            self.log('Camera opened in browser (camera_server.py must run on Jetson)')

    def node_row(self, parent, key):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=5)
        ttk.Label(row, text=key.upper(), width=17).pack(side='left')
        ttk.Label(row, textvariable=self.proc_vars[key], width=6).pack(side='left')
        ttk.Button(row, text='START', command=lambda: self.command('start', key)).pack(side='left', padx=4)
        ttk.Button(row, text='STOP', command=lambda: self.command('stop', key)).pack(side='left', padx=4)

    def log(self, message):
        self.logs.configure(state='normal')
        self.logs.insert('end', time.strftime('%H:%M:%S ') + str(message) + '\n')
        self.logs.see('end')
        self.logs.configure(state='disabled')

    def queue_command(self, payload):
        if not self.link:
            self.log('Command rejected: Jetson offline')
            return
        try:
            self.tx.put_nowait(payload)
        except queue.Full:
            self.log('TX queue full; command dropped')

    def command(self, action, key):
        if key in ('final', 'qualification') and action == 'start' and self.manual_enabled:
            self.log('Disable manual before autonomous mission')
            return
        self.queue_command({'action': action, 'node': key})

    def toggle_manual(self):
        self.manual_enabled = not self.manual_enabled
        if not self.manual_enabled:
            self.held.clear()
            self.arm_state = 'disarm'
            self.queue_command({'action': 'manual', 'arm_mode': '', 'forward': 1500,
                                'lateral': 1500, 'yaw': 1500, 'throttle': 1500})
            self.queue_command({'action': 'manual_release'})
        self.manual_button.configure(text='DISABLE MANUAL' if self.manual_enabled else 'ENABLE MANUAL')
        self.log('Manual control ' + ('ENABLED' if self.manual_enabled else 'DISABLED'))

    def request_arm(self):
        if not self.manual_enabled:
            self.log('Enable manual before ARM request')
            return
        if not self.link:
            self.log('ARM request rejected: Jetson offline')
            return
        self.arm_state = 'arm'
        self.log('ARM requested; held in manual frames (verify Pixhawk state independently)')

    def request_disarm(self):
        self.arm_state = 'disarm'
        self.held.clear()
        self.queue_command({'action': 'manual', 'arm_mode': 'disarm', 'forward': 1500,
                            'lateral': 1500, 'yaw': 1500, 'throttle': 1500})
        self.log('DISARM request queued')

    def key_down(self, event):
        if not self.manual_enabled or isinstance(event.widget, (tk.Entry, tk.Text)):
            return
        if event.keysym in KEYS:
            self.held.add(event.keysym)

    def key_up(self, event):
        self.held.discard(event.keysym)

    def manual_tick(self):
        if self.manual_enabled and self.link:
            values = {axis: 1500 for axis in ('forward', 'lateral', 'throttle', 'yaw')}
            for key in self.held:
                if key in KEYS:
                    axis, pwm = KEYS[key]
                    if values[axis] == 1500:
                        values[axis] = pwm
            self.queue_command({'action': 'manual', 'arm_mode': self.arm_state, **values})
        self.root.after(100, self.manual_tick)

    def pump(self):
        for _ in range(30):
            try:
                item = self.events.get_nowait()
            except queue.Empty:
                break
            if item['type'] == 'link':
                self.link = item['connected']
                self.status.set('CONNECTED' if self.link else 'DISCONNECTED')
                if not self.link:
                    self.held.clear()
                    self.manual_enabled = False
                    self.arm_state = 'disarm'
                    self.manual_button.configure(text='ENABLE MANUAL')
                self.log('TCP ' + self.status.get())
            elif item['type'] == 'ack':
                self.log(('OK: ' if item.get('ok') else 'ERROR: ') + str(item.get('message')))
            elif item['type'] == 'telemetry':
                self.last_telemetry = time.time()
                self.display_telemetry(item)
        self.current_host = self.hostname.get().strip()
        try:
            self.current_port = int(self.port.get())
        except (ValueError, tk.TclError):
            pass
        self.root.after(60, self.pump)

    def display_telemetry(self, item):
        status = item.get('processes', {})
        for k in NODES:
            self.proc_vars[k].set('RUN' if status.get(k) else 'OFF')
        sensor = item.get('sensor', {})
        values = sensor.get('values', {})
        depth = values.get('depth') or {}
        attitude = values.get('attitude') or {}
        prox = values.get('proximity') or {}
        for key, val, unit in [('depth', depth.get('depth'), 'm'), ('pressure', depth.get('pressure'), 'mbar'),
                               ('roll', attitude.get('roll'), '°'), ('pitch', attitude.get('pitch'), '°'),
                               ('yaw', attitude.get('yaw'), '°')]:
            self.metrics[key].set(f'{val:.2f} {unit}' if isinstance(val, (float, int)) else '—')
        self.metrics['proximity'].set('TRIGGERED' if prox.get('triggered') else ('IDLE' if prox else '—'))
        self.metrics['mission'].set(str(values.get('mission') or '—'))
        stamps = sensor.get('updated', {})
        if stamps:
            max_age = min(time.time() - t for t in stamps.values())
            self.metrics['sensor_age'].set(f'{max_age:.1f} s (most recent topic)')
        else:
            self.metrics['sensor_age'].set('NO DATA')

    def network(self):
        while not self.stop.is_set():
            try:
                host = self.current_host
                port = self.current_port
                with socket.create_connection((host, port), timeout=2.0) as s:
                    s.settimeout(0.1)
                    self.events.put({'type': 'link', 'connected': True})
                    buf = b''
                    last_rx = time.monotonic()
                    while not self.stop.is_set():
                        try:
                            while True:
                                cmd = self.tx.get_nowait()
                                s.sendall((json.dumps(cmd) + '\n').encode())
                        except queue.Empty:
                            pass
                        try:
                            packet = s.recv(8192)
                            if not packet:
                                break
                            last_rx = time.monotonic()
                            buf += packet
                            if len(buf) > 100000:
                                raise ConnectionError('RX packet too large')
                            while b'\n' in buf:
                                line, buf = buf.split(b'\n', 1)
                                try:
                                    self.events.put(json.loads(line))
                                except json.JSONDecodeError:
                                    pass
                        except socket.timeout:
                            pass
                        if time.monotonic() - last_rx > 3:
                            raise ConnectionError('Telemetry heartbeat timeout')
            except (OSError, ConnectionError, ValueError) as e:
                self.events.put({'type': 'ack', 'ok': False, 'message': 'Connection: ' + str(e)})
            finally:
                self.events.put({'type': 'link', 'connected': False})
                while not self.tx.empty():
                    try:
                        self.tx.get_nowait()
                    except queue.Empty:
                        break
            self.stop.wait(2.0)

    def close(self):
        self.arm_state = 'disarm'
        self.stop.set()
        self.root.destroy()

if __name__ == '__main__':
    GCS().root.mainloop()
#!/usr/bin/env python3
"""ORCA V4 ROS 2 telemetry and process-control server (run on Jetson)."""
import argparse
import json
import os
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

import rclpy
from rclpy.node import Node
from std_msgs.msg import String
from pymavlink import mavutil
from orca_msgs.msg import OrcaDepth, OrcaAttitude, OrcaProximity, OrcaControl

COMMANDS = {
    'depth': ['ros2', 'run', 'mavpy', 'depth_node'],
    'attitude': ['ros2', 'run', 'mavpy', 'attitude_node'],
    'proximity': ['ros2', 'run', 'mavpy', 'proximity_node'],
    'final': ['ros2', 'run', 'mavpy', 'final'],
    'qualification': ['ros2', 'run', 'mavpy', 'qualification_mission'],
}
MISSIONS = {'final', 'qualification'}


class TelemetryNode(Node):
    def __init__(self, mavlink_url='/dev/ttyACM0', baud=115200):
        super().__init__('orca_gcs_server')
        self.lock = threading.Lock()
        self.latest = {'depth': None, 'attitude': None, 'proximity': None, 'mission': None}
        self.updated = {}
        self.is_armed = False

        self.get_logger().info(f'Menghubungkan MAVLink di {mavlink_url} (baud: {baud})...')
        try:
            self.master = mavutil.mavlink_connection(mavlink_url, baud=baud)
            self.get_logger().info('Menunggu Heartbeat pertama dari Pixhawk...')
            self.master.wait_heartbeat(timeout=10)
            self.get_logger().info(
                f'Pixhawk terhubung! System ID: {self.master.target_system}, Component ID: {self.master.target_component}'
            )
        except Exception as e:
            self.master = None
            self.get_logger().error(f'Gagal koneksi ke Pixhawk: {e}')

        # Background threads untuk heartbeat dan listener feedback
        threading.Thread(target=self._fcu_heartbeat_loop, daemon=True).start()
        threading.Thread(target=self._fcu_listener, daemon=True).start()

        # ROS 2 Subscriptions & Publisher
        self.create_subscription(OrcaDepth, '/orca/sensor/depth', self.depth_cb, 10)
        # Topik disesuaikan dengan publisher dari attitude_node.py (/sensor/attitude)
        self.create_subscription(OrcaAttitude, '/sensor/attitude', self.attitude_cb, 10)
        self.create_subscription(OrcaProximity, '/orca/start_trigger', self.proximity_cb, 10)
        self.create_subscription(String, '/orca/mission/state', self.mission_cb, 10)
        self.manual_pub = self.create_publisher(OrcaControl, '/manual/control', 10)

    def _fcu_heartbeat_loop(self):
        """Kirim heartbeat periodik (1 Hz) dari GCS ke Pixhawk."""
        while rclpy.ok():
            if self.master:
                try:
                    self.master.mav.heartbeat_send(
                        mavutil.mavlink.MAV_TYPE_GCS,
                        mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                        0, 0, 0
                    )
                except Exception:
                    pass
            time.sleep(1.0)

    def _fcu_listener(self):
        """Membaca status teks, ACK, dan status heartbeat asli dari Pixhawk."""
        while rclpy.ok():
            if self.master:
                try:
                    msg = self.master.recv_match(
                        type=['STATUSTEXT', 'COMMAND_ACK', 'HEARTBEAT'],
                        blocking=True,
                        timeout=0.5
                    )
                    if msg:
                        mtype = msg.get_type()
                        if mtype == 'STATUSTEXT':
                            self.get_logger().warn(f'[PIXHAWK STATUS] {msg.text}')
                        elif mtype == 'COMMAND_ACK':
                            status_map = {
                                0: 'ACCEPTED',
                                1: 'TEMPORARILY_REJECTED',
                                2: 'DENIED',
                                3: 'UNSUPPORTED',
                                4: 'FAILED'
                            }
                            res = status_map.get(msg.result, str(msg.result))
                            self.get_logger().info(f'[PIXHAWK ACK] cmd={msg.command} -> {res}')
                        elif mtype == 'HEARTBEAT':
                            armed = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                            if armed != self.is_armed:
                                self.is_armed = armed
                                self.get_logger().info(
                                    f'>>> STATUS FISIK PIXHAWK: {"ARMED" if armed else "DISARMED"} <<<'
                                )
                except Exception:
                    pass
            else:
                time.sleep(0.5)

    def put(self, key, data):
        with self.lock:
            self.latest[key] = data
            self.updated[key] = time.time()

    def depth_cb(self, m):
        self.put('depth', {'depth': m.depth, 'pressure': m.pressure})

    def attitude_cb(self, m):
        # Fallback aman untuk initial_heading vs initial_deg
        initial = getattr(m, 'initial_heading', getattr(m, 'initial_deg', 0.0))
        self.put('attitude', {
            'roll': getattr(m, 'roll_deg', 0.0),
            'pitch': getattr(m, 'pitch_deg', 0.0),
            'yaw': getattr(m, 'yaw_deg', 0.0),
            'initial': initial
        })

    def proximity_cb(self, m):
        self.put('proximity', {'triggered': bool(m.triggered)})

    def mission_cb(self, m):
        self.put('mission', m.data)

    def snapshot(self):
        with self.lock:
            return {'values': dict(self.latest), 'updated': dict(self.updated)}

    def send_arm(self, arm: bool):
        """Kirim perintah ARM/DISARM resmi MAVLink."""
        if not self.master:
            self.get_logger().error('MAVLink offline, tidak bisa arm')
            return

        target_sys = self.master.target_system if self.master.target_system > 0 else 1
        target_comp = self.master.target_component if self.master.target_component > 0 else 1

        if arm:
            try:
                mode_map = self.master.mode_mapping()
                if mode_map and 'MANUAL' in mode_map:
                    self.master.set_mode(mode_map['MANUAL'])
            except Exception as e:
                self.get_logger().warn(f'Set mode MANUAL gagal: {e}')

            self.master.mav.command_long_send(
                target_sys,
                target_comp,
                mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                0,
                1,
                21196,
                0, 0, 0, 0, 0
            )
            self.get_logger().info(f'Perintah ARM dikirim ke sys:{target_sys} comp:{target_comp}')
        else:
            self.master.mav.command_long_send(
                target_sys,
                target_comp,
                mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                0,
                0,
                0, 0, 0, 0, 0, 0
            )
            self.get_logger().info(f'Perintah DISARM dikirim ke sys:{target_sys} comp:{target_comp}')

    def send_rc_override(self, throttle, yaw, forward, lateral):
        """Kirim PWM ke kanal motor Pixhawk."""
        if not self.master:
            return
        target_sys = self.master.target_system if self.master.target_system > 0 else 1
        target_comp = self.master.target_component if self.master.target_component > 0 else 1

        self.master.mav.rc_channels_override_send(
            target_sys,
            target_comp,
            0,
            0,
            int(throttle),
            int(yaw),
            int(forward),
            int(lateral),
            0,
            0
        )

    def manual(self, p):
        m = OrcaControl()
        for axis in ('forward', 'lateral', 'throttle', 'yaw'):
            value = int(p.get(axis, 1500))
            if not 1100 <= value <= 1900:
                raise ValueError('PWM outside allowed range')
            setattr(m, axis, value)

        m.arm_mode = str(p.get('arm_mode', '')).lower()
        if m.arm_mode not in ('', 'arm', 'disarm'):
            raise ValueError('Invalid arm_mode')

        if m.arm_mode == 'arm':
            self.send_arm(True)
        elif m.arm_mode == 'disarm':
            self.send_arm(False)

        self.send_rc_override(m.throttle, m.yaw, m.forward, m.lateral)

        m.control_mode = 'MANUAL'
        m.gripper_mode = ''
        m.source = 'gcs_keyboard'
        self.manual_pub.publish(m)


class Processes:
    def __init__(self, setup_script, workspace_setup):
        self.setup_script = setup_script
        self.workspace_setup = workspace_setup
        self.items = {}
        self.lock = threading.RLock()

    def status(self):
        with self.lock:
            return {k: k in self.items and self.items[k].poll() is None for k in COMMANDS}

    def start(self, key):
        with self.lock:
            if key not in COMMANDS:
                raise ValueError('Unknown node')
            if self.status()[key]:
                return 'Already running'
            if key in MISSIONS and any(self.status()[k] for k in MISSIONS):
                raise ValueError('Stop the other mission first')

            import shlex
            source_cmd = f'source {shlex.quote(self.setup_script)} && source {shlex.quote(self.workspace_setup)}'
            run_cmd = ' '.join(shlex.quote(x) for x in COMMANDS[key])
            # Output diarahkan langsung ke terminal agar log & error terlihat jelas
            p = subprocess.Popen(
                ['bash', '-lc', f'{source_cmd} && exec {run_cmd}'],
                start_new_session=True
            )
            self.items[key] = p
            return f'Started {key} (PID {p.pid})'

    def stop(self, key):
        with self.lock:
            if key not in COMMANDS:
                raise ValueError('Unknown node')
            p = self.items.get(key)
            if p is None or p.poll() is not None:
                return 'Not running'
            os.killpg(p.pid, signal.SIGINT)
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
            return f'Stopped {key}'

    def close(self):
        for key in list(COMMANDS.keys()):
            try:
                self.stop(key)
            except Exception:
                pass


def send_line(sock, obj):
    sock.sendall((json.dumps(obj, separators=(',', ':')) + '\n').encode())


def serve(client, node, procs, stop_flag):
    client.settimeout(0.2)
    pending = b''
    last_tx = 0
    manual_last = 0
    manual_active = False
    try:
        send_line(client, {'type': 'hello', 'protocol': 1})
        while not stop_flag.is_set():
            try:
                data = client.recv(4096)
                if not data:
                    break
                pending += data
                if len(pending) > 65536:
                    raise ValueError('Oversized request')
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    if not line:
                        continue
                    try:
                        req = json.loads(line)
                        action = req.get('action')
                        if action in ('start', 'stop'):
                            key = req.get('node')
                            response = getattr(procs, action)(key)
                        elif action == 'manual':
                            if any(procs.status().get(m, False) for m in MISSIONS):
                                raise ValueError('Stop autonomous mission first')
                            node.manual(req)
                            manual_last = time.monotonic()
                            manual_active = True
                            response = 'manual accepted'
                        elif action == 'manual_release':
                            node.send_rc_override(1500, 1500, 1500, 1500)
                            manual_active = False
                            response = 'manual released'
                        else:
                            raise ValueError('Invalid action')
                        send_line(
                            client,
                            {'type': 'ack', 'ok': True, 'message': response, 'request_id': req.get('request_id')}
                        )
                    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                        send_line(client, {'type': 'ack', 'ok': False, 'message': str(e)})
            except socket.timeout:
                pass

            now = time.monotonic()
            if manual_active and now - manual_last > 0.5:
                node.send_rc_override(1500, 1500, 1500, 1500)
                manual_active = False

            if now - last_tx >= 0.2:
                send_line(
                    client,
                    {
                        'type': 'telemetry',
                        'timestamp': time.time(),
                        'sensor': node.snapshot(),
                        'processes': procs.status(),
                        'manual_fresh': manual_active
                    }
                )
                last_tx = now
    finally:
        for _ in range(3):
            try:
                node.manual({'arm_mode': 'disarm'})
                time.sleep(0.05)
            except Exception:
                break
        client.close()


def main():
    a = argparse.ArgumentParser()
    a.add_argument('--host', default='0.0.0.0')
    a.add_argument('--port', type=int, default=5000)
    a.add_argument('--mavlink-url', default='/dev/ttyACM0', help='MAVLink serial port / URL')
    a.add_argument('--baud', type=int, default=115200, help='MAVLink baudrate')
    a.add_argument('--ros-setup', default='/opt/ros/humble/setup.bash')
    a.add_argument('--workspace-setup', default=None)
    args = a.parse_args()

    # Prioritaskan pencarian di orcav4_ws
    if not args.workspace_setup:
        candidates = [
            Path.home() / 'orcav4_ws/install/setup.bash',
            Path.cwd() / 'install/setup.bash',
            Path.home() / 'Orca_Workstation2/install/setup.bash',
            Path.home() / 'Orca_Workstation/install/setup.bash',
        ]
        candidates.extend(Path.home().glob('*/install/setup.bash'))
        args.workspace_setup = str(next((c for c in candidates if c.is_file()), ''))

    print(f'Workspace environment terdeteksi: {args.workspace_setup}', flush=True)

    for path in (args.ros_setup, args.workspace_setup):
        if not path or not Path(path).is_file():
            raise SystemExit(f'Missing setup file: {path}')

    rclpy.init()
    node = TelemetryNode(mavlink_url=args.mavlink_url, baud=args.baud)
    procs = Processes(args.ros_setup, args.workspace_setup)
    stopped = threading.Event()
    spin_thread = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spin_thread.start()

    try:
        with socket.socket() as server:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((args.host, args.port))
            server.listen(1)
            print(f'ORCA GCS TCP server listening on {args.host}:{args.port}', flush=True)
            while True:
                client, addr = server.accept()
                print(f'GCS connected: {addr}', flush=True)
                try:
                    serve(client, node, procs, stopped)
                except (BrokenPipeError, ConnectionError, OSError) as e:
                    print(f'Disconnected: {e}', flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        procs.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()



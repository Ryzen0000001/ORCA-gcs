#!/usr/bin/env bash
set -euo pipefail
ROS_SETUP="${ROS_SETUP:-/opt/ros/humble/setup.bash}"
if [[ ! -f "$ROS_SETUP" ]]; then echo "ROS setup tidak ditemukan: $ROS_SETUP"; exit 1; fi
source "$ROS_SETUP"
WORKSPACE_SETUP="${1:-}"
if [[ -z "$WORKSPACE_SETUP" ]]; then
  for candidate in "$HOME/Orca_Workstation2/install/setup.bash" "$HOME/Orca_Workstation/install/setup.bash" "$PWD/../install/setup.bash" "$HOME"/*/install/setup.bash; do
    if [[ -f "$candidate" ]]; then WORKSPACE_SETUP="$candidate"; break; fi
  done
fi
if [[ -z "$WORKSPACE_SETUP" || ! -f "$WORKSPACE_SETUP" ]]; then
  echo "Workspace setup.bash tidak ditemukan; panggil: ./run_jetson.sh /lokasi/workspace/install/setup.bash"; exit 1
fi
source "$WORKSPACE_SETUP"
if ! ros2 pkg prefix mavpy >/dev/null || ! ros2 pkg prefix orca_msgs >/dev/null; then
  echo 'ERROR: mavpy/orca_msgs tidak ditemukan dalam lingkungan ROS 2'; exit 1
fi
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# exec python3 "$DIR/jetson_server.py" --ros-setup "$ROS_SETUP" --workspace-setup "$WORKSPACE_SETUP"
exec python3 "$DIR/jetson_server.py" --ros-setup "$ROS_SETUP" --workspace-setup "$WORKSPACE_SETUP" --mavlink-url "udpin:0.0.0.0:14550"
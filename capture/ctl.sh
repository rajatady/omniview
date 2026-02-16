#!/bin/bash
# OmniView capture daemon control
# Usage: ./ctl.sh [start|stop|status|logs|install|uninstall]

PLIST_NAME="com.omniview.capture"
PLIST_SRC="$(cd "$(dirname "$0")" && pwd)/$PLIST_NAME.plist"
PLIST_DST="$HOME/Library/LaunchAgents/$PLIST_NAME.plist"
LOG_DIR="$(cd "$(dirname "$0")/../data" && pwd)"

case "${1:-status}" in
  install)
    ln -sf "$PLIST_SRC" "$PLIST_DST"
    echo "Installed: $PLIST_DST -> $PLIST_SRC"
    echo "Run './ctl.sh start' to begin capturing."
    ;;

  uninstall)
    launchctl unload "$PLIST_DST" 2>/dev/null
    rm -f "$PLIST_DST"
    echo "Uninstalled and stopped."
    ;;

  start)
    if [ ! -f "$PLIST_DST" ]; then
      echo "Not installed. Run './ctl.sh install' first."
      exit 1
    fi
    launchctl load "$PLIST_DST"
    echo "Started. Logs: $LOG_DIR/daemon.log"
    ;;

  stop)
    launchctl unload "$PLIST_DST" 2>/dev/null
    echo "Stopped."
    ;;

  restart)
    launchctl unload "$PLIST_DST" 2>/dev/null
    sleep 1
    launchctl load "$PLIST_DST"
    echo "Restarted."
    ;;

  status)
    if launchctl list | grep -q "$PLIST_NAME"; then
      pid=$(launchctl list | grep "$PLIST_NAME" | awk '{print $1}')
      echo "Running (PID: $pid)"
      # Show latest session
      latest=$(ls -1t "$LOG_DIR/sessions/" 2>/dev/null | head -1)
      if [ -n "$latest" ]; then
        echo "Latest session: $latest"
        frame_count=$(ls "$LOG_DIR/sessions/$latest/frames/" 2>/dev/null | wc -l | tr -d ' ')
        echo "Frames so far: $frame_count"
      fi
    else
      echo "Not running."
    fi
    ;;

  logs)
    tail -f "$LOG_DIR/daemon.log"
    ;;

  errors)
    tail -f "$LOG_DIR/daemon.err"
    ;;

  viewer)
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    VENV="$(cd "$SCRIPT_DIR/.." && pwd)/.venv/bin/python"
    echo "Starting viewer at http://localhost:5050"
    "$VENV" "$SCRIPT_DIR/viewer.py"
    ;;

  menubar)
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    VENV="$(cd "$SCRIPT_DIR/.." && pwd)/.venv/bin/python"
    echo "Starting menu bar indicator..."
    "$VENV" "$SCRIPT_DIR/menubar.py"
    ;;

  *)
    echo "Usage: $0 {install|uninstall|start|stop|restart|status|logs|errors|viewer|menubar}"
    exit 1
    ;;
esac

"""
OmniView - Menu bar indicator.

Shows capture daemon status in the macOS menu bar.
Monitors the running session and displays live stats.
Samples CPU/memory every 10 minutes and stores 24h of history.
"""

import json
import sqlite3
import subprocess
import time
from pathlib import Path

import rumps

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
SESSIONS_DIR = DATA_DIR / "sessions"
CTL_SCRIPT = Path(__file__).resolve().parent / "ctl.sh"
RESOURCE_LOG = DATA_DIR / "resource_history.jsonl"

RESOURCE_SAMPLE_INTERVAL = 600  # 10 minutes
RESOURCE_HISTORY_MAX_AGE = 86400  # 24 hours


def format_bytes(b):
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024:.0f} KB"
    if b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.1f} MB"
    return f"{b / (1024 * 1024 * 1024):.2f} GB"


def format_duration(seconds):
    if seconds < 60:
        return f"{int(seconds)}s"
    mins = int(seconds // 60)
    if mins < 60:
        return f"{mins}m"
    hrs = mins // 60
    mins = mins % 60
    return f"{hrs}h {mins}m"


def dir_size(path):
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            total += f.stat().st_size
    return total


def get_capture_pid():
    """Find the PID of the capture.py process."""
    result = subprocess.run(
        ["pgrep", "-f", "capture.py.*--fps"],
        capture_output=True, text=True
    )
    pids = result.stdout.strip().split("\n")
    return int(pids[0]) if pids and pids[0] else None


def sample_process_resources(pid):
    """Sample CPU and memory for a given PID over a few seconds."""
    if not pid:
        return None
    try:
        # Take 3 samples over 6 seconds for a stable CPU reading
        cpu_samples = []
        for _ in range(3):
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "%cpu,%mem,rss"],
                capture_output=True, text=True
            )
            lines = result.stdout.strip().split("\n")
            if len(lines) < 2:
                return None
            parts = lines[1].split()
            cpu_samples.append(float(parts[0]))
            mem_pct = float(parts[1])
            rss_kb = int(parts[2])
            time.sleep(2)
        return {
            "cpu_pct": round(sum(cpu_samples) / len(cpu_samples), 1),
            "mem_pct": round(mem_pct, 1),
            "rss_mb": round(rss_kb / 1024, 1),
        }
    except Exception:
        return None


def get_live_resources(pid):
    """Quick single-shot resource check for live display."""
    if not pid:
        return None
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "%cpu,%mem,rss"],
            capture_output=True, text=True
        )
        lines = result.stdout.strip().split("\n")
        if len(lines) < 2:
            return None
        parts = lines[1].split()
        return {
            "cpu_pct": float(parts[0]),
            "mem_pct": float(parts[1]),
            "rss_mb": round(int(parts[2]) / 1024, 1),
        }
    except Exception:
        return None


def store_resource_sample(sample):
    """Append a sample to the history file, pruning entries older than 24h."""
    sample["timestamp"] = time.time()

    # Append
    with open(RESOURCE_LOG, "a") as f:
        f.write(json.dumps(sample) + "\n")

    # Prune old entries
    cutoff = time.time() - RESOURCE_HISTORY_MAX_AGE
    if RESOURCE_LOG.exists():
        lines = RESOURCE_LOG.read_text().strip().split("\n")
        kept = []
        for line in lines:
            try:
                entry = json.loads(line)
                if entry.get("timestamp", 0) > cutoff:
                    kept.append(line)
            except json.JSONDecodeError:
                pass
        RESOURCE_LOG.write_text("\n".join(kept) + "\n" if kept else "")


def get_resource_summary():
    """Summarize last 24h of resource history."""
    if not RESOURCE_LOG.exists():
        return None
    try:
        lines = RESOURCE_LOG.read_text().strip().split("\n")
        if not lines or not lines[0]:
            return None
        entries = [json.loads(l) for l in lines if l.strip()]
        if not entries:
            return None
        cpus = [e["cpu_pct"] for e in entries]
        mems = [e["rss_mb"] for e in entries]
        return {
            "samples": len(entries),
            "hours": round((entries[-1]["timestamp"] - entries[0]["timestamp"]) / 3600, 1),
            "cpu_avg": round(sum(cpus) / len(cpus), 1),
            "cpu_max": round(max(cpus), 1),
            "mem_avg": round(sum(mems) / len(mems), 1),
            "mem_max": round(max(mems), 1),
        }
    except Exception:
        return None


class OmniViewApp(rumps.App):
    def __init__(self):
        super().__init__("OmniView", title="◉")

        # Current session section
        self.status_item = rumps.MenuItem("Status: checking...", callback=None)
        self.session_item = rumps.MenuItem("Session: -", callback=None)
        self.duration_item = rumps.MenuItem("Duration: -", callback=None)
        self.frames_item = rumps.MenuItem("Frames: -", callback=None)
        self.events_item = rumps.MenuItem("Events: -", callback=None)
        self.rate_item = rumps.MenuItem("Capture rate: -", callback=None)
        self.session_storage_item = rumps.MenuItem("Session size: -", callback=None)

        # Resources section
        self.cpu_item = rumps.MenuItem("CPU: -", callback=None)
        self.mem_item = rumps.MenuItem("Memory: -", callback=None)
        self.resource_history_item = rumps.MenuItem("24h avg: -", callback=None)

        # Overall stats section
        self.total_sessions_item = rumps.MenuItem("Total sessions: -", callback=None)
        self.total_storage_item = rumps.MenuItem("Total storage: -", callback=None)
        self.total_frames_item = rumps.MenuItem("Total frames: -", callback=None)

        self.menu = [
            self.status_item,
            None,
            "Current Session",
            self.session_item,
            self.duration_item,
            self.frames_item,
            self.events_item,
            self.rate_item,
            self.session_storage_item,
            None,
            "Resources",
            self.cpu_item,
            self.mem_item,
            self.resource_history_item,
            None,
            "All Data",
            self.total_sessions_item,
            self.total_frames_item,
            self.total_storage_item,
            None,
            rumps.MenuItem("Start Capture", callback=self.toggle_capture),
            rumps.MenuItem("Open Viewer", callback=self.open_viewer),
        ]

        self.capturing = False
        self.last_resource_sample = 0

        # Update display every 5 seconds
        self.timer = rumps.Timer(self.update_status, 5)
        self.timer.start()

        # Resource sampling every 10 minutes (runs in background via timer)
        self.resource_timer = rumps.Timer(self.sample_resources, RESOURCE_SAMPLE_INTERVAL)
        self.resource_timer.start()

    def _is_running(self):
        result = subprocess.run(
            ["launchctl", "list"],
            capture_output=True, text=True
        )
        return "com.omniview.capture" in result.stdout

    def _get_latest_session(self):
        if not SESSIONS_DIR.exists():
            return None
        sessions = sorted(SESSIONS_DIR.iterdir(), reverse=True)
        for s in sessions:
            if (s / "index.sqlite").exists():
                return s
        return None

    def _get_all_sessions(self):
        if not SESSIONS_DIR.exists():
            return []
        return [s for s in sorted(SESSIONS_DIR.iterdir()) if (s / "index.sqlite").exists()]

    def update_status(self, _):
        try:
            self._do_update()
        except Exception as e:
            self.status_item.title = f"Status: error ({e})"

    def _do_update(self):
        running = self._is_running()
        self.capturing = running
        self.title = "◉" if running else "○"
        self.menu["Start Capture"].title = "Stop Capture" if running else "Start Capture"

        # --- Live resources ---
        pid = get_capture_pid()
        if pid and running:
            res = get_live_resources(pid)
            if res:
                self.cpu_item.title = f"CPU: {res['cpu_pct']:.1f}%"
                self.mem_item.title = f"Memory: {res['rss_mb']:.0f} MB ({res['mem_pct']:.1f}%)"
            else:
                self.cpu_item.title = "CPU: -"
                self.mem_item.title = "Memory: -"
        else:
            self.cpu_item.title = "CPU: not running"
            self.mem_item.title = "Memory: not running"

        # --- 24h resource history ---
        summary = get_resource_summary()
        if summary and summary["samples"] > 0:
            self.resource_history_item.title = (
                f"24h: CPU avg {summary['cpu_avg']}% max {summary['cpu_max']}% | "
                f"Mem avg {summary['mem_avg']} MB max {summary['mem_max']} MB "
                f"({summary['samples']} samples, {summary['hours']}h)"
            )
        else:
            self.resource_history_item.title = "24h avg: collecting..."

        # --- Current session ---
        session_dir = self._get_latest_session()

        if not session_dir:
            self.status_item.title = "Status: no sessions"
            self.session_item.title = "Session: -"
            self.duration_item.title = "Duration: -"
            self.frames_item.title = "Frames: -"
            self.events_item.title = "Events: -"
            self.rate_item.title = "Capture rate: -"
            self.session_storage_item.title = "Session size: -"
        else:
            self.status_item.title = f"Status: {'capturing' if running else 'stopped'}"
            self.session_item.title = f"Session: {session_dir.name}"

            db = sqlite3.connect(str(session_dir / "index.sqlite"))
            frame_count = db.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
            event_count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            db.close()

            self.frames_item.title = f"Frames: {frame_count:,}"
            self.events_item.title = f"Events: {event_count:,}"

            meta_path = session_dir / "metadata.json"
            if meta_path.exists():
                with open(meta_path) as f:
                    meta = json.load(f)
                started = meta.get("started_at", 0)
                elapsed = time.time() - started
                self.duration_item.title = f"Duration: {format_duration(elapsed)}"
                if elapsed > 0 and frame_count > 0:
                    fpm = frame_count / (elapsed / 60)
                    self.rate_item.title = f"Capture rate: {fpm:.1f} frames/min"
                else:
                    self.rate_item.title = "Capture rate: -"
            else:
                self.duration_item.title = "Duration: ?"
                self.rate_item.title = "Capture rate: -"

            session_bytes = dir_size(session_dir)
            self.session_storage_item.title = f"Session size: {format_bytes(session_bytes)}"

        # --- All data ---
        all_sessions = self._get_all_sessions()
        self.total_sessions_item.title = f"Total sessions: {len(all_sessions)}"

        if all_sessions:
            total_bytes = dir_size(SESSIONS_DIR)
            self.total_storage_item.title = f"Total storage: {format_bytes(total_bytes)}"

            total_frames = 0
            for s in all_sessions:
                try:
                    db = sqlite3.connect(str(s / "index.sqlite"))
                    total_frames += db.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
                    db.close()
                except Exception:
                    pass
            self.total_frames_item.title = f"Total frames: {total_frames:,}"
        else:
            self.total_storage_item.title = "Total storage: 0"
            self.total_frames_item.title = "Total frames: 0"

    def sample_resources(self, _):
        """Called every 10 minutes. Samples CPU over 6 seconds and stores."""
        pid = get_capture_pid()
        if not pid:
            return
        sample = sample_process_resources(pid)
        if sample:
            store_resource_sample(sample)

    def toggle_capture(self, sender):
        if self.capturing:
            subprocess.run([str(CTL_SCRIPT), "stop"])
        else:
            subprocess.run([str(CTL_SCRIPT), "start"])
        self.update_status(None)

    def open_viewer(self, _):
        subprocess.Popen([str(CTL_SCRIPT), "viewer"])
        time.sleep(1.5)
        subprocess.run(["open", "http://localhost:5050"])


if __name__ == "__main__":
    OmniViewApp().run()

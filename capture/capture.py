"""
OmniView - Screen capture with delta detection and input event logging.

Captures screen frames only when visual changes are detected.
Logs input events (clicks, keypresses, scrolls) with timestamps.
Stores everything in a structured session directory with SQLite index.
"""

import argparse
import json
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image
from pynput import keyboard, mouse


class ScreenCapture:
    def __init__(self, output_dir, fps=1, quality=85, scale=0.5,
                 change_threshold=0.001, thumbnail_size=(128, 128)):
        self.fps = fps
        self.interval = 1.0 / fps
        self.quality = quality
        self.scale = scale
        self.change_threshold = change_threshold
        self.thumbnail_size = thumbnail_size

        # Session setup
        self.session_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.session_dir = Path(output_dir) / "sessions" / self.session_id
        self.frames_dir = self.session_dir / "frames"
        self.frames_dir.mkdir(parents=True, exist_ok=True)

        # State
        self.prev_thumbnail = None
        self.frame_count = 0
        self.event_count = 0
        self.last_stored_time = None
        self.running = False
        self.start_time = None

        # SQLite index (check_same_thread=False because pynput callbacks come from other threads)
        self.db = sqlite3.connect(str(self.session_dir / "index.sqlite"), check_same_thread=False)
        self._init_db()

        # Events file (append-only JSONL)
        self.events_file = open(self.session_dir / "events.jsonl", "a")
        self.events_lock = threading.Lock()

    def _init_db(self):
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS frames (
                id INTEGER PRIMARY KEY,
                timestamp REAL,
                seconds_since_last REAL,
                filename TEXT,
                change_pct REAL,
                change_bbox TEXT
            )
        """)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL,
                type TEXT,
                x REAL,
                y REAL,
                metadata TEXT
            )
        """)
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_frames_ts ON frames(timestamp)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(timestamp)")
        self.db.commit()

    def _to_thumbnail(self, img):
        return img.resize(self.thumbnail_size, Image.NEAREST).convert('L')

    def _compute_change(self, thumb1, thumb2):
        """Fraction of pixels that changed significantly (>10 intensity levels).
        This catches small localized changes like text input, not just large
        screen transitions. A few characters typed in a text field may only
        change 30-80 pixels on a 128x128 thumbnail, which the old mean-diff
        metric would average away to near zero."""
        arr1 = np.array(thumb1, dtype=np.float32)
        arr2 = np.array(thumb2, dtype=np.float32)
        significant = np.abs(arr1 - arr2) > 10
        return float(np.mean(significant))

    def _compute_change_bbox(self, thumb1, thumb2):
        """Bounding box of changed region, normalized to 0-1."""
        arr1 = np.array(thumb1, dtype=np.float32)
        arr2 = np.array(thumb2, dtype=np.float32)
        diff = np.abs(arr1 - arr2) > 10
        rows = np.any(diff, axis=1)
        cols = np.any(diff, axis=0)
        if not np.any(rows):
            return None
        rmin, rmax = int(np.where(rows)[0][0]), int(np.where(rows)[0][-1])
        cmin, cmax = int(np.where(cols)[0][0]), int(np.where(cols)[0][-1])
        h, w = arr1.shape
        return [round(cmin / w, 4), round(rmin / h, 4),
                round(cmax / w, 4), round(rmax / h, 4)]

    def _log_event(self, event_type, x=None, y=None, metadata=None):
        ts = time.time()
        event = {
            "timestamp": ts,
            "type": event_type,
            "x": x,
            "y": y,
            "metadata": metadata or {}
        }
        try:
            with self.events_lock:
                self.events_file.write(json.dumps(event) + "\n")
                self.events_file.flush()
                self.db.execute(
                    "INSERT INTO events (timestamp, type, x, y, metadata) VALUES (?, ?, ?, ?, ?)",
                    (ts, event_type, x, y, json.dumps(metadata or {}))
                )
                self.db.commit()
                self.event_count += 1
        except Exception as e:
            print(f"  [event error] {e}")

    def _start_input_listeners(self):
        mouse_ctrl = mouse.Controller()

        # --- Scroll debouncing ---
        # Accumulate scroll deltas, flush as one event after SCROLL_QUIET_MS of no scrolls
        SCROLL_QUIET_MS = 0.2  # 200ms
        scroll_state = {
            "active": False,
            "start_time": 0,
            "last_time": 0,
            "x": 0, "y": 0,
            "total_dx": 0, "total_dy": 0,
            "tick_count": 0,
            "timer": None,
        }

        def flush_scroll():
            s = scroll_state
            if not s["active"]:
                return
            self._log_event("scroll", s["x"], s["y"], {
                "dx": s["total_dx"],
                "dy": s["total_dy"],
                "duration": round(s["last_time"] - s["start_time"], 3),
                "ticks": s["tick_count"],
            })
            s["active"] = False
            s["total_dx"] = 0
            s["total_dy"] = 0
            s["tick_count"] = 0

        def on_scroll(x, y, dx, dy):
            s = scroll_state
            now = time.time()
            if s["timer"]:
                s["timer"].cancel()
            if not s["active"]:
                s["active"] = True
                s["start_time"] = now
                s["x"] = float(x)
                s["y"] = float(y)
            s["last_time"] = now
            s["total_dx"] += dx
            s["total_dy"] += dy
            s["tick_count"] += 1
            # Flush after quiet period
            s["timer"] = threading.Timer(SCROLL_QUIET_MS, flush_scroll)
            s["timer"].daemon = True
            s["timer"].start()

        # --- Text input batching ---
        # Collapse rapid char keypresses into a single text_input event.
        # Fires after TEXT_QUIET_MS of no char keys.
        TEXT_QUIET_MS = 0.5  # 500ms — end of a typing/dictation burst
        text_state = {
            "active": False,
            "start_time": 0,
            "last_time": 0,
            "x": 0, "y": 0,
            "char_count": 0,
            "timer": None,
        }

        def flush_text():
            t = text_state
            if not t["active"]:
                return
            self._log_event("text_input", t["x"], t["y"], {
                "char_count": t["char_count"],
                "duration": round(t["last_time"] - t["start_time"], 3),
            })
            t["active"] = False
            t["char_count"] = 0

        # --- Key classification ---
        MODIFIER_KEYS = {"shift", "shift_l", "shift_r", "ctrl", "ctrl_l", "ctrl_r",
                         "alt", "alt_l", "alt_r", "cmd", "cmd_l", "cmd_r"}
        held_modifiers = set()

        def get_cursor():
            try:
                pos = mouse_ctrl.position
                return float(pos[0]), float(pos[1])
            except Exception:
                return None, None

        def on_press(key):
            mx, my = get_cursor()

            # Track modifier state
            if hasattr(key, "name") and key.name and key.name.lower() in MODIFIER_KEYS:
                held_modifiers.add(key.name.lower())
                return  # Don't log modifier press alone

            # If modifiers are held + a non-modifier key = hotkey
            if held_modifiers:
                key_name = key.name if hasattr(key, "name") and key.name else "char"
                mods = sorted(held_modifiers)
                self._log_event("hotkey", mx, my, {
                    "modifiers": mods,
                    "key": key_name,
                    "combo": "+".join(mods) + "+" + key_name,
                })
                return

            # Special keys logged individually
            if hasattr(key, "name") and key.name:
                name = key.name.lower()
                # These are intentional distinct actions
                if name in ("enter", "return", "backspace", "delete", "tab", "escape",
                            "up", "down", "left", "right", "home", "end",
                            "page_up", "page_down"):
                    # Flush any pending text burst first
                    if text_state["active"]:
                        if text_state["timer"]:
                            text_state["timer"].cancel()
                        flush_text()
                    self._log_event("key", mx, my, {"key": name})
                    return
                # Function keys
                if name.startswith("f") and name[1:].isdigit():
                    if text_state["active"]:
                        if text_state["timer"]:
                            text_state["timer"].cancel()
                        flush_text()
                    self._log_event("key", mx, my, {"key": name})
                    return

            # Regular character → accumulate into text burst
            t = text_state
            now = time.time()
            if t["timer"]:
                t["timer"].cancel()
            if not t["active"]:
                t["active"] = True
                t["start_time"] = now
                t["x"] = mx
                t["y"] = my
            t["last_time"] = now
            t["char_count"] += 1
            t["timer"] = threading.Timer(TEXT_QUIET_MS, flush_text)
            t["timer"].daemon = True
            t["timer"].start()

        def on_release(key):
            if hasattr(key, "name") and key.name and key.name.lower() in MODIFIER_KEYS:
                held_modifiers.discard(key.name.lower())

        # --- Click (unchanged) ---
        def on_click(x, y, button, pressed):
            if pressed:
                self._log_event("click", float(x), float(y),
                                {"button": button.name})

        # Store flush functions for clean shutdown
        def flush_all():
            if text_state["timer"]:
                text_state["timer"].cancel()
            flush_text()
            if scroll_state["timer"]:
                scroll_state["timer"].cancel()
            flush_scroll()
        self._flush_pending = flush_all

        self.mouse_listener = mouse.Listener(
            on_click=on_click, on_scroll=on_scroll
        )
        self.keyboard_listener = keyboard.Listener(
            on_press=on_press, on_release=on_release
        )
        self.mouse_listener.start()
        self.keyboard_listener.start()

    def _grab_screen(self, tmp_path):
        """Capture screen with cursor using macOS screencapture."""
        subprocess.run(
            ["screencapture", "-C", "-x", "-t", "png", tmp_path],
            capture_output=True, check=True,
        )
        return Image.open(tmp_path).convert("RGB")

    def run(self):
        self.running = True
        self.start_time = time.time()
        self._start_input_listeners()

        # Take a single capture to detect native resolution
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp_path = tmp.name
        tmp.close()
        first_img = self._grab_screen(tmp_path)
        native_w, native_h = first_img.size
        cap_w = int(native_w * self.scale)
        cap_h = int(native_h * self.scale)

        # Save metadata
        meta = {
            "session_id": self.session_id,
            "fps": self.fps,
            "scale": self.scale,
            "quality": self.quality,
            "change_threshold": self.change_threshold,
            "thumbnail_size": list(self.thumbnail_size),
            "monitor": {"width": native_w, "height": native_h},
            "capture_resolution": {"width": cap_w, "height": cap_h},
            "started_at": time.time(),
        }
        with open(self.session_dir / "metadata.json", "w") as f:
            json.dump(meta, f, indent=2)

        print(f"Session:    {self.session_dir}")
        print(f"Native:     {native_w}x{native_h}")
        print(f"Capture at: {cap_w}x{cap_h}")
        print(f"FPS: {self.fps} | Quality: {self.quality} | Threshold: {self.change_threshold}")
        print(f"Cursor:     included")
        print(f"\nPress Ctrl+C to stop\n")

        try:
            while self.running:
                loop_start = time.time()

                # Grab screen (includes cursor)
                img = self._grab_screen(tmp_path)
                img_scaled = img.resize((cap_w, cap_h), Image.LANCZOS)

                # Thumbnail for delta comparison
                thumbnail = self._to_thumbnail(img_scaled)

                # Check if frame changed
                should_store = False
                change_pct = 0.0
                change_bbox = None

                if self.prev_thumbnail is None:
                    should_store = True
                else:
                    change_pct = self._compute_change(self.prev_thumbnail, thumbnail)
                    if change_pct > self.change_threshold:
                        should_store = True
                        change_bbox = self._compute_change_bbox(
                            self.prev_thumbnail, thumbnail
                        )

                if should_store:
                    self.frame_count += 1
                    ts = time.time()
                    gap = ts - self.last_stored_time if self.last_stored_time else 0.0

                    filename = f"{self.frame_count:06d}_{int(ts * 1000)}.jpg"
                    img_scaled.save(
                        self.frames_dir / filename,
                        "JPEG", quality=self.quality
                    )

                    self.db.execute(
                        "INSERT INTO frames (id, timestamp, seconds_since_last, filename, change_pct, change_bbox) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (self.frame_count, ts, gap, filename,
                         change_pct, json.dumps(change_bbox))
                    )
                    self.db.commit()

                    self.last_stored_time = ts
                    self.prev_thumbnail = thumbnail

                    elapsed_total = ts - self.start_time
                    bbox_str = f"[{change_bbox[0]:.2f},{change_bbox[1]:.2f},{change_bbox[2]:.2f},{change_bbox[3]:.2f}]" if change_bbox else "full"
                    print(
                        f"  Frame {self.frame_count:>4d} | "
                        f"gap {gap:>6.1f}s | "
                        f"change {change_pct:.4f} | "
                        f"bbox {bbox_str} | "
                        f"events {self.event_count} | "
                        f"elapsed {elapsed_total:.0f}s"
                    )

                # Maintain target FPS
                elapsed = time.time() - loop_start
                sleep_time = max(0, self.interval - elapsed)
                time.sleep(sleep_time)

        except KeyboardInterrupt:
            pass

        # Clean up temp file
        try:
            Path(tmp_path).unlink()
        except OSError:
            pass

        self.stop()

    def stop(self):
        print(f"\nStopping...")
        self.running = False

        # Flush any pending debounced events
        if hasattr(self, '_flush_pending'):
            self._flush_pending()

        try:
            self.mouse_listener.stop()
        except Exception:
            pass
        try:
            self.keyboard_listener.stop()
        except Exception:
            pass

        # Update metadata with final stats
        meta_path = self.session_dir / "metadata.json"
        with open(meta_path) as f:
            meta = json.load(f)
        meta["ended_at"] = time.time()
        meta["duration_seconds"] = meta["ended_at"] - meta["started_at"]
        meta["total_frames"] = self.frame_count
        meta["total_events"] = self.event_count
        with open(meta_path, "w") as f:
            json.dump(meta, f, indent=2)

        self.events_file.close()
        self.db.close()

        print(f"Session saved: {self.session_dir}")
        print(f"  Frames: {self.frame_count}")
        print(f"  Events: {self.event_count}")
        print(f"  Duration: {meta['duration_seconds']:.1f}s")


def main():
    parser = argparse.ArgumentParser(description="OmniView screen capture")
    parser.add_argument("--fps", type=float, default=1.0,
                        help="Capture rate in frames per second (default: 1)")
    parser.add_argument("--scale", type=float, default=0.5,
                        help="Scale factor for captured frames (default: 0.5)")
    parser.add_argument("--quality", type=int, default=85,
                        help="JPEG quality 1-100 (default: 85)")
    parser.add_argument("--threshold", type=float, default=0.001,
                        help="Change threshold - fraction of pixels that changed significantly (default: 0.001)")
    project_root = Path(__file__).resolve().parent.parent
    parser.add_argument("--output", type=str, default=str(project_root / "data"),
                        help="Output directory (default: <project>/data)")
    args = parser.parse_args()

    capture = ScreenCapture(
        output_dir=args.output,
        fps=args.fps,
        quality=args.quality,
        scale=args.scale,
        change_threshold=args.threshold,
    )

    # Handle SIGINT gracefully
    def sigint_handler(sig, frame):
        capture.running = False
    signal.signal(signal.SIGINT, sigint_handler)

    capture.run()


if __name__ == "__main__":
    main()

"""
OmniView - Session viewer.

Web-based viewer for captured sessions. Shows frames on a timeline
with input event overlays. Allows playback and scrubbing.
"""

import json
import sqlite3
from pathlib import Path

from flask import Flask, jsonify, render_template, send_from_directory, abort

app = Flask(__name__)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data" / "sessions"


def get_sessions():
    """List all sessions with metadata."""
    sessions = []
    if not DATA_DIR.exists():
        return sessions
    for session_dir in sorted(DATA_DIR.iterdir(), reverse=True):
        meta_path = session_dir / "metadata.json"
        if meta_path.exists():
            with open(meta_path) as f:
                meta = json.load(f)
            meta["path"] = session_dir.name
            sessions.append(meta)
    return sessions


def get_db(session_id):
    db_path = DATA_DIR / session_id / "index.sqlite"
    if not db_path.exists():
        abort(404)
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    return db


@app.route("/")
def index():
    sessions = get_sessions()
    return render_template("viewer.html", sessions=sessions)


@app.route("/api/sessions")
def api_sessions():
    return jsonify(get_sessions())


@app.route("/api/session/<session_id>/frames")
def api_frames(session_id):
    db = get_db(session_id)
    rows = db.execute(
        "SELECT id, timestamp, seconds_since_last, filename, change_pct, change_bbox "
        "FROM frames ORDER BY id"
    ).fetchall()
    db.close()
    frames = []
    for r in rows:
        frames.append({
            "id": r["id"],
            "timestamp": r["timestamp"],
            "gap": r["seconds_since_last"],
            "filename": r["filename"],
            "change_pct": r["change_pct"],
            "change_bbox": json.loads(r["change_bbox"]) if r["change_bbox"] else None,
        })
    return jsonify(frames)


@app.route("/api/session/<session_id>/events")
def api_events(session_id):
    db = get_db(session_id)
    rows = db.execute(
        "SELECT id, timestamp, type, x, y, metadata FROM events ORDER BY id"
    ).fetchall()
    db.close()
    events = []
    for r in rows:
        events.append({
            "id": r["id"],
            "timestamp": r["timestamp"],
            "type": r["type"],
            "x": r["x"],
            "y": r["y"],
            "metadata": json.loads(r["metadata"]) if r["metadata"] else {},
        })
    return jsonify(events)


@app.route("/frames/<session_id>/<filename>")
def serve_frame(session_id, filename):
    frames_dir = DATA_DIR / session_id / "frames"
    if not frames_dir.exists():
        abort(404)
    return send_from_directory(str(frames_dir), filename)


if __name__ == "__main__":
    app.run(debug=True, port=5050)

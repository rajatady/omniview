# OmniView

**Predicting human screen behavior from visual observation alone.**

A research project exploring whether a model can learn to predict *what a person will do next* on their computer — purely by watching their screen. No task instructions, no keyboard/mouse input, no metadata. Just frames.

**Status: Pre-research / Data collection phase**

## The idea

If someone watched your screen for a week — no audio, no inputs, nothing but the visual stream — they'd start anticipating your moves. They'd know you're about to switch to the terminal after seeing an error. They'd know which tab you'll click. They'd feel the rhythm of your workflow.

They built a model of *you* entirely from visual observation.

OmniView asks: can a neural network do the same?

The prediction targets are:
- **When** — how many seconds until the next user action
- **Where** — which region of the screen
- **What type** — click, text input, scroll, app switch

The model receives only screen frames as input. The temporal gaps (periods where nothing changes) carry as much information as the visual changes themselves — a 30-second pause after opening a dense paper means something different than a 30-second pause on Twitter.

## Why this is interesting

To predict what happens next on your screen without any knowledge of your goals, the model must implicitly learn:
- Your workflow patterns and habits
- Your decision-making rhythms
- The semantic meaning of what's on screen (not just pixels)
- The relationship between visual context and human response time

The screen is a complete, high-bandwidth recording of your cognitive life — and the data is sitting right there, free.

## What exists (and what doesn't)

Adjacent research threads exist but none occupy this exact intersection:

| Dimension | Existing work | OmniView |
|-----------|--------------|----------|
| Input modality | UI metadata, accessibility trees, click logs | Raw screen frames only |
| Task conditioning | Always conditioned on a goal/instruction | Unconditional / goal-agnostic |
| Person specificity | Pooled across users | N=1 idiographic model |
| Prediction target | Usually WHERE or WHAT only | Joint WHEN + WHERE + WHAT |
| Temporal prediction | Almost never predicted | Core prediction target |

The closest work is Stanford's [Human Screenome Project](https://screenomics.stanford.edu/), which captured 400M+ screenshots from 600+ participants. Their 2023 position paper explicitly called for person-specific predictive AI on screenome data — but never built it.

GUI agent research (CogAgent, SeeClick, ShowUI, Claude Computer Use) solves a different problem: *"what to do to accomplish X"* rather than *"what will this person do next."*

Egocentric action anticipation (Ego4D) has the right framing — observe and predict — but operates in the physical world, not on screens.

## Current status

### Data capture pipeline (complete)

A macOS daemon that continuously records the screen with delta detection:
- Captures at 1fps using `screencapture` (includes cursor)
- Only stores frames when the screen actually changes (pixel-level delta detection)
- Logs input events (clicks, scrolls, text input bursts, hotkeys) as training labels
- Events are debounced and semantically batched (e.g., rapid keypresses from dictation tools collapse into a single "text_input" event)
- Structured storage: JPEG frames + SQLite index + JSONL event log
- Menu bar indicator showing live capture stats and resource usage
- Web-based session viewer with timestamp-aware playback

**Storage:** ~1.5-2 GB/day during active use.

### Model (not started)

Architecture and training approach TBD. The data capture phase needs to run for at least a few days to accumulate enough temporal patterns.

## Project structure

```
omniview/
  capture/          # Data capture pipeline
    capture.py      # Screen capture daemon with delta detection
    viewer.py       # Web-based session viewer (Flask)
    menubar.py      # macOS menu bar status indicator
    ctl.sh          # Daemon control (start/stop/status/install)
    OmniView.app/   # macOS app wrapper for permissions
    templates/
      viewer.html   # Viewer frontend
  models/           # Model training (TBD)
  data/             # Captured sessions (gitignored)
```

## Setup

Requires macOS and Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Install and start the capture daemon
./capture/ctl.sh install
./capture/ctl.sh start

# Launch the menu bar indicator
./capture/ctl.sh menubar

# View captured sessions
./capture/ctl.sh viewer
```

You'll need to grant Screen Recording and Accessibility permissions to `OmniView.app` in System Settings.

## Author

**Kumar Divya Rajat**

## License

TBD

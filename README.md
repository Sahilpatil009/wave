# Gesture Mouse

Control your cursor with hand gestures through your webcam.
Python 3 + OpenCV + MediaPipe Hands. Runs on **Windows** (primary) and macOS.

## Setup (Windows)

1. Install **Python 3.9 - 3.12** (not 3.13+) from python.org. Tick "Add Python to PATH".
2. Open PowerShell in this folder and run:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python gesture_mouse.py
```

If PowerShell blocks the activate script, run
`Set-ExecutionPolicy -Scope Process Bypass` once, then try again.

3. Allow camera access: Settings -> Privacy & security -> Camera ->
   turn on "Let desktop apps access your camera".

## Setup (macOS)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python gesture_mouse.py
```

Grant your terminal (Terminal / iTerm / VS Code) these permissions in
System Settings -> Privacy & Security: **Camera** and **Accessibility**.
Then restart the terminal.

## Gestures

| Gesture | Action |
|---|---|
| Index finger up, move hand | Move cursor |
| Quick pinch (thumb + index) | Left click |
| Pinch and hold (~0.4 s), move, release | Click and drag |
| Pinch thumb + middle finger | Right click |
| Index + middle up, move hand up/down | Scroll |
| Closed fist, hold ~0.7 s | Pause / resume tracking |

Press **Q** in the preview window to quit.

## Tips

- The blue rectangle in the preview is the area that maps to your whole screen.
  Keep your hand inside it. Resize it with `ACTIVE_AREA_WIDTH/HEIGHT` in the config.
- Good, even lighting makes tracking much steadier. Sit about an arm's length away.
- Clicks drifting? Set `CURSOR_LANDMARK = 5` (index knuckle) in the config.
- Pinch too sensitive or too hard to trigger? Set `SHOW_DEBUG_RATIOS = True` and
  adjust `PINCH_ON_RATIO` / `PINCH_OFF_RATIO`.
- Scroll too fast or slow? Change `SCROLL_SPEED`. Wrong way? `SCROLL_INVERT = True`.
- Cursor jittery? Lower `SMOOTH_MIN_ALPHA`. Laggy? Raise it.

All settings live in the `CONFIG` section at the top of `gesture_mouse.py`.

## Safety

If the cursor ever misbehaves, press **Q** in the preview window, or make a fist
and hold it to pause tracking.

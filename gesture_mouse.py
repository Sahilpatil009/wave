#!/usr/bin/env python3
"""
Hand Gesture Mouse
==================
Control your cursor with hand gestures through your webcam.

Stack: Python 3, OpenCV (camera + preview), MediaPipe Hands (tracking),
       pyautogui (mouse on Windows/Linux), Quartz (mouse on macOS).

Gestures
--------
  Index finger up, move hand ........ move cursor
  Quick pinch (thumb + index) ....... left click
  Pinch and hold (thumb + index) .... click-and-drag, release to drop
  Pinch (thumb + middle) ............ right click
  Two fingers up (index + middle),
    move hand up / down ............. scroll
  Closed fist (hold ~0.7 s) ......... pause / resume tracking

Press Q in the preview window to quit.
"""

import math
import sys
import time

IS_MAC = sys.platform == "darwin"
IS_WINDOWS = sys.platform.startswith("win")

# On Windows, make the process DPI-aware BEFORE touching screen sizes,
# otherwise the cursor mapping is off on scaled (125% / 150%) displays.
if IS_WINDOWS:
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import cv2
import mediapipe as mp
import pyautogui

if IS_MAC:
    import Quartz  # provided by pyobjc-framework-Quartz


# =============================================================================
# CONFIG  -- tweak these to taste
# =============================================================================

# --- Camera ------------------------------------------------------------------
CAMERA_INDEX = 0            # 0 = built-in webcam; try 1 if you have an external one
FRAME_WIDTH = 640           # lower resolution = faster tracking
FRAME_HEIGHT = 480
MIRROR_CAMERA = True        # mirror the image so movement feels natural

# --- Cursor mapping ----------------------------------------------------------
# The "active area" is the part of the camera frame that maps to the WHOLE
# screen. A smaller area = less arm movement needed.
ACTIVE_AREA_WIDTH = 0.55    # fraction of frame width   (0.3 - 1.0)
ACTIVE_AREA_HEIGHT = 0.50   # fraction of frame height  (0.3 - 1.0)
ACTIVE_AREA_CENTER_X = 0.50 # centre of the area, 0 = left edge, 1 = right edge
ACTIVE_AREA_CENTER_Y = 0.45 # slightly above middle is comfortable for the arm
SENSITIVITY = 1.0           # >1 = cursor moves faster / less reach, <1 = slower, finer
CURSOR_LANDMARK = 8         # 8 = index fingertip. If clicks drift, try 5 (index knuckle)

# --- Smoothing ---------------------------------------------------------------
# Speed-adaptive exponential smoothing: slow hand = heavy smoothing (no jitter),
# fast hand = light smoothing (no lag). Alpha 1.0 = no smoothing at all.
SMOOTH_MIN_ALPHA = 0.10     # smoothing when the hand is nearly still (lower = smoother)
SMOOTH_MAX_ALPHA = 0.70     # smoothing when the hand moves fast
SMOOTH_FULL_SPEED_PX = 250  # pixel jump at which MAX alpha is used
DEADZONE_PX = 3             # ignore cursor changes smaller than this

# --- Pinch detection ---------------------------------------------------------
# Distances are divided by hand size (wrist -> middle knuckle), so they work at
# any distance from the camera. Typical: touching ~0.1, open hand ~0.8+
PINCH_ON_RATIO = 0.25       # pinch STARTS when distance drops below this
PINCH_OFF_RATIO = 0.40      # pinch ENDS when distance rises above this (hysteresis)

# --- Timing ------------------------------------------------------------------
DRAG_HOLD_SECONDS = 0.40    # pinch held longer than this becomes click-and-drag
CLICK_COOLDOWN_SECONDS = 0.30  # minimum gap between clicks (prevents double fire)
FIST_HOLD_SECONDS = 0.70    # hold a fist this long to pause / resume
HAND_LOST_GRACE_SECONDS = 0.30  # hand missing this long -> release any drag

# --- Scrolling ---------------------------------------------------------------
# macOS uses pixels; Windows uses wheel units (120 units = one notch).
SCROLL_SPEED = 2500 if IS_MAC else 1500  # scroll amount for a full frame-height of hand travel
SCROLL_DEADZONE = 0.004     # ignore hand wobble smaller than this (fraction of frame height)
SCROLL_INVERT = False       # True flips the scroll direction

# --- Finger detection --------------------------------------------------------
FINGER_EXTENDED_RATIO = 1.15  # tip-to-wrist must exceed (pip-to-wrist * this) to count as "up"

# --- Preview window ----------------------------------------------------------
WINDOW_NAME = "Gesture Mouse  (press Q to quit)"
SHOW_DEBUG_RATIOS = False   # True shows live pinch ratios, handy for tuning PINCH_* values


# =============================================================================
# Landmark indices (MediaPipe Hands)
# =============================================================================
WRIST = 0
THUMB_TIP = 4
INDEX_TIP, INDEX_PIP = 8, 6
MIDDLE_TIP, MIDDLE_PIP, MIDDLE_MCP = 12, 10, 9
RING_TIP, RING_PIP = 16, 14
PINKY_TIP, PINKY_PIP = 20, 18


# =============================================================================
# Helpers
# =============================================================================
def distance(point_a, point_b):
    return math.hypot(point_a[0] - point_b[0], point_a[1] - point_b[1])


def clamp(value, low, high):
    return max(low, min(high, value))


def is_finger_extended(points, tip_index, pip_index):
    """A finger is 'up' if its tip is clearly farther from the wrist than its middle joint.
    Works for any hand orientation (not just upright)."""
    tip_to_wrist = distance(points[WRIST], points[tip_index])
    pip_to_wrist = distance(points[WRIST], points[pip_index])
    return tip_to_wrist > pip_to_wrist * FINGER_EXTENDED_RATIO


def map_to_screen(pixel_x, pixel_y, frame_width, frame_height, screen_width, screen_height):
    """Map the comfortable active area of the camera frame onto the full screen."""
    area_width = ACTIVE_AREA_WIDTH / SENSITIVITY
    area_height = ACTIVE_AREA_HEIGHT / SENSITIVITY
    normalized_x = (pixel_x / frame_width - ACTIVE_AREA_CENTER_X) / area_width + 0.5
    normalized_y = (pixel_y / frame_height - ACTIVE_AREA_CENTER_Y) / area_height + 0.5
    normalized_x = clamp(normalized_x, 0.0, 1.0)
    normalized_y = clamp(normalized_y, 0.0, 1.0)
    return normalized_x * (screen_width - 1), normalized_y * (screen_height - 1)


# =============================================================================
# Cursor smoothing
# =============================================================================
class CursorSmoother:
    """Speed-adaptive exponential moving average with a small dead zone."""

    def __init__(self):
        self.smoothed_x = None
        self.smoothed_y = None

    def reset(self):
        self.smoothed_x = None
        self.smoothed_y = None

    def update(self, target_x, target_y):
        if self.smoothed_x is None:
            self.smoothed_x, self.smoothed_y = target_x, target_y
            return self.smoothed_x, self.smoothed_y

        jump = math.hypot(target_x - self.smoothed_x, target_y - self.smoothed_y)
        if jump < DEADZONE_PX:
            return self.smoothed_x, self.smoothed_y

        speed_factor = min(jump / SMOOTH_FULL_SPEED_PX, 1.0)
        alpha = SMOOTH_MIN_ALPHA + (SMOOTH_MAX_ALPHA - SMOOTH_MIN_ALPHA) * speed_factor
        self.smoothed_x += alpha * (target_x - self.smoothed_x)
        self.smoothed_y += alpha * (target_y - self.smoothed_y)
        return self.smoothed_x, self.smoothed_y


# =============================================================================
# Mouse backend (Quartz on macOS, pyautogui elsewhere)
# =============================================================================
class MouseController:
    def __init__(self):
        self.left_held = False

    # -- macOS helpers --
    @staticmethod
    def _mac_post(event_type, x, y, button=None):
        if button is None:
            button = Quartz.kCGMouseButtonLeft
        event = Quartz.CGEventCreateMouseEvent(None, event_type, (x, y), button)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    # -- public API --
    def move(self, x, y):
        if IS_MAC:
            # While the button is held, macOS needs "dragged" events for a real drag.
            event_type = (
                Quartz.kCGEventLeftMouseDragged if self.left_held else Quartz.kCGEventMouseMoved
            )
            self._mac_post(event_type, x, y)
        else:
            pyautogui.moveTo(x, y, _pause=False)

    def left_down(self, x, y):
        if IS_MAC:
            self._mac_post(Quartz.kCGEventLeftMouseDown, x, y)
        else:
            pyautogui.mouseDown(button="left", _pause=False)
        self.left_held = True

    def left_up(self, x, y):
        if IS_MAC:
            self._mac_post(Quartz.kCGEventLeftMouseUp, x, y)
        else:
            pyautogui.mouseUp(button="left", _pause=False)
        self.left_held = False

    def left_click(self, x, y):
        if IS_MAC:
            self._mac_post(Quartz.kCGEventLeftMouseDown, x, y)
            time.sleep(0.02)
            self._mac_post(Quartz.kCGEventLeftMouseUp, x, y)
        else:
            pyautogui.click(button="left", _pause=False)

    def right_click(self, x, y):
        if IS_MAC:
            right = Quartz.kCGMouseButtonRight
            self._mac_post(Quartz.kCGEventRightMouseDown, x, y, right)
            time.sleep(0.02)
            self._mac_post(Quartz.kCGEventRightMouseUp, x, y, right)
        else:
            pyautogui.click(button="right", _pause=False)

    def scroll(self, amount):
        amount = int(amount)
        if amount == 0:
            return
        if IS_MAC:
            event = Quartz.CGEventCreateScrollWheelEvent(
                None, Quartz.kCGScrollEventUnitPixel, 1, amount
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        else:
            pyautogui.scroll(amount, _pause=False)


# =============================================================================
# Main application
# =============================================================================
class GestureMouseApp:
    def __init__(self):
        pyautogui.FAILSAFE = False  # cursor reaches screen corners; Q is the exit
        pyautogui.PAUSE = 0

        self.screen_width, self.screen_height = pyautogui.size()
        self.mouse = MouseController()
        self.smoother = CursorSmoother()

        self.paused = False
        self.fist_start_time = None
        self.fist_already_toggled = False

        self.pinch_mode = None          # None | "left" | "right"
        self.pinch_start_time = 0.0
        self.drag_active = False
        self.last_click_time = 0.0

        self.previous_scroll_y = None
        self.scroll_accumulator = 0.0

        self.last_hand_seen_time = time.time()
        self.debug_text = ""

    # ---- small utilities -----------------------------------------------------
    def current_cursor(self):
        if self.smoother.smoothed_x is None:
            position = pyautogui.position()
            return position[0], position[1]
        return self.smoother.smoothed_x, self.smoother.smoothed_y

    def move_cursor(self, points, frame_width, frame_height):
        pixel_x, pixel_y = points[CURSOR_LANDMARK]
        target_x, target_y = map_to_screen(
            pixel_x, pixel_y, frame_width, frame_height, self.screen_width, self.screen_height
        )
        cursor_x, cursor_y = self.smoother.update(target_x, target_y)
        self.mouse.move(cursor_x, cursor_y)

    def can_click(self, now):
        return (now - self.last_click_time) >= CLICK_COOLDOWN_SECONDS

    def release_all(self):
        """Safely drop any held button and reset transient state."""
        if self.drag_active or self.mouse.left_held:
            cursor_x, cursor_y = self.current_cursor()
            self.mouse.left_up(cursor_x, cursor_y)
        self.drag_active = False
        self.pinch_mode = None
        self.previous_scroll_y = None
        self.scroll_accumulator = 0.0

    def toggle_pause(self):
        self.paused = not self.paused
        self.release_all()
        self.smoother.reset()

    # ---- pinch state machine -------------------------------------------------
    def update_pinch_state(self, left_ratio, right_ratio, now):
        if self.pinch_mode is None:
            if min(left_ratio, right_ratio) < PINCH_ON_RATIO:
                self.pinch_mode = "left" if left_ratio <= right_ratio else "right"
                self.pinch_start_time = now
                self.drag_active = False
                if self.pinch_mode == "right" and self.can_click(now):
                    cursor_x, cursor_y = self.current_cursor()
                    self.mouse.right_click(cursor_x, cursor_y)
                    self.last_click_time = now

        elif self.pinch_mode == "left" and left_ratio > PINCH_OFF_RATIO:
            cursor_x, cursor_y = self.current_cursor()
            if self.drag_active:
                self.mouse.left_up(cursor_x, cursor_y)      # drop
            elif self.can_click(now):
                self.mouse.left_click(cursor_x, cursor_y)   # quick pinch = click
                self.last_click_time = now
            self.drag_active = False
            self.pinch_mode = None

        elif self.pinch_mode == "right" and right_ratio > PINCH_OFF_RATIO:
            self.pinch_mode = None

    # ---- scrolling -----------------------------------------------------------
    def update_scroll(self, points, frame_height):
        current_y = (points[INDEX_TIP][1] + points[MIDDLE_TIP][1]) / 2.0
        if self.previous_scroll_y is not None:
            moved_up = (self.previous_scroll_y - current_y) / frame_height
            if abs(moved_up) >= SCROLL_DEADZONE:
                direction = -1 if SCROLL_INVERT else 1
                self.scroll_accumulator += moved_up * SCROLL_SPEED * direction
                whole_amount = int(self.scroll_accumulator)
                if whole_amount != 0:
                    self.mouse.scroll(whole_amount)
                    self.scroll_accumulator -= whole_amount
        self.previous_scroll_y = current_y

    # ---- per-frame gesture logic ---------------------------------------------
    def process_hand(self, points, frame_width, frame_height, now):
        index_up = is_finger_extended(points, INDEX_TIP, INDEX_PIP)
        middle_up = is_finger_extended(points, MIDDLE_TIP, MIDDLE_PIP)
        ring_up = is_finger_extended(points, RING_TIP, RING_PIP)
        pinky_up = is_finger_extended(points, PINKY_TIP, PINKY_PIP)
        is_fist = not (index_up or middle_up or ring_up or pinky_up)

        hand_size = max(distance(points[WRIST], points[MIDDLE_MCP]), 1e-6)
        left_ratio = distance(points[THUMB_TIP], points[INDEX_TIP]) / hand_size
        right_ratio = distance(points[THUMB_TIP], points[MIDDLE_TIP]) / hand_size
        if SHOW_DEBUG_RATIOS:
            self.debug_text = f"pinch L={left_ratio:.2f} R={right_ratio:.2f}"

        # 1) Fist: hold to toggle pause / resume (always checked, even when paused)
        if is_fist:
            if self.fist_start_time is None:
                self.fist_start_time = now
            held_for = now - self.fist_start_time
            if not self.fist_already_toggled and held_for >= FIST_HOLD_SECONDS:
                self.toggle_pause()
                self.fist_already_toggled = True
            return "FIST (hold to pause/resume)"
        self.fist_start_time = None
        self.fist_already_toggled = False

        if self.paused:
            return "PAUSED"

        # 2) Pinches (left click / drag / right click)
        self.update_pinch_state(left_ratio, right_ratio, now)

        if self.pinch_mode == "left":
            if self.smoother.smoothed_x is None:
                self.move_cursor(points, frame_width, frame_height)
            if not self.drag_active and (now - self.pinch_start_time) >= DRAG_HOLD_SECONDS:
                cursor_x, cursor_y = self.current_cursor()
                self.mouse.left_down(cursor_x, cursor_y)
                self.drag_active = True
            if self.drag_active:
                self.move_cursor(points, frame_width, frame_height)
                return "DRAG"
            # Cursor stays frozen while the pinch is pending, so clicks land exactly
            # where you were pointing.
            return "PINCH (click)"

        if self.pinch_mode == "right":
            return "RIGHT CLICK"

        # 3) Scroll: index + middle up, ring + pinky down
        if index_up and middle_up and not ring_up and not pinky_up:
            self.update_scroll(points, frame_height)
            return "SCROLL"
        self.previous_scroll_y = None
        self.scroll_accumulator = 0.0

        # 4) Point: index up, middle down -> move cursor
        if index_up and not middle_up:
            self.move_cursor(points, frame_width, frame_height)
            return "POINT (move)"

        return "IDLE"

    # ---- preview overlay -----------------------------------------------------
    def draw_overlay(self, frame, gesture_name, fps):
        frame_height, frame_width = frame.shape[:2]

        # Active area rectangle (the region mapped to your whole screen)
        area_width = ACTIVE_AREA_WIDTH / SENSITIVITY
        area_height = ACTIVE_AREA_HEIGHT / SENSITIVITY
        left = int((ACTIVE_AREA_CENTER_X - area_width / 2) * frame_width)
        right = int((ACTIVE_AREA_CENTER_X + area_width / 2) * frame_width)
        top = int((ACTIVE_AREA_CENTER_Y - area_height / 2) * frame_height)
        bottom = int((ACTIVE_AREA_CENTER_Y + area_height / 2) * frame_height)
        cv2.rectangle(frame, (left, top), (right, bottom), (255, 200, 0), 1)

        color = (0, 165, 255) if self.paused else (0, 255, 0)
        cv2.putText(frame, f"Gesture: {gesture_name}", (10, 28),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
        status = "PAUSED" if self.paused else "ACTIVE"
        cv2.putText(frame, f"{status}   {fps:.0f} FPS", (10, 56),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1)
        if SHOW_DEBUG_RATIOS and self.debug_text:
            cv2.putText(frame, self.debug_text, (10, 80),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)

    # ---- main loop -----------------------------------------------------------
    def run(self):
        backend = cv2.CAP_DSHOW if IS_WINDOWS else cv2.CAP_ANY  # DirectShow opens faster on Windows
        capture = cv2.VideoCapture(CAMERA_INDEX, backend)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
        if not capture.isOpened():
            print("ERROR: could not open the webcam. Check CAMERA_INDEX and camera permissions.")
            return 1

        mp_hands = mp.solutions.hands
        mp_draw = mp.solutions.drawing_utils
        hands = mp_hands.Hands(
            max_num_hands=1,
            model_complexity=0,           # 0 = fastest model, plenty accurate for this
            min_detection_confidence=0.7,
            min_tracking_confidence=0.6,
        )

        print("Gesture Mouse running. Press Q in the preview window to quit.")
        previous_frame_time = time.time()
        fps = 0.0

        try:
            while True:
                success, frame = capture.read()
                if not success:
                    print("ERROR: failed to read a frame from the webcam.")
                    break

                if MIRROR_CAMERA:
                    frame = cv2.flip(frame, 1)
                frame_height, frame_width = frame.shape[:2]

                rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                rgb_frame.flags.writeable = False
                results = hands.process(rgb_frame)

                now = time.time()
                gesture_name = "NO HAND"

                if results.multi_hand_landmarks:
                    hand_landmarks = results.multi_hand_landmarks[0]
                    # Pixel coordinates (not normalised) so distances keep the right aspect ratio
                    points = [(lm.x * frame_width, lm.y * frame_height)
                              for lm in hand_landmarks.landmark]
                    self.last_hand_seen_time = now
                    gesture_name = self.process_hand(points, frame_width, frame_height, now)
                    mp_draw.draw_landmarks(frame, hand_landmarks, mp_hands.HAND_CONNECTIONS)
                elif now - self.last_hand_seen_time > HAND_LOST_GRACE_SECONDS:
                    self.release_all()

                fps = 0.9 * fps + 0.1 * (1.0 / max(now - previous_frame_time, 1e-6))
                previous_frame_time = now

                self.draw_overlay(frame, gesture_name, fps)
                cv2.imshow(WINDOW_NAME, frame)
                if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q")):
                    break
        finally:
            self.release_all()
            hands.close()
            capture.release()
            cv2.destroyAllWindows()
        return 0


if __name__ == "__main__":
    sys.exit(GestureMouseApp().run())

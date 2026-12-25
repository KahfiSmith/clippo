"""Keep a visual subject lock through brief missed face detections."""

from dataclasses import dataclass

import cv2
import numpy as np

OCCLUSION_MS = 900
MIN_FEATURES = 4


@dataclass
class PersonTrack:
    box: tuple[float, float, float, float] | None = None
    points: np.ndarray | None = None
    last_face_ms: int = 0

    def _seed(self, gray):
        x, y, w, h = self.box
        height, width = gray.shape
        left, right = max(0, round(x)), min(width, round(x + w))
        top, bottom = max(0, round(y)), min(height, round(y + 2.3 * h))
        if right - left < 4 or bottom - top < 4:
            return None
        points = cv2.goodFeaturesToTrack(
            gray[top:bottom, left:right], maxCorners=35, qualityLevel=.015, minDistance=4,
        )
        return None if points is None else points + np.array([left, top], dtype=np.float32)

    def _advance(self, gray, previous_gray):
        if self.points is None or len(self.points) < MIN_FEATURES or previous_gray is None:
            return
        moved, status, _ = cv2.calcOpticalFlowPyrLK(previous_gray, gray, self.points, None)
        if moved is None or status is None:
            self.points = None
            return
        valid = status[:, 0].astype(bool) & np.isfinite(moved[:, 0]).all(axis=1)
        origin, moved = self.points[valid], moved[valid]
        self.points = None
        if len(moved) < MIN_FEATURES:
            return
        returned, status, _ = cv2.calcOpticalFlowPyrLK(gray, previous_gray, moved, None)
        if returned is None or status is None:
            return
        valid = status[:, 0].astype(bool) & (np.linalg.norm((returned - origin)[:, 0], axis=1) < 1.5)
        directions = (moved - origin)[valid, 0]
        if len(directions) < MIN_FEATURES:
            return
        dx, dy = np.median(directions, axis=0)
        consistent = np.linalg.norm(directions - (dx, dy), axis=1) < 4
        if np.count_nonzero(consistent) < max(MIN_FEATURES, len(directions) // 2):
            return
        x, y, w, h = self.box
        self.box = (x + float(dx), y + float(dy), w, h)
        self.points = moved[valid][consistent]

    def observe(self, gray, previous_gray, faces, now_ms):
        if self.box is not None and now_ms - self.last_face_ms >= OCCLUSION_MS:
            self.box = self.points = None

        match = None
        if self.box is None:
            if len(faces):
                match = max(faces, key=lambda face: face[2] * face[3])
        else:
            self._advance(gray, previous_gray)
            x, y, w, h = self.box

            def distance(face):
                fx, fy, fw, fh = face[:4]
                return abs(fx + fw / 2 - x - w / 2) / w + abs(fy + fh / 2 - y - h / 2) / h

            if len(faces):
                nearest = min(faces, key=distance)
                if distance(nearest) <= .95:
                    match = nearest
        if match is not None:
            self.box = tuple(float(value) for value in match[:4])
            self.last_face_ms = now_ms
            self.points = self._seed(gray)
        if self.box is None:
            return None
        x, _, w, _ = self.box
        return float(np.clip((x + w / 2) / gray.shape[1], 0, 1))

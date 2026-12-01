from __future__ import annotations

import math
import random
from dataclasses import dataclass

from win_input_sim.core.models import EasingKind, MoveKind, MoveProfile


@dataclass(frozen=True)
class TrajectoryPoint:
    x: int
    y: int
    delay_ms: float


def apply_easing(t: float, easing: EasingKind) -> float:
    """Map normalized time t in [0, 1] using the chosen easing curve."""
    t = max(0.0, min(1.0, t))
    if easing == EasingKind.LINEAR:
        return t
    if easing == EasingKind.EASE_IN:
        return t * t * t
    if easing == EasingKind.EASE_OUT:
        inv = 1.0 - t
        return 1.0 - inv * inv * inv
    # EASE_IN_OUT (smooth cubic)
    if t < 0.5:
        return 4.0 * t * t * t
    inv = -2.0 * t + 2.0
    return 1.0 - (inv * inv * inv) / 2.0


def _cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    u = 1.0 - t
    tt = t * t
    uu = u * u
    uuu = uu * u
    ttt = tt * t
    x = uuu * p0[0] + 3.0 * uu * t * p1[0] + 3.0 * u * tt * p2[0] + ttt * p3[0]
    y = uuu * p0[1] + 3.0 * uu * t * p1[1] + 3.0 * u * tt * p2[1] + ttt * p3[1]
    return (x, y)


def generate_trajectory(
    start: tuple[int, int],
    end: tuple[int, int],
    profile: MoveProfile,
    *,
    rng: random.Random | None = None,
) -> list[TrajectoryPoint]:
    """Generate waypoints from `start` to `end` respecting MoveProfile.

    The final waypoint always lands exactly on `end`.
    """
    sx, sy = start
    ex, ey = end
    if profile.kind == MoveKind.INSTANT or (profile.duration_ms <= 0 and profile.steps is None):
        return [TrajectoryPoint(x=ex, y=ey, delay_ms=0.0)]

    dist = math.hypot(ex - sx, ey - sy)
    if dist < 1e-6:
        return [TrajectoryPoint(x=ex, y=ey, delay_ms=float(profile.duration_ms))]

    r = rng if rng is not None else random.Random()

    if profile.steps is not None:
        steps = max(1, profile.steps)
    else:
        # ~120 Hz sampling capped by distance and duration
        steps = max(2, min(400, int(max(profile.duration_ms / 8.0, dist / 6.0))))

    step_delay_ms = (profile.duration_ms / steps) if profile.duration_ms > 0 else 0.0

    # Prepare cubic Bezier control points if requested
    if profile.kind == MoveKind.BEZIER:
        dx = ex - sx
        dy = ey - sy
        # Perpendicular unit vector
        px = -dy / dist
        py = dx / dist
        offset = dist * profile.bezier_curvature
        sign = 1.0 if r.random() >= 0.5 else -1.0
        c1_offset = sign * offset * r.uniform(0.35, 1.0)
        c2_offset = sign * offset * r.uniform(0.2, 0.85)
        p0 = (float(sx), float(sy))
        p3 = (float(ex), float(ey))
        p1 = (sx + dx * 0.30 + px * c1_offset, sy + dy * 0.30 + py * c1_offset)
        p2 = (sx + dx * 0.72 + px * c2_offset, sy + dy * 0.72 + py * c2_offset)
    else:
        p0 = p1 = p2 = p3 = (0.0, 0.0)

    points: list[TrajectoryPoint] = []
    for idx in range(1, steps + 1):
        raw_t = idx / steps
        eased_t = apply_easing(raw_t, profile.easing)
        if idx == steps:
            x, y = ex, ey
        else:
            if profile.kind == MoveKind.BEZIER:
                fx, fy = _cubic_bezier(p0, p1, p2, p3, eased_t)
            else:
                fx = sx + (ex - sx) * eased_t
                fy = sy + (ey - sy) * eased_t
            if profile.jitter_px > 0:
                # Taper jitter smoothly to zero at endpoints
                envelope = math.sin(math.pi * raw_t)
                amp = profile.jitter_px * envelope
                fx += r.uniform(-amp, amp)
                fy += r.uniform(-amp, amp)
            x, y = round(fx), round(fy)
        points.append(TrajectoryPoint(x=x, y=y, delay_ms=step_delay_ms))

    return points

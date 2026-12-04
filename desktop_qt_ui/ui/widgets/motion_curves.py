"""Published DesignBookmark spring core and its Qt easing adapter."""

from functools import lru_cache

from PyQt6.QtCore import QEasingCurve, QPointF
from PyQt6.QtQml import QJSEngine, QJSValue
from PyQt6.QtWidgets import QStyle

# The numerical step is from the public Copy code export. The surrounding
# sampler replaces the browser's requestAnimationFrame loop with a Qt curve.
# https://designbookmark.com/motion/toggle-switch
_SPRING_SAMPLER = """
(k, c, milliseconds, velocity) => {
  const S = (x, k = 400, c = 30) => ({ x, v: 0, t: x, k, c });
  const step = (s, dt) => { const a = -s.k * (s.x - s.t) - s.c * s.v; s.v += a * dt; s.x += s.v * dt; };
  const s = S(0, k, c);
  s.t = 1;
  s.v = velocity;
  const points = [0];
  const count = 8 * Math.ceil(milliseconds / 64);
  const dt = milliseconds / (1000 * count * 4);
  for (let i = 0; i < count; i++) {
    for (let j = 0; j < 4; j++) step(s, dt);
    points.push(s.x);
  }
  return points;
}
"""


def motion_enabled(widget):
    return widget.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration) > 0


@lru_cache(maxsize=32)
def _spring_points(stiffness, damping, duration, velocity):
    engine = QJSEngine()
    sampler = engine.evaluate(_SPRING_SAMPLER)
    result = sampler.call([QJSValue(v) for v in (stiffness, damping, duration, velocity)])
    points = result.toVariant()
    del result, sampler, engine
    return tuple(points)


def spring_curve(stiffness, damping, duration, velocity=0):
    points = _spring_points(stiffness, damping, duration, velocity)
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    # Qt's Bezier solver uses a bounded number of segments. Keep eight
    # segments and derive their tangents from the more finely sampled spring.
    stride = (len(points) - 1) // 8
    for i in range(8):
        a, b = i * stride, (i + 1) * stride
        start, end = points[a], points[b] if i < 7 else 1.0
        incoming = (points[a + 1] - start) * stride / 3
        outgoing = (end - points[b - 1]) * stride / 3 if i < 7 else 0
        curve.addCubicBezierSegment(
            QPointF((i + 1 / 3) / 8, start + incoming),
            QPointF((i + 2 / 3) / 8, end - outgoing),
            QPointF((i + 1) / 8, end),
        )
    return curve


def bezier_curve(x1, y1, x2, y2):
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return curve

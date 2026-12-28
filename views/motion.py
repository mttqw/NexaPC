"""Small, interruptible Tk animations. No threads or nested event loops."""
from time import perf_counter


class Tween:
    def __init__(self, widget):
        self.widget = widget
        self.timer = None
        self.target = None

    def cancel(self):
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
            self.timer = self.target = None

    def play(self, start, end, seconds, draw):
        if start == end:
            self.cancel()
            draw(end)
            return
        self.start, self.target = start, end
        self.seconds, self.draw = seconds, draw
        # Touchpads may send multiple deltas per frame. Keep the scheduled
        # tick alive so scrolling starts before the gesture ends.
        if self.timer is None:
            self.last_frame = perf_counter()
            self.timer = self.widget.after(12, self._tick)
        self.began = self.last_frame

    def _tick(self):
        self.last_frame = perf_counter()
        elapsed = (self.last_frame - self.began) / self.seconds
        if elapsed >= 1:
            end = self.target
            self.timer = self.target = None
            self.draw(end)
        else:
            self.timer = self.widget.after(12, self._tick)
            self.draw(self.target + (self.start - self.target) * (1 - elapsed) ** 3)


def wheel_target(position, pending, step, limit):
    # A direction change must respond immediately, even in a long wheel burst.
    if pending is not None and (pending - position) * step > 0:
        position = pending
    return max(0, min(limit, position + step))

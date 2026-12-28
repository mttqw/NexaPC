import controls as t

def clear(parent):
    parent.children.clear()

def short(value, limit=50):
    value = str(value)
    if len(value) <= limit:
        return value
    return value[:limit//3] + "…" + value[1+limit//3-limit:]

class Page:
    def __init__(self, app):
        self.app = app
        self.cards = 0
        self.content = t.frame(app)
        self.content.grid_columnconfigure(0,weight=1)
        self.after = app.after
        self.after_idle = app.after_idle
        self.after_cancel = app.after_cancel

    def scroll_top(self):
        if self.app.visible_page is self:
            self.app.reset_scroll = True

    def stop_motion(self):
        self.scroll_top()
